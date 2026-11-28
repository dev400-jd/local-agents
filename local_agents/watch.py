"""Kalenderwache: gleicht die Datenbank ab, sobald sich der Kalender aendert.

Aufruf:
  python -m local_agents.watch              im Vordergrund laufen (Strg+C beendet)
  python -m local_agents.watch einrichten   als Hintergrunddienst einrichten und starten
  python -m local_agents.watch entfernen    Hintergrunddienst stoppen und entfernen
  python -m local_agents.watch status       Stand je Quelle, launchd, Protokoll; Exit 0 ok,
                                            1 Handlungsbedarf, 2 nicht eingerichtet oder kein Lebenszeichen
  python -m local_agents.watch dienst       so startet launchd die Wache (siehe Kalenderzugriff)

macOS meldet jede Aenderung am Kalender (EKEventStoreChangedNotification). Die
Wache wartet danach einige Sekunden, bis Ruhe ist, und ruft den Abgleich aus
``sync.py`` auf. Zusaetzlich gleicht sie beim Start und alle 30 Minuten ab,
falls eine Meldung verloren ging, und sofort nach dem Aufwachen aus dem
Ruhezustand (Asana 45 Sekunden spaeter, damit das Netz steht). Das Aufwachen
erkennt sie am Sprung der Wanduhr gegenueber ``time.monotonic``, das im
Ruhezustand stillsteht. Ein Modell braucht sie nicht.

Nebenbei haelt die Wache den Asana-Spiegel aktuell (asana_mirror.py): alle 30
Minuten, wenn es den Spiegel schon gibt. Einstellen oder abschalten mit
``sync_minutes`` unter ``[asana]`` im Profil (0 = aus). Das steht nur im
Protokoll, eine Mitteilung gibt es dafuer nicht. Ein Netzfehler beendet die
Wache nicht: eine Zeile im Protokoll, neuer Versuch nach 5, 10, 20 Minuten.
Auch jede andere unerwartete Ausnahme in einem Abgleich landet mit Traceback
im Protokoll, und die Wache laeuft weiter.

Hat sich im Kalender etwas geaendert, erscheint eine macOS-Mitteilung nur mit
Zahlen, ohne Termintitel; mit ``speak = true`` unter ``[watch]`` im Profil wird
sie auch vorgelesen. Die Zeilen mit Titeln stehen nur im Protokoll. Alles
bleibt auf dem Rechner.

Der Hintergrunddienst ist ein LaunchAgent des angemeldeten Nutzers: Er startet
mit der Anmeldung und wird neu gestartet, falls er abstuerzt.

Kalenderzugriff: Scheitert ein Abruf, richtet die Wache die Beobachtung mit
einem neuen Store ein und versucht es noch einmal, danach alle 5 Minuten. Als
Fehlschlag zaehlt jeder Fehler beim Lesen und ein leerer Kalender, obwohl
Termine bekannt sind. Lieferte der Kalender in diesem Prozess schon und
scheitert er dreimal ueber zehn Minuten, beendet sich die Wache mit Exit 75
und launchd startet sie neu (hoechstens dreimal in sechs Stunden, gemerkt in
der Tabelle ``triggers`` der Agenten-Datenbank). Das gilt nur fuer den Aufruf mit
``dienst``, den die Dienstbeschreibung von ``einrichten`` enthaelt; im
Vordergrund startet niemand neu, dort laeuft die Wache weiter und sagt, dass
ein Neustart von Hand hilft. Fehlt die Freigabe von Anfang an oder ist der
Abgleich abgeschaltet, laeuft die Wache fuer Asana weiter.

Frische: Jeder Abgleich von Kalender und Asana steht mit Ergebnis in der
Tabelle ``freshness`` (Schreiber ``dienst``), dazu jede Minute ein Herzschlag
mit PID (Quelle ``dienst``). Das liest ``status`` (``freshness.py``).

Vorplanung: Freitags ab 13:00 (``auto_at`` unter ``[planning]``) plant die
Wache die naechste Woche ohne Modell vor, nachgeholt bis Montag 10:00, und
montags bis donnerstags eine ungeplante laufende Woche (``triggers.py``). Eine
Mitteilung nennt nur Zahlen; absegnen bleibt beim Nutzer.
"""

import http.client
import os
import plistlib
import sqlite3
import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from local_agents import asana_mirror, freshness, sync, triggers, voice
from local_agents.asana_source import AsanaAccessError, asana_token, http_transport
from local_agents.calendar_events import (
    CalendarAccessError,
    Event,
    access_problem,
    access_status,
    fetch_events,
    pump,
    status_name,
    unwatch,
    watch_changes,
)
from local_agents.profile import Profile, ProfileError, load_profile
from local_agents.store import Store

