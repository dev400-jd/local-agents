"""Modellschicht: welches Sprachmodell ein Agent bekommt, lokal oder ausserhalb des Rechners.

Lokal ist der Standard. Den Weg entscheidet der Eintrag unter ``[models]`` im
Profil, nach festen Regeln in dieser Reihenfolge (``choose``):

1. Leer: das Standardmodell (``LOCAL_AGENTS_MODEL``, sonst gpt-oss:20b).
2. ``ollama:NAME``: ein Ollama-Modell, auch wenn NAME selbst einen Doppelpunkt
   hat (``ollama:mistral:7b``).
3. ``VORSILBE:NAME`` mit einer Vorsilbe aus ``ACCOUNTS`` (etwa ``openai:``): das
   Modell eines Anbieters, ausserhalb des Rechners.
4. Eine andere Vorsilbe, die Pydantic AI als Anbieter kennt (``mistral:``,
   ``anthropic:``, ...): abgelehnt. Ollama-Namen haben selbst einen
   Doppelpunkt (``gpt-oss:20b``), ``mistral:7b`` koennte beides sein.
5. Alles andere ist ein Ollama-Name. Er laeuft ausserhalb des Rechners, wenn
   ``OLLAMA_BASE_URL`` auf einen anderen Rechner zeigt (Konto ``ollama-fern``)
   oder der Name "-cloud" enthaelt (Ollama Cloud, Konto ``ollama-cloud``).
"""

import hashlib
import ipaddress
import json
import os
import sys
import urllib.parse
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

from local_agents import agent as defaults
from local_agents import keychain
from local_agents.agent import ollama_model
from local_agents.errors import ACCOUNT_ATTR
from local_agents.profile import Profile, ProfileError
from local_agents.store import db_path

LOCAL = "ollama"  # Konto des lokalen Ollama
OPENAI_URL = "https://api.openai.com/v1"
# Vorsilben, die Pydantic AI als Anbieter kennt (providers.infer_provider_class).
# Ein Test haelt die Liste mit der installierten Fassung abgeglichen.
FOREIGN_PREFIXES = frozenset({
    "openai", "openai-chat", "openai-responses", "openai-decisions", "openai-codex", "openai-chatgpt",
    "deepseek", "openrouter", "vercel", "azure", "azure-responses", "google", "google-decisions",
    "google-cloud", "bedrock", "bedrock-mantle", "groq", "anthropic", "mistral", "cerebras", "cohere",
    "system-one", "crusoe", "elevenlabs", "xai", "moonshotai", "meta", "fireworks", "together", "heroku",
    "huggingface", "ollama", "github", "github-copilot", "litellm", "vllm", "nebius", "ovhcloud", "alibaba",
    "sambanova", "sentence-transformers", "snowflake", "typesafe", "voyageai", "zai",
})
# Vorsilben fuer spaetere Stufen; bis dahin abgelehnt statt als Ollama-Name gelesen.
PLANNED = {"claude-abo": "das Claude-Abo über die claude-CLI", "chatgpt-abo": "das ChatGPT-Abo (Sign in with ChatGPT)"}


class LlmError(ProfileError):
    """Das Modell eines Agenten laesst sich nicht bauen; der Text nennt Grund und Abhilfe."""


class LlmSetupError(LlmError):
    """Der Eintrag unter [models] ist unklar, oder Schluessel bzw. Anmeldung fehlen."""


class CloudNotAllowed(LlmError):
    """Ein Modell ausserhalb des Rechners ist fuer diesen Agenten nicht freigegeben."""


@dataclass(frozen=True)
class Note:
    """Was ein Anbieter laut eigener Angabe mit den Daten macht, mit Quelle und Stand."""

    text: str
    source: str
    date: str


