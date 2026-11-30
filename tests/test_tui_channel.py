"""Tests fuer den Kanal der Vollbild-Oberflaeche, ohne App: Nachrichten, Warten, Schliessen, Haken je Befehl."""

import contextvars
import threading
import unittest
from datetime import datetime
from importlib.util import find_spec

from pydantic_ai import models

from local_agents import runtime, session
from local_agents.session import Card, Decision

models.ALLOW_MODEL_REQUESTS = False

HAS_TEXTUAL = find_spec("textual") is not None
if HAS_TEXTUAL:
    from local_agents import tui_channel
    from local_agents.tui_channel import (
        ApprovalWanted,
        ChoiceWanted,
        Said,
        SessionEnded,
        SessionFailed,
        TextualChannel,
        TextWanted,
        fail,
        resolve,
    )

CARD = Card("Ausführen? (j/n) ", (session.YES,), lines=("Plan\x1b[2J",))


class Answering:
    """Eine App zum Einsetzen: zeichnet Nachrichten auf und beantwortet Fragen sofort."""

    def __init__(self, answer: object = None, accept: bool = True) -> None:
        self.answer, self.accept = answer, accept
        self.messages: list = []

    def __call__(self, message) -> bool:
        if not self.accept:
            return False
        self.messages.append(message)
        reply = getattr(message, "reply", None)
        if reply is not None and self.answer is not None:
            resolve(reply, self.answer)
        return True


def in_thread(call):
    """Ruft ``call`` in einem eigenen Thread auf; Ergebnis oder Ausnahme kommen in eine Liste."""
    out: list = []

    def main() -> None:
        try:
            out.append(call())
        except BaseException as exc:  # noqa: BLE001 - der Test prueft die Ausnahme
            out.append(exc)

    thread = threading.Thread(target=main, daemon=True)
    thread.start()
    return thread, out


