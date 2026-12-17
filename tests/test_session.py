"""Tests fuer die Sitzung „Mein Tag“: geskriptete Eingaben, geskriptete Modelle, eigene Datenbank."""

import asyncio
import contextlib
import dataclasses
import io
import os
import tempfile
import threading
import time
import unittest
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

os.environ["LOCAL_AGENTS_ASANA_DB"] = "/gibt/es/nicht/asana.db"  # nie den echten Spiegel lesen

from pydantic_ai import models  # noqa: E402
from pydantic_ai.exceptions import ModelConnectionError  # noqa: E402
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart  # noqa: E402
from pydantic_ai.models.function import AgentInfo, FunctionModel  # noqa: E402

from local_agents import agent as defaults  # noqa: E402
from local_agents import ask, day, errors, llm, message_agent, model_choice, runtime, session  # noqa: E402
from local_agents.asana_actions import ATTACH_HINT, ATTACH_QUESTION, EXECUTE_QUESTION, Journal  # noqa: E402
from local_agents.asana_describe import NoDescription  # noqa: E402
from local_agents.asana_source import AsanaAccessError  # noqa: E402
from local_agents.calendar_events import CalendarAccessError, Event  # noqa: E402
from local_agents.planner_agent import MOVE, PREPARATION, plan_range, span_text  # noqa: E402
from local_agents.profile import Context, Profile  # noqa: E402
from local_agents.store import DONE, IN_PROGRESS, OPEN, REJECTED, Store  # noqa: E402
from local_agents.stories import Story  # noqa: E402
from local_agents.testing import structured_reply  # noqa: E402
from tests.test_asana_actions import PROJECT, FakeAsana, wishing  # noqa: E402
from tests.test_asana_attach import AttachCase, AttachingAsana  # noqa: E402

models.ALLOW_MODEL_REQUESTS = False

MONDAY, SUNDAY = date(2026, 11, 30), date(2026, 12, 6)
NOW = datetime(2026, 11, 30, 8, 0)
PROFILE = Profile(
    name="Alex Beispiel",
    contexts=(
        Context("intern", "intern", "Intern", domains=frozenset({"beispiel.de"})),
        Context("kunde-acme", "kunde", "Kunde ACME", domains=frozenset({"acme.example"}), onsite_days=frozenset({2})),
    ),
    asana_write_projects=(PROJECT,),
)


def meeting(when: datetime, title: str, who: str = "beispiel.de") -> Event:
    return Event(
        when, when + timedelta(minutes=30), title, organizer_domain=who, attendee_domains=(who, who),
        organizer="Muster, Erika", uid=title,
    )


# Mittwoch ist Kundentag: Der interne Termin bekommt eine Nachricht (heute faellig) und eine Vorbereitung (morgen).
STEERING = meeting(datetime(2026, 12, 2, 14, 0), "Steuerkreis intern")
# Dienstag kein Kundentag: nur eine Vorbereitung, heute faellig.
REVIEW = meeting(datetime(2026, 12, 1, 11, 0), "Review Lager")
GOOD = (
    "Hallo Erika,\n\nden Steuerkreis intern am Mi 02.12. um 14:00 Uhr schaffe ich leider nicht, "
    "ich bin an dem Tag beim Kunden vor Ort. Könntest du ihn auf einen anderen Tag legen?\n\n"
    "Viele Grüße\nAlex"
)


def meeting_at(event: Event, start: datetime) -> Event:
    """Derselbe Termin (gleiche uid) zu einer anderen Zeit."""
    return meeting(start, event.title)


def writing(text: str) -> FunctionModel:
    return FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart(text)]))


def failing() -> FunctionModel:
    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ModelConnectionError("gpt-oss:20b", "Connection error.")

    return FunctionModel(respond)


def replying(payload: dict) -> FunctionModel:
    return FunctionModel(lambda messages, info: structured_reply(info, payload))


def no_ollama() -> list:
    raise AssertionError("kein Ollama erwartet")


