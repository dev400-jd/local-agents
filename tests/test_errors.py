"""Tests fuer die Fehlertexte: deutscher Hinweis statt Traceback."""

import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelAuthenticationError,
    ModelConnectionError,
    ModelContextWindowExceededError,
    ModelHTTPError,
    ModelNotFoundError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelRequestTimeout,
    ModelTimeoutError,
    RunCancelled,
    RunTimedOut,
    UserError,
)

from local_agents import errors, runtime
from local_agents.profile import Profile, ProfileError


def via(exc: Exception, account: str) -> Exception:
    """Der Fehler, wie ihn die Cloud-Huelle markiert."""
    setattr(exc, errors.ACCOUNT_ATTR, account)
    return exc


class TestExplain(unittest.TestCase):
    def test_ollama_not_running(self) -> None:
        text = errors.explain(ModelConnectionError("gpt-oss:20b", "Connection error."))
        self.assertIn("Ollama läuft nicht", text)
        self.assertIn("ollama serve", text)

    def test_timeout_is_not_a_stopped_ollama(self) -> None:
        for exc in (ModelTimeoutError("gpt-oss:20b", "Request timed out."), ModelRequestTimeout("gpt-oss:20b", 120)):
            text = errors.explain(exc)
            self.assertIn("nicht rechtzeitig geantwortet", text)
            self.assertNotIn("Ollama läuft nicht", text)

    def test_model_missing_names_the_pull(self) -> None:
        text = errors.explain(ModelNotFoundError("gibtsnicht:1b", "model 'gibtsnicht:1b' not found"))
        self.assertIn("„gibtsnicht:1b“", text)
        self.assertIn("ollama pull gibtsnicht:1b", text)

    def test_rate_limit_quota_and_context(self) -> None:
        self.assertIn("drosselt", errors.explain(ModelRateLimitError("m", "slow down")))
        self.assertIn("Kontingent", errors.explain(ModelQuotaExceededError("m", "quota")))
        self.assertIn("Kontextfenster", errors.explain(ModelContextWindowExceededError("m", "too long")))

    def test_other_http_errors_and_rest(self) -> None:
        self.assertIn("HTTP 500", errors.explain(ModelHTTPError(500, "m", {"error": "boom"})))
        self.assertIn("LOCAL_AGENTS_DEBUG=1", errors.explain(ModelAPIError("m", "kaputt")))

    def test_own_errors_bring_their_text(self) -> None:
        self.assertEqual(errors.explain(ProfileError("profile.toml: kaputt")), "profile.toml: kaputt")

    def test_locked_database_and_missing_package(self) -> None:
        self.assertIn("gesperrt", errors.explain(sqlite3.OperationalError("database is locked")))
        self.assertIn("pip install", errors.explain(ModuleNotFoundError("No module named 'pypdf'", name="pypdf")))

    def test_unknown_errors_stay_unknown(self) -> None:
        self.assertIn("pip install", errors.explain(ImportError('Please install `anthropic` to use the Anthropic model')))
        circular = ImportError("cannot import name 'x' from partially initialized module 'y'")
        for exc in (KeyError("x"), TypeError("y"), UserError("z"), sqlite3.OperationalError("no such table"), circular):
            self.assertIsNone(errors.explain(exc), exc)

    def test_a_cancel_is_explained(self) -> None:
        # Esc in der Oberflaeche: kein „Unerwarteter Fehler“, und es steht da, dass nichts gespeichert ist.
        for exc in (RunCancelled("x"), RunTimedOut("x")):
            text = errors.explain(exc)
            self.assertTrue(text.startswith("Abgebrochen:"), text)
            self.assertIn("gespeichert wurde nichts", text)
        # Kam der Abbruch, bevor das Modell gefragt wurde, ist auch keine Antwort verworfen.
        self.assertEqual(errors.explain(RunCancelled(runtime.NOT_STARTED)), runtime.NOT_STARTED)
        self.assertNotIn("Antwort", runtime.NOT_STARTED)

    def test_problem_separates_text_and_remedy(self) -> None:
        found = errors.problem(ModelConnectionError("gpt-oss:20b", "Connection error."))
        self.assertTrue(found.text.startswith("Das Sprachmodell antwortet nicht"))
        self.assertIn("ollama serve", found.remedy)
        self.assertEqual(str(found), f"{found.text}\n{found.remedy}")