@dataclass(frozen=True)
class Account:
    """Ein Weg zu einem Modell ausserhalb des Rechners: ein Eintrag je Konto.

    Ein spaeterer Weg (etwa ein Abo) kommt als weiterer Eintrag dazu.
    """

    id: str  # Schluessel der Freigabe und im Protokoll, etwa "openai"
    label: str  # Anzeigename, etwa "OpenAI"
    prefix: str  # Vorsilbe unter [models]; leer = am Namen oder Host erkannt
    build: Callable[[str, str], Model]  # (Modellname, Schluessel) -> Modell; baut noch keine Verbindung auf
    note: Note
    key_env: str = ""  # Umgebungsvariable des Schluessels; leer = kein Schluessel noetig
    key_service: str = ""  # Eintrag im Schluesselbund
    login: str = ""  # Anmeldung ohne Schluessel, fuer Uebersicht und Fehlertext
    # openai_reasoning_effort als anbieterneutrales "thinking" senden; Ollama-Wege
    # behalten den Schluessel, den gpt-oss versteht.
    neutral_effort: bool = True


def _openai(name: str, key: str) -> Model:
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider

    # Schluessel und Adresse ausdruecklich: Das SDK soll nicht still auf OPENAI_API_KEY
    # oder OPENAI_BASE_URL aus der Umgebung zurueckgreifen.
    return OpenAIResponsesModel(name, provider=OpenAIProvider(base_url=OPENAI_URL, api_key=key))


def _ollama(name: str, key: str) -> Model:
    return ollama_model(name)


ACCOUNTS: dict[str, Account] = {
    account.id: account
    for account in (
        Account(
            "openai",
            "OpenAI",
            "openai",
            _openai,
            Note(
                "API mit eigenem Schlüssel: OpenAI nutzt die Daten nach eigener Angabe nicht zum Training "
                "(Voreinstellung) und bewahrt sie zur Missbrauchskontrolle bis zu 30 Tage auf; ohne Aufbewahrung "
                "nur nach Genehmigung. Datenstandort Europa nur für Projekte, die der Vertrieb dafür freischaltet, "
                "sonst nicht festgelegt.",
                "https://developers.openai.com/api/docs/guides/your-data, "
                "https://developers.openai.com/api/docs/guides/data-residency",
                "2026-11-28",
            ),
            key_env="OPENAI_API_KEY",
            key_service="local-agents-openai",
        ),
        Account(
            "ollama-cloud",
            "Ollama Cloud",
            "",
            _ollama,
            Note(
                "Über das eigene Ollama-Konto (ollama signin), der lokale Ollama leitet weiter. Laut Ollama keine "
                "Aufbewahrung (Zero Data Retention) und kein Training. Wo die Server stehen, ist nicht angegeben.",
                "https://docs.ollama.com/cloud/faq",
                "2026-11-28",
            ),
            login="ollama signin",
            neutral_effort=False,
        ),
        Account(
            "ollama-fern",
            "Ollama auf einem anderen Rechner",
            "",
            _ollama,
            Note(
                "OLLAMA_BASE_URL zeigt auf einen anderen Rechner. Was dort gespeichert oder weitergegeben wird, "
                "bestimmt sein Betreiber; dieses Projekt prüft es nicht.",
                "eigene Einstellung OLLAMA_BASE_URL",
                "2026-11-28",
            ),
            neutral_effort=False,
        ),
    )
}
PREFIXES = {account.prefix: account for account in ACCOUNTS.values() if account.prefix}


@dataclass(frozen=True)
class Choice:
    """Wohin die Anfragen eines Agenten gehen."""

    spec: str  # der Eintrag aus [models]; leer = Standardmodell
    account: str  # LOCAL oder ein Schluessel aus ACCOUNTS
    name: str  # Modellname beim Anbieter bzw. in Ollama
    remote: bool  # True: die Inhalte verlassen den Rechner
    where: str  # "lokal", der Anbieter oder der fremde Rechner

    @property
    def label(self) -> str:
        return "Ollama (lokal)" if self.account == LOCAL else ACCOUNTS[self.account].label


def is_loopback(host: str) -> bool:
    """Ob der Host der eigene Rechner ist (localhost, 127.x.x.x, ::1)."""
    if host.casefold().rstrip(".") == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _ollama_choice(spec: str, name: str, base_url: str) -> Choice:
    host = urllib.parse.urlparse(base_url).hostname or ""
    if not is_loopback(host):
        return Choice(spec, "ollama-fern", name, True, host or base_url)
    if "-cloud" in name:  # auch abgeleitete Namen wie gpt-oss:120b-cloud-ctx16k
        return Choice(spec, "ollama-cloud", name, True, "Ollama Cloud")
    return Choice(spec, LOCAL, name, False, "lokal")


