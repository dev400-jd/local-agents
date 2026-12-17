"""Tests fuer die Vollbild-Oberflaeche „Mein Tag“ mit Pilot: echte Sitzung im eigenen Thread, geskriptete Modelle.

Ohne Textual werden sie uebersprungen. Gewartet wird nie fest, sondern mit
Zeitlimit auf einen Zustand (``until``); der Tastenschutz laeuft auf einer Uhr
zum Einsetzen, langsame Modelle warten auf ein threading.Event.
"""

import asyncio
import contextlib
import dataclasses
import io
import os
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path
from unittest import mock

os.environ["LOCAL_AGENTS_ASANA_DB"] = "/gibt/es/nicht/asana.db"  # nie den echten Spiegel lesen

from pydantic_ai import models  # noqa: E402
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart  # noqa: E402
from pydantic_ai.models.function import AgentInfo, FunctionModel  # noqa: E402

from local_agents import agent as defaults  # noqa: E402
from local_agents import ask, asana_actions, errors, llm, model_choice, runtime, session  # noqa: E402
from local_agents.asana_actions import Journal  # noqa: E402
from local_agents.planner_agent import MOVE, PREPARATION  # noqa: E402
from local_agents.profile import Profile  # noqa: E402
from local_agents.session import Card, Option  # noqa: E402
from local_agents.store import DONE, IN_PROGRESS, OPEN, Store  # noqa: E402
from tests.test_asana_actions import FakeAsana, wishing  # noqa: E402
from tests.test_session import (  # noqa: E402
    GOOD,
    INSTALLED,
    MODELS_TEXT,
    NOW,
    PROFILE,
    STEERING,
    SessionCase,
    failing,
    meeting,
    replying,
    writing,
)

models.ALLOW_MODEL_REQUESTS = False

HAS_TEXTUAL = find_spec("textual") is not None
if HAS_TEXTUAL:
    from textual import events
    from textual.content import Content
    from textual.widgets import Static

    from local_agents import tui, tui_channel

WIDE = (120, 40)
CLOSE_ASANA = "/asana Schließe Angebot prüfen ab"
PREPARED = {"type": "sonstiges", "reason": "Steuerkreis.", "deliverables": ["Stand"]}


