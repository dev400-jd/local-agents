"""Frische je Quelle: wann Kalender, Asana-Spiegel, Suchindex und Vorplanung zuletzt
abgeglichen wurden, von wem und mit welchem Ergebnis.

Tabelle ``freshness`` in der Agenten-Datenbank, eine Zeile je Quelle und
Schreiber. Schreiber ist ``dienst`` (der Hintergrunddienst, ``watch.py``) oder
``terminal`` (ein Aufruf von Hand, etwa Status-Agent, ``asana_mirror``,
``search index``). Getrennte Zeilen, damit ein Abgleich im Terminal nicht
verdeckt, dass der Dienst seit Tagen scheitert.

Eintragen:

- ``record_ok`` und ``record_error``; ``recording`` als Rahmen um einen
  Abgleich, der beides selbst entscheidet. Ein Fehler beim Eintragen geht
  verloren: Die Frische ist eine Anzeige und haelt keinen Abgleich auf.
- ``classify_error`` ordnet eine Ausnahme einer Art zu (``offline``,
  ``zugang``, ``fehler``, ``wartet``, ``aus``) und liefert den deutschen Text.
- Die Zeile ``dienst`` ist der Herzschlag des Dienstes, jede Minute mit PID.

Lesen:

- ``status_line`` fuer eine Fusszeile (hoechstens 80 Zeichen, Probleme zuerst);
  ``read_status`` dasselbe ueber eine eigene, nur lesende Verbindung, etwa im
  Thread einer Oberflaeche.
- ``health_lines`` fuer ``watch status``: Zeilen und Exit-Code. Bewertet
  werden Kalender, Asana und Vorplanung nur nach den Zeilen des Dienstes;
  Index und Zeilen aus dem Terminal stehen nur zur Information da.

Kein Modell, keine Inhalte: ``detail`` enthaelt nur Zahlen und Zeitraeume.
"""

import http.client
import socket
import sqlite3
import ssl
import time
import urllib.error
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from local_agents.asana_source import AsanaAccessError
from local_agents.calendar_events import CalendarAccessError
from local_agents.store import Store

# Quellen
CALENDAR, ASANA, INDEX, PLAN, HEARTBEAT = "kalender", "asana", "index", "plan", "dienst"
SOURCES = (CALENDAR, ASANA, INDEX, PLAN)
LABELS = {CALENDAR: "Kalender", ASANA: "Asana", INDEX: "Index", PLAN: "Vorplanung", HEARTBEAT: "Dienst"}
# Schreiber
SERVICE, TERMINAL = "dienst", "terminal"
PRODUCER_LABELS = {SERVICE: "Dienst", TERMINAL: "Terminal"}
# Arten eines Fehlschlags; leer heisst: ok.
OFFLINE, ACCESS, FAILED, WAITING, OFF = "offline", "zugang", "fehler", "wartet", "aus"
KINDS = (OFFLINE, ACCESS, FAILED, WAITING, OFF)
# Ausfuehrlich fuer ``watch status``; die Fusszeile nennt die Art selbst.
KIND_TEXTS = {OFFLINE: "offline", ACCESS: "kein Zugang", FAILED: "Fehler", WAITING: "wartet", OFF: "aus"}

# Ab diesem Alter gilt der Stand einer Quelle als veraltet (None: nie, etwa der
# Index, den der Dienst noch nicht pflegt). Der Kalender gleicht alle 30 Minuten ab.
STALE_AFTER = {CALENDAR: timedelta(minutes=45), ASANA: timedelta(hours=2), INDEX: None, PLAN: None}
# Ohne Netz kann der Nutzer wenig tun; erst so lange offline ist Handeln noetig.
OFFLINE_ACTION_AFTER = timedelta(hours=6)
# So oft schreibt der Dienst seinen Herzschlag; ohne einen seit HEARTBEAT_LIMIT gilt er als aus.
HEARTBEAT_EVERY = timedelta(minutes=1)
HEARTBEAT_LIMIT = timedelta(minutes=3)
MAX_STATUS_CHARS = 80
SEPARATOR = " · "
# Fusszeile, wenn read_status die Datei gar nicht oeffnen kann (fehlt oder belegt).
UNREADABLE = "Stand gerade nicht lesbar"

