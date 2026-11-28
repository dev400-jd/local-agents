"""Tests fuer die gemeinsame SQLite-Verbindung: WAL, Wartezeit, Threads."""

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from local_agents import db
from local_agents.asana_actions import Journal
from local_agents.asana_mirror import Mirror
from local_agents.search import Index
from local_agents.store import Store


def journal_mode(connection: sqlite3.Connection) -> str:
    return connection.execute("PRAGMA journal_mode").fetchone()[0]


class TestConnect(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "agents.db"

    def open(self, **options) -> sqlite3.Connection:
        connection = db.connect(self.path, **options)
        self.addCleanup(connection.close)
        return connection

    def test_file_database_runs_in_wal_with_normal_sync(self) -> None:
        connection = self.open()
        self.assertEqual(journal_mode(connection), "wal")
        self.assertEqual(connection.execute("PRAGMA synchronous").fetchone()[0], 1)  # NORMAL
        self.assertIs(connection.row_factory, sqlite3.Row)

    def test_memory_database_stays_without_wal(self) -> None:
        connection = db.connect(":memory:")
        self.addCleanup(connection.close)
        self.assertEqual(journal_mode(connection), "memory")

    def test_second_writer_gets_through_while_a_read_is_open(self) -> None:
        writer = self.open()
        with writer:
            writer.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, agent TEXT)")
            writer.execute("INSERT INTO runs (agent) VALUES ('planner')")
        reader = self.open()
        reader.execute("BEGIN")
        self.assertEqual(reader.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
        # Ohne WAL wartete der Schreiber hier zehn Sekunden und scheiterte dann.
        other = self.open()
        with other:
            other.execute("INSERT INTO runs (agent) VALUES ('abgleich')")
        # Der Leser sieht bis zum Ende seiner Transaktion den alten Stand, danach den neuen.
        self.assertEqual(reader.execute("SELECT count(*) FROM runs").fetchone()[0], 1)
        reader.execute("COMMIT")
        self.assertEqual(reader.execute("SELECT count(*) FROM runs").fetchone()[0], 2)

    def test_threads_only_when_asked(self) -> None:
        def count(connection: sqlite3.Connection, results: list) -> None:
            try:
                results.append(connection.execute("SELECT 1").fetchone()[0])
            except sqlite3.ProgrammingError as exc:
                results.append(exc)

        for cross_thread, expected in ((True, int), (False, sqlite3.ProgrammingError)):
            connection = self.open(cross_thread=cross_thread)
            results: list = []
            thread = threading.Thread(target=count, args=(connection, results))
            thread.start()
            thread.join()
            self.assertIsInstance(results[0], expected)

    def test_all_project_databases_use_it(self) -> None:
        store = Store(self.folder / "agents.db")
        mirror = Mirror(self.folder / "asana.db")
        index = Index(self.folder / "search.db")
        journal = Journal(str(self.folder / "journal.db"))
        for opened in (store, mirror, index, journal):
            self.addCleanup(opened.close)
            self.assertEqual(journal_mode(opened.db), "wal")
        # Die Agenten laufen mit Pydantic AI auch in Werkzeug-Threads.
        self.assertEqual(threading_result(store.db), 1)


def threading_result(connection: sqlite3.Connection) -> object:
    results: list = []
    thread = threading.Thread(target=lambda: results.append(connection.execute("SELECT 1").fetchone()[0]))
    thread.start()
    thread.join()
    return results[0] if results else None


if __name__ == "__main__":
    unittest.main()
