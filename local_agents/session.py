"""Mein Tag: die Sitzung im Terminal, die durch den Tag fuehrt.

Aufruf: python -m local_agents (Vollbild, tui.py) oder python -m local_agents --einfach

Zuerst steht die Tagesansicht da (day.py). Danach:

- Enter auf leerer Zeile (oder /weiter): die naechste offene Aufgabe als
  Karte, in der Reihenfolge des Status-Agenten. Eine Verschiebe-Aufgabe
  bekommt den Entwurf des Nachrichten-Agenten und dieselbe Freigabe wie
  ``python -m local_agents.message_agent`` (Enter uebernimmt, s spaeter,
  n verwirft, a lehnt ab, anderer Text ist ein Aenderungswunsch). Eine
  Vorbereitung bekommt die Einordnung des Termin-Agenten, danach e (erledigt),
  s (spaeter) oder a (ablehnen); jede andere Aufgabe gleich e/s/a. "Spaeter"
  gilt nur fuer diese Sitzung, in der Datenbank aendert sich dadurch nichts.
  Ein Befehl oder ein einzelner fremder Buchstabe an einer Karte ist nie ihr
  Inhalt; die Karte fragt dann noch einmal.
- Befehle (``COMMANDS``, siehe /hilfe): /heute, /plan, /aufgaben, /erledigt N,
  /notizen [Text], /asana <Satz>, /model [Agent Modell], /ende.
- /model ohne Angabe zeigt, welches Modell je Agent gilt; ``/model AGENT
  MODELL`` waehlt eines der lokal installierten Ollama-Modelle und schreibt es
  unter [models] ins Profil (model_choice.py), ``/model AGENT standard`` nimmt
  den eigenen Eintrag zurueck, ``/model liste`` zeigt, was installiert ist. Ein
  Modell fuer ``default`` gilt danach fuer alle Agenten: Ihre eigenen Eintraege
  entfallen. Es gilt ab dem naechsten Befehl; ein laufendes Gespraech behaelt
  seinen Verlauf. ``/modell`` geht weiter, steht aber in keiner Hilfe.
- Freier Text ist eine Frage an den Gespraechs-Agenten, nur lesend. Das
  Gespraech behaelt seinen Verlauf, solange die Sitzung laeuft. Aendern geht
  nur ueber /asana, und ausgefuehrt wird nur nach einem getippten j.

Ein Modell fragt die Sitzung nur, wenn du eine Taste drueckst. Jeder Befehl
laeuft fuer sich: Scheitert er (Ollama aus, Freigabe fehlt, Kalender nicht
lesbar), steht ein Hinweis da, und die Sitzung geht weiter. Je Sitzung steht
ein Lauf ``einstieg`` im Protokoll.

Ein- und Ausgabe laufen ueber einen schmalen Kanal (``Channel``): ``say``,
``problem`` (Hinweis zu einem Fehler, im Terminal wie ``say``), ``ask_text``,
``choose`` und ``approve``. Jede Tagesansicht geht zusaetzlich an ``on_view``,
falls gesetzt (etwa fuer ein Panel einer Oberflaeche). Eine Freigabe ist eine Karte mit
festen Woertern je Option, denn "a" heisst bei einer Nachricht "ablehnen", bei
Anhaengen dagegen "alle". Ohne Terminal (Ein- oder Ausgabe umgeleitet) lehnt
der Kanal jede Freigabe ab, auch beim Aufruf ``python -m local_agents.session``.
Die Vollbild-Oberflaeche ist ein weiterer Kanal (tui_channel.py); die Sitzung bleibt dieselbe.
"""

import dataclasses
import re
import sys
import traceback
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from local_agents import (
    ask,
    asana_actions,
    asana_mirror,
    day,
    errors,
    feedback,
    llm,
    meeting_agent,
    message_agent,
    model_choice,
    planner_agent,
    scrum_master,
    search,
    sync,
)
from local_agents import tasks as task_list
from local_agents.agent import format_notes
from local_agents.asana_actions import Journal, Writer
from local_agents.asana_attach import Finder
from local_agents.asana_describe import Drafter
from local_agents.asana_source import Transport, asana_token, http_transport
from local_agents.calendar_events import Event, fetch_events
from local_agents.errors import guarded
from local_agents.planning import week_to_plan
from local_agents.profile import Profile, load_profile, profile_path
from local_agents.status_agent import OBSOLETE, StatusItem, item_line, next_tasks
from local_agents.store import DONE, IN_PROGRESS, NOTE_OPEN, NOTE_REMOVED, OPEN, REJECTED, Store

AGENT_NAME = "einstieg"
PROMPT = "\n> "
REFUSED = "Nicht ausgeführt: Ohne Terminal gibt es keine Freigabe."
START_HINT = "Enter: nächste Aufgabe · /plan · /hilfe · Frage eintippen (nur lesend) · /ende"
QUESTION_HINT = "→ Frage zu den Unterlagen, nur lesend. Ändern in Asana: /asana <Satz>"
# Vor Karten gleicht die Sitzung den Kalender wieder ab, wenn der letzte Abgleich so lange her ist.
REFRESH_AFTER = timedelta(minutes=10)
SOURCE = "einstieg"  # Kanal einer Bemerkung an den Scrum Master (story_notes.source)
MODEL_USAGE = (
    "Wählen: /model AGENT MODELL (ein lokal installiertes Ollama-Modell) · zurück auf den Standard: "
    "/model AGENT standard · installiert: /model liste"
)


# --- Kanal


class Headed(str):
    """Eine Ausgabe aus Code mit Ueberschriften ``**…**`` (agent.format_notes); ``headings`` sind genau diese.

    Ein Kanal darf die Zeilen dieser Ueberschriften hervorheben; alles andere
    bleibt woertlich, auch Text des Modells mit Sternchen. Im Terminal ist es
    ein gewoehnlicher Text.
    """

    headings: tuple[str, ...]

    def __new__(cls, text: str, headings: Iterable[str]) -> "Headed":
        made = super().__new__(cls, text)
        made.headings = tuple(headings)
        return made


