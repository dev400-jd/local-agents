"""Modell je Agent waehlen: die lokalen Modelle (Ollama, dazu der eigene llama-server) und der Eintrag unter [models].

Grundlage fuer ``/model`` in der Sitzung (session.py) und fuer die Auswahl in
der Vollbild-Oberflaeche (tui.py).

Angeboten wird nur, was im lokalen Ollama liegt und Text schreibt, dazu die Modelle,
die der eigene llama-server (llama.cpp, ``llamacpp.py``) gerade bietet; sie stehen
als ``llamacpp:NAME`` da. Nicht angeboten werden keine reinen
Embedding-Modelle (etwa bge-m3), keine Modelle aus Ollama Cloud und nichts,
wenn ``OLLAMA_BASE_URL`` auf einen anderen Rechner zeigt. Ein Modell ausserhalb
des Rechners waehlt man hier nicht; das bleibt beim Profil und bei
``python -m local_agents.llm einrichten`` mit seiner Freigabe.

Geschrieben wird nur der Abschnitt ``[models]`` des Profils, Zeile fuer Zeile:
Kommentare, Reihenfolge und alle anderen Abschnitte bleiben, wie sie sind. Vor
dem Schreiben liest ``tomllib`` das Ergebnis; ergibt es nicht genau die
erwarteten Eintraege und sonst dieselben Daten, bleibt die Datei unveraendert.
"""

import dataclasses
import json
import os
import re
import stat
import tomllib
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from local_agents import agent as defaults
from local_agents import llamacpp, llm
from local_agents.context_window import Call, OllamaError, api, fixed_context
from local_agents.profile import MODEL_FALLBACKS, Profile, ProfileError, profile_path

DEFAULT = "default"  # Eintrag fuer alle Agenten ohne eigenen
STANDARD = "standard"  # als Modell: den eigenen Eintrag entfernen; als Agent: default
AGENTS = (DEFAULT, *llm.AGENT_CLASSES)
# Familien reiner Embedding-Modelle, falls Ollama keine Faehigkeiten nennt (aeltere Fassungen).
EMBEDDING_FAMILIES = frozenset({"bert", "nomic-bert"})
SECTION = "models"
_HEADER = re.compile(r"^\s*\[\s*models\s*\]\s*(?:#.*)?$")


class ChoiceError(ProfileError):
    """Die Auswahl geht nicht: Ollama auf einem anderen Rechner, Profil nicht sicher aenderbar."""


@dataclass(frozen=True)
class Installed:
    """Ein Modell im lokalen Ollama, mit dem, was fuer die Wahl zaehlt."""

    name: str
    size: int = 0  # Bytes auf der Platte
    parameters: str = ""  # etwa "20.9B"
    quantization: str = ""  # etwa "MXFP4"
    family: str = ""
    capabilities: tuple[str, ...] = ()  # laut /api/show; leer, wenn Ollama sie nicht nennt
    context: int | None = None  # im Modell festgelegtes Kontextfenster; None = Ollama waehlt es selbst
    remote: bool = False  # in `ollama list`, rechnet aber in Ollama Cloud (remote_host oder Cloud-Name)
    server: str = "ollama"  # "ollama" oder llm.LLAMACPP (eigener llama-server; dann heisst es "llamacpp:NAME")

    @property
    def local(self) -> bool:
        """Ob das Modell auf diesem Rechner rechnet; nur solche stehen zur Wahl."""
        return not self.remote

    @property
    def usable(self) -> bool:
        """Ob das Modell Text schreibt und damit einem Agenten dienen kann."""
        if self.capabilities:
            return "completion" in self.capabilities
        return self.family not in EMBEDDING_FAMILIES

    @property
    def tools(self) -> bool:
        """Ob das Modell laut Ollama Werkzeuge aufruft; ohne Angabe von Ollama gilt es als ja."""
        return not self.capabilities or "tools" in self.capabilities

    @property
    def detail(self) -> str:
        """Kurz, was es ist: Groesse, Quantisierung, Platz, Kontext; etwa "20.9B · MXFP4 · 13,8 GB · Kontext 16K"."""
        parts = [part for part in (self.parameters, self.quantization) if part]
        if self.size:
            parts.append(f"{self.size / 1e9:.1f} GB".replace(".", ","))
        if self.context:
            parts.append(f"Kontext {round(self.context / 1024)}K")
        if not self.tools:
            parts.append("ohne Werkzeuge")
        return " · ".join(parts)


