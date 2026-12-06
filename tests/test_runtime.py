"""Tests fuer die Laufzeit der Modellaufrufe: Haken, Abbruch und Schrittmeldungen (nur FunctionModel)."""

import asyncio
import importlib
import re
import tempfile
import threading
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from pydantic_ai import Agent, models
from pydantic_ai.exceptions import ModelConnectionError, RunCancelled, UserError
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.wrapper import WrapperModel

from local_agents import llm, runtime
from local_agents.runtime import CANCELLED, DONE, FAILED, NOT_STARTED, REQUEST, START, TOOL, RunHooks, Step

models.ALLOW_MODEL_REQUESTS = False

QUESTION = "Geheime Frage zu KUNDE-ACME"
ANSWER = "Geheime Antwort zu KUNDE-ACME"
ARGUMENT = "Argument-KUNDE-ACME"
TOOL_RESULT = "Ergebnis-KUNDE-ACME"
WAIT = 5.0  # Obergrenze fuer jedes Warten in diesen Tests; erreicht wird sie nur, wenn etwas haengt


def calendar_agent() -> Agent:
    """Ein Agent mit Namen und einem lesenden Werkzeug."""
    agent = Agent(name="termin")

    @agent.tool_plain
    def lies_termine(tag: str) -> str:
        """Liest die Termine eines Tages."""
        return TOOL_RESULT

    return agent


def tool_then_text(calls: list | None = None) -> FunctionModel:
    """Erst ein Werkzeugaufruf, dann die Antwort; ohne stream_function, ein Streaming-Lauf scheitert also laut."""

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if calls is not None:
            calls.append(len(messages))
        if len(messages) == 1:
            return ModelResponse(parts=[ToolCallPart("lies_termine", {"tag": ARGUMENT})])
        return ModelResponse(parts=[TextPart(ANSWER)])

    return FunctionModel(respond)


def answering(text: str = ANSWER, calls: list | None = None) -> FunctionModel:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if calls is not None:
            calls.append(1)
        return ModelResponse(parts=[TextPart(text)])

    return FunctionModel(respond)


def slow(started: threading.Event | None = None) -> FunctionModel:
    """Ein Modell, das 30 s auf seine Antwort warten laesst (asynchron, also abbrechbar)."""

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if started is not None:
            started.set()
        await asyncio.sleep(30)
        return ModelResponse(parts=[TextPart(ANSWER)])

    return FunctionModel(respond)


def in_thread(work) -> tuple[threading.Thread, dict]:
    """Fuehrt ``work`` in einem eigenen Thread aus (wie die Sitzung); das Ergebnis steht danach im dict."""
    out: dict = {}

    def main() -> None:
        started = time.monotonic()
        try:
            out["result"] = work()
        except BaseException as exc:
            out["error"] = exc
        finally:
            out["seconds"] = time.monotonic() - started
            runtime.close_thread_loop()

    thread = threading.Thread(target=main, daemon=True)
    thread.start()
    return thread, out


class TestWithoutHooks(unittest.TestCase):
    def test_without_hooks_run_model_is_run_sync(self) -> None:
        agent, deps, model = Agent(name="termin"), object(), object()
        with mock.patch.object(agent, "run_sync") as run_sync:
            result = runtime.run_model(agent, "Frage", deps=deps, model=model)
        run_sync.assert_called_once_with("Frage", deps=deps, model=model)
        self.assertIs(result, run_sync.return_value)

    def test_without_hooks_the_answer_is_the_same(self) -> None:
        self.assertIsNone(runtime.RUN_HOOKS.get())
        result = runtime.run_model(calendar_agent(), QUESTION, model=tool_then_text())
        self.assertEqual(result.output, ANSWER)

    def test_hooks_hold_only_inside_the_block(self) -> None:
        outer, inner = RunHooks(), RunHooks()
        with runtime.hooks(outer):
            with runtime.hooks(inner):
                self.assertIs(runtime.RUN_HOOKS.get(), inner)
            self.assertIs(runtime.RUN_HOOKS.get(), outer)
        self.assertIsNone(runtime.RUN_HOOKS.get())


