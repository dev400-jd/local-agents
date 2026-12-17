"""Modellschicht: welches Sprachmodell ein Agent bekommt, lokal oder ausserhalb des Rechners.

Aufruf:
  python -m local_agents.llm                       Uebersicht je Agent: Modell, Ort, Schluessel, Freigabe
  python -m local_agents.llm einrichten            Modelle ausserhalb freigeben (Hinweis, getipptes "ja")
  python -m local_agents.llm schluessel ANBIETER   API-Schluessel im Schluesselbund ablegen (etwa openai)
  python -m local_agents.llm anmelden chatgpt      beim ChatGPT-Abo anmelden (im Browser; Anmeldung im Schluesselbund)
  python -m local_agents.llm anmelden claude       wie die claude-CLI sich selbst anmeldet
  python -m local_agents.llm widerrufen [KONTO [AGENT]]
                                                   Freigabe zuruecknehmen: ganz, fuer ein Konto oder einen Agenten
  python -m local_agents.llm protokoll             Anfragen nach aussen, ohne Inhalte

Lokal ist der Standard. Den Weg entscheidet der Eintrag unter ``[models]`` im
Profil, nach festen Regeln in dieser Reihenfolge (``choose``):

1. Leer: das Standardmodell (``LOCAL_AGENTS_MODEL``, sonst gpt-oss:20b).
2. ``ollama:NAME``: ein Ollama-Modell, auch wenn NAME selbst einen Doppelpunkt
   hat (``ollama:mistral:7b``).
   ``llamacpp:NAME``: ein Modell im eigenen llama-server (llama.cpp, Adresse
   ``LLAMACPP_BASE_URL``). Auch es bleibt auf diesem Rechner: Zeigt die Adresse
   woandershin, ist der Eintrag ein Fehler, kein Weg nach aussen. Es braucht
   deshalb weder Konto noch Freigabe.
3. ``VORSILBE:NAME`` mit einer Vorsilbe aus ``ACCOUNTS`` (etwa ``openai:`` oder
   ``claude-abo:``): das Modell eines Anbieters, ausserhalb des Rechners.
4. Eine andere Vorsilbe, die Pydantic AI als Anbieter kennt (``mistral:``,
   ``anthropic:``, ...): abgelehnt. Ollama-Namen haben selbst einen
   Doppelpunkt (``gpt-oss:20b``), ``mistral:7b`` koennte beides sein.
5. Alles andere ist ein Ollama-Name. Er laeuft ausserhalb des Rechners, wenn
   ``OLLAMA_BASE_URL`` auf einen anderen Rechner zeigt (Konto ``ollama-fern``)
   oder der Name "-cloud" enthaelt bzw. der Tag "cloud" ist (Ollama Cloud,
   Konto ``ollama-cloud``).

Ein Abo (``claude-abo:``, die eigene claude-CLI, nur fuer den eigenen Gebrauch;
``chatgpt-abo:``, Sign in with ChatGPT) braucht statt eines Schluessels eine
Anmeldung; geprueft wird sie vor dem Bau.

Ein Modell ausserhalb des Rechners baut ``model_for`` nur mit Freigabe fuer
dieses Konto und diesen Agenten (Plan: der Hinweis in ``einrichten`` nennt je
Agent, was hinausgeht; Freigabe: ein getipptes "ja"; Kontrolle: die Pruefung bei
jedem Modellbau und vor jeder Anfrage, damit ein Widerruf auch laufende Dienste
erreicht; Protokoll: ``cloud.jsonl`` ohne Inhalte). Es gibt keinen
stillen Wechsel zwischen lokal und Cloud. ``LOCAL_AGENTS_NUR_LOKAL=1`` laesst nur
lokale Modelle zu. Embeddings laufen immer lokal (search.local_embedder).
"""

import asyncio
import hashlib
import ipaddress
import json
import os
import sys
import urllib.parse
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.exceptions import ModelAPIError, ModelConnectionError
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

from local_agents import agent as defaults
from local_agents import chatgpt_abo, claude_abo, keychain, llamacpp
from local_agents.agent import llamacpp_model, ollama_model
from local_agents.errors import ACCOUNT_ATTR, LLAMACPP_ACCOUNT, guarded
from local_agents.profile import Profile, ProfileError, load_profile
from local_agents.store import db_path

LOCAL = "ollama"  # Konto des lokalen Ollama
LLAMACPP = "llamacpp"  # Vorsilbe im Profil und Name des lokalen Servers (llama.cpp); kein Konto in ACCOUNTS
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
PLANNED: dict[str, str] = {}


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
    # Prueft die Anmeldung: leer = angemeldet, sonst der Grund und in einer zweiten Zeile die Abhilfe
    # (den Befehl zum Anmelden nur, wenn er hilft); None = das Programm prueft sie nicht.
    check_login: Callable[[], str] | None = None
    # Kontextfenster in Tokens je Modellname; None = aus dem Modellprofil von Pydantic AI unter der Vorsilbe.
    context: Callable[[str], int | None] | None = None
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


def _claude_abo(name: str, key: str) -> Model:
    return claude_abo.ClaudeCliModel(name)


def _claude_login() -> str:
    return claude_abo.login_problem()


# Jedes Claude-Modell der claude-CLI hat mindestens 200.000 Tokens Kontext (modelUsage.contextWindow).
CLAUDE_CONTEXT = 200_000


def _chatgpt_abo(name: str, key: str) -> Model:
    return chatgpt_abo.build(name)