# Netzfehler unterhalb von Asana und Ollama: der Rechner ist offline oder der Dienst nicht erreichbar.
NETWORK_ERRORS = (
    ConnectionError,
    TimeoutError,
    socket.gaierror,
    ssl.SSLError,
    urllib.error.URLError,
    http.client.HTTPException,
)
CALENDAR_HINT = (
    "Kalenderfreigabe für Python prüfen (Systemeinstellungen → Datenschutz & Sicherheit → Kalender), "
    "dann „python -m local_agents.watch einrichten“."
)
ACCESS_HINTS = {
    CALENDAR: CALENDAR_HINT,
    ASANA: "Asana-Token prüfen und neu ablegen (README, Abschnitt „Asana-Token einrichten“).",
    PLAN: CALENDAR_HINT,
}


@dataclass(frozen=True)
class State:
    """Eine Zeile der Tabelle: Stand einer Quelle bei einem Schreiber."""

    source: str
    producer: str
    last_attempt: datetime | None
    last_ok: datetime | None
    error: str = ""
    error_kind: str = ""  # leer = der letzte Versuch gelang
    failures: int = 0  # Fehlschlaege in Folge
    detail: str = ""
    duration_ms: int = 0

    @property
    def ok(self) -> bool:
        return not self.error_kind


@dataclass
class Attempt:
    """Was ``recording`` eintraegt: ``detail`` bei Erfolg, oder ein Fehlschlag ueber ``fail``."""

    detail: str = ""
    kind: str = ""
    error: str = ""

    def fail(self, error: BaseException | str, kind: str = "") -> None:
        """Der Abgleich ist gescheitert, ohne dass eine Ausnahme den Rahmen verlaesst."""
        found, text = classify_error(error) if isinstance(error, BaseException) else (FAILED, error)
        self.kind, self.error = kind or found, text


# Wohin eingetragen wird: eine offene Datenbank oder eine Funktion, die eine oeffnet
# (dann wird sie nach dem Eintrag wieder geschlossen).
Target = Store | Callable[[], Store]


def _aware(moment: datetime) -> datetime:
    """Zeitpunkt mit Zeitzone; ohne Zeitzone gilt die lokale Zeit."""
    return moment if moment.tzinfo is not None else moment.astimezone()


def _now() -> datetime:
    return datetime.now().astimezone()


def _stamp(moment: datetime | None) -> str:
    return _aware(moment or _now()).isoformat(timespec="seconds")


def _write(target: Target, statement: str, args: tuple) -> None:
    """Fuehrt einen Eintrag aus; ein Fehler dabei geht verloren (die Frische ist nur eine Anzeige)."""
    try:
        store = target() if callable(target) else target
        try:
            with store.db:
                store.db.execute(statement, args)
        finally:
            if callable(target):
                store.close()
    except Exception:  # auch eine Datenbank, die sich nicht oeffnen laesst
        pass


def record_ok(
    target: Target,
    source: str,
    producer: str,
    now: datetime | None = None,
    detail: str = "",
    duration_ms: int = 0,
) -> None:
    """Ein Abgleich ist gelungen: Stand ``now``, Fehlschlaege vergessen."""
    stamp = _stamp(now)
    _write(
        target,
        "INSERT INTO freshness (source, producer, last_attempt, last_ok, detail, duration_ms) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (source, producer) DO UPDATE SET "
        "last_attempt = excluded.last_attempt, last_ok = excluded.last_ok, error = '', error_kind = '', "
        "failures = 0, detail = excluded.detail, duration_ms = excluded.duration_ms",
        (source, producer, stamp, stamp, detail, duration_ms),
    )