class TestCloudTexts(unittest.TestCase):
    def test_wrong_key_names_the_fix(self) -> None:
        text = errors.explain(via(ModelAuthenticationError("gpt-5-mini", "invalid api key"), "openai"))
        self.assertIn("OpenAI lehnt den Schlüssel ab", text)
        self.assertIn("python -m local_agents.llm schluessel openai", text)

    def test_cloud_connection_and_unknown_model(self) -> None:
        self.assertIn("OpenAI ist nicht erreichbar", errors.explain(via(ModelConnectionError("m", "x"), "openai")))
        self.assertIn("OpenAI kennt das Modell", errors.explain(via(ModelNotFoundError("gpt-9", "x"), "openai")))

    def test_ollama_cloud_and_remote_ollama(self) -> None:
        self.assertIn("ollama signin", errors.explain(via(ModelAuthenticationError("m", "x"), "ollama-cloud")))
        self.assertIn("Ollama läuft nicht", errors.explain(via(ModelConnectionError("m", "x"), "ollama-cloud")))
        self.assertIn("Ollama-Rechner", errors.explain(via(ModelConnectionError("m", "x"), "ollama-fern")))

    def test_subscriptions_name_the_login_and_the_plan_limit(self) -> None:
        text = errors.explain(via(ModelAuthenticationError("sonnet", "Not logged in"), "claude-abo"))
        self.assertIn("Claude-Abo: Die Anmeldung fehlt oder ist abgelaufen.", text)
        self.assertIn("Anmelden mit: claude auth login --claudeai", text)
        self.assertNotIn("schluessel", text)
        text = errors.explain(via(ModelQuotaExceededError("sonnet", "usage limit reached"), "claude-abo"))
        self.assertIn("Nutzungslimit deines Abos ist erreicht (Claude-Abo)", text)
        self.assertIn("Kontingent bei OpenAI", errors.explain(via(ModelQuotaExceededError("m", "x"), "openai")))

    def test_ollama_cloud_keeps_its_own_texts(self) -> None:
        # Ollama Cloud hat eine Anmeldung (ollama signin), ist aber kein Abo dieses Programms.
        text = errors.explain(via(ModelQuotaExceededError("gpt-oss:120b-cloud", "weekly usage limit"), "ollama-cloud"))
        self.assertIn("Das Kontingent bei Ollama Cloud ist aufgebraucht.", text)
        self.assertNotIn("deines Abos", text)
        from pydantic_ai.providers.openai_chatgpt import CredentialsRefreshError

        refused = ModelAuthenticationError("gpt-oss:120b-cloud", "unauthorized")
        refused.__cause__ = CredentialsRefreshError("invalid_grant", "x")
        self.assertIn("Mit „ollama signin“", errors.explain(via(refused, "ollama-cloud")))

    def test_chatgpt_sign_in_missing_or_refresh_rejected(self) -> None:
        from pydantic_ai.providers.openai_chatgpt import CredentialsRefreshError

        from local_agents.chatgpt_abo import ChatGPTSignInMissing

        text = errors.explain(via(ChatGPTSignInMissing("Im Schlüsselbund liegt keine Anmeldung."), "chatgpt-abo"))
        self.assertIn("ChatGPT-Abo: Die Anmeldung fehlt oder ist abgelaufen.", text)
        self.assertIn("python -m local_agents.llm anmelden chatgpt", text)
        rejected = CredentialsRefreshError("invalid_grant; the grant was rejected", "openai-chatgpt")
        for exc in (rejected, ModelConnectionError("gpt-6.1-sol", "Connection error.")):
            exc.__cause__ = rejected if exc is not rejected else None
            text = errors.explain(via(exc, "chatgpt-abo"))
            self.assertIn("ChatGPT-Abo: Die Anmeldung ist abgelaufen oder zurückgezogen.", text)
            self.assertIn("Neu anmelden mit: python -m local_agents.llm anmelden chatgpt", text)
        self.assertIn("OpenAI ist nicht erreichbar", errors.explain(via(ModelConnectionError("m", "x"), "openai")))

    def test_chatgpt_refreshed_but_not_saved(self) -> None:
        from pydantic_ai.providers.openai_chatgpt import CredentialsPersistenceError

        unsaved = CredentialsPersistenceError("saving raised", "openai-chatgpt")
        text = errors.explain(via(unsaved, "chatgpt-abo"))
        self.assertIn("ChatGPT-Abo: Die erneuerte Anmeldung ließ sich nicht im Schlüsselbund speichern.", text)
        self.assertIn("python -m local_agents.llm anmelden chatgpt", text)

    def test_own_sign_in_and_keychain_errors_bring_their_text(self) -> None:
        from local_agents.chatgpt_abo import SignInError
        from local_agents.keychain import KeychainError

        self.assertEqual(errors.explain(SignInError("Keine Anmeldung.")), "Keine Anmeldung.")
        self.assertEqual(errors.explain(KeychainError("nicht gespeichert (Code -25299).")),
                         "nicht gespeichert (Code -25299).")

    def test_unusable_answer_of_the_claude_cli(self) -> None:
        from local_agents.claude_abo import ClaudeCliError

        text = errors.explain(via(ClaudeCliError("sonnet", "keine Antwort im verlangten Format (error_max_turns)"),
                                  "claude-abo"))
        self.assertIn("Die claude-CLI hat keine brauchbare Antwort geliefert (keine Antwort im verlangten Format", text)
        self.assertIn("claude auth status", text)

    def test_server_and_network_errors_through_the_claude_cli(self) -> None:
        import subprocess

        from pydantic_ai.models import ModelRequestParameters

        from local_agents import claude_abo

        def failure(said: str, status: int | None = None) -> BaseException:
            data = {"type": "result", "subtype": "success", "is_error": True, "result": said, "api_error_status": status}
            done = subprocess.CompletedProcess([], 1, json.dumps(data), "")
            try:
                claude_abo.parse(done, "sonnet", ModelRequestParameters())
            except ModelAPIError as exc:
                return via(exc, "claude-abo")
            raise AssertionError("kein Fehler")

        text = errors.explain(failure("API Error: 500 internal", 500))
        self.assertIn("Claude-Abo meldet einen Fehler (HTTP 500).", text)
        self.assertNotIn("claude --version", text)
        text = errors.explain(failure("API Error: Unable to connect to API (ECONNRESET)"))
        self.assertIn("Claude-Abo ist nicht erreichbar.", text)

    def test_own_model_errors_bring_their_text(self) -> None:
        from local_agents import llm

        self.assertEqual(errors.explain(llm.CloudNotAllowed("nicht freigegeben")), "nicht freigegeben")

    def test_own_errors_of_a_module_started_with_m(self) -> None:
        # python -m local_agents.llm: Die Klassen des Moduls heissen dann __main__.LlmSetupError.
        started = type("LlmSetupError", (ProfileError,), {"__module__": "__main__"})
        foreign = type("Fremd", (Exception,), {"__module__": "__main__"})
        module = mock.Mock(__spec__=mock.Mock())
        module.__spec__.name = "local_agents.llm"
        with mock.patch.dict(sys.modules, {"__main__": module}):
            self.assertEqual(errors.explain(started("Einen Schlüssel gibt es für: openai.")),
                             "Einen Schlüssel gibt es für: openai.")
        module.__spec__.name = "anderes.paket"
        with mock.patch.dict(sys.modules, {"__main__": module}):
            self.assertIsNone(errors.explain(foreign("x")))


