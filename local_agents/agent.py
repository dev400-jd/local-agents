"""Minimaler Agent: beantwortet Fragen zu Dateien eines Verzeichnisses.

Aufruf: python -m local_agents.agent "Frage" [Verzeichnis]

Das Modell laeuft lokal ueber Ollama, ausser ``[models]`` im Profil nennt ein
freigegebenes Modell ausserhalb des Rechners (llm.py) oder ein Modell im eigenen
llama-server (``llamacpp:NAME``); ``ollama_model`` und ``llamacpp_model`` bauen
die lokalen, alle Agenten bekommen ihr Modell ueber ``llm.model_for``. Der Agent hat
genau ein Werkzeug, ``read_file``, das auf das uebergebene Wurzelverzeichnis
beschraenkt ist.
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from pydantic_ai import Agent, ModelRetry, NativeOutput, RunContext
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.providers.openai import OpenAIProvider

from local_agents.runtime import run_model

MODEL_NAME = os.environ.get("LOCAL_AGENTS_MODEL", "gpt-oss:20b")
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1")
# Adresse des eigenen llama-servers (llama.cpp); er spricht die OpenAI-Schnittstelle unter /v1.
LLAMACPP_BASE_URL = os.environ.get("LLAMACPP_BASE_URL", "http://127.0.0.1:9931/v1")
# Kontextbudget ist 16K: Dateiinhalte werden gekuerzt, Antworten begrenzt.
MAX_FILE_CHARS = 8000
MAX_OUTPUT_TOKENS = 2048
# Niedriger Reasoning-Aufwand: Bei gpt-oss landen die englischen
# Zwischenueberlegungen sonst gelegentlich in der Antwort, und die Laeufe
# dauern zwei- bis dreimal so lange.
MODEL_SETTINGS = {"max_tokens": MAX_OUTPUT_TOKENS, "openai_reasoning_effort": "low"}
# Wie Agenten mit festem Antwortschema ihre Antwort abgeben:
# "tool"   = das Modell ruft ein Ausgabe-Werkzeug auf (Standard von Pydantic AI),
# "native" = Ollama erzwingt das Schema beim Erzeugen der Antwort.
# Gemessen mit gpt-oss:20b (README, Abschnitt "Stand"): kein Unterschied, der
# ueber die Schwankung von Lauf zu Lauf hinausgeht. Deshalb bleibt der Standard.
OUTPUT_MODE = os.environ.get("LOCAL_AGENTS_OUTPUT", "tool")

INSTRUCTIONS = (
    "Du beantwortest Fragen zu Dateien in einem Projektverzeichnis. "
    "Lies eine Datei mit read_file, bevor du etwas ueber ihren Inhalt sagst. "
    "Antworte knapp auf Deutsch."
)


@dataclass
class Deps:
    """Laufzeitabhaengigkeiten: das Verzeichnis, das der Agent lesen darf."""

    root: Path


def ollama_model(name: str = "") -> OpenAIChatModel:
    """Erzeugt ein Ollama-Modell; baut noch keine Verbindung auf.

    Ohne ``name`` ist es das Standardmodell. Aufgerufen nur von ``llm.model_for``:
    Dort steht, welches Modell ein Agent bekommt und ob es den Rechner verlaesst.
    """
    return OpenAIChatModel(name or MODEL_NAME, provider=OllamaProvider(base_url=OLLAMA_BASE_URL))


def llamacpp_model(name: str) -> OpenAIChatModel:
    """Erzeugt ein Modell im eigenen llama-server; baut noch keine Verbindung auf.

    Aufgerufen nur von ``llm.model_for``. Der Server braucht keinen Schluessel,
    die Bibliothek aber einen Wert; er laeuft nur auf diesem Rechner (llm.choose).
    """
    return OpenAIChatModel(name, provider=OpenAIProvider(base_url=LLAMACPP_BASE_URL, api_key="llamacpp"))


def structured(output_type):
    """Das Antwortschema eines Agenten in der eingestellten Ausgabeart (``OUTPUT_MODE``)."""
    if OUTPUT_MODE not in ("tool", "native"):
        raise ValueError(f"LOCAL_AGENTS_OUTPUT={OUTPUT_MODE!r} unbekannt. Erlaubt: tool, native.")
    return NativeOutput(output_type) if OUTPUT_MODE == "native" else output_type


def answer_with_notes(agent: Agent, question: str, deps, model) -> str:
    """Antwort des Modells, gefolgt von den Abschnitten in ``deps.notes``.

    ``deps.notes`` (Ueberschrift -> Zeilen) fuellen die Werkzeuge mit Text, den
    der Code formuliert. Er geht am Modell vorbei, weil kleine Modelle Listen
    beim Wiedergeben veraendern.
    """
    output = run_model(agent, question, model=model, deps=deps).output.rstrip()
    return output + format_notes(deps.notes)


def format_notes(notes: dict[str, list[str]]) -> str:
    """Die Abschnitte als Text, jeweils mit Leerzeile davor und fetter Ueberschrift."""
    return "".join(
        f"\n\n**{heading}**\n" + "\n".join(lines) for heading, lines in notes.items() if lines
    )


agent = Agent(
    name="datei",
    deps_type=Deps,
    instructions=INSTRUCTIONS,
    model_settings=MODEL_SETTINGS,
    retries=2,
)


@agent.tool
def read_file(ctx: RunContext[Deps], path: str) -> str:
    """Liest eine Textdatei relativ zum Projektverzeichnis.

    Args:
        path: Relativer Pfad, zum Beispiel "README.md".
    """
    root = ctx.deps.root.resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root):
        raise ModelRetry(f"{path} liegt ausserhalb des Projektverzeichnisses.")
    if not target.is_file():
        raise ModelRetry(f"{path} ist keine vorhandene Datei.")
    text = target.read_text(encoding="utf-8", errors="replace")
    if len(text) > MAX_FILE_CHARS:
        return text[:MAX_FILE_CHARS] + f"\n[gekuerzt: {len(text)} Zeichen insgesamt]"
    return text


def main(argv: list[str]) -> int:
    """Datei-Agent: beantwortet eine Frage zu den Dateien eines Verzeichnisses (Standard: das aktuelle)."""
    from local_agents.errors import wants_help  # erst hier: errors braucht die Modellschicht

    if wants_help(argv[1:], __doc__.split("\n\n")[1]):
        return 0
    if not 2 <= len(argv) <= 3:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    from local_agents import llm  # erst hier: llm baut auf diesem Modul auf
    from local_agents.profile import load_profile

    root = Path(argv[2]) if len(argv) == 3 else Path.cwd()
    result = run_model(agent, argv[1], model=llm.model_for(load_profile(), "datei"), deps=Deps(root=root))
    print(result.output)
    return 0


if __name__ == "__main__":
    from local_agents.errors import guarded

    sys.exit(guarded(main, sys.argv))
