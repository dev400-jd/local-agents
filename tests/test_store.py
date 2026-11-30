"""Tests fuer die Agenten-Datenbank (SQLite im Arbeitsspeicher)."""

import sqlite3
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from local_agents.store import (
    CHANGED,
    DISCARDED,
    DONE,
    NEW,
    OPEN,
    UNCHANGED,
    Store,
    StoredEvent,
)


def event(event_id: str, day: int, title: str = "Daily") -> StoredEvent:
    return StoredEvent(
        event_id, title, datetime(2026, 11, day, 9, 0), datetime(2026, 11, day, 9, 30), "kunde-acme"
    )


class TestStore(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)

    def add(self, event_id: str, day: int, due: int) -> str:
        self.store.upsert_event(event(event_id, day))
        return self.store.upsert_task(
            event_id, "vorbereitung", f"Vorbereitung {event_id}", "kunde-acme", date(2026, 11, due), "test"
        )

    def test_new_task_is_open(self) -> None:
        self.assertEqual(self.add("a", 16, 15), NEW)
        (task,) = self.store.tasks()
        self.assertEqual((task.status, task.due_date, task.event_id), (OPEN, date(2026, 11, 15), "a"))

    def test_same_task_again_changes_nothing(self) -> None:
        self.add("a", 16, 15)
        self.assertEqual(self.add("a", 16, 15), UNCHANGED)
        self.assertEqual(len(self.store.tasks()), 1)

    def test_changed_due_date_keeps_status_and_result(self) -> None:
        self.add("a", 16, 15)
        task_id = self.store.tasks()[0].id
        self.store.set_status(task_id, DONE, result="fertig")
        self.assertEqual(self.add("a", 16, 14), CHANGED)
        (task,) = self.store.tasks()
        self.assertEqual((task.due_date, task.status, task.result), (date(2026, 11, 14), DONE, "fertig"))

    def test_tasks_are_ordered_by_due_date_and_filtered(self) -> None:
        self.add("b", 18, 17)
        self.add("a", 16, 15)
        self.assertEqual([t.event_id for t in self.store.tasks()], ["a", "b"])
        self.store.set_status(self.store.tasks()[0].id, DONE)
        self.assertEqual([t.event_id for t in self.store.tasks((OPEN,))], ["b"])
        self.assertEqual(self.store.tasks(due_to=date(2026, 11, 16))[0].event_id, "a")
        self.assertEqual(self.store.tasks(due_from=date(2026, 11, 16))[0].event_id, "b")

    def test_drop_events_discards_open_tasks_of_missing_events_only(self) -> None:
        for event_id, day in (("a", 16), ("b", 17), ("c", 18), ("spaeter", 25)):
            self.add(event_id, day, day - 1)
        self.store.set_status(self.store.tasks()[1].id, DONE)  # b ist erledigt
        discarded = self.store.drop_events(date(2026, 11, 16), date(2026, 11, 22), keep={"a"})
        self.assertEqual(discarded, 1)
        statuses = {task.title[-1]: task.status for task in self.store.tasks()}
        self.assertEqual(statuses, {"a": OPEN, "b": DONE, "c": DISCARDED, "r": OPEN})
        self.assertEqual([e.id for e in self.store.events(date(2026, 11, 1), date(2026, 11, 30))], ["a", "spaeter"])

    def test_set_status_rejects_unknown_status_and_reports_missing_task(self) -> None:
        with self.assertRaises(ValueError):
            self.store.set_status(1, "vielleicht")
        self.assertFalse(self.store.set_status(99, DONE))

    def test_discard_task_and_reopen_on_next_upsert(self) -> None:
        EVENT = event("a", 18)
        self.store.upsert_event(EVENT)
        self.store.upsert_task(EVENT.id, "verschieben", "Nachricht", "intern", date(2026, 11, 15), "planner")
        self.assertTrue(self.store.discard_task(EVENT.id, "verschieben"))
        self.assertFalse(self.store.discard_task(EVENT.id, "verschieben"))
        again = self.store.upsert_task(EVENT.id, "verschieben", "Nachricht", "intern", date(2026, 11, 15), "planner")
        self.assertEqual((again, self.store.tasks()[0].status), (CHANGED, OPEN))

    def test_old_database_gets_the_organizer_column(self) -> None:
        import sqlite3
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "alt.db"
            old = sqlite3.connect(path)
            old.execute(
                "CREATE TABLE events (id TEXT PRIMARY KEY, title TEXT NOT NULL, start TEXT NOT NULL, "
                "end TEXT NOT NULL, context TEXT NOT NULL, location TEXT NOT NULL DEFAULT '', "
                "attendees INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL)"
            )
            old.execute("INSERT INTO events VALUES ('a', 'Alt', '2026-11-16T09:00:00', '2026-11-16T09:30:00', 'intern', '', 0, 'x')")
            old.commit()
            old.close()
            store = Store(path)
            self.addCleanup(store.close)
            self.assertEqual(store.events(date(2026, 11, 16), date(2026, 11, 16))[0].organizer, "")

    def test_old_database_gets_the_new_tables_in_wal(self) -> None:
        import sqlite3

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "alt.db"
            old = sqlite3.connect(path)
            old.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, agent TEXT NOT NULL, started_at TEXT NOT NULL)")
            old.commit()
            old.close()
            store = Store(path)
            try:
                tables = {row[0] for row in store.db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                mode = store.db.execute("PRAGMA journal_mode").fetchone()[0]
            finally:
                store.close()
        self.assertLessEqual({"freshness", "triggers", "tasks"}, tables)
        self.assertEqual(mode, "wal")

    def test_runs_are_logged(self) -> None:
        run_id = self.store.start_run("planner")
        self.store.finish_run(run_id, "ok", "2 neu")
        (run,) = self.store.runs()
        self.assertEqual((run["agent"], run["status"], run["summary"]), ("planner", "ok", "2 neu"))
        self.assertIsNotNone(run["finished_at"])

    def test_file_database_persists_and_creates_folder(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "neu" / "agents.db"
        first = Store(path)
        first.upsert_event(event("a", 16))
        first.close()
        second = Store(path)
        self.addCleanup(second.close)
        self.assertEqual(len(second.events(date(2026, 11, 16), date(2026, 11, 16))), 1)

    def test_reader_reads_but_never_writes(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "agents.db"
        writer = Store(path)  # bleibt offen, wie die Sitzung neben der Fusszeile
        self.addCleanup(writer.close)
        writer.upsert_event(event("a", 16))
        reader = Store.reader(path)
        self.addCleanup(reader.close)
        self.assertEqual(len(reader.events(date(2026, 11, 16), date(2026, 11, 16))), 1)
        with self.assertRaises(sqlite3.OperationalError):
            reader.upsert_event(event("b", 17))
        with self.assertRaises(sqlite3.OperationalError):
            reader.db.execute("INSERT INTO runs (agent, started_at) VALUES ('x', 'y')")
        self.assertEqual(writer.runs(), [])
        writer.upsert_event(event("b", 17))  # der Leser sperrt den Schreiber nicht
        self.assertEqual(len(reader.events(date(2026, 11, 16), date(2026, 11, 17))), 2)

    def test_reader_of_a_missing_file_creates_nothing(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "fehlt" / "agents.db"
        with self.assertRaises(sqlite3.OperationalError):
            Store.reader(path)
        self.assertFalse(path.parent.exists())


if __name__ == "__main__":
    unittest.main()
