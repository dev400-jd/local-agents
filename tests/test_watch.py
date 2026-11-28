"""Tests fuer die Kalenderwache: Zeitpunkt des Abgleichs, Meldungen, Dienstbeschreibung."""

import dataclasses
import gc
import importlib.util
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from local_agents import calendar_events, watch
from local_agents.asana_mirror import Mirror
from local_agents.asana_source import AsanaAccessError
from local_agents.calendar_events import CalendarAccessError, Event
from local_agents.planner_agent import plan_events
from local_agents.profile import Context, Profile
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
        self.reporter()()
        self.assertEqual((self.notes, self.said, self.log), ([], [], []))

    def test_moved_meeting_is_notified_and_logged(self) -> None:
        self.events = [meeting(19, "14:00", "Review", uid="r")]
        self.reporter()()
        self.assertEqual(
            self.notes,
            [
                (
                    "Kalender abgeglichen",
                    "1 Termin verschoben, 1 Aufgabe angepasst.\n"
                    "verschoben: Review von Di 17.11. 10:00 auf Do 19.11. 14:00",
                )
            ],
        )
        self.assertEqual(self.said, [])
        self.assertTrue(self.log[0].startswith("16.11. 08:00 Kalender abgeglichen: 1 Termin verschoben"))
        store = Store(self.path)
        self.addCleanup(store.close)
        self.assertEqual(store.tasks()[0].title, "Vorbereitung: Review (Do 19.11. 14:00)")

    def test_speaks_only_when_the_profile_says_so(self) -> None:
        self.events = [meeting(19, "14:00", "Review", uid="r")]
        self.reporter(dataclasses.replace(PROFILE, watch_speak=True, watch_notify=False))()
        self.assertEqual(self.notes, [])
        self.assertEqual(
            self.said,
            [
                "Dein Kalender hat sich geändert: 1 Termin verschoben, 1 Aufgabe angepasst. "
                "Verschoben: Review von Di 17.11. 10:00 auf Do 19.11. 14:00."
            ],
        )

    def test_unreadable_calendar_is_notified_once(self) -> None:
        def broken(start: date, end: date) -> list[Event]:
            raise CalendarAccessError("Kein Zugriff auf den Kalender.")

        reporter = self.reporter(fetch=broken)
        reporter()
        reporter()
        self.assertEqual(len(self.notes), 1)
        self.assertEqual(self.notes[0][0], "Kalenderwache")
        self.assertEqual(len(self.log), 2)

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

    def test_raw_connection_reset_does_not_end_the_tick(self) -> None:
        self.fail = ConnectionResetError(54, "Connection reset by peer")
        self.assertTrue(self.at(0))
        self.assertTrue(self.logged[0].endswith("Asana nicht abgeglichen: Asana nicht erreichbar: [Errno 54] Connection reset by peer"))
        self.assertTrue(self.at(300))
        self.assertEqual(len(self.logged), 1)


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
        self.assertEqual(plist["ProgramArguments"], ["/pfad/.venv/bin/python", "-m", "local_agents.watch"])
        self.assertEqual(plist["WorkingDirectory"], "/pfad")
        self.assertEqual(plist["EnvironmentVariables"], {"LOCAL_AGENTS_DB": "/x.db"})
        self.assertEqual(plist["KeepAlive"], {"SuccessfulExit": False})

    def test_no_environment_block_without_overrides(self) -> None:
        self.assertNotIn("EnvironmentVariables", watch.agent_plist("python", Path("/pfad"), {}))


if __name__ == "__main__":
    unittest.main()