class Script:
    """Geskriptete Eingaben; danach Ende der Eingabe (wie Strg+D)."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)


class SessionCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Freigabe-Datei und Protokoll der Modellschicht, Profil fuer /modell: nie die echten.
        environment = {"LOCAL_AGENTS_DB": str(folder / "agents.db"), "LOCAL_AGENTS_PROFILE": str(folder / "profile.toml")}
        self.enterContext(mock.patch.dict(os.environ, environment))
        self.folder = folder
        self.enterContext(mock.patch.object(defaults, "OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"))
        self.enterContext(mock.patch.object(defaults, "LLAMACPP_BASE_URL", "http://127.0.0.1:9931/v1"))
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.calendar: list[Event] = []
        self.printed: list[str] = []
        self.copied: list[str] = []
        self.calls: list[str] = []
        self.models: dict[str, object] = {}
        self.options: list[dict] = []
        self.profile = PROFILE
        self.tools = nullcontext(None)

    def fetch(self, start: date, end: date) -> list[Event]:
        return [event for event in self.calendar if start <= event.start.date() <= end]

    def plan(self, *events: Event) -> None:
        self.calendar = list(events)
        plan_range(self.store, self.profile, MONDAY, SUNDAY, NOW - timedelta(hours=1), fetch=self.fetch)
        self.store.finish_run(self.store.start_run("freigabe"), "ok", f"{span_text([(MONDAY, SUNDAY)])}: 0 herausgenommen")

    def model_for(self, profile: Profile, agent: str, **options):
        self.calls.append(agent)
        self.options.append(options)
        return self.models[agent]

    def session(self, script: Script, interactive: bool = True, **extra) -> session.Session:
        channel = session.TerminalChannel(script, self.printed.append, interactive, discard=lambda: None)
        extra.setdefault("conversation", lambda s: self.fail("kein Gespräch erwartet"))
        extra.setdefault("installed", no_ollama)  # nie das echte Ollama fragen
        extra.setdefault("stories", lambda profile: [])
        extra.setdefault("asana", lambda meeting: self.tools)
        return session.Session(
            channel, lambda: NOW, self.store, self.profile, self.model_for,
            fetch=self.fetch, mirror=None, copy=lambda text: self.copied.append(text) or True, **extra,
        )

    def run_session(self, *answers: str, interactive: bool = True, **extra) -> Script:
        script = Script(*answers)
        self.assertEqual(self.session(script, interactive, **extra).run(), 0)
        return script

    def text(self) -> str:
        return "\n".join(self.printed)

    def task(self, kind: str):
        return next(task for task in self.store.tasks() if task.kind == kind)

    def tearDown(self) -> None:
        self.assertNotIn("Unerwarteter Fehler", self.text())


class TestMessageCard(SessionCase):
    def setUp(self) -> None:
        super().setUp()
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)

    def test_enter_shows_the_draft_and_enter_takes_it(self) -> None:
        script = self.run_session("", "", "/ende")
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result), (DONE, GOOD))
        self.assertEqual(self.copied, [GOOD])
        self.assertEqual(self.calls, ["nachricht"])
        self.assertIn(session.DRAFT_CARD.question, script.prompts)
        self.assertIn(f"#{move.id} Nachricht an Muster, Erika", self.text())
        self.assertIn("Übernommen: Der Text liegt in der Zwischenablage", self.text())

    def test_s_keeps_the_draft_for_later(self) -> None:
        self.models["termin"] = replying({"type": "sonstiges", "reason": "Steuerkreis.", "deliverables": ["Stand"]})
        self.run_session("", "s", "", "s", "", "/ende")
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result, self.copied), (IN_PROGRESS, GOOD, []))
        self.assertEqual(len(self.store.runs_of(("nachricht",))), 1)  # kein Neuentwurf mit "s"
        self.assertIn(f"#{move.id} später; der Entwurf bleibt gespeichert", self.text())
        self.assertIn("Keine offene Aufgabe mehr. 2 für später zurückgelegt", self.text())

    def test_a_single_letter_or_a_command_is_no_change_wish(self) -> None:
        script = self.run_session("", "e", "/ende", "s", "/ende")
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result), (IN_PROGRESS, GOOD))
        self.assertEqual(len(self.store.runs_of(("nachricht",))), 1)
        self.assertEqual(self.store.preferences("nachricht"), [])
        self.assertEqual(script.prompts.count(session.DRAFT_CARD.question), 3)  # nachgefragt statt neu entworfen
        text = self.text()
        self.assertIn("Nicht erkannt: „e“. Ein Änderungswunsch braucht ganze Wörter.", text)
        self.assertIn("„/ende“ geht erst nach dieser Karte.", text)
        self.assertNotIn("merken", text)

    def test_n_drops_the_draft_and_leaves_the_task_open(self) -> None:
        self.run_session("", "n", "/ende")
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result, self.copied), (OPEN, "", []))
        self.assertIn("Entwurf verworfen", self.text())

    def test_a_change_wish_redrafts(self) -> None:
        self.run_session("", "kürzer bitte", "", "n", "/ende")
        move = self.task(MOVE)
        self.assertEqual(move.status, DONE)
        self.assertEqual(self.calls, ["nachricht"])  # ein Modell, zwei Entwuerfe
        self.assertEqual(self.store.preferences("nachricht"), [])  # "merken?" mit n beantwortet

    def test_model_down_gives_a_hint_and_the_session_goes_on(self) -> None:
        self.models["nachricht"] = failing()
        self.run_session("", "/aufgaben", "/ende")
        text = self.text()
        self.assertIn("Das Sprachmodell antwortet nicht", text)
        self.assertIn("fertig bis", text)  # /aufgaben lief danach
        self.assertEqual(self.task(MOVE).status, OPEN)
        self.assertEqual(self.store.runs_of(("nachricht",))[0]["status"], "fehler")
        self.assertEqual(self.store.runs_of(("einstieg",))[0]["status"], "ok")

    def test_after_a_model_error_enter_goes_to_the_next_card(self) -> None:
        self.models["nachricht"] = failing()
        number = self.store.add_task("manuell", "Reisekosten abrechnen", "intern", MONDAY, "test")
        self.run_session("", "", "e", "/ende")
        move = self.task(MOVE)
        self.assertEqual(self.calls, ["nachricht"])  # nicht bei jedem Enter dasselbe Modell
        self.assertIn(f"#{move.id} zurückgelegt; Enter zeigt die nächste Aufgabe", self.text())
        self.assertEqual(self.task("manuell").status, DONE)
        self.assertIn(f"#{number} erledigt.", self.text())

    def test_a_stored_draft_needs_no_model(self) -> None:
        move = self.task(MOVE)
        self.store.set_status(move.id, IN_PROGRESS, GOOD)
        del self.models["nachricht"]  # ohne Freigabe fuer das Modell: Der gespeicherte Entwurf geht trotzdem
        self.run_session("", "", "/ende")
        self.assertEqual((self.task(MOVE).status, self.copied, self.calls), (DONE, [GOOD], []))

    def test_the_cloud_notice_goes_through_the_channel(self) -> None:
        test = self

        def model_for(profile: Profile, agent: str, **options):
            options["notice"]("Hinweis: nachricht läuft über Ollama Cloud (gpt-oss:120b-cloud).")
            test.calls.append(agent)
            return writing(GOOD)

        script = Script("", "", "/ende")
        channel = session.TerminalChannel(script, self.printed.append, discard=lambda: None)
        session.Session(channel, lambda: NOW, self.store, self.profile, model_for, fetch=self.fetch, mirror=None,
                        copy=lambda text: True).run()
        self.assertIn("Hinweis: nachricht läuft über Ollama Cloud (gpt-oss:120b-cloud).", self.printed)

    def test_without_terminal_nothing_is_approved(self) -> None:
        self.run_session("", "/plan", "/ende", interactive=False)
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result), (IN_PROGRESS, GOOD))  # Entwurf gespeichert, nicht uebernommen
        self.assertEqual(self.copied, [])
        self.assertEqual(self.text().count(session.REFUSED), 2)
        self.assertEqual(len(self.store.runs_of(("freigabe",))), 1)  # nur die aus setUp

    def test_a_cancelled_command_sets_the_card_aside_and_saves_nothing(self) -> None:
        # Haken, wie sie eine Oberflaeche je Befehl setzt; schon abgebrochen: Das Modell wird nicht gefragt.
        hooks = runtime.RunHooks()
        hooks.cancel()
        with runtime.hooks(hooks):
            self.run_session("", "/ende")
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result, self.copied), (OPEN, "", []))
        self.assertIn(runtime.NOT_STARTED, self.printed)
        self.assertIn(f"#{move.id} zurückgelegt; Enter zeigt die nächste Aufgabe", self.text())
        self.assertEqual(self.store.runs_of(("nachricht",))[0]["status"], "fehler")
        self.assertEqual(self.store.runs_of(("einstieg",))[0]["status"], "ok")


class Recording(session.TerminalChannel):
    """Terminal-Kanal, der Hinweise zu Fehlern zusaetzlich mitschreibt."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.problems: list[str] = []

    def problem(self, text: str) -> None:
        self.problems.append(text)
        super().problem(text)