class TestSteps(unittest.TestCase):
    def test_steps_name_agent_model_and_tools_but_no_content(self) -> None:
        steps: list[Step] = []
        with runtime.hooks(RunHooks(on_event=steps.append)):
            result = runtime.run_model(calendar_agent(), QUESTION, model=tool_then_text())
        self.assertEqual(result.output, ANSWER)
        self.assertEqual([step.kind for step in steps], [START, REQUEST, TOOL, REQUEST, DONE])
        self.assertEqual({step.agent for step in steps}, {"termin"})
        self.assertEqual([step.request for step in steps if step.kind == REQUEST], [1, 2])
        self.assertEqual([step.tool for step in steps if step.kind == TOOL], ["lies_termine"])
        self.assertTrue(steps[0].model.startswith("function:"))
        self.assertEqual({step.account for step in steps}, {""})  # FunctionModel: im Prozess, also lokal
        self.assertGreaterEqual(steps[-1].seconds, 0.0)
        for step in steps:
            for value in vars(step).values():
                for secret in (QUESTION, ANSWER, ARGUMENT, TOOL_RESULT, "KUNDE-ACME"):
                    self.assertNotIn(secret, str(value), step)

    def test_the_caller_keeps_its_own_capabilities_and_options(self) -> None:
        agent = Agent(name="termin")
        with runtime.hooks(RunHooks()), mock.patch.object(agent, "run_sync") as run_sync:
            runtime.run_model(agent, "Frage", model=answering(), capabilities=["eigene"])
        options = run_sync.call_args.kwargs
        self.assertEqual(options["capabilities"][0], "eigene")
        self.assertIsInstance(options["capabilities"][1], runtime.StepReport)
        self.assertFalse(options["infer_name"])
        self.assertIsNotNone(options["cancellation_token"])

    def test_a_failure_names_only_the_class(self) -> None:
        def broken(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            raise ModelConnectionError("gpt-oss:20b", "Verbindung zu KUNDE-ACME verweigert")

        steps: list[Step] = []
        with runtime.hooks(RunHooks(on_event=steps.append)), self.assertRaises(ModelConnectionError):
            runtime.run_model(Agent(name="fragen"), QUESTION, model=FunctionModel(broken))
        self.assertEqual([step.kind for step in steps], [START, REQUEST, FAILED])
        self.assertEqual(steps[-1].error, "ModelConnectionError")
        self.assertNotIn("KUNDE-ACME", repr(steps))

    def test_a_broken_display_does_not_stop_the_run(self) -> None:
        def broken(step: Step) -> None:
            raise RuntimeError("Anzeige kaputt")

        with runtime.hooks(RunHooks(on_event=broken)):
            result = runtime.run_model(calendar_agent(), QUESTION, model=tool_then_text())
        self.assertEqual(result.output, ANSWER)

    def test_an_agent_without_name_keeps_it_empty(self) -> None:
        agent = Agent()
        steps: list[Step] = []
        with runtime.hooks(RunHooks(on_event=steps.append)):
            runtime.run_model(agent, "Frage", model=answering())
        self.assertEqual({step.agent for step in steps}, {""})
        self.assertIsNone(agent.name)  # nicht nach der Variablen in run_model benannt


class TestModelIdentity(unittest.TestCase):
    def test_local_cloud_and_unknown(self) -> None:
        local = answering()
        cloud = llm.CloudModel(local, agent="fragen", account="claude-abo", log_path=Path("/gibt/es/nicht/cloud.jsonl"))
        self.assertEqual(runtime.model_identity(local), (local.model_name, ""))
        self.assertEqual(runtime.model_identity(cloud), (local.model_name, "claude-abo"))
        # Eine weitere Huelle um die Cloud-Huelle verdeckt das Konto nicht.
        self.assertEqual(runtime.model_identity(WrapperModel(cloud)), (local.model_name, "claude-abo"))
        # Nur ein Name: nicht bestimmbar, also nie „lokal“.
        self.assertEqual(runtime.model_identity("openai:gpt-5"), ("openai:gpt-5", runtime.UNKNOWN))
        self.assertEqual(runtime.model_identity(None), ("", ""))
        # Eine Huelle, die auf sich selbst zeigt: nicht bestimmbar, nicht „lokal“.
        loop = mock.Mock(spec=["model_name", "wrapped"], model_name="kreis")
        loop.wrapped = loop
        self.assertEqual(runtime.model_identity(loop), ("kreis", runtime.UNKNOWN))

    def test_the_request_step_names_the_account(self) -> None:
        steps: list[Step] = []
        log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "cloud.jsonl"
        cloud = llm.CloudModel(answering(), agent="fragen", account="claude-abo", log_path=log)
        with runtime.hooks(RunHooks(on_event=steps.append)):
            runtime.run_model(Agent(name="fragen"), "Frage", model=cloud)
        self.assertEqual([(step.kind, step.account) for step in steps][:2], [(START, "claude-abo"), (REQUEST, "claude-abo")])


class TestCancel(unittest.TestCase):
    def test_a_cancelled_token_stops_before_the_model(self) -> None:
        calls: list = []
        steps: list[Step] = []
        hooks = RunHooks(on_event=steps.append)
        hooks.cancel()
        with runtime.hooks(hooks), self.assertRaises(RunCancelled) as raised:
            runtime.run_model(Agent(name="nachricht"), "Frage", model=answering(calls=calls))
        self.assertEqual(str(raised.exception), NOT_STARTED)
        self.assertEqual(calls, [])
        self.assertEqual([(step.kind, step.agent) for step in steps], [(CANCELLED, "nachricht")])

    def test_cancel_right_before_the_start_stops_the_run(self) -> None:
        # Esc genau zwischen dem frischen Token und dem Start des Laufs: Das Modell wird nicht gefragt.
        calls: list = []
        steps: list[Step] = []

        def on_event(step: Step) -> None:
            steps.append(step)
            if step.kind == START:
                hooks.cancel()

        hooks = RunHooks(on_event=on_event)
        with runtime.hooks(hooks), self.assertRaises(RunCancelled):
            runtime.run_model(Agent(name="nachricht"), "Frage", model=answering(calls=calls))
        self.assertEqual(calls, [])
        self.assertEqual([step.kind for step in steps], [START, CANCELLED])

    def test_cancel_from_another_thread_ends_a_slow_run(self) -> None:
        requested = threading.Event()
        steps: list[Step] = []
        hooks = RunHooks(on_event=steps.append)

        def work():
            with runtime.hooks(hooks):
                return runtime.run_model(Agent(name="nachricht"), "Frage", model=slow(requested))

        thread, out = in_thread(work)
        self.assertTrue(requested.wait(WAIT))
        self.assertTrue(hooks.cancel())
        thread.join(WAIT)
        self.assertFalse(thread.is_alive())
        self.assertIsInstance(out.get("error"), RunCancelled)
        self.assertLess(out["seconds"], 2.0)
        self.assertNotIn("result", out)
        self.assertEqual([step.kind for step in steps], [START, REQUEST, CANCELLED])
        self.assertTrue(hooks.cancelled)

    def test_one_command_token_stops_every_later_run(self) -> None:
        calls: list = []
        hooks = RunHooks()
        with runtime.hooks(hooks):
            self.assertEqual(runtime.run_model(Agent(name="termin"), "Frage", model=answering(calls=calls)).output, ANSWER)
            hooks.cancel()
            with self.assertRaises(RunCancelled):
                runtime.run_model(Agent(name="termin"), "Frage", model=answering(calls=calls))
        self.assertEqual(calls, [1])

    def test_every_run_gets_a_fresh_token(self) -> None:
        # pydantic-ai sieht ein Token nur fuer einen Lauf vor; abgebrochen wird ueber RunHooks.
        agent = Agent(name="termin")
        with runtime.hooks(RunHooks()), mock.patch.object(agent, "run_sync") as run_sync:
            runtime.run_model(agent, "eins", model=answering())
            runtime.run_model(agent, "zwei", model=answering())
        first, second = (call.kwargs["cancellation_token"] for call in run_sync.call_args_list)
        self.assertIsNot(first, second)
        self.assertFalse(first.cancelled or second.cancelled)

    def test_cancel_after_the_run_touches_no_finished_token(self) -> None:
        agent = Agent(name="termin")
        hooks = RunHooks()
        with runtime.hooks(hooks), mock.patch.object(agent, "run_sync") as run_sync:
            runtime.run_model(agent, "Frage", model=answering())
        self.assertTrue(hooks.cancel())
        self.assertFalse(run_sync.call_args.kwargs["cancellation_token"].cancelled)
        self.assertTrue(hooks.cancelled)

    def test_a_thread_closes_its_loop_at_the_end(self) -> None:
        loops: list = []

        def work():
            runtime.run_model(Agent(name="termin"), "Frage", model=answering())
            loops.append(asyncio.get_event_loop())
            runtime.close_thread_loop()
            runtime.close_thread_loop()  # ein zweites Mal schadet nicht

        thread, out = in_thread(work)
        thread.join(WAIT)
        self.assertNotIn("error", out)
        self.assertTrue(loops[0].is_closed())
        runtime.close_thread_loop()  # im Haupt-Thread: nichts

    def test_cancel_never_raises(self) -> None:
        # pydantic-ai wirft UserError, wenn es den Lauf nicht erreicht; eine geschlossene Schleife RuntimeError.
        for error in (UserError("nicht erreichbar"), RuntimeError("Event loop is closed")):
            with self.subTest(error=type(error).__name__):
                hooks = RunHooks()
                token = hooks.begin()
                with mock.patch.object(token, "cancel", side_effect=error):
                    self.assertFalse(hooks.cancel())
                self.assertTrue(hooks.cancelled)
                self.assertIsNone(hooks.begin())  # der Befehl bleibt abgebrochen


PACKAGE = Path(runtime.__file__).parent
# Wo ``.run_sync(`` bleiben darf, und warum.
DIRECT_RUN_SYNC = {
    "runtime.py": "run_model selbst",
    "eval_suites.py": "die Messung ruft die Agenten unveraendert auf; dort sind nie Haken gesetzt",
}
ANYIO = "to_thread.run_sync("  # anyio: ein Thread fuer blockierenden Code, kein Agent


class TestCallSites(unittest.TestCase):
    def test_no_direct_run_sync_left(self) -> None:
        # Jeder Lauf eines Agenten geht ueber run_model, sonst bricht Esc ihn nicht ab und die Schrittzeile fehlt.
        found = []
        for path in sorted(PACKAGE.rglob("*.py")):
            if path.name in DIRECT_RUN_SYNC:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\.run(_stream)?_sync\(", line) and ANYIO not in line:
                    found.append(f"{path.relative_to(PACKAGE.parent)}:{number}: {line.strip()}")
        self.assertEqual(found, [], "Statt agent.run_sync(...) bitte runtime.run_model(agent, ...) nehmen.")

    def test_the_exceptions_still_exist(self) -> None:
        for name in DIRECT_RUN_SYNC:
            self.assertTrue((PACKAGE / name).is_file(), name)

    def test_every_agent_has_the_name_of_its_model_entry(self) -> None:
        agents = {}
        for path in sorted(PACKAGE.glob("*.py")):
            for variable in re.findall(r"^(\w+) = Agent\(", path.read_text(encoding="utf-8"), re.MULTILINE):
                module = importlib.import_module(f"local_agents.{path.stem}")
                agent = getattr(module, variable)
                self.assertIsInstance(agent, Agent, f"{path.stem}.{variable}")
                agents[f"{path.stem}.{variable}"] = agent.name
        # Kommentarentwurf und Aktionsplanung verwenden dieselbe Modellwahl und Datenfreigabe.
        self.assertEqual(agents.pop("asana_actions.comment_agent"), agents["asana_actions.wish_agent"])
        self.assertEqual(len(agents), 14, agents)
        for where, name in agents.items():
            self.assertIn(name, llm.AGENT_CLASSES, where)
        self.assertEqual(sorted(agents.values()), sorted(llm.AGENT_CLASSES))  # je Eintrag genau ein Agent

    def test_answers_with_notes_report_their_agent(self) -> None:
        # Kalender-, Asana-, Planungs- und Status-Agent laufen ueber agent.answer_with_notes.
        from local_agents import status_agent
        from local_agents.agent import answer_with_notes

        steps: list[Step] = []
        deps = mock.Mock(notes={})
        with runtime.hooks(RunHooks(on_event=steps.append)):
            with mock.patch.object(status_agent.status_agent, "run_sync") as run_sync:
                run_sync.return_value.output = "Als Nächstes: #1"
                self.assertEqual(answer_with_notes(status_agent.status_agent, "Was jetzt?", deps, answering()), "Als Nächstes: #1")
        self.assertEqual([(step.kind, step.agent) for step in steps], [(START, "status"), (DONE, "status")])


class TestCancelledDraft(unittest.TestCase):
    def test_a_cancelled_draft_saves_nothing(self) -> None:
        from local_agents import message_agent
        from local_agents.store import OPEN, Store
        from tests.test_message import EVENT, PROFILE, TITLE

        store = Store(":memory:")
        self.addCleanup(store.close)
        store.upsert_event(EVENT)
        store.upsert_task("e", "verschieben", TITLE, "intern", date(2026, 11, 15), "planner")
        task = store.tasks()[0]
        requested = threading.Event()
        steps: list[Step] = []
        hooks = RunHooks(on_event=steps.append)

        def work():
            with runtime.hooks(hooks):
                return message_agent.draft(task, EVENT, PROFILE, store, slow(requested))

        thread, out = in_thread(work)
        self.assertTrue(requested.wait(WAIT))
        hooks.cancel()
        thread.join(WAIT)
        self.assertIsInstance(out.get("error"), RunCancelled)
        again = store.tasks()[0]
        self.assertEqual((again.status, again.result), (OPEN, ""))
        run = store.runs()[0]
        self.assertEqual((run["agent"], run["status"]), ("nachricht", "fehler"))
        self.assertEqual([(step.kind, step.agent) for step in steps], [(START, "nachricht"), (REQUEST, "nachricht"), (CANCELLED, "nachricht")])


if __name__ == "__main__":
    unittest.main()