def ollama_host(base_url: str = "") -> str:
    return urllib.parse.urlparse(base_url or defaults.OLLAMA_BASE_URL).hostname or ""


def local_ollama(base_url: str = "") -> bool:
    """Ob Ollama auf diesem Rechner laeuft (``OLLAMA_BASE_URL`` zeigt auf localhost)."""
    return llm.is_loopback(ollama_host(base_url))


def installed_models(call: Call = api, base_url: str = "") -> list[Installed]:
    """Die Modelle in ``ollama list``, nach Namen sortiert; ``usable`` sagt, welche Text schreiben, ``local``,
    welche hier rechnen. Zur Wahl stehen nur Modelle mit beidem (``choosable``).

    Fragt Ollama (``/api/tags``, dann ``/api/show`` je lokalem Modell); kein Modell
    wird dafuer geladen. Ein Modell aus Ollama Cloud (``remote_host`` oder ein
    Cloud-Name) bleibt in der Liste, als ``remote`` markiert, damit ein getippter
    Name als „ausserhalb“ erkannt wird statt als „nicht installiert“. Zeigt
    ``OLLAMA_BASE_URL`` auf einen anderen Rechner, gibt es nichts zu waehlen
    (ChoiceError). Ist Ollama aus, kommt OllamaError.
    """
    if not local_ollama(base_url):
        raise ChoiceError(
            f"Ollama läuft laut OLLAMA_BASE_URL auf einem anderen Rechner ({ollama_host(base_url) or base_url}). "
            "Hier wählst du nur lokale Modelle; ein Modell dort steht von Hand unter [models] und braucht eine "
            f"Freigabe ({llm.SETUP_COMMAND})."
        )
    found = []
    for entry in call("/api/tags", None).get("models", []):
        name = entry.get("name") or entry.get("model") if isinstance(entry, dict) else None
        if not isinstance(name, str) or not name:
            continue
        if entry.get("remote_host") or llm.is_cloud_name(name):
            found.append(Installed(name, remote=True))  # nach Faehigkeiten fragt es nicht: waehlbar ist es ohnehin nicht
            continue
        try:
            shown = call("/api/show", {"model": name})
        except OllamaError:
            shown = {}
        details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
        capabilities = shown.get("capabilities") if isinstance(shown.get("capabilities"), list) else []
        size = entry.get("size")
        found.append(
            Installed(
                name,
                size if isinstance(size, int) and not isinstance(size, bool) else 0,
                str(details.get("parameter_size") or ""),
                str(details.get("quantization_level") or ""),
                str(details.get("family") or ""),
                tuple(str(capability) for capability in capabilities),
                fixed_context(name, lambda path, payload: shown) if shown else None,
            )
        )
    return sorted(found, key=lambda model: model.name.casefold())


def llamacpp_installed(models: list[llamacpp.LlamaModel]) -> list[Installed]:
    """Die Modelle des llama-servers als Auswahl, mit Namen ``llamacpp:KENNUNG`` (so steht es auch im Profil)."""
    return [
        Installed(
            f"{llm.LLAMACPP}:{model.id}",
            model.size,
            f"{model.parameters / 1e9:.1f}B" if model.parameters else "",
            "",
            "",
            (),
            model.context,
            False,
            llm.LLAMACPP,
        )
        for model in models
    ]


class Available(list):
    """Die Auswahl aus ``available_models``; ``ollama_problem`` sagt, warum Ollama fehlt (leer: es hat geantwortet)."""

    ollama_problem: str = ""


def available_models(
    call: Call = api, base_url: str = "", llama: Callable[[], list[llamacpp.LlamaModel]] = llamacpp.models
) -> Available:
    """Alles, was zur Wahl steht: die Modelle in Ollama und die im llama-server, zusammen nach Namen sortiert.

    Ein Weg, der nicht antwortet, fehlt einfach (der llama-server laeuft oft nicht);
    nur wenn beide nichts bieten, kommt der Fehler von Ollama (OllamaError, ChoiceError).
    """
    try:
        found = installed_models(call, base_url)
        error = None
    except (OllamaError, ChoiceError) as exc:
        found, error = [], exc
    served = llamacpp_installed(llama())
    if error is not None and not served:
        raise error
    listed = Available(sorted(found + served, key=lambda model: model.name.casefold()))
    listed.ollama_problem = "" if error is None else str(error)
    return listed


def choosable(installed: list[Installed]) -> list[Installed]:
    """Was zur Wahl steht: lokal und schreibt Text."""
    return [model for model in installed if model.local and model.usable]


