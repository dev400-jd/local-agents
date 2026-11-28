"""ChatGPT ueber das eigene Abo: "Sign in with ChatGPT" mit dem Weg openai-chatgpt von Pydantic AI.

OpenAI erlaubt, den eigenen ChatGPT-Plan in Open-Source- und lokal betriebenen
Apps zu nutzen (README, Abschnitt "Cloud-Modelle und Abos"). Die Anfragen gehen
an die Responses-API von OpenAI, mit dem Zugangstoken der Anmeldung statt eines
API-Schluessels (``OpenAIChatGPTProvider``); Pydantic AI streamt dabei immer,
setzt ``store=false`` und laesst ``max_tokens`` und ``temperature`` weg.

Anmelden (``sign_in``, Aufruf ``python -m local_agents.llm anmelden chatgpt``):
Das Programm zeigt die Adresse der Anmeldung, oeffnet sie im Browser und wartet
auf die Rueckmeldung an ``127.0.0.1:1455``. Die Anmeldedaten liegen als ein
JSON-Eintrag im Schluesselbund (``local-agents-chatgpt``, ``keychain.write_item``).
Ein Refresh-Token gilt nur einmal: Erneuert Pydantic AI die Tokens, speichert
``KeychainCredentials.save`` den neuen Satz sofort.
"""

import json
import subprocess
import uuid
from collections.abc import Callable

import anyio
import anyio.to_thread
import httpx2
from openai import OpenAIError
from pydantic_ai.exceptions import ModelAuthenticationError, UserError
from pydantic_ai.models import Model
from pydantic_ai.providers.openai_chatgpt import (
    CredentialsRefreshError,
    OpenAIChatGPTCredentials,
    OpenAIChatGPTCredentialSource,
    OpenAIChatGPTOAuthFlow,
)

from local_agents import keychain

SERVICE = "local-agents-chatgpt"
APP_NAME = "local-agents"  # so steht die App in ChatGPT bei der Anmeldung und in der Liste der Apps
LOGIN_COMMAND = "python -m local_agents.llm anmelden chatgpt"
PROFILE_PREFIX = "openai-chatgpt"  # Vorsilbe des Modellprofils in Pydantic AI
SIGN_IN_TIMEOUT = 300.0  # Sekunden, die die Anmeldung auf den Browser wartet


class ChatGPTSignInMissing(ModelAuthenticationError, OpenAIError):
    """Im Schluesselbund liegt keine (lesbare) Anmeldung beim ChatGPT-Abo.

    Auch ein ``OpenAIError``: Das OpenAI-SDK reicht ihn dann unveraendert durch,
    statt ihn als Verbindungsfehler zu wiederholen.
    """

    def __init__(self, detail: str) -> None:
        super().__init__(PROFILE_PREFIX, detail)


class SignInError(Exception):
    """Die Anmeldung beim ChatGPT-Abo ist nicht zustande gekommen; der Text sagt, warum."""


def to_json(credentials: OpenAIChatGPTCredentials, host_id: str | None) -> str:
    """Alle Felder der Anmeldung als ein JSON-Text (so verlangt es Pydantic AI), dazu die Kennung dieser Installation."""
    return json.dumps({
        "client_id": credentials.client_id,
        "access_token": credentials.access_token,
        "refresh_token": credentials.refresh_token,
        "id_token": credentials.id_token,
        "scope": credentials.scope,
        "host_id": host_id,
    })  # fmt: skip


