"""Tests fuer die Kalenderwache: Zeitpunkt des Abgleichs, Meldungen, Dienstbeschreibung."""

import dataclasses
import gc
import importlib.util
import plistlib
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from local_agents import calendar_events, freshness, triggers, watch
from local_agents.asana_mirror import Mirror
from local_agents.asana_source import AsanaAccessError
from local_agents.calendar_events import CalendarAccessError, Event
from local_agents.planner_agent import plan_events
from local_agents.profile import Context, Profile, ProfileError
from local_agents.store import Store

PROFILE = Profile(
    contexts=(Context("intern", "intern", "Intern", domains=frozenset({"beispiel.de"})),)
)
START, END = date(2026, 11, 16), date(2026, 11, 22)
NOW = datetime(2026, 11, 16, 8, 0)


def meeting(day: int, clock: str, title: str, uid: str = "") -> Event:
    hour, minute = map(int, clock.split(":"))
    start = datetime(2026, 11, day, hour, minute)
    return Event(
        start,
        start + timedelta(minutes=30),
        title,
        organizer_domain="beispiel.de",
        attendee_domains=("beispiel.de", "beispiel.de"),
        uid=uid or title,
    )


class TestWatcher(unittest.TestCase):
    def setUp(self) -> None:
        self.time = 0.0
        self.runs = 0
        self.watcher = watch.Watcher(self.count, lambda: self.time, quiet=5, fallback=100)

    def count(self) -> None:
        self.runs += 1

    def at(self, moment: float) -> bool:
        self.time = moment
        return self.watcher.tick()

    def test_syncs_once_at_start(self) -> None:
        self.assertTrue(self.at(0))
        self.assertFalse(self.at(1))
        self.assertEqual(self.runs, 1)

    def test_waits_for_quiet_after_a_burst_of_changes(self) -> None:
        self.at(0)
        for moment in (10, 12, 14):
            self.time = moment
            self.watcher.changed()
            self.assertFalse(self.watcher.tick())
        self.assertFalse(self.at(18))
        self.assertTrue(self.at(19))
        self.assertFalse(self.at(30))
        self.assertEqual(self.runs, 2)

    def test_syncs_again_after_the_fallback_interval(self) -> None:
        self.at(0)
        self.assertFalse(self.at(99))
        self.assertTrue(self.at(100))
        self.assertFalse(self.at(150))
        self.assertTrue(self.at(200))

    def test_again_syncs_at_the_given_time_without_a_change(self) -> None:
        self.at(0)
        self.watcher.again(30)
        self.assertFalse(self.at(29))
        self.assertTrue(self.at(30))
        self.assertFalse(self.at(31))  # nur einmal
        self.watcher.again()
        self.assertTrue(self.at(31))
        self.assertEqual(self.runs, 3)


class TestWake(unittest.TestCase):
    def test_a_jump_of_the_wall_clock_means_sleep(self) -> None:
        self.assertEqual(watch.slept(100.0, 130.0), 0.0)  # Schwankung, kein Schlaf
        self.assertEqual(watch.slept(100.0, 100.0 + 9 * 3600), 9 * 3600)
        self.assertEqual(watch.slept(100.0, 100.0 - 3600), 0.0)  # Uhr zurueckgestellt

    def test_check_measures_since_the_last_call(self) -> None:
        clocks = {"wall": 1000.0, "mono": 10.0}
        wake = watch.Wake(lambda: clocks["wall"], lambda: clocks["mono"])
        clocks["wall"] += 5
        clocks["mono"] += 5
        self.assertEqual(wake.check(), 0.0)
        clocks["wall"] += 9 * 3600 + 40 * 60  # die Laufzeituhr steht im Ruhezustand
        self.assertEqual(wake.check(), 9 * 3600 + 40 * 60)
        self.assertEqual(wake.check(), 0.0)

    def test_duration_text(self) -> None:
        self.assertEqual(watch.duration_text(9 * 3600 + 40 * 60 + 12), "9 Std 40 Min")
        self.assertEqual(watch.duration_text(25 * 60), "25 Min")


class FakeKit:
    """Ersatz fuer EventKit: Freigabestatus und Antwort von macOS auf die Anfrage."""

    EKEntityTypeEvent = 0

    def __init__(self, status: int, granted: bool = False, error=None, answers: bool = True) -> None:
        kit = self

        class EKEventStore:
            @staticmethod
            def authorizationStatusForEntityType_(entity: int) -> int:
                return kit.status

        self.EKEventStore = EKEventStore
        self.status, self.granted, self.error, self.answers = status, granted, error, answers
        self.requests = 0

    def store(self):
        kit = self

        class Store:
            def requestFullAccessToEventsWithCompletion_(self, handler) -> None:
                kit.requests += 1
                if kit.answers:
                    handler(kit.granted, kit.error)

        return Store()


class FakeNSError:
    def localizedDescription(self) -> str:
        return "Zugriff abgelehnt"

    def domain(self) -> str:
        return "EKErrorDomain"

    def code(self) -> int:
        return 29


class TestCalendarAccess(unittest.TestCase):
    def check(self, kit: FakeKit) -> str:
        try:
            calendar_events._request_access(kit, kit.store(), wait=0.01)
        except CalendarAccessError as exc:
            return str(exc)
        return ""

    def test_granted_access_asks_macos_nothing(self) -> None:
        kit = FakeKit(calendar_events.FULL_ACCESS)
        self.assertEqual(self.check(kit), "")
        self.assertEqual(kit.requests, 0)

    def test_denied_access_names_the_status_without_asking(self) -> None:
        kit = FakeKit(calendar_events.DENIED)
        text = self.check(kit)
        self.assertTrue(text.startswith("Kein Zugriff auf den Kalender."))
        self.assertTrue(text.endswith("Die Freigabe ist verweigert."))
        self.assertEqual(kit.requests, 0)
        self.assertIn("„Vollzugriff“", self.check(FakeKit(calendar_events.WRITE_ONLY)))

    def test_open_question_is_asked_once(self) -> None:
        kit = FakeKit(calendar_events.NOT_DETERMINED, granted=True)
        self.assertEqual(self.check(kit), "")
        self.assertEqual(kit.requests, 1)

    def test_refusal_carries_the_reason_from_macos(self) -> None:
        text = self.check(FakeKit(calendar_events.NOT_DETERMINED, error=FakeNSError()))
        self.assertTrue(text.startswith("Kein Zugriff auf den Kalender."))
        self.assertTrue(text.endswith("macOS meldet: Zugriff abgelehnt (EKErrorDomain 29)."))
        self.assertEqual(self.check(FakeKit(calendar_events.NOT_DETERMINED, answers=False)), "Keine Antwort auf die Kalenderfreigabe.")

    @unittest.skipUnless(importlib.util.find_spec("objc"), "nur mit PyObjC")
    def test_released_frees_what_the_block_autoreleases(self) -> None:
        # Ohne eigenen Pool gibt ein Python-Prozess ohne Cocoa-Oberflaeche solche
        # Objekte nie frei; so wuchs die Wache mit jedem Kalenderabruf.
        from Foundation import NSArray

        probe = pool_probe()
        before = len(FREED)
        with calendar_events.released():
            for _ in range(3):
                self.assertEqual(len(NSArray.arrayWithObject_(probe.alloc().init())), 1)
        gc.collect()
        self.assertEqual(len(FREED) - before, 3)