LABEL = "local-agents.watch"
PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LOG_PATH = Path.home() / "Library" / "Logs" / "local-agents" / "watch.log"
# Eine Aenderung loest meist mehrere Meldungen aus; erst nach so vielen
# Sekunden Ruhe wird abgeglichen.
QUIET_SECONDS = 5.0
# Abgleich ohne Meldung, als Netz fuer verlorene Meldungen.
FALLBACK_SECONDS = 30 * 60.0
# Erste Wartezeit nach einem voruebergehenden Asana-Fehler; sie verdoppelt sich
# bis ``sync_minutes``.
ASANA_RETRY_MINUTES = 5
# Nach einem Fehlschlag beim Kalenderzugriff schon nach so vielen Sekunden wieder versuchen.
CALENDAR_RETRY_SECONDS = 5 * 60.0
# Was ein Abgleich vom Kalender bekam (``Reporter`` an ``Service``); None heisst: nicht gefragt.
READ = "gelesen"
EMPTY = "leer"  # keine Termine, obwohl welche bekannt sind: Der Abgleich verwirft das Ergebnis.
UNREADABLE = "nicht lesbar"
EMPTY_PROBLEM = "Der Kalender liefert keine Termine."
# Der Kalenderzugriff gilt als verloren nach so vielen Fehlschlaegen in Folge,
# die mindestens so weit auseinanderliegen.
LOST_AFTER_FAILURES = 3
LOST_AFTER_SECONDS = 10 * 60.0
# Hoechstens so viele Neustarts wegen verlorenen Kalenderzugriffs im Zeitfenster.
RESTART_LIMIT = 3
RESTART_WINDOW = timedelta(hours=6)
# "Voruebergehend gescheitert" (EX_TEMPFAIL): launchd startet die Wache neu.
EXIT_RESTART = 75
# Springt die Wanduhr gegenueber der Laufzeituhr um mehr als so viele Sekunden
# vor, hat der Rechner geschlafen.
WAKE_JUMP_SECONDS = 60.0
# Nach dem Aufwachen bekommt das Netz so lange Zeit, bevor Asana gefragt wird.
WAKE_GRACE_SECONDS = 45.0
LOST_NOTICE = (
    "Kalenderzugriff im Hintergrund verloren, die Wache startet neu. Kommt das wieder: "
    "Freigabe für Python prüfen (Systemeinstellungen → Datenschutz & Sicherheit → Kalender) "
    "und „python -m local_agents.watch einrichten“ ausführen."
)
CAPPED_NOTICE = (
    f"Kalender bleibt im Hintergrund ohne Zugriff, auch nach {RESTART_LIMIT} Neustarts. Asana läuft weiter. "
    "Freigabe für Python prüfen (Systemeinstellungen → Datenschutz & Sicherheit → Kalender) "
    "und „python -m local_agents.watch einrichten“ ausführen."
)
# Mit diesem Argument startet launchd die Wache; nur dann beendet sie sich zum Neustart.
SERVICE_ARG = "dienst"
# Durchgereichte Umgebungsvariablen (abweichende Pfade fuer Profil, Datenbank, Stimmen).
ENVIRONMENT = ("LOCAL_AGENTS_PROFILE", "LOCAL_AGENTS_DB", "LOCAL_AGENTS_VOICES", "LOCAL_AGENTS_ASANA_DB")


class Watcher:
    """Entscheidet, wann abgeglichen wird. ``run`` fuehrt einen Abgleich aus."""

    def __init__(
        self,
        run: Callable[[], None],
        clock: Callable[[], float] = time.monotonic,
        quiet: float = QUIET_SECONDS,
        fallback: float = FALLBACK_SECONDS,
    ) -> None:
        self.run = run
        self.clock = clock
        self.quiet = quiet
        self.fallback = fallback
        self.changed_at: float | None = None
        self.synced_at: float | None = None
        self.due_at: float | None = None

    def changed(self) -> None:
        """Der Kalender hat eine Aenderung gemeldet."""
        self.changed_at = self.clock()

    def again(self, after: float = 0.0) -> None:
        """Abgleich in ``after`` Sekunden, auch ohne Meldung (neuer Versuch, Aufwachen)."""
        self.due_at = self.clock() + after

    def tick(self) -> bool:
        """Gleicht ab, wenn es an der Zeit ist; True, wenn abgeglichen wurde."""
        now = self.clock()
        first = self.synced_at is None
        settled = self.changed_at is not None and now - self.changed_at >= self.quiet
        stale = self.synced_at is not None and now - self.synced_at >= self.fallback
        due = self.due_at is not None and now >= self.due_at
        # Solange noch Meldungen eintreffen, wartet auch der Abgleich nach Zeit.
        if not (first or settled or due or (stale and self.changed_at is None)):
            return False
        self.changed_at = self.due_at = None
        self.synced_at = now
        self.run()
        return True


def problem_of(exc: Exception) -> str:
    """Text eines Fehlschlags beim Kalender; bei einem unerwarteten Fehler mit dessen Typ."""
    return str(exc) if isinstance(exc, CalendarAccessError) else f"{type(exc).__name__}: {exc}"