class TestChannelHooks(SessionCase):
    def setUp(self) -> None:
        super().setUp()
        self.plan(STEERING)

    def test_on_view_gets_the_day_view(self) -> None:
        views: list = []
        self.run_session("/ende", on_view=views.append)
        self.assertEqual(len(views), 1)
        self.assertIsInstance(views[0], day.DayView)
        self.assertEqual(views[0].now, NOW)
        views.clear()
        self.run_session("/heute", "/aufgaben", "/ende", on_view=views.append)
        self.assertEqual(len(views), 2)  # Start und /heute, nicht /aufgaben

    def test_problems_go_through_channel_problem(self) -> None:
        self.models["nachricht"] = failing()
        printed_before: list[str] = []
        plain = session.TerminalChannel(Script("", "/ende"), printed_before.append, discard=lambda: None)
        session.Session(plain, lambda: NOW, self.store, self.profile, self.model_for, fetch=self.fetch, mirror=None,
                        copy=lambda text: True).run()
        self.store.set_status(self.task(MOVE).id, OPEN, "")
        channel = Recording(Script("", "/ende"), self.printed.append, discard=lambda: None)
        session.Session(channel, lambda: NOW, self.store, self.profile, self.model_for, fetch=self.fetch, mirror=None,
                        copy=lambda text: True).run()
        self.assertEqual(len(channel.problems), 1)
        self.assertTrue(channel.problems[0].startswith("Das Sprachmodell antwortet nicht"), channel.problems[0])
        self.assertEqual(self.printed, printed_before)  # im Terminal genau wie vorher
        self.assertIn(channel.problems[0], self.printed)

    def test_cancel_from_another_thread_ends_the_command_and_the_session_goes_on(self) -> None:
        # Wie die Oberflaeche: Die Sitzung laeuft in einem eigenen Thread, der Kanal setzt je Befehl frische
        # Haken (in ask_text, also im Thread der Sitzung), Esc kommt aus einem anderen Thread.
        requested = threading.Event()

        async def slow(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            requested.set()
            await asyncio.sleep(30)
            return ModelResponse(parts=[TextPart(GOOD)])

        self.models["nachricht"] = FunctionModel(slow)
        steps: list[runtime.Step] = []
        commands: list[runtime.RunHooks] = []

        class Hooked(session.TerminalChannel):
            def ask_text(self, prompt: str) -> str:
                text = super().ask_text(prompt)
                commands.append(runtime.RunHooks(on_event=steps.append))
                runtime.RUN_HOOKS.set(commands[-1])
                return text

        channel = Hooked(Script("", "/ende"), self.printed.append, discard=lambda: None)
        meeting = session.Session(channel, lambda: NOW, self.store, self.profile, self.model_for, fetch=self.fetch,
                                  mirror=None, copy=lambda text: self.copied.append(text) or True)
        codes: list[int] = []

        def main() -> None:
            try:
                codes.append(meeting.run())
            finally:
                runtime.close_thread_loop()

        thread = threading.Thread(target=main, daemon=True)
        thread.start()
        self.assertTrue(requested.wait(5))
        started = time.monotonic()
        self.assertTrue(commands[-1].cancel())
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(codes, [0])
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result, self.copied), (OPEN, "", []))
        self.assertIn(errors.CANCELLED, self.printed)
        self.assertIn(f"#{move.id} zurückgelegt; Enter zeigt die nächste Aufgabe", self.text())
        self.assertEqual([(step.kind, step.agent) for step in steps],
                         [(runtime.START, "nachricht"), (runtime.REQUEST, "nachricht"), (runtime.CANCELLED, "nachricht")])
        self.assertEqual(self.store.runs_of(("nachricht",))[0]["status"], "fehler")
        self.assertEqual(self.store.runs_of(("einstieg",))[0]["status"], "ok")


class TestOtherCards(SessionCase):
    def test_preparation_card_with_e_is_done(self) -> None:
        self.plan(REVIEW)
        self.models["termin"] = replying(
            {"type": "sonstiges", "reason": "Titel nennt ein Review.", "deliverables": ["Stand des Lagers"]}
        )
        script = self.run_session("", "e", "/ende")
        self.assertEqual(self.task(PREPARATION).status, DONE)
        self.assertIn(session.CHOICE_PROMPT, script.prompts)
        self.assertIn("- Stand des Lagers", self.text())

    def test_later_holds_only_for_this_session(self) -> None:
        number = self.store.add_task("manuell", "Reisekosten abrechnen", "intern", MONDAY, "test")
        self.run_session("/weiter", "s", "", "/ende")
        self.assertEqual(self.task("manuell").status, OPEN)
        self.assertIn("Keine offene Aufgabe mehr. 1 für später zurückgelegt", self.text())
        self.printed.clear()
        self.run_session("", "a", "/ende")
        self.assertEqual(self.task("manuell").status, REJECTED)
        self.assertIn(f"#{number} Reisekosten abrechnen", self.text())
        self.assertEqual(self.calls, [])

    def test_enter_on_a_choice_skips_nothing(self) -> None:
        self.store.add_task("manuell", "Reisekosten abrechnen", "intern", MONDAY, "test")
        script = self.run_session("", "", "x", "e", "/ende")
        self.assertEqual(self.task("manuell").status, DONE)
        self.assertEqual(script.prompts.count(session.CHOICE_PROMPT), 3)
        self.assertIn("Enter wählt hier nichts.", self.text())
        self.assertIn("Nicht erkannt: „x“.", self.text())

    def test_every_session_leaves_a_run(self) -> None:
        self.run_session("/ende")
        self.run_session()  # Ende der Eingabe
        runs = self.store.runs_of(("einstieg",))
        self.assertEqual([(run["status"], run["summary"]) for run in runs], [("ok", "0 Karten, 0 später")] * 2)
        self.assertEqual(self.calls, [])  # ohne Tastendruck kein Modell


