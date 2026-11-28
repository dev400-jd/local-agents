"""Ausloeser des Hintergrunddienstes, je Name und Schluessel hoechstens einmal.

Tabelle ``triggers`` in der Agenten-Datenbank: Was dort steht, hat schon
gefeuert. So feuert ein Ausloeser auch nach einem Neustart des Dienstes oder
nach dem Ruhezustand nicht doppelt, und was verpasst wurde, laesst sich
nachholen.

- ``neustart``: Neustart der Wache wegen verlorenen Kalenderzugriffs, je
  Zeitpunkt (``watch.py`` zaehlt sie, hoechstens drei in sechs Stunden).
- ``woche_planen``: Vorplanung einer Woche, je Kalenderwoche (``2026-W49``).

Vorplanung (``WeekPlanner``), ganz ohne Modell und nur lokal: Ab ``auto_at``
unter ``[planning]`` (Standard Freitag 13:00) plant der Dienst die Woche ab
dem naechsten Montag mit ``planner_agent.plan_range``; hat der Rechner
geschlafen, holt er das bis Montag 10:00 nach. Montags bis donnerstags plant
er ausserdem eine ungeplante laufende Woche (``planning.week_to_plan``). Den
Zeitraum rechnet der Code ausdruecklich aus, nie mit ``next_week`` vom
Zeitpunkt des Laufs. Die Tage gelten danach als geplant, der Plan wartet auf
Freigabe; absegnen bleibt beim Nutzer. Die Mitteilung nennt nur Zahlen, keine
Termintitel. Was der Kalender in Titeln oder Beschreibungen enthaelt, loest
nie etwas aus: Ob geplant wird, haengt nur an Uhrzeit und geplanten Tagen.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as clock_time

from local_agents import freshness
from local_agents.calendar_events import CalendarAccessError, Event
from local_agents.planner_agent import plan_range, stored_plan
from local_agents.planning import PLAN_AHEAD_FROM, week_to_plan
from local_agents.profile import Profile
from local_agents.store import IN_PROGRESS, OPEN, Store

RESTART = "neustart"
WEEK = "woche_planen"
# Bis Montag um diese Uhrzeit holt der Dienst eine verpasste Vorplanung nach.
CATCH_UP_UNTIL = clock_time(10, 0)
# So oft prueft der Dienst, ob vorzuplanen ist; nach einem Fehlschlag erst wieder nach RETRY_SECONDS.
CHECK_SECONDS = 60.0
RETRY_SECONDS = 15 * 60.0
NOTICE_TITLE = "Wochenplan"
APPROVE_HINT = "absegnen in Mein Tag (python -m local_agents) oder mit python -m local_agents.planner_agent absegnen"
EMPTY_WEEK = "Der Kalender liefert für die Woche keine Termine; vielleicht ist das Konto noch nicht geladen."
OFF_TEXT = "Vorplanung im Profil abgeschaltet (auto = false unter [planning])."


@dataclass(frozen=True)
class Fired:
    name: str
    key: str
    fired_at: datetime
    outcome: str = ""


def _aware(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.astimezone()


def fire(store: Store, name: str, key: str, now: datetime, outcome: str = "") -> bool:
    """Vermerkt, dass der Ausloeser ``name`` fuer ``key`` gefeuert hat; False, wenn schon vermerkt."""
    with store.db:
        return store.db.execute(
            "INSERT OR IGNORE INTO triggers (name, key, fired_at, outcome) VALUES (?, ?, ?, ?)",
            (name, key, _aware(now).isoformat(timespec="seconds"), outcome),
        ).rowcount == 1


def has_fired(store: Store, name: str, key: str) -> bool:
    return store.db.execute("SELECT 1 FROM triggers WHERE name = ? AND key = ?", (name, key)).fetchone() is not None


def fired(store: Store, name: str) -> list[Fired]:
    """Alle Vermerke eines Ausloesers, die aeltesten zuerst."""
    rows = store.db.execute(
        "SELECT * FROM triggers WHERE name = ? ORDER BY fired_at, key", (name,)
    ).fetchall()
    return [Fired(row["name"], row["key"], _aware(datetime.fromisoformat(row["fired_at"])), row["outcome"]) for row in rows]


# --- Vorplanung der Woche


def week_key(day: date) -> str:
    """Kalenderwoche nach ISO, etwa "2026-W49"; Schluessel des Ausloesers ``woche_planen``."""
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def window_week(now: datetime, at: tuple[int, int, int]) -> tuple[date, date] | None:
    """Die Woche, die ``now`` im Fenster der Vorplanung liegt; None ausserhalb.

    Das Fenster reicht vom letzten Ausloesezeitpunkt ``at`` (Wochentag,
    Stunde, Minute; Standard Freitag 13:00, nie Montag, das prueft das Profil)
    bis zum Montag 10:00 danach und gilt der Woche ab diesem Montag. Am
    Montag selbst ist das die laufende Woche: So holt der Dienst eine
    Vorplanung nach, die der Ruhezustand verschluckt hat. Dieselbe Woche
    liefert montags auch ``week_to_plan``; beides fuehrt zum selben Vermerk.
    ``now`` ist lokale Zeit.
    """
    weekday, hour, minute = at
    moment = now.replace(tzinfo=None)
    back = (moment.weekday() - weekday) % 7
    trigger = datetime.combine(moment.date() - timedelta(days=back), clock_time(hour, minute))
    if trigger > moment:
        trigger -= timedelta(days=7)
    monday = trigger.date() + timedelta(days=(7 - trigger.weekday()) % 7)
    if moment < datetime.combine(monday, CATCH_UP_UNTIL):
        return monday, monday + timedelta(days=6)
    return None


def fully_planned(store: Store, start: date, end: date) -> bool:
    planned = store.planned_days(start)
    return all(start + timedelta(days=offset) in planned for offset in range((end - start).days + 1))


def week_in_question(now: datetime, store: Store, at: tuple[int, int, int]) -> tuple[date, date] | None:
    """Um welchen Zeitraum es bei der Vorplanung gerade geht, ob schon geplant oder nicht.

    Im Fenster (``window_week``) die Woche ab dem naechsten Montag, montags bis
    donnerstags sonst der ungeplante Rest der laufenden Woche; None ausserhalb.
    """
    span = window_week(now, at)
    if span is None and now.weekday() < PLAN_AHEAD_FROM:
        span = week_to_plan(now.date(), store)
    return span


def week_due(now: datetime, store: Store, at: tuple[int, int, int]) -> tuple[date, date] | None:
    """Der Zeitraum, den der Dienst jetzt vorplanen soll; None, wenn nichts zu tun ist.

    Der Zeitraum aus ``week_in_question``, ausser alle Tage sind schon geplant
    (etwa von Hand) oder die Woche wurde schon einmal vorgeplant (Tabelle
    ``triggers``).
    """
    span = week_in_question(now, store, at)
    if span is None or fully_planned(store, *span) or has_fired(store, WEEK, week_key(span[0])):
        return None
    return span


def tasks_text(count: int) -> str:
    return "1 Aufgabe" if count == 1 else f"{count or 'keine'} Aufgaben"


def span_label(start: date, end: date) -> str:
    return f"{start:%d.%m.}–{end:%d.%m.}"


def notice(count: int, start: date, end: date) -> str:
    """Die Mitteilung zur Vorplanung: nur Zahlen und Zeitraum, keine Termintitel."""
    return f"Wochenplan liegt bereit: {tasks_text(count)} für {span_label(start, end)} · {APPROVE_HINT}"


class WeekPlanner:
    """Ausloeser ``woche_planen`` im Dienst: plant ohne Modell vor und teilt es mit Zahlen mit.

    ``tick`` laeuft im Hauptthread des Dienstes, wo der Kalender lesbar ist,
    und prueft hoechstens einmal je Minute (Wanduhr). ``fetch`` liest den
    Kalender (im Dienst ``Calendar.fetch`` mit Selbstheilung). ``ready`` sagt,
    ob der Kalender in diesem Prozess schon Termine geliefert hat: Sonst gilt
    eine leere Woche als noch nicht geladenes Konto, und der Dienst versucht
    es in 15 Minuten wieder, statt eine leere Woche als geplant zu merken.
    ``now`` ist lokale Zeit ohne Zeitzone, wie beim Kalenderabgleich.

    Die Zeile ``plan`` der Frische zeigt immer den heutigen Stand: Ist nichts
    mehr vorzuplanen (die Woche wurde inzwischen anders geplant, oder nichts
    ist faellig), loescht der Dienst einen alten Fehlschlag; mit ``auto =
    false`` traegt er ``aus`` ein. Sonst verlangte ``watch status`` bis zur
    naechsten Vorplanung Handeln, das nichts aendert.
    """

    def __init__(
        self,
        profile: Profile,
        log: Callable[[str], None],
        open_store: Callable[[], Store],
        fetch: Callable[[date, date], list[Event]],
        notify: Callable[[str, str], None],
        now: Callable[[], datetime] = datetime.now,
        wall: Callable[[], float] = time.time,
        ready: Callable[[], bool] = lambda: True,
    ) -> None:
        self.profile, self.log, self.open_store, self.fetch, self.notify = profile, log, open_store, fetch, notify
        self.now, self.wall, self.ready = now, wall, ready
        self.next_check: float | None = None  # Wanduhr: vorher nicht wieder pruefen
        self.last_error = ""
        self.off_noted = False  # "aus" fuer diesen Profilstand schon eingetragen

    def tick(self) -> bool:
        """Plant vor, wenn es an der Zeit ist; True, wenn ein Versuch lief."""
        if not self.profile.plan_auto:
            if not self.off_noted:
                freshness.record_error(self.open_store, freshness.PLAN, freshness.SERVICE, OFF_TEXT, freshness.OFF, self.now())
                self.off_noted = True
            return False
        self.off_noted = False
        moment = self.wall()
        if self.next_check is not None and 0 < self.next_check - moment <= RETRY_SECONDS:
            return False  # eine zurueckgestellte Uhr wartet nicht laenger als RETRY_SECONDS
        self.next_check = moment + CHECK_SECONDS
        now = self.now()
        store = self.open_store()
        try:
            span = week_due(now, store, self.profile.plan_auto_at)
            if span is None:
                self._settled(store, now)
                return False
            self.next_check = moment + RETRY_SECONDS  # scheitert es, erst in 15 Minuten wieder
            with freshness.recording(store, freshness.PLAN, freshness.SERVICE, now=lambda: now) as attempt:
                try:
                    events = self.fetch(*span)
                except CalendarAccessError as exc:
                    attempt.fail(exc)
                    self._failed(now, span, str(exc))
                    return True
                if not events and not self.ready():
                    attempt.fail(EMPTY_WEEK, freshness.WAITING)
                    self._failed(now, span, EMPTY_WEEK)
                    return True
                plan_range(store, self.profile, *span, now, fetch=lambda start, end: events)
                # Gezaehlt wie beim Absegnen: offene Aufgaben zu Terminen des Zeitraums.
                count = sum(task.status in (OPEN, IN_PROGRESS) for task in stored_plan(store, *span).tasks)
                attempt.detail = f"{tasks_text(count)} für {span_label(*span)}"
                fire(store, WEEK, week_key(span[0]), now, attempt.detail)
        finally:
            store.close()
        self.next_check, self.last_error = moment + CHECK_SECONDS, ""
        self.log(f"{now:%d.%m. %H:%M} Woche {span_label(*span)} vorgeplant: {tasks_text(count)}, wartet auf Freigabe.")
        if self.profile.watch_notify:
            self.notify(notice(count, *span), NOTICE_TITLE)
        return True

    def _settled(self, store: Store, now: datetime) -> None:
        """Nichts vorzuplanen: einen alten Fehlschlag (oder ``aus``) in der Frische aufraeumen."""
        state = freshness.find(freshness.read_all(store), freshness.PLAN, freshness.SERVICE)
        if state is None or state.ok:
            return
        span = week_in_question(now, store, self.profile.plan_auto_at)
        detail = f"Woche {span_label(*span)} schon geplant" if span else "nichts vorzuplanen"
        freshness.record_ok(store, freshness.PLAN, freshness.SERVICE, now, detail)
        self.last_error = ""

    def _failed(self, now: datetime, span: tuple[date, date], text: str) -> None:
        # Dieselbe Stoerung nicht alle 15 Minuten wiederholen.
        if text != self.last_error:
            self.log(f"{now:%d.%m. %H:%M} Woche {span_label(*span)} nicht vorgeplant: {text} Neuer Versuch in 15 Minuten.")
        self.last_error = text