class Calendar:
    """Kalenderzugang der Wache: beobachtet Aenderungen, liest Termine, merkt sich Fehlschlaege.

    Scheitert ein Abruf, richtet ``fetch`` die Beobachtung mit einem neuen
    Store ein, prueft die Freigabe dabei neu und versucht es ein zweites Mal.
    Als Fehlschlag zaehlt jede Ausnahme beim Lesen, nicht nur die fehlende
    Freigabe, und ein leerer Kalender, den der Abgleich verwirft
    (``Service.settle``). ``lost`` sagt, ob der Zugriff trotzdem dauerhaft weg ist.
    """

    def __init__(
        self,
        on_change: Callable[[], None] = lambda: None,
        watch: Callable[[Callable[[], None]], object] = watch_changes,
        unwatch: Callable[[object], None] = unwatch,
        read: Callable[[date, date], list[Event]] = fetch_events,
        clock: Callable[[], float] = time.monotonic,
        status: Callable[[], int | None] = access_status,
    ) -> None:
        self.on_change = on_change
        self.watch, self.unwatch, self.read, self.clock, self.status = watch, unwatch, read, clock, status
        self.handle: object | None = None
        self.problem = ""
        self.worked = False  # hat in diesem Prozess schon Termine geliefert
        self.failures: list[float] = []  # Zeitpunkte der Fehlschlaege seit dem letzten Erfolg

    def open(self) -> bool:
        """Beobachtung (neu) einrichten; False, wenn der Kalender nicht lesbar ist."""
        self.close()
        try:
            self.handle = self.watch(self.on_change)
        except Exception as exc:  # auch ein unerwarteter Fehler von EventKit: Die Wache laeuft weiter.
            self.problem = problem_of(exc)
            return False
        return True

    def close(self) -> None:
        if self.handle is not None:
            handle, self.handle = self.handle, None
            try:
                self.unwatch(handle)
            except Exception:  # Aufraeumen darf die Wache nicht beenden
                pass

    def fetch(self, start: date, end: date) -> list[Event]:
        """Termine wie ``fetch_events``; scheitert der Abruf, neuer Store und zweiter Versuch.

        Die Ausnahme des Abrufs geht weiter an den Aufrufer. Ein leeres Ergebnis
        zaehlt hier weder als Erfolg noch als Fehlschlag: Ob es stimmt,
        entscheidet der Abgleich (``Service.settle``).
        """
        try:
            events = self.read(start, end)
        except Exception:
            if not self.open():
                self.failed(self.problem)
                raise
            try:
                events = self.read(start, end)
            except Exception as again:
                self.failed(problem_of(again))
                raise
        if self.handle is None:
            self.open()  # Freigabe kam erst nach dem Start: ab jetzt auch beobachten
        if events:
            self.succeeded()
        return events

    def check(self) -> None:
        """Prueft die Freigabe, ohne Termine zu lesen; ``CalendarAccessError``, wenn sie fehlt.

        Fuer einen Abgleich, der den Kalender nicht fragen musste (nichts
        geplant): So zeigt die Frische eine fehlende Freigabe trotzdem.
        """
        status = self.status()
        problem = access_problem(status) if status is not None else ""
        if problem:
            raise CalendarAccessError(problem)

    def succeeded(self) -> None:
        """Der Kalender hat geliefert: Fehlschlaege vergessen."""
        self.worked = True
        self.failures.clear()

    def failed(self, problem: str) -> None:
        """Ein Abruf ist gescheitert, oder der Abgleich hat sein leeres Ergebnis verworfen."""
        self.problem = problem
        self.failures.append(self.clock())

    def lost(self) -> bool:
        """Zugriff dauerhaft verloren: lieferte in diesem Prozess schon und scheitert seither
        mindestens ``LOST_AFTER_FAILURES``-mal ueber mindestens ``LOST_AFTER_SECONDS``.

        Fehlte die Freigabe von Anfang an, hilft ein Neustart nicht; dann nie.
        """
        return (
            self.worked
            and len(self.failures) >= LOST_AFTER_FAILURES
            and self.failures[-1] - self.failures[0] >= LOST_AFTER_SECONDS
        )


def read_restarts(open_store: Callable[[], Store]) -> list[datetime]:
    """Zeitpunkte frueherer Neustarts (Tabelle ``triggers``); leer, wenn die Datenbank nicht lesbar ist."""
    try:
        store = open_store()
        try:
            return [entry.fired_at for entry in triggers.fired(store, triggers.RESTART)]
        finally:
            store.close()
    except (sqlite3.Error, OSError):
        return []


def note_restart(open_store: Callable[[], Store], moment: datetime) -> None:
    """Vermerkt einen Neustart; ohne Datenbank gilt nur noch die Regel "lief schon, zehn Minuten Fehlschlaege"."""
    try:
        store = open_store()
        try:
            triggers.fire(store, triggers.RESTART, moment.isoformat(timespec="seconds"), moment)
        finally:
            store.close()
    except (sqlite3.Error, OSError):
        pass


def slept(previous_offset: float, offset: float, jump: float = WAKE_JUMP_SECONDS) -> float:
    """Sekunden im Ruhezustand zwischen zwei Messungen; 0, wenn der Rechner wach blieb.

    ``offset`` ist Wanduhr minus Laufzeituhr (``time.time() - time.monotonic()``).
    Die Laufzeituhr steht auf macOS im Ruhezustand still (mach_absolute_time),
    die Wanduhr laeuft weiter: Der Abstand waechst um die Schlafdauer. Eine
    zurueckgestellte Uhr (negativer Sprung) zaehlt nicht.
    """
    gap = offset - previous_offset
    return gap if gap > jump else 0.0


class Wake:
    """Erkennt das Aufwachen aus dem Ruhezustand am Sprung der Wanduhr, ohne Meldung von macOS."""

    def __init__(self, wall: Callable[[], float] = time.time, clock: Callable[[], float] = time.monotonic) -> None:
        self.wall, self.clock = wall, clock
        self.offset = wall() - clock()

    def check(self) -> float:
        """Sekunden im Ruhezustand seit dem letzten Aufruf; 0 ohne Ruhezustand."""
        offset = self.wall() - self.clock()
        gap = slept(self.offset, offset)
        self.offset = offset
        return gap