def from_json(text: str) -> tuple[OpenAIChatGPTCredentials, str | None]:
    """Anmeldung und Kennung der Installation aus dem JSON-Text; ValueError, wenn er nicht passt."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("kein JSON-Objekt")
    try:
        credentials = OpenAIChatGPTCredentials(
            client_id=data["client_id"],
            access_token=data["access_token"],
            refresh_token=data["refresh_token"],
            id_token=data.get("id_token"),
            scope=data.get("scope") or "",
        )
    except KeyError as exc:
        raise ValueError(f"es fehlt {exc}") from None
    if not all(isinstance(value, str) and value for value in (credentials.client_id, credentials.refresh_token)):
        raise ValueError("client_id oder refresh_token fehlt")
    host_id = data.get("host_id")
    return credentials, host_id if isinstance(host_id, str) else None


def stored(vault: keychain.Vault | None = None) -> tuple[OpenAIChatGPTCredentials, str | None] | None:
    """Die gespeicherte Anmeldung; None, wenn es keine gibt. ValueError oder KeychainError, wenn sie nicht lesbar ist."""
    text = keychain.read_item(SERVICE, vault)
    return None if text is None else from_json(text)


class KeychainCredentials(OpenAIChatGPTCredentialSource):
    """Die Anmeldung im Schluesselbund, fuer ``OpenAIChatGPTProvider(credential_source=...)``.

    ``load`` liest bei der ersten Anfrage und vor jedem Erneuern (ein anderer
    Prozess koennte schon erneuert haben), ``save`` schreibt jeden erneuerten Satz.
    Beides laeuft in einem Thread, weil macOS beim Zugriff nachfragen kann.
    """

    def __init__(self, vault: keychain.Vault | None = None) -> None:
        self.vault = vault
        self.host_id: str | None = None

    def _load(self) -> OpenAIChatGPTCredentials:
        try:
            found = stored(self.vault)
        except (ValueError, keychain.KeychainError) as exc:
            raise ChatGPTSignInMissing(f"Die Anmeldung im Schlüsselbund ist nicht lesbar ({exc}).") from None
        if found is None:
            raise ChatGPTSignInMissing("Im Schlüsselbund liegt keine Anmeldung beim ChatGPT-Abo.")
        credentials, self.host_id = found
        return credentials

    async def load(self) -> OpenAIChatGPTCredentials:
        return await anyio.to_thread.run_sync(self._load)

    async def save(self, credentials: OpenAIChatGPTCredentials) -> None:
        text = to_json(credentials, self.host_id)
        await anyio.to_thread.run_sync(lambda: keychain.write_item(SERVICE, text, self.vault))


def login_problem(vault: keychain.Vault | None = None) -> str:
    """Warum die Anmeldung beim ChatGPT-Abo fehlt, in der zweiten Zeile die Abhilfe; leer, wenn sie da ist
    und den Plan nutzen darf.

    Gibt der Schluesselbund den Eintrag nicht heraus, hilft neues Anmelden nicht (es registrierte die App
    ein zweites Mal); dann nennt es den Zugriff als Abhilfe.
    """
    try:
        found = stored(vault)
    except keychain.KeychainError as exc:
        return (
            f"der Schlüsselbund gibt die Anmeldung nicht heraus ({exc.reason}).\nDen Zugriff erlauben, wenn "
            f"macOS fragt, oder den Eintrag {SERVICE} in der Schlüsselbundverwaltung prüfen."
        )
    except ValueError as exc:
        return f"die gespeicherte Anmeldung ist nicht lesbar ({exc}).\nNeu anmelden mit: {LOGIN_COMMAND}"
    if found is None:
        return f"du bist nicht angemeldet.\nAnmelden mit: {LOGIN_COMMAND}"
    if not found[0].plan_usage_granted:
        return (
            "die Anmeldung erlaubt die Nutzung deines ChatGPT-Plans nicht.\n"
            f"Neu anmelden und die Nutzung erlauben: {LOGIN_COMMAND}"
        )
    return ""


def build(name: str, vault: keychain.Vault | None = None, http_client=None) -> Model:
    """Das Modell ``name`` ueber das ChatGPT-Abo; baut keine Verbindung auf.

    Den Schluesselbund liest es erst bei der ersten Anfrage. ``http_client`` ersetzt in Tests den Transport.
    """
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTProvider

    provider = OpenAIChatGPTProvider(credential_source=KeychainCredentials(vault), http_client=http_client)
    return OpenAIResponsesModel(name, provider=provider)


def context_window(name: str) -> int | None:
    """Kontextfenster laut Modellprofil von Pydantic AI; None, wenn unbekannt."""
    from pydantic_ai.models import infer_model_profile

    try:
        return infer_model_profile(f"{PROFILE_PREFIX}:{name}").get("context_window")
    except (ImportError, ValueError):
        return None


# --- Anmelden


def open_in_browser(url: str) -> None:
    """Oeffnet die Adresse im Standardbrowser (macOS ``open``); ohne Erfolg bleibt die gezeigte Adresse."""
    try:
        subprocess.run(["open", url], check=False, capture_output=True)
    except FileNotFoundError:
        pass


async def _wait(flow: OpenAIChatGPTOAuthFlow, timeout: float) -> OpenAIChatGPTCredentials:
    with anyio.fail_after(timeout):
        return await flow.exchange_code_from_callback()


def sign_in(
    out: Callable[[str], None] = print,
    open_url: Callable[[str], None] = open_in_browser,
    *,
    vault: keychain.Vault | None = None,
    flow_factory: Callable[..., OpenAIChatGPTOAuthFlow] = OpenAIChatGPTOAuthFlow,
    timeout: float = SIGN_IN_TIMEOUT,
) -> str:
    """Anmelden im Browser und die Anmeldung im Schluesselbund ablegen; der Abschlusstext.

    Eine fruehere Anmeldung liefert die Registrierung der App (``client_id``) und
    die Kennung dieser Installation, damit ChatGPT sie wiedererkennt. Gibt der
    Schluesselbund sie nicht heraus, bricht es ab, statt die App ein zweites Mal
    zu registrieren.
    """
    try:
        before = stored(vault)
    except ValueError:  # unlesbar: neu registrieren
        before = None
    except keychain.KeychainError as exc:
        raise SignInError(
            f"Der Schlüsselbund gibt die bisherige Anmeldung ({SERVICE}) nicht heraus ({exc.reason}). Den Zugriff "
            "erlauben, wenn macOS fragt, oder den Eintrag in der Schlüsselbundverwaltung prüfen. Nichts geändert."
        ) from None
    previous, host_id = before if before is not None else (None, None)
    host_id = host_id or uuid.uuid4().urn
    flow = flow_factory(app_name=APP_NAME, host_id=host_id, client_id=previous.client_id if previous else None)
    again = previous is not None and not previous.plan_usage_granted
    url = flow.authorization_url(extra_params={"prompt": "consent"} if again else None)
    out(f"Im Browser bei ChatGPT anmelden und erlauben, dass „{APP_NAME}“ deinen ChatGPT-Plan nutzt.")
    out(f"Öffnet sich kein Browser, diese Adresse öffnen:\n{url}")
    out(f"Warte auf die Anmeldung (höchstens {timeout / 60:.0f} Minuten, Abbruch mit Strg+C) ...")
    open_url(url)
    try:
        credentials = anyio.run(_wait, flow, timeout)
    except TimeoutError:
        raise SignInError(f"Keine Anmeldung innerhalb von {timeout / 60:.0f} Minuten; nichts gespeichert.") from None
    except OSError as exc:
        raise SignInError(
            f"Die Rückmeldung an 127.0.0.1:1455 lässt sich nicht empfangen ({exc}). Läuft dort schon eine "
            "Anmeldung, etwa die eines anderen Programms? Nichts gespeichert."
        ) from None
    except (UserError, CredentialsRefreshError) as exc:
        raise SignInError(f"Die Anmeldung ist nicht zustande gekommen ({exc}). Nichts gespeichert.") from None
    except httpx2.HTTPError as exc:  # Netz, Proxy oder VPN zwischen Python und auth.openai.com
        raise SignInError(
            f"OpenAI ist bei der Anmeldung nicht erreichbar ({type(exc).__name__}). Nichts gespeichert; Netz bzw. "
            f"Proxy prüfen und erneut anmelden: {LOGIN_COMMAND}"
        ) from None
    try:
        keychain.write_item(SERVICE, to_json(credentials, host_id), vault)
    except keychain.KeychainError as exc:
        raise SignInError(
            f"Angemeldet, aber der Schlüsselbund hat die Anmeldung nicht gespeichert ({exc.reason}). Den Zugriff "
            f"erlauben, wenn macOS fragt, und erneut anmelden: {LOGIN_COMMAND}"
        ) from None
    if not credentials.plan_usage_granted:
        raise SignInError(
            "Angemeldet, aber ohne Erlaubnis, deinen ChatGPT-Plan zu nutzen. Erneut anmelden und die Nutzung "
            f"erlauben: {LOGIN_COMMAND}"
        )
    return (
        f"Angemeldet beim ChatGPT-Abo. Die Anmeldung liegt im Schlüsselbund ({SERVICE}). Freigeben: "
        "python -m local_agents.llm einrichten"
    )