def ollama_match(name: str, installed: list[Installed]) -> Installed | None:
    """Das installierte Modell zu einem Ollama-Namen, wie Ollama ihn aufloest: genau, sonst ohne Ruecksicht
    auf Schreibung, und ohne Tag ist es ``NAME:latest``. Eine Vorsilbe ``ollama:`` nimmt es nicht weg."""
    exact = next((model for model in installed if model.name == name), None)
    if exact is not None or not name:
        return exact
    wanted = name.casefold() if ":" in name else f"{name}:latest".casefold()
    return next((model for model in installed if model.name.casefold() == wanted), None)


def find_installed(word: str, installed: list[Installed]) -> Installed | None:
    """Das installierte Modell zu einem getippten Namen: zuerst der ganze Name (auch ein Modell, das
    wirklich „ollama:v1“ heisst), dann ohne die Vorsilbe ``ollama:`` wie im Profil (llm.choose)."""
    word = word.strip()
    found = ollama_match(word, installed)
    if found is None and word.startswith("ollama:"):
        found = ollama_match(word.removeprefix("ollama:"), installed)
    if found is None and not word.startswith(f"{llm.LLAMACPP}:"):  # die Kennung des llama-servers auch ohne Vorsilbe
        found = next((model for model in installed if model.name == f"{llm.LLAMACPP}:{word}"), None)
    return found


def outside(word: str) -> str:
    """Wohin ein getippter Name fuehrt, wenn er den Rechner verlaesst (ein Anbieter, Ollama Cloud); leer sonst."""
    name = word.strip()
    prefix, colon, _ = name.partition(":")
    if colon and prefix in llm.PREFIXES:
        return llm.PREFIXES[prefix].label
    return "Ollama Cloud" if llm.is_cloud_name(name.removeprefix("ollama:")) else ""  # Schreibung egal, wie bei Ollama


def installed_for(spec: str, installed: list[Installed]) -> Installed | None:
    """Das Modell in der Auswahl zu einem Eintrag aus [models]; None, wenn es ausserhalb laeuft, unklar ist oder fehlt."""
    try:
        choice = llm.choose(spec)
    except llm.LlmError:
        return None
    if choice.remote:
        return None
    if choice.server == llm.LLAMACPP:
        return next((model for model in installed if model.name == f"{llm.LLAMACPP}:{choice.name}"), None)
    return ollama_match(choice.name, installed)


def spec_for(name: str) -> str:
    """Der Eintrag unter [models] fuer ein lokales Modell; ``ollama:NAME``, wo der Ollama-Name wie ein Anbieter aussieht."""
    if name.startswith(f"{llm.LLAMACPP}:"):
        return name  # ein Modell des llama-servers heisst schon so, wie es im Profil steht
    try:
        choice = llm.choose(name, "http://127.0.0.1:11434")
    except llm.LlmError:
        return f"ollama:{name}"
    return name if not choice.remote and choice.name == name else f"ollama:{name}"


def find_agent(word: str) -> str | None:
    """Der Agent zu einem getippten Namen: ein Schluessel aus llm.AGENT_CLASSES, dazu default (auch: standard)."""
    key = word.strip().casefold()
    if key in (DEFAULT, STANDARD):
        return DEFAULT
    return key if key in llm.AGENT_CLASSES else None


# --- Wer welches Modell nutzt


@dataclass(frozen=True)
class Assignment:
    """Eine Zeile der Auswahl: welches Modell fuer einen Agenten gilt und woher."""

    agent: str
    own: str  # eigener Eintrag unter [models]; leer = keiner
    spec: str  # was gilt; leer = Standardmodell aus dem Code
    source: str  # "eigener Eintrag", "Standard", "wie planner", "aus dem Code"

    @property
    def label(self) -> str:
        return "Standard für alle Agenten" if self.agent == DEFAULT else llm.AGENT_CLASSES[self.agent].label

    @property
    def name(self) -> str:
        """Der Modellname, der gilt (beim Anbieter bzw. in Ollama); ein unklarer Eintrag so, wie er dasteht."""
        try:
            return llm.choose(self.spec).name
        except llm.LlmError:
            return self.spec

    @property
    def remote(self) -> bool:
        return llm.is_remote(self.spec)

    def installed(self, installed: list[Installed]) -> Installed | None:
        """Das installierte Modell, das fuer diesen Agenten gilt; None, wenn es ausserhalb laeuft oder fehlt."""
        return installed_for(self.spec, installed)