@dataclass(frozen=True)
class Option:
    """Eine Antwortmoeglichkeit: was der Code daraus macht und welche Eingaben sie waehlen."""

    decision: str
    words: tuple[str, ...]  # kleingeschrieben; "" ist Enter


@dataclass(frozen=True)
class Card:
    """Eine Freigabe: Inhalt, Frage und die Optionen mit ihren Woertern."""

    question: str
    options: tuple[Option, ...]
    lines: tuple[str, ...] = ()
    free_text: bool = False  # anderer Text gilt als eigene Antwort, etwa ein Aenderungswunsch
    wish: bool = False  # der freie Text ist ein Aenderungswunsch: ein einzelner Buchstabe ist keiner

    def pick(self, answer: str) -> Option | None:
        word = answer.strip().casefold()
        return next((option for option in self.options if word in option.words), None)

    def read(self, answer: str) -> "Decision":
        """Was eine getippte Antwort bedeutet; mit ``retry`` ist sie nicht erkannt, und es wird noch einmal gefragt.

        Ein Befehl (``/ende``) ist an einer Karte nie ihr Inhalt: Er ginge sonst
        als Aenderungswunsch an ein Modell. Ein einzelner Buchstabe, der hier
        keine Option ist (etwa ``e`` von der Karte davor), auch nicht.
        """
        option = self.pick(answer)
        if option is not None:
            return Decision(option)
        text = answer.strip()
        if not self.free_text:
            return Decision()
        if text.startswith("/"):
            return Decision(retry=not_recognised(text))
        if self.wish and len(text) == 1 and text.isalpha():
            return Decision(retry=f"Nicht erkannt: „{text}“. Ein Änderungswunsch braucht ganze Wörter.")
        return Decision(text=text)


@dataclass(frozen=True)
class Decision:
    """Was auf eine Karte geantwortet wurde. Ohne Option und ohne Text: abgebrochen."""

    option: Option | None = None
    text: str = ""
    refused: bool = False  # ohne Terminal abgelehnt
    retry: str = ""  # nicht erkannt: dieser Hinweis, dann dieselbe Frage noch einmal

    @property
    def choice(self) -> str:
        return self.option.decision if self.option else ""


class Channel(Protocol):
    """Ein- und Ausgabe der Sitzung: heute das Terminal, spaeter eine weitere Oberflaeche."""

    def say(self, text: str) -> None: ...

    def problem(self, text: str) -> None:
        """Hinweis zu einem Fehler; die Sitzung geht weiter (im Terminal wie say)."""
        ...

    def ask_text(self, prompt: str) -> str:
        """Freier Text; EOFError am Ende der Eingabe."""
        ...

    def choose(self, prompt: str, options: Sequence[Option]) -> Option | None:
        """Eine Wahl, die nur hier wirkt (etwa e/s/a); fragt nach, bis etwas passt; None am Ende der Eingabe."""
        ...

    def approve(self, card: Card) -> Decision:
        """Eine Freigabe; ohne Terminal immer abgelehnt."""
        ...


def not_recognised(answer: str) -> str:
    """Der Hinweis, wenn eine Antwort an einer Karte nichts waehlt; danach kommt dieselbe Frage."""
    text = answer.strip()
    if text.startswith("/"):
        return f"„{text}“ geht erst nach dieser Karte. Bitte zuerst die Karte beantworten (Strg+C bricht ab)."
    if not text:
        return "Enter wählt hier nichts."
    return f"Nicht erkannt: „{text}“."


def discard_typeahead() -> None:
    """Verwirft Tasten, die vor einer Frage getippt wurden.

    Ein zweites Enter, waehrend das Modell noch schreibt, soll den Entwurf
    nicht ungesehen uebernehmen.
    """
    try:
        import termios

        if sys.stdin.isatty():
            termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except (ImportError, OSError, ValueError):
        pass


class TerminalChannel:
    """Der Kanal im Terminal. ``interactive`` falsch: kein Terminal, jede Freigabe wird abgelehnt."""

    def __init__(
        self,
        ask: Callable[[str], str] = input,
        out: Callable[[str], None] = print,
        interactive: bool = True,
        discard: Callable[[], None] = discard_typeahead,
    ) -> None:
        self.ask, self.out, self.interactive, self.discard = ask, out, interactive, discard

    def say(self, text: str) -> None:
        # Alles, was auf den Schirm kommt, ohne Steuerzeichen: Auch Modell und Asana koennen fremden Text enthalten.
        self.out(day.clean(text, keep_newlines=True))

    def problem(self, text: str) -> None:
        self.say(text)

    def ask_text(self, prompt: str) -> str:
        return self.ask(prompt)

    def choose(self, prompt: str, options: Sequence[Option]) -> Option | None:
        card = Card(prompt, tuple(options))
        while True:
            self.discard()
            try:
                answer = self.ask(prompt)
            except EOFError:
                return None
            option = card.pick(answer)
            if option is not None:
                return option
            self.say(not_recognised(answer))

    def approve(self, card: Card) -> Decision:
        if not self.interactive:
            self.say(REFUSED)
            return Decision(refused=True)
        for line in card.lines:
            self.say(line)
        while True:
            self.discard()
            try:
                answer = self.ask(card.question)
            except EOFError:
                return Decision()
            decision = card.read(answer)
            if not decision.retry:
                return decision
            self.say(decision.retry)


