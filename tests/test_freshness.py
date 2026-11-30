"""Tests fuer die Frische je Quelle: Eintragen, Einordnen, Fusszeile und watch status."""

import os
import sqlite3
import tempfile
import threading
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from local_agents import asana_mirror, freshness, search, sync
from local_agents.asana_source import AsanaAccessError
from local_agents.calendar_events import CalendarAccessError, Event
from local_agents.freshness import ASANA, CALENDAR, HEARTBEAT, INDEX, SERVICE, TERMINAL
from local_agents.planner_agent import plan_events
from local_agents.profile import Context, Profile
from local_agents.store import Store

NOW = datetime(2026, 11, 25, 10, 0, tzinfo=timezone.utc)  # Mittwoch
PROFILE = Profile(contexts=(Context("intern", "intern", "Intern", domains=frozenset({"beispiel.de"})),))


def ago(**delta) -> datetime:
    return NOW - timedelta(**delta)


def approved_week(store: Store) -> None:
    """Die laufende Woche ist geplant und abgesegnet: Die Fusszeile nennt keinen Plan."""
    store.mark_planned(date(2026, 11, 23), date(2026, 11, 29))


class FreshCase(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)

    def state(self, source: str, producer: str = SERVICE) -> freshness.State:
        found = freshness.find(freshness.read_all(self.store), source, producer)
        self.assertIsNotNone(found)
        return found