def duration_text(seconds: float) -> str:
    """Dauer fuer das Protokoll: "25 Min" oder "9 Std 40 Min"."""
    minutes = int(seconds // 60)
    return f"{minutes} Min" if minutes < 60 else f"{minutes // 60} Std {minutes % 60} Min"


def retry_minutes(failures: int, minutes: int) -> int:
    """Wartezeit bis zum naechsten Asana-Abgleich nach ``failures`` voruebergehenden Fehlschlaegen in Folge.

    5, 10, 20 Minuten und so weiter, hoechstens ``minutes`` (``sync_minutes``).
    Ohne Fehlschlag gilt ``minutes``.
    """
    if failures <= 0:
        return minutes
    return min(ASANA_RETRY_MINUTES * 2 ** (failures - 1), minutes)


class AsanaSync:
    """Gleicht den Asana-Spiegel in festen Abstaenden ab (``sync_minutes`` unter ``[asana]``).

    Nur wenn es den Spiegel schon gibt: Wer ihn nie angelegt hat, bekommt auch
    im Hintergrund keinen. Geschrieben wird nach Asana nichts. Ein Netzfehler
    beendet den Abgleich mit einer Zeile im Protokoll; der naechste Versuch
    kommt dann frueher (``retry_minutes``). Jeder Versuch steht in der Frische
    (Quelle ``asana``, Schreiber ``dienst``), wenn ``open_store`` gesetzt ist;
    das erledigt der ``Service``. Er setzt auch ``beat``, den Herzschlag, den
    der Abgleich vor jeder Anfrage an Asana ruft: Ein voller Abgleich liest
    die Kommentare jeder Aufgabe einzeln und dauert so leicht laenger als die
    drei Minuten, nach denen ``watch status`` den Dienst fuer tot haelt.
    """

    def __init__(
        self,
        profile: Profile,
        log: Callable[[str], None],
        connect: Callable[[], asana_mirror.Transport] = lambda: http_transport(asana_token()),
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        exists: Callable[[], bool] = lambda: asana_mirror.mirror_path().is_file(),
        open_mirror: Callable[[], asana_mirror.Mirror] = asana_mirror.Mirror,
        open_store: Callable[[], Store] | None = None,
        beat: Callable[[], None] | None = None,
    ) -> None:
        self.profile = profile
        self.log = log
        self.connect, self.clock, self.now, self.exists, self.open_mirror = connect, clock, now, exists, open_mirror
        self.open_store = open_store  # Frische eintragen; None = nicht eintragen
        self.beat = beat  # Herzschlag zwischen den Anfragen; None = keiner
        self.synced_at: float | None = None
        self.hold_until: float | None = None  # nach dem Aufwachen: Schonfrist fuer das Netz
        self.last_error = ""
        self.failures = 0  # voruebergehende Fehlschlaege in Folge

    def wake(self, grace: float = WAKE_GRACE_SECONDS) -> None:
        """Nach dem Aufwachen: abgleichen, sobald das Netz ``grace`` Sekunden Zeit hatte."""
        self.synced_at = None
        self.hold_until = self.clock() + grace

    def tick(self) -> bool:
        """Gleicht ab, wenn es an der Zeit ist; True, wenn ein Abgleich versucht wurde."""
        minutes = self.profile.asana_sync_minutes
        moment = self.clock()
        wait = retry_minutes(self.failures, minutes) * 60
        if minutes <= 0 or (self.synced_at is not None and moment - self.synced_at < wait):
            return False
        if self.hold_until is not None and moment < self.hold_until:
            return False
        self.synced_at, self.hold_until = moment, None
        if not self.exists():
            return False
        stamp = f"{self.now():%d.%m. %H:%M}"
        started = time.monotonic()
        try:
            mirror = self.open_mirror()
            try:
                result = asana_mirror.sync(mirror, self.transport(), self.now())
            finally:
                mirror.close()
        except AsanaAccessError as exc:
            self._failed(stamp, str(exc), exc.transient, exc)
            return True
        except (OSError, http.client.HTTPException) as exc:
            # Der Transport wandelt Netzfehler schon um; das hier ist das Netz darunter.
            self._failed(stamp, f"Asana nicht erreichbar: {str(exc) or type(exc).__name__}", True, exc)
            return True
        except sqlite3.Error as exc:
            self._failed(stamp, str(exc), False, exc)
            return True
        self.last_error, self.failures = "", 0
        line = asana_mirror.result_line(result)
        if self.open_store is not None:
            took = int((time.monotonic() - started) * 1000)
            freshness.record_ok(self.open_store, freshness.ASANA, freshness.SERVICE, self.now(), line, took)
        if result.new or result.changed or result.removed:
            self.log(f"{stamp} Asana: {line}")
        return True

    def transport(self) -> asana_mirror.Transport:
        """Der Transport aus ``connect``; mit ``beat`` schlaegt das Herz vor jeder Anfrage."""
        transport, beat = self.connect(), self.beat
        if beat is None:
            return transport

        def get(path: str, params: dict[str, str]) -> dict:
            beat()  # schreibt hoechstens einmal je Minute
            return transport(path, params)

        return get

    def _failed(self, stamp: str, text: str, transient: bool, exc: Exception) -> None:
        # Dieselbe Stoerung (kein Netz, Token abgelaufen) nicht bei jedem Versuch wiederholen.
        if text != self.last_error:
            self.log(f"{stamp} Asana nicht abgeglichen: {text}")
        self.last_error = text
        self.failures = self.failures + 1 if transient else 0
        if self.open_store is not None:
            kind, _ = freshness.classify_error(exc)
            freshness.record_error(self.open_store, freshness.ASANA, freshness.SERVICE, text, kind, self.now())


class Guard:
    """Grenze um einen Job der Wache: Eine unerwartete Ausnahme beendet den Dienst nicht.

    Den Traceback gibt es je Meldung einmal, danach nur noch eine Zeile. Nur
    Strg+C (``KeyboardInterrupt``) und ``SystemExit`` gehen durch.
    """

    MAX_REMEMBERED = 100

    def __init__(self, log: Callable[[str], None], now: Callable[[], datetime] = datetime.now) -> None:
        self.log = log
        self.now = now
        self.seen: set[str] = set()

    def __call__(self, name: str, job: Callable[[], object]) -> None:
        try:
            job()
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            stamp = f"{self.now():%d.%m. %H:%M}"
            if message in self.seen:
                self.log(f"{stamp} {name} fehlgeschlagen: {message}")
                return
            if len(self.seen) >= self.MAX_REMEMBERED:
                self.seen.clear()
            self.seen.add(message)
            self.log(f"{stamp} {name} fehlgeschlagen, die Wache läuft weiter:\n{traceback.format_exc().rstrip()}")


def notify(text: str, title: str = "Kalender abgeglichen") -> None:
    """Zeigt eine macOS-Mitteilung; Fehler dabei sind unwichtig."""
    script = (
        "on run argv",
        "display notification (item 1 of argv) with title (item 2 of argv)",
        "end run",
    )
    command = ["osascript"]
    for line in script:
        command += ["-e", line]
    try:
        subprocess.run([*command, text, title], check=False, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def spoken(line: str) -> str:
    """Die Zeile mit den Zahlen als Satz zum Vorlesen, ohne Termintitel."""
    return line.replace("Kalender abgeglichen: ", "Dein Kalender hat sich geändert: ")


class Reporter:
    """Fuehrt den Abgleich aus und meldet Aenderungen; einen gescheiterten Abgleich meldet der ``Service``."""

    def __init__(
        self,
        profile: Profile,
        open_store: Callable[[], Store] = Store,
        fetch=None,
        notify: Callable[[str, str], None] = notify,
        speak: Callable[[str, Profile], object] = voice.speak_with_profile,
        log: Callable[[str], None] = print,
        now: Callable[[], datetime] = datetime.now,
        check: Callable[[], None] | None = None,
    ) -> None:
        self.profile = profile
        self.open_store = open_store
        self.fetch = fetch
        self.check = check  # Freigabe pruefen, wenn der Abgleich den Kalender nicht fragen musste
        self.notify = notify
        self.speak = speak
        self.log = log
        self.now = now

    def __call__(self) -> str | None:
        """Gleicht ab, protokolliert und meldet Aenderungen.

        Gibt zurueck, was der Kalender geliefert hat: ``READ``, ``EMPTY`` (der
        Abgleich hat das leere Ergebnis verworfen) oder ``UNREADABLE``; None,
        wenn er nicht gefragt wurde (nichts geplant, abgeschaltet, Datenbank belegt).
        """
        lines: list[str] = []
        state: list[str] = []

        def fetch(start: date, end: date) -> list[Event]:
            try:
                events = (self.fetch or fetch_events)(start, end)
            except CalendarAccessError:
                state.append(UNREADABLE)
                raise
            state.append(READ if events else EMPTY)
            return events

        try:
            store = self.open_store()
            try:
                plan = sync.refresh(
                    store,
                    self.profile,
                    self.now(),
                    fetch=fetch,
                    out=lambda text: lines.extend(text.splitlines()),
                    producer=freshness.SERVICE,
                    check=self.check,
                )
            finally:
                store.close()
        except sqlite3.Error as exc:
            # Etwa wenn gerade ein anderer Agent schreibt; der naechste Abgleich holt es nach.
            self.log(f"{self.now():%d.%m. %H:%M} Abgleich übersprungen: {exc}")
            return None
        for line in lines:
            self.log(f"{self.now():%d.%m. %H:%M} {line}")
        if not state:
            return None
        # Nach einem gelungenen Abruf liefert der Abgleich immer einen Plan;
        # ohne Plan hat er ein leeres Ergebnis verworfen (SyncSkipped).
        if state[-1] == UNREADABLE or plan is None:
            return state[-1]  # Mitteilung und Selbstheilung uebernimmt der Service
        if not lines:
            return READ
        # Mitteilung und Vorlesen nur mit Zahlen (erste Zeile), nie mit Termintiteln:
        # Die Mitteilung steht auf dem Sperrbildschirm. Die Zeilen mit Titeln
        # ("verschoben: …") stehen nur im Protokoll auf diesem Rechner.
        if self.profile.watch_notify:
            self.notify(lines[0].removeprefix("Kalender abgeglichen: "), "Kalender abgeglichen")
        if self.profile.watch_speak:
            try:
                self.speak(spoken(lines[0]), self.profile)
            except Exception as exc:  # Vorlesen darf die Wache nicht beenden
                self.log(f"Vorlesen fehlgeschlagen: {exc}")
        return READ


def wait(seconds: float) -> None:
    """Laesst Kalendermeldungen ein; ohne PyObjC nur eine Pause."""
    try:
        pump(seconds)
    except ImportError:
        time.sleep(seconds)


class Service:
    """Die Wache als Ganzes. ``step`` ist eine Runde der Hauptschleife, etwa eine Sekunde.

    Kalender und Asana laufen je in einer eigenen Grenze (``Guard``). Fehlt die
    Kalenderfreigabe oder ist der Abgleich abgeschaltet, laeuft Asana weiter.
    Nur ein dauerhaft verlorener Kalenderzugriff beendet die Wache, mit
    ``EXIT_RESTART``, damit launchd sie neu startet.

    ``open_store`` oeffnet die Agenten-Datenbank fuer Herzschlag, Frische von
    Asana und das Gedaechtnis der Neustarts; ohne Angabe die des ``Reporter``.
    """

    def __init__(
        self,
        profile: Profile,
        calendar: Calendar,
        reporter: Reporter,
        asana: AsanaSync,
        log: Callable[[str], None],
        notify: Callable[[str, str], None] = notify,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        wait: Callable[[float], None] = wait,
        load: Callable[[], Profile] = load_profile,
        open_store: Callable[[], Store] | None = None,
        as_service: bool = True,
        pid: int | None = None,
    ) -> None:
        self.profile, self.calendar, self.reporter, self.asana = profile, calendar, reporter, asana
        self.log, self.notify, self.now, self.wait, self.load = log, notify, now, wait, load
        self.open_store = open_store or reporter.open_store
        self.as_service = as_service  # unter launchd, das nach Exit 75 neu startet
        self.pid = os.getpid() if pid is None else pid
        self.watcher = Watcher(self.run_calendar, clock)
        self.wall = wall
        self.wake = Wake(wall, clock)
        self.beat_at: float | None = None  # Wanduhr beim letzten Herzschlag
        calendar.on_change = self.watcher.changed
        reporter.fetch, reporter.check = calendar.fetch, calendar.check
        if asana.open_store is None:
            asana.open_store = self.open_store
        if asana.beat is None:
            asana.beat = self.beat
        # Im Hauptthread, wo der Kalender lesbar ist; gleiche Uhr wie der Kalenderabgleich.
        self.planner = triggers.WeekPlanner(
            profile, log, self.open_store, calendar.fetch, notify, now=reporter.now, wall=wall,
            ready=lambda: calendar.worked,
        )
        self.guard = Guard(log, now)
        self.capped = False  # kein Neustart (mehr): ohne Kalender weiter, Versuch alle 30 Minuten
        self.told = False  # "Kalender nicht lesbar" schon mitgeteilt (einmal je Prozess)

    def start(self) -> None:
        """Beobachtung einrichten. Ohne Freigabe oder Abgleich laeuft die Wache trotzdem, fuer Asana."""
        stamp = f"{self.now():%d.%m. %H:%M}"
        if not self.profile.sync_enabled:
            self.log(f"{stamp} Der Kalenderabgleich ist im Profil abgeschaltet (sync = false unter [planning]).")
        elif not self.calendar.open():
            self.log(f"{stamp} {self.calendar.problem} Neuer Versuch alle 30 Minuten.")
            self.tell(self.calendar.problem)
        self.log(f"{stamp} Kalenderwache läuft.")

    def tell(self, problem: str) -> None:
        """Kalender nicht lesbar, seit die Wache laeuft: einmal je Prozess mitteilen, wenn ``notify`` an ist.

        Ging er in diesem Prozess schon, heilt die Wache das selbst und meldet
        es erst beim Neustart (``calendar_lost``).
        """
        if not self.told and self.profile.watch_notify:
            self.notify(problem, "Kalenderwache")
        self.told = True

    def run_calendar(self) -> None:
        try:  # Aenderungen am Profil gelten ohne Neustart
            self.profile = self.reporter.profile = self.asana.profile = self.planner.profile = self.load()
        except ProfileError as exc:
            self.log(f"Profil nicht lesbar, es gilt der letzte Stand: {exc}")
        try:
            self.settle(self.reporter())
        finally:
            # Auch nach einem unerwarteten Fehler beim Lesen (den protokolliert der Guard):
            # nicht erst in 30 Minuten, drei Versuche in zehn Minuten entscheiden ueber den Neustart.
            calendar = self.calendar
            if calendar.failures and calendar.worked and not self.capped and not calendar.lost():
                self.watcher.again(CALENDAR_RETRY_SECONDS)
                self.log(
                    f"{self.now():%d.%m. %H:%M} Kalender gestört, Fehlschlag {len(calendar.failures)} in Folge "
                    f"(Freigabe: {status_name(calendar.status())}). Neuer Versuch in 5 Minuten."
                )

    def settle(self, state: str | None) -> None:
        """Was der Abgleich vom Kalender bekam, als Erfolg oder Fehlschlag verbuchen und wenn noetig mitteilen."""
        if state == READ:
            self.calendar.succeeded()  # auch leer, wenn keine Termine bekannt waren
        elif state == EMPTY:
            # Leer, obwohl Termine bekannt sind: Im Dauerbetrieb kann ein gestoerter
            # Zugriff genau so aussehen, ohne dass EventKit einen Fehler meldet.
            self.calendar.failed(EMPTY_PROBLEM)
        if state in (EMPTY, UNREADABLE) and not self.calendar.worked:
            self.tell(self.calendar.problem)

    def beat(self) -> None:
        """Herzschlag in der Frische, hoechstens einmal je Minute (nach der Wanduhr)."""
        moment = self.wall()
        if self.beat_at is not None and 0 <= moment - self.beat_at < freshness.HEARTBEAT_EVERY.total_seconds():
            return
        self.beat_at = moment
        where = "" if self.as_service else ", im Vordergrund"
        freshness.record_ok(self.open_store, freshness.HEARTBEAT, freshness.SERVICE, self.now(), f"PID {self.pid}{where}")

    def step(self) -> int | None:
        """Eine Runde: warten, Aufwachen, Herzschlag, Kalender, Vorplanung, Asana. Ein Exit-Code heisst: Wache beenden."""
        self.wait(1.0)
        gap = self.wake.check()
        if gap:
            # Die 30 Minuten zaehlen nur Wachzeit: nach dem Ruhezustand sofort abgleichen.
            self.log(f"{self.now():%d.%m. %H:%M} Aufgewacht nach {duration_text(gap)}.")
            self.watcher.again()
            self.asana.wake(WAKE_GRACE_SECONDS)
        self.guard("Herzschlag", self.beat)
        self.guard("Kalenderabgleich", self.watcher.tick)
        if self.calendar.lost():
            code = self.calendar_lost()
            if code is not None:
                return code
        self.guard("Vorplanung", self.planner.tick)
        self.guard("Asana-Abgleich", self.asana.tick)
        return None

    def calendar_lost(self) -> int | None:
        """Kalenderzugriff dauerhaft verloren: Exit-Code fuer den Neustart, oder None (weiter ohne Kalender).

        Ein Neustart des Prozesses hat den Zugriff bisher jedes Mal
        zurueckgebracht. Hoechstens ``RESTART_LIMIT`` Neustarts in
        ``RESTART_WINDOW``; mitgeteilt werden der erste im Zeitfenster und das
        Erreichen der Grenze. Ohne launchd (``as_service`` aus) startet
        niemand neu: Dann laeuft die Wache weiter und sagt, was hilft.
        """
        now = self.now()
        stamp = f"{now:%d.%m. %H:%M}"
        self.calendar.failures.clear()  # erneut pruefen erst nach weiteren Fehlschlaegen
        if not self.as_service:
            if not self.capped:
                self.log(
                    f"{stamp} Kalenderzugriff verloren: {self.calendar.problem} Neu starten hilft: im Terminal "
                    "Strg+C und neu aufrufen, als Hintergrunddienst einmal „python -m local_agents.watch "
                    "einrichten“. Bis dahin gleicht die Wache Asana weiter ab und versucht den Kalender alle 30 Minuten."
                )
            self.capped = True
            return None
        recent = [moment for moment in read_restarts(self.open_store) if now - moment < RESTART_WINDOW]
        if len(recent) >= RESTART_LIMIT:
            if not self.capped:
                self.log(
                    f"{stamp} Kalenderzugriff bleibt verloren, auch nach {len(recent)} Neustarts in "
                    f"{int(RESTART_WINDOW.total_seconds() // 3600)} Std. Die Wache gleicht Asana weiter ab "
                    "und versucht den Kalender alle 30 Minuten."
                )
                if self.profile.watch_notify:
                    self.notify(CAPPED_NOTICE, "Kalenderwache")
            self.capped = True
            return None
        note_restart(self.open_store, now)
        self.log(
            f"{stamp} Kalenderzugriff verloren: {self.calendar.problem} "
            "Die Wache beendet sich, launchd startet sie neu."
        )
        if not recent and self.profile.watch_notify:
            self.notify(LOST_NOTICE, "Kalenderwache")
        return EXIT_RESTART

    def stop(self) -> None:
        self.calendar.close()


def serve(profile: Profile, as_service: bool = False) -> int:
    """Laeuft, bis der Prozess beendet wird. Als Dienst unter launchd (``as_service``)
    heisst Exit-Code ``EXIT_RESTART`` "neu starten"; im Vordergrund kommt er nie."""

    def log(text: str) -> None:
        print(text, flush=True)

    service = Service(
        profile, Calendar(), Reporter(profile, log=log), AsanaSync(profile, log), log, as_service=as_service
    )
    service.start()
    try:
        while True:
            code = service.step()
            if code is not None:
                return code
    except KeyboardInterrupt:
        return 0
    finally:
        service.stop()


# --- Hintergrunddienst (LaunchAgent)


def agent_plist(python: str, folder: Path, environ: dict[str, str]) -> dict:
    """Beschreibung des Dienstes fuer launchd."""
    plist = {
        "Label": LABEL,
        "ProgramArguments": [python, "-m", "local_agents.watch", SERVICE_ARG],
        "WorkingDirectory": str(folder),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},  # nach Absturz neu starten, nach sauberem Ende nicht
        "ThrottleInterval": 60,
        "ProcessType": "Background",
        "StandardOutPath": str(LOG_PATH),
        "StandardErrorPath": str(LOG_PATH),
    }
    passed = {name: environ[name] for name in ENVIRONMENT if environ.get(name)}
    if passed:
        plist["EnvironmentVariables"] = passed
    return plist


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)