YES = Option("ja", ("j", "ja"))
NO = Option("nein", ("", "n", "nein"))
# "s" heisst an jeder Karte "spaeter"; Enter heisst nirgends "ueberspringen".
LATER = Option("spaeter", ("s", "später", "spaeter"))
# Freigabe eines Entwurfs; die Woerter sind die von message_agent.review, dazu "spaeter".
DRAFT_CARD = Card(
    "Übernehmen (Enter), später (s), verwerfen (n), Aufgabe ablehnen (a) oder Änderungswunsch eintippen: ",
    (
        Option("uebernehmen", tuple(sorted(message_agent.ACCEPT))),
        LATER,
        Option("verwerfen", tuple(sorted(message_agent.DROP))),
        Option("ablehnen", tuple(sorted(message_agent.REFUSE))),
    ),
    free_text=True,
    wish=True,
)
DRAFT_ANSWERS = {"uebernehmen": "j", "verwerfen": "n", "ablehnen": "a"}  # was review() je Entscheidung versteht
CHOICES = (
    Option("erledigt", ("e", "erledigt")),
    LATER,
    Option("ablehnen", ("a", "ablehnen")),
)
CHOICE_PROMPT = "Erledigt (e), später (s) oder ablehnen (a): "
PLAN_CARD = Card(
    "\nDeine Antwort (Enter = passt so, s = später, sonst Änderung eintippen): ",
    (Option("passt", ("", "j")), LATER),
    free_text=True,
    wish=True,
)
# Auswahl von Anhaengen: nur "alle" oder Nummern ("1,3", "2 und 4").
SELECTION = re.compile(r"alle|\d+(?:\s*(?:,|und|\s)\s*\d+)*")
# Bemerkungen zuruecknehmen: nur mit Nummern ("/notizen entfernen 3", "entfernen #2, #5").
NOTE_REMOVAL = re.compile(r"entfernen\s+(#?\d+(?:\s*(?:,|und|\s)\s*#?\d+)*)", re.IGNORECASE)


def asana_confirm(channel: Channel) -> Callable[[str], str]:
    """Die Rueckfrage fuer ``asana_actions.act`` ueber den Kanal; ausgefuehrt wird nur nach einem j.

    Bei der Auswahl von Anhaengen gilt nur "alle" oder Nummern, danach noch ein
    j: Ein eingeuebtes "a" (bei Nachrichten "ablehnen") haengt so nie alles an.
    Eine Frage, die der Code nicht kennt, behandelt er wie eine Auswahl; lieber
    nichts tun als raten.
    """

    def confirm(prompt: str) -> str:
        if prompt == asana_actions.EXECUTE_QUESTION:
            return "j" if channel.approve(Card(prompt, (YES,))).option == YES else "n"
        decision = channel.approve(Card(prompt, (Option("keine", ("", "n", "nein", "keine")),), free_text=True))
        picked = " ".join(decision.text.casefold().split())
        if not picked:
            return "n"
        if not SELECTION.fullmatch(picked):
            channel.say("Bitte „alle“ oder Nummern wie 1,3 eintippen; „a“ oder „j“ wählen hier nichts aus.")
            return "n"
        again = channel.approve(Card(f"Anhängen ({picked})? Ausführen? (j/n) ", (YES,)))
        return picked if again.option == YES else "n"

    return confirm


def problem_text(exc: BaseException) -> str:
    """Der Hinweis zu einem Fehler; ein unbekannter wird kurz benannt, damit die Sitzung weitergeht."""
    text = errors.explain(exc)
    if text is None:
        text = f"Unerwarteter Fehler ({type(exc).__name__}: {exc}). {errors.DEBUG_HINT}"
    if errors.debug():
        text = "".join(traceback.format_exception(exc)) + text
    return text


# --- Werkzeuge, die von aussen kommen (in Tests ersetzt)


@dataclass
class AsanaTools:
    """Was /asana braucht: Lesen und Schreiben bei Asana, das Protokoll und die Helfer fuer Beschreibung und Anhaenge."""

    transport: Transport
    writer: Writer
    journal: Journal
    drafter: Drafter | None = None
    finder: Finder | None = None
    after: Callable[[datetime], None] = lambda now: None  # nach einer ausgefuehrten Aktion


def refresh_mirror(transport: Transport, now: datetime) -> None:
    """Gleicht den Spiegel nach einer Aktion ab, damit Abfragen die Aenderung gleich kennen (wie asana_actions).

    Das Ergebnis steht in der Frische, sonst zeigte die Fusszeile den Spiegel als veraltet.
    """
    asana_mirror.refresh_after_action(transport, now)


@contextmanager
def live_asana(session: "Session", secret: Callable[[], str] = asana_token) -> Iterator[AsanaTools]:
    """Die echten Werkzeuge fuer /asana: Token aus dem Schluesselbund, Protokoll in der Agenten-Datenbank.

    Auch das Modell fuer Beschreibungen kommt ueber die Sitzung, samt Hinweis im Kanal.
    """
    profile = session.profile
    token = secret()
    transport = http_transport(token)
    journal = Journal()
    model_for = lambda profile, agent: session.model(agent)  # noqa: E731
    try:
        with (
            asana_actions.description_drafter(profile, model_for) as drafter,
            asana_actions.attachment_finder(profile) as finder,
        ):
            yield AsanaTools(
                transport,
                asana_actions.http_writer(token),
                journal,
                drafter,
                finder,
                lambda now: refresh_mirror(transport, now),
            )
    finally:
        journal.close()


def live_conversation(session: "Session") -> ask.Conversation:
    """Das Gespraech fuer freie Fragen: Suchindex einmal abgeglichen, Spiegel fuer Listenfragen zu Asana."""
    profile, store = session.profile, session.store
    index = session.resources.enter_context(closing(search.Index()))
    search.refresh(index, profile, store)
    notes: list[str] = []
    embedder = search.prepare_meaning(index, profile, notes)
    for note in notes:
        session.channel.say(note)
    mirror = None
    if asana_mirror.mirror_path().is_file():
        mirror = session.resources.enter_context(closing(asana_mirror.Mirror()))
    budget = conversation_budget(profile)
    return ask.Conversation(index, session.model(ask.AGENT_NAME), embedder, store, mirror, budget=budget)


def conversation_budget(profile: Profile) -> int:
    """Zeichen eines genannten Dokuments fuer das Gespraech: mehr bei grossem Kontextfenster des Modells."""
    large = (llm.context_tokens(profile, ask.AGENT_NAME) or 0) >= ask.LARGE_CONTEXT
    return ask.LARGE_BUDGET if large else ask.ENTRY_BUDGET