class TestRecording(FreshCase):
    def test_ok_and_error_keep_the_last_good_state(self) -> None:
        freshness.record_ok(self.store, CALENDAR, SERVICE, ago(minutes=10), "keine Änderungen", 12)
        freshness.record_error(self.store, CALENDAR, SERVICE, CalendarAccessError("Kein Zugriff."), now=ago(minutes=5))
        freshness.record_error(self.store, CALENDAR, SERVICE, "Kaputt.", now=ago(minutes=1))
        state = self.state(CALENDAR)
        self.assertEqual(state.last_ok, ago(minutes=10))
        self.assertEqual(state.last_attempt, ago(minutes=1))
        self.assertEqual((state.error_kind, state.error, state.failures), ("fehler", "Kaputt.", 2))
        self.assertEqual(state.detail, "keine Änderungen")
        freshness.record_ok(self.store, CALENDAR, SERVICE, NOW)
        state = self.state(CALENDAR)
        self.assertEqual((state.ok, state.failures, state.error, state.last_ok), (True, 0, "", NOW))

    def test_switched_off_is_no_failure(self) -> None:
        freshness.record_error(self.store, CALENDAR, TERMINAL, "abgeschaltet", freshness.OFF, NOW)
        state = self.state(CALENDAR, TERMINAL)
        self.assertEqual((state.error_kind, state.failures, state.last_ok), ("aus", 0, None))

    def test_service_and_terminal_have_their_own_rows(self) -> None:
        freshness.record_error(self.store, CALENDAR, SERVICE, CalendarAccessError("Kein Zugriff."), now=NOW)
        freshness.record_ok(self.store, CALENDAR, TERMINAL, NOW)
        self.assertEqual(self.state(CALENDAR, SERVICE).error_kind, "zugang")
        self.assertTrue(self.state(CALENDAR, TERMINAL).ok)

    def test_naive_times_count_as_local_time(self) -> None:
        local = datetime(2026, 11, 25, 9, 0)
        freshness.record_ok(self.store, INDEX, TERMINAL, local)
        self.assertEqual(self.state(INDEX, TERMINAL).last_ok, local.astimezone())

    def test_recording_enters_success_failure_and_exceptions(self) -> None:
        moments = iter([0.0, 0.25])
        with freshness.recording(self.store, ASANA, TERMINAL, now=lambda: NOW, clock=lambda: next(moments)) as attempt:
            attempt.detail = "Abgleich: 1 neu, 0 geändert."
        state = self.state(ASANA, TERMINAL)
        self.assertEqual((state.ok, state.detail, state.duration_ms), (True, "Abgleich: 1 neu, 0 geändert.", 250))

        with freshness.recording(self.store, ASANA, TERMINAL, now=lambda: NOW) as attempt:
            attempt.fail(AsanaAccessError("Asana nicht erreichbar: timed out", transient=True))
        self.assertEqual(self.state(ASANA, TERMINAL).error_kind, "offline")

        with self.assertRaises(AsanaAccessError):
            with freshness.recording(self.store, ASANA, TERMINAL, now=lambda: NOW):
                raise AsanaAccessError("Asana lehnt das Token ab (abgelaufen oder falsch). (HTTP 401 bei /users/me)")
        state = self.state(ASANA, TERMINAL)
        self.assertEqual((state.error_kind, state.failures), ("zugang", 2))

    def test_writing_never_breaks_the_sync(self) -> None:
        closed = Store(":memory:")
        closed.close()
        with freshness.recording(closed, INDEX, TERMINAL) as attempt:
            attempt.detail = "1 neu"
        freshness.record_ok(closed, INDEX, TERMINAL)

        def locked() -> Store:
            raise sqlite3.OperationalError("database is locked")

        freshness.record_error(locked, ASANA, SERVICE, "x")

    def test_a_store_opener_is_closed_after_the_entry(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        opened: list[Store] = []

        def opener() -> Store:
            opened.append(Store(folder / "agents.db"))
            return opened[-1]

        freshness.record_ok(opener, ASANA, TERMINAL, NOW, "ok")
        with self.assertRaises(sqlite3.ProgrammingError):
            opened[0].db.execute("SELECT 1")
        store = Store(folder / "agents.db")
        self.addCleanup(store.close)
        self.assertTrue(freshness.find(freshness.read_all(store), ASANA, TERMINAL).ok)


class TestClassify(unittest.TestCase):
    def test_kinds(self) -> None:
        cases = [
            (CalendarAccessError("Kein Zugriff auf den Kalender."), "zugang", "Kein Zugriff auf den Kalender."),
            (AsanaAccessError("Asana nicht erreichbar: reset", transient=True), "offline", "Asana nicht erreichbar: reset"),
            (AsanaAccessError("Asana lehnt das Token ab.", status=401), "zugang", "Asana lehnt das Token ab."),
            (AsanaAccessError("Das Token darf darauf nicht zugreifen.", status=403), "zugang", None),
            (AsanaAccessError("Kein Asana-Token gefunden."), "zugang", None),  # ohne Antwort von Asana
            # Eine Aufgabe, die mitten im Abgleich geloescht wurde: Ein neues Token hilft nicht.
            (AsanaAccessError("Asana meldet einen Fehler. (HTTP 404 bei /tasks/120/stories)", status=404), "fehler",
             "Asana meldet einen Fehler. (HTTP 404 bei /tasks/120/stories)"),
            (ConnectionResetError(54, "Connection reset by peer"), "offline", None),
            (TimeoutError(), "offline", "Nicht erreichbar: TimeoutError"),
            (PermissionError("Ordner"), "zugang", None),
            (sqlite3.OperationalError("database is locked"), "wartet", None),
            (sync.SyncSkipped("Der Kalender liefert keine Termine."), "fehler", "Der Kalender liefert keine Termine."),
            (RuntimeError("kaputt"), "fehler", "RuntimeError: kaputt"),
        ]
        for exc, kind, text in cases:
            with self.subTest(exc=exc):
                found_kind, found_text = freshness.classify_error(exc)
                self.assertEqual(found_kind, kind)
                if text is not None:
                    self.assertEqual(found_text, text)


class TestStatusLine(FreshCase):
    def beat(self, **delta) -> None:
        freshness.record_ok(self.store, HEARTBEAT, SERVICE, ago(**delta), "PID 4711")

    def test_problems_first_then_sources_then_the_plan(self) -> None:
        self.beat(seconds=30)
        freshness.record_ok(self.store, CALENDAR, SERVICE, ago(minutes=2))
        freshness.record_ok(self.store, ASANA, SERVICE, ago(hours=3))
        freshness.record_error(self.store, ASANA, SERVICE, AsanaAccessError("weg", transient=True), now=ago(minutes=1))
        freshness.record_ok(self.store, INDEX, TERMINAL, ago(days=7))
        approved_week(self.store)
        run = self.store.start_run("planner")
        self.store.finish_run(run, "ok", "2026-11-23 bis 2026-11-29: 12 neu")
        line = freshness.status_line(self.store, NOW)
        self.assertEqual(line, "Asana 3 Std (offline) · Kalender 2 Min · Index 7 Tage · Plan wartet auf Freigabe")
        self.assertLessEqual(len(line), 80)

    def test_age_comes_from_the_newest_good_state_of_any_producer(self) -> None:
        self.beat(minutes=1)
        freshness.record_ok(self.store, CALENDAR, SERVICE, ago(hours=5))
        freshness.record_ok(self.store, CALENDAR, TERMINAL, ago(seconds=20))
        approved_week(self.store)
        self.assertEqual(freshness.status_line(self.store, NOW), "Kalender <1 Min")

    def test_terminal_does_not_hide_a_failing_service(self) -> None:
        # Das Fehlerbild vom 17. bis 27.11.: Der Dienst scheitert seit Tagen, im Terminal ging es eben.
        self.beat(seconds=20)
        freshness.record_ok(self.store, CALENDAR, SERVICE, ago(days=3))
        for minutes in range(100, 0, -1):
            freshness.record_error(self.store, CALENDAR, SERVICE, CalendarAccessError("Kein Zugriff."), now=ago(minutes=minutes))
        freshness.record_ok(self.store, CALENDAR, TERMINAL, ago(seconds=30))
        approved_week(self.store)
        self.assertEqual(freshness.status_line(self.store, NOW), "Kalender <1 Min (Dienst: zugang)")
        # Kurz offline ist kein Problem, sechs Stunden schon.
        freshness.record_ok(self.store, CALENDAR, SERVICE, ago(minutes=20))
        freshness.record_ok(self.store, ASANA, SERVICE, ago(hours=1))
        freshness.record_error(self.store, ASANA, SERVICE, AsanaAccessError("weg", transient=True), now=ago(minutes=5))
        freshness.record_ok(self.store, ASANA, TERMINAL, ago(minutes=1))
        self.assertEqual(freshness.status_line(self.store, NOW), "Kalender <1 Min · Asana 1 Min")
        freshness.record_ok(self.store, ASANA, SERVICE, ago(hours=7))
        freshness.record_error(self.store, ASANA, SERVICE, AsanaAccessError("weg", transient=True), now=ago(minutes=5))
        self.assertEqual(freshness.status_line(self.store, NOW), "Asana 1 Min (Dienst: offline) · Kalender <1 Min")

    def test_missing_heartbeat_old_data_and_switched_off_calendar(self) -> None:
        freshness.record_ok(self.store, ASANA, SERVICE, ago(hours=5))
        freshness.record_error(self.store, CALENDAR, SERVICE, "aus", freshness.OFF, ago(minutes=1))
        approved_week(self.store)
        self.assertEqual(freshness.status_line(self.store, NOW), "Dienst aus · Asana 5 Std (veraltet) · Kalender aus")
        self.beat(minutes=4)
        self.assertTrue(freshness.status_line(self.store, NOW).startswith("Dienst aus"))

    def test_too_long_drops_information_before_problems(self) -> None:
        freshness.record_error(self.store, CALENDAR, SERVICE, CalendarAccessError("x"), now=NOW)
        freshness.record_error(self.store, ASANA, SERVICE, AsanaAccessError("x"), now=NOW)
        freshness.record_ok(self.store, INDEX, TERMINAL, ago(days=40))
        line = freshness.status_line(self.store, NOW)  # Woche ungeplant
        self.assertEqual(line, "Dienst aus · Kalender nie (zugang) · Asana nie (zugang) · Woche nicht geplant")
        self.assertLessEqual(len(line), 80)
        parts = [freshness._Part("x" * 50, problem=True), freshness._Part("y" * 50, problem=True)]
        self.assertEqual(len(freshness.compose(parts)), 80)
        self.assertTrue(freshness.compose(parts).endswith("…"))

    def test_unreadable_database_does_not_break_the_footer(self) -> None:
        closed = Store(":memory:")
        closed.close()
        self.assertEqual(freshness.status_line(closed, NOW), "Stand gerade nicht lesbar (Datenbank belegt)")

    def test_read_status_of_a_missing_file(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.assertEqual(freshness.read_status(folder / "fehlt.db", NOW), "Stand gerade nicht lesbar")
        self.assertEqual(list(folder.iterdir()), [])  # keine Datei angelegt

    def test_read_status_reads_beside_an_open_writer_in_another_thread(self) -> None:
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "agents.db"
        writer = Store(path)  # bleibt offen, wie die Sitzung
        self.addCleanup(writer.close)
        freshness.record_ok(writer, HEARTBEAT, SERVICE, ago(seconds=30), "PID 4711")
        freshness.record_ok(writer, CALENDAR, SERVICE, ago(minutes=2))
        approved_week(writer)
        seen: list[str] = []
        thread = threading.Thread(target=lambda: seen.append(freshness.read_status(path, NOW)))
        thread.start()
        thread.join(5)
        self.assertEqual(seen, [freshness.status_line(writer, NOW)])
        self.assertEqual(seen, ["Kalender 2 Min"])

    def test_age_text(self) -> None:
        cases = {timedelta(seconds=-5): "<1 Min", timedelta(minutes=12): "12 Min", timedelta(hours=47): "47 Std",
                 timedelta(days=3): "3 Tage"}
        for age, text in cases.items():
            self.assertEqual(freshness.age_text(age), text)
        self.assertEqual(freshness.age_text(timedelta(days=3), dative=True), "3 Tagen")


class TestHealthLines(FreshCase):
    def health(self, asana_minutes: int = 30) -> tuple[list[str], int]:
        return freshness.health_lines(freshness.read_all(self.store), NOW, asana_minutes)

    def healthy(self) -> None:
        freshness.record_ok(self.store, HEARTBEAT, SERVICE, ago(seconds=40), "PID 4711")
        freshness.record_ok(self.store, CALENDAR, SERVICE, ago(minutes=12), "keine Änderungen")
        freshness.record_ok(self.store, ASANA, SERVICE, ago(minutes=20), "Abgleich: 0 neu, 0 geändert.")

    def test_all_ok(self) -> None:
        self.healthy()
        lines, code = self.health()
        self.assertEqual(code, 0)
        self.assertEqual(lines[0], "Lebenszeichen: vor <1 Min, PID 4711.")
        self.assertIn("Kalender (Dienst): ok, Stand vor 12 Min – keine Änderungen", lines)
        self.assertFalse(any(line.startswith("Zu tun") for line in lines))

    def test_index_and_terminal_rows_are_only_information(self) -> None:
        self.healthy()
        freshness.record_ok(self.store, INDEX, TERMINAL, ago(days=30))
        freshness.record_error(self.store, CALENDAR, TERMINAL, CalendarAccessError("Kein Zugriff."), now=NOW)
        lines, code = self.health()
        self.assertEqual(code, 0)
        self.assertIn("Index (Terminal): ok, Stand vor 30 Tagen (nur zur Information)", lines)

    def test_terminal_does_not_hide_a_failing_service(self) -> None:
        self.healthy()
        freshness.record_error(self.store, CALENDAR, SERVICE, CalendarAccessError("Kein Zugriff."), now=NOW)
        freshness.record_ok(self.store, CALENDAR, TERMINAL, NOW)
        lines, code = self.health()
        self.assertEqual(code, 1)
        self.assertTrue(lines[-1].startswith("Zu tun: Kalender: Kalenderfreigabe für Python prüfen"))

    def test_short_offline_is_fine_long_offline_or_stale_needs_action(self) -> None:
        self.healthy()
        freshness.record_error(self.store, ASANA, SERVICE, AsanaAccessError("weg", transient=True), now=NOW)
        self.assertEqual(self.health()[1], 0)
        freshness.record_ok(self.store, ASANA, SERVICE, ago(hours=7))
        freshness.record_error(self.store, ASANA, SERVICE, AsanaAccessError("weg", transient=True), now=NOW)
        lines, code = self.health()
        self.assertEqual(code, 1)
        self.assertIn("Zu tun: Asana: seit 7 Std nicht erreichbar – Netz oder VPN prüfen.", lines)
        self.assertEqual(self.health(asana_minutes=0)[1], 0)  # Asana nur von Hand: nicht bewertet
        freshness.record_ok(self.store, ASANA, SERVICE, NOW)
        freshness.record_ok(self.store, CALENDAR, SERVICE, ago(hours=2))
        lines, code = self.health()
        self.assertEqual(code, 1)
        self.assertIn("nicht abgeglichen, obwohl der Dienst läuft", lines[-1])

    def test_an_asana_error_other_than_the_token_needs_no_new_token(self) -> None:
        self.healthy()
        not_found = AsanaAccessError("Asana meldet einen Fehler. (HTTP 404 bei /tasks/120/stories)", status=404)
        freshness.record_error(self.store, ASANA, SERVICE, not_found, now=NOW)
        lines, code = self.health()
        self.assertEqual(code, 0)  # erst wenn Asana dadurch veraltet, ist Handeln noetig
        self.assertNotIn("Token", "\n".join(line for line in lines if line.startswith("Zu tun")))
        freshness.record_ok(self.store, ASANA, SERVICE, ago(hours=3))
        freshness.record_error(self.store, ASANA, SERVICE, not_found, now=NOW)
        lines, code = self.health()
        self.assertEqual(code, 1)
        self.assertEqual(lines[-1], "Zu tun: Asana: gestört – Asana meldet einen Fehler. (HTTP 404 bei /tasks/120/stories). Protokoll prüfen.")

    def test_no_heartbeat_is_exit_two(self) -> None:
        lines, code = self.health()
        self.assertEqual((lines[0], code), ("Lebenszeichen: noch keins.", 2))
        freshness.record_ok(self.store, HEARTBEAT, SERVICE, ago(minutes=4), "PID 4711")
        lines, code = self.health()
        self.assertEqual((lines[0], code), ("Lebenszeichen: keins seit 4 Min (zuletzt PID 4711).", 2))


def meeting(day: int, clock: str, title: str) -> Event:
    hour, minute = map(int, clock.split(":"))
    start = datetime(2026, 11, day, hour, minute)
    return Event(start, start + timedelta(minutes=30), title, organizer_domain="beispiel.de",
                 attendee_domains=("beispiel.de", "beispiel.de"), uid=title)


class TestRecorders(FreshCase):
    def setUp(self) -> None:
        super().setUp()
        plan_events([meeting(26, "10:00", "Review")], PROFILE, self.store, date(2026, 11, 23), date(2026, 11, 29))
        self.store.mark_planned(date(2026, 11, 23), date(2026, 11, 29))
        self.now = datetime(2026, 11, 25, 8, 0)

    def test_refresh_records_ok_without_changes(self) -> None:
        sync.refresh(self.store, PROFILE, self.now, fetch=lambda s, e: [meeting(26, "10:00", "Review")], out=print)
        state = self.state(CALENDAR, TERMINAL)
        self.assertEqual((state.ok, state.detail), (True, "keine Änderungen"))

    def test_refresh_records_access_and_service_as_producer(self) -> None:
        def denied(start: date, end: date) -> list[Event]:
            raise CalendarAccessError("Kein Zugriff auf den Kalender.")

        sync.refresh(self.store, PROFILE, self.now, fetch=denied, out=lambda text: None, producer=SERVICE)
        self.assertEqual(self.state(CALENDAR, SERVICE).error_kind, "zugang")
        sync.refresh(self.store, PROFILE, self.now, fetch=lambda s, e: [], out=lambda text: None, producer=SERVICE)
        self.assertEqual(self.state(CALENDAR, SERVICE).error, "Der Kalender liefert keine Termine.")

    def test_nothing_planned_is_not_read_and_the_check_shows_missing_access(self) -> None:
        empty = Store(":memory:")
        self.addCleanup(empty.close)

        def denied() -> None:
            raise CalendarAccessError("Kein Zugriff auf den Kalender.")

        sync.refresh(empty, PROFILE, self.now, fetch=lambda s, e: self.fail("nicht lesen"), out=lambda text: None)
        state = freshness.find(freshness.read_all(empty), CALENDAR, TERMINAL)
        self.assertEqual((state.ok, state.detail), (True, "nicht gelesen, noch nichts geplant"))
        lines, _ = freshness.health_lines(freshness.read_all(empty), self.now.astimezone() + timedelta(minutes=5))
        self.assertIn("Kalender (Terminal): ok, Stand vor 5 Min – nicht gelesen, noch nichts geplant (nur zur Information)", lines)
        sync.refresh(empty, PROFILE, self.now, fetch=lambda s, e: self.fail("nicht lesen"), out=lambda text: None,
                     producer=SERVICE, check=denied)
        state = freshness.find(freshness.read_all(empty), CALENDAR, SERVICE)
        self.assertEqual((state.ok, state.error_kind, state.last_ok), (False, "zugang", None))
        sync.refresh(empty, PROFILE, self.now, fetch=lambda s, e: self.fail("nicht lesen"), out=lambda text: None,
                     producer=SERVICE, check=lambda: None)
        self.assertTrue(freshness.find(freshness.read_all(empty), CALENDAR, SERVICE).ok)

    def test_sync_by_hand_records_as_terminal(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        environment = {"LOCAL_AGENTS_DB": str(folder / "agents.db"), "LOCAL_AGENTS_PROFILE": str(folder / "fehlt.toml")}
        store = Store(folder / "agents.db")
        store.mark_planned(date.today(), date.today() + timedelta(days=6))
        store.close()

        def denied(start: date, end: date) -> list[Event]:
            raise CalendarAccessError("Kein Zugriff auf den Kalender.")

        def rows() -> list[freshness.State]:
            opened = Store(folder / "agents.db")
            try:
                return freshness.read_all(opened)
            finally:
                opened.close()

        printed: list[str] = []
        with (
            mock.patch.dict(os.environ, environment),
            mock.patch("builtins.print", lambda *args, **kwargs: printed.append(" ".join(map(str, args)))),
        ):
            with mock.patch.object(sync, "fetch_events", denied):
                self.assertEqual(sync.main(["sync"]), 1)
            self.assertEqual(freshness.find(rows(), CALENDAR, TERMINAL).error_kind, "zugang")
            with mock.patch.object(sync, "fetch_events", lambda start, end: []):
                self.assertEqual(sync.main(["sync"]), 0)
        state = freshness.find(rows(), CALENDAR, TERMINAL)
        self.assertEqual((state.ok, state.detail), (True, "keine Änderungen"))
        self.assertEqual(printed[-1], "Kalender abgeglichen: keine Änderungen.")

    def test_refresh_records_switched_off(self) -> None:
        profile = Profile(sync_enabled=False)
        sync.refresh(self.store, profile, self.now, fetch=lambda s, e: self.fail("nicht lesen"))
        self.assertEqual(self.state(CALENDAR, TERMINAL).error_kind, "aus")

    def test_search_index_records_as_terminal(self) -> None:
        index = search.Index(":memory:")
        self.addCleanup(index.close)
        search.refresh(index, PROFILE, self.store)
        state = self.state(INDEX, TERMINAL)
        self.assertTrue(state.ok)
        self.assertRegex(state.detail, r"^\d+ neu, 0 geändert, 0 entfernt$")

    def test_mirror_command_records_as_terminal(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        environment = {"LOCAL_AGENTS_DB": str(folder / "agents.db"), "LOCAL_AGENTS_ASANA_DB": str(folder / "asana.db")}

        def transport(path: str, params: dict) -> dict:
            if path == "/users/me":
                return {"data": {"gid": "1", "workspaces": [{"gid": "ws"}]}}
            return {"data": []}

        printed: list[str] = []
        with (
            mock.patch.dict(os.environ, environment),
            mock.patch.object(asana_mirror, "asana_token", lambda: "token"),
            mock.patch.object(asana_mirror, "http_transport", lambda token: transport),
            mock.patch("builtins.print", lambda *args, **kwargs: printed.append(" ".join(map(str, args)))),
        ):
            self.assertEqual(asana_mirror.main(["asana_mirror"]), 0)
        store = Store(folder / "agents.db")
        self.addCleanup(store.close)
        state = freshness.find(freshness.read_all(store), ASANA, TERMINAL)
        self.assertEqual((state.ok, state.detail), (True, "Voller Abgleich: 0 neu, 0 geändert, 0 unverändert, 0 entfernt."))


if __name__ == "__main__":
    unittest.main()