def record_error(
    target: Target,
    source: str,
    producer: str,
    error: BaseException | str,
    kind: str = "",
    now: datetime | None = None,
    duration_ms: int = 0,
) -> None:
    """Ein Abgleich ist gescheitert (oder abgeschaltet, ``kind`` = ``aus``).

    Die Art ergibt sich aus der Ausnahme (``classify_error``), ein Text ohne
    ``kind`` gilt als ``fehler``. Der letzte gute Stand bleibt stehen; ``aus``
    zaehlt nicht als Fehlschlag.
    """
    found, text = classify_error(error) if isinstance(error, BaseException) else (FAILED, error)
    kind = kind or found
    _write(
        target,
        "INSERT INTO freshness (source, producer, last_attempt, error, error_kind, failures, duration_ms) "
        "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (source, producer) DO UPDATE SET "
        "last_attempt = excluded.last_attempt, error = excluded.error, error_kind = excluded.error_kind, "
        "failures = CASE WHEN excluded.error_kind = ? THEN 0 ELSE freshness.failures + 1 END, "
        "duration_ms = excluded.duration_ms",
        (source, producer, _stamp(now), text, kind, 0 if kind == OFF else 1, duration_ms, OFF),
    )


@contextmanager
def recording(
    target: Target,
    source: str,
    producer: str,
    now: Callable[[], datetime] = _now,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[Attempt]:
    """Rahmen um einen Abgleich, der dessen Ergebnis eintraegt, mit Dauer.

    Ohne Ausnahme gilt er als gelungen (``Attempt.detail``), ausser er hat
    ``Attempt.fail`` gerufen. Eine Ausnahme wird mit ``classify_error``
    eingetragen und geht unveraendert weiter. Der Rahmen selbst wirft nie: Ein
    Fehler beim Eintragen geht verloren.
    """
    attempt = Attempt()
    started = clock()

    def elapsed() -> int:
        return max(0, int((clock() - started) * 1000))

    try:
        yield attempt
    except Exception as exc:
        record_error(target, source, producer, exc, now=now(), duration_ms=elapsed())
        raise
    if attempt.kind:
        record_error(target, source, producer, attempt.error, attempt.kind, now(), elapsed())
    else:
        record_ok(target, source, producer, now(), attempt.detail, elapsed())


def classify_error(exc: BaseException | str) -> tuple[str, str]:
    """Art eines Fehlschlags und deutscher Text dazu.

    ``zugang``: Freigabe oder Token fehlen oder wurden abgelehnt, du musst
    handeln. ``offline``: Netz oder Gegenstelle nicht erreichbar, ein spaeterer
    Versuch kann gelingen. ``wartet``: die Datenbank war belegt. ``fehler``:
    alles andere, auch eine Antwort von Asana wie HTTP 404 (etwa eine Aufgabe,
    die mitten im Abgleich geloescht wurde): Dafuer hilft kein neues Token.
    """
    if isinstance(exc, str):
        return FAILED, exc
    if isinstance(exc, CalendarAccessError):
        return ACCESS, str(exc) or "Kein Zugriff auf den Kalender."
    if isinstance(exc, AsanaAccessError):
        if exc.transient:
            return OFFLINE, str(exc)
        # Zugang: Token abgelehnt (401), nicht berechtigt (403) oder gar keins (ohne Antwort).
        return (ACCESS if exc.status in (None, 401, 403) else FAILED), str(exc)
    if isinstance(exc, PermissionError):
        return ACCESS, f"Keine Berechtigung: {exc}"
    if isinstance(exc, NETWORK_ERRORS):
        return OFFLINE, f"Nicht erreichbar: {str(exc) or type(exc).__name__}"
    if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc):
        return WAITING, "Die Datenbank war gerade belegt; der nächste Abgleich holt es nach."
    from local_agents.errors import explain  # erst hier: errors zieht Pydantic AI nach

    return FAILED, explain(exc) or f"{type(exc).__name__}: {exc}"


