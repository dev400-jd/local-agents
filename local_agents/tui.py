"""Mein Tag als Vollbild-Oberflaeche im Terminal (Textual), auf dem Sitzungskern.

Aufruf: python -m local_agents (mit dem Extra ``ui`` und an einem Terminal);
``python -m local_agents --einfach`` ist die einfache Eingabe ohne Vollbild.

Aufbau: links der Verlauf (Ausgaben der Sitzung, eine Schrittzeile je
Modelllauf, Karten zum Freigeben), rechts das Panel „Heute“ (ab 100 Spalten,
Strg+T), darunter die Eingabe und die Fusszeile (Modell, Stand der Daten,
Offenes). Die Logik bleibt in ``session.Session``, die in ihrem eigenen Thread
laeuft (tui_channel.py); diese Datei zeigt nur an und uebersetzt Tasten in die
Antworten, die auch das Terminal kennt (``Card.pick``/``Card.read``).

``/model`` (auch aus der Palette) oeffnet die Seite „Modell je Agent“ im ganzen
Fenster: erst den Agenten, dann eines der lokal installierten Ollama-Modelle
(model_choice.py). Die Wahl geht wie getippt als Zeile ``/model AGENT MODELL``
an die Sitzung; die schreibt sie ins Profil, und die Seite bleibt fuer den
naechsten Agenten offen. Ein Modell fuer „Standard“ gilt fuer alle Agenten.
Die Fusszeile nennt das Standardmodell und wie viele Agenten ausserhalb laufen;
beides zeigt sie nach einer Wahl sofort neu.

Was hier festgehalten ist:

- Fremder Text (Termine, Asana, Antworten des Modells) erscheint als reiner
  Text (``plain``): ohne Steuerzeichen und nie als Markup.
- An einer Karte waehlt eine Taste nur vor, Enter bestaetigt (wie Buchstabe und
  Enter im Terminal); Enter allein nimmt die Vorgabe der Karte. Was andere sehen
  (Asana), geschieht nur mit einem getippten j und Enter: ← und → waehlen dort
  nichts vor. Mausklicks entscheiden nichts.
- Tastenschutz: Eine Karte nimmt Tasten erst ``KEY_GUARD`` Sekunden, nachdem sie
  den Fokus bekommen hat; jede zu fruehe Taste verlaengert die Sperre. Den Fokus
  bekommt sie von selbst nur, wenn die Eingabe leer ist, gerade niemand tippt
  und weder Hilfe noch Palette offen ist; sonst bleibt er in der Eingabe, bis
  Tab oder Esc zur Karte wechselt. Nach Hilfe oder Palette gilt die Sperre neu.
- Kein Modell ohne Taste: Die Oberflaeche schickt nie selbst etwas ab. Eine
  Zeile, die waehrend der Arbeit eingereiht wurde, geht nur ab, wenn bis zur
  naechsten Eingabe keine Karte kam und nichts abgebrochen wurde.
- Esc bricht einen laufenden Modellaufruf ab (``runtime.RunHooks``); an einer
  Karte legt es sie beiseite, wie das Ende der Eingabe im Terminal (an einer
  Asana-Karte heisst das: nicht ausfuehren). Steht der Fokus bei offener Karte
  in der Eingabe, fuehrt Esc erst zur Karte; Platzhalter und Hinweise sagen je
  nach Fokus, was Esc gerade tut.
"""

import enum
import sys
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Literal, cast

from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.command import CommandPalette, DiscoveryHit, Hit, Hits, Provider
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.content import Content
from textual.fuzzy import Matcher
from textual.markup import escape
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.suggester import SuggestFromList
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option as ListOption
from textual.worker import Worker, WorkerState

from local_agents import asana_actions, day, freshness, llm, model_choice, runtime, session
from local_agents.asana_mirror import age_text
from local_agents.holidays import WEEKDAYS
from local_agents.profile import Profile, ProfileError, load_profile
from local_agents.session import Card, Decision, Option
from local_agents.status_agent import HEADINGS, OVERDUE, TODAY
from local_agents.store import db_path
from local_agents.tui_channel import (
    ApprovalWanted,
    ChoiceWanted,
    DueLine,
    DueReady,
    DueSnapshot,
    ProblemSaid,
    ProfileChanged,
    Said,
    SessionEnded,
    SessionFailed,
    SessionHost,
    StepEvent,
    TextualChannel,
    TextWanted,
    ViewReady,
    due_lines,
    live_run,
    resolve,
)

KEY_GUARD = 0.3  # Sekunden, bevor eine Karte Tasten annimmt
STATUS_SECONDS = 30.0  # so oft liest die Fusszeile den Stand der Daten
PANEL_MIN_WIDTH = 100  # ab so vielen Spalten steht das Panel „Heute“ von selbst da
PANEL_WIDTH = 36
JOIN_SECONDS = 10.0  # so lange wartet das Ende auf einen laufenden Schritt
MAX_ENTRIES = 500  # so viele Eintraege behaelt der Verlauf
HISTORY_SIZE = 100  # so viele fruehere Eingaben kennen ↑ und ↓ (nur im Speicher)
TICK_SECONDS = 0.25  # so oft zaehlt die laufende Schrittzeile weiter
FOCUS_POLL = 0.1  # so oft prueft eine neue Karte, ob sie den Fokus nehmen darf
STATUS_MIN_WIDTH = 12  # so viel Platz soll der Stand der Daten neben der langen Form des Modells behalten
HELP_KEY = "? Hilfe"  # steht fest rechts in der Fusszeile

STARTING_PLACEHOLDER = "Startet … die Tagesansicht braucht kein Modell"
READY_PLACEHOLDER = "Enter: nächste Aufgabe · Frage eintippen · / für Befehle · ? Hilfe"
BUSY_PLACEHOLDER = "Arbeitet … Esc bricht ab · Eingabe wird eingereiht"
CARD_PLACEHOLDER = "Karte offen: Tab oder Esc wechselt zur Karte"  # der Fokus steht in der Eingabe
AT_CARD_PLACEHOLDER = "An der Karte: Taste, dann Enter · Esc: {esc} · ? Hilfe"  # die Karte hat den Fokus
TEXT_PLACEHOLDER = "Eigener Text zur Karte, Enter schickt ab, Esc zurück zur Karte"
ENDED_PLACEHOLDER = "Sitzung beendet: Strg+Q schließt"

ECHO = "› {text}"
ECHO_ENTER = "› Enter: nächste Aufgabe"
QUEUED = "⧗ wartet: {text}"
NOT_SENT = "⧗ nicht gesendet: {text} (eine Karte kam dazwischen; ↑ holt die Zeile zurück)"
RETURNED = "⧗ nicht gesendet: {text} (steht wieder in der Eingabe)"
SET_ASIDE = "→ beiseitegelegt (Esc)"
NOT_DONE = "→ nicht ausgeführt"
NOT_DONE_ESC = "→ nicht ausgeführt (Esc)"  # Esc an einer Karte, die nach aussen wirkt (Asana)
ESC_ASIDE = "beiseitelegen"
ESC_NOT_DONE = "nicht ausführen"
CANCEL_REQUESTED = "Abbruch angefordert …"
CLAUDE_WAITS = "die laufende Anfrage über Claude-Abo endet erst von selbst"
NO_MODEL_TO_CANCEL = "Esc: Dieser Schritt fragt kein Modell; er lief zu Ende."
CANCEL_TOO_LATE = "Esc kam zu spät: Die Antwort des Modells war schon da und gilt."
CANCEL_NOT_REACHED = "Esc: Der laufende Schritt war nicht erreichbar; weitere Modellaufrufe dieses Befehls starten nicht."
QUIT_HINT = "Beenden: /ende, Strg+D auf leerer Zeile oder Strg+Q."
STARTING_HINT = "Der Start fragt kein Modell; gleich geht es los."
CARD_FIRST = "Erst die Karte beantworten: Tab oder Esc wechselt zur Karte."  # Fokus in der Eingabe
CARD_FIRST_AT_CARD = "Erst die Karte beantworten; Esc: {esc}."  # die Karte hat den Fokus
PALETTE_PLACEHOLDER = "Befehl suchen …"
NO_MATCH = "Kein Befehl passt (Esc schließt)"
JOIN_WAIT = "Die Sitzung beendet noch einen laufenden Schritt …"
JOIN_GAVE_UP = "Nicht abgewartet: Der Schritt endet mit dem Programm; der Lauf „einstieg“ bleibt ohne Abschluss."
WRITING_WAIT = "Asana wird noch geschrieben … das Programm endet, sobald Asana und Protokoll fertig sind."
SPACE_HINT = "Leertaste wählt hier nichts."
NO_TEXT_HINT = "Diese Karte nimmt keinen eigenen Text: Taste wählen, Enter bestätigt, Esc: {esc}."
ARROWS_NOT_YES = "← und → wählen hier nichts: Ausführen nur mit j, dann Enter."
TAB_FOR_TEXT = "Eigener Text: erst Tab drücken."
TO_CARD = "Tab oder Esc: zur Karte"
WRITING_FOOTER = "Eigener Text in der Eingabe: Enter schickt ihn ab · Esc: zurück zur Karte"
PANEL_ENTRY = "Panel „Heute“ ein/aus"
MODELS_TITLE = "Modell je Agent"
MODELS_AGENT_KEYS = "↑ ↓ Agent wählen · Enter: weiter · Esc schließt"
MODELS_MODEL_KEYS = "↑ ↓ Modell wählen · Enter übernimmt · Esc: zurück"
MODELS_LOADING = "Lese die installierten Modelle aus dem lokalen Ollama …"
MODELS_LOADING_KEYS = "Modelle werden gelesen … · Esc: zurück"
MODELS_LATER = "/model öffnet die Auswahl, wenn der laufende Schritt fertig ist (Esc bricht ihn ab)."
MODELS_AFTER_START = "/model öffnet die Auswahl, sobald der Start fertig ist."
MODELS_ERROR_KEYS = "Esc schließt"
MODELS_ERROR_HINT = "Übersicht ohne Ollama: /model übersicht"
MODELS_SAVING = "Wird gespeichert …"
MODELS_MORE = "… mehr im Verlauf"  # die Antwort passt nicht ganz auf die Seite
MODELS_CHANGED = "Das Profil wurde inzwischen geändert; die Liste zeigt jetzt den Stand der Datei. Bitte noch einmal wählen."
MODELS_SAVED = "Gespeichert."
# Eine Wahl, die nicht abging, weil die Sitzung inzwischen arbeitete (wie NOT_SENT bei einer Karte).
MODEL_NOT_SENT = "⧗ nicht gesendet: {text} (gerade lief ein Schritt; ↑ holt die Zeile zurück)"
MODELS_NOTE = (
    "Zur Wahl stehen die lokal installierten Ollama-Modelle, die Text schreiben. Ein Modell für „Standard“ gilt für "
    "alle Agenten. Ein Modell außerhalb des Rechners steht von Hand im Profil und braucht eine Freigabe. Übersicht "
    "mit Freigaben: /model übersicht"
)
MODELS_NONE = "Im lokalen Ollama ist kein Modell installiert, das Text schreibt. Laden etwa: ollama pull gpt-oss:20b"
# Wie ein Befehl in Hilfe und Palette heisst, wo die Oberflaeche ihn anders ausfuehrt als das Terminal.
UI_HELP = {
    "model": "Modell je Agent wählen (lokal installierte Ollama-Modelle; Standard gilt für alle); mit Agent und Modell direkt"
}
NOTICE_TITLE = "Mein Tag"
# Hinweis der Sitzung, der an einer Karte der Oberflaeche anders lautet: Esc tut je nach Fokus anderes.
SESSION_CTRL_C = "(Strg+C bricht ab)"
# Fragen der Sitzung, die an einer Karte kuerzer lauten: Ihre Tasten stehen dort an den Optionen.
CARD_QUESTIONS = {
    question.strip(): text
    for question, text in (
        (session.DRAFT_CARD.question, "Entwurf freigeben? Ein Änderungswunsch: einfach lostippen oder Tab."),
        (session.PLAN_CARD.question, "Plan absegnen? Eine Änderung: einfach lostippen oder Tab."),
        (session.CHOICE_PROMPT, "Was wird aus der Aufgabe?"),
        (asana_actions.EXECUTE_QUESTION, "In Asana ausführen? Das sehen andere."),
        (asana_actions.ATTACH_QUESTION, "Welche Dateien anhängen? Nummern wie 1,3 oder „alle“: einfach lostippen oder Tab."),
    )
}

OPTION_LABELS = {
    "uebernehmen": "Übernehmen",
    "spaeter": "Später",
    "verwerfen": "Verwerfen",
    "ablehnen": "Ablehnen",
    "ja": "Ja",
    "nein": "Nein",
    "erledigt": "Erledigt",
    "passt": "Passt",
    "keine": "Keine",
}
SLASH_WORDS = [f"/{command.name}" + (" " if command.hint else "") for command in session.COMMANDS]


# Stile fuer Content: "$text-muted" ist "auto 60%" und wirkt in Content-Spans nicht, nur in CSS.
MUTED = "$foreground-muted"
FAINT = "$foreground 40%"