class TestGuarded(unittest.TestCase):
    def test_known_error_becomes_a_hint_with_exit_1(self) -> None:
        def main(argv: list[str]) -> int:
            raise ModelConnectionError("gpt-oss:20b", "Connection error.")

        err = io.StringIO()
        with mock.patch.dict(os.environ, {errors.DEBUG_ENV: ""}):
            self.assertEqual(errors.guarded(main, ["x"], err), 1)
        self.assertIn("Ollama läuft nicht", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_debug_shows_the_traceback(self) -> None:
        def main(argv: list[str]) -> int:
            raise ModelConnectionError("gpt-oss:20b", "Connection error.")

        err = io.StringIO()
        with mock.patch.dict(os.environ, {errors.DEBUG_ENV: "1"}):
            self.assertEqual(errors.guarded(main, ["x"], err), 1)
        self.assertIn("Traceback", err.getvalue())
        self.assertIn("Ollama läuft nicht", err.getvalue())

    def test_result_passes_through_and_unknown_errors_are_raised(self) -> None:
        self.assertEqual(errors.guarded(lambda argv: len(argv), ["a", "b"]), 2)

        def broken(argv: list[str]) -> int:
            raise KeyError("Fehler im Code")

        with self.assertRaises(KeyError):
            errors.guarded(broken, [])

    def test_interrupt_ends_quietly(self) -> None:
        def main(argv: list[str]) -> int:
            raise KeyboardInterrupt

        err = io.StringIO()
        self.assertEqual(errors.guarded(main, [], err), 130)
        self.assertIn("Abgebrochen", err.getvalue())

    def test_every_entry_point_is_guarded(self) -> None:
        """Jeder Aufruf ``python -m local_agents.<modul>`` endet bei einem bekannten Fehler mit Hinweis."""
        folder = Path(errors.__file__).parent
        # Messwerkzeuge des Ollama-Vergleichs: eigene Fehlerbehandlung, der Worker meldet ueber stdout und Exit-Code.
        own_handling = {"research.py", "research_report.py"}
        unguarded = []
        for path in sorted(folder.glob("*.py")):
            if path.name in own_handling:
                continue
            text = path.read_text(encoding="utf-8")
            _, found, block = text.partition('if __name__ == "__main__":')
            if found and "guarded(main, sys.argv)" not in block:
                unguarded.append(path.name)
        self.assertEqual(unguarded, [])

    def test_locked_database_becomes_a_hint(self) -> None:
        from local_agents import db, tasks
        from local_agents.store import Store

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "agents.db"
        Store(path).close()
        holder = sqlite3.connect(path)
        self.addCleanup(holder.close)
        holder.execute("BEGIN IMMEDIATE")
        self.enterContext(mock.patch.object(db, "TIMEOUT_SECONDS", 0.05))
        store = Store(path)
        self.addCleanup(store.close)
        err = io.StringIO()
        with mock.patch.dict(os.environ, {errors.DEBUG_ENV: ""}):
            code = errors.guarded(lambda argv: tasks.main(argv, store=store, profile=Profile()), ["tasks", "erledigt", "2"], err)
        self.assertEqual(code, 1)
        self.assertIn("Die Datenbank ist gerade gesperrt", err.getvalue())


class TestHelp(unittest.TestCase):
    """Hilfe ist keine Frage: Kein Einstieg, der eine freie Frage nimmt, laedt dafuer Profil oder Modell."""

    def test_help_shows_the_call_without_profile_or_model(self) -> None:
        from local_agents import (
            agent,
            asana_actions,
            asana_agent,
            asana_tasks,
            calendar_agent,
            llm,
            planner_agent,
            profile,
            status_agent,
        )

        def forbidden(*args, **kwargs):
            raise AssertionError("Hilfe darf weder Profil noch Modell noch Asana anfassen.")

        modules = (status_agent, calendar_agent, planner_agent, asana_agent, asana_tasks, asana_actions, agent)
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(llm, "model_for", forbidden))
            stack.enter_context(mock.patch.object(profile, "load_profile", forbidden))
            for module in modules:
                for name in ("load_profile", "live_deps", "asana_token", "mirror_path"):
                    if hasattr(module, name):
                        stack.enter_context(mock.patch.object(module, name, forbidden))
            for module in modules:
                for word in errors.HELP:
                    for argv in ([module.__name__, word], [module.__name__, "--stumm", word]):
                        if argv[1] == "--stumm" and module is not planner_agent:
                            continue
                        out = io.StringIO()
                        with self.subTest(module=module.__name__, argv=argv), contextlib.redirect_stdout(out):
                            self.assertEqual(module.main(argv), 0)
                            self.assertIn("Aufruf:", out.getvalue())

    def test_other_arguments_are_no_help(self) -> None:
        out = io.StringIO()
        self.assertFalse(errors.wants_help([], "Aufruf: x", out))
        self.assertFalse(errors.wants_help(["Was steht an?"], "Aufruf: x", out))
        self.assertTrue(errors.wants_help(["-h"], "Aufruf: x\n", out))
        self.assertEqual(out.getvalue(), "Aufruf: x\n")


if __name__ == "__main__":
    unittest.main()
