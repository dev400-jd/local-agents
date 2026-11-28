"""Tests fuer den Einstieg python -m local_agents: welcher Aufruf was startet."""

import contextlib
import io
import unittest

from pydantic_ai import models

from local_agents import __main__ as entry
from local_agents import agent

models.ALLOW_MODEL_REQUESTS = False


class TestModes(unittest.TestCase):
    def call(self, *args: str, tty: bool = True) -> tuple[int, list[tuple[str, list[str]]], str, str]:
        started: list[tuple[str, list[str]]] = []

        def runner(name: str):
            return lambda argv: started.append((name, argv)) or 0

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = entry.main(
                ["local_agents", *args],
                isatty=lambda: tty,
                session=runner("sitzung"),
                today=runner("heute"),
                demo=runner("demo"),
            )
        return code, started, out.getvalue(), err.getvalue()

    def test_without_arguments_my_day_opens_in_a_terminal(self) -> None:
        code, started, _, err = self.call()
        self.assertEqual((code, started, err), (0, [("sitzung", ["local_agents"])], ""))

    def test_without_terminal_only_the_view(self) -> None:
        code, started, _, err = self.call(tty=False)
        self.assertEqual((code, started), (0, [("heute", ["local_agents", "heute"])]))
        self.assertIn("braucht ein Terminal", err)

    def test_today_prints_the_view(self) -> None:
        code, started, _, _ = self.call("heute")
        self.assertEqual((code, started), (0, [("heute", ["local_agents", "heute"])]))

    def test_today_with_more_arguments_shows_the_call(self) -> None:
        for args in (["heute", "--stumm"], ["heute", "morgen"]):
            code, started, _, err = self.call(*args)
            self.assertEqual((code, started), (2, []))
            self.assertIn("Aufruf:", err)
            self.assertNotIn("Datei-Agent heißt jetzt „", err)

    def test_old_demo_call_still_runs_with_a_hint(self) -> None:
        for args in (["Was steht in der README?"], ["Was steht in der README?", "."]):
            code, started, _, err = self.call(*args)
            self.assertEqual((code, started), (0, [("demo", ["local_agents.agent", *args])]))
            self.assertIn('python -m local_agents.agent "Frage" [Verzeichnis]', err)

    def test_help_and_too_many_arguments(self) -> None:
        code, started, out, _ = self.call("--hilfe")
        self.assertEqual((code, started), (0, []))
        self.assertIn("python -m local_agents heute", out)
        code, started, _, err = self.call("a", "b", "c")
        self.assertEqual((code, started), (2, []))
        self.assertIn("Aufruf:", err)


class TestFileAgent(unittest.TestCase):
    def test_wrong_number_of_arguments_shows_the_call(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(agent.main(["local_agents.agent"]), 2)
        self.assertEqual(err.getvalue().strip(), 'Aufruf: python -m local_agents.agent "Frage" [Verzeichnis]')


if __name__ == "__main__":
    unittest.main()