FREED: list[int] = []


def pool_probe():
    """Objective-C-Klasse, die ihre Freigabe in FREED vermerkt (einmal je Prozess angelegt)."""
    import objc
    from Foundation import NSObject

    try:
        return objc.lookUpClass("LocalAgentsPoolProbe")
    except objc.nosuchclass_error:
        pass

    class LocalAgentsPoolProbe(NSObject):
        def dealloc(self) -> None:
            FREED.append(1)
            objc.super(LocalAgentsPoolProbe, self).dealloc()

    return LocalAgentsPoolProbe


class TestReporter(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "agents.db"
        store = Store(self.path)
        plan_events([meeting(17, "10:00", "Review", uid="r")], PROFILE, store, START, END)
        store.mark_planned(START, END)
        store.close()
        self.events = [meeting(17, "10:00", "Review", uid="r")]
        self.notes: list[tuple[str, str]] = []
        self.said: list[str] = []
        self.log: list[str] = []

    def reporter(self, profile: Profile = PROFILE, fetch=None) -> watch.Reporter:
        return watch.Reporter(
            profile,
            open_store=lambda: Store(self.path),
            fetch=fetch or (lambda start, end: self.events),
            notify=lambda text, title: self.notes.append((title, text)),
            speak=lambda text, profile: self.said.append(text),
            log=self.log.append,
            now=lambda: NOW,
        )

    def test_silent_without_changes(self) -> None:
        self.assertEqual(self.reporter()(), watch.READ)
        self.assertEqual((self.notes, self.said, self.log), ([], [], []))

    def test_says_what_the_calendar_delivered(self) -> None:
        self.assertIsNone(self.reporter(dataclasses.replace(PROFILE, sync_enabled=False))())  # nicht gefragt
        self.events = []
        self.assertEqual(self.reporter()(), watch.EMPTY)  # leer, obwohl ein Termin bekannt ist
        # Ohne bekannte Termine ist ein leerer Kalender in Ordnung.
        self.path = self.path.with_name("leer.db")
        store = Store(self.path)
        store.mark_planned(START, END)
        store.close()
        self.assertEqual(self.reporter()(), watch.READ)

    def test_moved_meeting_is_notified_with_numbers_and_logged_with_the_title(self) -> None:
        self.events = [meeting(19, "14:00", "Review", uid="r")]
        self.reporter()()
        # Die Mitteilung nennt nur Zahlen (Entscheidung 4), der Titel steht nur im Protokoll.
        self.assertEqual(self.notes, [("Kalender abgeglichen", "1 Termin verschoben, 1 Aufgabe angepasst.")])
        self.assertEqual(self.said, [])
        self.assertTrue(self.log[0].startswith("16.11. 08:00 Kalender abgeglichen: 1 Termin verschoben"))
        self.assertIn("verschoben: Review von Di 17.11. 10:00 auf Do 19.11. 14:00", self.log[1])
        store = Store(self.path)
        self.addCleanup(store.close)
        self.assertEqual(store.tasks()[0].title, "Vorbereitung: Review (Do 19.11. 14:00)")

    def test_speaks_only_when_the_profile_says_so(self) -> None:
        self.events = [meeting(19, "14:00", "Review", uid="r")]
        self.reporter(dataclasses.replace(PROFILE, watch_speak=True, watch_notify=False))()
        self.assertEqual(self.notes, [])
        self.assertEqual(self.said, ["Dein Kalender hat sich geändert: 1 Termin verschoben, 1 Aufgabe angepasst."])
        self.assertNotIn("Review", " ".join(self.said))

    def test_empty_calendar_is_logged_and_left_to_the_service(self) -> None:
        self.events = []
        reporter = self.reporter()
        self.assertEqual(reporter(), watch.EMPTY)
        reporter()
        self.assertEqual(self.notes, [])
        self.assertEqual(len(self.log), 2)
        self.assertIn("liefert keine Termine", self.log[0])

    def test_lost_access_is_logged_and_left_to_the_service(self) -> None:
        def broken(start: date, end: date) -> list[Event]:
            raise CalendarAccessError("Kein Zugriff auf den Kalender.")

        reporter = self.reporter(fetch=broken)
        self.assertEqual(reporter(), watch.UNREADABLE)
        reporter()
        self.assertEqual(self.notes, [])
        self.assertEqual(len(self.log), 2)
        self.assertIn("Kein Zugriff auf den Kalender.", self.log[0])

    def test_locked_database_is_skipped(self) -> None:
        def locked() -> Store:
            raise sqlite3.OperationalError("database is locked")

        reporter = self.reporter()
        reporter.open_store = locked
        reporter()
        self.assertIn("übersprungen", self.log[0])


class TestAsanaSync(unittest.TestCase):
    def setUp(self) -> None:
        self.time = 0.0
        self.logged: list[str] = []
        self.calls = 0
        self.exists = True
        self.fail = ""
        self.tasks = [{"gid": "1", "name": "Angebot prüfen", "modified_at": "2026-11-19T08:00:00.000Z"}]
        self.mirror_db = tempfile.NamedTemporaryFile(suffix=".db")
        self.addCleanup(self.mirror_db.close)
        self.asana = watch.AsanaSync(
            Profile(asana_sync_minutes=30),
            self.logged.append,
            connect=lambda: self.transport,
            clock=lambda: self.time,
            now=lambda: datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc) + timedelta(seconds=self.time),
            exists=lambda: self.exists,
            open_mirror=lambda: Mirror(self.mirror_db.name),
        )

    def transport(self, path: str, params: dict) -> dict:
        self.calls += 1
        if isinstance(self.fail, BaseException):
            raise self.fail
        if self.fail:
            raise AsanaAccessError(self.fail)
        if path == "/users/me":
            return {"data": {"gid": "111", "workspaces": [{"gid": "ws"}]}}
        if path == "/tasks":
            return {"data": self.tasks}
        return {"data": []}

    def at(self, moment: float) -> bool:
        self.time = moment
        return self.asana.tick()

    def test_syncs_at_start_and_then_every_interval(self) -> None:
        self.assertTrue(self.at(0))
        self.assertEqual(len(self.logged), 1)
        self.assertTrue(self.logged[0].endswith("Asana: Voller Abgleich: 1 neu, 0 geändert, 0 unverändert, 0 entfernt."))
        self.assertFalse(self.at(1799))
        self.assertTrue(self.at(1800))
        self.assertEqual(len(self.logged), 1)  # nichts geaendert, nichts zu melden
        mirror = Mirror(self.mirror_db.name)
        self.addCleanup(mirror.close)
        self.assertEqual([task.name for task in mirror.tasks()], ["Angebot prüfen"])

    def test_no_mirror_no_sync_and_zero_switches_it_off(self) -> None:
        self.exists = False
        self.assertFalse(self.at(0))
        self.assertEqual(self.calls, 0)
        self.exists = True
        self.asana.profile = Profile(asana_sync_minutes=0)
        self.assertFalse(self.at(5000))
        self.assertEqual(self.calls, 0)

    def test_the_same_failure_is_logged_once(self) -> None:
        self.fail = "Asana nicht erreichbar: kein Netz"
        self.assertTrue(self.at(0))
        self.assertTrue(self.at(1800))
        self.assertEqual(len(self.logged), 1)
        self.assertTrue(self.logged[0].endswith("Asana nicht abgeglichen: Asana nicht erreichbar: kein Netz"))
        self.fail = ""
        self.assertTrue(self.at(3600))
        self.assertEqual(len(self.logged), 2)

    def test_network_errors_are_retried_sooner_up_to_the_interval(self) -> None:
        self.fail = AsanaAccessError("Asana nicht erreichbar: [Errno 54] Connection reset by peer", transient=True)
        attempts = [moment for moment in range(0, 6000, 60) if self.at(moment)]
        # 5, 10, 20 Minuten, dann nicht laenger als sync_minutes (30)
        self.assertEqual(attempts, [0, 300, 900, 2100, 3900, 5700])
        self.assertEqual(len(self.logged), 1)
        self.fail = ""
        self.assertTrue(self.at(7500))
        self.assertFalse(self.at(7500 + 1799))  # nach Erfolg wieder der normale Abstand
        self.assertTrue(self.at(7500 + 1800))

    def test_rejected_token_waits_the_full_interval(self) -> None:
        self.fail = AsanaAccessError("Asana lehnt das Token ab (abgelaufen oder falsch). (HTTP 401 bei /users/me)")
        self.assertTrue(self.at(0))
        self.assertFalse(self.at(300))
        self.assertTrue(self.at(1800))

    def test_waking_up_syncs_after_the_grace_period(self) -> None:
        self.assertTrue(self.at(0))
        self.time = 600
        self.asana.wake(45)
        self.assertFalse(self.at(644))
        self.assertTrue(self.at(645))
        self.assertFalse(self.at(645 + 1799))
        self.assertTrue(self.at(645 + 1800))

    def test_raw_connection_reset_does_not_end_the_tick(self) -> None:
        self.fail = ConnectionResetError(54, "Connection reset by peer")
        self.assertTrue(self.at(0))
        self.assertTrue(self.logged[0].endswith("Asana nicht abgeglichen: Asana nicht erreichbar: [Errno 54] Connection reset by peer"))
        self.assertTrue(self.at(300))
        self.assertEqual(len(self.logged), 1)

    def test_every_attempt_is_recorded_as_the_service(self) -> None:
        store = Store(":memory:")
        self.addCleanup(store.close)
        self.asana.open_store = lambda: store
        store.close = lambda: None  # dieselbe Verbindung fuer alle Eintraege

        def row() -> freshness.State:
            return freshness.find(freshness.read_all(store), freshness.ASANA, freshness.SERVICE)

        self.at(0)
        self.assertEqual((row().ok, row().detail), (True, "Voller Abgleich: 1 neu, 0 geändert, 0 unverändert, 0 entfernt."))
        self.fail = ConnectionResetError(54, "Connection reset by peer")
        self.at(1800)
        self.assertEqual((row().error_kind, row().failures), ("offline", 1))
        self.fail = AsanaAccessError("Asana lehnt das Token ab (abgelaufen oder falsch). (HTTP 401 bei /users/me)")
        self.at(2100)
        self.assertEqual((row().error_kind, row().failures), ("zugang", 2))
        self.assertIsNotNone(row().last_ok)

    def test_without_a_store_nothing_is_recorded(self) -> None:
        self.assertIsNone(self.asana.open_store)  # Tests schreiben nie in die echte Datenbank
        self.assertTrue(self.at(0))