def _target() -> str:
    return f"gui/{os.getuid()}"


def restart(
    launchctl: Callable[..., subprocess.CompletedProcess],
    target: str,
    plist: str,
    sleep: Callable[[float], None] = time.sleep,
    attempts: int = 10,
) -> subprocess.CompletedProcess:
    """Entlaedt den Dienst, falls er laeuft, und laedt ihn neu.

    launchd entlaedt nicht sofort: Ein ``bootstrap`` direkt nach dem ``bootout``
    scheitert mit "Input/output error". Deshalb erst warten, bis der Dienst weg
    ist, und das Laden bei einem Fehlschlag wiederholen.
    """
    service = f"{target}/{LABEL}"
    launchctl("bootout", service)
    for _ in range(attempts):
        if launchctl("print", service).returncode != 0:
            break
        sleep(0.5)
    result = launchctl("bootstrap", target, plist)
    for _ in range(attempts):
        if result.returncode == 0:
            break
        sleep(1.0)
        result = launchctl("bootstrap", target, plist)
    return result


def install() -> int:
    folder = Path(__file__).resolve().parent.parent
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    PLIST_PATH.write_bytes(plistlib.dumps(agent_plist(sys.executable, folder, dict(os.environ))))
    result = restart(_launchctl, _target(), str(PLIST_PATH))
    if result.returncode != 0:
        print(f"launchd hat den Dienst nicht angenommen: {result.stderr.strip()}", file=sys.stderr)
        return 1
    print(f"Kalenderwache eingerichtet und gestartet.\n  Dienst:    {PLIST_PATH}\n  Protokoll: {LOG_PATH}")
    print(
        "Fragt macOS nach dem Kalenderzugriff für Python, bitte erlauben. "
        "Prüfen: python -m local_agents.watch status"
    )
    return 0


