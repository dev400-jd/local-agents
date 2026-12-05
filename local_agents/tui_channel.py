"""Kanal der Vollbild-Oberflaeche: die Sitzung in ihrem eigenen Thread, Nachrichten an die App.

Die Sitzung (``session.Session``) laeuft unveraendert in einem eigenen Thread
(``SessionHost``, Name ``mein-tag-sitzung``). Dort entstehen Datenbank, Index,
Spiegel und Journal, und dort werden sie auch wieder geschlossen; die
Oberflaeche fasst sie nie an. Ueber die Thread-Grenze gehen nur Nachrichten
(Unterklassen von ``textual.message.Message``) mit eingefrorenen Daten.

``TextualChannel`` erfuellt ``session.Channel``. Ausgaben schickt er mit ``post``
(``App.post_message``: thread-sicher, blockiert nie). Fuer eine Frage legt er
eine ``concurrent.futures.Future`` in die Nachricht und wartet darauf; die App
setzt das Ergebnis. ``call_from_thread`` nutzt er bewusst nicht: Es wartet, bis
die Schleife der App den Rueckruf ausfuehrt, und bliebe beim Beenden haengen.

Je Befehl setzt der Kanal frische Haken fuer die Modellaufrufe
(``runtime.RUN_HOOKS``): Die App baut sie beim Abschicken einer Zeile (damit ein
Esc direkt danach nicht ins Leere geht) und gibt sie mit der Antwort zurueck.
Eine Karte, die mit einer echten Wahl oder einem Text beantwortet wird, bringt
ebenfalls frische Haken mit; ein Esc vorher gilt dann nicht fuer den Lauf, den
diese Antwort ausloest.

Diese Datei importiert aus Textual nur ``textual.message``, keine Widgets.
"""

import dataclasses
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import Future, InvalidStateError
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from textual.message import Message

from local_agents import day, runtime, session
from local_agents.profile import Profile
from local_agents.session import Card, Decision, Option
from local_agents.status_agent import OBSOLETE, next_tasks
from local_agents.store import Store

THREAD_NAME = "mein-tag-sitzung"


# --- Antworten ueber die Thread-Grenze


def resolve(reply: Future, value: object) -> bool:
    """Setzt das Ergebnis einer Frage; False, wenn sie schon beantwortet oder geschlossen ist."""
    try:
        reply.set_result(value)
    except InvalidStateError:
        return False
    return True


def fail(reply: Future, exc: BaseException) -> bool:
    """Beendet das Warten auf eine Frage mit einer Ausnahme; False, wenn sie schon beantwortet ist."""
    try:
        reply.set_exception(exc)
    except InvalidStateError:
        return False
    return True


# --- Nachrichten an die App (Handlernamen leitet Textual aus dem Klassennamen ab)


@dataclass
class Said(Message):
    """Eine Ausgabe der Sitzung, schon ohne Steuerzeichen; ``headings``: Ueberschriften aus Code (session.Headed)."""

    text: str
    headings: tuple[str, ...] = ()


@dataclass
class ProblemSaid(Message):
    """Ein Hinweis zu einem Fehler; die Sitzung geht weiter."""

    text: str


@dataclass
class TextWanted(Message):
    """Die Sitzung wartet auf die naechste Eingabe; Antwort: (Text, frische Haken)."""

    prompt: str
    reply: Future


@dataclass
class ChoiceWanted(Message):
    """Eine Wahl, die nur hier wirkt (etwa e/s/a); Antwort: (Option oder None, Haken oder None)."""

    prompt: str
    options: tuple[Option, ...]
    reply: Future


@dataclass
class ApprovalWanted(Message):
    """Eine Freigabe; Antwort: (Decision, Haken oder None)."""

    card: Card
    reply: Future


@dataclass
class StepEvent(Message):
    """Ein Schritt eines Modelllaufs, ohne Inhalte."""

    step: runtime.Step


@dataclass
class ViewReady(Message):
    """Eine neue Tagesansicht (Start und /heute)."""

    view: day.DayView


@dataclass
class ProfileChanged(Message):
    """Das Profil nach /modell AGENT MODELL (eingefroren); die App zeigt danach das neue Modell."""

    profile: Profile