def choose(spec: str, base_url: str = "") -> Choice:
    """Loest einen Eintrag aus [models] auf, nach den Regeln oben; ohne Netz und ohne Profil.

    ``base_url`` ist die Adresse von Ollama (Standard: ``OLLAMA_BASE_URL``).
    """
    base_url = base_url or defaults.OLLAMA_BASE_URL
    name = spec.strip() or defaults.MODEL_NAME
    prefix, colon, rest = name.partition(":")
    if colon and not rest.strip():
        raise LlmSetupError(f"Nach „{prefix}:“ fehlt der Modellname (unter [models] im Profil).")
    if colon and prefix == "ollama":
        return _ollama_choice(spec, rest, base_url)
    if colon and prefix in PREFIXES:
        account = PREFIXES[prefix]
        return Choice(spec, account.id, rest, True, account.label)
    if colon and prefix in PLANNED:
        raise LlmSetupError(f"„{prefix}:“ ist {PLANNED[prefix]}; dieser Weg kommt in einer späteren Stufe.")
    if colon and (prefix in FOREIGN_PREFIXES or prefix.startswith("gateway/")):
        known = ", ".join(f"{p}:" for p in sorted(PREFIXES))
        raise LlmSetupError(
            f"„{name}“ ist mehrdeutig: ein Ollama-Modell oder der Anbieter „{prefix}“, "
            f"den dieses Projekt nicht anbindet (angebunden: {known}). "
            f"Ist das Ollama-Modell gemeint, unter [models] „ollama:{name}“ eintragen."
        )
    return _ollama_choice(spec, name, base_url)


def is_remote(spec: str, base_url: str = "") -> bool:
    """Ob ein Eintrag den Rechner verlaesst; ein unklarer Eintrag gilt als ausserhalb."""
    try:
        return choose(spec, base_url).remote
    except LlmError:
        return True


# --- Was hinausgeht: Datenklassen je Agent und der Hinweis dazu


@dataclass(frozen=True)
class DataClass:
    """Eine Art von Inhalt, die ein Agent dem Modell zeigt."""

    label: str  # kurz, fuer den Hinweis je Lauf
    text: str  # ein Satz fuer den Hinweis in "einrichten"


CLASSES: dict[str, DataClass] = {
    "eigener_text": DataClass(
        "deine Eingaben",
        "Was du fragst, antwortest oder vermerkst, auch gesprochen (lokal erkannt) oder über Telegram.",
    ),
    "person": DataClass("dein Profil", "Dein Name, deine Rolle, dein Arbeitgeber und dein Arbeitsort aus dem Profil."),
    "kundenprofil": DataClass(
        "Kundennamen",
        "Die Kontexte aus dem Profil: Kundennamen mit Beschreibung, deiner Rolle, Stresslevel und Kundentag.",
    ),
    "termine": DataClass("Termine", "Termine aus dem Kalender: Titel, Datum, Uhrzeit, Ort und zugeordneter Kontext."),
    "personen": DataClass(
        "Namen Dritter", "Namen anderer Personen, etwa der Organisator eines Termins oder Autoren in Asana."
    ),
    "stories": DataClass("Stories", "User Stories aus den Story-Ordnern: Namen, Texte und deine Bemerkungen dazu."),
    "dokumente": DataClass(
        "Dokumente",
        "Dokumente aus dem Vault und den Dokumentordnern, etwa Protokolle, Word, PowerPoint, PDF und Excel.",
    ),
    "asana_namen": DataClass(
        "Asana-Projektnamen", "Namen von Asana-Projekten und -Abschnitten; sie können Kundennamen enthalten."
    ),
    "asana_inhalte": DataClass(
        "Asana-Inhalte", "Asana-Aufgaben mit Beschreibung, Kommentaren, Zuständigen und Autoren."
    ),
    "abgeleitet": DataClass(
        "Arbeitsstand",
        "Was die Agenten selbst abgeleitet haben: Aufgabentitel, Einordnungen, Entwürfe und deine Vorgaben.",
    ),
    "planzahlen": DataClass("Planzahlen", "Nur Datum und Zahl der Termine je Tag, keine Titel."),
    "dateien": DataClass("Dateien", "Dateien aus dem Verzeichnis, das du beim Aufruf nennst."),
}