def uninstall() -> int:
    result = _launchctl("bootout", f"{_target()}/{LABEL}")
    existed = PLIST_PATH.exists()
    PLIST_PATH.unlink(missing_ok=True)
    if result.returncode != 0 and not existed:
        print("Die Kalenderwache war nicht eingerichtet.")
        return 0
    print("Kalenderwache gestoppt und entfernt.")
    return 0


INSTALL_HINT = "python -m local_agents.watch einrichten"


@dataclass(frozen=True)
class Launchd:
    """Was launchd und die installierte Dienstbeschreibung ueber den Dienst sagen."""

    installed: bool  # Dienstbeschreibung liegt in ~/Library/LaunchAgents
    loaded: bool  # launchd kennt den Dienst
    running: bool = False
    pid: str = ""
    differs: tuple[str, ...] = ()  # Schluessel, in denen die installierte von ``agent_plist`` abweicht


def plist_differences(installed: dict, expected: dict) -> tuple[str, ...]:
    """Schluessel, in denen zwei Dienstbeschreibungen voneinander abweichen."""
    return tuple(sorted(key for key in installed.keys() | expected.keys() if installed.get(key) != expected.get(key)))


def launchd_state(
    launchctl: Callable[..., subprocess.CompletedProcess], target: str, plist_path: Path, expected: dict
) -> Launchd:
    """Fragt launchd nach dem Dienst und vergleicht die installierte Beschreibung mit der erwarteten."""
    installed = plist_path.is_file()
    differs: tuple[str, ...] = ()
    if installed:
        try:
            differs = plist_differences(plistlib.loads(plist_path.read_bytes()), expected)
        except (OSError, plistlib.InvalidFileException, ValueError):
            differs = ("unlesbar",)
    result = launchctl("print", f"{target}/{LABEL}")
    if result.returncode != 0:
        return Launchd(installed, False, differs=differs)
    fields: dict[str, str] = {}
    for line in result.stdout.splitlines():
        name, _, value = line.strip().partition(" = ")
        fields.setdefault(name, value)  # die erste Angabe gilt, spaetere stehen in Unterbloecken
    return Launchd(installed, True, fields.get("state") == "running", fields.get("pid", ""), differs)