# --- Sitzung


@dataclass(frozen=True)
class Command:
    """Ein Befehl der Sitzung; die Hilfe kommt aus dieser Tabelle."""

    name: str
    hint: str  # Argument fuer die Hilfe, etwa "<Satz>"
    help: str
    handler: Callable[["Session", str], object]
    uses_model: bool = False  # kann ein Modell fragen


STOP = object()  # Rueckgabe eines Befehls: Sitzung beenden
# Hinweise der Einzelbefehle, die in der Sitzung anders lauten; leer: Die Sitzung sagt es selbst.
SESSION_WORDING = {
    asana_actions.UNDO_HINT: "Zurücknehmen: /asana rueckgaengig",
    asana_actions.ATTACH_HINT: "Passende Dateien anhängen: /asana Häng die passenden Dateien an die eben geänderte Aufgabe an",
    message_agent.KEPT: "",
}


class Session:
    """Eine Sitzung „Mein Tag“: Tagesansicht, Karten, Befehle und Fragen.

    ``now`` ist die Uhr (eine Funktion), denn die Sitzung laeuft lange.
    ``model_for(profile, agent, notice=...)`` liefert das Modell eines Agenten;
    den Hinweis auf ein Modell ausserhalb gibt es ueber den Kanal aus.
    """

    def __init__(
        self,
        channel: Channel,
        now: Callable[[], datetime],
        store: Store,
        profile: Profile,
        model_for: Callable[..., object] = llm.model_for,
        *,
        fetch: Callable[..., list[Event]] = fetch_events,
        mirror: object = day.MIRROR_FILE,
        status_line: Callable[[Store, datetime], str] | None = None,
        copy: Callable[[str], bool] = message_agent.to_clipboard,
        asana: Callable[["Session"], object] = live_asana,
        conversation: Callable[["Session"], ask.Conversation] = live_conversation,
        stories: Callable[[Profile], list] = scrum_master.all_stories,
        journal: Callable[[], Journal] = Journal,
        on_view: Callable[[day.DayView], None] | None = None,
        on_profile: Callable[[Profile], None] | None = None,
        installed: model_choice.Loader = model_choice.available_models,
        profile_file: Path | None = None,
    ) -> None:
        self.channel, self.now, self.store, self.profile = channel, now, store, profile
        self.on_view = on_view  # bekommt jede Tagesansicht (/heute), etwa fuer ein Panel; im Terminal leer
        self.on_profile = on_profile  # bekommt das Profil nach /model AGENT MODELL, etwa fuer die Fusszeile
        self.installed = installed  # die lokalen Modelle: Ollama und llama-server (model_choice.available_models)
        self.profile_file = profile_file  # None: das Profil aus profile.profile_path()
        self.model_for = model_for
        self.fetch, self.mirror, self.status_line = fetch, mirror, status_line
        self.copy, self.asana_tools, self.conversation, self.stories = copy, asana, conversation, stories
        self.journal = journal  # das Protokoll von Asana steuern, fuer /asana protokoll ohne Token
        self.later: set[int] = set()  # "spaeter": nur in dieser Sitzung
        self.chat: ask.Conversation | None = None
        self.resources = ExitStack()
        self.synced_at: datetime | None = None
        self.cards = 0

    def model(self, agent: str):
        return self.model_for(self.profile, agent, notice=self.channel.say)

    def relay(self, text: str) -> None:
        """Gibt die Ausgabe eines Agenten weiter; Hinweise auf Einzelbefehle heissen hier wie die Befehle der Sitzung."""
        text = SESSION_WORDING.get(text, text)
        if text:
            self.channel.say(text)

    # --- Ablauf

    def run(self) -> int:
        """Tagesansicht, dann Eingaben bis /ende oder Ende der Eingabe."""
        run_id = self.store.start_run(AGENT_NAME)
        status = "fehler"
        try:
            self.execute("/heute")
            self.channel.say(START_HINT)
            while True:
                try:
                    text = self.channel.ask_text(PROMPT)
                except (EOFError, KeyboardInterrupt):
                    self.channel.say("")
                    break
                if not self.execute(text):
                    break
            status = "ok"
        finally:
            self.resources.close()
            self.store.finish_run(run_id, status, f"{self.cards} Karten, {len(self.later)} später")
        return 0

    def execute(self, text: str) -> bool:
        """Fuehrt eine Eingabe aus; False beendet die Sitzung. Ein Fehler wird ein Hinweis."""
        try:
            return self.dispatch(text)() is not STOP
        except KeyboardInterrupt:
            self.channel.say("Abgebrochen.")
        except Exception as exc:
            self.channel.problem(problem_text(exc))
        return True

    def dispatch(self, text: str) -> Callable[[], object]:
        """Was eine Eingabe ausloest; das entscheidet der Code, kein Modell."""
        text = text.strip()
        if not text:
            return lambda: self.next_card("")
        if text == "?":
            return lambda: self.help("")
        if not text.startswith("/"):
            return lambda: self.question(text)
        name, _, argument = text[1:].partition(" ")
        command = BY_NAME.get(name.casefold())
        if command is None:
            return lambda: self.channel.say(f"Unbekannter Befehl „/{name}“. Alle Befehle: /hilfe")
        return lambda: command.handler(self, argument.strip())

    def refresh(self, force: bool = False) -> None:
        """Kalenderabgleich vor dem Lesen der Aufgaben, hoechstens alle ``REFRESH_AFTER``."""
        now = self.now()
        if not force and self.synced_at is not None and now - self.synced_at < REFRESH_AFTER:
            return
        sync.refresh(self.store, self.profile, now, fetch=self.fetch, out=self.channel.say)
        self.synced_at = now

    # --- Befehle

    def show_day(self, argument: str = "") -> None:
        now = self.now()
        view = day.build(now, self.store, self.profile, fetch=self.fetch, mirror=self.mirror, status_line=self.status_line)
        self.synced_at = now
        self.channel.say("\n".join(day.lines(view)))
        if self.on_view is not None:
            self.on_view(view)

    def next_card(self, argument: str = "") -> None:
        """Die naechste offene Aufgabe als Karte; Aufgaben, die fuer spaeter zurueckgelegt sind, nicht."""
        self.refresh()
        now = self.now()
        item = next(
            (item for item in next_tasks(self.store, now) if item.level != OBSOLETE and item.task.id not in self.later),
            None,
        )
        if item is None:
            later = len(self.later)
            rest = f" {later} für später zurückgelegt; nach einem neuen Start sind sie wieder dabei." if later else ""
            self.channel.say("Keine offene Aufgabe mehr." + rest)
            return
        self.cards += 1
        self.channel.say(f"\n{item_line(item, self.profile)}")
        try:
            if item.task.kind == planner_agent.MOVE and item.event is not None:
                self.message_card(item)
            elif item.task.kind == planner_agent.PREPARATION and item.event is not None:
                self.preparation_card(item)
            else:
                self.decide(item)
        except Exception as exc:
            # Scheitert das Modell (Ollama aus, Freigabe fehlt), kaeme Enter sonst immer wieder zu dieser Karte.
            self.later.add(item.task.id)
            self.channel.problem(problem_text(exc))
            self.channel.say(f"#{item.task.id} zurückgelegt; Enter zeigt die nächste Aufgabe, nach einem neuen Start ist sie wieder dabei.")

    def message_card(self, item: StatusItem) -> None:
        """Entwurf schreiben (oder den gespeicherten nehmen) und freigeben wie im Nachrichten-Agenten.

        Das Modell entsteht erst, wenn ein neuer Entwurf noetig ist: Einen
        gespeicherten zu zeigen braucht weder Modell noch Freigabe dafuer.
        """
        task, event = item.task, item.event
        stored = task.status == IN_PROGRESS and bool(task.result)  # wie message_agent.draft
        model = None if stored else self.model(message_agent.AGENT_NAME)
        try:
            result = message_agent.draft(task, event, self.profile, self.store, model, now=self.now())
        except message_agent.NoMessageTask as exc:  # auch: Termin hat begonnen
            self.channel.say(str(exc))
            self.later.add(task.id)
            return
        if result.source == message_agent.TEMPLATE:
            self.channel.say("Hinweis: Das Modell lieferte nichts Brauchbares, der Entwurf stammt aus der Vorlage.")

        def redo(change: str) -> message_agent.Draft:
            nonlocal model
            if model is None:
                model = self.model(message_agent.AGENT_NAME)
            current = next(other for other in self.store.tasks() if other.id == task.id)
            return message_agent.draft(current, event, self.profile, self.store, model, change=change, now=self.now())

        outcome = message_agent.review(
            task, result, self.store, redo, ask=self.draft_answer, out=self.relay, copy=self.copy
        )
        if outcome == "offen":
            self.channel.say(f"#{task.id} später; der Entwurf bleibt gespeichert, in dieser Sitzung kommt sie nicht wieder.")
        if outcome not in ("uebernommen", "abgelehnt"):
            self.later.add(task.id)

    def draft_answer(self, prompt: str) -> str:
        """Antwort fuer ``message_agent.review``: der Entwurf als Freigabe, "merken?" als Wahl."""
        if prompt != message_agent.QUESTION:
            return "j" if self.channel.choose(prompt, (YES, NO)) == YES else "n"
        decision = self.channel.approve(DRAFT_CARD)
        if decision.choice in DRAFT_ANSWERS:
            return DRAFT_ANSWERS[decision.choice]
        if decision.text:
            return decision.text
        raise EOFError  # spaeter, ohne Terminal oder abgebrochen: Der Entwurf bleibt gespeichert, die Aufgabe offen

    def preparation_card(self, item: StatusItem) -> None:
        """Einordnung des Termins (gespeichert oder neu), dann e/s/a; das Modell nur fuer eine neue."""
        task, event = item.task, item.event
        known = self.store.brief(task.id)
        stored = known is not None and known.title == event.title  # wie meeting_agent.analyse
        model = None if stored else self.model(meeting_agent.AGENT_NAME)
        brief = meeting_agent.analyse(task, event, self.profile, self.store, model)
        notes = meeting_agent.brief_notes(brief, self.profile, event.context)
        self.channel.say(Headed(format_notes(notes).strip("\n"), notes))
        self.decide(item)

    def decide(self, item: StatusItem) -> None:
        task = item.task
        option = self.channel.choose(CHOICE_PROMPT, CHOICES)  # None: Ende der Eingabe
        if option is not None and option.decision == "erledigt":
            self.store.set_status(task.id, DONE)
            self.channel.say(f"#{task.id} erledigt.")
        elif option is not None and option.decision == "ablehnen":
            self.store.set_status(task.id, REJECTED, "vom Nutzer herausgenommen")
            self.channel.say(f"#{task.id} abgelehnt; der Planungs-Agent legt sie nicht wieder an.")
        else:
            self.later.add(task.id)
            self.channel.say(f"#{task.id} später; in dieser Sitzung kommt sie nicht wieder.")

    def plan(self, argument: str = "") -> None:
        """Wochenplan: planen, wenn der Zeitraum ungeplant ist, sonst den wartenden zeigen; dann absegnen.

        Den Zeitraum waehlt der Code. Ein Ja kostet keinen Modellaufruf; nur eine
        Aenderung geht an das Modell der Rueckmeldung.
        """
        now = self.now()
        today = now.date()
        deps = planner_agent.PlannerDeps(today=today, store=self.store, profile=self.profile, fetch=self.fetch, now=now)
        if week_to_plan(today, self.store):
            text = planner_agent.plan_ahead(deps)
        else:
            self.refresh(force=True)
            text = planner_agent.show_stored(deps)
        self.channel.say(Headed(text, deps.notes))  # nur Ueberschriften aus Code, keine Modellantwort
        self.channel.say(f"\nKurzfassung\n{planner_agent.briefing(deps)}")
        blocked = feedback.unavailable(self.profile)
        if blocked:
            self.channel.say(blocked)
        decision = self.channel.approve(PLAN_CARD)
        if decision.refused:
            return
        if decision.choice == LATER.decision or (decision.option is None and not decision.text):
            self.channel.say("Nicht abgesegnet; der Plan wartet weiter.")
            return
        answer = decision.text
        model = None if feedback.is_approval(answer) else self.model(feedback.AGENT_NAME)
        spans = [(plan.start, plan.end) for plan in deps.plans]  # abgesegnet ist nur, was oben stand
        planner_agent.settle(
            self.store, self.profile, today, model, ask=lambda prompt: answer, out=self.channel.say, spans=spans
        )
        waiting = planner_agent.waiting_ranges(self.store, today)
        if waiting:
            names = ", ".join(f"{start:%d.%m.}–{end:%d.%m.%Y}" for start, end in waiting)
            self.channel.say(f"Noch auf Freigabe wartet: {names}. Absegnen mit /plan")

    def show_tasks(self, argument: str = "") -> None:
        """Die Aufgaben wie ``python -m local_agents.tasks``: vorher den Kalender abgleichen (hoechstens alle 10 Min)."""
        self.refresh()
        statuses = None if argument == "alle" else (OPEN, IN_PROGRESS)
        self.channel.say(task_list.format_tasks(self.store.tasks(statuses), self.profile))

    def finish(self, argument: str = "") -> None:
        number = argument.lstrip("#")
        if not number.isdigit():
            self.channel.say("Welche Aufgabe? Etwa: /erledigt 12")
        elif self.store.set_status(int(number), DONE):
            self.channel.say(f"Aufgabe #{number}: erledigt.")
        else:
            self.channel.say(f"Aufgabe #{number} gibt es nicht.")

    def notes(self, argument: str = "") -> None:
        """Ohne Text die offenen Bemerkungen; mit Text eine neue, wie beim Scrum Master.

        Mit Text wird nur vermerkt, auch wenn er "entfernen" oder "streichen"
        enthaelt; zuruecknehmen geht nur mit ausdruecklichen Nummern
        (``/notizen entfernen 3``), nie mit einer geratenen Bemerkung.
        """
        if not argument:
            self.channel.say(scrum_master.format_notes(self.store.story_notes((NOTE_OPEN,))))
            return
        removal = NOTE_REMOVAL.fullmatch(argument)
        if removal:
            numbers = [int(number) for number in re.findall(r"\d+", removal.group(1))]
            removed = [number for number in numbers if self.store.set_note_status(number, NOTE_REMOVED)]
            missing = [number for number in numbers if number not in removed]
            lines = ["Entfernt: " + ", ".join(f"#{number}" for number in removed)] if removed else []
            lines += [f"Bemerkung #{number} gibt es nicht." for number in missing]
            self.channel.say("\n".join(lines))
            return
        stories = self.stories(self.profile)
        if not stories:
            self.channel.say("Keine Stories gefunden. stories_dir im Profil setzen, siehe README.")
            return
        master = scrum_master.ScrumMaster(
            self.store, self.profile, self.model(scrum_master.AGENT_NAME), self.now(), stories
        )
        run_id = self.store.start_run(scrum_master.AGENT_NAME)
        try:
            saved = master.record(argument, SOURCE)
        except BaseException:
            self.store.finish_run(run_id, "fehler")
            raise
        self.store.finish_run(run_id, "ok", f"{len(saved)} Bemerkungen über {SOURCE}")
        self.channel.say("\n".join(["Vermerkt:", *(scrum_master.note_line(note) for note in saved)]))
        if saved:
            self.channel.say("Zurücknehmen: /notizen entfernen " + ", ".join(str(note.id) for note in saved))

    def asana(self, argument: str = "") -> None:
        """Eine Aktion in Asana je Satz; ausgefuehrt nur nach einem getippten j."""
        if not argument:
            self.channel.say("Was soll in Asana geschehen? Etwa: /asana Leg die Aufgabe Folien bauen bis Freitag an")
            return
        if argument == "protokoll":  # liest nur das lokale Protokoll: ohne Token, ohne Asana
            with closing(self.journal()) as journal:
                self.channel.say("\n".join(asana_actions.journal_lines(journal.rows())))
            return
        now = self.now().astimezone()
        confirm = asana_confirm(self.channel)
        with self.asana_tools(self) as tools:
            if argument == "rueckgaengig":
                result = asana_actions.undo_last(
                    self.profile, tools.transport, tools.writer, tools.journal, now, confirm, self.relay
                )
            else:
                model = self.model(asana_actions.AGENT_NAME)
                result = asana_actions.act(
                    argument, self.profile, model, tools.transport, tools.writer, tools.journal, now, confirm,
                    self.relay, drafter=tools.drafter, finder=tools.finder,
                )
            if result == "ausgefuehrt":
                tools.after(now)

    def models(self, argument: str = "") -> None:
        """Ohne Angabe (oder ``übersicht``) die Uebersicht je Agent; ``liste``: was lokal installiert ist; ``AGENT MODELL``: waehlen."""
        words = argument.split()
        if not words or [word.casefold() for word in words] in (["übersicht"], ["uebersicht"]):
            lines = llm.overview_lines(llm.overview(self.profile), llm.read_protocol())
            self.channel.say("\n".join([*lines, MODEL_USAGE]))
        elif [word.casefold() for word in words] == ["liste"]:
            self.channel.say("\n".join(self.installed_lines()))
        elif len(words) == 2:
            self.choose_model(*words)
        else:
            self.channel.say(MODEL_USAGE)

    def installed_lines(self) -> list[str]:
        """Die installierten lokalen Modelle mit Groesse und wer sie nutzt; was keinem Agenten dient, am Ende."""
        installed = self.installed()
        usable = model_choice.choosable(installed)
        users: dict[str, list[str]] = {}
        for row in model_choice.assignments(self.profile):
            used = row.installed(usable)
            if used is not None and (row.agent == model_choice.DEFAULT or row.own):
                users.setdefault(used.name, []).append("Standard" if row.agent == model_choice.DEFAULT else row.agent)
        if not usable:
            lines = ["Im lokalen Ollama ist kein Modell installiert, das Text schreibt. Laden etwa: ollama pull gpt-oss:20b"]
        else:
            width = max(len(model.name) for model in usable) + 2
            served = any(model.server != "ollama" for model in usable)  # Modelle des eigenen llama-servers
            lines = [f"Lokal {'verfügbar (Ollama und llama.cpp)' if served else 'installiert (Ollama)'}, für Agenten geeignet:"]
            for model in usable:
                using = f" · nutzt: {', '.join(users[model.name])}" if model.name in users else ""
                lines.append(f"  {model.name.ljust(width)}{model.detail}{using}")
        if usable and not any(model.server == "ollama" for model in installed):
            lines.append("Ollama antwortet nicht (oder hat kein Modell): Hier stehen nur die Modelle des llama-servers.")
        skipped = [model.name for model in installed if model.local and not model.usable]
        if skipped:
            lines.append(f"Nicht angeboten (schreibt keinen Text, etwa nur Embeddings): {', '.join(skipped)}")
        outside = [model.name for model in installed if not model.local]
        if outside:
            lines.append(f"Außerhalb des Rechners (Ollama Cloud), hier nicht wählbar: {', '.join(outside)}")
        return [*lines, "Wählen: /model AGENT MODELL"]

    def choose_model(self, agent_word: str, model_word: str) -> None:
        """Schreibt ein lokal installiertes Modell als Eintrag des Agenten ins Profil; ``standard`` nimmt ihn zurueck.

        Massgeblich ist die Profildatei, wie sie jetzt ist, auch was seit dem
        Start von Hand dazukam. Fuer ``default`` gilt die Wahl danach fuer alle
        Agenten: Ihre eigenen Eintraege entfallen im selben Schreibvorgang (auch
        einer ausserhalb des Rechners), und die Antwort nennt sie. Ein Modell
        ausserhalb des Rechners waehlt man hier nicht (dafuer gibt es die Freigabe
        in ``python -m local_agents.llm einrichten``). Es gilt ab dem naechsten
        Befehl; ein Modell wird dafuer nicht gefragt.
        """
        agent = model_choice.find_agent(agent_word)
        if agent is None:
            self.channel.say(f"Unbekannter Agent „{agent_word}“. Agenten: {', '.join(model_choice.AGENTS)}")
            return
        # Massgeblich ist die Datei, wie sie jetzt ist: auch was seit dem Start von Hand dazukam.
        path = self.profile_file or profile_path()
        now = dataclasses.replace(self.profile, models=model_choice.read_models(path))
        row = next(row for row in model_choice.assignments(now) if row.agent == agent)
        model = None
        if model_word.casefold() == model_choice.STANDARD:
            spec = ""
            same = not row.own
        else:
            installed = self.installed()
            model = model_choice.find_installed(model_word, installed)
            if model is None:
                where = model_choice.outside(model_word)
            else:
                where = "" if model.local else "Ollama Cloud"  # in `ollama list`, rechnet aber dort
            if where:
                self.channel.say(
                    f"„{model_word}“ läuft außerhalb des Rechners ({where}); hier wählst du nur lokal installierte "
                    "Ollama-Modelle. Ein Modell außerhalb steht von Hand unter [models] im Profil und braucht eine "
                    f"Freigabe: {llm.SETUP_COMMAND}"
                )
                return
            if model is None or not model.usable:
                offered = ", ".join(found.name for found in model_choice.choosable(installed)) or "keines"
                if model is None and model_word.startswith(f"{llm.LLAMACPP}:"):
                    self.channel.say(
                        f"„{model_word}“ bietet der llama-server gerade nicht an (läuft er? Adresse: "
                        f"LLAMACPP_BASE_URL). Zur Wahl: {offered}."
                    )
                    return
                if model is None and not any(found.server == "ollama" for found in installed):
                    self.channel.say(
                        f"„{model_word}“ kann ich nicht prüfen: Ollama antwortet nicht (oder hat kein Modell). "
                        f"Zur Wahl: {offered}."
                    )
                    return
                why = "schreibt keinen Text" if model is not None else "ist im lokalen Ollama nicht installiert"
                self.channel.say(f"„{model_word}“ {why}. Zur Wahl: {offered}. Laden: ollama pull NAME")
                return
            spec = model_choice.spec_for(model.name)
            # Derselbe Eintrag, auch anders geschrieben (gemma4 statt gemma4:latest): nichts zu schreiben.
            same = bool(row.own) and row.installed(installed) == model
        same = same or now.models.get(agent, "") == spec
        # Ein Standard gilt fuer alle: Eigene Eintraege der Agenten entfallen mit ihm.
        removed = {} if agent != model_choice.DEFAULT else {
            other: now.models[other] for other in llm.AGENT_CLASSES if now.models.get(other)
        }
        if same and not removed:
            if now.models != self.profile.models:
                self.apply_profile(now)  # von Hand geaendert: die Sitzung zieht nach
            self.channel.say(f"{agent} nutzt schon {row.name} ({row.source}); nichts geändert.")
            return
        changes = ({} if same else {agent: spec}) | {other: "" for other in removed}
        models = model_choice.write_models(changes, path)
        self.apply_profile(dataclasses.replace(self.profile, models=models))
        self.channel.say("\n".join(self.chosen_lines(agent, model if not same else None, path, removed, changed=not same)))

    def chosen_lines(
        self,
        agent: str,
        model: model_choice.Installed | None,
        path: Path,
        removed: dict[str, str] | None = None,
        changed: bool = True,
    ) -> list[str]:
        """Was nach einer Wahl gilt, welche eigenen Eintraege entfallen sind, wo es steht und worauf zu achten ist."""
        rows = {row.agent: row for row in model_choice.assignments(self.profile)}
        row = rows[agent]
        where = "lokal" if not row.remote else "außerhalb des Rechners"
        if agent == model_choice.DEFAULT:
            origin = "" if row.own else " (aus dem Code)"
            verb = "ist jetzt" if changed else "bleibt"
            lines = [f"Standard {verb} {row.name}{origin}, {where}; das gilt jetzt für alle Agenten."]
            if removed:
                lines.append("Eigene Einträge entfernt: " + ", ".join(f"{other} ({spec})" for other, spec in removed.items()) + ".")
        elif row.own:
            lines = [f"{agent} ({row.label}) nutzt jetzt {row.name}, {where}."]
        else:
            lines = [f"{agent} hat keinen eigenen Eintrag mehr und nutzt {row.name} ({row.source}), {where}."]
        following = model_choice.followers(self.profile, agent) if agent != model_choice.DEFAULT else []
        if following:
            lines.append(f"Ohne eigenen Eintrag folgen: {', '.join(following)}.")
        lines.append(f"Gespeichert unter [models] in {model_choice.short_path(path)}; gilt ab dem nächsten Befehl.")
        if model is not None and not model.tools:
            lines.append(f"Hinweis: {model.name} ruft laut Ollama keine Werkzeuge auf; Agenten mit Werkzeugen können damit scheitern.")
        if model is not None and model.context is None and model.server == "ollama":
            lines.append(
                f"Hinweis: {model.name} hat kein festes Kontextfenster; Ollama lädt es dann oft mit 4K bis 8K und "
                f"schneidet ab. 16K festlegen: python -m local_agents.context_window einrichten "
                f"{model_choice.spec_for(model.name)}"
            )
        return lines

    def apply_profile(self, profile: Profile) -> None:
        """Uebernimmt ein geaendertes Profil; ein laufendes Gespraech behaelt seinen Verlauf und bekommt das neue Modell."""
        before = self.profile.model_for(ask.AGENT_NAME)
        self.profile = profile
        if self.chat is not None and profile.model_for(ask.AGENT_NAME) != before:
            try:
                self.chat.model = self.model(ask.AGENT_NAME)
                self.chat.budget = conversation_budget(profile)
            except Exception:
                self.chat = None  # das naechste Gespraech beginnt neu und meldet den Fehler dort
        if self.on_profile is not None:
            self.on_profile(profile)

    def help(self, argument: str = "") -> None:
        lines = ["Enter auf leerer Zeile: nächste Aufgabe. Freier Text: Frage zu den Unterlagen (nur lesend)."]
        calls = [f"/{command.name}" + (f" {command.hint}" if command.hint else "") for command in COMMANDS]
        width = max(20, *(len(call) + 2 for call in calls))
        for command, call in zip(COMMANDS, calls):
            lines.append(f"  {call.ljust(width)}{command.help}" + (" (fragt ein Modell)" if command.uses_model else ""))
        self.channel.say("\n".join(lines))

    def end(self, argument: str = "") -> object:
        return STOP

    def question(self, text: str) -> None:
        """Freier Text: eine Frage an das Gespraech, das seinen Verlauf behaelt; es aendert nichts."""
        self.channel.say(QUESTION_HINT)
        if self.chat is None:
            self.chat = self.conversation(self)
        self.channel.say(ask.answer_lines(self.chat.ask(text)))