def assignments(profile: Profile) -> list[Assignment]:
    """Je Agent (zuerst default) der eigene Eintrag und was gilt."""
    models = profile.models
    default = models.get(DEFAULT, "")
    rows = [Assignment(DEFAULT, default, default, "eigener Eintrag" if default else "aus dem Code")]
    for agent in llm.AGENT_CLASSES:
        own = models.get(agent, "")
        fallback = MODEL_FALLBACKS.get(agent, "")
        if own:
            source = "eigener Eintrag"
        elif fallback and models.get(fallback):
            source = f"wie {fallback}"
        else:
            source = "Standard"
        rows.append(Assignment(agent, own, profile.model_for(agent), source))
    return rows


def standard_name(profile: Profile, agent: str) -> str:
    """Welches Modell fuer ``agent`` gaelte, wenn er keinen eigenen Eintrag haette (bei default: das aus dem Code)."""
    models = {key: value for key, value in profile.models.items() if key != agent}
    return Assignment(agent, "", dataclasses.replace(profile, models=models).model_for(agent), "").name


def followers(profile: Profile, agent: str) -> list[str]:
    """Agenten ohne eigenen Eintrag, die dem Eintrag von ``agent`` folgen (bei default: alle ohne eigenen)."""
    found = []
    for row in assignments(profile):
        if row.agent == DEFAULT or row.own:
            continue
        fallback = MODEL_FALLBACKS.get(row.agent, "")
        follows = fallback if fallback and profile.models.get(fallback) else DEFAULT
        if follows == agent:
            found.append(row.agent)
    return found


# --- Den Eintrag im Profil aendern


def _key_pattern(agent: str) -> re.Pattern[str]:
    key = re.escape(agent)
    return re.compile(
        rf"^(?P<head>[ \t]*(?:{key}|\"{key}\"|'{key}')[ \t]*=[ \t]*)"
        r"(?P<value>\"(?:[^\"\\\r\n]|\\.)*\"|'[^'\r\n]*')?"
        r"(?P<rest>[^\r\n]*)(?P<eol>\r?\n?)$"
    )


def _lines(text: str) -> list[str]:
    """Die Zeilen mit ihrem Zeilenende, getrennt nur an \\n wie in TOML.

    ``str.splitlines`` trennte auch an U+0085, U+2028 und U+2029, die in TOML
    mitten in einem Kommentar stehen duerfen; ein Teil des Kommentars saehe dann
    aus wie ein Eintrag.
    """
    return re.findall(r"[^\n]*\n|[^\n]+\Z", text)


def _parse(text: str, path: Path) -> dict:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"{path}: {exc}") from exc


def edited(text: str, agent: str, spec: str) -> str:
    """Der Text des Profils mit dem neuen Eintrag fuer ``agent`` (leer: ohne ihn); nur der Abschnitt [models] aendert sich."""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = _lines(text)
    value = json.dumps(spec, ensure_ascii=False)  # ein JSON-Text ist auch ein gueltiger TOML-Text
    header = next((index for index, line in enumerate(lines) if _HEADER.match(line.rstrip("\r\n"))), None)
    if header is None:
        if not spec:
            return text
        if text and not text.endswith("\n"):
            text += newline
        return text + (newline if text.strip() else "") + f"[{SECTION}]{newline}{agent} = {value}{newline}"
    end = next((index for index in range(header + 1, len(lines)) if lines[index].lstrip().startswith("[")), len(lines))
    pattern = _key_pattern(agent)
    keys = re.compile(r"^[ \t]*[A-Za-z0-9_\-\"']+[ \t]*=")
    found = [index for index in range(header + 1, end) if pattern.match(lines[index])]
    if not spec:
        return "".join(line for index, line in enumerate(lines) if index not in found)
    if found:
        index = found[0]
        match = pattern.match(lines[index])
        rest = match["rest"] if match["value"] is not None else ""
        if rest and not rest.lstrip().startswith("#"):
            rest = ""
        lines[index] = f"{match['head']}{value}{rest}{match['eol'] or newline}"
        return "".join(line for position, line in enumerate(lines) if position == index or position not in found)
    last = max((index for index in range(header + 1, end) if keys.match(lines[index])), default=header)
    if not lines[last].endswith("\n"):
        lines[last] += newline
    lines.insert(last + 1, f"{agent} = {value}{newline}")
    return "".join(lines)