class TestPlan(SessionCase):
    def test_plan_and_passt_approve_without_a_model(self) -> None:
        self.calendar = [STEERING, REVIEW]
        script = self.run_session("/plan", "passt", "/ende")
        self.assertEqual(self.calls, [])
        approval = self.store.runs_of(("freigabe",))[0]
        self.assertEqual((approval["status"], approval["summary"]), ("ok", "2026-11-30 bis 2026-12-06: 0 herausgenommen, 0 ergänzt"))
        self.assertIn(session.PLAN_CARD.question, script.prompts)
        text = self.text()
        self.assertIn("Aufgaben für 30.11.–06.12.2026", text)
        self.assertIn("Kurzfassung", text)
        self.assertIn("Alles klar, der Plan bleibt so.", text)
        self.assertIn("! Woche 30.11.–06.12. nicht geplant (/plan)", text)  # die Ansicht vorher

    def test_a_waiting_plan_is_shown_not_planned_again(self) -> None:
        self.calendar = [STEERING]
        plan_range(self.store, self.profile, MONDAY, SUNDAY, NOW, fetch=self.fetch)
        self.calendar = [STEERING, REVIEW]  # neu im Kalender: zeigt der Abgleich, nicht ein neuer Plan
        self.run_session("/plan", "", "/ende")
        self.assertEqual(len(self.store.runs_of(("planner",))), 1)
        self.assertEqual(self.store.runs_of(("freigabe",))[0]["status"], "ok")

    def test_a_change_goes_to_the_feedback_model(self) -> None:
        self.calendar = [STEERING]
        self.models["rueckmeldung"] = replying({"remove": [1], "add": [], "unclear": ""})
        self.run_session("/plan", "nimm #1 raus", "/ende")
        self.assertEqual(self.calls, ["rueckmeldung"])
        self.assertEqual(next(task for task in self.store.tasks() if task.id == 1).status, REJECTED)
        self.assertIn("- raus: #1", self.text())

    def test_a_command_at_the_plan_card_approves_nothing(self) -> None:
        self.calendar = [STEERING]
        script = self.run_session("/plan", "/ende", "s", "/ende")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.runs_of(("freigabe",)), [])
        self.assertEqual(script.prompts.count(session.PLAN_CARD.question), 2)
        self.assertIn("„/ende“ geht erst nach dieser Karte.", self.text())
        self.assertIn("Nicht abgesegnet; der Plan wartet weiter.", self.text())
        self.assertEqual(script.answers, [])  # das zweite /ende beendete die Sitzung

    def test_j_at_the_plan_card_approves_without_a_model(self) -> None:
        self.calendar = [STEERING]
        self.run_session("/plan", "j", "/ende")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.store.runs_of(("freigabe",))[0]["status"], "ok")

    def test_unreadable_calendar_is_a_hint(self) -> None:
        def refuse(start: date, end: date) -> list[Event]:
            raise CalendarAccessError("Kein Zugriff auf den Kalender.")

        self.fetch = refuse
        self.run_session("/plan", "/aufgaben", "/ende")
        self.assertIn("Kein Zugriff auf den Kalender.", self.text())
        self.assertIn("Keine Aufgaben.", self.text())


class TestAsana(SessionCase):
    def setUp(self) -> None:
        super().setUp()
        self.asana = FakeAsana()
        self.journal = Journal(":memory:")
        self.addCleanup(self.journal.close)
        self.synced: list[datetime] = []
        self.tools = nullcontext(session.AsanaTools(self.asana.read, self.asana.write, self.journal, after=self.synced.append))
        self.models["asana_aktion"] = wishing({"aktion": "abschliessen", "aufgabe": "Angebot prüfen"})

    def test_nothing_happens_without_j(self) -> None:
        for answer in ("", "n", "a", "ja bitte"):
            script = Script(answer)
            self.session(script).execute("/asana Schließe Angebot prüfen ab")
            self.assertEqual(script.prompts, [EXECUTE_QUESTION])
        self.assertEqual(self.asana.written, [])
        self.assertEqual(self.synced, [])
        self.assertIn("Abgebrochen, nichts geändert.", self.text())

    def test_protocol_reads_only_the_local_journal_without_token(self) -> None:
        self.session(Script("j")).execute("/asana Schließe Angebot prüfen ab")
        self.printed.clear()

        def no_token(meeting: session.Session):
            raise AsanaAccessError("Kein Asana-Token gefunden. (Test)")

        # Wie python -m local_agents.asana_actions protokoll: ohne Token und ohne Asana.
        self.session(Script(), asana=no_token, journal=lambda: self.journal).execute("/asana protokoll")
        self.assertIn("Angebot prüfen", self.text())
        self.assertNotIn("Token", self.text())
        self.assertEqual(len(self.asana.written), 1)

    def test_j_executes_and_the_mirror_follows(self) -> None:
        self.session(Script("j")).execute("/asana Schließe Angebot prüfen ab")
        self.assertEqual(self.asana.written, [("PUT", "/tasks/t1", {"completed": True})])
        self.assertEqual(len(self.synced), 1)
        self.assertIn("Zurücknehmen: /asana rueckgaengig", self.text())  # der Befehl der Sitzung, nicht der Aufruf
        self.assertNotIn("python -m", self.text())
        self.printed.clear()
        self.session(Script("j")).execute("/asana rueckgaengig")
        self.assertEqual(self.asana.written[-1], ("PUT", "/tasks/t1", {"completed": False}))
        self.assertIn("Zurückgenommen.", self.text())

    def test_without_terminal_nothing_is_executed(self) -> None:
        self.session(Script("j"), interactive=False).execute("/asana Schließe Angebot prüfen ab")
        self.assertEqual(self.asana.written, [])
        self.assertIn(session.REFUSED, self.text())

    def test_the_description_model_comes_through_the_session(self) -> None:
        """Auch das Modell fuer Beschreibungen: Hinweis im Kanal, ohne Freigabe eine Rueckfrage."""

        def model_for(profile: Profile, agent: str, **options):
            self.calls.append(agent)
            options["notice"]("Hinweis: asana_beschreibung läuft über Ollama Cloud.")
            raise llm.CloudNotAllowed("asana_beschreibung ist nicht freigegeben.")

        meeting = session.Session(
            session.TerminalChannel(Script(), self.printed.append, discard=lambda: None), lambda: NOW,
            self.store, self.profile, model_for, fetch=self.fetch, mirror=None,
        )
        with session.live_asana(meeting, secret=lambda: "kein-echtes-token") as tools:
            with self.assertRaises(NoDescription) as raised:
                tools.drafter("Schulung Lieferketten", "")
        self.assertEqual(self.calls, ["asana_beschreibung"])
        self.assertIn("Hinweis: asana_beschreibung läuft über Ollama Cloud.", self.printed)
        self.assertIn("nicht freigegeben", str(raised.exception))

    def test_cli_hints_become_session_commands(self) -> None:
        meeting = self.session(Script())
        meeting.relay(ATTACH_HINT)
        meeting.relay(message_agent.KEPT)
        meeting.relay("Abgebrochen, nichts geändert.")
        self.assertEqual(
            self.printed,
            ["Passende Dateien anhängen: /asana Häng die passenden Dateien an die eben geänderte Aufgabe an",
             "Abgebrochen, nichts geändert."],
        )

    def test_without_sentence_a_hint(self) -> None:
        self.session(Script()).execute("/asana")
        self.assertIn("Was soll in Asana geschehen?", self.text())
        self.assertEqual(self.calls, [])


