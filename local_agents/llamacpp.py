"""Der eigene llama-server (llama.cpp): welche Modelle er gerade bietet und mit welchem Kontextfenster.

Der Server laedt beim Start genau ein Modell (``llama-server -hf REPO:QUANT --jinja
--port ...``); gebaut und gestartet wird er von Hand, nicht von diesem Projekt.
Seine Adresse steht in ``LLAMACPP_BASE_URL`` (agent.py), er laeuft nur auf diesem
Rechner (llm.choose). Im Profil steht ein Modell als ``llamacpp:NAME`` unter
[models]; NAME ist die Kennung, die der Server unter ``/v1/models`` nennt.

Hier wird nur gelesen (zwei GET-Anfragen mit kurzer Frist); laeuft der Server
nicht, gibt es keine Modelle und keinen Fehler fuer die Auswahl.
"""

import http.client
import json
import urllib.error
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from urllib.request import Request, urlopen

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
    aliases: tuple[str, ...] = ()  # weitere Namen, auf die der Server das Modell nennt


def root(base_url: str = "") -> str:
    """Die Adresse des Servers ohne den Pfad /v1."""
    return (base_url or defaults.LLAMACPP_BASE_URL).rstrip("/").removesuffix("/v1")


def api(path: str, base_url: str = "") -> dict:
    """GET auf den Server; jeder Fehler kommt als ``LlamaCppError`` heraus.

    Gefragt wird nur ein Server auf diesem Rechner: Zeigt die Adresse woandershin
    (oder ist sie unbrauchbar), geht keine Anfrage hinaus.
    """
    from local_agents.llm import is_loopback  # erst hier: llm baut auf diesem Modul auf

    url = root(base_url) + path
    try:
        host = urllib.parse.urlparse(url).hostname or ""
    except ValueError:
        host = ""
    if not is_loopback(host):
        raise LlamaCppError(f"Die Adresse des llama-servers zeigt nicht auf diesen Rechner: {url}")
    # Reihenfolge zaehlt: HTTPError ist ein URLError, URLError ein OSError.
    try:
        with urlopen(Request(url), timeout=TIMEOUT_SECONDS) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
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
        aliases = entry.get("aliases") if isinstance(entry.get("aliases"), list) else []
        found.append(
            LlamaModel(
                identifier,
                _number(meta.get("size")),
                _number(meta.get("n_params")),
                window,
                tuple(alias for alias in aliases if isinstance(alias, str)),
            )
        )
    return sorted(found, key=lambda model: model.id.casefold())