def _read(target: Path, path: Path) -> str:
    """Der Text des Profils; was sich nicht lesen laesst, ist ein ProfileError mit Grund (nie ein Absturz der Oberflaeche)."""
    try:
        return target.read_bytes().decode("utf-8")  # Bytes: Zeilenenden bleiben, wie sie sind
    except UnicodeDecodeError as exc:
        raise ProfileError(
            f"{path}: Die Datei ist nicht in UTF-8 gespeichert (Byte {exc.start}); bitte im Editor als UTF-8 speichern."
        ) from exc
    except OSError as exc:
        raise ProfileError(f"{path}: Die Datei lässt sich nicht lesen ({exc.strerror or exc}).") from exc


def read_models(path: Path | None = None) -> dict[str, str]:
    """Die Eintraege unter [models], wie sie jetzt in der Datei stehen (wie load_profile); ohne Datei keine."""
    path = (path or profile_path()).expanduser()
    target = path.resolve() if path.is_symlink() else path
    if not target.is_file():
        return {}
    models = _parse(_read(target, path), path).get(SECTION, {})
    return {str(key): str(value) for key, value in models.items()} if isinstance(models, dict) else {}


def write_model(agent: str, spec: str, path: Path | None = None) -> dict[str, str]:
    """Setzt den Eintrag von ``agent`` unter [models] (leeres ``spec``: entfernt ihn); siehe ``write_models``."""
    return write_models({agent: spec}, path)


def write_models(changes: dict[str, str], path: Path | None = None) -> dict[str, str]:
    """Setzt Eintraege unter [models] (je Agent ein ``spec``; leer: entfernt ihn), alle in einem Schreibvorgang,
    und gibt die Eintraege danach zurueck.

    Die Datei aendert sich nur, wenn die Gegenprobe stimmt: dieselben Daten wie
    vorher, nur diese Eintraege anders. Geschrieben wird ueber eine
    Zwischendatei (nie halb), mit den Rechten der alten Datei; eine neue Datei
    bekommt nur Lese- und Schreibrecht fuer dich, denn das Profil enthaelt
    Kundennamen.
    """
    path = (path or profile_path()).expanduser()
    target = path.resolve() if path.is_symlink() else path
    exists = target.is_file()
    text = _read(target, path) if exists else ""
    before = _parse(text, path)
    after_text = text
    for agent, spec in changes.items():
        after_text = edited(after_text, agent, spec)
    try:
        after = tomllib.loads(after_text) if after_text != text else before
    except tomllib.TOMLDecodeError:
        after = None  # etwa [models] als Punkt-Schluessel an anderer Stelle: dann lieber von Hand
    expected = dict(before.get(SECTION, {})) if isinstance(before.get(SECTION, {}), dict) else None
    if expected is not None:
        for agent, spec in changes.items():
            if spec:
                expected[agent] = spec
            else:
                expected.pop(agent, None)
    rest_before = {key: value for key, value in before.items() if key != SECTION}
    rest_after = {key: value for key, value in (after or {}).items() if key != SECTION}
    if after is None or expected is None or after.get(SECTION, {}) != expected or rest_before != rest_after:
        lines = [f'{agent} = "{spec}"' for agent, spec in changes.items() if spec]
        removed = [agent for agent, spec in changes.items() if not spec]
        if removed:
            lines.append(f"die Zeilen {', '.join(removed)} entfernen" if len(removed) > 1 else f"die Zeile {removed[0]} = … entfernen")
        raise ChoiceError(
            f"{path}: Der Abschnitt [models] lässt sich nicht sicher ändern. Bitte von Hand: unter [models] {'; '.join(lines)}."
        )
    if after_text != text:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".neu")
        try:
            # Von Anfang an nur fuer dich lesbar (das Profil enthaelt Kundennamen), dann die Rechte der alten Datei.
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "wb") as file:
                file.write(after_text.encode("utf-8"))
            os.chmod(temporary, stat.S_IMODE(target.stat().st_mode) if exists else 0o600)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    return {str(key): str(value) for key, value in after.get(SECTION, {}).items()}  # wie load_profile


def short_path(path: Path) -> str:
    """Ein Pfad mit ~ fuer das eigene Verzeichnis, zum Anzeigen."""
    home = str(Path.home())
    text = str(path)
    return "~" + text[len(home):] if text == home or text.startswith(home + os.sep) else text


Loader = Callable[[], list[Installed]]  # Standard der Oberflaechen: available_models