@dataclass(frozen=True)
class DueLine:
    """Eine Aufgabe fuer das Panel: Nummer, Titel und Dringlichkeit (status_agent.LEVELS)."""

    number: int
    title: str
    level: str


@dataclass(frozen=True)
class DueSnapshot:
    """Was jetzt dran ist, zwischen zwei Befehlen; rechnet der Sitzungs-Thread."""

    at: datetime
    due: tuple[DueLine, ...]  # die ersten day.MAX_DUE, ohne hinfaellige und ohne "spaeter"
    more: int  # so viele weitere
    inbox: tuple[str, ...]  # "#id Titel" der Entwuerfe, die auf Freigabe warten
    later: int  # in dieser Sitzung fuer spaeter zurueckgelegt


@dataclass
class DueReady(Message):
    """Der Stand fuer das Panel nach einem Befehl."""

    snapshot: DueSnapshot


@dataclass
class SessionEnded(Message):
    """Die Sitzung ist zu Ende (/ende oder Kanal geschlossen)."""

    code: int


@dataclass
class SessionFailed(Message):
    """Die Sitzung ist an einem Fehler gescheitert, der nicht in einem Befehl lag (etwa die Datenbank)."""

    text: str


def due_lines(items: Sequence[Any]) -> tuple[DueLine, ...]:
    """Die Aufgaben (``StatusItem``) als Zeilen fuer das Panel."""
    return tuple(DueLine(item.task.id, item.task.title, item.level) for item in items)


def due_snapshot(current: session.Session) -> DueSnapshot:
    """Liest den Stand fuer das Panel mit dem Store der Sitzung; nur lesend, im Sitzungs-Thread."""
    now = current.now()
    items = [
        item
        for item in next_tasks(current.store, now)
        if item.level != OBSOLETE and item.task.id not in current.later
    ]
    shown = items[: day.MAX_DUE]
    inbox = tuple(f"#{task.id} {task.title}" for task in day.inbox(current.store, now))
    return DueSnapshot(now, due_lines(shown), len(items) - len(shown), inbox, len(current.later))


# --- Der Kanal


def _clean(text: str) -> str:
    return day.clean(text, keep_newlines=True)