class Mode(enum.Enum):
    """Wo die Oberflaeche gerade steht; danach richten sich Enter, Esc und die Platzhalter."""

    STARTING = "startet"  # vor der ersten Eingabe
    READY = "bereit"  # die Sitzung wartet auf eine Eingabe
    BUSY = "arbeitet"  # ein Befehl laeuft
    CARD = "karte"  # eine Karte wartet auf eine Antwort
    ENDED = "beendet"


# Ueber der Eingabe, auch wenn sie schon Text hat: was Enter gerade tut.
PROMPT_TITLES: dict[object, str] = {
    Mode.STARTING: "startet",
    Mode.BUSY: "arbeitet · Esc bricht ab · Enter reiht ein",
    Mode.CARD: "Karte offen · Tab oder Esc: zur Karte",
    "text": "eigener Text zur Karte · Enter schickt ab · Esc: zurück zur Karte",
    "text_at_card": "eigener Text zur Karte · Tab: weiter schreiben",  # die Karte hat den Fokus
}
PLACEHOLDERS = {
    Mode.STARTING: STARTING_PLACEHOLDER,
    Mode.READY: READY_PLACEHOLDER,
    Mode.BUSY: BUSY_PLACEHOLDER,
    Mode.CARD: CARD_PLACEHOLDER,
    Mode.ENDED: ENDED_PLACEHOLDER,
}


# --- Texte, nur aus Code


def plain(text: str, style: str = "") -> Content:
    """Text fuer den Schirm: ohne Steuerzeichen und nie als Markup gelesen; ``style`` gilt fuer alles."""
    cleaned = day.clean(text, keep_newlines=True)
    return Content.styled(cleaned, style) if style else Content(cleaned)


def notes_content(text: str, headings: Iterable[str] = ()) -> Content:
    """Text der Sitzung, woertlich; fett (ohne Sternchen) nur die Zeilen ``**Ueberschrift**`` zu ``headings``.

    ``headings`` kommen aus Code (session.Headed, agent.format_notes). Sternchen
    im Text des Modells, etwa ``**Agenda**:`` in einem Entwurf, bleiben stehen:
    Was freigegeben und kopiert wird, steht genau so da.
    """
    marked = {f"**{heading}**": heading for heading in headings}
    lines = []
    for line in day.clean(text, keep_newlines=True).split("\n"):
        heading = marked.get(line)
        lines.append(Content.styled(heading, "bold") if heading is not None else Content(line))
    return Content("\n").join(lines)


def day_content(text: str) -> Content:
    """Die Tagesansicht (``day.lines``) mit hervorgehobenem Kopf, Hinweisen und Abschnitten."""
    lines = day.clean(text, keep_newlines=True).split("\n")
    out = []
    for index, line in enumerate(lines):
        if index == 0:
            style = "bold $text-primary"
        elif line.startswith("! "):
            style = "$text-warning"
        elif index in (1, 2):
            style = MUTED
        elif line and not line.startswith(" ") and lines[index - 1] == "":
            style = "bold"
        else:
            style = ""
        out.append(Content.styled(line, style) if style else Content(line))
    return Content("\n").join(out)


def card_hint(text: str, *, at_card: bool, esc: str = ESC_ASIDE) -> str:
    """Ein Hinweis der Sitzung an einer Karte, in den Worten der Oberflaeche.

    Esc legt die Karte nur beiseite, wenn sie den Fokus hat; aus der Eingabe
    fuehrt es erst zur Karte zurueck.
    """
    return text.replace(SESSION_CTRL_C, f"(Esc: {esc})" if at_card else "(Esc: zurück zur Karte)")


def model_text(model: str, account: str) -> str:
    """Wo ein Modell laeuft: lokal, ueber ein Konto aus llm.ACCOUNTS oder (unbekannt) ausserhalb; nie geraten lokal."""
    name = model or "Modell"
    if not account:
        return f"{name} lokal"
    known = llm.ACCOUNTS.get(account)
    return f"{name} über {known.label}" if known is not None else f"{name} außerhalb"


def seconds_text(seconds: float) -> str:
    """1.4 -> "1,4 s"."""
    return f"{seconds:.1f} s".replace(".", ",")


def model_badge(profile: Profile, *, short: bool = False) -> tuple[str, bool]:
    """Grundzustand der Fusszeile: welches Modell gilt und ob etwas den Rechner verlaesst (ohne Netz).

    ``short``: die Form fuer eine schmale Fusszeile; Modell, Ort und ☁ bleiben.
    """
    base = llm.badge(profile)
    outside = [agent for agent in llm.AGENT_CLASSES if llm.is_remote(profile.model_for(agent))]
    if not outside:
        return f"● {base}", False
    if llm.is_remote(profile.model_for("default")):
        return (f"☁ {base}" if short else f"☁ {base} · Inhalte verlassen den Rechner"), True
    if short:
        return f"● {base} · ☁ {len(outside)} außerhalb", True
    noun = "Agent" if len(outside) == 1 else "Agenten"
    return f"● {base} · ☁ {len(outside)} {noun} außerhalb", True


def option_label(option: Option) -> str:
    return OPTION_LABELS.get(option.decision, option.decision.capitalize())


def option_keys(option: Option) -> str:
    """Die Tasten einer Option: "" heisst Enter, dazu jedes Wort aus einem Zeichen."""
    keys = ["Enter" if word == "" else word for word in option.words if len(word) <= 1]
    return "/".join(keys)


def command_help(command: session.Command) -> str:
    """Die Erklaerung eines Befehls in Hilfe und Palette, in den Worten der Oberflaeche."""
    return UI_HELP.get(command.name, command.help)


HELP_CLOSING = "An einer Karte zählt nur die Taste der Option. Was andere sehen (Asana), geschieht nur mit j."
HELP_CLOSE = "Esc, q oder ? schließt · ↑ ↓ Bild ↑ Bild ↓ blättern"
AT_CARD_SECTION = "An einer Karte"
USES_MODEL = " · fragt ein Modell"


def help_sections(at_card: bool = False) -> list[tuple[str, list[tuple[str, str]]]]:
    """Die Hilfe als Abschnitte mit (Taste oder Befehl, Erklaerung); die Befehle wie /hilfe der Sitzung.

    ``at_card``: an einer offenen Karte steht ihr Abschnitt oben, sonst unten.
    """
    commands = [
        (f"/{command.name}" + (f" {command.hint}" if command.hint else ""), command_help(command) + (USES_MODEL if command.uses_model else ""))
        for command in session.COMMANDS
    ]
    card = (
        AT_CARD_SECTION,
        [
            ("Taste der Option", "wählt vor (etwa n), erst Enter entscheidet; ⌫ löscht"),
            ("Enter allein", "nimmt die Vorgabe der Karte (hervorgehoben)"),
            ("← / →", "Wahl wechseln; „Ja“ in Asana nie, das nur mit j"),
            ("Tab", "eigener Text, wo die Karte ihn nimmt (oder einfach lostippen)"),
            ("Esc", "beiseitelegen, nichts wird entschieden; an einer Asana-Karte: nicht ausführen"),
        ],
    )
    sections = [
        (
            "Befehle",
            [
                ("Enter", "senden; auf leerer Zeile: nächste Aufgabe als Karte"),
                ("freier Text", "Frage zu den Unterlagen, nur lesend" + USES_MODEL),
                *commands,
            ],
        ),
        (
            "Tasten",
            [
                ("Esc", "Modellaufruf abbrechen · Eingabe leeren · bei offener Karte: zur Karte"),
                ("Strg+C", "wie Esc, solange nichts markiert ist (sonst kopiert es)"),
                ("↑ / ↓", "frühere Eingaben dieser Sitzung"),
                ("Tab", "Befehl vervollständigen; an einer Karte eigener Text"),
                ("Bild ↑ / Bild ↓", "im Verlauf blättern"),
                ("Strg+P", "Befehle suchen"),
                ("Strg+T", "Panel „Heute“ ein/aus"),
                ("?", "diese Hilfe"),
                ("Strg+D, /ende", "beenden (Strg+D auf leerer Zeile); Strg+Q schließt sofort"),
            ],
        ),
    ]
    return [card, *sections] if at_card else [*sections, card]


def help_lines(at_card: bool = False) -> list[str]:
    """Die Hilfe als reiner Text, Zeile fuer Zeile; der Satz zu Asana steht direkt beim Abschnitt der Karte."""
    lines: list[str] = []
    for title, rows in help_sections(at_card):
        if lines:
            lines.append("")
        lines.append(title)
        width = max(20, *(len(key) + 2 for key, _ in rows))
        lines += [f"  {key.ljust(width)}{text}" for key, text in rows]
        if title == AT_CARD_SECTION:
            lines.append(HELP_CLOSING)
    return [*lines, "", HELP_CLOSE]


# --- Schrittzeilen


RUNNING, CANCEL_ASKED, FINISHED, CANCELLED, FAILED = "laeuft", "abbruch_angefordert", "fertig", "abgebrochen", "fehler"

# Kurze deutsche Namen der Agenten fuer Schritt- und Fusszeile; der Schluessel (/model, Protokoll) bleibt.
STEP_NAMES = {
    "kalender": "Kalender",
    "asana": "Asana",
    "planner": "Planung",
    "rueckmeldung": "Rückmeldung",
    "status": "Status",
    "termin": "Termin",
    "nachricht": "Nachricht",
    "stories": "Stories",
    "scrum_master": "Scrum Master",
    "fragen": "Gespräch",
    "asana_aufgaben": "Asana-Abfrage",
    "asana_aktion": "Asana-Aktion",
    "asana_beschreibung": "Asana-Beschreibung",
    "datei": "Datei",
}


def step_name(agent: str) -> str:
    """Der Agent eines Laufs zum Lesen; unbekannt: sein Name aus llm.AGENT_CLASSES, sonst wie gemeldet."""
    if not agent:
        return "Modell"
    known = llm.AGENT_CLASSES.get(agent)
    return STEP_NAMES.get(agent) or (known.label if known is not None else agent)


@dataclass
class StepState:
    """Ein Modelllauf fuer die Anzeige; Laeufe kommen in der Sitzung nacheinander."""

    agent: str
    model: str
    account: str
    requests: int = 0
    tools: list[str] = field(default_factory=list)
    status: str = RUNNING
    seconds: float = 0.0
    error: str = ""
    started: bool = True  # False: abgebrochen, bevor das Modell gefragt wurde
    began: float = field(default_factory=time.monotonic)

    @property
    def outside(self) -> bool:
        return bool(self.account)


def step_text(state: StepState, elapsed: float) -> str:
    """Eine Zeile je Lauf, ohne Inhalte: Agent, Modell, Dauer, Anfragen, Werkzeugnamen."""
    name = step_name(state.agent)
    where = model_text(state.model, state.account)
    if state.status in (RUNNING, CANCEL_ASKED):
        parts = [f"◐ {name}", where, seconds_text(elapsed)]
        if state.requests >= 2:
            parts.append(f"Anfrage {state.requests}")
        if state.tools:
            parts.append(f"Werkzeug {state.tools[-1]}")
        if state.status == CANCEL_ASKED:
            parts.append(CANCEL_REQUESTED)
            if state.account == "claude-abo":
                parts.append(CLAUDE_WAITS)
        return " · ".join(parts)
    if state.status == FINISHED:
        parts = [f"● {name}", where, seconds_text(state.seconds)]
        if state.requests >= 2:
            parts.append(f"{state.requests} Anfragen")
        if state.tools:
            tools = list(dict.fromkeys(state.tools))
            parts.append(("Werkzeug: " if len(tools) == 1 else "Werkzeuge: ") + ", ".join(tools))
        return " · ".join(parts)
    if state.status == CANCELLED:
        if not state.started:
            return f"✕ {name} · abgebrochen, bevor das Modell gefragt wurde"
        return f"✕ {name} · abgebrochen nach {seconds_text(state.seconds)} · Antwort verworfen"
    return f"✕ {name} · Fehler nach {seconds_text(state.seconds)} ({state.error})"


class Entry(Static):
    """Ein Eintrag im Verlauf; ``transcript`` ist sein reiner Text."""

    def __init__(self, content: Content, *, classes: str = "") -> None:
        super().__init__(content, classes=classes, markup=False)

    @property
    def transcript(self) -> str:
        return str(self.content)


class StepLine(Entry):
    """Die Zeile eines Modelllaufs; tickt, solange er laeuft."""

    def __init__(self, state: StepState) -> None:
        self.state = state
        super().__init__(Content(step_text(state, 0.0)), classes="schritt")
        self.set_class(state.outside, "-cloud")

    def show(self) -> None:
        state = self.state
        self.update(Content(step_text(state, time.monotonic() - state.began)))
        for status in (RUNNING, CANCEL_ASKED, FINISHED, CANCELLED, FAILED):
            self.set_class(state.status == status, f"-{status}")

    @property
    def running(self) -> bool:
        return self.state.status in (RUNNING, CANCEL_ASKED)