DENIED = "Kein Zugriff auf den Kalender. Die Freigabe ist verweigert."


class FakeCalendar:
    """Beobachtung und Abruf ohne EventKit; ``denied`` schaltet die Freigabe ab,
    ``failure`` laesst das Lesen mit einem anderen Fehler scheitern."""

    def __init__(self, events: list[Event]) -> None:
        self.events = events
        self.denied = False
        self.failure: Exception | None = None
        self.opened: list[str] = []
        self.closed: list[str] = []
        self.reads = self.watches = 0

    def watch(self, on_change) -> str:
        self.watches += 1
        if self.denied:
            raise CalendarAccessError(DENIED)
        self.opened.append(f"store{len(self.opened) + 1}")
        return self.opened[-1]

    def read(self, start: date, end: date) -> list[Event]:
        self.reads += 1
        if self.denied:
            raise CalendarAccessError(DENIED)
        if self.failure is not None:
            raise self.failure
        return self.events


class TestCalendar(unittest.TestCase):
    def setUp(self) -> None:
        self.time = 0.0
        self.fake = FakeCalendar([meeting(17, "10:00", "Review")])
        self.calendar = watch.Calendar(
            watch=self.fake.watch,
            unwatch=self.fake.closed.append,
            read=self.fake.read,
            clock=lambda: self.time,
            status=lambda: calendar_events.FULL_ACCESS,
        )

    def fetch_at(self, moment: float) -> str:
        self.time = moment
        try:
            self.calendar.fetch(START, END)
        except CalendarAccessError as exc:
            return str(exc)
        return ""

    def test_access_error_gets_a_new_store_and_a_second_try(self) -> None:
        self.assertTrue(self.calendar.open())
        answers = iter([CalendarAccessError(DENIED)])

        def flaky(start: date, end: date) -> list[Event]:
            error = next(answers, None)
            if error is not None:
                raise error
            return self.fake.events

        self.calendar.read = flaky
        self.assertEqual(self.calendar.fetch(START, END), self.fake.events)
        self.assertEqual((self.fake.opened, self.fake.closed), (["store1", "store2"], ["store1"]))
        self.assertEqual(self.calendar.failures, [])

    def test_lost_after_three_failures_over_ten_minutes_once_it_worked(self) -> None:
        self.calendar.open()
        self.assertEqual(self.fetch_at(0), "")
        self.fake.denied = True
        for moment in (60, 360):
            self.assertEqual(self.fetch_at(moment), DENIED)
            self.assertFalse(self.calendar.lost())
        self.assertEqual(self.fetch_at(659), DENIED)
        self.assertFalse(self.calendar.lost())  # drei Versuche, aber erst 599 Sekunden
        self.assertEqual(self.fetch_at(660), DENIED)
        self.assertTrue(self.calendar.lost())
        # je Fehlschlag ein neuer Store; scheitert schon der, kein zweites Lesen
        self.assertEqual((self.fake.reads, self.fake.watches), (5, 5))

    def test_never_lost_when_access_was_missing_from_the_start(self) -> None:
        self.fake.denied = True
        self.assertFalse(self.calendar.open())
        for moment in range(0, 7200, 300):
            self.fetch_at(moment)
        self.assertFalse(self.calendar.lost())

    def test_starts_watching_once_access_arrives(self) -> None:
        self.fake.denied = True
        self.assertFalse(self.calendar.open())
        self.assertEqual(self.calendar.problem, DENIED)
        self.fake.denied = False
        self.assertEqual(self.fetch_at(1800), "")
        self.assertEqual(self.fake.opened, ["store1"])

    def test_any_error_while_reading_counts_as_a_failure(self) -> None:
        self.calendar.open()
        self.fetch_at(0)
        self.fake.failure = RuntimeError("EventKit kaputt")
        self.time = 60
        with self.assertRaises(RuntimeError):  # geht weiter, damit der Guard den Traceback schreibt
            self.calendar.fetch(START, END)
        self.assertEqual(self.calendar.failures, [60])
        self.assertEqual(self.calendar.problem, "RuntimeError: EventKit kaputt")
        self.assertEqual(self.fake.opened, ["store1", "store2"])  # neuer Store, zweiter Versuch

    def test_empty_result_is_left_to_the_sync(self) -> None:
        self.calendar.open()
        self.fake.denied = True
        self.fetch_at(0)
        self.fake.denied = False
        self.fake.events = []
        self.assertEqual(self.fetch_at(60), "")
        # weder Erfolg noch Fehlschlag: Ob leer stimmt, weiss nur der Abgleich
        self.assertEqual((self.calendar.failures, self.calendar.worked), ([0.0], False))