class TestMain(SessionCase):
    """Der echte Aufruf ``session.main``: Mit gepipter Eingabe wird nichts freigegeben."""

    def test_piped_input_approves_nothing(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        self.models["asana_aktion"] = wishing({"aktion": "abschliessen", "aufgabe": "Angebot prüfen"})
        asana, journal = FakeAsana(), Journal(":memory:")
        self.addCleanup(journal.close)
        tools = session.AsanaTools(asana.read, asana.write, journal)
        asked: list[str] = []

        class Chat:
            def ask(self, question: str) -> ask.Answer:
                asked.append(question)
                return ask.Answer("Antwort", ask.CODE, ask.Selection())

        piped = io.StringIO("\n\n/asana Schließe Angebot prüfen ab\nj\n/ende\n")
        out = io.StringIO()
        with mock.patch("sys.stdin", piped), contextlib.redirect_stdout(out):
            code = session.main(
                ["local_agents.session"], profile=self.profile, store=self.store, now=lambda: NOW,
                model_for=self.model_for, fetch=self.fetch, mirror=None,
                copy=lambda text: self.copied.append(text) or True,
                asana=lambda meeting: nullcontext(tools), conversation=lambda meeting: Chat(),
            )
        self.assertEqual(code, 0)
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result, self.copied), (IN_PROGRESS, GOOD, []))  # Entwurf nur gespeichert
        self.assertEqual(asana.written, [])
        self.assertEqual(out.getvalue().count(session.REFUSED), 2)
        self.assertEqual(asked, ["j"])  # das j aus der Pipe ist keine Freigabe, nur Text


class TestAttachGuard(AttachCase):
    """Anhaenge: "a" heisst hier nicht "alle"; ausgefuehrt wird nur mit Auswahl und j."""

    def setUp(self) -> None:
        super().setUp()
        self.asana = AttachingAsana()
        self.asana.tasks["t2"].update(name="Schulung Lieferketten", notes="Kanban und Zugsteuerung erklären.")
        self.journal = Journal(":memory:")
        self.addCleanup(self.journal.close)
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.printed: list[str] = []

    def attach(self, *answers: str) -> Script:
        script = Script(*answers)
        finder = lambda task, notes, preferred: self.find(task, notes, preferred)  # noqa: E731
        tools = session.AsanaTools(self.asana.read, self.asana.write, self.journal, finder=finder)
        channel = session.TerminalChannel(script, self.printed.append, discard=lambda: None)
        model = wishing({"aktion": "anhaenge", "aufgabe": "Schulung Lieferketten"})
        meeting = session.Session(
            channel, lambda: NOW, self.store, self.profile, lambda profile, agent, **options: model,
            fetch=lambda start, end: [], mirror=None, asana=lambda meeting: nullcontext(tools),
        )
        meeting.execute("/asana Häng die passenden Dateien an")
        return script

    def test_a_and_j_choose_nothing(self) -> None:
        for answer in ("a", "j", "ja", ""):
            script = self.attach(answer)
            self.assertEqual(script.prompts, [ATTACH_QUESTION])
        self.assertEqual(self.asana.attachments, {})
        self.assertIn("Bitte „alle“ oder Nummern wie 1,3 eintippen", "\n".join(self.printed))

    def test_a_choice_still_needs_j(self) -> None:
        script = self.attach("alle", "")
        self.assertEqual(script.prompts[1], "Anhängen (alle)? Ausführen? (j/n) ")
        self.assertEqual(self.asana.attachments, {})
        self.attach("1", "j")
        self.assertEqual([a["name"] for a in self.asana.attachments.values()], ["Folien Lieferketten.pptx"])

    def test_unknown_question_counts_as_a_choice(self) -> None:
        said: list[str] = []
        channel = session.TerminalChannel(Script("j"), said.append, discard=lambda: None)
        self.assertEqual(session.asana_confirm(channel)("Wirklich? (j/n) "), "n")


INSTALLED = [
    model_choice.Installed("bge-m3:latest", 1_157_672_605, "566.70M", "F16", "bert", ("embedding",)),
    model_choice.Installed("gemma4:26b", 15_634_199_946, "25.2B", "Q4_0", "gemma4", ("completion", "tools")),
    model_choice.Installed("gpt-oss:20b-ctx16k", 13_793_441_582, "20.9B", "MXFP4", "gpt-oss", ("completion", "tools"), 16384),
    model_choice.Installed("mistral:7b", 4_100_000_000, "7.2B", "Q4_K_M", "llama", ("completion",), 16384),
]
MODELS_TEXT = """\
[person]
name = "Alex Beispiel"

[models]
default = "gpt-oss:20b-ctx16k"  # fuer alle
fragen = "qwen-turbo:iq3-m-ctx16k"
"""