class ProblemNote(Entry):
    """Ein Hinweis zu einem Fehler, als Kasten im Verlauf; die Sitzung geht weiter."""

    def __init__(self, text: str) -> None:
        super().__init__(plain(text.strip("\n")), classes="problem")
        self.border_title = "Problem"


# --- Karten


class OptionChip(Static):
    """Eine Option an einer Karte: Name und Tasten. Kein Knopf: ein Klick entscheidet nichts."""

    def __init__(self, option: Option) -> None:
        self.option = option
        super().__init__(self._content(False), classes="option", markup=False)

    def _content(self, chosen: bool) -> Content:
        keys = option_keys(self.option)
        return Content.assemble((option_label(self.option), "bold"), ("  " + keys if keys else "", "" if chosen else MUTED))

    def choose(self, chosen: bool) -> None:
        """Hervorgehoben (das waehlte Enter jetzt); die Tasten bleiben auf der Farbe lesbar."""
        if chosen != self.has_class("-gewaehlt"):
            self.set_class(chosen, "-gewaehlt")
            self.update(self._content(chosen))


class ApprovalCard(Widget, can_focus=True):
    """Eine Karte im Verlauf: Frage, Zeilen als reiner Text, Optionen mit ihren Tasten.

    Sie entscheidet nichts selbst und liest Tasten wie das Terminal eine Zeile:
    Was seit dem Fokus getippt wurde (``typed``), geht mit Enter an ``Card.read``
    (Freigabe) bzw. ``Card.pick`` (Wahl) aus session.py; Enter allein ist die
    leere Zeile, also die Vorgabe der Karte. Eine Taste waehlt so nur vor, erst
    Enter entscheidet, und ein ``j`` mitten in einem Satz fuehrt nichts aus.
    Getippter Text, der zu keiner Option passt, wird an einer Karte mit Freitext
    zum eigenen Text in der Eingabe (Textmodus). Tasten zaehlen erst, wenn die
    Karte ``guard`` Sekunden den Fokus hatte und seit der letzten zu fruehen
    Taste ``guard`` Sekunden vergangen sind (Tastenschutz).
    """

    KEYS = ("escape", "ctrl+c", "ctrl+d", "enter", "tab", "left", "right", "space", "backspace")

    def __init__(
        self,
        card: Card,
        reply: Future,
        *,
        kind: Literal["approve", "choose"],
        clock: Callable[[], float],
        guard: float,
    ) -> None:
        super().__init__(classes=f"karte -{kind}")
        self.card, self.reply, self.kind = card, reply, kind
        self.clock, self.guard = clock, guard
        self.armed_at = float("inf")  # erst mit dem Fokus scharf
        self.resolved = False
        self.result = ""  # "→ …" nach dem Entscheiden
        self.from_typing = False  # Fokus kam ueber Tab aus einer nicht leeren Eingabe
        self.typed = ""  # was seit dem Fokus getippt wurde, wie eine Zeile im Terminal
        self.border_title = "Freigabe" if kind == "approve" else "Auswahl"

    # Anzeige

    @property
    def question(self) -> str:
        question = self.card.question.strip()
        return CARD_QUESTIONS.get(question, question)

    @property
    def selected(self) -> Option | None:
        """Die Option, die Enter jetzt waehlte."""
        return self.card.pick(self.typed)

    @property
    def outward(self) -> bool:
        """Die Karte fuehrt nach „ja“ etwas aus, das andere sehen (Asana): Das zaehlt nur getippt."""
        return self.kind == "approve" and session.YES in self.card.options

    @property
    def esc_word(self) -> str:
        """Was Esc an dieser Karte tut: an einer Asana-Karte heisst beiseitelegen nicht ausfuehren."""
        return ESC_NOT_DONE if self.outward else ESC_ASIDE

    @property
    def focused_here(self) -> bool:
        """Die Karte hat den Fokus auf ihrem Schirm (auch wenn gerade Hilfe oder Palette darueber liegt)."""
        return self.is_attached and self.screen.focused is self

    def compose(self) -> ComposeResult:
        question = self.question
        if question:
            yield Static(plain(question), classes="frage", markup=False)
        if self.card.lines:
            yield Static(plain("\n".join(self.card.lines)), classes="zeilen", markup=False)
        with Horizontal(classes="optionen"):
            for option in self.card.options:
                yield OptionChip(option)
        yield Static(Content(""), classes="hinweis", markup=False)
        yield Static(Content(""), classes="fuss", markup=False)

    def on_mount(self) -> None:
        self._show_typed()
        self.show_footer()
        cast("MeinTagApp", self.app).card_mounted(self)

    def on_focus(self, event: events.Focus) -> None:
        self.armed_at = self.clock() + self.guard
        app = cast("MeinTagApp", self.app)
        app.card_focused(self)
        app.show_placeholder()
        self.show_footer()

    def on_blur(self, event: events.Blur) -> None:
        if self.resolved:
            return
        self.show_footer()
        cast("MeinTagApp", self.app).show_placeholder()

    @property
    def transcript(self) -> str:
        parts = [self.question, *self.card.lines]
        parts.append("  ".join(f"[{option_label(o)}  {option_keys(o)}]" for o in self.card.options))
        if self.result:
            parts.append(self.result)
        return "\n".join(part for part in parts if part)

    @property
    def hint_text(self) -> str:
        return str(self.query_one(".hinweis", Static).content)

    def show_hint(self, text: str, warning: bool = True) -> None:
        if self.resolved:
            return
        hint = self.query_one(".hinweis", Static)
        hint.update(plain(card_hint(text, at_card=self.focused_here, esc=self.esc_word)))
        hint.set_class(warning, "-warnung")
        hint.display = bool(text)

    def _show_selection(self) -> None:
        # Im Textmodus schickt Enter den eigenen Text: dann ist keine Option hervorgehoben.
        writing = cast("MeinTagApp", self.app).text_mode and self.app.focused is not self
        selected = None if writing else self.selected
        for chip in self.query(OptionChip):
            chip.choose(chip.option == selected)

    def _show_typed(self) -> None:
        self._show_selection()
        selected = self.selected
        if not self.typed:
            self.show_hint("", warning=False)
        elif selected is not None:
            self.show_hint(f"Getippt: {self.typed} · Enter: {option_label(selected)}", warning=False)
        elif self.kind == "approve" and not self.card.free_text:
            self.show_hint(f"Getippt: {self.typed} · wählt nichts; Enter oder Esc: nichts tun")
        else:
            self.show_hint(f"Getippt: {self.typed} · wählt nichts")

    def show_footer(self) -> None:
        if self.resolved:
            return
        app = cast("MeinTagApp", self.app)
        if app.focused is self:
            parts = ["Taste, dann Enter"]
            if self.kind == "approve" and self.card.free_text:
                parts.append("Tab: weiter am eigenen Text" if app.text_mode else "Tab: eigener Text")
            parts.append(f"Esc: {self.esc_word}")
            text = " · ".join(parts)
        elif app.text_mode:
            text = WRITING_FOOTER
        else:
            text = TO_CARD
        self.query_one(".fuss", Static).update(Content(text))
        self._show_selection()

    def _flash(self) -> None:
        self.add_class("-zu-frueh")
        self.set_timer(0.15, lambda: self.remove_class("-zu-frueh"))

    # Tasten

    def on_key(self, event: events.Key) -> None:
        if self.resolved:
            return
        key = event.key
        if key not in self.KEYS and not event.is_printable:
            return  # etwa Strg+P, Strg+T, Strg+Q, Bild ↑: zu den Bindungen der App
        event.stop()
        event.prevent_default()
        app = cast("MeinTagApp", self.app)
        if event.character == "?":
            app.action_help()  # nie Inhalt der Karte
            return
        now = self.clock()
        if now < self.armed_at:  # Tastenschutz: verworfen, die Sperre verlaengert sich
            self.armed_at = max(self.armed_at, now + self.guard)
            self._flash()
            return
        if key in ("escape", "ctrl+c", "ctrl+d"):
            self.set_aside()
        elif key == "tab":
            if self.kind == "approve" and self.card.free_text:
                typed, self.typed = self.typed, ""
                self._show_typed()
                app.card_write(self, typed)
            else:
                self.show_hint(NO_TEXT_HINT.format(esc=self.esc_word))
        elif key in ("left", "right"):
            self._move(-1 if key == "left" else 1)
        elif key == "backspace":
            self.typed = self.typed[:-1]
            self._show_typed()
        elif key == "enter":
            self._confirm()
        elif (key == "space" or (event.character or "").isspace()) and not self.typed:
            self.show_hint(SPACE_HINT)
        else:
            self._type(event.character or "")

    def _move(self, step: int) -> None:
        """← und →: die naechste Option vorwaehlen, als haette man ihre Taste getippt.

        „Ja“ an einer Karte, die nach aussen wirkt (``outward``), waehlen sie nie:
        Was andere sehen, geschieht nur nach einem getippten j.
        """
        options = [option for option in self.card.options if not (self.outward and option == session.YES)]
        if not options:
            self.show_hint(ARROWS_NOT_YES)
            return
        selected = self.selected
        index = options.index(selected) + step if selected in options else (0 if step > 0 else len(options) - 1)
        option = options[max(0, min(len(options) - 1, index))]
        self.typed = "" if "" in option.words else min(option.words, key=len)
        self._show_typed()

    def _type(self, character: str) -> None:
        typed = self.typed + character
        word = typed.strip().casefold()
        known = self.card.pick(typed) is not None or any(
            other.startswith(word) for option in self.card.options for other in option.words if other
        )
        if not known and self.kind == "approve" and self.card.free_text:
            if self.from_typing:  # Fokus kam aus einer angefangenen Zeile: eigener Text nur ueber Tab
                self.show_hint(TAB_FOR_TEXT)
                return
            self.typed = ""
            self._show_typed()
            cast("MeinTagApp", self.app).card_write(self, typed)
            return
        self.typed = typed
        self._show_typed()

    def _confirm(self) -> None:
        """Enter: das Getippte geht an die Karte wie eine Zeile im Terminal; nicht erkannt, faengt es neu an."""
        if not self.answer(self.typed):
            self.typed = ""
            self._show_selection()

    def answer(self, text: str) -> bool:
        """Eine getippte Zeile (auch aus dem Textmodus); True, wenn die Karte damit entschieden ist."""
        if self.resolved:
            return True
        if self.kind == "choose":
            option = self.card.pick(text)
            if option is None:
                self.show_hint(session.not_recognised(text))
                return False
            self.finish(option, f"→ {option_label(option)}", real=True)
            return True
        decision = self.card.read(text)
        if decision.retry:
            self.show_hint(decision.retry)
            return False
        if decision.option is not None:
            self.finish(decision, f"→ {option_label(decision.option)}", real=True)
        elif decision.text:
            self.finish(decision, f"→ eigener Text: „{decision.text}“", real=True)
        else:
            self.finish(decision, NOT_DONE, real=False)
        return True

    def set_aside(self) -> None:
        """Esc: die Antwort „Ende der Eingabe“ (Decision() bzw. None); was folgt, sagt die Sitzung."""
        shown = NOT_DONE_ESC if self.outward else SET_ASIDE
        self.finish(Decision() if self.kind == "approve" else None, shown, real=False)

    def finish(self, value: object, shown: str, *, real: bool) -> None:
        if self.resolved:
            return
        self.resolved = True
        self.can_focus = False
        self.result = shown
        self.add_class("-entschieden")
        self.set_class(shown in (SET_ASIDE, NOT_DONE, NOT_DONE_ESC), "-ohne")
        self.query_one(".optionen").display = False
        self.query_one(".hinweis", Static).display = False
        self.query_one(".fuss", Static).update(plain(shown))
        cast("MeinTagApp", self.app).card_decided(self, value, real=real)


# --- Verlauf