class FakeClock:
    """Die Uhr des Tastenschutzes; steht still, bis der Test sie vorstellt."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def held(gate: threading.Event, text: str, asked: threading.Event | None = None) -> FunctionModel:
    """Ein Modell, das erst antwortet, wenn ``gate`` gesetzt ist (aus dem Test-Thread)."""

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if asked is not None:
            asked.set()
        while not gate.is_set():
            await asyncio.sleep(0.01)
        return ModelResponse(parts=[TextPart(text)])

    return FunctionModel(respond)


def slow() -> FunctionModel:
    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        await asyncio.sleep(30)
        return ModelResponse(parts=[TextPart(GOOD)])

    return FunctionModel(respond)


@unittest.skipUnless(HAS_TEXTUAL, "Textual fehlt: pip install -e '.[ui]'")
class TuiCase(unittest.IsolatedAsyncioTestCase):
    status_seconds = 3600.0

    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Datenbank und Profil fuer /model: nie die echten.
        environment = {"LOCAL_AGENTS_DB": str(self.folder / "agents.db"), "LOCAL_AGENTS_PROFILE": str(self.folder / "profile.toml")}
        self.enterContext(mock.patch.dict(os.environ, environment))
        self.enterContext(mock.patch.object(defaults, "OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"))
        self.enterContext(mock.patch.object(defaults, "LLAMACPP_BASE_URL", "http://127.0.0.1:9931/v1"))
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.calendar: list = []
        self.copied: list[str] = []
        self.calls: list[str] = []
        self.models: dict[str, object] = {}
        self.asked: list[str] = []
        self.answer_gate: threading.Event | None = None
        self.asana = FakeAsana()
        self.clock = FakeClock()
        self.status_threads: list[threading.Thread] = []
        self.profile = PROFILE

    async def asyncSetUp(self) -> None:
        # IsolatedAsyncioTestCase laeuft im Debug-Modus; ein Neuaufbau des Schirms darf laenger als 0,1 s dauern.
        asyncio.get_running_loop().slow_callback_duration = 2.0

    # wie SessionCase in tests/test_session.py
    fetch = SessionCase.fetch
    plan = SessionCase.plan

    def model_for(self, profile: Profile, agent: str, **options):
        self.calls.append(agent)
        return self.models[agent]

    def task(self, kind: str):
        return next(task for task in self.store.tasks() if task.kind == kind)

    def conversation(self, meeting: session.Session):
        test = self

        class Chat:
            def ask(self, question: str) -> ask.Answer:
                test.asked.append(question)
                if test.answer_gate is not None:
                    test.answer_gate.wait(5)
                return ask.Answer(f"Antwort auf {question}", ask.CODE, ask.Selection())

        return Chat()

    @contextmanager
    def asana_tools(self, meeting: session.Session):
        # Das Protokoll entsteht im Sitzungs-Thread (sqlite mit check_same_thread) und schliesst dort.
        journal = Journal(str(self.folder / "journal.db"))
        try:
            yield session.AsanaTools(self.asana.read, self.asana.write, journal)
        finally:
            journal.close()

    def status(self, now: datetime) -> str:
        self.status_threads.append(threading.current_thread())
        return f"Stand {len(self.status_threads)}"

    @staticmethod
    def no_ollama() -> list:
        """Ersatz fuer das lokale Ollama in Tests, die keine Modelle brauchen: nie das echte fragen."""
        return []

    def make_app(self, run=None, installed=None, **extra) -> "tui.MeinTagApp":
        installed = installed or self.no_ollama
        def live(channel: "tui_channel.TextualChannel") -> int:
            options = dict(
                fetch=self.fetch, mirror=None, copy=lambda text: self.copied.append(text) or True,
                on_view=channel.show_view, on_profile=channel.show_profile, conversation=self.conversation,
                stories=lambda profile: [], asana=self.asana_tools,
            )
            options["installed"] = installed
            options.update(extra)
            current = session.Session(channel, lambda: NOW, self.store, self.profile, self.model_for, **options)
            return tui_channel.run_session(channel, current)

        return tui.MeinTagApp(
            self.profile, run or live, status_source=self.status, now=lambda: NOW, clock=self.clock,
            status_seconds=self.status_seconds, installed=installed, profile_file=extra.get("profile_file"),
        )

    # Warten ohne feste Zeiten

    async def until(self, pilot, condition, timeout: float = 5.0, what: str = "") -> None:
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                self.fail(f"nicht erreicht: {what}\n--- Verlauf ---\n{self.transcript(pilot.app)}")
            await pilot.pause(0.02)

    async def ready(self, pilot) -> None:
        await self.until(pilot, lambda: pilot.app.mode is tui.Mode.READY, what="bereit")

    async def focus_card(self, pilot) -> "tui.ApprovalCard":
        """Wartet auf eine offene Karte, bis sie den Fokus hat (die Uhr laeuft dafuer weiter); noch nicht scharf."""
        app = pilot.app
        await self.until(pilot, lambda: app.card is not None, what="Karte")
        card = app.card
        deadline = time.monotonic() + 5
        while app.focused is not card:
            if time.monotonic() > deadline:
                self.fail("Die Karte bekam keinen Fokus")
            self.clock.now += 0.31
            await pilot.pause(0.05)
        return card

    async def open_card(self, pilot) -> "tui.ApprovalCard":
        """Wartet auf eine Karte mit Fokus und stellt die Uhr ueber den Tastenschutz hinaus."""
        card = await self.focus_card(pilot)
        self.clock.now += 0.31
        return card

    @staticmethod
    def transcript(app) -> str:
        return "\n".join(app.history.lines)

    async def send(self, pilot, text: str) -> None:
        """Eine lange Zeile auf einmal in die Eingabe, dann Enter (Tippen Zeichen fuer Zeichen ist langsam)."""
        pilot.app.prompt.value = text
        await pilot.press("enter")

    async def type_slowly(self, pilot, text: str, pause: float = 0.35) -> None:
        """Tippen mit Pausen: Jede Taste kommt ``pause`` Sekunden (Uhr des Tastenschutzes) nach der vorigen."""
        for character in text:
            self.clock.now += pause
            await pilot.press(character)
            await pilot.pause(0.02)


class TestQuestionsAndDrafts(TuiCase):
    async def test_a_question_goes_to_the_conversation_and_back(self) -> None:
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press(*"Was steht an?", "enter")
            await self.until(pilot, lambda: "Antwort auf Was steht an?" in self.transcript(app), what="Antwort")
            await self.ready(pilot)
            self.assertEqual(self.asked, ["Was steht an?"])
            text = self.transcript(app)
            self.assertIn("› Was steht an?", text)
            self.assertIn(session.QUESTION_HINT, text)
            self.assertEqual(app.prompt.value, "")
            self.assertIs(app.focused, app.prompt)
            await pilot.press("ctrl+q")

    async def test_enter_takes_the_draft(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            card = await self.open_card(pilot)
            self.assertIn("Entwurf freigeben?", card.transcript)
            self.assertEqual(card.selected.decision, "uebernehmen")  # die Vorgabe ist hervorgehoben
            subject = app.history.query_one(".vorlage")  # der Entwurf direkt ueber der Karte ist hervorgehoben
            self.assertEqual(subject.transcript, GOOD)
            await pilot.press("enter")
            await self.ready(pilot)
            self.assertEqual(card.result, "→ Übernehmen")
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result, self.copied), (DONE, GOOD, [GOOD]))

    async def test_n_and_enter_drop_the_draft(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            card = await self.open_card(pilot)
            await pilot.press("n")
            await pilot.pause(0.05)
            self.assertFalse(card.resolved)  # eine Taste waehlt nur vor
            self.assertEqual(card.selected.decision, "verwerfen")
            self.assertIn("Enter: Verwerfen", card.hint_text)
            self.assertEqual(self.task(MOVE).status, IN_PROGRESS)
            await pilot.press("enter")
            await self.ready(pilot)
            self.assertIn("Entwurf verworfen", self.transcript(app))
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result, self.copied), (OPEN, "", []))

    async def test_a_typed_change_wish_redrafts(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            card = await self.open_card(pilot)
            await pilot.press("k")  # keine Option: der eigene Text beginnt in der Eingabe
            await self.until(pilot, lambda: app.text_mode and app.focused is app.prompt, what="Textmodus")
            self.assertEqual(app.prompt.value, "k")
            self.assertEqual(app.prompt.placeholder, tui.TEXT_PLACEHOLDER)
            await self.send(pilot, app.prompt.value + "ürzer bitte")
            await self.until(pilot, lambda: card.resolved, what="entschieden")
            self.assertEqual(card.result, "→ eigener Text: „kürzer bitte“")
            second = await self.open_card(pilot)  # der neue Entwurf
            self.assertIsNot(second, card)
            await pilot.press("enter")
            merken = await self.open_card(pilot)  # „merken?“ fuer den Aenderungswunsch
            self.assertIn("merken", merken.transcript)
            await pilot.press("enter")  # Vorgabe: nein
            await self.ready(pilot)
        self.assertEqual(self.task(MOVE).status, DONE)
        self.assertEqual(self.store.preferences("nachricht"), [])
        self.assertEqual(len(self.store.runs_of(("nachricht",))), 2)

    async def test_esc_sets_the_card_aside(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        self.models["termin"] = replying(PREPARED)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            card = await self.open_card(pilot)
            await pilot.press("escape")
            await self.ready(pilot)
            move = self.task(MOVE)
            self.assertEqual(card.result, tui.SET_ASIDE)
            self.assertIn(f"#{move.id} später; der Entwurf bleibt gespeichert", self.transcript(app))
            await pilot.press("enter")
            choice = await self.open_card(pilot)
            self.assertEqual(choice.kind, "choose")  # die Vorbereitung, nicht wieder der Entwurf
            self.assertIn(f"#{self.task(PREPARATION).id} Vorbereitung", self.transcript(app))
            await pilot.press("ctrl+d")  # an einer Karte wie Esc
            await self.ready(pilot)
            self.assertEqual(choice.result, tui.SET_ASIDE)
        self.assertEqual((self.task(MOVE).status, self.task(MOVE).result), (IN_PROGRESS, GOOD))
        self.assertEqual(self.task(PREPARATION).status, OPEN)

    async def test_esc_hints_follow_the_focus(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            card = await self.open_card(pilot)
            at_card = tui.AT_CARD_PLACEHOLDER.format(esc=tui.ESC_ASIDE)
            self.assertEqual(app.prompt.placeholder, at_card)  # nicht „Esc wechselt zur Karte“: Esc legt hier beiseite
            self.assertIn("Esc: beiseitelegen", card.query_one(".fuss", Static).content.plain)
            await pilot.click(app.prompt)
            await self.until(pilot, lambda: app.focused is app.prompt, what="Fokus in der Eingabe")
            self.assertEqual(app.prompt.placeholder, tui.CARD_PLACEHOLDER)
            await pilot.press("enter")
            await pilot.pause(0.05)
            self.assertEqual(card.hint_text, tui.CARD_FIRST)
            self.assertIn("Esc wechselt zur Karte", tui.CARD_FIRST)  # und nicht: Esc legt sie beiseite
            await pilot.press("escape")  # wie der Hinweis sagt: zur Karte, nichts beiseitegelegt
            await self.until(pilot, lambda: app.focused is card, what="Fokus auf der Karte")
            self.assertFalse(card.resolved)
            self.assertEqual(app.prompt.placeholder, at_card)
            await pilot.press("ctrl+p")  # an der Karte: der Hinweis der Palette nennt, was Esc hier tut
            await self.until(pilot, lambda: type(app.screen).__name__ == "CommandPalette", what="Palette")
            await pilot.press(*"heute")
            await pilot.pause(0.3)
            await pilot.press("enter")
            first_at_card = tui.CARD_FIRST_AT_CARD.format(esc=tui.ESC_ASIDE)
            await self.until(pilot, lambda: first_at_card in app.hints, what="Hinweis an der Karte")
            self.clock.now += 0.31
            await pilot.press("k")  # eigener Text
            await self.until(pilot, lambda: app.text_mode and app.focused is app.prompt, what="Textmodus")
            await self.send(pilot, "/plan")  # ein Befehl an der Karte: die Sitzung fragt noch einmal
            await pilot.pause(0.05)
            self.assertIn("(Esc: zurück zur Karte)", card.hint_text)  # aus der Eingabe fuehrt Esc zur Karte
            self.assertNotIn("Strg+C", card.hint_text)
            await pilot.press("escape")
            await self.until(pilot, lambda: app.focused is card, what="zurück an der Karte")
            self.assertEqual(app.prompt.border_title, tui.PROMPT_TITLES["text_at_card"])
            self.assertFalse(card.resolved)
            self.clock.now += 0.31
            await pilot.press("escape")
            await self.ready(pilot)
            self.assertEqual(card.result, tui.SET_ASIDE)
        self.assertEqual(self.copied, [])
        self.assertEqual(self.calls, ["nachricht"])

    async def test_space_chooses_nothing(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            card = await self.open_card(pilot)
            await pilot.press("space")
            await pilot.pause(0.05)
            self.assertFalse(card.resolved)
            self.assertEqual(card.hint_text, tui.SPACE_HINT)
            self.assertEqual(self.copied, [])
            await pilot.press("escape")
            await self.ready(pilot)
            await self.send(pilot, "/plan")
            plan = await self.open_card(pilot)
            self.assertIn("Plan absegnen?", plan.transcript)
            await pilot.press("space")
            await pilot.pause(0.05)
            self.assertFalse(plan.resolved)
            await pilot.press("escape")
            await self.ready(pilot)
            self.assertIn("Nicht abgesegnet; der Plan wartet weiter.", self.transcript(app))
        self.assertEqual(self.task(MOVE).status, IN_PROGRESS)


class TestGuard(TuiCase):
    async def test_keys_before_the_guard_do_nothing(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            card = await self.focus_card(pilot)  # Fokus, aber noch nicht scharf
            await pilot.press("n", "enter")
            await pilot.pause(0.05)
            self.assertFalse(card.resolved)
            self.assertEqual(card.typed, "")
            self.clock.now += 0.2  # 0,3 s nach dem Fokus, aber nur 0,2 s nach der letzten Taste
            await pilot.press("n", "enter")
            await pilot.pause(0.05)
            self.assertFalse(card.resolved)
            self.assertEqual(self.task(MOVE).status, IN_PROGRESS)
            self.clock.now += 0.31
            await pilot.press("n")
            self.clock.now += 0.05
            await pilot.press("enter")
            await self.ready(pilot)
        self.assertEqual((self.task(MOVE).status, self.task(MOVE).result), (OPEN, ""))

    async def test_typing_while_a_draft_appears_decides_nothing(self) -> None:
        self.plan(STEERING)
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.models["nachricht"] = held(gate, GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            await self.type_slowly(pilot, "kü")  # waehrend das Modell schreibt
            gate.set()
            await self.until(pilot, lambda: app.card is not None, what="Karte")
            await self.type_slowly(pilot, "rzer")
            await pilot.pause(0.3)
            card = app.card
            self.assertIs(app.focused, app.prompt)  # wer tippt, dem nimmt die Karte den Fokus nicht
            self.assertEqual(app.prompt.value, "kürzer")
            self.assertIn(tui.TO_CARD, card.query_one(".fuss", Static).content.plain)
            self.clock.now += 0.35
            await pilot.press("enter")
            await pilot.pause(0.05)
            self.assertFalse(card.resolved)
            self.assertEqual(card.hint_text, tui.CARD_FIRST)
            self.assertEqual(app.prompt.value, "kürzer")
            self.assertEqual(self.calls, ["nachricht"])  # kein zweiter Entwurf
            self.assertEqual((self.task(MOVE).status, self.task(MOVE).result), (IN_PROGRESS, GOOD))
            await pilot.press("escape")  # zur Karte (wie Tab): das Angefangene liegt beiseite
            await self.until(pilot, lambda: app.focused is card, what="Fokus auf der Karte")
            self.assertEqual(app.prompt.value, "")
            self.clock.now += 0.31
            await pilot.press("x")  # Fokus kam aus einer angefangenen Zeile: kein Textmodus ueber Buchstaben
            await pilot.pause(0.05)
            self.assertFalse(app.text_mode)
            self.assertEqual(card.hint_text, tui.TAB_FOR_TEXT)
            await pilot.press("escape")
            await self.ready(pilot)
            self.assertEqual(app.prompt.value, "kürzer")  # wieder da, nicht gesendet
        self.assertEqual(self.asked, [])
        self.assertEqual((self.task(MOVE).status, self.task(MOVE).result, self.copied), (IN_PROGRESS, GOOD, []))

    async def test_typing_while_an_asana_card_appears_writes_nothing(self) -> None:
        self.models["asana_aktion"] = wishing({"aktion": "abschliessen", "aufgabe": "Angebot prüfen"})
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.send(pilot, CLOSE_ASANA)
            await self.until(pilot, lambda: app.card is not None, what="Karte")
            await self.type_slowly(pilot, "ja")  # die Karte kam gerade, als getippt wurde
            await pilot.press("enter")
            await pilot.pause(0.05)
            self.assertFalse(app.card.resolved)
            self.assertEqual(app.prompt.value, "ja")
            self.assertEqual(self.asana.written, [])
            await pilot.press("tab")
            card = app.card
            await self.until(pilot, lambda: app.focused is card, what="Fokus")
            self.clock.now += 0.31
            await self.type_slowly(pilot, "ja bitte")  # ein Satz mit j ist kein j
            await pilot.press("enter")
            await self.ready(pilot)
            self.assertEqual(card.result, tui.NOT_DONE)
            self.assertIn("Abgebrochen, nichts geändert.", self.transcript(app))
        self.assertEqual(self.asana.written, [])

    async def wait_on_the_clock(self, pilot, seconds: float = 1.0) -> None:
        """Laesst die Uhr des Tastenschutzes laufen, ohne eine Taste zu druecken."""
        for _ in range(int(seconds / 0.2)):
            self.clock.now += 0.2
            await pilot.pause(0.03)

    async def test_a_card_that_came_under_the_help_is_not_armed_after_closing_it(self) -> None:
        self.plan(STEERING)
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.models["nachricht"] = held(gate, GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            await self.until(pilot, lambda: app.mode is tui.Mode.BUSY, what="arbeitet")
            await pilot.press("question_mark")
            await self.until(pilot, lambda: isinstance(app.screen, tui.HelpScreen), what="Hilfe")
            gate.set()
            await self.until(pilot, lambda: app.card is not None, what="Karte")
            card = app.card
            await self.wait_on_the_clock(pilot)
            self.assertIsNot(app.screen_stack[0].focused, card)  # unter der Hilfe nimmt sie keinen Fokus
            await pilot.press("escape")  # schliesst die Hilfe
            await pilot.press("enter")  # sofort danach: entscheidet nichts
            await pilot.pause(0.05)
            self.assertFalse(card.resolved)
            self.assertEqual(self.copied, [])
            card = await self.focus_card(pilot)  # jetzt erst, mit Tastenschutz
            await pilot.press("enter")
            await pilot.pause(0.05)
            self.assertFalse(card.resolved)
            self.clock.now += 0.31
            await pilot.press("n", "enter")
            await self.ready(pilot)
            self.assertEqual(card.result, "→ Verwerfen")
        self.assertEqual(self.copied, [])

    async def test_a_focused_card_is_guarded_again_after_the_help(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            card = await self.open_card(pilot)  # scharf
            await pilot.press("question_mark")
            await self.until(pilot, lambda: isinstance(app.screen, tui.HelpScreen), what="Hilfe")
            await pilot.press("escape", "enter")
            await pilot.pause(0.05)
            self.assertIs(app.focused, card)
            self.assertFalse(card.resolved)
            self.clock.now += 0.31
            await pilot.press("escape")
            await self.ready(pilot)
            self.assertEqual(card.result, tui.SET_ASIDE)
        self.assertEqual(self.copied, [])

    async def test_a_card_that_came_under_the_palette_is_not_armed_after_closing_it(self) -> None:
        self.plan(STEERING)
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.models["nachricht"] = held(gate, GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            await self.until(pilot, lambda: app.mode is tui.Mode.BUSY, what="arbeitet")
            await pilot.press("ctrl+p")
            await self.until(pilot, lambda: type(app.screen).__name__ == "CommandPalette", what="Palette")
            await pilot.press(*"heute")
            gate.set()
            await self.until(pilot, lambda: app.card is not None, what="Karte")
            card = app.card
            await self.wait_on_the_clock(pilot)
            self.assertIsNot(app.screen_stack[0].focused, card)
            await pilot.press("enter")  # waehlt in der Palette: an der Karte nur ein Hinweis
            await self.until(pilot, lambda: len(app.screen_stack) == 1, what="Palette zu")
            await self.until(pilot, lambda: tui.CARD_FIRST in app.hints, what="Hinweis")
            await pilot.press("enter")
            await pilot.pause(0.05)
            self.assertFalse(card.resolved)
            self.assertEqual(self.copied, [])
            await self.focus_card(pilot)
            await pilot.press("escape")  # noch im Tastenschutz
            self.clock.now += 0.31
            await pilot.press("escape")
            await self.ready(pilot)
            self.assertEqual(card.result, tui.SET_ASIDE)
        self.assertEqual(self.copied, [])
        self.assertEqual(self.task(MOVE).status, IN_PROGRESS)


class TestAsana(TuiCase):
    async def test_j_executes_in_asana_and_enter_does_not(self) -> None:
        self.models["asana_aktion"] = wishing({"aktion": "abschliessen", "aufgabe": "Angebot prüfen"})
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.send(pilot, CLOSE_ASANA)
            card = await self.open_card(pilot)
            self.assertIn("In Asana ausführen?", card.transcript)
            self.assertIsNone(card.selected)  # keine Vorgabe: Enter allein fuehrt nicht aus
            await pilot.click(card)  # ein Klick entscheidet nichts
            for chip in card.query(tui.OptionChip):
                await pilot.click(chip)
            await pilot.pause(0.05)
            self.assertFalse(card.resolved)
            await pilot.press("enter")
            await self.ready(pilot)
            self.assertEqual(card.result, tui.NOT_DONE)
            self.assertIn("Abgebrochen, nichts geändert.", self.transcript(app))
            self.assertEqual(self.asana.written, [])
            await self.send(pilot, CLOSE_ASANA)
            card = await self.open_card(pilot)
            await pilot.press("j")
            await pilot.pause(0.05)
            self.assertEqual(self.asana.written, [])  # erst Enter entscheidet
            await pilot.press("enter")
            await self.ready(pilot)
            self.assertEqual(card.result, "→ Ja")
            self.assertFalse(app.host.writing)  # nach der naechsten Eingabe wieder frei
            self.assertIn("Zurücknehmen: /asana rueckgaengig", self.transcript(app))
        self.assertEqual(self.asana.written, [("PUT", "/tasks/t1", {"completed": True})])

    async def test_esc_at_an_asana_card_says_not_executed(self) -> None:
        self.models["asana_aktion"] = wishing({"aktion": "abschliessen", "aufgabe": "Angebot prüfen"})
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.send(pilot, CLOSE_ASANA)
            card = await self.open_card(pilot)
            self.assertIn("Esc: nicht ausführen", card.query_one(".fuss", Static).content.plain)
            self.assertEqual(app.prompt.placeholder, tui.AT_CARD_PLACEHOLDER.format(esc=tui.ESC_NOT_DONE))
            await pilot.press("tab")
            self.assertEqual(card.hint_text, tui.NO_TEXT_HINT.format(esc=tui.ESC_NOT_DONE))
            await pilot.press("escape")
            await self.ready(pilot)
            self.assertEqual(card.result, tui.NOT_DONE_ESC)
            self.assertIn("Abgebrochen, nichts geändert.", self.transcript(app))
        self.assertEqual(self.asana.written, [])

    async def arrows_then_enter(self, pilot, card: "tui.ApprovalCard") -> None:
        """← oder →, dann Enter: Die Karte waehlt nichts vor und fuehrt nichts aus."""
        for key in ("right", "left", "right"):
            await pilot.press(key)
            await pilot.pause(0.02)
            self.assertIsNone(card.selected)
            self.assertEqual(card.typed, "")
        self.assertEqual(card.hint_text, tui.ARROWS_NOT_YES)
        self.assertFalse(any(chip.has_class("-gewaehlt") for chip in card.query(tui.OptionChip)))
        await pilot.press("enter")

    async def test_arrows_and_enter_never_execute_in_asana(self) -> None:
        self.models["asana_aktion"] = wishing({"aktion": "abschliessen", "aufgabe": "Angebot prüfen"})
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            for first in ("right", "left"):
                await self.send(pilot, CLOSE_ASANA)
                card = await self.open_card(pilot)
                await pilot.press(first)
                await pilot.pause(0.02)
                self.assertIsNone(card.selected)
                await self.arrows_then_enter(pilot, card)
                await self.ready(pilot)
                self.assertEqual(card.result, tui.NOT_DONE)
                self.assertEqual(self.asana.written, [])
            await self.send(pilot, CLOSE_ASANA)
            card = await self.open_card(pilot)
            await pilot.press("j", "enter")
            await self.ready(pilot)
            self.assertEqual(len(self.asana.written), 1)
            await self.send(pilot, "/asana rueckgaengig")  # das Zuruecknehmen ist auch fuer andere sichtbar
            undo = await self.open_card(pilot)
            await self.arrows_then_enter(pilot, undo)
            await self.ready(pilot)
            self.assertEqual(undo.result, tui.NOT_DONE)
        self.assertEqual(self.asana.written, [("PUT", "/tasks/t1", {"completed": True})])

    async def test_arrows_never_confirm_attachments(self) -> None:
        answers: list[str] = []

        def run(channel) -> int:
            answers.append(session.asana_confirm(channel)(asana_actions.ATTACH_QUESTION))
            return 0

        app = self.make_app(run=run)
        async with app.run_test(size=WIDE) as pilot:
            choice = await self.open_card(pilot)
            await pilot.press("right")  # die Auswahl hat nur „keine“: Enter
            self.assertEqual(choice.selected.decision, "keine")
            await pilot.press("1")  # eine Nummer ist eigener Text
            await self.until(pilot, lambda: app.text_mode, what="Textmodus")
            await pilot.press("enter")
            again = await self.open_card(pilot)
            self.assertIn("Anhängen (1)? Ausführen?", again.transcript)
            await self.arrows_then_enter(pilot, again)
            await self.until(pilot, lambda: bool(answers), what="Antwort")
            self.assertEqual(again.result, tui.NOT_DONE)
        self.assertEqual(answers, ["n"])

    async def test_arrows_still_move_between_local_options(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            card = await self.open_card(pilot)
            await pilot.press("right", "right")
            self.assertEqual(card.selected.decision, "verwerfen")
            await pilot.press("left")
            self.assertEqual(card.selected.decision, "spaeter")
            await pilot.press("escape")
            await self.ready(pilot)
        self.assertEqual(self.copied, [])


class TestCancel(TuiCase):
    async def test_esc_cancels_a_slow_model_and_nothing_is_saved(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = slow()
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            await self.until(pilot, lambda: any(line.startswith("◐ Nachricht") for line in app.history.lines), what="Schritt")
            self.assertIn("◐ Nachricht", app.status_bar.text)
            started = time.monotonic()
            await pilot.press("escape")
            await self.ready(pilot)
            self.assertLess(time.monotonic() - started, 5)
            text = self.transcript(app)
            move = self.task(MOVE)
            self.assertIn(errors.CANCELLED, text)
            self.assertIn(f"#{move.id} zurückgelegt", text)
            self.assertIn("✕ Nachricht · abgebrochen nach", text)
            self.assertNotIn(tui.NO_MODEL_TO_CANCEL, text)
            self.assertIn("● gpt-oss:20b lokal", app.status_bar.text)
        move = self.task(MOVE)
        self.assertEqual((move.status, move.result), (OPEN, ""))
        self.assertEqual(self.store.runs_of(("nachricht",))[0]["status"], "fehler")

    async def test_esc_without_a_model_says_so(self) -> None:
        self.answer_gate = threading.Event()
        self.addCleanup(self.answer_gate.set)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.send(pilot, "Frage")
            await self.until(pilot, lambda: self.asked == ["Frage"], what="gefragt")
            await pilot.press("escape")
            self.answer_gate.set()
            await self.ready(pilot)
            self.assertIn(tui.NO_MODEL_TO_CANCEL, self.transcript(app))

    async def test_a_model_error_is_a_problem_card_and_the_app_goes_on(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = failing()
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            await self.until(pilot, lambda: list(app.query(tui.ProblemNote)), what="Problem")
            note = app.query_one(tui.ProblemNote)
            self.assertIn("Das Sprachmodell", note.transcript)
            self.assertIn("✕ Nachricht · Fehler nach", self.transcript(app))
            await self.ready(pilot)
            await self.send(pilot, "/aufgaben")
            await self.until(pilot, lambda: "fertig bis" in self.transcript(app).split("› /aufgaben")[-1], what="Aufgaben")
            await self.ready(pilot)
            await pilot.press("ctrl+q")


class TestQueue(TuiCase):
    async def test_typed_ahead_line_never_answers_a_card_and_is_not_sent_after_it(self) -> None:
        self.plan(STEERING)
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.models["nachricht"] = held(gate, GOOD)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            await pilot.press("enter")  # Enter im Voraus holt nie die naechste Karte
            await self.send(pilot, "Frage eins")
            await pilot.pause(0.05)
            self.assertEqual(app.queued, "Frage eins")
            self.assertIn(tui.QUEUED.format(text="Frage eins"), self.transcript(app))
            gate.set()
            card = await self.open_card(pilot)
            self.assertIsNone(app.queued)
            self.assertIn("⧗ nicht gesendet: Frage eins", self.transcript(app))
            self.assertFalse(card.resolved)
            await pilot.press("n", "enter")
            await self.ready(pilot)
            await pilot.pause(0.1)
            self.assertEqual(self.asked, [])  # nicht von selbst gesendet
            self.assertEqual(app.prompt.value, "")
            await pilot.press("up")
            self.assertEqual(app.prompt.value, "Frage eins")  # ↑ holt sie zurueck
        self.assertEqual(self.task(MOVE).status, OPEN)

    async def test_a_queued_line_goes_out_when_no_card_came(self) -> None:
        self.answer_gate = threading.Event()
        self.addCleanup(self.answer_gate.set)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.send(pilot, "erste")
            await self.until(pilot, lambda: self.asked == ["erste"], what="erste Frage")
            await self.send(pilot, "zweite")
            await self.send(pilot, "dritte")  # eine neuere Zeile ersetzt die eingereihte
            self.answer_gate.set()
            await self.until(pilot, lambda: self.asked == ["erste", "dritte"], what="eingereihte Frage")
            await self.ready(pilot)
            self.assertNotIn("zweite", self.transcript(app))

    async def test_esc_returns_the_queued_line_to_the_prompt(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = slow()
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            await self.until(pilot, lambda: app.step is not None and app.step.running, what="Schritt")
            await self.send(pilot, "/aufgaben")
            self.assertEqual(app.queued, "/aufgaben")
            await pilot.press("escape")
            await self.ready(pilot)
            self.assertEqual(app.prompt.value, "/aufgaben")
            self.assertNotIn("› /aufgaben", self.transcript(app))


class TestStatusAndQuit(TuiCase):
    async def test_the_status_line_refreshes(self) -> None:
        self.status_seconds = 0.05
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.until(pilot, lambda: len(self.status_threads) >= 3, what="Stand dreimal gelesen")
            await self.until(pilot, lambda: "Stand " in app.status_bar.text, what="Stand sichtbar")
            self.assertNotIn(threading.main_thread(), self.status_threads)  # nie im Thread der App
            await pilot.press("ctrl+q")
        self.status_seconds = 3600.0
        self.status_threads.clear()
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.until(pilot, lambda: len(self.status_threads) >= 2, what="Start und erste Eingabe")
            before = len(self.status_threads)
            await self.send(pilot, "/aufgaben")
            await self.until(pilot, lambda: len(self.status_threads) > before, what="nach dem Befehl neu gelesen")
            await self.until(pilot, lambda: f"Stand {len(self.status_threads)}" in app.status_bar.text, what="angezeigt")
            await pilot.press("ctrl+q")

    async def test_quit_unblocks_the_session_thread(self) -> None:
        self.plan(STEERING)
        self.models["asana_aktion"] = wishing({"aktion": "abschliessen", "aufgabe": "Angebot prüfen"})
        self.models["nachricht"] = slow()

        async def at_rest(pilot) -> None:
            await self.ready(pilot)

        async def at_an_asana_card(pilot) -> None:
            await self.ready(pilot)
            await self.send(pilot, CLOSE_ASANA)
            await self.open_card(pilot)

        async def during_a_slow_model(pilot) -> None:
            await self.ready(pilot)
            await pilot.press("enter")
            await self.until(pilot, lambda: pilot.app.step is not None and pilot.app.step.running, what="Schritt")

        for name, reach in (("bereit", at_rest), ("Asana-Karte", at_an_asana_card), ("Modell", during_a_slow_model)):
            with self.subTest(name):
                app = self.make_app()
                async with app.run_test(size=WIDE) as pilot:
                    await reach(pilot)
                    await pilot.press("ctrl+q")
                self.assertTrue(app.host.join(5))
                self.assertEqual(self.asana.written, [])
                self.assertEqual(self.store.runs_of(("einstieg",))[0]["status"], "ok")

    async def test_ctrl_c_clears_the_line_and_does_not_quit(self) -> None:
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            app.prompt.value = "halbe Frage"
            await pilot.press("ctrl+c")
            self.assertEqual(app.prompt.value, "")
            await pilot.press("ctrl+c")
            self.assertEqual(app.hints[-1], tui.QUIT_HINT)  # statt des englischen Hinweises von Textual
            self.assertIs(app.mode, tui.Mode.READY)
            app.prompt.value = "noch eine"
            await pilot.press("escape")
            self.assertEqual(app.prompt.value, "")
            await pilot.press("ctrl+q")

    async def test_ctrl_d_on_an_empty_line_ends_the_session(self) -> None:
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("ctrl+d")
            await self.until(pilot, lambda: app.mode is tui.Mode.ENDED, what="beendet")
        self.assertTrue(app.host.join(5))
        self.assertEqual(app.return_code, 0)
        self.assertEqual(self.store.runs_of(("einstieg",))[0]["status"], "ok")

    async def test_a_failing_session_is_shown_and_ends_the_app(self) -> None:
        def broken(channel) -> int:
            raise OSError("Datenbank gesperrt")

        app = self.make_app(run=broken)
        async with app.run_test(size=WIDE) as pilot:
            await self.until(pilot, lambda: app.mode is tui.Mode.ENDED, what="beendet")
        self.assertIn("Datenbank gesperrt", app.failure)
        self.assertEqual(app.return_code, 1)


class TestForeignText(TuiCase):
    TITLE = "[b]Achtung[/b] \x1b[31mrot\x1b]52;c;Z2VoZWlt\x07 [@click=app.quit]x"

    def assert_plain(self, text: str) -> None:
        self.assertIn("[b]Achtung[/b]", text)
        self.assertIn("[@click=app.quit]x", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("Z2VoZWlt", text)  # die OSC-52-Folge ist ganz weg

    def assert_only_content(self, app) -> None:
        for widget in app.query(Static):
            if widget.ancestors_with_self and any(
                getattr(node, "id", None) in ("verlauf", "heute", "fusszeile") for node in widget.ancestors_with_self
            ):
                self.assertIsInstance(widget.content, Content, widget)  # nie ein roher str, der Markup waere

    async def test_foreign_text_stays_plain_text(self) -> None:
        self.calendar = [meeting(datetime(2026, 11, 30, 9, 0), self.TITLE)]
        title = self.TITLE
        # Ohne Escape-Folge: Im Testmodus gibt Textual print zusaetzlich auf das echte Terminal aus.
        printed = "[b]Achtung[/b] [@click=app.quit]x"

        class Chat:
            def ask(self, question: str) -> ask.Answer:
                print(printed)  # etwa eine Bibliothek im Sitzungs-Thread
                return ask.Answer(title, ask.CODE, ask.Selection())

        app = self.make_app(conversation=lambda meeting: Chat())
        app._original_stdout = io.StringIO()  # im Testmodus gaebe Textual print auch auf das echte Terminal aus
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.until(pilot, lambda: "Achtung" in app.panel.text, what="Panel")
            self.assert_plain(app.panel.text)
            self.assert_plain(self.transcript(app))
            await self.send(pilot, "Was ist das")
            await self.until(pilot, lambda: self.transcript(app).count("[@click=app.quit]x") >= 3, what="Antwort und print")
            await self.ready(pilot)
            self.assert_plain(self.transcript(app).split("› Was ist das")[-1])
            self.assertTrue(list(app.history.query(".print")))
            self.assert_only_content(app)
            self.assertIs(app.mode, tui.Mode.READY)  # die Aktion im Titel hat nichts ausgeloest
            await pilot.press("ctrl+q")

    async def test_stars_in_a_draft_stay_and_only_code_headings_are_bold(self) -> None:
        draft = GOOD.replace("\n\nViele Grüße", "\n\n**Agenda**:\n  **Wichtig**\n**Betreff: Steuerkreis**\n\nViele Grüße")
        self.plan(STEERING)
        self.models["nachricht"] = writing(draft)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            card = await self.open_card(pilot)
            subject = app.history.query_one(".vorlage")
            self.assertEqual(subject.transcript, draft)  # woertlich, mit Sternchen und Doppelpunkt
            self.assertFalse([span for span in subject.content.spans if "bold" in str(span.style)])
            await pilot.press("enter")
            await self.ready(pilot)
            self.assertEqual(card.result, "→ Übernehmen")
            await self.send(pilot, "/plan")  # die Ueberschriften des Plans kommen aus Code: fett, ohne Sternchen
            plan = await self.open_card(pilot)
            heading = next(line for line in app.history.lines if line.startswith("Aufgaben für"))
            self.assertNotIn("**", heading.split("\n")[0])
            await pilot.press("escape")
            await self.ready(pilot)
            self.assertEqual(plan.result, tui.SET_ASIDE)
        self.assertEqual(self.copied, [draft])  # gesehen ist, was kopiert wurde

    async def test_card_lines_and_prompts_stay_plain_text(self) -> None:
        def run(channel) -> int:
            channel.approve(Card(f"Frage {self.TITLE}", (session.YES,), lines=(self.TITLE,)))
            channel.choose(f"Wahl {self.TITLE}", (session.YES, session.NO))
            return 0

        app = self.make_app(run=run)
        async with app.run_test(size=WIDE) as pilot:
            card = await self.open_card(pilot)
            self.assert_plain(card.transcript)
            self.assert_only_content(app)
            await pilot.press("escape")
            choice = await self.open_card(pilot)
            self.assert_plain(choice.transcript)
            await pilot.press("escape")
            await self.until(pilot, lambda: app.mode is tui.Mode.ENDED, what="beendet")


class TestLayout(TuiCase):
    async def test_panel_follows_width_and_ctrl_t(self) -> None:
        app = self.make_app()
        async with app.run_test(size=(90, 30)) as pilot:
            await self.ready(pilot)
            self.assertFalse(app.panel.display)
            await pilot.press("ctrl+t")
            self.assertTrue(app.panel.display)
            await pilot.resize_terminal(120, 30)
            await pilot.pause(0.1)
            self.assertTrue(app.panel.display)  # gewaehlt ist gewaehlt
            await pilot.press("ctrl+t")
            await pilot.resize_terminal(130, 30)
            await pilot.pause(0.1)
            self.assertFalse(app.panel.display)
            await pilot.press("ctrl+q")
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            self.assertTrue(app.panel.display)
            await pilot.resize_terminal(80, 30)
            await pilot.pause(0.1)
            self.assertFalse(app.panel.display)
            await pilot.press("ctrl+q")

    async def test_the_panel_shows_today(self) -> None:
        self.plan(STEERING)
        self.store.set_status(self.task(MOVE).id, IN_PROGRESS, GOOD)  # ein gespeicherter Entwurf wartet
        self.calendar = [*self.calendar, meeting(datetime(2026, 11, 30, 7, 0), "Frühstück"), meeting(datetime(2026, 11, 30, 9, 0), "Daily")]
        self.models["termin"] = replying(PREPARED)
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            text = app.panel.text
            self.assertIn("Mein Tag · Mo 30.11.2026", app.history.query_one(".tag").transcript)  # Tagesansicht gesetzt
            self.assertIn("Heute · Mo 30.11.", text)
            self.assertIn("07:00 Frühstück", text)
            self.assertIn("09:00 Daily", text)
            self.assertIn("überfällig", text)  # die Vorbereitung auf das Daily
            self.assertIn("heute fällig", text)
            self.assertIn(f"#{self.task(MOVE).id} Nachricht an Muster, Erika", text)
            self.assertIn("Entwürfe warten (1)", text)
            self.assertIn("1 Entwurf wartet", app.status_bar.text)
            self.assertIn("kein Spiegel", text)
            await pilot.press("enter")
            card = await self.open_card(pilot)  # die Vorbereitung auf das Daily: e/s/a
            await pilot.press("s", "enter")
            await self.ready(pilot)
            self.assertEqual(card.result, "→ Später")
            await self.until(pilot, lambda: "1 später" in app.panel.text, what="später im Panel")
            self.assertNotIn("Vorbereitung: Daily", app.panel.query_one("#dran", Static).content.plain)
            self.assertIn("1 später", app.status_bar.text)
            await pilot.press("ctrl+q")

    async def test_the_panel_shows_asana_from_the_mirror(self) -> None:
        from dataclasses import replace

        from local_agents.asana_mirror import MirroredTask
        from local_agents.day import AsanaSection

        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            late = MirroredTask("t1", "[b]Angebot[/b] \x1b[31mprüfen", due="2026-11-27", mine=True)
            today = MirroredTask("t2", "Folien bauen", due="2026-11-30", mine=True)
            synced = datetime(2026, 11, 30, 7, 56).astimezone()
            app.panel.show_view(replace(app.panel.view, asana=AsanaSection((late,), (today,), synced)))
            await pilot.pause(0.05)
            asana = app.panel.query_one("#asana", Static).content.plain
            self.assertIn("Spiegel vor 4 Min abgeglichen", asana)
            self.assertIn("überfällig 1 · heute 1", asana)
            self.assertIn("! [b]Angebot[/b] prüfen", asana)
            self.assertIn("· Folien bauen", asana)
            self.assertNotIn("\x1b", asana)
            await pilot.press("ctrl+q")

    async def test_the_footer_keeps_model_and_help_at_80_columns(self) -> None:
        from dataclasses import replace

        self.profile = replace(PROFILE, models={"default": "gpt-oss:120b-cloud"})
        self.plan(STEERING)
        self.store.set_status(self.task(MOVE).id, IN_PROGRESS, GOOD)  # ein Entwurf wartet
        self.models["nachricht"] = writing(GOOD)
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await self.ready(pilot)
            await pilot.press("enter")
            await self.open_card(pilot)
            await pilot.pause(0.1)
            fields = {widget.id: widget for widget in app.status_bar.query(Static)}
            model, opened, key = fields["modell"], fields["offen"], fields["hilfe-taste"]
            self.assertEqual(key.content.plain, tui.HELP_KEY)
            self.assertEqual(key.region.right, 80)  # fest rechts, nie gekuerzt
            self.assertLessEqual(opened.region.right, key.region.x)  # nichts liegt ueber „? Hilfe“
            self.assertEqual(model.content.plain, tui.model_badge(self.profile, short=True)[0])
            self.assertTrue(model.content.plain.startswith("☁ ") and model.has_class("-cloud"))
            self.assertTrue(opened.content.plain.endswith("…"))  # gekuerzt, nicht mitten im Wort abgeschnitten
            await pilot.resize_terminal(140, 24)
            await pilot.pause(0.1)
            self.assertEqual(model.content.plain, app.badge[0])  # breit: die lange Form samt Hinweis
            self.assertTrue(model.content.plain.endswith("Inhalte verlassen den Rechner"))
            self.assertEqual(opened.content.plain, "1 Entwurf wartet · Karte offen")
            await pilot.press("escape")
            await self.ready(pilot)
            await pilot.press("ctrl+q")

    async def test_palette_lists_the_session_commands_in_german(self) -> None:
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            provider = tui.SessionCommands(app.screen)
            found = [hit async for hit in provider.discover()]
            shown = [hit.display.plain for hit in found]
            for command in session.COMMANDS:
                self.assertTrue(any(text.startswith(f"/{command.name}") for text in shown), command.name)
            self.assertIn("/aufgaben [alle]", shown)
            self.assertIn("/notizen [Text]", shown)
            self.assertFalse(any(word in " ".join(shown) for word in ("Quit", "Theme", "Keys", "Screenshot")))
            for hit in found:
                self.assertIn(Content.from_markup(hit.help).plain, {help for _, help, _ in provider.entries()})
            nothing = [hit async for hit in provider.search("xyz")]
            self.assertEqual([hit.text for hit in nothing], [tui.NO_MATCH])
            plan = [hit async for hit in provider.search("plan")]
            self.assertIn("/plan", [hit.text for hit in plan])
            self.assertNotIn(tui.NO_MATCH, [hit.text for hit in plan])
            aufgaben = [hit async for hit in provider.search("aufg")]
            self.assertEqual(aufgaben[0].match_display.plain, "/aufgaben [alle]")
            await pilot.press("ctrl+p")
            await self.until(pilot, lambda: type(app.screen).__name__ == "CommandPalette", what="Palette")
            await pilot.press(*"heute")
            await pilot.pause(0.3)
            await pilot.press("enter")
            await self.until(pilot, lambda: "› /heute" in self.transcript(app), what="/heute gesendet")
            await self.ready(pilot)
            await pilot.press("ctrl+q")

    async def test_history_and_tab_completion(self) -> None:
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press(*"/au")
            await pilot.pause(0.1)
            await pilot.press("tab")
            self.assertEqual(app.prompt.value, "/aufgaben ")
            await pilot.press("enter")
            await self.ready(pilot)
            await pilot.press(*"/mod", "tab", "enter")
            await self.until(pilot, lambda: isinstance(app.screen, tui.ModelScreen), what="Auswahl Modell je Agent")
            await pilot.press("escape")
            await self.until(pilot, lambda: not isinstance(app.screen, tui.ModelScreen), what="Auswahl zu")
            await self.ready(pilot)
            await pilot.press("up")
            self.assertEqual(app.prompt.value, "/model")
            await pilot.press("up")
            self.assertEqual(app.prompt.value, "/aufgaben")
            await pilot.press("down", "down")
            self.assertEqual(app.prompt.value, "")
            await pilot.press("ctrl+q")

    async def test_help_overlay_opens_with_question_mark(self) -> None:
        self.models["asana_aktion"] = wishing({"aktion": "abschliessen", "aufgabe": "Angebot prüfen"})
        app = self.make_app()
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await pilot.press("question_mark")
            await self.until(pilot, lambda: isinstance(app.screen, tui.HelpScreen), what="Hilfe")
            for command in session.COMMANDS:
                self.assertIn(f"/{command.name}", app.screen.text)
            self.assertIn("Was andere sehen (Asana), geschieht nur mit j.", app.screen.text)
            await pilot.press("escape")
            await self.until(pilot, lambda: not isinstance(app.screen, tui.HelpScreen), what="Hilfe zu")
            self.assertEqual(app.prompt.value, "")
            await self.send(pilot, CLOSE_ASANA)
            card = await self.open_card(pilot)
            await pilot.press("question_mark")
            await self.until(pilot, lambda: isinstance(app.screen, tui.HelpScreen), what="Hilfe an der Karte")
            await pilot.press("escape")
            await self.until(pilot, lambda: not isinstance(app.screen, tui.HelpScreen), what="Hilfe zu")
            self.assertFalse(card.resolved)
            self.assertEqual(self.asana.written, [])
            await pilot.press("ctrl+q")

    async def test_at_a_card_the_help_shows_the_card_keys_on_a_small_screen(self) -> None:
        self.models["asana_aktion"] = wishing({"aktion": "abschliessen", "aufgabe": "Angebot prüfen"})
        app = self.make_app()
        async with app.run_test(size=(80, 24)) as pilot:
            await self.ready(pilot)
            await self.send(pilot, CLOSE_ASANA)
            card = await self.open_card(pilot)
            await pilot.press("question_mark")
            await self.until(pilot, lambda: isinstance(app.screen, tui.HelpScreen), what="Hilfe an der Karte")
            await pilot.pause(0.1)
            box = app.screen.query_one("#hilfe")
            self.assertEqual(box.border_subtitle, tui.HELP_CLOSE)  # immer sichtbar, auch ohne Blaettern
            self.assertEqual(app.screen.query(".abschnitt").first().content.plain, tui.AT_CARD_SECTION)
            closing = app.screen.query_one(".schluss")
            self.assertEqual(box.scroll_y, 0)
            self.assertLessEqual(closing.virtual_region.bottom, box.scrollable_content_region.height)  # ohne Blaettern zu sehen
            await pilot.press("down")  # blaettert in der Hilfe, waehlt nichts an der Karte
            await pilot.pause(0.05)
            self.assertGreater(box.scroll_y, 0)
            await pilot.press("q")
            await self.until(pilot, lambda: not isinstance(app.screen, tui.HelpScreen), what="Hilfe zu")
            self.assertIsNone(card.selected)
            self.assertFalse(card.resolved)
            await pilot.press("ctrl+q")
        self.assertEqual(self.asana.written, [])


class TestModelPicker(TuiCase):
    """/model in der Oberflaeche: Agent waehlen, dann ein lokal installiertes Modell; die Sitzung schreibt es."""

    def setUp(self) -> None:
        super().setUp()
        self.profile_file = self.folder / "profile.toml"
        self.profile_file.write_text(MODELS_TEXT, encoding="utf-8")
        self.profile = dataclasses.replace(PROFILE, models={"default": "gpt-oss:20b-ctx16k", "fragen": "qwen-turbo:iq3-m-ctx16k"})
        self.lists = 0

    def installed(self) -> list:
        self.lists += 1
        return INSTALLED

    def use_fragen(self, entry: str) -> None:
        """fragen bekommt diesen Eintrag, in der Datei und im Profil (die Seite liest die Datei)."""
        self.profile_file.write_text(MODELS_TEXT.replace('"qwen-turbo:iq3-m-ctx16k"', f'"{entry}"'), encoding="utf-8")
        self.profile = dataclasses.replace(PROFILE, models={"default": "gpt-oss:20b-ctx16k", "fragen": entry})

    async def open_picker(self, pilot) -> "tui.ModelScreen":
        await self.send(pilot, "/model")
        await self.until(pilot, lambda: isinstance(pilot.app.screen, tui.ModelScreen), what="Auswahl")
        return pilot.app.screen

    async def pick(self, pilot, picker: "tui.ModelScreen", agent: str, value: str) -> None:
        """Agent und Modell mit den Pfeiltasten waehlen, je mit Enter bestaetigt."""
        while picker.agents.highlighted_option.id != agent:
            await pilot.press("down")
        await pilot.press("enter")
        await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
        target = picker.values.index(value)
        while picker.models.highlighted != target:
            await pilot.press("down" if picker.models.highlighted < target else "up")
        await pilot.press("enter")

    async def test_a_choice_keeps_the_picker_open_for_the_next_agent(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            box = picker.query_one("#modellwahl").region
            self.assertEqual((box.width, box.height), WIDE)  # eine eigene Seite im ganzen Fenster, kein Kasten
            text = picker.text
            self.assertIn("Gespräch            fragen              qwen-turbo:iq3-m-ctx16k        eigener Eintrag", text)
            self.assertIn("Standard            default             gpt-oss:20b-ctx16k", text)
            await self.until(pilot, lambda: "3 Modelle lokal installiert." in picker.text, what="Modelle gelesen")
            await self.pick(pilot, picker, "status", "gemma4:26b")
            await self.until(pilot, lambda: "status (Status-Agent) nutzt jetzt gemma4:26b, lokal." in picker.status_text, what="gespeichert")
            await self.ready(pilot)
            self.assertIs(app.screen, picker)  # bleibt offen fuer den naechsten Agenten
            self.assertTrue(picker.agents.display)
            self.assertEqual(picker.agents.highlighted_option.id, "status")
            self.assertIn("Status              status              gemma4:26b                     eigener Eintrag", picker.text)
            self.assertIs(app.focused, picker.agents)
            await self.pick(pilot, picker, "termin", "mistral:7b")  # gleich der naechste
            await self.until(pilot, lambda: "termin (Termin-Agent) nutzt jetzt mistral:7b" in picker.status_text, what="zweiter")
            await self.ready(pilot)
            transcript = self.transcript(app)
            self.assertIn("› /model status gemma4:26b", transcript)  # wie getippt, auch im Verlauf
            self.assertIn("› /model termin mistral:7b", transcript)
            await pilot.press("escape")
            await self.until(pilot, lambda: not isinstance(app.screen, tui.ModelScreen), what="zu")
            self.assertIs(app.focused, app.prompt)
            await pilot.press("up")
            self.assertEqual(app.prompt.value, "/model termin mistral:7b")
            await pilot.press("ctrl+q")
        text = self.profile_file.read_text(encoding="utf-8")
        self.assertIn('status = "gemma4:26b"', text)
        self.assertIn('termin = "ollama:mistral:7b"', text)
        self.assertEqual(self.calls, [])  # kein Modell gefragt

    async def test_the_models_show_what_applies_now(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            while picker.agents.highlighted_option.id != "fragen":
                await pilot.press("down")
            await pilot.press("enter")
            await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
            text = picker.text
            self.assertIn("Gesprächs-Agent (fragen) · gilt jetzt: qwen-turbo:iq3-m-ctx16k, eigener Eintrag", text)
            self.assertIn("Standard, kein eigener Eintrag: gpt-oss:20b-ctx16k", text)
            self.assertIn("gpt-oss:20b-ctx16k  20.9B · MXFP4 · 13,8 GB · Kontext 16K", text)
            self.assertNotIn("bge-m3", text)  # nur Embeddings: nicht zur Wahl
            self.assertEqual(picker.values, [None, "standard", "gemma4:26b", "gpt-oss:20b-ctx16k", "mistral:7b"])
            self.assertIn("● bleibt: qwen-turbo:iq3-m-ctx16k (eigener Eintrag, nicht lokal installiert)", picker.text)
            self.assertEqual(picker.models.highlighted, 0)  # qwen-turbo ist nicht installiert: „bleibt“ ist vorgewaehlt
            await pilot.press("escape")  # zurueck zu den Agenten
            self.assertTrue(picker.agents.display)
            self.assertIsNone(picker.agent)
            while picker.agents.highlighted_option.id != "kalender":
                await pilot.press("up")
            await pilot.press("enter")
            await self.until(pilot, lambda: picker.agent == "kalender" and picker.models.display, what="Kalender")
            self.assertIn("● Standard, kein eigener Eintrag: gpt-oss:20b-ctx16k", picker.text)
            await pilot.press("escape", "escape")  # ganz zu, ohne Wahl
            await self.until(pilot, lambda: not isinstance(app.screen, tui.ModelScreen), what="zu")
            await self.ready(pilot)
            self.assertNotIn("› /model", self.transcript(app))
            await pilot.press("ctrl+q")
        self.assertEqual(self.profile_file.read_text(encoding="utf-8"), MODELS_TEXT)

    async def test_the_default_goes_to_every_agent_and_the_footer_follows(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            self.assertIn("gpt-oss:20b-ctx16k lokal", app.status_bar.text)
            picker = await self.open_picker(pilot)
            await self.until(pilot, lambda: picker.installed is not None, what="Modelle gelesen")
            await pilot.press("enter")  # Standard
            await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
            self.assertIn("Gilt danach für alle Agenten; eigene Einträge entfallen: fragen.", picker.text)  # vorher gesagt
            await pilot.press("escape")
            await self.pick(pilot, picker, "default", "gemma4:26b")
            await self.until(pilot, lambda: "das gilt jetzt für alle Agenten" in picker.status_text, what="gespeichert")
            await self.ready(pilot)
            self.assertIn("Eigene Einträge entfernt: fragen (qwen-turbo:iq3-m-ctx16k).", picker.status_text)
            rows = [str(picker.agents.get_option_at_index(index).prompt) for index in range(picker.agents.option_count)]
            self.assertTrue(all("gemma4:26b" in row for row in rows), rows)  # jeder Agent hat jetzt dieses Modell
            await pilot.press("escape")
            await self.until(pilot, lambda: not isinstance(app.screen, tui.ModelScreen), what="zu")
            self.assertIn("gemma4:26b lokal", app.status_bar.text)
            await pilot.press("ctrl+q")
        text = self.profile_file.read_text(encoding="utf-8")
        self.assertIn('default = "gemma4:26b"  # fuer alle', text)
        self.assertNotIn("fragen", text)

    def assert_visible(self, picker: "tui.ModelScreen", options) -> None:
        """Die markierte Zeile liegt in der Liste, und die Liste liegt im Rahmen: Was Enter waehlt, ist zu sehen."""
        box = picker.query_one("#modellwahl").region
        self.assertGreater(options.region.height, 0)
        self.assertGreaterEqual(options.region.y, box.y + 1)
        self.assertLessEqual(options.region.bottom, box.bottom - 1)
        line = options._index_to_line[options.highlighted] - options.scroll_offset.y
        self.assertTrue(0 <= line < options.scrollable_content_region.height, f"Zeile {line} nicht zu sehen")

    def assert_status_inside(self, picker: "tui.ModelScreen") -> None:
        box = picker.query_one("#modellwahl").region
        stand = picker.query_one("#modellwahl-stand")
        lines = len(str(stand.content).splitlines())
        self.assertGreaterEqual(stand.region.height, lines)
        self.assertLessEqual(stand.region.bottom, box.bottom - 1)  # ganz im Rahmen

    async def test_ollama_down_says_why_and_offers_nothing(self) -> None:
        from local_agents.context_window import OllamaError

        def down() -> list:
            raise OllamaError("Ollama ist nicht erreichbar: Connection refused")

        app = self.make_app(installed=down, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            await self.until(pilot, lambda: "Ollama ist nicht erreichbar" in picker.text, what="Grund")
            self.assertIn(tui.MODELS_ERROR_HINT, picker.text)
            await pilot.pause(0.1)
            self.assertFalse(picker.agents.display)  # nichts zu waehlen: nur der Grund
            self.assertFalse(picker.models.display)
            self.assertEqual(picker.query_one("#modellwahl").border_subtitle, tui.MODELS_ERROR_KEYS)
            await pilot.press("enter")
            await pilot.pause(0.1)
            self.assertIsInstance(app.screen, tui.ModelScreen)
            await pilot.press("escape")
            await self.until(pilot, lambda: not isinstance(app.screen, tui.ModelScreen), what="zu")
            await self.ready(pilot)
            self.assertNotIn("› /model", self.transcript(app))
            await pilot.press("ctrl+q")

    async def test_while_busy_the_picker_waits(self) -> None:
        gate = threading.Event()
        self.answer_gate = gate
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.send(pilot, "Was steht an?")
            await self.until(pilot, lambda: app.mode is tui.Mode.BUSY, what="arbeitet")
            await self.send(pilot, "/model")
            await pilot.pause(0.1)
            self.assertNotIsInstance(app.screen, tui.ModelScreen)
            self.assertIn(tui.MODELS_LATER, app.hints)
            self.assertIsNone(app.queued)  # nicht eingereiht: keine Wahl, die eine andere still ersetzt
            gate.set()
            await self.ready(pilot)
            await self.open_picker(pilot)  # in Ruhe geht es
            await pilot.press("escape")
            await pilot.press("ctrl+q")

    async def test_a_late_long_reason_fits_even_in_small_terminals(self) -> None:
        for size in ((80, 24), (60, 11), (40, 13)):
            with self.subTest(size=size):
                gate = threading.Event()

                def late() -> list:
                    gate.wait(5)
                    raise model_choice.ChoiceError("Ollama läuft laut OLLAMA_BASE_URL auf einem anderen Rechner (gpu.example). " * 2)

                app = self.make_app(installed=late, profile_file=self.profile_file)
                async with app.run_test(size=size) as pilot:
                    await self.ready(pilot)
                    picker = await self.open_picker(pilot)
                    await pilot.press("enter")  # ein Agent, waehrend noch gelesen wird
                    await pilot.pause(0.2)
                    gate.set()  # der Grund kommt erst jetzt, mehrzeilig
                    await self.until(pilot, lambda: "gpu.example" in picker.text, what="Grund")
                    await pilot.pause(0.2)
                    self.assert_status_inside(picker)
                    shown = " ".join(str(picker.query_one("#modellwahl-stand").content).split())  # umbrochen
                    self.assertIn(tui.MODELS_ERROR_HINT, shown)
                    await pilot.press("escape")
                    await self.until(pilot, lambda: not isinstance(app.screen, tui.ModelScreen), what="zu")
                    await pilot.press("ctrl+q")

    async def test_shrinking_keeps_the_highlight_visible(self) -> None:
        many = [model_choice.Installed(f"model{index:02d}:7b", 4_000_000_000, "7B", "Q4_0", "llama", ("completion", "tools"), 16384) for index in range(25)]
        app = self.make_app(installed=lambda: many, profile_file=self.profile_file)
        async with app.run_test(size=(120, 40)) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            for _ in range(len(picker.rows) - 1):
                await pilot.press("down")
            for size in ((80, 24), (40, 12), (60, 9)):
                await pilot.resize_terminal(*size)
                await pilot.pause(0.3)
                self.assertEqual(picker.agents.highlighted_option.id, "datei")
                self.assert_visible(picker, picker.agents)
            await pilot.resize_terminal(80, 24)
            await pilot.pause(0.2)
            await pilot.press("enter")  # datei
            await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
            await pilot.press("end")
            await pilot.pause(0.1)
            self.assertEqual(picker.values[picker.models.highlighted], "model24:7b")
            for size in ((80, 18), (60, 9)):
                await pilot.resize_terminal(*size)
                await pilot.pause(0.3)
                self.assert_visible(picker, picker.models)
            await pilot.press("escape", "escape")
            await pilot.press("ctrl+q")

    async def test_the_palette_is_off_while_picking(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.open_picker(pilot)
            await pilot.press("ctrl+p")
            await pilot.pause(0.2)
            self.assertIsInstance(app.screen, tui.ModelScreen)  # keine Palette, kein Befehl ueber der Wahl
            self.assertEqual(app.mode, tui.Mode.READY)
            app.open_models()  # ein zweites Mal: nicht noch eine Auswahl
            await pilot.pause(0.1)
            self.assertEqual(sum(isinstance(screen, tui.ModelScreen) for screen in app.screen_stack), 1)
            await pilot.press("escape")
            await pilot.press("ctrl+q")

    async def test_a_choice_that_comes_while_busy_is_not_sent(self) -> None:
        gate = threading.Event()
        self.answer_gate = gate
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.send(pilot, "Was steht an?")
            await self.until(pilot, lambda: app.mode is tui.Mode.BUSY, what="arbeitet")
            self.assertFalse(app.pick_model(None, "/model status gemma4:26b"))  # wie aus einer Auswahl, die noch offen war
            self.assertIsNone(app.queued)  # nicht eingereiht
            self.assertIn(tui.MODEL_NOT_SENT.format(text="/model status gemma4:26b"), self.transcript(app))
            gate.set()
            await self.ready(pilot)
            self.assertEqual(self.profile_file.read_text(encoding="utf-8"), MODELS_TEXT)
            await pilot.press("up")
            self.assertEqual(app.prompt.value, "/model status gemma4:26b")
            await pilot.press("ctrl+q")

    async def test_while_starting_the_hint_says_after_the_start(self) -> None:
        gate = threading.Event()

        def held_fetch(start, end) -> list:
            gate.wait(5)
            return []

        app = self.make_app(installed=self.installed, profile_file=self.profile_file, fetch=held_fetch)
        async with app.run_test(size=WIDE) as pilot:
            await self.until(pilot, lambda: app.mode is tui.Mode.STARTING, what="Start")
            app.open_models()
            self.assertIn(tui.MODELS_AFTER_START, app.hints)
            self.assertNotIsInstance(app.screen, tui.ModelScreen)
            gate.set()
            await self.ready(pilot)
            await pilot.press("ctrl+q")

    async def test_while_loading_esc_goes_back_and_the_frame_says_so(self) -> None:
        gate = threading.Event()

        def slow() -> list:
            gate.wait(5)
            return INSTALLED

        app = self.make_app(installed=slow, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            await pilot.press("enter")  # Standard, waehrend die Modelle noch gelesen werden
            await pilot.pause(0.1)
            box = picker.query_one("#modellwahl")
            self.assertEqual(box.border_subtitle, tui.MODELS_LOADING_KEYS)
            await pilot.press("escape")
            await pilot.pause(0.1)
            self.assertIsInstance(app.screen, tui.ModelScreen)  # Esc ging zurueck, wie angesagt
            self.assertEqual(box.border_subtitle, tui.MODELS_AGENT_KEYS)
            gate.set()
            await pilot.press("escape")
            await self.until(pilot, lambda: not isinstance(app.screen, tui.ModelScreen), what="zu")
            await pilot.press("ctrl+q")

    async def test_bleibt_says_why(self) -> None:
        cases = {"bge-m3": "schreibt keinen Text", "qwen9:1b": "nicht lokal installiert", "gpt-oss:120b-cloud": "außerhalb des Rechners"}
        for entry, reason in cases.items():
            with self.subTest(entry):
                self.use_fragen(entry)
                app = self.make_app(installed=self.installed, profile_file=self.profile_file)
                async with app.run_test(size=WIDE) as pilot:
                    await self.ready(pilot)
                    picker = await self.open_picker(pilot)
                    while picker.agents.highlighted_option.id != "fragen":
                        await pilot.press("down")
                    await pilot.press("enter")
                    await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
                    self.assertIn(f"● bleibt: {entry} (eigener Eintrag, {reason})", picker.text)
                    await pilot.press("escape", "escape")
                    await pilot.press("ctrl+q")

    async def test_bleibt_names_the_entry_not_a_similar_model(self) -> None:
        # Der Eintrag meint das Modell, das wirklich „ollama:v1“ heisst; installiert ist nur v1:latest.
        self.use_fragen("ollama:ollama:v1")
        listed = [*INSTALLED, model_choice.Installed("v1:latest", capabilities=("completion",))]
        app = self.make_app(installed=lambda: listed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            while picker.agents.highlighted_option.id != "fragen":
                await pilot.press("down")
            await pilot.press("enter")
            await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
            self.assertIn("● bleibt: ollama:v1 (eigener Eintrag, nicht lokal installiert)", picker.text)
            self.assertNotIn("● v1:latest", picker.text)
            await pilot.press("escape", "escape")
            await pilot.press("ctrl+q")

    async def test_help_in_any_spelling_is_the_help_of_the_ui(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.send(pilot, "/Hilfe")
            await self.until(pilot, lambda: isinstance(app.screen, tui.HelpScreen), what="Hilfe")
            self.assertIn(tui.UI_HELP["model"], app.screen.text)
            await pilot.press("escape")
            await pilot.press("ctrl+q")
        command = next(command for command in session.COMMANDS if command.name == "model")
        self.assertIn("im Vollbild die Auswahl", command.help)  # auch die Hilfe der Sitzung stimmt dort

    async def test_a_long_answer_in_a_small_window_ends_with_more(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=(60, 12)) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            await self.until(pilot, lambda: picker.installed is not None, what="Modelle gelesen")
            await self.pick(pilot, picker, "default", "gemma4:26b")
            await self.until(pilot, lambda: "das gilt jetzt für alle Agenten" in picker.status_text, what="gespeichert")
            await pilot.pause(0.2)
            self.assert_status_inside(picker)
            shown = str(picker.query_one("#modellwahl-stand").content)
            self.assertTrue(shown.endswith(tui.MODELS_MORE), shown)  # der Rest steht im Verlauf
            self.assertIn("16K festlegen", picker.status_text)  # ganz
            self.assertIn("16K festlegen", self.transcript(app))
            self.assertGreaterEqual(picker.agents.region.height, 3)  # die Liste behaelt ihre Zeilen
            await pilot.press("escape")
            await pilot.press("ctrl+q")

    async def test_enter_alone_on_standard_keeps_the_own_entries(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            await self.until(pilot, lambda: picker.installed is not None, what="Modelle gelesen")
            await pilot.press("enter")  # Standard
            await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
            self.assertEqual(picker.values[picker.models.highlighted], None)
            self.assertIn("● bleibt: gpt-oss:20b-ctx16k als Standard, eigene Einträge bleiben (fragen)", picker.text)
            self.assertNotIn("● gpt-oss:20b-ctx16k", picker.text)
            await pilot.press("enter")
            await pilot.pause(0.1)
            self.assertIn("Unverändert", picker.status_text)
            self.assertNotIn("› /model", self.transcript(app))
            await pilot.press("escape")
            await pilot.press("ctrl+q")
        self.assertEqual(self.profile_file.read_text(encoding="utf-8"), MODELS_TEXT)

    async def test_where_you_move_while_saving_stays(self) -> None:
        gate: list[threading.Event] = []

        def listing() -> list:
            if gate:
                gate[0].wait(5)  # die Sitzung schreibt lange: ihr Aufruf an Ollama wartet
            return INSTALLED

        app = self.make_app(installed=listing, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            await self.until(pilot, lambda: picker.installed is not None, what="Modelle gelesen")
            gate.append(threading.Event())
            await self.pick(pilot, picker, "status", "gemma4:26b")
            await pilot.pause(0.1)
            self.assertEqual(picker.status_text, tui.MODELS_SAVING)
            self.assertTrue(picker.agents.display)  # gleich zurueck bei den Agenten
            await pilot.press("down", "down")
            self.assertEqual(picker.agents.highlighted_option.id, "nachricht")
            await pilot.press("enter")  # waehrend gespeichert wird: keine neue Wahl
            await pilot.pause(0.1)
            self.assertTrue(picker.agents.display)
            gate[0].set()
            await self.until(pilot, lambda: "status (Status-Agent) nutzt jetzt gemma4:26b" in picker.status_text, what="gespeichert")
            self.assertEqual(picker.agents.highlighted_option.id, "nachricht")  # nicht zurueckgesprungen
            await pilot.press("escape")
            await pilot.press("ctrl+q")

    async def test_a_hand_edit_before_opening_is_on_the_page(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            with self.profile_file.open("a", encoding="utf-8") as file:
                file.write('planner = "ollama:mistral:7b"\n')  # von Hand, waehrend Mein Tag laeuft
            picker = await self.open_picker(pilot)
            self.assertIn("Planung             planner             mistral:7b                     eigener Eintrag", picker.text)
            await self.until(pilot, lambda: picker.installed is not None, what="Modelle gelesen")
            await pilot.press("enter")  # Standard
            await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
            self.assertIn("eigene Einträge bleiben (planner, fragen)", picker.text)
            await pilot.press("enter")  # Enter allein
            await pilot.pause(0.1)
            self.assertNotIn("› /model", self.transcript(app))
            await pilot.press("escape")
            await pilot.press("ctrl+q")
        self.assertIn('planner = "ollama:mistral:7b"', self.profile_file.read_text(encoding="utf-8"))

    async def test_a_hand_edit_while_the_page_is_open_is_not_overwritten(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            await self.until(pilot, lambda: picker.installed is not None, what="Modelle gelesen")
            while picker.agents.highlighted_option.id != "planner":
                await pilot.press("down")
            await pilot.press("enter")
            await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
            with self.profile_file.open("a", encoding="utf-8") as file:
                file.write('planner = "ollama:mistral:7b"\n')
            await pilot.press("enter")  # „Standard“ war vorgewaehlt, aber die Datei hat jetzt einen eigenen Eintrag
            await pilot.pause(0.1)
            self.assertEqual(picker.status_text, tui.MODELS_CHANGED)
            self.assertNotIn("› /model", self.transcript(app))
            self.assertIn("Planung             planner             mistral:7b                     eigener Eintrag", picker.text)
            await pilot.press("escape")
            await pilot.press("ctrl+q")
        self.assertIn('planner = "ollama:mistral:7b"', self.profile_file.read_text(encoding="utf-8"))

    async def test_a_profile_that_is_not_utf8_gives_a_hint_not_a_crash(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            await self.until(pilot, lambda: picker.installed is not None, what="Modelle gelesen")
            with self.profile_file.open("ab") as file:
                file.write("# Kunde Müller\n".encode("latin-1"))  # ein Editor speicherte Latin-1
            await self.pick(pilot, picker, "status", "gemma4:26b")
            await pilot.pause(0.1)
            self.assertIn("nicht in UTF-8 gespeichert", picker.status_text)
            self.assertTrue(app.is_running)
            await pilot.press("escape")
            await self.until(pilot, lambda: not isinstance(app.screen, tui.ModelScreen), what="zu")
            await self.send(pilot, "/model")
            await pilot.pause(0.2)
            self.assertNotIsInstance(app.screen, tui.ModelScreen)
            self.assertTrue(any("nicht in UTF-8 gespeichert" in hint for hint in app.hints))
            self.assertTrue(app.is_running)
            await pilot.press("ctrl+q")

    async def test_a_failed_save_keeps_showing_the_file(self) -> None:
        from local_agents.context_window import OllamaError

        failing: list[bool] = []

        def listing() -> list:
            if failing:
                raise OllamaError("Ollama ist nicht erreichbar: Connection refused")
            return INSTALLED

        app = self.make_app(installed=listing, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            with self.profile_file.open("a", encoding="utf-8") as file:
                file.write('planner = "gemma4:26b"\n')  # von Hand nach dem Start
            picker = await self.open_picker(pilot)
            await self.until(pilot, lambda: picker.installed is not None, what="Modelle gelesen")
            failing.append(True)  # Ollama faellt aus, waehrend die Seite offen ist
            await self.pick(pilot, picker, "status", "gemma4:26b")
            await self.until(pilot, lambda: "Ollama ist nicht erreichbar" in picker.status_text, what="Fehler")
            self.assertIn("Planung             planner             gemma4:26b                     eigener Eintrag", picker.text)
            await pilot.press("escape")
            await pilot.press("ctrl+q")

    async def test_enter_on_bleibt_changes_nothing(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            while picker.agents.highlighted_option.id != "fragen":
                await pilot.press("down")
            await pilot.press("enter")
            await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
            await pilot.press("enter")  # Enter allein: „bleibt“
            await pilot.pause(0.1)
            self.assertIs(app.screen, picker)  # offen, zurueck bei den Agenten
            self.assertTrue(picker.agents.display)
            self.assertEqual(picker.agents.highlighted_option.id, "fragen")
            self.assertIn("Unverändert: fragen nutzt weiter qwen-turbo:iq3-m-ctx16k.", picker.status_text)
            self.assertNotIn("› /model", self.transcript(app))
            await pilot.press("escape")
            await pilot.press("ctrl+q")
        self.assertEqual(self.profile_file.read_text(encoding="utf-8"), MODELS_TEXT)

    async def test_the_palette_opens_the_picker(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            command = next(command for command in session.COMMANDS if command.name == "model")
            app.run_palette_command(command)
            await self.until(pilot, lambda: isinstance(app.screen, tui.ModelScreen), what="Auswahl")
            self.assertEqual(app.prompt.value, "")  # kein halber Befehl in der Eingabe
            await pilot.press("escape")
            await pilot.press("ctrl+q")

    async def test_a_card_in_between_holds_the_choice_back(self) -> None:
        self.plan(STEERING)
        self.models["nachricht"] = writing(GOOD)
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            app.prompt.value = "wann ist"  # angefangen, nicht abgeschickt
            await pilot.press("enter")  # eine Frage, keine Karte: sie laeuft
            await self.ready(pilot)
            await pilot.press("enter")
            await self.open_card(pilot)
            self.assertFalse(app.pick_model(None, "/model status gemma4:26b"))  # eine Wahl, als die Karte schon da war
            line = tui.NOT_SENT.format(text="/model status gemma4:26b")
            self.assertIn(line, self.transcript(app))
            await pilot.press("enter")
            await self.ready(pilot)
            self.assertEqual(self.profile_file.read_text(encoding="utf-8"), MODELS_TEXT)  # nichts geschrieben
            await pilot.press("up")
            self.assertEqual(app.prompt.value, "/model status gemma4:26b")  # ↑ holt die Zeile zurueck
            await pilot.press("enter")
            await self.until(pilot, lambda: "status (Status-Agent) nutzt jetzt gemma4:26b" in self.transcript(app), what="gewählt")
            await pilot.press("ctrl+q")

    async def test_an_entry_without_tag_is_the_current_one_and_enter_keeps_it(self) -> None:
        self.profile_file.write_text(MODELS_TEXT.replace('fragen = "qwen-turbo:iq3-m-ctx16k"', 'fragen = "Gemma4"'), encoding="utf-8")
        self.profile = dataclasses.replace(self.profile, models={"default": "gpt-oss:20b-ctx16k", "fragen": "Gemma4"})
        installed = [dataclasses.replace(model, name="gemma4:latest") if model.name == "gemma4:26b" else model for model in INSTALLED]
        app = self.make_app(installed=lambda: installed, profile_file=self.profile_file)
        before = self.profile_file.read_text(encoding="utf-8")
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            while picker.agents.highlighted_option.id != "fragen":
                await pilot.press("down")
            await pilot.press("enter")
            await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
            self.assertEqual(picker.values[picker.models.highlighted], "gemma4:latest")  # Ollama-Aufloesung: Gemma4 -> gemma4:latest
            self.assertIn("● gemma4:latest", picker.text)
            self.assertNotIn("bleibt", picker.text)
            await pilot.press("enter")
            await self.until(pilot, lambda: "fragen nutzt schon Gemma4 (eigener Eintrag); nichts geändert." in self.transcript(app), what="unverändert")
            await self.ready(pilot)
            await pilot.press("ctrl+q")
        self.assertEqual(self.profile_file.read_text(encoding="utf-8"), before)

    async def test_two_enters_at_once_send_only_once(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            picker = await self.open_picker(pilot)
            while picker.agents.highlighted_option.id != "status":
                await pilot.press("down")
            await pilot.press("enter")
            await self.until(pilot, lambda: picker.models.display and picker.values, what="Modellliste")
            await pilot.press("down")
            app.post_message(events.Key("enter", "\r"))
            app.post_message(events.Key("enter", "\r"))  # kam im selben Lesevorgang an
            await self.until(pilot, lambda: "status (Status-Agent) nutzt jetzt" in picker.status_text, what="gewählt")
            await self.ready(pilot)
            await pilot.pause(0.1)
            self.assertEqual(self.transcript(app).count("› /model status"), 1)
            self.assertIsNone(app.return_code)  # laeuft weiter
            self.assertIs(app.screen, picker)
            await pilot.press("escape")
            await pilot.press("ctrl+q")

    async def test_a_small_terminal_keeps_the_status_and_every_agent_reachable(self) -> None:
        for size in ((80, 24), (40, 12)):
            with self.subTest(size=size):
                app = self.make_app(installed=self.installed, profile_file=self.profile_file)
                async with app.run_test(size=size) as pilot:
                    await self.ready(pilot)
                    picker = await self.open_picker(pilot)
                    await self.until(pilot, lambda: "3 Modelle lokal installiert." in picker.text, what="gelesen")
                    await pilot.pause(0.2)
                    self.assert_status_inside(picker)
                    self.assertIn(f"{'Datei':<20}gpt-oss:20b-ctx16k", picker.text)  # schmal: ohne Spalte fuer den Schluessel
                    self.assertNotIn(f"{'Datei':<20}datei", picker.text)
                    for _ in range(len(picker.rows) - 1):
                        await pilot.press("down")
                    await pilot.pause(0.2)
                    self.assertEqual(picker.agents.highlighted_option.id, "datei")
                    self.assert_visible(picker, picker.agents)
                    if size == (40, 12):
                        self.assertFalse(picker.query_one("#modellwahl-kopf").display)  # der Kopf weicht der Liste
                    await pilot.press("escape")
                    await pilot.press("ctrl+q")

    async def test_with_arguments_it_goes_straight_to_the_session(self) -> None:
        app = self.make_app(installed=self.installed, profile_file=self.profile_file)
        async with app.run_test(size=WIDE) as pilot:
            await self.ready(pilot)
            await self.send(pilot, "/model liste")
            await self.until(pilot, lambda: "Lokal installiert (Ollama)" in self.transcript(app), what="Liste")
            await self.ready(pilot)
            self.assertNotIsInstance(app.screen, tui.ModelScreen)
            await pilot.press("ctrl+q")


class TestTexts(unittest.TestCase):
    @unittest.skipUnless(HAS_TEXTUAL, "Textual fehlt")
    def test_options_have_german_labels(self) -> None:
        options = [
            *session.DRAFT_CARD.options, *session.PLAN_CARD.options, *session.CHOICES, session.YES, session.NO,
            Option("keine", ("", "n", "nein", "keine")),  # Anhaenge (session.asana_confirm)
        ]
        for option in options:
            self.assertIn(option.decision, tui.OPTION_LABELS)
        self.assertEqual(tui.option_keys(session.DRAFT_CARD.options[0]), "Enter/j")
        self.assertEqual(tui.option_keys(session.YES), "j")

    @unittest.skipUnless(HAS_TEXTUAL, "Textual fehlt")
    def test_step_lines_name_where_the_model_runs(self) -> None:
        state = tui.StepState("termin", "gpt-oss:20b", "")
        self.assertEqual(tui.step_text(state, 3.24), "◐ Termin · gpt-oss:20b lokal · 3,2 s")
        state.requests, state.tools = 2, ["lies_termine"]
        self.assertEqual(tui.step_text(state, 3.24), "◐ Termin · gpt-oss:20b lokal · 3,2 s · Anfrage 2 · Werkzeug lies_termine")
        state.status, state.seconds = tui.FINISHED, 1.4
        self.assertEqual(tui.step_text(state, 0), "● Termin · gpt-oss:20b lokal · 1,4 s · 2 Anfragen · Werkzeug: lies_termine")
        cloud = tui.StepState("termin", "haiku", "claude-abo", status=tui.CANCEL_ASKED)
        self.assertEqual(
            tui.step_text(cloud, 4.0),
            f"◐ Termin · haiku über Claude-Abo · 4,0 s · {tui.CANCEL_REQUESTED} · {tui.CLAUDE_WAITS}",
        )
        self.assertEqual(tui.step_text(tui.StepState("", "", "", status=tui.CANCELLED, started=False), 0),
                         "✕ Modell · abgebrochen, bevor das Modell gefragt wurde")
        failed = tui.StepState("nachricht", "gpt-oss:20b", "", status=tui.FAILED, seconds=0.4, error="ModelConnectionError")
        self.assertEqual(tui.step_text(failed, 0), "✕ Nachricht · Fehler nach 0,4 s (ModelConnectionError)")
        # Jeder Agent hat einen deutschen Namen; der Schluessel selbst (etwa asana_aktion) erscheint nie.
        for key in llm.AGENT_CLASSES:
            self.assertIn(key, tui.STEP_NAMES)
            self.assertNotIn("_", tui.step_name(key))
        self.assertEqual(tui.step_name("rueckmeldung"), "Rückmeldung")
        self.assertEqual(tui.step_name("unbekannt"), "unbekannt")
        # Ein Konto, das sich nicht bestimmen laesst, ist nie „lokal“.
        self.assertEqual(tui.model_text("gpt-4.1", runtime.UNKNOWN), "gpt-4.1 außerhalb")
        self.assertEqual(tui.model_text("x", "gibt-es-nicht"), "x außerhalb")
        self.assertEqual(tui.model_text("gpt-5", "openai"), f"gpt-5 über {llm.ACCOUNTS['openai'].label}")

    @unittest.skipUnless(HAS_TEXTUAL, "Textual fehlt")
    def test_the_badge_warns_when_content_leaves_the_machine(self) -> None:
        self.assertEqual(tui.model_badge(Profile()), ("● gpt-oss:20b lokal", False))
        text, cloud = tui.model_badge(Profile(models={"default": "gpt-oss:120b-cloud"}))
        self.assertTrue(cloud)
        self.assertTrue(text.startswith("☁ ") and text.endswith("Inhalte verlassen den Rechner"), text)
        text, cloud = tui.model_badge(Profile(models={"fragen": "gpt-oss:120b-cloud"}))
        self.assertEqual((text, cloud), ("● gpt-oss:20b lokal · ☁ 1 Agent außerhalb", True))
        # Die kurze Form fuer eine schmale Fusszeile behaelt Modell, Ort und ☁.
        short = tui.model_badge(Profile(models={"default": "gpt-oss:120b-cloud"}), short=True)
        self.assertEqual(short, (f"☁ {llm.badge(Profile(models={'default': 'gpt-oss:120b-cloud'}))}", True))
        short = tui.model_badge(Profile(models={"fragen": "gpt-oss:120b-cloud"}), short=True)
        self.assertEqual(short, ("● gpt-oss:20b lokal · ☁ 1 außerhalb", True))
        self.assertEqual(tui.model_badge(Profile(), short=True), ("● gpt-oss:20b lokal", False))

    @unittest.skipUnless(HAS_TEXTUAL, "Textual fehlt")
    def test_only_headings_from_code_are_bold(self) -> None:
        text = "**Agenda**:\n  **Wichtig**\n**Terminart: Jour fixe**\n**Terminart: Jour fixe**:\nZeile"
        self.assertEqual(tui.notes_content(text).plain, text)  # ohne Ueberschriften aus Code: woertlich
        self.assertFalse(tui.notes_content(text).spans)
        content = tui.notes_content(text, ("Terminart: Jour fixe",))
        self.assertEqual(
            content.plain, "**Agenda**:\n  **Wichtig**\nTerminart: Jour fixe\n**Terminart: Jour fixe**:\nZeile"
        )
        bold = [content.plain[span.start : span.end] for span in content.spans if "bold" in str(span.style)]
        self.assertEqual(bold, ["Terminart: Jour fixe"])
        headed = session.Headed("**Plan**\n- eins", ["Plan"])
        self.assertEqual((headed, headed.headings), ("**Plan**\n- eins", ("Plan",)))

    @unittest.skipUnless(HAS_TEXTUAL, "Textual fehlt")
    def test_more_than_one_argument_shows_the_call(self) -> None:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(tui.main(["local_agents", "zuviel"], profile=PROFILE), 2)
        self.assertIn("Aufruf:", err.getvalue())

    @unittest.skipUnless(HAS_TEXTUAL, "Textual fehlt")
    def test_help_lists_every_command(self) -> None:
        text = "\n".join(tui.help_lines())
        for command in session.COMMANDS:
            self.assertIn(f"/{command.name}", text)
        self.assertIn("Esc", text)
        rows = [row for _, section in tui.help_sections() for row in section]
        self.assertEqual([key for key, _ in rows].count("Enter"), 1)  # nicht doppelt
        self.assertTrue(dict(rows)["freier Text"].endswith(tui.USES_MODEL))  # auch freier Text fragt ein Modell
        self.assertEqual(tui.help_sections()[-1][0], tui.AT_CARD_SECTION)
        at_card = tui.help_lines(at_card=True)
        self.assertEqual(at_card[0], tui.AT_CARD_SECTION)  # an einer Karte oben, mit dem Satz zu Asana
        self.assertLess(at_card.index(tui.HELP_CLOSING), at_card.index("Befehle"))
        self.assertEqual(at_card[-1], tui.HELP_CLOSE)


if __name__ == "__main__":
    unittest.main()
