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

import ipaddress
import os
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass

from pydantic_ai.models import Model

from local_agents import agent as defaults
from local_agents.agent import ollama_model
from local_agents.profile import ProfileError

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
            f"„{name}“ unter [models] ist mehrdeutig: ein Ollama-Modell oder der Anbieter „{prefix}“, "
            f"den dieses Projekt nicht anbindet (angebunden: {known}). "
            f"Ist das Ollama-Modell gemeint, „ollama:{name}“ eintragen."
        )
    return _ollama_choice(spec, name, base_url)


def is_remote(spec: str, base_url: str = "") -> bool:
    """Ob ein Eintrag den Rechner verlaesst; ein unklarer Eintrag gilt als ausserhalb."""
    try:
        return choose(spec, base_url).remote
    except LlmError:
        return True