class TestChooseModel(SessionCase):
    """/model AGENT MODELL: ein lokal installiertes Modell ins Profil, ab dem naechsten Befehl."""

    def setUp(self) -> None:
        super().setUp()
        self.profile_file = self.folder / "profile.toml"
        self.profile_file.write_text(MODELS_TEXT, encoding="utf-8")
        self.profile = dataclasses.replace(PROFILE, models={"default": "gpt-oss:20b-ctx16k", "fragen": "qwen-turbo:iq3-m-ctx16k"})
        self.seen: list[Profile] = []
        self.lists = 0

    def installed(self) -> list[model_choice.Installed]:
        self.lists += 1
        return INSTALLED

    def choose(self, *answers: str, **extra) -> session.Session:
        current = self.session(
            Script(*answers, "/ende"), installed=self.installed, on_profile=self.seen.append, **extra
        )
        self.assertEqual(current.run(), 0)
        return current

    def test_a_model_for_one_agent(self) -> None:
        current = self.choose("/model status gemma4:26b")
        self.assertEqual(current.profile.models["status"], "gemma4:26b")
        self.assertIn('status = "gemma4:26b"', self.profile_file.read_text(encoding="utf-8"))
        self.assertEqual([profile.models.get("status") for profile in self.seen], ["gemma4:26b"])
        text = self.text()
        self.assertIn("status (Status-Agent) nutzt jetzt gemma4:26b, lokal.", text)
        self.assertIn("Gespeichert unter [models] in", text)
        self.assertIn("16K festlegen: python -m local_agents.context_window einrichten gemma4:26b", text)
        self.assertEqual(self.calls, [])  # gewaehlt wird ohne Modell

    def test_the_default_goes_to_every_agent(self) -> None:
        self.profile_file.write_text(MODELS_TEXT + 'planner = "ollama:mistral:7b"\nnachricht = "claude-abo:sonnet"  # Abo\n', encoding="utf-8")
        self.profile = dataclasses.replace(
            self.profile, models={**self.profile.models, "planner": "ollama:mistral:7b", "nachricht": "claude-abo:sonnet"}
        )
        current = self.choose("/model standard gemma4:26b")
        self.assertEqual(current.profile.models, {"default": "gemma4:26b"})  # eigene Eintraege entfallen, auch das Abo
        text = self.profile_file.read_text(encoding="utf-8")
        self.assertIn('default = "gemma4:26b"  # fuer alle', text)
        self.assertNotIn("fragen", text)
        self.assertIn("[person]", text)
        for agent in llm.AGENT_CLASSES:
            self.assertEqual(current.profile.model_for(agent), "gemma4:26b")  # jeder Agent bekommt es, auch rueckmeldung
        said = self.text()
        self.assertIn("Standard ist jetzt gemma4:26b, lokal; das gilt jetzt für alle Agenten.", said)
        self.assertIn(
            "Eigene Einträge entfernt: planner (ollama:mistral:7b), nachricht (claude-abo:sonnet), fragen (qwen-turbo:iq3-m-ctx16k).", said
        )
        self.assertNotIn("Ohne eigenen Eintrag folgen", said)
        self.assertEqual(len(self.seen), 1)  # ein Schreibvorgang, ein neues Profil

    def test_the_same_default_still_clears_own_entries(self) -> None:
        current = self.choose("/model standard gpt-oss:20b-ctx16k")
        self.assertEqual(current.profile.models, {"default": "gpt-oss:20b-ctx16k"})
        said = self.text()
        self.assertIn("Standard bleibt gpt-oss:20b-ctx16k, lokal; das gilt jetzt für alle Agenten.", said)
        self.assertIn("Eigene Einträge entfernt: fragen (qwen-turbo:iq3-m-ctx16k).", said)
        self.assertIn('default = "gpt-oss:20b-ctx16k"  # fuer alle', self.profile_file.read_text(encoding="utf-8"))

    def test_the_default_from_the_code_also_goes_to_every_agent(self) -> None:
        current = self.choose("/model standard standard")
        self.assertEqual(current.profile.models, {})
        self.assertIn("Standard ist jetzt gpt-oss:20b (aus dem Code), lokal; das gilt jetzt für alle Agenten.", self.text())

    def test_the_old_word_still_works(self) -> None:
        current = self.choose("/modell status gemma4:26b")
        self.assertEqual(current.profile.models["status"], "gemma4:26b")

    def test_standard_takes_the_own_entry_back(self) -> None:
        current = self.choose("/model fragen standard")
        self.assertNotIn("fragen", current.profile.models)
        self.assertNotIn("fragen", self.profile_file.read_text(encoding="utf-8"))
        self.assertIn("fragen hat keinen eigenen Eintrag mehr und nutzt gpt-oss:20b-ctx16k (Standard), lokal.", self.text())
        self.assertEqual(self.lists, 0)  # zurueck auf den Standard braucht Ollama nicht

    def test_a_name_that_looks_like_a_provider_and_without_tools(self) -> None:
        current = self.choose("/model termin mistral:7b")
        self.assertEqual(current.profile.models["termin"], "ollama:mistral:7b")
        self.assertIn("ruft laut Ollama keine Werkzeuge auf", self.text())
        self.assertNotIn("16K festlegen", self.text())

    def test_nothing_is_written_for_wrong_input(self) -> None:
        current = self.choose(
            "/model gespraech gemma4:26b", "/model fragen qwen9:1b", "/model fragen bge-m3", "/model fragen",
            "/model fragen qwen-turbo:iq3-m-ctx16k",
        )
        self.assertEqual(self.profile_file.read_text(encoding="utf-8"), MODELS_TEXT)
        self.assertEqual(current.profile, self.profile)
        self.assertEqual(self.seen, [])
        text = self.text()
        self.assertIn("Unbekannter Agent „gespraech“. Agenten: default, kalender,", text)
        self.assertIn("„qwen9:1b“ ist im lokalen Ollama nicht installiert. Zur Wahl: gemma4:26b, gpt-oss:20b-ctx16k, mistral:7b.", text)
        self.assertIn("„bge-m3“ schreibt keinen Text.", text)
        self.assertIn(session.MODEL_USAGE, text)

    def test_outside_names_are_not_offered_here(self) -> None:
        cloud = [*INSTALLED, model_choice.Installed("mein-gpt:latest", remote=True)]  # remote_host ohne „cloud“ im Namen
        self.installed = lambda: cloud
        self.choose(
            "/model fragen gpt-oss:120b-cloud", "/model fragen claude-abo:sonnet", "/model fragen GPT-OSS:120B-CLOUD",
            "/model fragen mein-gpt", "/model liste",
        )
        text = self.text()
        self.assertIn("„gpt-oss:120b-cloud“ läuft außerhalb des Rechners (Ollama Cloud); hier wählst du nur lokal", text)
        self.assertIn("„claude-abo:sonnet“ läuft außerhalb des Rechners (Claude-Abo)", text)
        self.assertIn("„GPT-OSS:120B-CLOUD“ läuft außerhalb des Rechners (Ollama Cloud)", text)
        self.assertIn("„mein-gpt“ läuft außerhalb des Rechners (Ollama Cloud)", text)
        self.assertIn("Außerhalb des Rechners (Ollama Cloud), hier nicht wählbar: mein-gpt:latest", text)
        self.assertIn(llm.SETUP_COMMAND, text)
        self.assertNotIn("Laden: ollama pull", text)
        self.assertEqual(self.profile_file.read_text(encoding="utf-8"), MODELS_TEXT)

    def test_the_context_hint_names_the_model_as_the_profile_does(self) -> None:
        named = [*INSTALLED, model_choice.Installed("ollama:v1", 1_000_000_000, capabilities=("completion", "tools"))]
        self.installed = lambda: named
        current = self.choose("/model status ollama:v1")
        self.assertEqual(current.profile.models["status"], "ollama:ollama:v1")
        self.assertIn("16K festlegen: python -m local_agents.context_window einrichten ollama:ollama:v1", self.text())

    def test_an_entry_written_differently_is_the_same_model(self) -> None:
        text = MODELS_TEXT.replace('fragen = "qwen-turbo:iq3-m-ctx16k"', 'fragen = "Gemma4:26B"')
        self.profile_file.write_text(text, encoding="utf-8")
        self.profile = dataclasses.replace(self.profile, models={"default": "gpt-oss:20b-ctx16k", "fragen": "Gemma4:26B"})
        current = self.choose("/model fragen gemma4:26b", "/model liste")
        self.assertEqual(current.profile.models["fragen"], "Gemma4:26B")
        self.assertIn("fragen nutzt schon Gemma4:26B (eigener Eintrag); nichts geändert.", self.text())
        self.assertIn("gemma4:26b          25.2B · Q4_0 · 15,6 GB · nutzt: fragen", self.text())
        self.assertEqual(self.profile_file.read_text(encoding="utf-8"), text)

    def test_the_file_counts_even_after_a_hand_edit(self) -> None:
        # Waehrend die Sitzung laeuft, kommt im Editor ein Eintrag dazu, auch einer ausserhalb des Rechners.
        self.profile_file.write_text(MODELS_TEXT + 'status = "claude-abo:sonnet"\n', encoding="utf-8")
        current = self.choose("/model standard gemma4:26b")
        self.assertEqual(current.profile.models, {"default": "gemma4:26b"})
        self.assertNotIn("status", self.profile_file.read_text(encoding="utf-8"))
        self.assertIn("Eigene Einträge entfernt: status (claude-abo:sonnet), fragen (qwen-turbo:iq3-m-ctx16k).", self.text())
        self.assertEqual(current.profile.model_for("status"), "gemma4:26b")

    def test_nothing_to_change_still_takes_the_hand_edit(self) -> None:
        self.profile_file.write_text(MODELS_TEXT.replace('default = "gpt-oss:20b-ctx16k"', 'default = "gemma4:26b"'), encoding="utf-8")
        current = self.choose("/model fragen qwen-turbo:iq3-m-ctx16k", "/model fragen standard")
        self.assertEqual(current.profile.models, {"default": "gemma4:26b"})
        self.assertIn("fragen hat keinen eigenen Eintrag mehr und nutzt gemma4:26b (Standard), lokal.", self.text())

    def test_the_same_model_changes_nothing(self) -> None:
        self.choose("/model fragen standard", "/model standard gpt-oss:20b-ctx16k", "/model status standard")
        self.assertIn("default nutzt schon gpt-oss:20b-ctx16k (eigener Eintrag); nichts geändert.", self.text())
        self.assertIn("status nutzt schon gpt-oss:20b-ctx16k (Standard); nichts geändert.", self.text())
        self.assertEqual(len(self.seen), 1)  # nur das erste schrieb etwas

    def test_ollama_down_is_a_hint_and_the_session_goes_on(self) -> None:
        from local_agents.context_window import OllamaError

        def down() -> list:
            raise OllamaError("Ollama ist nicht erreichbar: Connection refused")

        current = self.session(Script("/model status gemma4:26b", "/aufgaben", "/ende"), installed=down)
        self.assertEqual(current.run(), 0)
        self.assertIn("Ollama ist nicht erreichbar", self.text())
        self.assertIn("Keine Aufgaben.", self.text())  # der naechste Befehl geht
        self.assertEqual(self.profile_file.read_text(encoding="utf-8"), MODELS_TEXT)

    def test_ollama_off_is_named_while_the_llama_server_answers(self) -> None:
        listed = model_choice.Available([model_choice.Installed("llamacpp:qwen", server="llamacpp")])
        listed.ollama_problem = "Ollama ist nicht erreichbar: Connection refused"
        self.installed = lambda: listed
        self.choose("/model fragen gemma4:26b", "/model liste")
        self.assertEqual(self.text().count("Ollama ist nicht erreichbar"), 2)
        self.assertNotIn("ollama pull", self.text())
        self.assertEqual(self.profile_file.read_text(encoding="utf-8"), MODELS_TEXT)

    def test_an_ollama_without_that_model_still_says_how_to_load_it(self) -> None:
        self.installed = lambda: model_choice.Available([])
        self.choose("/model fragen gemma4:26b")
        self.assertIn("ist im lokalen Ollama nicht installiert", self.text())
        self.assertIn("ollama pull", self.text())

    def test_a_model_of_the_llama_server(self) -> None:
        served = model_choice.Installed("llamacpp:unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS", 0, "35.0B", "", "", (), 32768, False, "llamacpp")
        self.installed = lambda: [*INSTALLED, served]
        current = self.choose("/model fragen llamacpp:unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS", "/model liste")
        self.assertEqual(current.profile.models["fragen"], "llamacpp:unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS")
        self.assertIn('fragen = "llamacpp:unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS"', self.profile_file.read_text(encoding="utf-8"))
        text = self.text()
        self.assertIn("nutzt jetzt unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS, lokal.", text)
        self.assertNotIn("kein festes Kontextfenster", text)
        self.assertIn("Lokal verfügbar (Ollama und llama.cpp), für Agenten geeignet:", text)
        self.assertIn("nutzt: fragen", text)

    def test_a_server_model_that_is_not_offered_does_not_send_you_to_ollama_pull(self) -> None:
        self.choose("/model fragen llamacpp:qwen")
        self.assertIn("bietet der llama-server gerade nicht an", self.text())
        self.assertNotIn("ollama pull", self.text())
        self.assertEqual(self.profile_file.read_text(encoding="utf-8"), MODELS_TEXT)

    def test_the_list(self) -> None:
        self.choose("/model liste")
        text = self.text()
        self.assertIn("Lokal installiert (Ollama), für Agenten geeignet:", text)
        self.assertIn("gpt-oss:20b-ctx16k  20.9B · MXFP4 · 13,8 GB · Kontext 16K · nutzt: Standard", text)
        self.assertIn("gemma4:26b          25.2B · Q4_0 · 15,6 GB", text)
        self.assertIn("Nicht angeboten (schreibt keinen Text, etwa nur Embeddings): bge-m3:latest", text)

    def test_the_overview_says_how_to_choose(self) -> None:
        self.choose("/model", "/model übersicht")
        self.assertEqual(self.text().count("Modell je Agent (Profil, Abschnitt [models]):"), 2)
        self.assertEqual(self.text().count(session.MODEL_USAGE), 2)

    def test_a_running_conversation_keeps_its_history_and_gets_the_new_model(self) -> None:
        test = self

        class Chat:
            model = None
            budget = 0

            def ask(self, question: str) -> ask.Answer:
                return ask.Answer(f"Antwort auf {question}", ask.CODE, ask.Selection())

        chat = Chat()
        self.models["fragen"] = writing("neu")
        with mock.patch.object(session, "conversation_budget", lambda profile: 24_000):
            current = self.choose("Was steht an?", "/model fragen gemma4:26b", "Und jetzt?", conversation=lambda s: chat)
        self.assertIs(current.chat, chat)
        self.assertIs(chat.model, self.models["fragen"])
        self.assertEqual(chat.budget, 24_000)
        self.assertEqual(self.calls, ["fragen"])
        test.assertIn("Antwort auf Und jetzt?", self.text())

    def test_another_agent_leaves_the_conversation_alone(self) -> None:
        class Chat:
            model = "alt"

            def ask(self, question: str) -> ask.Answer:
                return ask.Answer("ok", ask.CODE, ask.Selection())

        chat = Chat()
        self.choose("Was steht an?", "/model status gemma4:26b", conversation=lambda s: chat)
        self.assertEqual(chat.model, "alt")
        self.assertEqual(self.calls, [])