@unittest.skipUnless(HAS_TEXTUAL, "Textual fehlt: pip install -e '.[ui]'")
class TestChannel(unittest.TestCase):
    def test_ask_text_sets_fresh_hooks(self) -> None:
        hooks = runtime.RunHooks()
        post = Answering(("Was steht an?", hooks))
        channel = TextualChannel(post)
        idle: list[str] = []
        channel.on_idle = lambda: idle.append("panel")

        def ask() -> tuple[str, runtime.RunHooks | None]:
            return channel.ask_text(session.PROMPT), runtime.RUN_HOOKS.get()

        text, current = contextvars.copy_context().run(ask)
        self.assertEqual((text, current), ("Was steht an?", hooks))
        self.assertEqual(idle, ["panel"])  # vor jeder Eingabe der Stand fuer das Panel
        self.assertIsInstance(post.messages[0], TextWanted)
        self.assertIsNone(runtime.RUN_HOOKS.get())  # nur im Kontext der Sitzung gesetzt

    def test_a_real_answer_at_a_card_brings_fresh_hooks_and_esc_does_not(self) -> None:
        old, fresh = runtime.RunHooks(), runtime.RunHooks()
        old.cancel()

        def answer(value: object, hooks: runtime.RunHooks | None):
            channel = TextualChannel(Answering((value, hooks)))

            def ask():
                runtime.RUN_HOOKS.set(old)
                return channel.approve(CARD), runtime.RUN_HOOKS.get()

            return contextvars.copy_context().run(ask)

        self.assertEqual(answer(Decision(session.YES), fresh), (Decision(session.YES), fresh))
        self.assertEqual(answer(Decision(), None), (Decision(), old))  # beiseitegelegt: nichts Neues startet

    def test_a_card_goes_out_without_control_characters(self) -> None:
        post = Answering((Decision(), None))
        TextualChannel(post).approve(CARD)
        shown = post.messages[0].card
        self.assertEqual(shown.lines, ("Plan",))
        self.assertEqual(shown.options, CARD.options)
        TextualChannel(post).say("Hallo\x1b]52;c;Z2VoZWlt\x07 Welt")
        self.assertEqual(post.messages[-1], Said("Hallo Welt"))

    def test_close_unblocks_every_question(self) -> None:
        for ask, expected in (
            (lambda channel: channel.ask_text(session.PROMPT), EOFError),
            (lambda channel: channel.approve(CARD), Decision()),
            (lambda channel: channel.choose("e/s/a? ", session.CHOICES), None),
        ):
            post = Answering()  # beantwortet nichts: die Frage wartet
            channel = TextualChannel(post)
            thread, out = in_thread(lambda: ask(channel))
            for _ in range(500):
                if post.messages:
                    break
                threading.Event().wait(0.002)
            self.assertTrue(post.messages)
            channel.close()
            thread.join(2)
            self.assertFalse(thread.is_alive())
            if expected is EOFError:
                self.assertIsInstance(out[0], EOFError)
            else:
                self.assertEqual(out, [expected])
            # Auch wenn close vor der Frage kommt: sofort zu Ende, ohne Nachricht.
            closed = Answering()
            channel = TextualChannel(closed)
            channel.close()
            channel.close()  # idempotent
            thread, out = in_thread(lambda: ask(channel))
            thread.join(2)
            self.assertEqual(closed.messages, [])
            self.assertIsInstance(out[0], EOFError) if expected is EOFError else self.assertEqual(out, [expected])

    def test_post_after_close_is_ignored(self) -> None:
        channel = TextualChannel(Answering(accept=False))  # die App schliesst schon
        channel.say("noch etwas")
        channel.problem("noch ein Fehler")
        with self.assertRaises(EOFError):
            channel.ask_text(session.PROMPT)
        self.assertEqual(channel.approve(CARD), Decision())
        self.assertIsNone(channel.choose("e/s/a? ", session.CHOICES))

    def test_only_a_closed_loop_counts_as_closed(self) -> None:
        def closed_loop(message):
            raise RuntimeError("Event loop is closed")

        self.assertFalse(TextualChannel(closed_loop).post(Said("x")))

        def broken(message):
            raise RuntimeError("Message is missing attributes; did you forget to call super().__init__() ?")

        with self.assertRaises(RuntimeError):
            TextualChannel(broken).post(Said("x"))

    def test_resolve_and_close_race(self) -> None:
        from concurrent.futures import Future

        reply: Future = Future()
        self.assertTrue(resolve(reply, ("ja", None)))
        self.assertFalse(fail(reply, EOFError()))  # close kam zu spaet: die Antwort gilt
        self.assertFalse(resolve(reply, ("nein", None)))
        self.assertEqual(reply.result(), ("ja", None))
        other: Future = Future()
        self.assertTrue(fail(other, EOFError()))
        self.assertFalse(resolve(other, ("ja", None)))  # die App antwortet zu spaet: das Ende gilt
        with self.assertRaises(EOFError):
            other.result()

    def test_every_message_can_be_posted(self) -> None:
        from concurrent.futures import Future

        step = runtime.Step(runtime.START, "termin")
        snapshot = tui_channel.DueSnapshot(datetime(2026, 11, 30, 8), (), 0, (), 0)
        messages = [
            Said("x"),
            tui_channel.ProblemSaid("x"),
            TextWanted(session.PROMPT, Future()),
            ChoiceWanted("e/s/a? ", session.CHOICES, Future()),
            ApprovalWanted(CARD, Future()),
            tui_channel.StepEvent(step),
            tui_channel.DueReady(snapshot),
            SessionEnded(0),
            SessionFailed("x"),
        ]
        for message in messages:
            self.assertTrue(hasattr(message, "_prevent"), type(message).__name__)  # das prueft post_message
        self.assertEqual(
            [message.handler_name for message in messages],
            ["on_said", "on_problem_said", "on_text_wanted", "on_choice_wanted", "on_approval_wanted",
             "on_step_event", "on_due_ready", "on_session_ended", "on_session_failed"],
        )


@unittest.skipUnless(HAS_TEXTUAL, "Textual fehlt: pip install -e '.[ui]'")
class TestHost(unittest.TestCase):
    def test_the_session_thread_reports_its_end(self) -> None:
        post = Answering()
        names: list[str] = []

        def run(channel) -> int:
            names.append(threading.current_thread().name)
            channel.say("Hallo")
            return 0

        host = tui_channel.SessionHost(run, post)
        host.start()
        self.assertTrue(host.join(5))
        self.assertFalse(host.alive)
        self.assertEqual(names, [tui_channel.THREAD_NAME])
        self.assertEqual(post.messages, [Said("Hallo"), SessionEnded(0)])

    def test_a_failing_session_is_reported_not_raised(self) -> None:
        post = Answering()

        def run(channel) -> int:
            raise OSError("Datenbank nicht lesbar")

        host = tui_channel.SessionHost(run, post)
        host.start()
        self.assertTrue(host.join(5))
        self.assertIsInstance(post.messages[0], SessionFailed)
        self.assertIn("Datenbank nicht lesbar", post.messages[0].text)

    def test_close_ends_a_waiting_session(self) -> None:
        post = Answering()

        def run(channel) -> int:
            try:
                channel.ask_text(session.PROMPT)
            except EOFError:
                return 0
            return 1

        host = tui_channel.SessionHost(run, post)
        host.start()
        for _ in range(500):
            if post.messages:
                break
            threading.Event().wait(0.002)
        host.close()
        self.assertTrue(host.join(5))
        self.assertEqual(post.messages[-1], SessionEnded(0))


if __name__ == "__main__":
    unittest.main()