COMMANDS = (
    Command("weiter", "", "nächste Aufgabe als Karte (wie Enter)", Session.next_card, uses_model=True),
    Command("heute", "", "Tagesansicht, gleicht vorher den Kalender ab", Session.show_day),
    Command("plan", "", "Wochenplan anlegen oder den wartenden zeigen, dann absegnen", Session.plan, uses_model=True),
    Command("aufgaben", "[alle]", "offene Aufgaben (mit alle: auch erledigte)", Session.show_tasks),
    Command("erledigt", "N", "Aufgabe #N abhaken", Session.finish),
    Command("notizen", "[Text]", "offene Bemerkungen; mit Text eine neue vermerken (entfernen N: zurücknehmen)", Session.notes, uses_model=True),
    Command("asana", "<Satz>", "eine Aktion in Asana, nur nach j (auch: rueckgaengig, protokoll)", Session.asana, uses_model=True),
    Command(
        "model",
        "[Agent Modell]",
        "Modell je Agent: ohne Angabe die Übersicht (im Vollbild die Auswahl; dort: übersicht), mit Agent und Modell "
        "wählen (lokal installiert; liste: was da ist; default gilt für alle)",
        Session.models,
    ),
    Command("hilfe", "", "diese Übersicht", Session.help),
    Command("ende", "", "Sitzung beenden (auch Strg+D)", Session.end),
)
BY_NAME = {command.name: command for command in COMMANDS}
BY_NAME["modell"] = BY_NAME["model"]  # das fruehere Wort geht weiter, steht aber in keiner Hilfe


def terminal() -> bool:
    """Ob Ein- und Ausgabe an einem Terminal haengen; nur dann gibt es Freigaben."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def main(
    argv: list[str],
    *,
    interactive: Callable[[], bool] = terminal,
    profile: Profile | None = None,
    store: Store | None = None,
    now: Callable[[], datetime] = datetime.now,
    **options,
) -> int:
    """Die Sitzung im Terminal. Mit umgeleiteter Ein- oder Ausgabe (Pipe, Datei) lehnt sie jede Freigabe ab.

    ``options`` gehen an ``Session`` (in Tests: Modelle, Kalender, Asana).
    """
    if len(argv) > 1:
        print(__doc__, file=sys.stderr)
        return 2
    profile = profile or load_profile()
    own_store = store is None
    store = Store() if own_store else store
    try:
        channel = TerminalChannel(interactive=interactive())
        return Session(channel, now, store, profile, **options).run()
    finally:
        if own_store:
            store.close()


if __name__ == "__main__":
    sys.exit(guarded(main, sys.argv))