class History(VerticalScroll, can_focus=False):
    """Der Verlauf: Ausgaben, Schrittzeilen und Karten untereinander; bleibt unten, bis man hochblaettert."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._printed = ""

    def on_mount(self) -> None:
        self.anchor()

    @property
    def lines(self) -> list[str]:
        """Die Mitschrift als reiner Text, ein Eintrag je Element."""
        return [getattr(child, "transcript", "") for child in self.children]

    def add(self, widget: Widget, *, follow: bool = False) -> Widget:
        """Haengt einen Eintrag an; ``follow`` springt ans Ende, auch wenn hochgeblaettert war (eigene Eingabe, Karte)."""
        if not self.is_attached:  # die App schliesst schon; spaete Ausgaben gehen verloren
            return widget
        self.mount(widget)
        self._trim()
        if follow:
            self.anchor()
        return widget

    def add_text(self, text: str, kind: str = "text", *, follow: bool = False, headings: Iterable[str] = ()) -> Entry:
        content = notes_content(text, headings) if kind == "text" else plain(text)
        return cast(Entry, self.add(Entry(content, classes=kind), follow=follow))

    def add_problem(self, text: str) -> ProblemNote:
        return cast(ProblemNote, self.add(ProblemNote(text)))

    def restyle_last(self, text: str, content: Content) -> bool:
        """Gibt dem letzten Eintrag eine neue Darstellung, wenn er genau ``text`` zeigt."""
        for child in reversed(self.children):
            if isinstance(child, Entry) and child.has_class("text"):
                if child.transcript == text:
                    child.update(content)
                    child.add_class("tag")
                    return True
                return False
        return False

    def mark_subject(self) -> None:
        """Hebt den Text direkt vor einer Freigabe hervor (Entwurf, Plan, Aktion in Asana): darum geht es."""
        last = self.children[-1] if self.children else None
        if isinstance(last, Entry) and last.has_class("text") and not last.has_class("tag"):
            last.add_class("vorlage")

    def _trim(self) -> None:
        extra = len(self.children) - MAX_ENTRIES
        for child in list(self.children):
            if extra <= 0:
                break
            if isinstance(child, ApprovalCard) and not child.resolved:
                continue
            if isinstance(child, StepLine) and child.running:
                continue
            child.remove()
            extra -= 1

    def on_print(self, event: events.Print) -> None:
        """Ausgaben ueber print (Bibliotheken im Sitzungs-Thread): gedaempft und als reiner Text."""
        self._printed += event.text
        while "\n" in self._printed:
            line, self._printed = self._printed.split("\n", 1)
            if line.strip():
                self.add_text(line, "print")


# --- Panel „Heute“


LEVEL_STYLE = {OVERDUE: "$text-error", TODAY: "$text-warning"}


def _section(lines: Iterable[Content]) -> Content:
    return Content("\n").join(list(lines))


class TodayPanel(VerticalScroll, can_focus=False):
    """Das Panel rechts: Termine, was jetzt dran ist, Entwuerfe, Asana; alles reiner Text."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.view: day.DayView | None = None
        self.snapshot: DueSnapshot | None = None
        self.choice: bool | None = None  # None: nach Breite; sonst wie mit Strg+T gewaehlt

    def compose(self) -> ComposeResult:
        yield Static(Content("Heute"), id="kopf", markup=False)
        yield Static(Content(""), id="hinweise", markup=False)
        yield Static(Content("Termine"), id="termine-titel", classes="titel", markup=False)
        yield Static(Content(""), id="termine", classes="liste", markup=False)
        yield Static(Content("Jetzt dran"), id="dran-titel", classes="titel", markup=False)
        yield Static(Content(""), id="dran", classes="liste", markup=False)
        yield Static(Content("Entwürfe warten"), id="entwuerfe-titel", classes="titel", markup=False)
        yield Static(Content(""), id="entwuerfe", classes="liste", markup=False)
        yield Static(Content("Asana"), id="asana-titel", classes="titel", markup=False)
        yield Static(Content(""), id="asana", classes="liste", markup=False)
        yield Static(Content(""), id="fuss", markup=False)

    def on_mount(self) -> None:
        for name in ("hinweise", "entwuerfe-titel", "entwuerfe", "asana-titel", "asana"):
            self.query_one(f"#{name}").display = False
        self.query_one("#termine", Static).update(Content.styled("lädt …", MUTED))
        self.query_one("#dran", Static).update(Content.styled("lädt …", MUTED))

    @property
    def text(self) -> str:
        """Der sichtbare Inhalt als reiner Text (fuer Tests)."""
        return "\n".join(str(widget.content) for widget in self.query(Static) if widget.display)

    def _set(self, name: str, content: Content, show: bool = True) -> None:
        widget = self.query_one(f"#{name}", Static)
        widget.update(content)
        widget.display = show

    def show_view(self, view: day.DayView) -> None:
        self.view = view
        now = view.now
        self._set("kopf", Content.styled(f"Heute · {WEEKDAYS[now.weekday()]} {now:%d.%m.}", "bold"))
        hints = [plain(f"! {banner} (/plan)", "$text-warning") for banner in view.banners]
        if view.agenda_problem:
            hints.append(plain(view.agenda_problem, "$text-warning"))
        self._set("hinweise", _section(hints), bool(hints))
        title = "Termine (gespeicherter Stand)" if view.agenda_problem else "Termine"
        self._set("termine-titel", Content(title))
        self._set("termine", _section(self._meetings(view)))
        self._show_due(due_lines(view.due[: day.MAX_DUE]), len(view.due) - min(len(view.due), day.MAX_DUE))
        self._show_inbox(tuple(f"#{task.id} {task.title}" for task in view.inbox))
        self._show_asana(view)
        self._show_footer(now, self.snapshot.later if self.snapshot else 0)

    def show_due(self, snapshot: DueSnapshot) -> None:
        self.snapshot = snapshot
        self._show_due(snapshot.due, snapshot.more)
        self._show_inbox(snapshot.inbox)
        self._show_footer(snapshot.at, snapshot.later)

    def _meetings(self, view: day.DayView) -> list[Content]:
        if not view.agenda:
            return [Content.styled("keine", MUTED)]
        lines = []
        for meeting in view.agenda:
            when = "ganztägig" if meeting.all_day else f"{meeting.start:%H:%M}"
            label = f" · {meeting.label}" if meeting.label else ""
            past = not meeting.all_day and meeting.end <= view.now
            now = not meeting.all_day and meeting.start <= view.now < meeting.end
            if past:
                lines.append(plain(f"{when} {meeting.title}{label}", FAINT))
            else:
                lines.append(
                    Content.assemble(
                        (("▸ " if now else "") + when, "bold $text-accent" if now else MUTED),
                        " ",
                        plain(meeting.title),
                        (day.clean(label), MUTED),
                    )
                )
        return lines

    def _show_due(self, due: tuple[DueLine, ...], more: int) -> None:
        if not due:
            self._set("dran", Content.styled("nichts offen", MUTED))
            return
        lines: list[Content] = []
        level = None
        for line in due:
            if line.level != level:
                level = line.level
                lines.append(Content.styled(HEADINGS.get(level, level), LEVEL_STYLE.get(level, MUTED)))
            lines.append(Content.assemble((f" #{line.number} ", "bold"), plain(line.title)))
        if more:
            lines.append(Content.styled(f" … und {more} weitere (/aufgaben)", MUTED))
        self._set("dran", _section(lines))

    def _show_inbox(self, inbox: tuple[str, ...]) -> None:
        self._set("entwuerfe-titel", Content(f"Entwürfe warten ({len(inbox)})"), bool(inbox))
        self._set("entwuerfe", _section(plain(f" {line}") for line in inbox), bool(inbox))

    def _show_asana(self, view: day.DayView) -> None:
        section = view.asana
        if section is None:
            self._set("asana-titel", Content("Asana"))
            self._set("asana", Content.styled("kein Spiegel", MUTED))
            return
        self._set("asana-titel", Content("Asana"))
        lines = [plain(f"Spiegel {age_text(section.synced, view.now.astimezone())}", MUTED)]
        lines.append(
            Content.assemble(
                (f"überfällig {len(section.overdue)}", "$text-error" if section.overdue else MUTED),
                " · ",
                (f"heute {len(section.today)}", "$text-warning" if section.today else MUTED),
            )
        )
        for marker, style, tasks in (("!", "$text-error", section.overdue), ("·", "$text-warning", section.today)):
            for task in tasks[:3]:
                lines.append(Content.assemble((f" {marker} ", style), plain(task.name)))
        self._set("asana", _section(lines))

    def _show_footer(self, at: datetime, later: int) -> None:
        text = f"Stand {at:%H:%M}" + (f" · {later} später" if later else "")
        self._set("fuss", Content.styled(text, MUTED))


# --- Fusszeile


class StatusBar(Horizontal):
    """Die Fusszeile: Modell (Warnfarbe, wenn etwas den Rechner verlaesst), Stand der Daten, Offenes, „? Hilfe“.

    „? Hilfe“ steht fest rechts und wird nie gekuerzt. Das Modell steht in der
    langen Form da, wenn daneben Offenes und etwas vom Stand Platz haben, sonst
    in der kurzen; der Stand der Daten nimmt den Rest und weicht zuerst.
    """

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._model = ("", "")  # lange und kurze Form
        self._open = ""

    def compose(self) -> ComposeResult:
        yield Static(Content(""), id="modell", markup=False)
        yield Static(Content(""), id="stand", markup=False)
        yield Static(Content(""), id="offen", markup=False)
        yield Static(Content(HELP_KEY), id="hilfe-taste", markup=False)

    def show_model(self, text: str, cloud: bool, short: str = "") -> None:
        self._model = (text, short or text)
        self.query_one("#modell", Static).set_class(cloud, "-cloud")
        self._fit()

    def show_status(self, text: str) -> None:
        self.query_one("#stand", Static).update(plain(text))

    def show_open(self, text: str) -> None:
        self._open = text
        self._fit()

    def on_resize(self, event: events.Resize) -> None:
        self._fit()

    def _fit(self) -> None:
        long, short = self._model
        # Jedes Feld hat links und rechts eine Spalte Rand; der Stand behaelt mindestens diesen Rand.
        width = self.size.width - (len(HELP_KEY) + 2) - 2
        opened = Content(self._open)
        room = width - (opened.cell_length + 2) - STATUS_MIN_WIDTH
        model = long if Content(long).cell_length + 2 <= room else short
        self.query_one("#modell", Static).update(plain(model))
        # Offenes kuerzt sich mit …, statt am Rand abgeschnitten zu werden; das Modell bleibt ganz.
        room = max(1, width - (Content(model).cell_length + 2) - 2)
        if opened.cell_length > room:
            opened = Content(opened.plain[: room - 1] + "…")
        self.query_one("#offen", Static).update(opened)

    @property
    def text(self) -> str:
        return " │ ".join(str(widget.content) for widget in self.query(Static))


# --- Eingabe


class Prompt(Input):
    """Die Eingabe: eine Zeile, Verlauf mit ↑/↓ (nur im Speicher: er enthaelt Kundennamen), Tab vervollstaendigt."""

    BINDINGS = [
        Binding("up", "history_back", show=False),
        Binding("down", "history_forward", show=False),
        Binding("tab", "complete", show=False),
        Binding("ctrl+d", "end_or_delete", show=False),  # ersetzt nur ctrl+d aus "delete,ctrl+d"
    ]

    class EndWanted(Message):
        """Strg+D auf leerer Zeile."""

    def __init__(self) -> None:
        super().__init__(
            placeholder=STARTING_PLACEHOLDER,
            suggester=SuggestFromList(SLASH_WORDS, case_sensitive=False),
            select_on_focus=False,
            id="eingabe",
        )
        self.history: list[str] = []
        self._index: int | None = None
        self._draft = ""

    def remember(self, text: str) -> None:
        text = text.strip()
        if text and (not self.history or self.history[-1] != text):
            self.history.append(text)
            del self.history[:-HISTORY_SIZE]
        self._index = None

    def _show(self, text: str) -> None:
        self.value = text
        self.cursor_position = len(text)

    def action_history_back(self) -> None:
        if not self.history:
            return
        if self._index is None:
            self._draft = self.value
            self._index = len(self.history) - 1
        else:
            self._index = max(0, self._index - 1)
        self._show(self.history[self._index])

    def action_history_forward(self) -> None:
        if self._index is None:
            return
        self._index += 1
        if self._index >= len(self.history):
            self._index = None
            self._show(self._draft)
        else:
            self._show(self.history[self._index])

    def complete(self) -> bool:
        """Uebernimmt den Vorschlag fuer einen Befehl; True, wenn sich etwas geaendert hat."""
        if not self.value.startswith("/") or not self.cursor_at_end:
            return False
        before = self.value
        self.action_cursor_right()
        return self.value != before

    def action_complete(self) -> None:
        cast("MeinTagApp", self.app).prompt_tab()

    def action_end_or_delete(self) -> None:
        if not self.value:
            self.post_message(self.EndWanted())
        else:
            self.action_delete_right()

    def on_key(self, event: events.Key) -> None:
        if event.character == "?" and not self.value:
            event.prevent_default()
            event.stop()
            cast("MeinTagApp", self.app).action_help()


# --- Hilfe und Befehlspalette


class HelpScreen(ModalScreen[None]):
    """Die Hilfe ueber allem; Esc, q oder ? schliessen sie (das steht immer sichtbar im Rahmen).

    An einer offenen Karte (``at_card``) steht deren Abschnitt oben: Wer dort ?
    drueckt, sucht die Tasten der Karte.
    """

    BINDINGS = [Binding("escape,q,question_mark", "close", show=False)]

    def __init__(self, at_card: bool = False) -> None:
        super().__init__()
        self.at_card = at_card

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="hilfe") as box:
            box.border_subtitle = HELP_CLOSE
            yield Static(Content.styled("Hilfe · Mein Tag", "bold $text-primary"), markup=False)
            for title, rows in help_sections(self.at_card):
                yield Static(Content.styled(title, "bold"), classes="abschnitt", markup=False)
                with Grid(classes="tabelle"):
                    for key, text in rows:
                        yield Static(Content(key), classes="taste", markup=False)
                        yield Static(Content(text), markup=False)
                if title == AT_CARD_SECTION:
                    yield Static(Content(HELP_CLOSING), classes="schluss", markup=False)

    @property
    def text(self) -> str:
        return "\n".join(help_lines(self.at_card))

    def action_close(self) -> None:
        self.dismiss()