@dataclass(frozen=True)
class AgentData:
    """Was ein Agent dem Modell zeigt (laut Untersuchung des Codes), und wie viel hoechstens."""

    label: str
    classes: tuple[str, ...]
    detail: str


AGENT_CLASSES: dict[str, AgentData] = {
    "kalender": AgentData(
        "Kalender-Agent",
        ("person", "kundenprofil", "termine"),
        "Bei jedem Lauf alle Kontexte des Profils, dazu die Termine des gefragten Zeitraums "
        "(Terminliste bis 6.000 Zeichen).",
    ),
    "asana": AgentData(
        "Asana-Agent",
        ("person", "kundenprofil", "asana_inhalte", "asana_namen", "personen"),
        "Bei jedem Lauf alle Kontexte des Profils, dazu deine Erwähnungen in Asana mit Aufgabe, Projekten, "
        "Autor und Auszug (bis 6.000 Zeichen).",
    ),
    "planner": AgentData(
        "Planungs-Agent", ("eigener_text", "planzahlen"), "Deine Frage und je Tag die Zahl der Termine."
    ),
    "rueckmeldung": AgentData(
        "Rückmeldung auf den Plan",
        ("eigener_text", "termine", "personen", "kundenprofil", "abgeleitet"),
        "Alle offenen Aufgabentitel, darin Termintitel und der volle Name des Organisators, und deine Antwort.",
    ),
    "status": AgentData(
        "Status-Agent",
        ("termine", "kundenprofil", "abgeleitet"),
        "Die eine Aufgabe, die dran ist: Titel, Kontext und Fälligkeit.",
    ),
    "termin": AgentData(
        "Termin-Agent",
        ("person", "kundenprofil", "termine"),
        "Ein Termin mit Titel, Zeit, Dauer und Zahl der Eingeladenen, dazu Kontext, Projektbeschreibung und "
        "deine Rolle.",
    ),
    "nachricht": AgentData(
        "Nachrichten-Agent",
        ("eigener_text", "termine", "personen", "abgeleitet"),
        "Vorname des Empfängers, Termintitel, Datum, Grund und deine Vorgaben; Kundenname und Stresslevel "
        "nimmt der Code heraus.",
    ),
    "stories": AgentData(
        "Story-Erkennung", ("stories",), "Bis zu 150 Überschriften einer Story-Datei, je die ersten 90 Zeichen."
    ),
    "scrum_master": AgentData(
        "Scrum Master",
        ("eigener_text", "stories"),
        "Namen und Feature-Titel aller Stories aller Kontexte und deine Bemerkung.",
    ),
    "fragen": AgentData(
        "Gesprächs-Agent",
        ("eigener_text", "stories", "dokumente", "asana_inhalte", "personen", "abgeleitet"),
        "Je Frage Einträge bis 9.000 Zeichen; ein genanntes Dokument mit großem Kontextfenster bis 24.000 "
        "Zeichen. Dazu Gliederung und die letzten Wortwechsel.",
    ),
    "asana_aufgaben": AgentData(
        "Asana-Abfrage", ("eigener_text", "asana_namen"), "Deine Frage und die Namen aller Asana-Projekte im Spiegel."
    ),
    "asana_aktion": AgentData(
        "Asana steuern",
        ("eigener_text", "asana_namen"),
        "Dein Satz und die Abschnittsnamen des einen freigegebenen Projekts; keine Asana-Inhalte.",
    ),
    "asana_beschreibung": AgentData(
        "Beschreibung aus einem Dokument",
        ("eigener_text", "asana_inhalte", "dokumente", "stories"),
        "Der Aufgabenname und ein Dokument bis 9.000 Zeichen, mit großem Kontextfenster bis 24.000 Zeichen.",
    ),
    "datei": AgentData("Datei-Agent", ("eigener_text", "dateien"), "Die gelesenen Dateien, je bis 8.000 Zeichen."),
}
# Vorschlaege zur Auswahl in "einrichten", keine Sperre.
PRESETS: dict[str, tuple[str, ...]] = {
    "Steuern": ("asana_aktion", "asana_aufgaben", "planner", "nachricht", "status"),
    "Tag": ("asana_aktion", "asana_aufgaben", "planner", "nachricht", "status", "kalender", "termin",
            "rueckmeldung", "scrum_master"),
    "Wissen": ("asana_aktion", "asana_aufgaben", "planner", "nachricht", "status", "kalender", "termin",
               "rueckmeldung", "scrum_master", "fragen", "asana_beschreibung", "asana", "stories"),
    "Alle": tuple(AGENT_CLASSES),
}
STAYS_LOCAL = (
    "Lokal bleiben in jedem Fall: die Bedeutungssuche (Embeddings), Stimme und Spracherkennung und die "
    "Kalenderwache im Hintergrund; ohne dich am Rechner läuft kein Modell außerhalb."
)
ASK_FIRST = (
    "Kläre vorher mit deinem Arbeitgeber und deinen Kunden, ob diese Inhalte zu diesem Anbieter dürfen. "
    "Dass das Projekt es technisch zulässt, heißt nicht, dass es erlaubt ist."
)
TELEGRAM_TOO = (
    "Telegram ist eingeschaltet: Bemerkungen, die du dem Bot schickst, gehen dann zusätzlich an diesen Anbieter."
)
# Fassung der Hinweise. Aendert sich ein Text oben, ist die Freigabe neu faellig:
# Fassung erhoehen und den Fingerabdruck anpassen (ein Test nennt den neuen Wert).
NOTICE_VERSION = 1
NOTICE_FINGERPRINT = "ccc7125583b286b5"