class TestCommands(SessionCase):
    def test_help_unknown_and_simple_commands(self) -> None:
        self.store.add_task("manuell", "Reisekosten abrechnen", "intern", MONDAY, "test")
        self.run_session("/hilfe", "/gibtsnicht", "/erledigt 1", "/erledigt x", "/notizen", "/model", "/ende")
        text = self.text()
        for command in session.COMMANDS:
            self.assertIn(f"/{command.name}", text)
        self.assertIn("Unbekannter Befehl „/gibtsnicht“", text)
        self.assertIn("Aufgabe #1: erledigt.", text)
        self.assertIn("Welche Aufgabe? Etwa: /erledigt 12", text)
        self.assertIn("Keine Bemerkungen.", text)
        self.assertIn("Modell je Agent", text)
        self.assertIn("  /model [Agent Modell]  Modell je Agent:", text)  # die Spalte laeuft nicht in den Text
        self.assertNotIn("/modell", text)  # das fruehere Wort steht in keiner Hilfe
        self.assertEqual(self.calls, [])

    def test_a_note_goes_the_scrum_master_way(self) -> None:
        story = Story("QG-3", "Login", "Anmeldung")
        self.models["scrum_master"] = replying({"remarks": [{"story": "QG-3", "text": "QG-3 ist abgenommen"}]})
        script = Script("/notizen QG-3 ist abgenommen", "/ende")
        self.session(script, stories=lambda profile: [("intern", story)]).run()
        notes = self.store.story_notes()
        self.assertEqual([(note.story, note.text, note.source) for note in notes], [("QG-3: Login", "QG-3 ist abgenommen", "einstieg")])
        self.assertIn("Vermerkt:", self.text())
        self.assertEqual(self.store.runs_of(("scrum_master",))[0]["status"], "ok")

    def test_a_note_about_removing_is_recorded_not_a_removal(self) -> None:
        story = Story("QG-4", "Eingabe", "Formular")
        older = self.store.add_story_note("QG-3: Login", "", "Abnahme mit Kunde klären", None, "Abnahme", "konsole")
        self.models["scrum_master"] = replying({"remarks": [{"story": "QG-4", "text": "altes Eingabefeld entfernen"}]})
        script = Script("/notizen QG-4: altes Eingabefeld entfernen", "/ende")
        self.session(script, stories=lambda profile: [("intern", story)]).run()
        notes = {note.id: note for note in self.store.story_notes()}
        self.assertEqual(notes[older.id].status, "offen")  # die fremde Bemerkung bleibt
        new = next(note for note in notes.values() if note.id != older.id)
        self.assertEqual((new.story, new.text, new.status), ("QG-4: Eingabe", "altes Eingabefeld entfernen", "offen"))
        self.assertIn(f"Zurücknehmen: /notizen entfernen {new.id}", self.text())

    def test_removing_needs_a_number(self) -> None:
        first = self.store.add_story_note("QG-3: Login", "", "Abnahme klären", None, "Abnahme", "konsole")
        second = self.store.add_story_note("QG-3: Login", "", "Daten fehlen", None, "Daten", "konsole")
        self.run_session(f"/notizen entfernen #{second.id}, 99", "/ende")
        status = {note.id: note.status for note in self.store.story_notes()}
        self.assertEqual(status, {first.id: "offen", second.id: "entfernt"})
        self.assertIn(f"Entfernt: #{second.id}", self.text())
        self.assertIn("Bemerkung #99 gibt es nicht.", self.text())
        self.assertEqual(self.calls, [])

    def test_tasks_follow_the_calendar(self) -> None:
        self.plan(STEERING)
        clock = [NOW]
        channel = session.TerminalChannel(Script(), self.printed.append, discard=lambda: None)
        meeting = session.Session(channel, lambda: clock[0], self.store, self.profile, self.model_for,
                                  fetch=self.fetch, mirror=None)
        meeting.execute("/heute")
        self.calendar = [meeting_at(STEERING, datetime(2026, 12, 3, 14, 0))]  # verschoben auf Donnerstag
        clock[0] = NOW + session.REFRESH_AFTER + timedelta(minutes=1)
        self.printed.clear()
        meeting.execute("/aufgaben")
        text = self.text()
        self.assertIn("verschoben: Steuerkreis intern", text)
        self.assertLess(text.index("Kalender abgeglichen"), text.index("Vorbereitung"))  # erst abgleichen, dann zeigen
        self.assertIn("Do 03.12. 14:00", text)

    def test_free_text_is_a_read_only_question_with_history(self) -> None:
        built: list[object] = []

        class Chat:
            def __init__(self) -> None:
                self.asked: list[str] = []

            def ask(self, question: str) -> ask.Answer:
                self.asked.append(question)
                return ask.Answer(f"Antwort {len(self.asked)}", ask.CODE, ask.Selection())

        def conversation(meeting: session.Session) -> Chat:
            built.append(Chat())
            return built[-1]

        self.run_session("Was ist QG-3?", "und warum?", "/ende", conversation=conversation)
        self.assertEqual(len(built), 1)
        self.assertEqual(built[0].asked, ["Was ist QG-3?", "und warum?"])
        self.assertEqual(self.text().count(session.QUESTION_HINT), 2)
        self.assertIn("Antwort 2", self.text())

    def test_typed_ahead_keys_are_dropped_before_every_approval_and_choice(self) -> None:
        events: list[str] = []

        def ask(prompt: str) -> str:
            events.append("frage")
            return "j"

        channel = session.TerminalChannel(ask, events.append, discard=lambda: events.append("verworfen"))
        card = session.Card("Ausführen? (j/n) ", (session.YES,), lines=("Plan",))
        self.assertEqual(channel.approve(card).choice, "ja")
        self.assertEqual(channel.choose("j/n? ", (session.YES, session.NO)), session.YES)
        self.assertEqual(events, ["Plan", "verworfen", "frage", "verworfen", "frage"])

    def test_terminal_output_has_no_control_characters(self) -> None:
        said: list[str] = []
        session.TerminalChannel(Script(), said.append).say("Hallo\x1b[2J Welt\nzweite Zeile\x07")
        self.assertEqual(said, ["Hallo Welt\nzweite Zeile"])


if __name__ == "__main__":
    unittest.main()