# --- Modell je Agent

MODELS_NARROW = 100  # darunter (Spalten) fehlt in der Agentenliste die Spalte mit dem Schluessel


def agent_prompt(row: model_choice.Assignment, narrow: bool = False) -> Content:
    """Eine Zeile der Agentenliste: kurzer Name, Schluessel (nicht bei ``narrow``), Modell, das gilt (☁ außerhalb), und woher."""
    name = "Standard" if row.agent == model_choice.DEFAULT else step_name(row.agent)
    model = ("☁ " if row.remote else "") + row.name
    return (
        Content(f"{name:<20}" + ("" if narrow else f"{row.agent:<20}"))
        + Content.styled(f"{model:<30} ", "$text-warning" if row.remote else "bold")
        + Content.styled(row.source, MUTED)
    )


class PickList(OptionList):
    """Eine Liste der Auswahl, die nach jeder Groessenaenderung die markierte Zeile zeigt.

    OptionList rollt nur beim Einblenden dorthin; wird die Liste kuerzer (kleineres
    Fenster, laengerer Kopf), laege die markierte Zeile sonst ausserhalb, und Enter
    waehlte etwas, das nicht zu sehen ist.
    """

    def on_resize(self, event: events.Resize) -> None:
        self.call_after_refresh(self.scroll_to_highlight)


def model_prompt(model: model_choice.Installed, width: int, current: bool) -> Content:
    """Eine Zeile der Modellliste: ● vor dem, das jetzt gilt, Name und was es ist."""
    return (
        Content("● " if current else "  ")
        + Content.styled(model.name.ljust(width), "bold" if current else "")
        + Content.styled(model.detail, MUTED)
    )


class ModelScreen(ModalScreen[None]):
    """Modell je Agent waehlen, als eigene Seite im ganzen Fenster: erst den Agenten, dann ein lokales Modell.

    Die Agenten kommen aus dem Profil (ohne Netz), die Modelle liest ``load`` im
    eigenen Thread aus dem lokalen Ollama; geladen wird dafuer keines. Enter in
    der Modellliste schickt die Zeile ``/model AGENT MODELL`` (oder ``standard``)
    ueber die App an die Sitzung, wie getippt; geschrieben wird erst dort. Die
    Seite bleibt offen: Ist die Sitzung fertig (``saved``), steht ihre Antwort
    unten, die Liste zeigt den neuen Stand, und der naechste Agent ist dran. Esc
    geht von den Modellen zurueck zu den Agenten und schliesst von dort.

    Vorgewaehlt ist immer, was jetzt gilt, sodass Enter allein nichts aendert:
    das installierte Modell des eigenen Eintrags (auch ``gemma4`` fuer
    ``gemma4:latest``), ohne eigenen Eintrag „Standard“, und ist der eigene
    Eintrag nicht lokal installiert oder laeuft er ausserhalb, eine Zeile
    „bleibt“. Waehrend die Sitzung schreibt, nimmt die Seite keine Wahl an, auch
    kein zweites Enter, das schon unterwegs war. Ein Modell fuer „Standard“ gilt
    fuer alle Agenten; welche eigenen Eintraege dabei entfallen, steht vorher oben.
    """

    BINDINGS = [Binding("escape", "back", show=False)]

    def __init__(self, profile: Profile, load: model_choice.Loader) -> None:
        super().__init__()
        self.profile, self.load = profile, load
        self.rows = model_choice.assignments(profile)
        self.installed: list[model_choice.Installed] | None = None  # was zur Wahl steht; None: noch nicht gelesen
        self.listed: list[model_choice.Installed] = []  # alles aus `ollama list`, auch Cloud und Embeddings
        self.ollama_problem = ""  # warum Ollama in der Liste fehlt; leer: es hat geantwortet
        self.problem = ""
        self.agent: str | None = None  # gewaehlter Agent; None = erster Schritt
        # Je Zeile der Modellliste: Modellname, model_choice.STANDARD oder None (bleibt, wie es ist).
        self.values: list[str | None] = []
        self.narrow: bool | None = None  # wie die Agentenliste gerade gezeichnet ist
        self.saving: str | None = None  # der Agent, dessen Wahl die Sitzung gerade schreibt
        self.status_full = MODELS_LOADING  # der ganze Stand; auf der Seite steht so viel, wie Platz hat
        self.closed = False

    def compose(self) -> ComposeResult:
        with Vertical(id="modellwahl") as box:
            box.border_title = MODELS_TITLE
            box.border_subtitle = MODELS_AGENT_KEYS
            yield Static(Content.styled(MODELS_NOTE, MUTED), id="modellwahl-kopf", markup=False)
            yield PickList(id="agenten")
            yield PickList(id="modelle")
            yield Static(Content(MODELS_LOADING), id="modellwahl-stand", markup=False)

    @property
    def agents(self) -> OptionList:
        return self.query_one("#agenten", OptionList)

    @property
    def models(self) -> OptionList:
        return self.query_one("#modelle", OptionList)

    @property
    def status_text(self) -> str:
        """Der ganze Stand unten, auch wenn auf der Seite nur sein Anfang Platz hat."""
        return self.status_full

    @property
    def text(self) -> str:
        """Was gerade zu sehen ist, als reiner Text (fuer Tests)."""
        shown = self.models if self.agent is not None else self.agents
        lines = [str(self.query_one("#modellwahl-kopf", Static).content)]
        lines += [str(shown.get_option_at_index(index).prompt) for index in range(shown.option_count)]
        return "\n".join([*lines, self.status_text])

    def on_mount(self) -> None:
        self.models.display = False
        self._draw_agents()
        self.agents.highlighted = 0
        self.agents.focus()
        self.run_worker(self.load, name="modelle", group="modelle", thread=True, exit_on_error=False)

    def on_resize(self, event: events.Resize) -> None:
        self._draw_agents()
        self._fit()

    def _draw_agents(self, force: bool = False) -> None:
        """Die Agentenliste, in schmalen Fenstern ohne die Spalte mit dem Schluessel."""
        narrow = self.app.size.width < MODELS_NARROW
        if narrow == self.narrow and not force:
            return
        self.narrow = narrow
        agents = self.agents
        highlighted = agents.highlighted
        agents.set_options(ListOption(agent_prompt(row, narrow), id=row.agent) for row in self.rows)
        agents.highlighted = highlighted if highlighted is not None else 0

    def _fit(self) -> None:
        """Verteilt die Hoehe der Seite: die Liste bekommt mindestens drei Zeilen (oder so viele, wie sie hat),
        der Stand unten den Rest bis zu seiner ganzen Laenge, der erklaerende Kopf nur, was dann noch bleibt.
        Passt der Stand nicht ganz, steht sein Anfang da und „… mehr im Verlauf“ (dort steht er ganz). Bei
        einem Fehler steht nur der Grund da.

        Die Hoehe von Kopf und Stand rechnet es aus ihrem Text und der Breite der
        Seite, statt sie abzulesen: Gleich nach einem neuen Text stuende dort noch
        die alte. Die markierte Zeile holt PickList nach jeder Groessenaenderung zurueck.
        """
        size = self.app.size
        box = self.query_one("#modellwahl")
        kopf = self.query_one("#modellwahl-kopf", Static)
        stand = self.query_one("#modellwahl-stand", Static)
        width = max(1, size.width - box.styles.gutter.width)
        inner = size.height - box.styles.gutter.height
        stand_margin = stand.styles.margin.top + stand.styles.margin.bottom
        lists = self.agents.styles.margin.top + self.agents.styles.margin.bottom
        shown = self.models if self.agent is not None and self.models.display else self.agents
        least = 0 if self.problem else min(3, max(1, shown.option_count)) + lists  # was die Liste mindestens braucht
        lines = plain(self.status_full).wrap(width) or [Content("")]
        room = max(1, inner - least - stand_margin)
        if len(lines) > room:
            lines = [*lines[: room - 1], Content.styled(MODELS_MORE, "italic")]
        stand.update(Content("\n").join(lines))
        if self.problem:  # nichts zu waehlen: Der Grund bekommt die ganze Seite
            kopf.display = self.agents.display = self.models.display = False
            return
        margin = kopf.styles.margin
        head = kopf.get_content_height(size, size, width) + margin.top + margin.bottom
        kopf.display = inner - len(lines) - stand_margin - least - head >= 0

    def on_worker_state_changed(self, event: Worker.StateChanged) -> None:
        if event.worker.group != "modelle":
            return
        event.stop()
        if event.state == WorkerState.SUCCESS:
            self.listed = list(event.worker.result or [])
            self.ollama_problem = getattr(event.worker.result, "ollama_problem", "")
            self.installed = model_choice.choosable(self.listed)
            if self.saving is None:
                count = len(self.installed)
                self._status(f"{count} {'Modell' if count == 1 else 'Modelle'} lokal installiert." if count else MODELS_NONE)
        elif event.state == WorkerState.ERROR and event.worker.error is not None:
            # Ohne Modelle gibt es nichts zu waehlen: Die Seite zeigt nur noch den Grund, Esc schliesst.
            self.problem = session.problem_text(event.worker.error)
            self.agent = None
            self.query_one("#modellwahl").border_subtitle = MODELS_ERROR_KEYS
            self._status(f"{self.problem}\n{MODELS_ERROR_HINT}", warning=True)
            return
        else:
            return
        if self.agent is not None:
            self._show_models()

    def _status(self, text: str, warning: bool = False, done: bool = False) -> None:
        self.status_full = text
        line = self.query_one("#modellwahl-stand", Static)
        line.set_class(warning, "-warnung")
        line.set_class(done and not warning, "-erledigt")
        self._fit()

    def _head(self, content: Content) -> None:
        self.query_one("#modellwahl-kopf", Static).update(content)
        self._fit()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if self.closed or self.saving is not None:
            return  # ein zweites Enter, das schon unterwegs war, oder die Sitzung schreibt noch
        if event.option_list is self.agents:
            self.agent = event.option.id
            self._show_models()
        elif self.agent is not None and 0 <= event.option_index < len(self.values):
            self._choose(self.agent, self.values[event.option_index])

    def _choose(self, agent: str, value: str | None) -> None:
        """Eine Wahl: an die Sitzung, oder bei „bleibt“ ohne sie zurueck zu den Agenten."""
        row = next(row for row in self.rows if row.agent == agent)
        if value is None:
            self._back_to_agents(agent)
            self._status(f"Unverändert: {agent} nutzt weiter {row.name}.", done=True)
            return
        line = f"/model {agent} {value}"
        app = cast("MeinTagApp", self.app)
        try:
            fresh = app.read_models()
        except ProfileError as exc:
            self._back_to_agents(agent)
            self._status(str(exc), warning=True)
            return
        if fresh != self.profile.models:
            # Die Datei hat sich geaendert, seit die Seite sie las: Was du gewaehlt hast, bezog sich auf einen alten Stand.
            self.profile = replace(self.profile, models=fresh)
            self.rows = model_choice.assignments(self.profile)
            self._draw_agents(force=True)
            self._back_to_agents(agent)
            self._status(MODELS_CHANGED, warning=True)
            return
        if app.pick_model(self, line):
            self.saving = agent
            self._back_to_agents(agent)  # gleich zurueck: Wohin du danach gehst, bleibt, wenn die Antwort kommt
            self._status(MODELS_SAVING)
        else:
            self._back_to_agents(agent)
            self._status(MODEL_NOT_SENT.format(text=line), warning=True)

    def saved(self, profile: Profile, said: list[tuple[str, bool]]) -> None:
        """Die Sitzung ist mit der Wahl fertig: der neue Stand, ihre Antwort unten, und zurueck zu den Agenten.

        Der Stand kommt aus der Datei, auch wenn die Sitzung nichts geschrieben hat
        (Ollama aus, Modell fehlt): Sonst zeigte die Seite wieder den Stand vom Start.
        """
        self.saving = None
        try:
            models = cast("MeinTagApp", self.app).read_models()
        except ProfileError:
            models = self.profile.models  # die Datei ist gerade nicht lesbar: der Stand, den die Seite schon zeigt
        self.profile = replace(profile, models=models)
        self.rows = model_choice.assignments(self.profile)
        self._draw_agents(force=True)  # dieselbe Reihenfolge: Die Markierung bleibt, wo du sie hingestellt hast
        text = "\n".join(text for text, _ in said if text.strip()) or MODELS_SAVED
        self._status(text, warning=any(problem for _, problem in said), done=True)

    def _close(self) -> None:
        if not self.closed:
            self.closed = True
            self.dismiss(None)

    def _show_models(self) -> None:
        """Zweiter Schritt: die Modelle fuer den gewaehlten Agenten; vorgewaehlt ist, was jetzt gilt."""
        agent = self.agent
        row = next(row for row in self.rows if row.agent == agent)
        if self.problem:
            return  # der Grund steht schon da
        if self.installed == []:
            self._back_to_agents()  # ohne Modelle bleibt es beim ersten Schritt; der Grund steht unten
            self._status(MODELS_NONE, warning=True)
            return
        where = " (außerhalb des Rechners; ein lokales braucht keine Freigabe)" if row.remote else ""
        head = Content.styled(f"{row.label} ({agent}) · gilt jetzt: {row.name}, {row.source}{where}", "bold")
        if agent == model_choice.DEFAULT:
            owners = [other.agent for other in self.rows if other.agent != model_choice.DEFAULT and other.own]
            if owners:
                head += Content.styled(f"\nGilt danach für alle Agenten; eigene Einträge entfallen: {', '.join(owners)}.", "$text-warning")
            else:
                head += Content.styled("\nGilt für alle Agenten.", MUTED)
        self._head(head)
        if self.installed is None:
            self._status(MODELS_LOADING)
            self.query_one("#modellwahl").border_subtitle = MODELS_LOADING_KEYS  # Esc geht jetzt zurueck
            return
        current = row.installed(self.installed) if row.own else None
        owners = [other.agent for other in self.rows if other.agent != model_choice.DEFAULT and other.own]
        if agent == model_choice.DEFAULT and owners:
            current = None  # was jetzt gilt, ist mehr als ein Modell: der Standard und die eigenen Eintraege
        standard = model_choice.standard_name(self.profile, agent)
        if agent == model_choice.DEFAULT:
            first = f"Aus dem Code: {standard} (kein Eintrag default)"
        else:
            first = f"Standard, kein eigener Eintrag: {standard}"
        options: list[ListOption] = []
        self.values = []
        if agent == model_choice.DEFAULT and owners:
            # Enter allein aendert nichts: Erst ein gewaehltes Modell gilt fuer alle.
            options.append(ListOption(Content.styled(
                f"● bleibt: {row.name} als Standard, eigene Einträge bleiben ({', '.join(owners)})", "italic"
            )))
            self.values.append(None)
        elif row.own and current is None:
            listed = model_choice.installed_for(row.spec, self.listed)
            if row.remote or (listed is not None and not listed.local):
                reason = "außerhalb des Rechners"
            elif listed is not None:
                reason = "schreibt keinen Text"
            elif row.spec.startswith(f"{llm.LLAMACPP}:"):
                reason = "der llama-server bietet es nicht an"
            elif self.ollama_problem:
                reason = "Ollama lässt sich nicht abfragen"
            else:
                reason = "nicht lokal installiert"
            options.append(ListOption(Content.styled(f"● bleibt: {row.name} ({row.source}, {reason})", "italic")))
            self.values.append(None)
        options.append(ListOption(Content.styled(("● " if not row.own and not self.values else "  ") + first, "italic")))
        self.values.append(model_choice.STANDARD)
        width = max(len(model.name) for model in self.installed) + 2
        options += [ListOption(model_prompt(model, width, model == current)) for model in self.installed]
        self.values += [model.name for model in self.installed]
        if current is not None:
            selected = self.values.index(current.name)
        else:
            selected = 0  # „bleibt“ oder, ohne eigenen Eintrag, „Standard“
        models = self.models
        models.set_options(options)
        self.agents.display = False
        models.display = True
        models.highlighted = selected
        models.focus()
        self.query_one("#modellwahl").border_subtitle = MODELS_MODEL_KEYS
        self._fit()

    def _back_to_agents(self, agent: str | None = None) -> None:
        """Zurueck zur Agentenliste; ``agent`` ist dort markiert (etwa der, der eben gewaehlt wurde)."""
        self.agent = None
        self.models.display = False
        agents = self.agents
        agents.display = True
        if agent is not None:
            agents.highlighted = next((index for index, row in enumerate(self.rows) if row.agent == agent), 0)
        agents.focus()
        self.query_one("#modellwahl").border_subtitle = MODELS_AGENT_KEYS
        self._head(Content.styled(MODELS_NOTE, MUTED))

    def action_back(self) -> None:
        if self.closed:
            return
        if self.agent is not None and not self.problem:
            self._back_to_agents()
        else:
            self._close()