# --- Lesen


def _parse(stamp: str) -> datetime | None:
    return _aware(datetime.fromisoformat(stamp)) if stamp else None


def read_all(store: Store) -> list[State]:
    """Alle Zeilen: Quellen in fester Reihenfolge, der Dienst vor dem Terminal."""
    order = {name: number for number, name in enumerate((HEARTBEAT, *SOURCES))}
    rows = store.db.execute("SELECT * FROM freshness").fetchall()
    states = [
        State(
            row["source"],
            row["producer"],
            _parse(row["last_attempt"]),
            _parse(row["last_ok"]),
            row["error"],
            row["error_kind"],
            row["failures"],
            row["detail"],
            row["duration_ms"],
        )
        for row in rows
    ]
    return sorted(states, key=lambda s: (order.get(s.source, len(order)), s.producer != SERVICE, s.source, s.producer))


def find(states: list[State], source: str, producer: str) -> State | None:
    return next((s for s in states if s.source == source and s.producer == producer), None)


def age_text(age: timedelta, dative: bool = False) -> str:
    """Alter knapp: "<1 Min", "12 Min", "3 Std", "7 Tage" (nach "vor" und "seit": "7 Tagen").

    Eine zurueckgestellte Uhr (negatives Alter) zaehlt als 0.
    """
    minutes = max(0, int(age.total_seconds() // 60))
    if minutes < 1:
        return "<1 Min"
    if minutes < 60:
        return f"{minutes} Min"
    if minutes < 48 * 60:
        return f"{minutes // 60} Std"
    return f"{minutes // (24 * 60)} {'Tagen' if dative else 'Tage'}"


def _newest_ok(rows: list[State]) -> datetime | None:
    return max((row.last_ok for row in rows if row.last_ok), default=None)


def _latest(rows: list[State]) -> State:
    """Die Zeile mit dem juengsten Versuch."""
    return max(rows, key=lambda row: row.last_attempt.timestamp() if row.last_attempt else float("-inf"))


def heartbeat_age(states: list[State], now: datetime) -> timedelta | None:
    """Wie lange der letzte Herzschlag des Dienstes her ist; None ohne Herzschlag."""
    beat = find(states, HEARTBEAT, SERVICE)
    return None if beat is None or beat.last_ok is None else _aware(now) - beat.last_ok


@dataclass(frozen=True)
class _Part:
    text: str
    problem: bool = False


def service_trouble(state: State | None, now: datetime) -> str:
    """Art der Stoerung, wenn die Zeile des Dienstes ein Problem zeigt, sonst leer.

    Ein Problem sind fehlender Zugang und ein gestoerter Abgleich, offline erst
    nach ``OFFLINE_ACTION_AFTER``. Abgeschaltet und eine belegte Datenbank nicht.
    """
    if state is None or state.ok or state.error_kind in (OFF, WAITING):
        return ""
    if state.error_kind == OFFLINE and state.last_ok is not None and now - state.last_ok <= OFFLINE_ACTION_AFTER:
        return ""
    return state.error_kind


def _source_part(rows: list[State], source: str, now: datetime, alive: bool = True) -> _Part | None:
    """Ein Stueck der Fusszeile: Alter des juengsten guten Stands, gleich von welchem Schreiber.

    Gelang zuletzt ein Abgleich im Terminal, scheitert aber der laufende Dienst
    (``alive``), steht das trotzdem als Problem da: „Kalender 1 Min (Dienst: zugang)“.
    """
    if not rows:
        return None
    label = LABELS[source]
    latest = _latest(rows)
    if latest.error_kind == OFF:
        return _Part(f"{label} aus")
    newest = _newest_ok(rows)
    age = age_text(now - newest) if newest else "nie"
    if not latest.ok:
        return _Part(f"{label} {age} ({latest.error_kind})", problem=True)
    trouble = service_trouble(find(rows, source, SERVICE), now) if alive else ""
    if trouble:
        return _Part(f"{label} {age} (Dienst: {trouble})", problem=True)
    limit = STALE_AFTER.get(source)
    if limit is not None and newest is not None and now - newest > limit:
        return _Part(f"{label} {age} (veraltet)", problem=True)
    return _Part(f"{label} {age}")


def _plan_part(store: Store, now: datetime) -> _Part | None:
    from local_agents.status_agent import UNPLANNED, WAITING as PLAN_WAITING, plan_state  # erst hier: Kreis

    state = plan_state(store, now.date())
    if state.state == PLAN_WAITING:
        return _Part("Plan wartet auf Freigabe", problem=True)
    if state.state == UNPLANNED:
        return _Part("Woche nicht geplant", problem=True)
    return None


def compose(parts: list[_Part], tail: _Part | None = None, limit: int = MAX_STATUS_CHARS) -> str:
    """Probleme zuerst, dann der Rest in fester Reihenfolge, ``tail`` (der Plan) zuletzt.

    Wird die Zeile zu lang, fallen zuerst die Teile ohne Problem weg, von
    hinten; reicht das nicht, wird gekuerzt.
    """
    problems = [part for part in parts if part.problem]
    rest = [part for part in parts if not part.problem]
    end = [tail] if tail is not None else []
    while True:
        text = SEPARATOR.join(part.text for part in [*problems, *rest, *end])
        if len(text) <= limit or not rest:
            break
        rest.pop()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def read_status(path: Path, now: datetime) -> str:
    """``status_line`` ueber eine eigene, nur lesende Verbindung, die es oeffnet und wieder schliesst.

    Fuer die Fusszeile einer Oberflaeche in einem eigenen Thread: Die Verbindung
    der Sitzung bleibt unberuehrt. Wirft nie; ist die Datei nicht lesbar (fehlt,
    belegt), ``UNREADABLE``.
    """
    try:
        store = Store.reader(path)
    except sqlite3.Error:
        return UNREADABLE
    try:
        return status_line(store, now)
    finally:
        store.close()


def status_line(store: Store, now: datetime) -> str:
    """Fusszeile mit dem Stand je Quelle, hoechstens 80 Zeichen, Probleme zuerst.

    Etwa „Asana 3 Std (offline) · Kalender 2 Min · Index 7 Tage · Plan wartet
    auf Freigabe“. Das Alter ist das des juengsten guten Stands, gleich wer
    abgeglichen hat; der Zusatz in Klammern kommt vom juengsten Versuch. Ein
    Abgleich im Terminal verdeckt aber keinen gestoerten Dienst: dann etwa
    „Kalender 1 Min (Dienst: zugang)“. „Dienst aus“ heisst: kein Herzschlag
    seit drei Minuten. Wirft nie: Ist die Datenbank gerade nicht lesbar, sagt
    die Zeile das.
    """
    now = _aware(now)
    try:
        states = read_all(store)
        plan = _plan_part(store, now)
    except sqlite3.Error:
        return "Stand gerade nicht lesbar (Datenbank belegt)"
    parts: list[_Part] = []
    beat = heartbeat_age(states, now)
    alive = beat is not None and beat <= HEARTBEAT_LIMIT
    if not alive:
        parts.append(_Part("Dienst aus", problem=True))
    for source in (CALENDAR, ASANA, INDEX):
        part = _source_part([s for s in states if s.source == source], source, now, alive)
        if part is not None:
            parts.append(part)
    return compose(parts, plan)


def _state_text(state: State, now: datetime) -> str:
    if state.error_kind == OFF:
        return f"aus – {state.error}"
    last = f"vor {age_text(now - state.last_ok, dative=True)}" if state.last_ok else "nie"
    if state.ok:
        # "Stand", nicht "abgeglichen": Ohne geplante Tage fragt der Abgleich den Kalender gar nicht.
        return f"ok, Stand {last}" + (f" – {state.detail}" if state.detail else "")
    times = f", {state.failures}-mal in Folge" if state.failures > 1 else ""
    kind = KIND_TEXTS.get(state.error_kind, state.error_kind)
    return f"{kind}{times}, zuletzt ok {last} – {state.error}"


def _todo(state: State, now: datetime, asana_minutes: int, plan_auto: bool = True) -> str:
    """Was zu tun ist, wenn diese Zeile des Dienstes Handeln verlangt; sonst leer."""
    label = LABELS[state.source]
    if state.error_kind == OFF or (state.source == ASANA and asana_minutes <= 0):
        return ""
    if state.source == PLAN and not plan_auto:
        return ""
    if state.error_kind == ACCESS:
        return f"{label}: {ACCESS_HINTS.get(state.source, state.error)}"
    limit = STALE_AFTER.get(state.source)
    if state.source == ASANA:
        limit = max(timedelta(minutes=2 * asana_minutes), limit or timedelta(0))
    age = now - state.last_ok if state.last_ok else None
    stale = limit is not None and (age is None or age > limit)
    since = f"seit {age_text(age, dative=True)}" if age is not None else "bisher"
    if state.error_kind == OFFLINE:
        if age is None or age > OFFLINE_ACTION_AFTER:
            return f"{label}: {since} nicht erreichbar – Netz oder VPN prüfen."
        return ""
    if state.error_kind == FAILED and (limit is None or stale):
        return f"{label}: gestört – {state.error.rstrip('.')}. Protokoll prüfen."
    if stale:
        return f"{label}: {since} nicht abgeglichen, obwohl der Dienst läuft – Protokoll prüfen."
    return ""


def health_lines(
    states: list[State], now: datetime, asana_minutes: int = 30, plan_auto: bool = True
) -> tuple[list[str], int]:
    """Zeilen fuer ``watch status`` und Exit-Code: 0 alles ok, 1 Handlungsbedarf, 2 kein Lebenszeichen.

    Kalender, Asana und Vorplanung werden nur nach den Zeilen des Dienstes
    bewertet. Index und Zeilen aus dem Terminal stehen nur zur Information da
    und aendern den Exit-Code nicht. ``asana_minutes`` ist ``sync_minutes``
    aus dem Profil (0 = Asana nur von Hand, dann nicht bewertet), ``plan_auto``
    ist ``auto`` unter ``[planning]`` (aus: Vorplanung nicht bewertet).
    """
    now = _aware(now)
    lines: list[str] = []
    todo: list[str] = []
    code = 0
    beat = find(states, HEARTBEAT, SERVICE)
    age = heartbeat_age(states, now)
    if age is None:
        lines.append("Lebenszeichen: noch keins.")
        code = 2
    elif age > HEARTBEAT_LIMIT:
        lines.append(f"Lebenszeichen: keins seit {age_text(age, dative=True)} (zuletzt {beat.detail or 'ohne Angabe'}).")
        code = 2
    else:
        lines.append(f"Lebenszeichen: vor {age_text(age, dative=True)}" + (f", {beat.detail}." if beat.detail else "."))
    for state in states:
        if state.source == HEARTBEAT:
            continue
        judged = state.producer == SERVICE and state.source in (CALENDAR, ASANA, PLAN)
        where = PRODUCER_LABELS.get(state.producer, state.producer)
        info = "" if judged else " (nur zur Information)"
        lines.append(f"{LABELS.get(state.source, state.source)} ({where}): {_state_text(state, now)}{info}")
        if judged:
            hint = _todo(state, now, asana_minutes, plan_auto)
            if hint:
                todo.append(hint)
                code = max(code, 1)
    if not any(state.producer == SERVICE and state.source == CALENDAR for state in states):
        lines.append("Kalender (Dienst): noch kein Abgleich.")
    lines += [f"Zu tun: {hint}" for hint in todo]
    return lines, code