def fingerprint() -> str:
    """Pruefsumme ueber alle Texte, die der Hinweis zeigt."""
    texts = {
        "classes": {key: [c.label, c.text] for key, c in CLASSES.items()},
        "agents": {key: [a.label, list(a.classes), a.detail] for key, a in AGENT_CLASSES.items()},
        "notes": {key: [a.label, a.note.text, a.note.source, a.note.date] for key, a in ACCOUNTS.items()},
        "fixed": [STAYS_LOCAL, ASK_FIRST, TELEGRAM_TOO],
    }
    return hashlib.sha256(json.dumps(texts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def short_notice(choice: Choice, agent: str) -> str:
    """Der Hinweis je Lauf, eine Zeile."""
    data = AGENT_CLASSES.get(agent)
    what = ", ".join(CLASSES[key].label for key in data.classes) if data else "die Eingaben dieses Agenten"
    return (
        f"Hinweis: {agent} läuft über {choice.label} ({choice.name}); {what} verlassen den Rechner. "
        "Übersicht: python -m local_agents.llm"
    )


# --- Freigabe und Protokoll: Dateien neben der Agenten-Datenbank, nur der Code schreibt sie

CONSENT_NAME = "cloud-freigabe.json"
PROTOCOL_NAME = "cloud.jsonl"
ONLY_LOCAL_ENV = "LOCAL_AGENTS_NUR_LOKAL"
SETUP_COMMAND = "python -m local_agents.llm einrichten"


def consent_path() -> Path:
    return db_path().with_name(CONSENT_NAME)


def protocol_path() -> Path:
    return db_path().with_name(PROTOCOL_NAME)


def only_local() -> bool:
    """Harter Schalter: Mit LOCAL_AGENTS_NUR_LOKAL=1 laeuft nichts ausserhalb des Rechners."""
    return os.environ.get(ONLY_LOCAL_ENV, "") not in ("", "0")


def load_consent(path: Path | None = None) -> dict:
    """Die gespeicherte Freigabe; leer ohne Datei, {"kaputt": ...} bei einer unlesbaren."""
    path = path or consent_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        return {"kaputt": str(exc)}
    return data if isinstance(data, dict) else {"kaputt": "kein JSON-Objekt"}


def consent_problem(consent: dict, account: str, agent: str, unattended: bool = False) -> str:
    """Warum die Freigabe fuer Konto und Agent nicht gilt; leer, wenn sie gilt."""
    if not consent:
        return "das ist nicht freigegeben."
    if "kaputt" in consent:
        return f"die Freigabe-Datei ist nicht lesbar ({consent['kaputt']})."
    if consent.get("fassung") != NOTICE_VERSION or consent.get("fingerabdruck") != fingerprint():
        return "die Hinweise haben sich seit der Freigabe geändert; sie ist neu fällig."
    entry = consent.get("konten", {}).get(account)
    if not isinstance(entry, dict) or agent not in entry.get("agenten", []):
        return "das ist nicht freigegeben."
    if unattended and not entry.get("hintergrund", False):
        return "ohne dich am Rechner ist das nicht freigegeben."
    return ""


# --- Modell bauen


def neutral_settings(settings: ModelSettings | None) -> ModelSettings | None:
    """``openai_reasoning_effort`` als anbieterneutrales ``thinking`` mit demselben Wert."""
    if not settings or "openai_reasoning_effort" not in settings:
        return settings
    changed = {key: value for key, value in settings.items() if key != "openai_reasoning_effort"}
    effort = settings["openai_reasoning_effort"]
    changed.setdefault("thinking", False if effort == "none" else effort)
    return changed  # type: ignore[return-value]


def sent_chars(messages: list[ModelMessage]) -> int:
    """Wie viele Zeichen eine Anfrage hinausschickt (Auftrag, Verlauf, Werkzeugergebnisse), ungefaehr."""
    total = 0
    for message in messages:
        if isinstance(message, ModelRequest):
            total += len(message.instructions or "")
        for part in message.parts:
            if isinstance(part, ToolCallPart):
                total += len(part.args_as_json_str())
                continue
            content = getattr(part, "content", "")
            total += len(content if isinstance(content, str) else json.dumps(content, default=str, ensure_ascii=False))
    return total


@dataclass(init=False)
class CloudModel(WrapperModel):
    """Huelle um ein Modell ausserhalb des Rechners.

    Je Anfrage schreibt sie vor dem Senden eine Zeile ins Protokoll: Zeit, Agent,
    Konto, Modell und Zahl der Zeichen, nie Inhalte. Laesst sich die Zeile nicht
    schreiben, geht die Anfrage nicht hinaus. Fehler des Anbieters markiert sie mit
    dem Konto, damit der Hinweis (errors.explain) den richtigen Weg nennt.
    """

    agent: str
    account: str
    log_path: Path

    def __init__(
        self,
        wrapped: Model,
        *,
        agent: str,
        account: str,
        log_path: Path,
        neutral_effort: bool = True,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        super().__init__(wrapped)
        self.agent, self.account, self.log_path = agent, account, log_path
        self.neutral_effort, self.clock = neutral_effort, clock

    def _outgoing(self, settings: ModelSettings | None) -> ModelSettings | None:
        return neutral_settings(settings) if self.neutral_effort else settings

    def _log(self, messages: list[ModelMessage]) -> None:
        line = {
            "zeit": self.clock().isoformat(timespec="seconds"),
            "agent": self.agent,
            "konto": self.account,
            "modell": self.wrapped.model_name,
            "zeichen": sent_chars(messages),
        }
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError as exc:
            raise LlmError(f"Das Protokoll {self.log_path} lässt sich nicht schreiben ({exc}); nichts gesendet.") from exc

    def _mark(self, exc: ModelAPIError) -> None:
        setattr(exc, ACCOUNT_ATTR, self.account)

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        self._log(messages)
        try:
            return await self.wrapped.request(messages, self._outgoing(model_settings), model_request_parameters)
        except ModelAPIError as exc:
            self._mark(exc)
            raise

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[StreamedResponse]:
        self._log(messages)
        try:
            async with self.wrapped.request_stream(
                messages, self._outgoing(model_settings), model_request_parameters, run_context
            ) as stream:
                yield stream
        except ModelAPIError as exc:
            self._mark(exc)
            raise


_NOTICED: set[str] = set()  # Konten, zu denen dieser Prozess den Hinweis schon gezeigt hat


def _stderr(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def model_for(
    profile: Profile,
    agent: str,
    *,
    spec: str = "",
    unattended: bool = False,
    measuring: bool = False,
    notice: Callable[[str], None] | None = None,
    consent_file: Path | None = None,
    protocol: Path | None = None,
    secret: Callable[[str, str], str] | None = None,
) -> Model:
    """Das Modell fuer ``agent`` nach ``[models]`` im Profil (oder nach ``spec``); baut keine Verbindung auf.

    Lokal entsteht genau das bisherige Modell (``agent.ollama_model``), ohne Huelle
    und ohne Hinweis. Ausserhalb des Rechners nur mit Freigabe fuer dieses Konto
    und diesen Agenten (``unattended``: auch fuer den Hintergrund); ``measuring``
    (Messung mit den erfundenen Faellen) braucht keine Freigabe, aber den
    Schluessel. Dazu einmal je Prozess und Konto ein Hinweis (``notice``,
    Standard stderr) und eine Protokollzeile je Anfrage. Ohne Freigabe bricht
    es mit CloudNotAllowed ab; es weicht nie still auf ein anderes Modell aus.
    """
    choice = choose(spec or profile.model_for(agent), defaults.OLLAMA_BASE_URL)
    if not choice.remote:
        return ollama_model(choice.name)
    account = ACCOUNTS[choice.account]
    where = f"{agent} soll über {choice.label} laufen ({choice.name})"
    if only_local():
        raise CloudNotAllowed(f"{where}, aber {ONLY_LOCAL_ENV}=1 lässt nur lokale Modelle zu.")
    if not measuring:
        reason = consent_problem(load_consent(consent_file), choice.account, agent, unattended)
        if reason:
            raise CloudNotAllowed(
                f"{where}, {reason}\n"
                f"Was dabei den Rechner verlässt und die Freigabe: {SETUP_COMMAND}\n"
                "Sonst unter [models] im Profil ein lokales Modell eintragen."
            )
    key = ""
    if account.key_env:
        key = (secret or keychain.secret)(account.key_env, account.key_service)
        if not key:
            raise LlmSetupError(
                f"{where}, aber es gibt keinen Schlüssel für {account.label}. Ablegen mit:\n"
                f"  python -m local_agents.llm schluessel {account.id}\n"
                f"oder die Umgebungsvariable {account.key_env} setzen."
            )
    model = account.build(choice.name, key)
    if choice.account not in _NOTICED:
        _NOTICED.add(choice.account)
        (notice or _stderr)(short_notice(choice, agent))
    return CloudModel(
        model,
        agent=agent,
        account=choice.account,
        log_path=protocol or protocol_path(),
        neutral_effort=account.neutral_effort,
    )


def is_cloud(model: object) -> bool:
    """Ob ein gebautes Modell den Rechner verlaesst."""
    return isinstance(model, CloudModel)


def context_tokens(profile: Profile, agent: str, call=None) -> int | None:
    """Kontextfenster des Modells fuer ``agent`` in Tokens; None, wenn unbekannt.

    Lokal fragt es Ollama (``/api/show``) wie bisher, ausserhalb des Rechners gilt
    das Modellprofil von Pydantic AI; einen fremden Ollama fragt es nicht.
    """
    try:
        choice = choose(profile.model_for(agent), defaults.OLLAMA_BASE_URL)
    except LlmError:
        return None
    if not choice.remote:
        from local_agents.context_window import OllamaError, api, fixed_context

        try:
            return fixed_context(choice.name, call or api)
        except OllamaError:
            return None
    prefix = ACCOUNTS[choice.account].prefix
    if not prefix:
        return None
    from pydantic_ai.models import infer_model_profile

    try:
        return infer_model_profile(f"{prefix}:{choice.name}").get("context_window")
    except (ImportError, ValueError):
        return None