def _highlight(matcher: Matcher, text: str) -> Content:
    """Der Treffer als reiner Text mit den gefundenen Zeichen hervorgehoben (nie Markup, auch nicht „[alle]“)."""
    content = Content(text)
    _, offsets = matcher.fuzzy_search.match(matcher.query, text)
    for offset in offsets:
        if not text[offset].isspace():
            content = content.stylize(matcher.match_style, offset, offset + 1)
    return content


class SessionCommands(Provider):
    """Die Befehle der Sitzung fuer die Palette (Strg+P), deutsch; ersetzt die englischen Systembefehle."""

    def entries(self) -> list[tuple[str, str, Callable[[], object]]]:
        app = cast("MeinTagApp", self.app)
        found: list[tuple[str, str, Callable[[], object]]] = []
        for command in session.COMMANDS:
            text = f"/{command.name}" + (f" {command.hint}" if command.hint else "")
            help = command_help(command) + (" · fragt ein Modell" if command.uses_model else "")
            found.append((text, help, partial(app.run_palette_command, command)))
        found.append((PANEL_ENTRY, "Strg+T", app.action_toggle_panel))
        found.append(("Hilfe", "?", app.action_help))
        found.append(("Beenden", "Strg+Q", app.action_quit))
        return found

    async def discover(self) -> Hits:
        for text, help, command in self.entries():
            yield DiscoveryHit(Content(text), command, text=text, help=escape(help))

    async def search(self, query: str) -> Hits:
        matcher = self.matcher(query)
        found = False
        for text, help, command in self.entries():
            score = matcher.match(text)
            if score > 0:
                found = True
                yield Hit(score, _highlight(matcher, text), command, text=text, help=escape(help))
        if not found:  # sonst zeigte Textual sein englisches „No matches found“
            yield Hit(0.01, Content(NO_MATCH), lambda: None, text=NO_MATCH)


# --- Die App


class MainScreen(Screen):
    """Der Hauptschirm. Liegt Hilfe oder Palette darueber, nimmt eine Karte keine Taste; zurueck gilt der Tastenschutz neu."""

    def on_screen_suspend(self) -> None:
        cast("MeinTagApp", self.app).main_screen_covered()

    def on_screen_resume(self) -> None:
        cast("MeinTagApp", self.app).main_screen_resumed()