class TestRestartMemory(unittest.TestCase):
    def test_round_trip_in_the_triggers_table_and_unreadable_database(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        opener = lambda: Store(folder / "agents.db")  # noqa: E731
        self.assertEqual(watch.read_restarts(opener), [])
        moment = datetime(2026, 11, 16, 8, 0, tzinfo=timezone.utc)
        watch.note_restart(opener, moment)
        watch.note_restart(opener, moment + timedelta(hours=1))
        self.assertEqual(watch.read_restarts(opener), [moment, moment + timedelta(hours=1)])
        store = opener()
        self.addCleanup(store.close)
        self.assertEqual([entry.name for entry in triggers.fired(store, "neustart")], ["neustart", "neustart"])

        def broken() -> Store:
            raise sqlite3.OperationalError("unable to open database file")

        self.assertEqual(watch.read_restarts(broken), [])
        watch.note_restart(broken, moment)  # ohne Gedaechtnis, aber ohne Absturz


class KeptOpen:
    """Eine offene Datenbank, die ``close`` nicht schliesst."""

    def __init__(self, store: Store) -> None:
        self.store = store

    def __getattr__(self, name: str):
        return getattr(self.store, name)

    def close(self) -> None:
        pass


class TestService(unittest.TestCase):
    """Die ganze Schleife mit nachgestellter Uhr, Kalender, Datenbank und Asana."""

    STEP = 30.0  # Sekunden je Runde

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        store = Store(self.folder / "agents.db")
        plan_events([meeting(17, "10:00", "Review", uid="r")], PROFILE, store, START, END)
        store.mark_planned(START, END)
        store.close()
        self.time = 0.0
        self.slept = 0.0  # so weit ist die Wanduhr der Laufzeituhr voraus
        self.fake = FakeCalendar([meeting(17, "10:00", "Review", uid="r")])
        self.notes: list[tuple[str, str]] = []
        self.logged: list[str] = []
        self.asana_calls = 0
        # Herzschlag, Frische und Neustarts ueber eine offene Verbindung: Ein Tag in Runden
        # zu 30 Sekunden oeffnete sonst die Datenbank 1440-mal.
        self.shared = Store(self.folder / "agents.db")
        self.addCleanup(self.shared.close)

    def now(self) -> datetime:
        return datetime(2026, 11, 16, 8, 0, tzinfo=timezone.utc) + timedelta(seconds=self.time)

    def kept_open(self) -> "KeptOpen":
        return KeptOpen(self.shared)

    def transport(self, path: str, params: dict) -> dict:
        self.asana_calls += 1
        if path == "/users/me":
            return {"data": {"gid": "111", "workspaces": [{"gid": "ws"}]}}
        return {"data": []}

    def service(
        self, profile: Profile = PROFILE, as_service: bool = True, status: int = calendar_events.FULL_ACCESS
    ) -> watch.Service:
        clock = lambda: self.time  # noqa: E731
        calendar = watch.Calendar(
            watch=self.fake.watch,
            unwatch=self.fake.closed.append,
            read=self.fake.read,
            clock=clock,
            status=lambda: status,  # nie das echte EventKit
        )
        reporter = watch.Reporter(
            profile,
            open_store=lambda: Store(self.folder / "agents.db"),
            notify=lambda text, title: self.notes.append((title, text)),
            speak=lambda text, profile: None,
            log=self.logged.append,
            now=lambda: NOW + timedelta(seconds=self.time),
        )
        asana = watch.AsanaSync(
            profile,
            self.logged.append,
            connect=lambda: self.transport,
            clock=clock,
            now=self.now,
            exists=lambda: True,
            open_mirror=lambda: Mirror(self.folder / "asana.db"),
        )
        return watch.Service(
            profile,
            calendar,
            reporter,
            asana,
            self.logged.append,
            notify=lambda text, title: self.notes.append((title, text)),
            clock=clock,
            wall=lambda: self.time + self.slept,
            now=self.now,
            wait=self.advance,
            load=lambda: profile,
            open_store=self.kept_open,
            as_service=as_service,
            pid=4711,
        )

    def open_store(self) -> Store:
        return Store(self.folder / "agents.db")

    def restarts(self) -> list[datetime]:
        return watch.read_restarts(self.open_store)

    def remember_restarts(self, *moments: datetime) -> None:
        for moment in moments:
            watch.note_restart(self.open_store, moment)

    def rows(self) -> list[freshness.State]:
        store = self.open_store()
        try:
            return freshness.read_all(store)
        finally:
            store.close()

    def advance(self, seconds: float) -> None:
        self.time += self.STEP

    def run_until(self, service: watch.Service, seconds: float) -> int | None:
        while self.time < seconds:
            code = service.step()
            if code is not None:
                return code
        return None

    def test_lost_access_restarts_the_watch_with_one_notice(self) -> None:
        service = self.service()
        service.start()
        self.assertIsNone(self.run_until(service, 60))
        self.fake.denied = True
        # Abgleich nach 30 Minuten scheitert, dann alle 5 Minuten; nach 10 Minuten ist Schluss.
        self.assertEqual(self.run_until(service, 4 * 3600), watch.EXIT_RESTART)
        self.assertEqual(self.time, 1800 + 600 + self.STEP)
        self.assertEqual(self.notes, [("Kalenderwache", watch.LOST_NOTICE)])
        self.assertEqual(self.restarts(), [self.now()])
        self.assertTrue(any("Kalenderzugriff verloren: " + DENIED in line for line in self.logged))
        self.assertEqual(self.fake.watches, 1 + 3)  # je Fehlschlag ein neuer Store

    def test_empty_calendar_after_success_restarts_the_watch(self) -> None:
        # So kann ein gestoerter Zugriff aussehen, seit bei erteilter Freigabe nicht mehr gefragt wird:
        # kein Fehler, nur keine Termine.
        service = self.service()
        service.start()
        self.run_until(service, 60)
        self.fake.events = []
        self.assertEqual(self.run_until(service, 4 * 3600), watch.EXIT_RESTART)
        self.assertEqual(self.time, 1800 + 600 + self.STEP)
        self.assertEqual(self.notes, [("Kalenderwache", watch.LOST_NOTICE)])  # nur die eine
        self.assertTrue(any("Kalenderzugriff verloren: Der Kalender liefert keine Termine." in line for line in self.logged))
        disturbed = [line for line in self.logged if "Kalender gestört" in line]
        self.assertEqual(len(disturbed), 2)
        self.assertTrue(
            disturbed[0].endswith("Kalender gestört, Fehlschlag 1 in Folge (Freigabe: Vollzugriff). Neuer Versuch in 5 Minuten.")
        )

    def test_unexpected_read_error_after_success_restarts_the_watch(self) -> None:
        service = self.service()
        service.start()
        self.run_until(service, 60)
        self.fake.failure = RuntimeError("EventKit kaputt")
        self.assertEqual(self.run_until(service, 4 * 3600), watch.EXIT_RESTART)
        self.assertEqual(self.time, 1800 + 600 + self.STEP)
        self.assertEqual(len([line for line in self.logged if "Traceback" in line]), 1)
        self.assertTrue(any("Kalenderzugriff verloren: RuntimeError: EventKit kaputt" in line for line in self.logged))

    def test_calendar_that_works_again_is_not_lost(self) -> None:
        service = self.service()
        service.start()
        self.run_until(service, 60)
        self.fake.events = []
        self.run_until(service, 1800 + 300 + self.STEP)  # zwei Fehlschlaege
        self.fake.events = [meeting(17, "10:00", "Review", uid="r")]
        self.assertIsNone(self.run_until(service, 4 * 3600))
        self.assertEqual(service.calendar.failures, [])

    def test_further_restarts_in_the_window_are_silent(self) -> None:
        self.remember_restarts(self.now() - timedelta(hours=1))
        service = self.service()
        service.start()
        self.run_until(service, 60)
        self.fake.denied = True
        self.assertEqual(self.run_until(service, 4 * 3600), watch.EXIT_RESTART)
        self.assertEqual(self.notes, [])
        self.assertEqual(len(self.restarts()), 2)

    def test_after_three_restarts_the_watch_runs_on_without_calendar(self) -> None:
        self.remember_restarts(*(self.now() - timedelta(hours=hours) for hours in (3, 2, 1)))
        service = self.service()
        service.start()
        self.run_until(service, 60)
        self.fake.denied = True
        calls = self.asana_calls
        self.assertIsNone(self.run_until(service, 3 * 3600))
        given_up = [line for line in self.logged if "bleibt verloren" in line]
        self.assertEqual(len(given_up), 1)
        self.assertGreater(self.asana_calls, calls)
        # Jetzt muss der Nutzer handeln: eine Mitteilung, auch wenn die Neustarts still waren.
        self.assertEqual(self.notes, [("Kalenderwache", watch.CAPPED_NOTICE)])
        # Ist der aelteste Neustart aus dem Zeitfenster gefallen, darf die Wache wieder neu starten.
        self.assertEqual(self.run_until(service, 6 * 3600), watch.EXIT_RESTART)
        self.assertGreater(self.time, 3 * 3600)

    def test_in_the_foreground_lost_access_does_not_end_the_watch(self) -> None:
        service = self.service(as_service=False)
        service.start()
        self.run_until(service, 60)
        self.fake.denied = True
        calls = self.asana_calls
        self.assertIsNone(self.run_until(service, 6 * 3600))
        lost = [line for line in self.logged if "Kalenderzugriff verloren" in line]
        self.assertEqual(len(lost), 1)
        self.assertIn("Neu starten hilft: im Terminal Strg+C und neu aufrufen", lost[0])
        self.assertEqual(self.restarts(), [])  # verbraucht keine Neustarts des Dienstes
        self.assertEqual(self.notes, [])
        self.assertGreater(self.asana_calls, calls)

    def test_missing_access_at_start_keeps_asana_running(self) -> None:
        self.fake.denied = True
        service = self.service()
        service.start()
        self.assertEqual(self.notes, [("Kalenderwache", DENIED)])
        self.assertIsNone(self.run_until(service, 2 * 3600))
        self.assertGreater(self.asana_calls, 0)
        self.assertEqual(len(self.notes), 1)
        self.assertTrue(self.logged[0].endswith(f"{DENIED} Neuer Versuch alle 30 Minuten."))
        self.assertTrue(self.logged[1].endswith("Kalenderwache läuft."))
        # Freigabe kommt: Der naechste Abgleich liest und beobachtet ab jetzt.
        self.fake.denied = False
        self.run_until(service, 3 * 3600)
        self.assertEqual(self.fake.opened, ["store1"])

    def test_unreadable_calendar_is_notified_once_also_after_the_start(self) -> None:
        # Beobachten geht, Lesen nicht: keine Mitteilung beim Start, eine beim ersten Abruf.
        service = self.service()
        service.start()
        self.assertEqual(self.notes, [])
        self.fake.failure = CalendarAccessError(DENIED)
        self.assertIsNone(self.run_until(service, 24 * 3600))
        self.assertEqual(self.notes, [("Kalenderwache", DENIED)])

    def test_calendar_switched_on_later_without_access_is_notified_once(self) -> None:
        service = self.service(dataclasses.replace(PROFILE, sync_enabled=False))
        service.start()
        self.fake.denied = True
        service.load = lambda: PROFILE  # Abgleich im Profil eingeschaltet
        self.assertIsNone(self.run_until(service, 24 * 3600))
        self.assertEqual(self.notes, [("Kalenderwache", DENIED)])

    def test_empty_calendar_from_the_start_is_notified_once(self) -> None:
        self.fake.events = []  # etwa das Konto nach der Anmeldung noch nicht geladen
        service = self.service()
        service.start()
        self.assertIsNone(self.run_until(service, 24 * 3600))
        self.assertEqual(self.notes, [("Kalenderwache", watch.EMPTY_PROBLEM)])

    def test_notify_off_keeps_calendar_problems_in_the_log(self) -> None:
        self.fake.denied = True
        quiet = dataclasses.replace(PROFILE, watch_notify=False)
        service = self.service(quiet)
        service.start()
        self.assertIsNone(self.run_until(service, 3600))
        self.assertEqual(self.notes, [])
        self.assertTrue(self.logged[0].endswith(f"{DENIED} Neuer Versuch alle 30 Minuten."))

    def test_waking_up_syncs_calendar_at_once_and_asana_after_the_grace(self) -> None:
        service = self.service()
        service.start()
        self.run_until(service, 120)
        reads, calls = self.fake.reads, self.asana_calls
        self.slept += 9 * 3600 + 40 * 60
        service.step()
        self.assertTrue(self.logged[-1].endswith("Aufgewacht nach 9 Std 40 Min."))
        self.assertEqual((self.fake.reads, self.asana_calls), (reads + 1, calls))
        service.step()  # 30 Sekunden: Asana wartet noch auf das Netz
        self.assertEqual(self.asana_calls, calls)
        service.step()
        self.assertGreater(self.asana_calls, calls)
        self.assertEqual(self.fake.reads, reads + 1)

    def test_switched_off_calendar_keeps_asana_running(self) -> None:
        service = self.service(dataclasses.replace(PROFILE, sync_enabled=False))
        service.start()
        self.assertIsNone(self.run_until(service, 3600))
        self.assertEqual((self.fake.reads, self.fake.opened), (0, []))
        self.assertGreater(self.asana_calls, 0)
        self.assertIn("sync = false", self.logged[0])

    def test_heartbeat_every_minute_and_freshness_of_both_sources(self) -> None:
        service = self.service()
        service.start()
        self.run_until(service, 30)
        beat = freshness.find(self.rows(), freshness.HEARTBEAT, freshness.SERVICE)
        self.assertEqual((beat.detail, beat.last_ok), ("PID 4711", self.now()))
        self.run_until(service, 60)  # 30 Sekunden spaeter: noch kein neuer Herzschlag
        self.assertEqual(freshness.find(self.rows(), freshness.HEARTBEAT, freshness.SERVICE).last_ok, beat.last_ok)
        self.run_until(service, 90)  # eine Minute nach dem ersten
        self.assertEqual(freshness.find(self.rows(), freshness.HEARTBEAT, freshness.SERVICE).last_ok, self.now())
        calendar = freshness.find(self.rows(), freshness.CALENDAR, freshness.SERVICE)
        asana = freshness.find(self.rows(), freshness.ASANA, freshness.SERVICE)
        self.assertEqual((calendar.ok, calendar.detail), (True, "keine Änderungen"))
        self.assertTrue(asana.ok)
        self.assertIsNone(freshness.find(self.rows(), freshness.CALENDAR, freshness.TERMINAL))

    def test_heartbeat_goes_on_during_a_long_asana_sync(self) -> None:
        # Jede Anfrage an Asana dauert 100 Sekunden; ohne Herzschlag dazwischen hielte watch status den Dienst fuer tot.
        transport = self.transport

        def slow(path: str, params: dict) -> dict:
            self.time += 100
            return transport(path, params)

        self.transport = slow
        service = self.service()
        service.start()
        service.step()
        calls = self.asana_calls
        self.assertGreaterEqual(calls, 3)
        beat = freshness.find(self.rows(), freshness.HEARTBEAT, freshness.SERVICE)
        # Der letzte Herzschlag kam vor der letzten Anfrage, nicht beim Start der Runde.
        self.assertEqual(beat.last_ok, self.now() - timedelta(seconds=100))

    def test_heartbeat_in_the_foreground_says_so(self) -> None:
        service = self.service(as_service=False)
        service.start()
        self.run_until(service, 30)
        beat = freshness.find(self.rows(), freshness.HEARTBEAT, freshness.SERVICE)
        self.assertEqual(beat.detail, "PID 4711, im Vordergrund")

    def test_missing_access_and_switched_off_calendar_are_recorded(self) -> None:
        self.fake.denied = True
        service = self.service()
        service.start()
        self.run_until(service, 30)
        self.assertEqual(freshness.find(self.rows(), freshness.CALENDAR, freshness.SERVICE).error_kind, "zugang")
        self.time = 0.0
        service = self.service(dataclasses.replace(PROFILE, sync_enabled=False))
        service.start()
        self.run_until(service, 30)
        self.assertEqual(freshness.find(self.rows(), freshness.CALENDAR, freshness.SERVICE).error_kind, "aus")

    def test_missing_access_shows_even_when_nothing_is_planned(self) -> None:
        # Frisch eingerichtet, nichts geplant: Der Abgleich fragt den Kalender nicht, die Freigabe schon.
        with self.shared.db:
            self.shared.db.execute("DELETE FROM tasks")
            self.shared.db.execute("DELETE FROM events")
            self.shared.db.execute("DELETE FROM planned_days")
        service = self.service(dataclasses.replace(PROFILE, plan_auto=False), status=calendar_events.DENIED)
        service.start()
        self.run_until(service, 30)
        calendar = freshness.find(self.rows(), freshness.CALENDAR, freshness.SERVICE)
        self.assertEqual((calendar.error_kind, self.fake.reads), ("zugang", 0))
        service = self.service(dataclasses.replace(PROFILE, plan_auto=False))
        service.start()
        self.run_until(service, 60)
        calendar = freshness.find(self.rows(), freshness.CALENDAR, freshness.SERVICE)
        self.assertEqual((calendar.ok, calendar.detail, self.fake.reads), (True, "nicht gelesen, noch nichts geplant", 0))

    def test_pre_plans_next_week_on_friday_in_the_main_loop(self) -> None:
        self.fake.events = [meeting(17, "10:00", "Review", uid="r"), meeting(24, "10:00", "Planung Kunde", uid="p")]
        service = self.service()
        service.planner.now = lambda: datetime(2026, 11, 20, 13, 5) + timedelta(seconds=self.time)
        service.start()
        self.assertIsNone(self.run_until(service, 3600))
        plans = [(title, text) for title, text in self.notes if title == "Wochenplan"]
        self.assertEqual(len(plans), 1)
        self.assertTrue(plans[0][1].startswith("Wochenplan liegt bereit: 1 Aufgabe für 23.11.–29.11. · absegnen"))
        self.assertNotIn("Planung Kunde", plans[0][1])
        self.assertEqual(freshness.find(self.rows(), freshness.PLAN, freshness.SERVICE).detail, "1 Aufgabe für 23.11.–29.11.")
        self.assertIn(date(2026, 11, 24), self.shared.planned_days(date(2026, 11, 23)))

    def test_unexpected_error_in_the_calendar_does_not_stop_asana(self) -> None:
        service = self.service()

        def broken() -> Store:
            raise RuntimeError("kaputt")

        service.reporter.open_store = broken
        service.start()
        self.assertIsNone(self.run_until(service, 120))
        self.assertTrue(any("Kalenderabgleich fehlgeschlagen, die Wache läuft weiter" in line for line in self.logged))
        self.assertGreater(self.asana_calls, 0)


class TestRetryMinutes(unittest.TestCase):
    def test_doubles_and_stops_at_the_interval(self) -> None:
        self.assertEqual([watch.retry_minutes(n, 30) for n in range(6)], [30, 5, 10, 20, 30, 30])
        self.assertEqual(watch.retry_minutes(1, 3), 3)


class TestGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.logged: list[str] = []
        self.guard = watch.Guard(self.logged.append, now=lambda: NOW)

    def test_unexpected_error_is_logged_with_traceback_once(self) -> None:
        def broken() -> None:
            raise RuntimeError("kaputt")

        self.guard("Kalenderabgleich", broken)
        self.guard("Kalenderabgleich", broken)
        self.assertEqual(len(self.logged), 2)
        self.assertTrue(self.logged[0].startswith("16.11. 08:00 Kalenderabgleich fehlgeschlagen, die Wache läuft weiter:\n"))
        self.assertIn("Traceback (most recent call last)", self.logged[0])
        self.assertIn("RuntimeError: kaputt", self.logged[0])
        self.assertEqual(self.logged[1], "16.11. 08:00 Kalenderabgleich fehlgeschlagen: RuntimeError: kaputt")

    def test_job_runs_normally_and_ctrl_c_still_stops(self) -> None:
        ran: list[int] = []
        self.guard("Asana-Abgleich", lambda: ran.append(1))
        self.assertEqual((ran, self.logged), ([1], []))

        def interrupted() -> None:
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.guard("Asana-Abgleich", interrupted)


class TestLaunchAgent(unittest.TestCase):
    def launchctl(self, loaded_for: int, failing: int):
        """Nachgebautes launchctl: Der Dienst bleibt nach bootout noch ``loaded_for`` Abfragen geladen,
        und die ersten ``failing`` Ladeversuche scheitern."""
        state = {"loaded": loaded_for, "failing": failing}
        calls: list[str] = []

        def run(*args: str) -> subprocess.CompletedProcess:
            calls.append(args[0])
            code = 0
            if args[0] == "print":
                code = 0 if state["loaded"] > 0 else 113
                state["loaded"] -= 1
            elif args[0] == "bootstrap" and state["failing"] > 0:
                state["failing"] -= 1
                code = 5
            return subprocess.CompletedProcess(args, code, "", "Bootstrap failed: 5: Input/output error" if code == 5 else "")

        return run, calls

    def test_restart_waits_until_the_old_service_is_gone(self) -> None:
        run, calls = self.launchctl(loaded_for=2, failing=1)
        waits: list[float] = []
        result = watch.restart(run, "gui/501", "/tmp/x.plist", sleep=waits.append)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(calls, ["bootout", "print", "print", "print", "bootstrap", "bootstrap"])
        self.assertEqual(waits, [0.5, 0.5, 1.0])

    def test_restart_gives_up_with_the_error_of_launchd(self) -> None:
        run, calls = self.launchctl(loaded_for=0, failing=99)
        result = watch.restart(run, "gui/501", "/tmp/x.plist", sleep=lambda seconds: None, attempts=3)
        self.assertEqual((result.returncode, calls.count("bootstrap")), (5, 4))
        self.assertIn("Input/output error", result.stderr)

    def test_plist_runs_the_watcher_with_this_python(self) -> None:
        plist = watch.agent_plist("/pfad/.venv/bin/python", Path("/pfad"), {"LOCAL_AGENTS_DB": "/x.db", "HOME": "/h"})
        self.assertEqual(plist["Label"], "local-agents.watch")
        self.assertEqual(plist["ProgramArguments"], ["/pfad/.venv/bin/python", "-m", "local_agents.watch", "dienst"])
        self.assertEqual(plist["WorkingDirectory"], "/pfad")
        self.assertEqual(plist["EnvironmentVariables"], {"LOCAL_AGENTS_DB": "/x.db"})
        self.assertEqual(plist["KeepAlive"], {"SuccessfulExit": False})

    def test_restart_exit_is_restarted_but_not_in_a_tight_loop(self) -> None:
        plist = watch.agent_plist("python", Path("/pfad"), {})
        self.assertNotEqual(watch.EXIT_RESTART, 0)  # kein "sauberes Ende", also neu starten
        self.assertGreaterEqual(plist["ThrottleInterval"], 60)

    def test_only_launchd_starts_the_watch_as_a_service(self) -> None:
        with (
            mock.patch.object(watch, "load_profile", return_value=PROFILE),
            mock.patch.object(watch, "serve", return_value=0) as serve,
        ):
            self.assertEqual(watch.main(["watch"]), 0)
            self.assertEqual(watch.main(["watch", "dienst"]), 0)
            with mock.patch("sys.stderr"):
                self.assertEqual(watch.main(["watch", "falsch"]), 2)
        self.assertEqual(serve.call_args_list, [mock.call(PROFILE, as_service=False), mock.call(PROFILE, as_service=True)])

    def test_no_environment_block_without_overrides(self) -> None:
        self.assertNotIn("EnvironmentVariables", watch.agent_plist("python", Path("/pfad"), {}))


class TestStatus(unittest.TestCase):
    """``watch status`` mit nachgebautem launchctl, eigener Dienstbeschreibung und Datenbank."""

    NOW = datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)

    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plist = self.folder / "local-agents.watch.plist"
        self.log = self.folder / "watch.log"
        self.expected = watch.agent_plist("/pfad/.venv/bin/python", Path("/pfad"), {})
        self.plist.write_bytes(plistlib.dumps(self.expected))
        self.log.write_text("\n".join(f"Zeile {number}" for number in range(1, 10)))
        self.loaded, self.running = True, True
        self.printed: list[str] = []
        self.calls: list[tuple[str, ...]] = []

    def open_store(self) -> Store:
        return Store(self.folder / "agents.db")

    def launchctl(self, *args: str) -> subprocess.CompletedProcess:
        self.calls.append(args)
        if not self.loaded:
            return subprocess.CompletedProcess(args, 113, "", "Could not find service")
        state = "running" if self.running else "not running"
        output = (
            f"gui/501/local-agents.watch = {{\n\tstate = {state}\n\tpid = 4711\n\tlast exit code = 0\n"
            "\tendpoints = {\n\t\tstate = active\n\t}\n}"
        )
        return subprocess.CompletedProcess(args, 0, output, "")

    def record(self, *entries) -> None:
        store = self.open_store()
        try:
            for entry in entries:
                entry(store)
        finally:
            store.close()

    def healthy(self) -> None:
        self.record(
            lambda store: freshness.record_ok(store, freshness.HEARTBEAT, freshness.SERVICE, self.NOW - timedelta(seconds=20), "PID 4711"),
            lambda store: freshness.record_ok(store, freshness.CALENDAR, freshness.SERVICE, self.NOW - timedelta(minutes=8), "keine Änderungen"),
            lambda store: freshness.record_ok(store, freshness.ASANA, freshness.SERVICE, self.NOW - timedelta(minutes=14)),
        )

    def status(self, profile: Profile = PROFILE) -> int:
        return watch.status(
            launchctl=self.launchctl,
            target=lambda: "gui/501",
            plist_path=self.plist,
            expected=lambda: self.expected,
            log_path=self.log,
            open_store=self.open_store,
            load=lambda: profile,
            now=lambda: self.NOW,
            out=self.printed.append,
        )

    def text(self) -> str:
        return "\n".join(self.printed)

    def test_all_well_is_exit_zero(self) -> None:
        self.healthy()
        self.assertEqual(self.status(), 0)
        lines = self.text().splitlines()
        self.assertEqual(lines[0], "Hintergrunddienst: läuft unter launchd, PID 4711.")
        self.assertIn("Dienstbeschreibung: aktuell.", lines)
        self.assertIn("Neustarts wegen Kalenderzugriff in den letzten 6 Std: keine (höchstens 3).", lines)
        self.assertIn("Lebenszeichen: vor <1 Min, PID 4711.", lines)
        self.assertIn("Kalender (Dienst): ok, Stand vor 8 Min – keine Änderungen", lines)
        self.assertNotIn("Zu tun", self.text())
        self.assertTrue(self.text().endswith("Zeile 5\n  Zeile 6\n  Zeile 7\n  Zeile 8\n  Zeile 9"))
        self.assertEqual(self.calls, [("print", "gui/501/local-agents.watch")])

    def test_changed_service_description_asks_to_set_it_up_again(self) -> None:
        self.healthy()
        self.plist.write_bytes(plistlib.dumps({**self.expected, "ProgramArguments": ["python", "-m", "local_agents.watch"]}))
        self.assertEqual(self.status(), 1)
        self.assertIn("Dienstbeschreibung: weicht vom aktuellen Stand ab (ProgramArguments).", self.printed[0])
        self.assertIn("Zu tun: Dienst neu einrichten: python -m local_agents.watch einrichten", self.printed[0])

    def test_unloaded_and_changed_service_asks_once(self) -> None:
        reinstall = f"Dienst neu einrichten: {watch.INSTALL_HINT}"
        for differs in (("ProgramArguments",), ("unlesbar",)):
            lines, todo, code = watch.service_lines(watch.Launchd(True, False, differs=differs), [], self.NOW)
            self.assertEqual((todo, code), ([reinstall], 2))
        self.healthy()
        self.loaded = False
        self.plist.write_bytes(plistlib.dumps({**self.expected, "ProgramArguments": ["python", "-m", "local_agents.watch"]}))
        self.assertEqual(self.status(), 2)
        self.assertEqual(self.printed[-1].count("Zu tun: Dienst neu einrichten"), 1)

    def test_not_set_up_or_no_heartbeat_is_exit_two(self) -> None:
        self.plist.unlink()
        self.loaded = False
        self.assertEqual(self.status(), 2)
        self.assertIn("Hintergrunddienst: nicht eingerichtet.", self.printed[-1])
        self.assertIn("Zu tun: Dienst einrichten: python -m local_agents.watch einrichten", self.printed[-1])
        self.plist.write_bytes(plistlib.dumps(self.expected))
        self.loaded = True
        self.record(lambda store: freshness.record_ok(store, freshness.HEARTBEAT, freshness.SERVICE, self.NOW - timedelta(minutes=10), "PID 4711"))
        self.assertEqual(self.status(), 2)
        self.assertIn("Lebenszeichen: keins seit 10 Min (zuletzt PID 4711).", self.printed[-1])
        self.assertIn("Kein Lebenszeichen, obwohl launchd den Dienst kennt", self.printed[-1])

    def test_calendar_is_judged_by_the_service_only(self) -> None:
        self.healthy()
        self.record(
            lambda store: freshness.record_ok(store, freshness.INDEX, freshness.TERMINAL, self.NOW - timedelta(days=9)),
            lambda store: freshness.record_error(store, freshness.CALENDAR, freshness.TERMINAL, CalendarAccessError("Kein Zugriff."), now=self.NOW),
        )
        self.assertEqual(self.status(), 0)  # Index und Terminal nur zur Information
        self.record(lambda store: freshness.record_error(store, freshness.CALENDAR, freshness.SERVICE, CalendarAccessError("Kein Zugriff."), now=self.NOW))
        self.assertEqual(self.status(), 1)
        self.assertIn("Zu tun: Kalender: Kalenderfreigabe für Python prüfen", self.printed[-1])

    def test_restarts_of_the_last_hours_are_counted(self) -> None:
        self.healthy()
        for hours in (1, 2, 8):
            watch.note_restart(self.open_store, self.NOW - timedelta(hours=hours))
        self.assertEqual(self.status(), 0)
        self.assertIn("Neustarts wegen Kalenderzugriff in den letzten 6 Std: 2 (höchstens 3).", self.printed[0])

    def test_unreadable_profile_is_named(self) -> None:
        self.healthy()

        def broken() -> Profile:
            raise ProfileError("profile.toml: kaputt")

        watch.status(
            launchctl=self.launchctl, target=lambda: "gui/501", plist_path=self.plist, expected=lambda: self.expected,
            log_path=self.log, open_store=self.open_store, load=broken, now=lambda: self.NOW, out=self.printed.append,
        )
        self.assertIn(
            "Profil nicht lesbar, Asana mit 30 Minuten und die Vorplanung als eingeschaltet bewertet: profile.toml: kaputt",
            self.printed[0],
        )

    def test_switched_off_pre_planning_is_not_judged(self) -> None:
        self.healthy()
        self.record(lambda store: freshness.record_error(store, freshness.PLAN, freshness.SERVICE, CalendarAccessError("Kein Zugriff."), now=self.NOW))
        self.assertEqual(self.status(), 1)
        self.assertIn("Zu tun: Vorplanung: Kalenderfreigabe für Python prüfen", self.printed[-1])
        self.assertEqual(self.status(dataclasses.replace(PROFILE, plan_auto=False)), 0)


if __name__ == "__main__":
    unittest.main()