def service_lines(state: Launchd, restarts: list[datetime], now: datetime) -> tuple[list[str], list[str], int]:
    """Zeilen zu launchd und Neustarts, was zu tun ist, und der Exit-Code dafuer (0, 1 oder 2)."""
    lines: list[str] = []
    todo: list[str] = []
    code = 0
    reinstall = f"Dienst neu einrichten: {INSTALL_HINT}"
    if not state.installed and not state.loaded:
        lines.append("Hintergrunddienst: nicht eingerichtet.")
        todo.append(f"Dienst einrichten: {INSTALL_HINT}")
        code = 2
    elif not state.loaded:
        lines.append("Hintergrunddienst: eingerichtet, aber nicht geladen.")
        todo.append(reinstall)
        code = 2
    elif state.running:
        lines.append("Hintergrunddienst: läuft unter launchd" + (f", PID {state.pid}." if state.pid else "."))
    else:
        lines.append("Hintergrunddienst: bei launchd geladen, läuft aber gerade nicht.")
    if state.differs:
        lines.append(f"Dienstbeschreibung: weicht vom aktuellen Stand ab ({', '.join(state.differs)}).")
        if reinstall not in todo:  # nicht geladen und veraltet: ein Schritt behebt beides
            todo.append(reinstall)
        code = max(code, 1)
    elif state.installed:
        lines.append("Dienstbeschreibung: aktuell.")
    recent = [moment for moment in restarts if now - moment < RESTART_WINDOW]
    hours = int(RESTART_WINDOW.total_seconds() // 3600)
    lines.append(
        f"Neustarts wegen Kalenderzugriff in den letzten {hours} Std: {len(recent) or 'keine'} "
        f"(höchstens {RESTART_LIMIT})."
    )
    return lines, todo, code


def status(
    launchctl: Callable[..., subprocess.CompletedProcess] = _launchctl,
    target: Callable[[], str] = _target,
    plist_path: Path = PLIST_PATH,
    expected: Callable[[], dict] | None = None,
    log_path: Path = LOG_PATH,
    open_store: Callable[[], Store] = Store,
    load: Callable[[], Profile] = load_profile,
    now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    out: Callable[[str], None] = print,
) -> int:
    """Stand des Dienstes: launchd, Neustarts, Stand je Quelle, Zu tun, Protokoll.

    Exit 0: alles ok. 1: Handlungsbedarf (Freigabe, Token, eine Quelle des
    Dienstes veraltet, Dienstbeschreibung veraltet). 2: nicht eingerichtet,
    nicht geladen oder kein Lebenszeichen seit drei Minuten.
    """
    moment = now()
    if expected is None:
        folder = Path(__file__).resolve().parent.parent
        expected = lambda: agent_plist(sys.executable, folder, dict(os.environ))  # noqa: E731
    state = launchd_state(launchctl, target(), plist_path, expected())
    lines, todo, code = service_lines(state, read_restarts(open_store), moment)
    try:
        profile = load()
        minutes, plan_auto = profile.asana_sync_minutes, profile.plan_auto
    except ProfileError as exc:
        lines.append(f"Profil nicht lesbar, Asana mit 30 Minuten und die Vorplanung als eingeschaltet bewertet: {exc}")
        minutes, plan_auto = 30, True
    try:
        store = open_store()
        try:
            states = freshness.read_all(store)
        finally:
            store.close()
    except (sqlite3.Error, OSError) as exc:
        lines.append(f"Agenten-Datenbank nicht lesbar: {exc}")
        states = []
    health, health_code = freshness.health_lines(states, moment, minutes, plan_auto)
    if health_code == 2 and state.loaded:
        todo.append(f"Kein Lebenszeichen, obwohl launchd den Dienst kennt: neu starten mit {INSTALL_HINT}, dann Protokoll prüfen.")
    lines += [line for line in health if not line.startswith("Zu tun: ")]
    lines += [f"Zu tun: {hint}" for hint in todo]
    lines += [line for line in health if line.startswith("Zu tun: ")]
    if log_path.exists():
        tail = log_path.read_text(errors="replace").splitlines()[-5:]
        lines.append(f"Protokoll ({log_path}):" + "".join(f"\n  {line}" for line in tail))
    out("\n".join(lines))
    return max(code, health_code)


def main(argv: list[str]) -> int:
    args = argv[1:]
    commands = {"einrichten": install, "entfernen": uninstall, "status": status}
    if len(args) == 1 and args[0] in commands:
        return commands[args[0]]()
    if args not in ([], [SERVICE_ARG]):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        profile = load_profile()
    except ProfileError as exc:
        print(exc, file=sys.stderr)
        return 1
    return serve(profile, as_service=args == [SERVICE_ARG])


if __name__ == "__main__":
    from local_agents.errors import guarded  # erst hier: errors laedt pydantic_ai

    sys.exit(guarded(main, sys.argv))