class MeinTagApp(App[int]):
    """Die Vollbild-Oberflaeche „Mein Tag“; die Sitzung laeuft in ``host`` (eigener Thread)."""

    TITLE = "Mein Tag"
    COMMANDS = {SessionCommands}
    BINDINGS = [
        Binding("ctrl+c", "interrupt", show=False),  # ersetzt help_quit mit seinem englischen Hinweis
        Binding("escape", "escape", show=False),
        Binding("ctrl+t", "toggle_panel", show=False),
        Binding("pageup", "scroll_history(-1)", show=False),
        Binding("pagedown", "scroll_history(1)", show=False),
    ]
    CSS = """
    Screen {
        layout: vertical;
        background: $background;
    }
    #mitte {
        height: 1fr;
    }
    #verlauf {
        width: 1fr;
        padding: 0 1 1 2;
        scrollbar-size-vertical: 1;
    }
    #verlauf > Entry {
        width: 100%;
    }
    #verlauf > .echo {
        margin-top: 1;
        color: $text-primary;
        text-style: bold;
    }
    #verlauf > .note, #verlauf > .print, #verlauf > .queued {
        color: $text-muted;
    }
    #verlauf > .print {
        text-style: italic;
    }
    #verlauf > .tag {
        margin-bottom: 1;
    }
    #verlauf > .vorlage {
        border-left: outer $primary 70%;
        padding-left: 1;
        margin-top: 1;
    }
    #verlauf > .schritt {
        color: $text-muted;
    }
    #verlauf > .schritt.-fertig {
        color: $text-success;
    }
    #verlauf > .schritt.-abgebrochen {
        color: $text-warning;
    }
    #verlauf > .schritt.-fehler {
        color: $text-error;
    }
    #verlauf > .schritt.-cloud.-laeuft, #verlauf > .schritt.-cloud.-fertig {
        color: $text-warning;
    }
    #verlauf > .aufgabe {
        margin-top: 1;
        text-style: bold;
        color: $text-accent;
    }
    #verlauf > .problem {
        border: round $error;
        border-title-color: $text-error;
        border-title-style: bold;
        padding: 0 1;
        margin: 1 0;
    }
    ApprovalCard {
        height: auto;
        border: round $warning 50%;
        border-title-color: $text-warning;
        border-title-style: bold;
        padding: 0 1;
        margin: 1 0;
    }
    ApprovalCard:focus {
        border: round $warning;
        background: $warning-muted 20%;
    }
    ApprovalCard.-zu-frueh {
        border: round $error;
    }
    ApprovalCard.-entschieden {
        border: round $panel-lighten-2;
        border-title-color: $text-muted;
        background: transparent;
    }
    ApprovalCard .frage {
        text-style: bold;
    }
    ApprovalCard .zeilen {
        margin-top: 1;
    }
    ApprovalCard .optionen {
        height: auto;
        margin-top: 1;
    }
    ApprovalCard .option {
        width: auto;
        padding: 0 1;
        margin-right: 1;
        background: $boost;
    }
    ApprovalCard .option.-gewaehlt {
        background: $warning;
        color: $background;
    }
    ApprovalCard:focus .option.-gewaehlt {
        background: $warning;
    }
    ApprovalCard .hinweis {
        color: $text-muted;
        height: auto;
        display: none;
    }
    ApprovalCard .hinweis.-warnung {
        color: $text-warning;
    }
    ApprovalCard .fuss {
        color: $text-muted;
    }
    ApprovalCard.-entschieden .fuss {
        color: $text-success;
        text-style: bold;
    }
    ApprovalCard.-entschieden.-ohne .fuss {
        color: $text-muted;
    }
    #heute {
        width: PANEL_WIDTH;
        border-left: vkey $panel-lighten-1;
        padding: 0 1;
        background: $surface;
        scrollbar-size-vertical: 1;
    }
    #heute > Static {
        text-wrap: nowrap;
        text-overflow: ellipsis;
        width: 100%;
    }
    #heute > #kopf {
        color: $text-primary;
        margin-bottom: 1;
    }
    #heute > #hinweise {
        margin-bottom: 1;
    }
    #heute > .titel {
        text-style: bold;
    }
    #heute > .liste {
        margin-bottom: 1;
    }
    #eingabe {
        margin: 0 1;
        border: tall $border-blurred;
        border-title-color: $text-muted;
        border-title-align: right;
    }
    #eingabe:focus {
        border: tall $primary;
    }
    #eingabe.-arbeitet:focus {
        border: tall $secondary;
    }
    #eingabe.-textmodus {
        border: tall $warning;
    }
    #fusszeile {
        height: 1;
        background: $panel;
    }
    #fusszeile > Static {
        width: auto;
        padding: 0 1;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    #fusszeile > #modell {
        color: $text-success;
    }
    #fusszeile > #modell.-cloud {
        background: $warning-muted;
        color: $text-warning;
    }
    #fusszeile > #stand {
        width: 1fr;
        color: $text-muted;
    }
    #fusszeile > #offen {
        color: $text;
    }
    #fusszeile > #hilfe-taste {
        dock: right;
        color: $text;
    }
    HelpScreen {
        align: center middle;
    }
    #hilfe {
        width: 100;
        max-width: 100%;
        height: auto;
        max-height: 90%;
        border: round $primary;
        border-subtitle-color: $text-muted;
        border-subtitle-align: right;
        background: $surface;
        padding: 0 2;
        scrollbar-size-vertical: 1;
    }
    #hilfe > .abschnitt {
        margin-top: 1;
        color: $text-accent;
    }
    #hilfe > .tabelle {
        grid-size: 2;
        grid-columns: 25 1fr;
        grid-rows: auto;
        height: auto;
    }
    #hilfe .taste {
        color: $text-primary;
        padding-left: 2;
    }
    #hilfe > .schluss {
        margin-top: 1;
        color: $text-warning;
    }
    #modellwahl {
        width: 100%;
        height: 100%;
        border: round $primary;
        border-title-color: $text-primary;
        border-title-style: bold;
        border-subtitle-color: $text-muted;
        border-subtitle-align: right;
        background: $background;
        padding: 0 1;
    }
    #modellwahl > OptionList {
        height: 1fr;
        border: none;
        padding: 0;
        margin-top: 1;
        background: $background;
    }
    #modellwahl > #modellwahl-stand {
        margin-top: 1;
        color: $text-muted;
    }
    #modellwahl > #modellwahl-stand.-warnung {
        color: $text-warning;
    }
    #modellwahl > #modellwahl-stand.-erledigt {
        color: $text-success;
    }
    """.replace("PANEL_WIDTH", str(PANEL_WIDTH))

    def __init__(
        self,
        profile: Profile,
        run: Callable[[TextualChannel], int],
        *,
        status_source: Callable[[datetime], str] | None = None,
        now: Callable[[], datetime] = datetime.now,
        clock: Callable[[], float] = time.monotonic,
        key_guard: float = KEY_GUARD,
        status_seconds: float = STATUS_SECONDS,
        installed: model_choice.Loader = model_choice.available_models,
        profile_file: Path | None = None,
    ) -> None:
        super().__init__()
        self.profile = profile
        self.installed = installed  # die Modelle im lokalen Ollama fuer die Auswahl /model
        self.profile_file = profile_file  # dieselbe Datei, in die die Sitzung schreibt; None: profile.profile_path()
        self.picking_for: ModelScreen | None = None  # die Auswahl, deren Wahl die Sitzung gerade schreibt
        self.picked: list[tuple[str, bool]] = []  # was die Sitzung dazu sagt (Text, ist ein Problem)
        self.host = SessionHost(run, self.post_message)
        self.status_source = status_source or partial(freshness.read_status, db_path())
        self.now, self.clock, self.key_guard, self.status_seconds = now, clock, key_guard, status_seconds
        self.mode = Mode.STARTING
        self.hooks: runtime.RunHooks | None = None
        self.pending: Future | None = None  # offene Frage nach der naechsten Eingabe
        self.queued: str | None = None
        self.queued_entry: Entry | None = None
        self.card: ApprovalCard | None = None
        self.text_mode = False  # die Eingabe gehoert der Karte
        self.parked: str | None = None  # eigener Text, der waehrend einer Karte beiseite liegt
        self.step: StepLine | None = None
        self.cancel_asked = False  # Esc in diesem Befehl
        self.cancel_hit = False  # Esc kam waehrend eines Modelllaufs
        self.cancel_seen = False  # ein Lauf dieses Befehls endete mit „abgebrochen“
        self.last_key = float("-inf")
        self.covered = False  # Hilfe oder Palette liegt ueber dem Hauptschirm
        self.failure = ""
        self.hints: list[str] = []  # die letzten Hinweise (auch fuer Tests)
        self.inbox_count = 0
        self.later_count = 0
        self.badge = model_badge(profile)
        self.short_badge = model_badge(profile, short=True)[0]  # fuer eine schmale Fusszeile
        self._ticker: Timer | None = None

    # Aufbau

    def get_default_screen(self) -> Screen:
        return MainScreen(id="_default")

    def compose(self) -> ComposeResult:
        with Horizontal(id="mitte"):
            yield History(id="verlauf")
            yield TodayPanel(id="heute")
        yield Prompt()
        yield StatusBar(id="fusszeile")

    @property
    def history(self) -> History:
        return self.query_one(History)

    @property
    def panel(self) -> TodayPanel:
        return self.query_one(TodayPanel)

    @property
    def prompt(self) -> Prompt:
        return self.query_one(Prompt)

    @property
    def status_bar(self) -> StatusBar:
        return self.query_one(StatusBar)

    def on_mount(self) -> None:
        self.begin_capture_print(self.history, stdout=True, stderr=True)
        self._ticker = self.set_interval(TICK_SECONDS, self._tick, pause=True)
        self.set_interval(self.status_seconds, self.refresh_status)
        self._fit_panel(self.size.width)
        self.status_bar.show_model(*self.badge, short=self.short_badge)
        self.status_bar.show_status("Stand wird gelesen …")
        self._show_open()
        self.prompt.focus()
        self.refresh_status()
        self.host.start()

    def on_unmount(self) -> None:
        self.host.close()

    async def on_event(self, event: events.Event) -> None:
        if isinstance(event, events.Key):
            self.last_key = self.clock()  # wer gerade tippt, dem nimmt keine Karte den Fokus
        await super().on_event(event)

    def on_resize(self, event: events.Resize) -> None:
        self._fit_panel(event.size.width)

    def _fit_panel(self, width: int) -> None:
        panel = self.panel
        panel.display = panel.choice if panel.choice is not None else width >= PANEL_MIN_WIDTH

    # Hinweise und Anzeige

    def hint(self, text: str, severity: Literal["information", "warning", "error"] = "information") -> None:
        """Ein kurzer Hinweis unten rechts, als reiner Text."""
        self.hints.append(text)
        del self.hints[:-20]
        self.notify(day.clean(text), title=NOTICE_TITLE, severity=severity, markup=False)

    def _set_mode(self, mode: Mode) -> None:
        self.mode = mode
        prompt = self.prompt
        self.show_placeholder()
        prompt.set_class(mode in (Mode.BUSY, Mode.STARTING), "-arbeitet")
        prompt.set_class(self.text_mode, "-textmodus")
        self._show_open()
        self._show_running()

    def show_placeholder(self) -> None:
        """Der Platzhalter der Eingabe; bei offener Karte je nach Fokus, denn Esc tut dort anderes."""
        card = self.card
        if self.text_mode:
            text = TEXT_PLACEHOLDER
        elif self.mode is Mode.CARD and card is not None and card.focused_here:
            text = AT_CARD_PLACEHOLDER.format(esc=card.esc_word)
        else:
            text = PLACEHOLDERS[self.mode]
        self.prompt.placeholder = text
        self._show_prompt_title()

    def _show_prompt_title(self) -> None:
        """Ueber der Eingabe, sobald sie Text hat (leer sagt es der Platzhalter): was Enter gerade tut."""
        prompt = self.prompt
        if self.text_mode:
            at_card = self.card is not None and self.card.focused_here
            title = PROMPT_TITLES["text_at_card" if at_card else "text"]
        else:
            title = PROMPT_TITLES.get(self.mode)
        prompt.border_title = title if prompt.value else None

    def on_input_changed(self, message: Input.Changed) -> None:
        if message.input is self.prompt:
            self._show_prompt_title()

    def _show_open(self) -> None:
        parts = []
        if self.inbox_count:
            parts.append(f"{self.inbox_count} Entwurf wartet" if self.inbox_count == 1 else f"{self.inbox_count} Entwürfe warten")
        if self.later_count:
            parts.append(f"{self.later_count} später")
        if self.mode is Mode.CARD:
            parts.append("Karte offen")
        self.status_bar.show_open(" · ".join(parts))

    def _show_running(self) -> None:
        """Links in der Fusszeile: der laufende Lauf, sonst das Modell der Sitzung."""
        step = self.step
        if step is not None and step.running:
            state = step.state
            self.status_bar.show_model(f"◐ {step_name(state.agent)} · {model_text(state.model, state.account)}", state.outside)
        elif self.mode is Mode.BUSY:
            text = "◐ Abbruch angefordert …" if self.cancel_asked else "◐ arbeitet …"
            self.status_bar.show_model(text, self.badge[1])
        else:
            self.status_bar.show_model(*self.badge, short=self.short_badge)

    def _tick(self) -> None:
        if self.step is not None and self.step.running:
            self.step.show()
        elif self._ticker is not None:
            self._ticker.pause()

    def action_scroll_history(self, direction: int) -> None:
        if direction < 0:
            self.history.scroll_page_up()
        else:
            self.history.scroll_page_down()

    # Stand der Daten (eigener Thread, eigene nur lesende Verbindung)

    def refresh_status(self) -> None:
        self.run_worker(
            partial(self.status_source, self.now()),
            name="stand",
            group="stand",
            exclusive=True,
            thread=True,
            exit_on_error=False,
        )

    def on_worker_state_changed(self, event: Worker.StateChanged) -> None:
        if event.worker.group == "stand" and event.state == WorkerState.SUCCESS:
            self.status_bar.show_status(str(event.worker.result or ""))

    # Nachrichten der Sitzung

    def on_said(self, message: Said) -> None:
        if self.picking_for is not None:
            self.picked.append((message.text.rstrip(), False))
        text = message.text.rstrip()  # etwa der Entwurf mit "\n" am Ende: keine leere Zeile im Verlauf
        if not text.strip():
            return
        if text in (session.START_HINT, session.QUESTION_HINT) or text.startswith("→ "):
            kind = "note"
        elif text.startswith("\n#"):  # Kopf einer Karte: "\n" + status_agent.item_line
            kind, text = "aufgabe", text.lstrip("\n")
        else:
            kind = "text"
        self.history.add_text(text, kind, headings=message.headings)

    def on_problem_said(self, message: ProblemSaid) -> None:
        if self.picking_for is not None:
            self.picked.append((message.text, True))
        self.history.add_problem(message.text)

    def on_profile_changed(self, message: ProfileChanged) -> None:
        """Nach /model AGENT MODELL: das neue Profil fuer Fusszeile und die naechste Auswahl."""
        self.profile = message.profile
        self.badge = model_badge(self.profile)
        self.short_badge = model_badge(self.profile, short=True)[0]
        self._show_running()

    def on_view_ready(self, message: ViewReady) -> None:
        view = message.view
        self.panel.show_view(view)
        text = "\n".join(day.lines(view))
        self.history.restyle_last(day.clean(text, keep_newlines=True).rstrip(), day_content(text.rstrip()))
        self.inbox_count = len(view.inbox)
        self._show_open()

    def on_due_ready(self, message: DueReady) -> None:
        self.panel.show_due(message.snapshot)
        self.inbox_count = len(message.snapshot.inbox)
        self.later_count = message.snapshot.later
        self._show_open()

    def on_step_event(self, message: StepEvent) -> None:
        step = message.step
        current = self.step
        if step.kind == runtime.START or current is None or not current.running:
            if step.kind == runtime.START:
                state = StepState(step.agent, step.model, step.account)
            else:  # ohne START: abgebrochen, bevor das Modell gefragt wurde
                state = StepState(step.agent, step.model, step.account, status=CANCELLED, started=False)
            current = StepLine(state)
            self.step = current
            self.history.add(current)
            if step.kind == runtime.START and self._ticker is not None:
                self._ticker.resume()
        state = current.state
        if step.kind == runtime.REQUEST:
            state.requests = step.request
            state.model, state.account = step.model or state.model, step.account or state.account
            current.set_class(state.outside, "-cloud")
        elif step.kind == runtime.TOOL:
            state.tools.append(step.tool)
        elif step.kind == runtime.DONE:
            state.status, state.seconds = FINISHED, step.seconds
        elif step.kind == runtime.CANCELLED:
            state.status, state.seconds = CANCELLED, step.seconds
            self.cancel_seen = True
        elif step.kind == runtime.FAILED:
            state.status, state.seconds, state.error = FAILED, step.seconds, step.error
        elif step.kind == runtime.START and self.cancel_asked and self.hooks is not None and self.hooks.cancelled:
            state.status = CANCEL_ASKED
        current.show()
        self._show_running()

    def on_text_wanted(self, message: TextWanted) -> None:
        picker, self.picking_for = self.picking_for, None
        if picker is not None and picker in self.screen_stack:
            picker.saved(self.profile, self.picked)  # die Wahl ist verarbeitet: die Auswahl zeigt den neuen Stand
        self._end_of_command()
        self.pending = message.reply
        self.host.writing = False
        self._set_mode(Mode.READY)
        self.refresh_status()
        queued, self.queued = self.queued, None
        if queued is not None:
            entry, self.queued_entry = self.queued_entry, None
            if entry is not None:
                entry.update(plain(ECHO.format(text=queued)))
                entry.set_classes("echo")
            self._send(queued, echo=False)
            return
        if self.card is None and not self.text_mode and not self.picking:
            self.prompt.focus()

    def on_choice_wanted(self, message: ChoiceWanted) -> None:
        self._open_card(Card(message.prompt, message.options), message.reply, "choose")

    def on_approval_wanted(self, message: ApprovalWanted) -> None:
        self._open_card(message.card, message.reply, "approve")

    def on_session_ended(self, message: SessionEnded) -> None:
        self._end_of_command()
        self._set_mode(Mode.ENDED)
        self.exit(message.code, return_code=message.code)

    def on_session_failed(self, message: SessionFailed) -> None:
        self.failure = message.text
        self.history.add_problem(message.text)
        self._set_mode(Mode.ENDED)
        self.exit(1, return_code=1)

    # Befehle abschicken

    def new_hooks(self) -> runtime.RunHooks:
        """Frische Haken fuer einen Befehl (oder die Antwort an einer Karte); Schritte kommen als Nachricht."""
        channel = self.host.channel
        return runtime.RunHooks(on_event=lambda step: channel.post(StepEvent(step)))

    def _send(self, text: str, *, echo: bool = True) -> None:
        """Schickt eine Zeile an die wartende Sitzung (nur in READY)."""
        if self.pending is None:
            return
        hooks = self.new_hooks()
        self.hooks = hooks
        self.cancel_asked = self.cancel_hit = self.cancel_seen = False
        if echo:
            self.history.add_text(ECHO.format(text=text) if text.strip() else ECHO_ENTER, "echo", follow=True)
        self.prompt.remember(text)
        reply, self.pending = self.pending, None
        self._set_mode(Mode.BUSY)
        resolve(reply, (text, hooks))

    def _queue(self, text: str) -> None:
        """Eine Zeile waehrend der Arbeit: eingereiht (eine neuere ersetzt sie), nie an eine Karte."""
        self.queued = text
        self.prompt.remember(text)
        if self.queued_entry is not None:
            self.queued_entry.remove()
        self.queued_entry = self.history.add_text(QUEUED.format(text=text), "queued")

    def _drop_queued(self, template: str) -> None:
        if self.queued is None:
            return
        text, self.queued = self.queued, None
        if self.queued_entry is not None:
            self.queued_entry.update(plain(template.format(text=text)))
            self.queued_entry = None

    def on_input_submitted(self, message: Input.Submitted) -> None:
        """Enter in der Eingabe, je nach Stand: senden, einreihen oder (im Textmodus) an die Karte."""
        if message.input is not self.prompt:
            return
        message.stop()
        text = message.value
        if self.mode is Mode.CARD:
            if self.card is not None and self.text_mode:
                self.card.answer(text)  # entschieden: card_decided raeumt die Eingabe auf; sonst bleibt der Text
            else:
                self._card_first()  # der Text bleibt stehen; eine angefangene Frage wird nie zum Aenderungswunsch
            return
        if self.mode is Mode.ENDED:
            return
        self.prompt.value = ""
        if self.mode is Mode.READY and text.strip().casefold() in ("?", "/hilfe"):
            self.action_help()
        elif text.strip().casefold() in ("/model", "/modell"):
            self.prompt.remember(text)
            self.open_models()
        else:
            self._line(text)

    def _line(self, text: str) -> None:
        """Eine Zeile vom Nutzer: in READY gesendet, waehrend der Arbeit eingereiht."""
        if self.mode is Mode.READY:
            self._send(text)
        elif self.mode in (Mode.BUSY, Mode.STARTING) and text.strip():
            self._queue(text)  # Enter auf leerer Zeile im Voraus holt nie die naechste Karte
        elif self.mode is Mode.CARD:
            self._card_first()

    def on_prompt_end_wanted(self, message: Prompt.EndWanted) -> None:
        self._line("/ende")

    def _card_first(self) -> None:
        """Eine Eingabe, waehrend eine Karte offen ist; der Hinweis sagt, was Esc gerade tut."""
        card = self.card
        text = CARD_FIRST_AT_CARD.format(esc=card.esc_word) if card is not None and card.focused_here else CARD_FIRST
        if card is not None:
            card.show_hint(text)
        self.hint(text)

    def run_palette_command(self, command: session.Command) -> None:
        """Ein Befehl aus der Palette: wie getippt; mit Argument steht er in der Eingabe."""
        if self.mode is Mode.CARD:
            self._card_first()
            return
        if command.name == "hilfe":
            self.action_help()
            return
        if command.name == "model":
            self.open_models()
            return
        if command.hint:
            self.prompt.value = f"/{command.name} "
            self.prompt.cursor_position = len(self.prompt.value)
            self.prompt.focus()
            return
        self._line(f"/{command.name}")

    # Karten

    def _open_card(self, card: Card, reply: Future, kind: Literal["approve", "choose"]) -> None:
        self._note_cancel_without_model()
        self._drop_queued(NOT_SENT)  # eine eingereihte Zeile geht nie an eine Karte und nicht danach von selbst
        widget = ApprovalCard(card, reply, kind=kind, clock=self.clock, guard=self.key_guard)
        self.card = widget
        self._set_mode(Mode.CARD)
        if kind == "approve":
            self.history.mark_subject()
        self.history.add(widget, follow=True)

    def card_mounted(self, card: ApprovalCard) -> None:
        self._offer_card_focus()

    def _offer_card_focus(self) -> None:
        """Die neue Karte nimmt den Fokus nur, wenn die Eingabe leer ist, gerade niemand tippt und nichts darueber liegt."""
        card = self.card
        if card is None or card.resolved or self.focused is card or self.text_mode:
            return
        if len(self.screen_stack) > 1:
            return  # Hilfe oder Palette ist offen: erst danach (main_screen_resumed)
        if self.prompt.value:
            return  # wer schreibt, wechselt mit Tab oder Esc zur Karte
        if self.clock() - self.last_key < self.key_guard:
            self.set_timer(FOCUS_POLL, self._offer_card_focus)
            return
        card.focus()

    def main_screen_covered(self) -> None:
        """Hilfe oder Palette kommt nach vorn: Die Karte nimmt bis zur Rueckkehr keine Taste."""
        self.covered = True
        card = self.card
        if card is not None and not card.resolved:
            card.armed_at = float("inf")

    def main_screen_resumed(self) -> None:
        """Zurueck aus Hilfe oder Palette: Die Karte ist erst nach dem Tastenschutz wieder scharf.

        Sonst entschiede das erste Enter nach dem Schliessen eine Karte, die
        unter der Hilfe kam und nie zu sehen war.
        """
        if not self.covered:
            return  # der erste Auftritt des Hauptschirms beim Start
        self.covered = False
        card = self.card
        if card is None or card.resolved:
            return
        if self.focused is card:
            card.armed_at = self.clock() + self.key_guard
        else:
            self._offer_card_focus()

    def focus_card(self) -> None:
        card = self.card
        if card is not None and not card.resolved:
            card.focus()

    def card_focused(self, card: ApprovalCard) -> None:
        """Bekommt die Karte den Fokus, legt eigener Text in der Eingabe beiseite; nach der Karte steht er wieder da.

        Kam der Fokus aus einer angefangenen Zeile (Tab, Esc oder Klick), oeffnet ein
        Buchstabe an der Karte keinen eigenen Text: Der Rest der Zeile soll nie zum
        Aenderungswunsch werden.
        """
        if card is not self.card or self.text_mode:
            return
        value = self.prompt.value
        if value:
            card.from_typing = True
            self.parked = value if self.parked is None else self.parked + " " + value
            self.prompt.value = ""

    def card_write(self, card: ApprovalCard, character: str) -> None:
        """Textmodus: Die Eingabe gehoert der Karte, vorbelegt mit dem getippten Zeichen."""
        if card is not self.card or card.resolved:
            return
        prompt = self.prompt
        if not self.text_mode:
            self.text_mode = True
            if prompt.value and self.parked is None:
                self.parked, prompt.value = prompt.value, ""
        prompt.value += character
        prompt.cursor_position = len(prompt.value)
        self._set_mode(Mode.CARD)
        prompt.focus()
        card.show_footer()

    def card_decided(self, card: ApprovalCard, value: object, *, real: bool) -> None:
        """Die Karte ist entschieden: Antwort an die Sitzung, mit frischen Haken bei einer echten Wahl."""
        if card is not self.card:
            return
        hooks = self.new_hooks() if real else None
        if hooks is not None:
            self.hooks = hooks
            self.cancel_asked = self.cancel_hit = self.cancel_seen = False
        if card.outward and isinstance(value, Decision) and value.option == session.YES:
            self.host.writing = True  # Asana wird geschrieben: beim Beenden ohne Frist abwarten
        self.card = None
        self.text_mode = False
        prompt = self.prompt
        prompt.value = self.parked or ""
        prompt.cursor_position = len(prompt.value)
        self.parked = None
        self._set_mode(Mode.BUSY)
        prompt.focus()
        resolve(card.reply, (value, hooks))

    def prompt_tab(self) -> None:
        """Tab in der Eingabe: Befehl vervollstaendigen; an einer offenen Karte sonst zur Karte."""
        prompt = self.prompt
        if prompt.complete():
            return
        if self.mode is Mode.CARD and not self.text_mode:
            self.focus_card()

    # Esc, Strg+C, Beenden

    def action_escape(self) -> None:
        if self.mode is Mode.STARTING:
            self.hint(STARTING_HINT)
        elif self.mode is Mode.READY:
            self.prompt.value = ""
        elif self.mode is Mode.BUSY:
            self._cancel()
        elif self.mode is Mode.CARD:
            self.focus_card()

    def action_interrupt(self) -> None:
        if self.mode is Mode.READY:
            if self.prompt.value:
                self.prompt.value = ""
            else:
                self.hint(QUIT_HINT)
        else:
            self.action_escape()

    def _cancel(self) -> None:
        hooks = self.hooks
        if hooks is None:
            return
        reached = hooks.cancel()
        self.cancel_asked = True
        step = self.step
        if step is not None and step.running:
            self.cancel_hit = True
            step.state.status = CANCEL_ASKED
            step.show()
        if not reached:
            self.history.add_text(CANCEL_NOT_REACHED, "note")
        if self.queued is not None:
            text = self.queued
            self._drop_queued(RETURNED if not self.prompt.value else NOT_SENT)
            if not self.prompt.value:
                self.prompt.value = text
                self.prompt.cursor_position = len(text)
        self._show_running()

    def _note_cancel_without_model(self) -> None:
        """Nach Esc ohne abgebrochenen Lauf: sagen, warum nichts abgebrochen wurde (einmal je Befehl)."""
        if self.cancel_asked and not self.cancel_seen:
            self.history.add_text(CANCEL_TOO_LATE if self.cancel_hit else NO_MODEL_TO_CANCEL, "note")
            self.cancel_seen = True

    def _end_of_command(self) -> None:
        self._note_cancel_without_model()
        if self.step is not None and self.step.running:  # sollte nicht vorkommen: Laeufe melden ihr Ende
            self.step.show()

    async def action_quit(self) -> None:
        self.host.close()
        if self.hooks is not None:
            self.hooks.cancel()
        self.exit(0)

    def action_toggle_panel(self) -> None:
        panel = self.panel
        panel.choice = not panel.display
        panel.display = panel.choice

    def action_help(self) -> None:
        if not isinstance(self.screen, HelpScreen):
            self.main_screen_covered()  # sofort, nicht erst mit der Nachricht an den Schirm
            self.push_screen(HelpScreen(at_card=self.mode is Mode.CARD))

    def open_models(self) -> None:
        """Die Auswahl „Modell je Agent“, nur wenn die Sitzung auf eine Eingabe wartet; die Wahl geht als Zeile an sie."""
        if self.mode is Mode.CARD:
            self._card_first()
            return
        if self.mode in (Mode.BUSY, Mode.STARTING):
            # Nur in Ruhe: Eine Wahl waehrend der Arbeit muesste warten, und eine zweite ersetzte sie still.
            self.hint(MODELS_LATER if self.mode is Mode.BUSY else MODELS_AFTER_START)
            return
        if self.mode is Mode.ENDED or self.picking:
            return
        try:
            # Die Seite zeigt die Datei, wie sie jetzt ist (auch was seit dem Start von Hand dazukam): Danach handelt die Sitzung.
            models = self.read_models()
        except ProfileError as exc:
            self.hint(str(exc), "warning")
            return
        self.main_screen_covered()
        self.push_screen(ModelScreen(replace(self.profile, models=models), self.installed))

    def read_models(self) -> dict[str, str]:
        """Die Eintraege unter [models], wie sie jetzt in der Profildatei stehen."""
        return model_choice.read_models(self.profile_file)

    @property
    def picking(self) -> bool:
        """Ob die Auswahl offen ist, auch unter Hilfe oder Palette."""
        return any(isinstance(screen, ModelScreen) for screen in self.screen_stack)

    def pick_model(self, picker: ModelScreen, line: str) -> bool:
        """Eine Wahl aus der offenen Auswahl: geht wie getippt an die Sitzung; True, wenn sie abging.

        Was die Sitzung dazu sagt, sammelt die App, und wenn die Sitzung wieder auf
        eine Eingabe wartet, bekommt die Auswahl es mit dem neuen Profil (``saved``).
        Wartet die Sitzung nicht (sie arbeitet, oder eine Karte ist offen), geht die
        Wahl nicht ab und wird auch nicht eingereiht: Eine eingereihte Zeile
        ersetzte sie sonst still. Der Verlauf sagt es, und ↑ holt die Zeile zurueck.
        """
        if self.mode is Mode.READY and self.pending is not None and self.picking_for is None:
            self.picking_for, self.picked = picker, []
            self._send(line)
            return True
        self.prompt.remember(line)
        self.history.add_text((NOT_SENT if self.mode is Mode.CARD else MODEL_NOT_SENT).format(text=line), "queued")
        return False

    def action_command_palette(self) -> None:
        if self.picking:
            return  # ueber der Auswahl keine Befehle: Sie liefen los, waehrend die Wahl noch offen ist
        if self.use_command_palette and not CommandPalette.is_open(self):
            self.main_screen_covered()
            self.push_screen(CommandPalette(placeholder=PALETTE_PLACEHOLDER, id="--command-palette"))


def main(argv: list[str], *, profile: Profile | None = None, now: Callable[[], datetime] = datetime.now, **options) -> int:
    """Mein Tag im Vollbild. ``options`` gehen an ``Session`` (in Tests: Modelle, Kalender, Asana)."""
    if len(argv) > 1:
        print(session.__doc__, file=sys.stderr)
        return 2
    profile = profile or load_profile()  # ein Fehler im Profil kommt so vor dem Vollbild
    app = MeinTagApp(profile, live_run(profile, now, **options), now=now)
    try:
        app.run()
    finally:
        app.host.close()  # unabhaengig von on_unmount: Jede offene Frage endet
    host = app.host
    if not host.join(0.5):
        if host.writing:
            print(WRITING_WAIT, file=sys.stderr)
            host.join(None)
        else:
            print(JOIN_WAIT, file=sys.stderr)
            if not host.join(JOIN_SECONDS):
                print(JOIN_GAVE_UP, file=sys.stderr)
    if app.failure:
        print(app.failure, file=sys.stderr)
    return app.return_code or 0