class TextualChannel:
    """Kanal der Vollbild-Oberflaeche; laeuft im Sitzungs-Thread, spricht mit der App nur ueber Nachrichten.

    Ausgaben gehen mit ``post`` an die App (thread-sicher, blockiert nie). Eine Frage
    legt eine ``concurrent.futures.Future`` in die Nachricht und wartet darauf; die App
    setzt das Ergebnis. ``close`` (aus jedem Thread) beendet das Warten: ``ask_text``
    wirft dann EOFError, ``approve`` gibt Decision() und ``choose`` None zurueck, wie
    TerminalChannel am Ende der Eingabe.

    Fremder Text (Kartenzeilen, Ausgaben) geht ohne Steuerzeichen hinaus; die App
    zeigt ihn zusaetzlich nur als reinen Text, nie als Markup.
    """

    def __init__(self, post: Callable[[Message], bool]) -> None:
        self._post_message = post
        self._lock = threading.Lock()
        self._pending: Future | None = None
        self._closed = False
        self.on_idle: Callable[[], None] = lambda: None  # vom Wirt gesetzt, laeuft vor jeder Eingabe

    @property
    def closed(self) -> bool:
        with self._lock:
            return self._closed

    def post(self, message: Message) -> bool:
        """Schickt eine Nachricht an die App; False, wenn die App schon schliesst.

        Nur eine geschlossene Schleife gilt als „geschlossen“; jeder andere
        RuntimeError (etwa eine Nachricht ohne ``super().__init__()``) ist ein
        Programmierfehler und geht weiter.
        """
        try:
            return bool(self._post_message(message))
        except RuntimeError as exc:
            if "closed" in str(exc):  # asyncio: "Event loop is closed"
                return False
            raise

    def say(self, text: str) -> None:
        headings = text.headings if isinstance(text, session.Headed) else ()
        self.post(Said(_clean(text), tuple(_clean(heading) for heading in headings)))

    def problem(self, text: str) -> None:
        self.post(ProblemSaid(_clean(text)))

    def show_view(self, view: day.DayView) -> None:
        """Fuer ``Session(on_view=...)``: jede Tagesansicht an das Panel."""
        self.post(ViewReady(view))

    def show_profile(self, profile: Profile) -> None:
        """Fuer ``Session(on_profile=...)``: das geaenderte Profil an die Fusszeile."""
        self.post(ProfileChanged(profile))

    def ask_text(self, prompt: str) -> str:
        try:
            self.on_idle()
        except Exception:
            pass  # das Panel darf die Sitzung nie aufhalten
        text, hooks = self._wait(lambda reply: TextWanted(prompt, reply))
        runtime.RUN_HOOKS.set(hooks)  # frische Haken je Befehl, im Sitzungs-Thread
        return text

    def choose(self, prompt: str, options: Sequence[Option]) -> Option | None:
        try:
            option, hooks = self._wait(lambda reply: ChoiceWanted(_clean(prompt), tuple(options), reply))
        except EOFError:
            return None
        self._take(hooks)
        return option

    def approve(self, card: Card) -> Decision:
        shown = dataclasses.replace(card, question=_clean(card.question), lines=tuple(_clean(line) for line in card.lines))
        try:
            decision, hooks = self._wait(lambda reply: ApprovalWanted(shown, reply))
        except EOFError:
            return Decision()
        self._take(hooks)
        return decision

    def close(self) -> None:
        """Beendet jedes Warten; idempotent, aus jedem Thread."""
        with self._lock:
            self._closed = True
            pending = self._pending
        if pending is not None:
            fail(pending, EOFError())

    @staticmethod
    def _take(hooks: runtime.RunHooks | None) -> None:
        """Eine echte Antwort an einer Karte ist eine neue Taste: frische Haken fuer das, was daraus folgt."""
        if hooks is not None:
            runtime.RUN_HOOKS.set(hooks)

    def _wait(self, make: Callable[[Future], Message]) -> Any:
        reply: Future = Future()
        with self._lock:
            if self._closed:
                raise EOFError
            self._pending = reply
        try:
            if not self.post(make(reply)):
                raise EOFError
            return reply.result()
        finally:
            with self._lock:
                self._pending = None


# --- Der Sitzungs-Thread


class SessionHost:
    """Der Sitzungs-Thread: Datenbank und Sitzung entstehen dort, wo sie benutzt werden; meldet das Ende.

    ``writing`` setzt die App, sobald eine Freigabe nach aussen (Asana, ``j``)
    bestaetigt ist, bis zur naechsten Eingabe: Beim Beenden wartet ``tui.main``
    dann ohne Frist, damit Asana und Protokoll zusammenpassen.
    """

    def __init__(self, run: Callable[[TextualChannel], int], post: Callable[[Message], bool]) -> None:
        self._run = run
        self.channel = TextualChannel(post)
        self._thread: threading.Thread | None = None
        self.writing = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._main, name=THREAD_NAME, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self.channel.close()

    def join(self, timeout: float | None) -> bool:
        """True, wenn der Thread zu Ende ist (oder nie lief)."""
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _main(self) -> None:
        try:
            code = self._run(self.channel)
        except BaseException as exc:
            self.channel.post(SessionFailed(_clean(session.problem_text(exc))))
            return
        finally:
            runtime.close_thread_loop()
        self.channel.post(SessionEnded(code))


def run_session(channel: TextualChannel, current: session.Session) -> int:
    """Laesst eine Sitzung ueber diesen Kanal laufen; vor jeder Eingabe geht der Stand an das Panel."""
    channel.on_idle = lambda: channel.post(DueReady(due_snapshot(current)))
    return current.run()


def live_run(profile: Profile, now: Callable[[], datetime] = datetime.now, **options) -> Callable[[TextualChannel], int]:
    """Die echte Sitzung: Store und Session entstehen im Sitzungs-Thread und bleiben dort."""

    def run(channel: TextualChannel) -> int:
        store = Store()
        try:
            current = session.Session(
                channel, now, store, profile, on_view=channel.show_view, on_profile=channel.show_profile, **options
            )
            return run_session(channel, current)
        finally:
            store.close()

    return run