def _chatgpt_login() -> str:
    return chatgpt_abo.login_problem()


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
            "claude-abo",
            "Claude-Abo",
            "claude-abo",
            _claude_abo,
            Note(
                "Verbraucher-Abo (Claude Pro, Max, Ultra) über deine eigene, unveränderte claude-CLI. Ob Anthropic "
                "die Chats zum Training nutzt, hängt von deiner Datenschutz-Einstellung bei claude.ai ab (mit "
                "Training 5 Jahre Aufbewahrung, sonst 30 Tage). Erlaubt ist das nur für deinen eigenen Gebrauch; "
                "anderen diesen Weg anzubieten, ist nicht erlaubt. Die Anfragen zählen gegen die Limits deines Abos.",
                "https://code.claude.com/docs/en/data-usage, "
                "https://code.claude.com/docs/en/legal-and-compliance, "
                "https://support.claude.com/en/articles/15036540-use-the-claude-agent-sdk-with-your-claude-plan",
                "2026-11-28",
            ),
            login=claude_abo.LOGIN_COMMAND,
            check_login=_claude_login,
            context=lambda name: CLAUDE_CONTEXT,
        ),
        Account(
            "chatgpt-abo",
            "ChatGPT-Abo",
            "chatgpt-abo",
            _chatgpt_abo,
            Note(
                "Verbraucher-Abo (ChatGPT-Plan) über „Sign in with ChatGPT“: OpenAI erlaubt diesen Weg ausdrücklich "
                "für Open-Source- und lokal betriebene Apps; du bestätigst die App bei der Anmeldung und kannst in "
                "ChatGPT ein Wochenlimit je App setzen. Ob OpenAI Anfragen auf diesem Weg zum Training nutzt, ist "
                "nicht dokumentiert: Prüfe die Datenkontrollen in den Einstellungen von ChatGPT. Die Anfragen zählen "
                "gegen deinen Plan.",
                "https://developers.openai.com/siwc/token-sharing-open-source, "
                "https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites",
                "2026-11-28",
            ),
            login=chatgpt_abo.LOGIN_COMMAND,
            check_login=_chatgpt_login,
            context=chatgpt_abo.context_window,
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
# Was jeder Anbieter laut eigener Angabe mit den Daten macht (Text, Quelle, Stand), je Konto.
PROVIDER_NOTES = {account.id: account.note for account in ACCOUNTS.values()}


@dataclass(frozen=True)
class Choice:
    """Wohin die Anfragen eines Agenten gehen."""

    spec: str  # der Eintrag aus [models]; leer = Standardmodell
    account: str  # LOCAL oder ein Schluessel aus ACCOUNTS
    name: str  # Modellname beim Anbieter bzw. in Ollama
    remote: bool  # True: die Inhalte verlassen den Rechner
    where: str  # "lokal", der Anbieter oder der fremde Rechner
    server: str = "ollama"  # lokal: "ollama" oder LLAMACPP; beide haben das Konto LOCAL

    @property
    def label(self) -> str:
        if self.account == LOCAL:
            return "llama.cpp (lokal)" if self.server == LLAMACPP else "Ollama (lokal)"
        return ACCOUNTS[self.account].label


def is_loopback(host: str) -> bool:
    """Ob der Host der eigene Rechner ist (localhost, 127.x.x.x, ::1)."""
    if host.casefold().rstrip(".") == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_cloud_name(name: str) -> bool:
    """Ob ein Ollama-Name ein Modell in Ollama Cloud meint: "-cloud" im Namen
    (gpt-oss:120b-cloud) oder "cloud" als Tag (glm-4.6:cloud), auch in
    abgeleiteten Namen wie gpt-oss:120b-cloud-ctx16k. Gross- und Kleinschreibung
    zaehlen nicht, wie bei Ollama selbst: GPT-OSS:120B-CLOUD ist dasselbe Modell."""
    name = name.casefold()
    tag = name.rpartition(":")[2] if ":" in name else ""
    return "-cloud" in name or "cloud" in tag.split("-")


def _ollama_choice(spec: str, name: str, base_url: str) -> Choice:
    host = urllib.parse.urlparse(base_url).hostname or ""
    if not is_loopback(host):
        return Choice(spec, "ollama-fern", name, True, host or base_url)
    if is_cloud_name(name):
        return Choice(spec, "ollama-cloud", name, True, "Ollama Cloud")
    return Choice(spec, LOCAL, name, False, "lokal")


def _llamacpp_choice(spec: str, name: str, url: str) -> Choice:
    host = urllib.parse.urlparse(url).hostname or ""
    if not is_loopback(host):
        raise LlmSetupError(
            f"„{spec}“: LLAMACPP_BASE_URL zeigt auf {host or url}, nicht auf diesen Rechner. Ein llama-server "
            "außerhalb ist kein Weg, den dieses Projekt freigibt; er muss auf diesem Rechner laufen."
        )
    return Choice(spec, LOCAL, name, False, "lokal", LLAMACPP)


def choose(spec: str, base_url: str = "", llamacpp_url: str = "") -> Choice:
    """Loest einen Eintrag aus [models] auf, nach den Regeln oben; ohne Netz und ohne Profil.

    ``base_url`` ist die Adresse von Ollama (Standard: ``OLLAMA_BASE_URL``),
    ``llamacpp_url`` die des llama-servers (Standard: ``LLAMACPP_BASE_URL``).
    """
    base_url = base_url or defaults.OLLAMA_BASE_URL
    name = spec.strip() or defaults.MODEL_NAME
    prefix, colon, rest = name.partition(":")
    if colon and not rest.strip():
        raise LlmSetupError(f"Nach „{prefix}:“ fehlt der Modellname (unter [models] im Profil).")
    if colon and prefix == "ollama":
        return _ollama_choice(spec, rest, base_url)
    if colon and prefix == LLAMACPP:
        return _llamacpp_choice(spec, rest, llamacpp_url or defaults.LLAMACPP_BASE_URL)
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
        ("eigener_text", "person", "kundenprofil", "termine"),
        "Deine Frage, bei jedem Lauf alle Kontexte des Profils, dazu die Termine des gefragten Zeitraums "
        "(Terminliste bis 6.000 Zeichen).",
    ),
    "asana": AgentData(
        "Asana-Agent",
        ("eigener_text", "person", "kundenprofil", "asana_inhalte", "asana_namen", "personen"),
        "Deine Frage, bei jedem Lauf alle Kontexte des Profils, dazu deine Erwähnungen in Asana mit Aufgabe, "
        "Projekten, Autor und Auszug (bis 6.000 Zeichen).",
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
        ("eigener_text", "termine", "personen", "kundenprofil", "abgeleitet"),
        "Die eine Aufgabe, die dran ist: Titel, Kontext und Fälligkeit; bei einer Verschiebe-Aufgabe steht im "
        "Titel der volle Name des Organisators. Dazu deine Frage, wenn du eine stellst.",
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
        "Vorname des Empfängers, dein Vorname als Absender, Termintitel, Datum, Grund und deine Vorgaben; "
        "Kundenname und Stresslevel nimmt der Code heraus.",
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
        (
            "eigener_text", "stories", "dokumente", "asana_inhalte", "asana_namen", "termine", "kundenprofil",
            "personen", "abgeleitet",
        ),
        "Je Frage Einträge bis 9.000 Zeichen; ein genanntes Dokument mit großem Kontextfenster bis 24.000 "
        "Zeichen. Dazu Gliederung und die letzten Wortwechsel. Bei Listenfragen zu Asana die Namen aller "
        "Asana-Projekte im Spiegel. Aus dem Arbeitsstand auch Einordnungen von Terminen (Termintitel) und "
        "übernommene Nachrichten mit dem Titel der Verschiebe-Aufgabe (Organisator, Termin, Kundenname, "
        "Stresslevel).",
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
    "Lokal bleiben in jedem Fall: die Bedeutungssuche (Embeddings), Stimme und Spracherkennung sowie die "
    "Kalenderwache im Hintergrund. Von selbst, ohne dass du etwas auslöst, fragt nichts ein Modell außerhalb."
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
NOTICE_VERSION = 4
NOTICE_FINGERPRINT = "938f040a99be1e04"
# Die Rueckmeldung auf den Plan nimmt ohne eigenen Eintrag das Modell des Planers, braucht aber eine eigene
# Freigabe. Steht nicht im Hinweis selbst, sondern davor, wenn nur planner gewaehlt ist.
PLANNER, FEEDBACK = "planner", "rueckmeldung"
FEEDBACK_TOO = (
    "Hinweis: rueckmeldung (Rückmeldung auf den Plan) nutzt dasselbe Modell wie planner, braucht aber eine eigene "
    "Freigabe. Ohne sie segnet im Planer nur Enter den Plan ab; Änderungen per Antwort gehen dann nicht."
)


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
# Im Protokoll: Die Anfrage ist sicher nicht hinausgegangen (keine Verbindung zustande gekommen).
NOT_SENT = "nicht_gesendet"
# Phasen eines ModelConnectionError, in denen laut Pydantic AI nichts gesendet wurde;
# bei "write", "read" und unbekannter Phase kann die Anfrage hinausgegangen sein.
NOT_SENT_PHASES = ("pool", "connect")
ONLY_LOCAL_ENV = "LOCAL_AGENTS_NUR_LOKAL"
SETUP_COMMAND = "python -m local_agents.llm einrichten"
MEASURING_EXCEPTION = (
    "Ausgenommen sind Messungen mit evals --modell (nur die erfundenen Fälle aus dem Repo); "
    f"{ONLY_LOCAL_ENV}=1 sperrt auch sie."
)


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


def consent_problem(consent: dict, account: str, agent: str, unattended: bool = False, where: str = "") -> str:
    """Warum die Freigabe fuer Konto und Agent nicht gilt; leer, wenn sie gilt.

    ``where`` ist der Ort der Anfragen (``Choice.where``); bei einem fremden Ollama
    gilt die Freigabe nur fuer den Rechner, fuer den sie erteilt wurde.
    """
    if not consent:
        return "das ist nicht freigegeben."
    if "kaputt" in consent:
        return f"die Freigabe-Datei ist nicht lesbar ({consent['kaputt']})."
    if consent.get("fassung") != NOTICE_VERSION or consent.get("fingerabdruck") != fingerprint():
        return "die Hinweise haben sich seit der Freigabe geändert; sie ist neu fällig."
    accounts = consent.get("konten")
    entry = accounts.get(account) if isinstance(accounts, dict) else None
    agents = entry.get("agenten") if isinstance(entry, dict) else None
    if not isinstance(agents, list) or agent not in agents:
        return "das ist nicht freigegeben."
    if where and entry.get("wo") != where:
        return f"freigegeben ist das nur für {entry.get('wo') or 'einen anderen Ort'}."
    if unattended and not entry.get("hintergrund", False):
        return "ohne dich am Rechner ist das nicht freigegeben."
    return ""


def refusal(
    choice: Choice,
    agent: str,
    *,
    unattended: bool = False,
    measuring: bool = False,
    consent_file: Path | None = None,
) -> str:
    """Warum ``agent`` das Modell ausserhalb nicht nutzen darf; leer, wenn er darf.

    Gilt beim Bau (``model_for``, ``check``) und vor jeder Anfrage (``CloudModel``):
    So erreichen ein Widerruf und eine neue Fassung der Hinweise auch einen
    Dienst, der schon laeuft.
    """
    where = f"{agent} soll über {choice.label} laufen ({choice.name})"
    if only_local():
        return f"{where}, aber {ONLY_LOCAL_ENV}=1 lässt nur lokale Modelle zu."
    if measuring:
        return ""
    reason = consent_problem(load_consent(consent_file), choice.account, agent, unattended, choice.where)
    if not reason:
        return ""
    account = ACCOUNTS[choice.account]
    login = f"Anmeldung, falls noch nicht geschehen: {account.login}\n" if account.check_login else ""
    return (
        f"{where}, {reason}\n"
        f"{login}Was dabei den Rechner verlässt und die Freigabe: {SETUP_COMMAND}\n"
        "Sonst unter [models] im Profil ein lokales Modell eintragen."
    )


# --- Modell bauen


def neutral_settings(settings: ModelSettings | None) -> ModelSettings | None:
    """``openai_reasoning_effort`` als anbieterneutrales ``thinking`` mit demselben Wert."""
    if not settings or "openai_reasoning_effort" not in settings:
        return settings
    changed = {key: value for key, value in settings.items() if key != "openai_reasoning_effort"}
    effort = settings["openai_reasoning_effort"]
    changed.setdefault("thinking", False if effort == "none" else effort)
    return changed  # type: ignore[return-value]


def _part_chars(part: object) -> int:
    if isinstance(part, ToolCallPart):
        return len(part.args_as_json_str())
    content = getattr(part, "content", "")
    return len(content if isinstance(content, str) else json.dumps(content, default=str, ensure_ascii=False))


def sent_chars(messages: list[ModelMessage]) -> int:
    """Wie viele Zeichen eine Anfrage hinausschickt (Auftrag, Verlauf, Werkzeugergebnisse), ungefaehr."""
    total = 0
    for message in messages:
        if isinstance(message, ModelRequest):
            total += len(message.instructions or "")
        total += sum(_part_chars(part) for part in message.parts)
    return total


def received_chars(response: ModelResponse) -> int:
    """Wie viele Zeichen die Antwort hat, ungefaehr."""
    return sum(_part_chars(part) for part in response.parts)


USED = "genutzt"  # Schluessel im Protokoll: das Modell, das laut Antwort gerechnet hat


def _answered(line: dict, response: ModelResponse) -> None:
    """Traegt die Antwort in die Protokollzeile ein: ihre Zeichen und, falls abweichend, das genutzte Modell.

    Ein Kurzname wie "haiku" oder "sonnet" zeigt beim Anbieter auf das jeweils
    aktuelle Modell; welches das war, steht nur in der Antwort.
    """
    line["antwort"] = received_chars(response)
    used = response.model_name
    if isinstance(used, str) and used and used != line["modell"]:
        line[USED] = used


@dataclass(init=False)
class CloudModel(WrapperModel):
    """Huelle um ein Modell ausserhalb des Rechners.

    Vor jeder Anfrage prueft sie mit ``allowed`` die Freigabe erneut (leer =
    erlaubt, sonst der Grund); fehlt sie inzwischen, geht nichts hinaus
    (CloudNotAllowed). Je Anfrage schreibt sie eine Zeile ins Protokoll: Zeit,
    Agent, Konto, Modell (dazu das laut Antwort genutzte, wenn es abweicht), Zeichen
    hin und zurueck und gegebenenfalls die Art des Fehlers, nie Inhalte; kam keine Verbindung zustande, ist die Zeile als nicht
    gesendet markiert (``NOT_SENT``). Die Datei oeffnet sie vor dem Senden; geht das nicht,
    geht die Anfrage nicht hinaus. Fehler des Anbieters markiert sie mit dem
    Konto, damit der Hinweis (errors.explain) den richtigen Weg nennt.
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
        allowed: Callable[[], str] = lambda: "",
    ) -> None:
        super().__init__(wrapped)
        self.agent, self.account, self.log_path = agent, account, log_path
        self.neutral_effort, self.clock, self.allowed = neutral_effort, clock, allowed

    def _outgoing(self, settings: ModelSettings | None) -> ModelSettings | None:
        return neutral_settings(settings) if self.neutral_effort else settings

    @contextmanager
    def _logged(self, messages: list[ModelMessage]) -> Iterator[dict]:
        """Oeffnet das Protokoll vor dem Senden und schreibt die Zeile, wenn die Anfrage zu Ende ist.

        Der Aufrufer traegt die Zeichen der Antwort in die Zeile ein.
        """
        reason = self.allowed()
        if reason:
            raise CloudNotAllowed(reason)
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            file = self.log_path.open("a", encoding="utf-8")
        except OSError as exc:
            raise LlmError(f"Das Protokoll {self.log_path} lässt sich nicht öffnen ({exc}); nichts gesendet.") from exc
        line = {
            "zeit": self.clock().isoformat(timespec="seconds"),
            "agent": self.agent,
            "konto": self.account,
            "modell": self.wrapped.model_name,
            "zeichen": sent_chars(messages),
            "antwort": 0,
        }
        with file:
            try:
                yield line
            except BaseException as exc:
                if isinstance(exc, ModelAPIError):
                    setattr(exc, ACCOUNT_ATTR, self.account)
                line["fehler"] = type(exc).__name__  # nur die Art, nie der Text
                if isinstance(exc, ModelConnectionError) and getattr(exc, "phase", None) in NOT_SENT_PHASES:
                    line[NOT_SENT] = True
                raise
            finally:
                file.write(json.dumps(line, ensure_ascii=False) + "\n")

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        with self._logged(messages) as line:
            response = await self.wrapped.request(messages, self._outgoing(model_settings), model_request_parameters)
            _answered(line, response)
            return response

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[StreamedResponse]:
        with self._logged(messages) as line:
            async with self.wrapped.request_stream(
                messages, self._outgoing(model_settings), model_request_parameters, run_context
            ) as stream:
                yield stream
            _answered(line, stream.get())


# Denkaufwand, den die Vorlage eines Modells im llama-server ablehnen kann (HTTP 400): Qwen4 kennt nur low, high
# und xhigh. Die Agenten senden low, der Termin-Agent medium.
SERVER_EFFORT = {"minimal": "low", "medium": "low", "max": "high"}


class LocalServerModel(WrapperModel):
    """Huelle um ein Modell im eigenen llama-server. Kein Protokoll und keine Freigabe: Nichts verlaesst den Rechner.

    Drei Dinge tut sie:

    - Vor der ersten Anfrage prueft sie, dass der Server das eingetragene Modell
      geladen hat. Ein llama-server mit einem Modell antwortet sonst auf jeden
      Namen mit dem, was er geladen hat.
    - Einen Denkaufwand, den die Vorlage ablehnen kann, ersetzt sie (``SERVER_EFFORT``).
    - Sie markiert Fehler mit dem Server (``errors.LLAMACPP_ACCOUNT``), damit der
      Hinweis (errors.explain) „llama-server läuft nicht“ sagt statt „Ollama läuft
      nicht“. Ein Attribut ``account`` hat sie bewusst nicht: Daran erkennt die
      Anzeige ein Modell ausserhalb des Rechners (runtime.model_identity).
    """

    def __init__(self, wrapped: Model) -> None:
        super().__init__(wrapped)
        self._served = False  # der Name ist gegen den Server geprueft

    def _tag(self, exc: BaseException) -> None:
        if isinstance(exc, ModelAPIError):
            setattr(exc, ACCOUNT_ATTR, LLAMACPP_ACCOUNT)

    async def _check_served(self) -> None:
        """``LlmSetupError``, wenn der Server ein anderes Modell geladen hat. Antwortet er nicht, meldet das die Anfrage."""
        if self._served:
            return
        served = await asyncio.to_thread(llamacpp.models)
        if not served:
            return
        name = self.wrapped.model_name
        if not any(name == model.id or name in model.aliases for model in served):
            loaded = ", ".join(model.id for model in served)
            raise LlmSetupError(
                f"Unter [models] steht „{LLAMACPP}:{name}“, der llama-server hat aber {loaded} geladen. "
                "Den Server mit dem eingetragenen Modell starten oder mit /model das geladene wählen."
            )
        self._served = True

    @staticmethod
    def _adjusted(settings: ModelSettings | None) -> ModelSettings | None:
        effort = (settings or {}).get("openai_reasoning_effort")
        if effort not in SERVER_EFFORT:
            return settings
        return {**settings, "openai_reasoning_effort": SERVER_EFFORT[effort]}

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        await self._check_served()
        try:
            return await self.wrapped.request(messages, self._adjusted(model_settings), model_request_parameters)
        except BaseException as exc:
            self._tag(exc)
            raise

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncIterator[StreamedResponse]:
        await self._check_served()
        try:
            async with self.wrapped.request_stream(
                messages, self._adjusted(model_settings), model_request_parameters, run_context
            ) as stream:
                yield stream
        except BaseException as exc:
            self._tag(exc)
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
    login: Callable[[Account], str] | None = None,
) -> Model:
    """Das Modell fuer ``agent`` nach ``[models]`` im Profil (oder nach ``spec``); baut keine Verbindung auf.

    Lokal entsteht genau das bisherige Modell (``agent.ollama_model``), ohne Huelle
    und ohne Hinweis. Ausserhalb des Rechners nur mit Freigabe fuer dieses Konto
    und diesen Agenten (``unattended``: auch fuer den Hintergrund); ``measuring``
    (Messung mit den erfundenen Faellen) braucht keine Freigabe, aber den
    Schluessel bzw. die Anmeldung (``login`` prueft sie, Standard
    ``Account.check_login``). Dazu einmal je Prozess und Konto ein Hinweis
    (``notice``, Standard stderr) und eine Protokollzeile je Anfrage. Ohne
    Freigabe bricht es mit CloudNotAllowed ab; es weicht nie still auf ein
    anderes Modell aus.
    """
    choice = choose(spec or profile.model_for(agent), defaults.OLLAMA_BASE_URL)
    if not choice.remote:
        if choice.server == LLAMACPP:
            return LocalServerModel(llamacpp_model(choice.name))
        return ollama_model(choice.name)
    account = ACCOUNTS[choice.account]
    options = {"unattended": unattended, "measuring": measuring, "consent_file": consent_file}
    model = account.build(choice.name, _key(choice, agent, secret, login, **options))
    if choice.account not in _NOTICED:
        _NOTICED.add(choice.account)
        (notice or _stderr)(short_notice(choice, agent))
    return CloudModel(
        model,
        agent=agent,
        account=choice.account,
        log_path=protocol or protocol_path(),
        neutral_effort=account.neutral_effort,
        allowed=lambda: refusal(choice, agent, **options),
    )


def login_problem(account: Account) -> str:
    """Warum die Anmeldung eines Kontos fehlt, mit Abhilfe; leer, wenn sie da ist oder das Programm sie nicht prueft."""
    return account.check_login() if account.check_login is not None else ""


def _key(
    choice: Choice,
    agent: str,
    secret: Callable[[str, str], str] | None,
    login: Callable[[Account], str] | None = None,
    **options,
) -> str:
    """Prueft Freigabe und Schluessel bzw. Anmeldung fuer ein Modell ausserhalb.

    Der Schluessel, leer wenn keiner noetig ist. Die Anmeldung prueft es erst nach
    der Freigabe: Ohne Freigabe fragt es auch keine CLI.
    """
    reason = refusal(choice, agent, **options)
    if reason:
        raise CloudNotAllowed(reason)
    account = ACCOUNTS[choice.account]
    if account.check_login is not None:
        problem = (login or login_problem)(account)
        if problem:
            raise LlmSetupError(f"{agent} soll über {choice.label} laufen ({choice.name}), aber {problem}")
    if not account.key_env:
        return ""
    key = (secret or keychain.secret)(account.key_env, account.key_service)
    if not key:
        raise LlmSetupError(
            f"{agent} soll über {choice.label} laufen ({choice.name}), aber es gibt keinen Schlüssel für "
            f"{account.label}. Ablegen mit:\n"
            f"  python -m local_agents.llm schluessel {account.id}\n"
            f"oder die Umgebungsvariable {account.key_env} setzen."
        )
    return key


def check(
    profile: Profile,
    *agents: str,
    unattended: bool = False,
    consent_file: Path | None = None,
    secret: Callable[[str, str], str] | None = None,
    login: Callable[[Account], str] | None = None,
) -> None:
    """Prueft wie ``model_for``, ob die Modelle dieser Agenten laufen duerfen, ohne sie zu bauen.

    Ohne Hinweis und ohne Anfrage; wirft dieselben Fehler. Fuer Ablaeufe, die
    erst nach einer Eingabe des Nutzers ein weiteres Modell brauchen.
    """
    for agent in agents:
        choice = choose(profile.model_for(agent), defaults.OLLAMA_BASE_URL)
        if choice.remote:
            _key(choice, agent, secret, login, unattended=unattended, consent_file=consent_file)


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
        if choice.server == LLAMACPP:
            return llamacpp.context_tokens()
        from local_agents.context_window import OllamaError, api, fixed_context

        try:
            return fixed_context(choice.name, call or api)
        except OllamaError:
            return None
    account = ACCOUNTS[choice.account]
    if account.context is not None:
        return account.context(choice.name)
    prefix = account.prefix
    if not prefix:
        return None
    from pydantic_ai.models import infer_model_profile

    try:
        return infer_model_profile(f"{prefix}:{choice.name}").get("context_window")
    except (ImportError, ValueError):
        return None


# --- Uebersicht


@dataclass(frozen=True)
class AgentState:
    """Eine Zeile der Uebersicht: welches Modell ein Agent nutzt und ob es laufen darf."""

    agent: str
    spec: str  # Eintrag aus [models]; leer = Standardmodell
    choice: Choice | None  # None, wenn der Eintrag nicht aufloesbar ist
    problem: str = ""  # warum er nicht aufloesbar ist
    key: bool | None = None  # Schluessel vorhanden; None = keiner noetig
    consent: str = ""  # leer = freigegeben oder nicht noetig, sonst der Grund
    login: str | None = None  # leer = angemeldet, sonst der Grund mit Abhilfe; None = Anmeldung nicht geprueft


def overview(
    profile: Profile,
    *,
    consent_file: Path | None = None,
    secret: Callable[[str, str], str] | None = None,
    base_url: str = "",
    login: Callable[[Account], str] | None = None,
) -> list[AgentState]:
    """Je Agent: Eintrag, Weg, Schluessel bzw. Anmeldung und Freigabe. Grundlage fuer CLI und Statuszeile.

    Schluessel und Anmeldung prueft es einmal je Konto.
    """
    consent = load_consent(consent_file)
    keys: dict[str, bool] = {}
    logins: dict[str, str] = {}
    rows = []
    for agent in AGENT_CLASSES:
        spec = profile.model_for(agent)
        try:
            choice = choose(spec, base_url)
        except LlmError as exc:
            rows.append(AgentState(agent, spec, None, problem=str(exc)))
            continue
        if not choice.remote:
            rows.append(AgentState(agent, spec, choice))
            continue
        account = ACCOUNTS[choice.account]
        if account.key_env and account.id not in keys:
            keys[account.id] = bool((secret or keychain.secret)(account.key_env, account.key_service))
        if account.check_login is not None and account.id not in logins:
            logins[account.id] = (login or login_problem)(account)
        rows.append(
            AgentState(
                agent,
                spec,
                choice,
                key=keys.get(account.id),
                consent=consent_problem(consent, choice.account, agent, where=choice.where),
                login=logins.get(account.id),
            )
        )
    return rows


def badge(profile: Profile, agent: str = "default", base_url: str = "") -> str:
    """Kurz, welches Modell gilt und wo es laeuft, etwa "gpt-oss:20b lokal" (fuer eine Statuszeile)."""
    try:
        choice = choose(profile.model_for(agent), base_url)
    except LlmError:
        return "Modell unklar"
    return f"{choice.name} lokal" if not choice.remote else f"{choice.name} über {choice.label}"


def read_protocol(path: Path | None = None) -> list[dict]:
    """Die Zeilen des Protokolls; unlesbare Zeilen fallen weg."""
    path = path or protocol_path()
    if not path.is_file():
        return []
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _day(entry: dict) -> str:
    try:
        return datetime.fromisoformat(entry["zeit"]).strftime("%d.%m.%Y")
    except (KeyError, TypeError, ValueError):
        return "?"


def usage_line(entries: list[dict], hint: bool = True) -> str:
    """Wie viel bisher hinausging, in einer Zeile; Versuche ohne Verbindung zaehlen nicht mit.

    ``hint`` nennt den Befehl fuer die einzelnen Anfragen (nicht in dessen eigener Ausgabe).
    """
    if not entries:
        return "Gesendet: noch nichts."
    sent = [entry for entry in entries if not entry.get(NOT_SENT)]
    if sent:
        chars = sum(entry.get("zeichen", 0) for entry in sent if isinstance(entry.get("zeichen"), int))
        count = len(sent)
        text = f"Gesendet seit {_day(sent[0])}: {count} {'Anfrage' if count == 1 else 'Anfragen'}, etwa {_number(chars)} Zeichen"
    else:
        text = "Gesendet: noch nichts"
    failed = len(entries) - len(sent)
    if failed:
        text += f"; {failed} {'Versuch' if failed == 1 else 'Versuche'} ohne Verbindung, nicht gesendet"
    return text + "." + (" Einzeln: python -m local_agents.llm protokoll" if hint else "")


def overview_lines(rows: list[AgentState], entries: list[dict]) -> list[str]:
    lines = ["Modell je Agent (Profil, Abschnitt [models]):"]
    width = max(len(row.agent) for row in rows) + 2
    for row in rows:
        shown = row.spec or f"{defaults.MODEL_NAME} (Standard)"
        if row.choice is None:
            state = f"nicht aufzulösen: {row.problem}"
        elif not row.choice.remote:
            state = "lokal"
        else:
            account = ACCOUNTS[row.choice.account]
            where = f" ({row.choice.where})" if row.choice.account == "ollama-fern" else ""
            parts = [f"außerhalb: {row.choice.label}{where}"]
            if row.key is not None:
                fix = f"fehlt (python -m local_agents.llm schluessel {account.id})"
                parts.append("Schlüssel: " + ("ja" if row.key else fix))
            elif row.login is not None:
                reason = " ".join(row.login.split()).rstrip(".")  # Grund und Abhilfe in einer Zeile
                parts.append("Anmeldung: " + (f"fehlt ({reason})" if row.login else "ja"))
            elif account.login:
                parts.append(f"Anmeldung: {account.login}")
            parts.append("freigegeben" if not row.consent else "nicht freigegeben")
            state = " · ".join(parts)
        lines.append(f"  {row.agent.ljust(width)}{shown}: {state}")
    if any(row.choice is not None and row.choice.remote and row.consent for row in rows):
        lines.append(f"Freigeben: {SETUP_COMMAND}")
    if only_local():
        lines.append(f"{ONLY_LOCAL_ENV}=1 ist gesetzt: Es läuft nur, was lokal ist.")
    lines.append(usage_line(entries))
    return lines


def _model_text(entry: dict) -> str:
    """Das Modell einer Protokollzeile, etwa „haiku → claude-haiku-5-5“, wenn der Kurzname aufgeloest wurde."""
    asked, used = entry.get("modell", "?"), entry.get(USED)
    return f"{asked} → {used}" if used else str(asked)


def protocol_lines(entries: list[dict], limit: int = 50) -> list[str]:
    """Die letzten Anfragen nach aussen, je eine Zeile, ohne Inhalte."""
    if not entries:
        return ["Noch keine Anfrage hat den Rechner verlassen."]
    lines = []
    for entry in entries[-limit:]:
        account = ACCOUNTS.get(str(entry.get("konto")))
        when = entry.get("zeit", "?")
        try:
            when = datetime.fromisoformat(when).strftime("%d.%m.%Y %H:%M")
        except (TypeError, ValueError):
            pass
        sent, back = (entry.get(key) if isinstance(entry.get(key), int) else 0 for key in ("zeichen", "antwort"))
        failed = f", Fehler {entry['fehler']}" if entry.get("fehler") else ""
        amount = "nicht gesendet (keine Verbindung)" if entry.get(NOT_SENT) else (
            f"{_number(sent)} Zeichen hin, {_number(back)} zurück"
        )
        lines.append(
            f"{when}  {entry.get('agent', '?')}  {account.label if account else entry.get('konto', '?')}  "
            f"{_model_text(entry)}  {amount}{failed}"
        )
    return lines + [usage_line(entries, hint=False)]


# --- Einrichten: Hinweis zeigen, Freigabe nur mit getipptem "ja"


def notice_text(account_id: str, agents: list[str], rows: list[AgentState], telegram: bool) -> str:
    """Der Hinweis vor der Freigabe: je Agent, was hinausgeht, dazu der Absatz zum Anbieter."""
    account = ACCOUNTS[account_id]
    models = {row.agent: row.choice.name for row in rows if row.choice is not None}
    where = _where(account_id, rows)
    place = account.label + (f" ({where})" if where != account.label else "")
    lines = [f"Was den Rechner verlässt, wenn diese Agenten über {place} laufen:", ""]
    for agent in agents:
        data = AGENT_CLASSES[agent]
        lines.append(f"{agent} ({data.label}), Modell {models.get(agent, '?')}")
        lines.append(f"  {data.detail}")
        lines += [f"  - {CLASSES[key].text}" for key in data.classes]
        lines.append("")
    lines.append(f"{account.label} (Stand {account.note.date}): {account.note.text}")
    lines.append(f"Quelle: {account.note.source}")
    lines.append("")
    lines.append(STAYS_LOCAL)
    if telegram and "scrum_master" in agents:
        lines.append(TELEGRAM_TOO)
    lines.append(ASK_FIRST)
    lines.append(
        "Jede Anfrage steht ohne Inhalte im Protokoll (python -m local_agents.llm protokoll). "
        f"Zurücknehmen: python -m local_agents.llm widerrufen {account.id}"
    )
    return "\n".join(lines)


def pick(answer: str, offered: list[str]) -> list[str] | None:
    """Die gewaehlten Agenten: Nummern, ein Paket oder Enter fuer alle; None, wenn unverstaendlich."""
    text = answer.strip()
    if not text:
        return list(offered)
    preset = next((name for name in PRESETS if name.casefold() == text.casefold()), None)
    if preset is not None:
        return [agent for agent in offered if agent in PRESETS[preset]]
    numbers = text.replace(",", " ").split()
    if not all(number.isdigit() and 1 <= int(number) <= len(offered) for number in numbers):
        return None
    chosen = {int(number) - 1 for number in numbers}
    return [agent for index, agent in enumerate(offered) if index in chosen]


def _where(account_id: str, rows: list[AgentState]) -> str:
    """Wohin die Anfragen dieses Kontos gehen (bei einem fremden Ollama der Rechner)."""
    return next(
        (row.choice.where for row in rows if row.choice is not None and row.choice.account == account_id),
        ACCOUNTS[account_id].label,
    )


def grant(
    consent: dict, account: str, agents: list[str], when: datetime, text_name: str, where: str = ""
) -> dict:
    """Die Freigabe mit diesem Konto um diese Agenten ergaenzt.

    Was schon freigegeben war, bleibt, wenn Fassung und Ort stimmen; zuruecknehmen
    geht nur mit ``widerrufen``. Andere Konten bleiben ebenso.
    """
    accounts = current_accounts(consent)
    where = where or ACCOUNTS[account].label
    accounts[account] = {
        "agenten": sorted(set(agents) | set(granted(accounts.get(account), where))),
        "datum": when.isoformat(timespec="seconds"),
        "hintergrund": False,
        "wo": where,
        "text": text_name,
    }
    return {
        "hinweis": f"Schreibt {SETUP_COMMAND}; nicht von Hand ändern.",
        "fassung": NOTICE_VERSION,
        "fingerabdruck": fingerprint(),
        "konten": accounts,
    }


def current_accounts(consent: dict) -> dict:
    """Die Konten einer Freigabe, wenn sie zur heutigen Fassung der Hinweise gehoert; sonst keine."""
    if consent.get("fassung") != NOTICE_VERSION or consent.get("fingerabdruck") != fingerprint():
        return {}
    accounts = consent.get("konten")
    return dict(accounts) if isinstance(accounts, dict) else {}


def granted(entry: object, where: str) -> list[str]:
    """Die Agenten eines Freigabe-Eintrags, wenn er fuer diesen Ort gilt; sonst keine."""
    if not isinstance(entry, dict) or entry.get("wo") != where or not isinstance(entry.get("agenten"), list):
        return []
    return [agent for agent in entry["agenten"] if isinstance(agent, str)]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".neu")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def setup(
    profile: Profile,
    ask: Callable[[str], str] = input,
    out: Callable[[str], None] = print,
    *,
    now: Callable[[], datetime] = datetime.now,
    consent_file: Path | None = None,
    secret: Callable[[str, str], str] | None = None,
    base_url: str = "",
    login: Callable[[Account], str] | None = None,
) -> int:
    """Fuehrt durch die Freigabe: Konten aus [models], Schluessel bzw. Anmeldung, Auswahl, Hinweis, getipptes "ja".

    Fehlt einem Konto Schluessel oder Anmeldung, steht das da, und die Freigabe
    geht fuer die anderen Konten weiter; der Exit-Code ist dann 1.
    """
    consent_file = consent_file or consent_path()
    rows = overview(profile, consent_file=consent_file, secret=secret, base_url=base_url, login=login)
    broken = [row for row in rows if row.choice is None]
    if broken:
        out("Erst die Einträge unter [models] klären:")
        out("\n".join(f"  {row.agent}: {row.problem}" for row in broken))
        return 1
    by_account: dict[str, list[str]] = {}
    for row in rows:
        if row.choice.remote:
            by_account.setdefault(row.choice.account, []).append(row.agent)
    if not by_account:
        out(
            "Laut Profil läuft jedes Modell lokal; es gibt nichts freizugeben. Ein Modell außerhalb steht unter "
            '[models], etwa fragen = "openai:gpt-5-mini" oder status = "gpt-oss:120b-cloud".'
        )
        return 0
    if only_local():
        out(f"Hinweis: {ONLY_LOCAL_ENV}=1 ist gesetzt; eine Freigabe greift erst ohne diesen Schalter.")
    missing = [ACCOUNTS[a] for a in by_account if any(r.key is False for r in rows if r.choice.account == a)]
    signed_out = {r.choice.account: r.login for r in rows if r.choice.account in by_account and r.login}
    for account in missing:
        out(f"Kein Schlüssel für {account.label}. Erst ablegen: python -m local_agents.llm schluessel {account.id}")
    for account_id, problem in signed_out.items():
        out(f"Die Anmeldung bei {ACCOUNTS[account_id].label} fehlt: {problem}")
    blocked = {account.id for account in missing} | set(signed_out)
    by_account = {account_id: agents for account_id, agents in by_account.items() if account_id not in blocked}
    if not by_account:
        return 1
    if blocked:
        skipped = ", ".join(ACCOUNTS[account_id].label for account_id in sorted(blocked))
        out(f"Übersprungen: {skipped}. Die anderen Konten jetzt freigeben, das übersprungene danach noch einmal.")
    consent = load_consent(consent_file)
    for account_id, offered in by_account.items():
        account = ACCOUNTS[account_id]
        out(f"\n{account.label}: Diese Agenten nutzen laut Profil ein Modell dort.")
        if account.login and account.check_login is None:
            out(f"Anmeldung: {account.login} (das prüft dieses Programm nicht).")
        for number, agent in enumerate(offered, start=1):
            row = next(row for row in rows if row.agent == agent)
            mark = "" if row.consent else ", schon freigegeben"
            out(f"  {number} {agent} ({AGENT_CLASSES[agent].label}): {row.choice.name}{mark}")
        chosen = pick(ask(f"Welche freigeben? Nummern, ein Paket ({', '.join(PRESETS)}) oder Enter für alle: "), offered)
        if not chosen:
            out("Nichts ausgewählt oder nicht verstanden; nichts freigegeben.")
            continue
        before = granted(current_accounts(consent).get(account_id), _where(account_id, rows))
        if PLANNER in chosen and FEEDBACK in offered and FEEDBACK not in chosen and FEEDBACK not in before:
            out(FEEDBACK_TOO)
        text = notice_text(account_id, chosen, rows, profile.telegram_enabled)
        out("\n" + text + "\n")
        if ask("Freigeben? Nur ein getipptes „ja“ gibt frei: ").strip().casefold() != "ja":
            out(f"Nicht freigegeben. Für {account.label} bleibt alles, wie es war.")
            continue
        when = now()
        text_file = consent_file.with_name(f"cloud-freigabe-{when:%Y%m%d-%H%M%S}-{account_id}-f{NOTICE_VERSION}.txt")
        _write(text_file, text + f"\n\nFreigegeben am {when:%d.%m.%Y %H:%M} für: {', '.join(chosen)}\n")
        consent = grant(consent, account_id, chosen, when, text_file.name, _where(account_id, rows))
        _write(consent_file, json.dumps(consent, ensure_ascii=False, indent=2) + "\n")
        out(f"Freigegeben für {account.label}: {', '.join(chosen)}.")
        kept = [agent for agent in consent["konten"][account_id]["agenten"] if agent not in chosen]
        if kept:
            out(
                f"Weiterhin freigegeben: {', '.join(kept)}. Einen zurücknehmen: "
                f"python -m local_agents.llm widerrufen {account_id} AGENT"
            )
        out(f"Gespeichert in {consent_file}, der gezeigte Hinweis in {text_file.name}.")
    return 1 if blocked else 0


def revoke(account_id: str = "", consent_file: Path | None = None, agent: str = "") -> str:
    """Nimmt die Freigabe zurueck: ganz, fuer ein Konto oder fuer einen Agenten eines Kontos.

    Die Textkopien bleiben als Beleg. Es gilt ab der naechsten Anfrage, auch in
    Diensten, die schon laufen (``CloudModel`` prueft vor jeder Anfrage).
    """
    consent_file = consent_file or consent_path()
    consent = load_consent(consent_file)
    if not consent:
        return "Es gibt keine Freigabe."
    if not account_id:
        consent_file.unlink()
        return (
            "Freigabe zurückgenommen: Ab jetzt geht keine Anfrage mehr an ein Modell außerhalb des Rechners, "
            f"auch nicht aus Diensten, die schon laufen, bis du neu freigibst. {MEASURING_EXCEPTION}"
        )
    if not isinstance(consent.get("konten"), dict) or account_id not in consent["konten"]:
        return f"Für {account_id} gibt es keine Freigabe."
    label = ACCOUNTS[account_id].label if account_id in ACCOUNTS else account_id
    entry = consent["konten"][account_id]
    if agent:
        agents = entry.get("agenten") if isinstance(entry, dict) else None
        if not isinstance(agents, list) or agent not in agents:
            return f"{agent} ist für {label} nicht freigegeben."
        agents.remove(agent)
    else:
        consent["konten"].pop(account_id)
    _write(consent_file, json.dumps(consent, ensure_ascii=False, indent=2) + "\n")
    what = f"{agent} über {label}" if agent else label
    return f"Freigabe für {what} zurückgenommen, ab der nächsten Anfrage, auch in laufenden Diensten."


def store_key(account_id: str, set_secret: Callable[[str], bool] | None = None) -> str:
    """Legt den Schluessel eines Kontos im Schluesselbund ab; ``security`` fragt verdeckt danach."""
    account = ACCOUNTS.get(account_id)
    if account is None or not account.key_env:
        keyed = ", ".join(a.id for a in ACCOUNTS.values() if a.key_env)
        raise LlmSetupError(f"Einen Schlüssel gibt es für: {keyed}.")
    if not (set_secret or keychain.set_secret)(account.key_service):
        raise LlmSetupError(f"security hat nichts abgelegt. Von Hand: {keychain.setup_command(account.key_service)}")
    return f"Schlüssel für {account.label} liegt im Schlüsselbund ({account.key_service})."


def sign_in(account_id: str, out: Callable[[str], None] = print) -> str:
    """Anmelden bei einem Abo: ChatGPT im Browser (Anmeldung im Schluesselbund); Claude meldet die CLI selbst an."""
    if account_id in ("claude", "claude-abo"):
        return (
            f"Die claude-CLI meldet sich selbst an: {claude_abo.LOGIN_COMMAND}\n"
            "Dieses Programm speichert dafür nichts; es prüft die Anmeldung mit claude auth status."
        )
    if account_id in ("chatgpt", "chatgpt-abo"):
        return chatgpt_abo.sign_in(out)
    raise LlmSetupError("Anmelden gibt es für: chatgpt, claude.")


def main(argv: list[str]) -> int:
    args = argv[1:]
    # Protokoll und Widerruf brauchen kein Profil: Ein kaputtes Profil soll das Zuruecknehmen nicht verhindern.
    if args == ["protokoll"]:
        print("\n".join(protocol_lines(read_protocol())))
        return 0
    if args and args[0] == "widerrufen" and len(args) <= 3:
        account, agent = (args[1:] + ["", ""])[:2]
        print(revoke(account, agent=agent))
        return 0
    if not args:
        print("\n".join(overview_lines(overview(load_profile()), read_protocol())))
        return 0
    if args[0] in ("einrichten", "schluessel", "anmelden") and not sys.stdin.isatty():
        print(f"{args[0]} läuft nur am Terminal: Es braucht deine Eingabe.", file=sys.stderr)
        return 1
    if args[0] == "anmelden" and len(args) == 2:
        print(sign_in(args[1]))
        return 0
    if args == ["einrichten"]:
        return setup(load_profile())
    if args[0] == "schluessel" and len(args) == 2:
        print(store_key(args[1]))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(guarded(main, sys.argv))
