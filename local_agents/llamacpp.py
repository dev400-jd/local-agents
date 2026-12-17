"""Der eigene llama-server (llama.cpp): welche Modelle er gerade bietet und mit welchem Kontextfenster.

Der Server laedt beim Start genau ein Modell (``llama-server -hf REPO:QUANT --jinja
--port ...``); gebaut und gestartet wird er von Hand, nicht von diesem Projekt.
Seine Adresse steht in ``LLAMACPP_BASE_URL`` (agent.py), er laeuft nur auf diesem
Rechner (llm.choose). Im Profil steht ein Modell als ``llamacpp:NAME`` unter
[models]; NAME ist die Kennung, die der Server unter ``/v1/models`` nennt.

Gelesen wird mit zwei GET-Anfragen und kurzer Frist; laeuft der Server nicht,
gibt es keine Modelle und keinen Fehler fuer die Auswahl. ``model`` baut das
Modell fuer die Agenten.

Beide Wege gehen direkt zum Server: ohne HTTP-Proxy aus der Umgebung oder den
Systemeinstellungen und nie zu einem anderen Rechner, auch nicht ueber eine
Weiterleitung. Sonst ginge „lokal“ samt Prompt durch einen Proxy.
"""

import http.client
import json
import urllib.error
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import httpx2
from pydantic_ai.models import create_async_httpx2_client
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from local_agents import agent as defaults

TIMEOUT_SECONDS = 3
Call = Callable[[str], dict]


class LlamaCppError(RuntimeError):
    """Der llama-server ist nicht erreichbar oder lieferte nichts Lesbares."""


@dataclass(frozen=True)
class LlamaModel:
    """Ein Modell, das der Server gerade bietet."""

    id: str
    size: int = 0  # Bytes
    parameters: int = 0  # Anzahl Parameter
    context: int | None = None  # eingestelltes Kontextfenster (-c) laut /props; None, wenn der Server es nicht nennt


class _NoRedirect(HTTPRedirectHandler):
    """Folgt keiner Weiterleitung; sie kommt als Fehler an."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = build_opener(ProxyHandler({}), _NoRedirect)  # leerer ProxyHandler: keine Proxys


def _own_machine(host: str) -> bool:
    from local_agents.llm import is_loopback  # erst hier: llm baut auf diesem Modul auf

    return is_loopback(host)


class _OwnMachineOnly(httpx2.AsyncHTTPTransport):
    """Ein Transport, der nur diesen Rechner erreicht. Mit eigenem Transport liest httpx auch keine Proxys."""

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if not _own_machine(request.url.host):
            raise httpx2.ConnectError(f"llama-server: nur dieser Rechner, nicht {request.url.host}", request=request)
        return await super().handle_async_request(request)


def _direct_client() -> httpx2.AsyncClient:
    return create_async_httpx2_client(transport=_OwnMachineOnly())


class _DirectProvider(OpenAIProvider):
    """OpenAIProvider mit dem direkten Weg. Der Client bleibt Sache des Providers: Nur dann ersetzt
    Pydantic AI ihn, wenn seine Ereignisschleife inzwischen geschlossen ist."""

    def _get_http_client(self, http_client, **kwargs):
        if http_client is not None:
            return super()._get_http_client(http_client, **kwargs)
        self._own_http_client = _direct_client()
        self._http_client_factory = _direct_client
        return self._own_http_client


def model(name: str) -> OpenAIChatModel:
    """Erzeugt ein Modell im eigenen llama-server; baut noch keine Verbindung auf.

    Aufgerufen nur von ``llm.model_for``. Der Server braucht keinen Schluessel,
    die Bibliothek aber einen Wert; er laeuft nur auf diesem Rechner (llm.choose).
    """
    provider = _DirectProvider(base_url=defaults.LLAMACPP_BASE_URL, api_key="llamacpp")
    return OpenAIChatModel(name, provider=provider)


def root(base_url: str = "") -> str:
    """Die Adresse des Servers ohne den Pfad /v1."""
    return (base_url or defaults.LLAMACPP_BASE_URL).rstrip("/").removesuffix("/v1")


def api(path: str, base_url: str = "") -> dict:
    """GET auf den Server; jeder Fehler kommt als ``LlamaCppError`` heraus.

    Gefragt wird nur ein Server auf diesem Rechner: Zeigt die Adresse woandershin
    (oder ist sie unbrauchbar), geht keine Anfrage hinaus.
    """
    url = root(base_url) + path
    try:
        host = urllib.parse.urlparse(url).hostname or ""
    except ValueError:
        host = ""
    if not _own_machine(host):
        raise LlamaCppError(f"Die Adresse des llama-servers zeigt nicht auf diesen Rechner: {url}")
    # Reihenfolge zaehlt: HTTPError ist ein URLError, URLError ein OSError.
    try:
        with _OPENER.open(Request(url), timeout=TIMEOUT_SECONDS) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        exc.close()
        raise LlamaCppError(f"llama-server meldet {exc.code} auf {path}") from exc
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise LlamaCppError(f"llama-server ist nicht erreichbar: {exc}") from exc
    try:
        data = json.loads(raw.decode())
    except ValueError as exc:
        raise LlamaCppError(f"llama-server lieferte keine lesbare Antwort ({path}).") from exc
    if not isinstance(data, dict):
        raise LlamaCppError(f"llama-server lieferte keine lesbare Antwort ({path}).")
    return data


def _number(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def context_tokens(call: Call | None = None) -> int | None:
    """Das Kontextfenster, mit dem der Server laeuft (``/props``); None, wenn er es nicht nennt oder nicht antwortet."""
    try:
        props = (call or api)("/props")
    except LlamaCppError:
        return None
    settings = props.get("default_generation_settings")
    window = _number(settings.get("n_ctx")) if isinstance(settings, dict) else 0
    return window or None


def served_names(call: Call | None = None) -> list[str]:
    """Kennungen und Aliasse der geladenen Modelle (nur ``/v1/models``); leer, wenn der Server nicht antwortet."""
    try:
        listed = (call or api)("/v1/models")
    except LlamaCppError:
        return []
    names: list[str] = []
    for entry in listed.get("data", []) if isinstance(listed.get("data"), list) else []:
        if isinstance(entry, dict):
            aliases = entry.get("aliases") if isinstance(entry.get("aliases"), list) else []
            names += [name for name in (entry.get("id"), *aliases) if isinstance(name, str) and name]
    return names


def models(call: Call | None = None) -> list[LlamaModel]:
    """Die Modelle laut ``/v1/models``; leer, wenn der Server nicht laeuft. Das Kontextfenster gilt fuer alle."""
    call = call or api
    try:
        listed = call("/v1/models")
    except LlamaCppError:
        return []
    window = context_tokens(call)
    found = []
    for entry in listed.get("data", []) if isinstance(listed.get("data"), list) else []:
        identifier = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(identifier, str) or not identifier:
            continue
        meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
        found.append(LlamaModel(identifier, _number(meta.get("size")), _number(meta.get("n_params")), window))
    return sorted(found, key=lambda model: model.id.casefold())
