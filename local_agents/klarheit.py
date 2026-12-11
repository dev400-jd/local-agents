"""Klarheitstool, Stufe 1: aus der Aufnahme eines Kundengespraechs ein Transkript mit Zeitmarken.

Ein Lauf ist die Verarbeitung eines Gespraechs. Jeder Lauf hat einen eigenen
Ordner ``<daten>/<lauf-id>/``. ``<daten>`` ist LOCAL_AGENTS_KLARHEIT_DIR, sonst
~/.local/share/local-agents/klarheit. Die Lauf-id ist ein Zeitstempel
(JJJJMMTT-HHMMSS, bei Gleichstand mit Zusatz "-2", "-3", ...); Kundendaten
stehen nie im Ordnernamen. Im Ordner liegen:

  lauf.json        Kunde, Gespraechsart, Einwilligung, Herkunft der Datei, Status, Fristen
  quelle/          die Aufnahme oder das WebVTT, hierher verschoben (nicht kopiert)
  segmente.jsonl   das Transkript, eine Zeile je Segment (siehe transcript.py)
  transkript.md    dasselbe zum Lesen, mit Zeitmarken und Hinweisen

Daneben liegt protokoll.jsonl: je Loeschung eine Zeile ohne Inhalt (Lauf-id,
was, wann, Grund Frist oder Befehl).

Die Einwilligung ist Pflicht: Ohne sie entsteht kein Lauf und kein Transkript.
Sie ist eine Selbstauskunft (am, durch, Form), die der Code nicht pruefen kann;
sie muss alle Beteiligten umfassen, auch Kollegen.

Aufruf:
  python -m local_agents.klarheit transkript <datei> [--kunde TEXT] [--art beratungsgespraech|vorqualifizierung]
      [--einwilligung-am JJJJ-MM-TT --einwilligung-durch TEXT --einwilligung-form TEXT]
                                         neuer Lauf: Datei (Audio oder .vtt) verschieben und transkribieren
  python -m local_agents.klarheit transkript <lauf-id>    einen abgebrochenen Lauf fortsetzen
  python -m local_agents.klarheit liste                   alle Laeufe mit Status und Fristen
  python -m local_agents.klarheit loeschen <lauf-id> [--nur-audio] [--ja]
                                         den ganzen Lauf oder nur die Aufnahme loeschen
  python -m local_agents.klarheit einrichten              Voraussetzungen pruefen

Ohne --art gilt beratungsgespraech. Im Terminal fragt ``transkript`` immer
nach der Einwilligung (nur j oder ja gilt): Stehen am, durch und Form als
Optionen da, zeigt es sie und fragt, ob sie fuer dieses Gespraech gelten;
sonst fragt es, ob alle zugestimmt haben, und danach nach dem, was fehlt.
Ohne --kunde fragt es nach dem Kunden (Enter = ohne). Ohne Terminal geht es
nur mit allen drei Optionen, dann ohne Frage. ``loeschen`` fragt im Terminal
nach; ohne Terminal nur mit --ja.

Rueckgabe: 0 = erledigt, 1 = Fehler oder nicht ausgefuehrt (keine Einwilligung,
keine Bestaetigung), 2 = falscher Aufruf.

Der Ablauf:
1. Faelliges loeschen (Code): Jeder Aufruf loescht zuerst, was ueber der Frist
   ist: die Aufnahme nach ``audio_bis``, den ganzen Lauf nach
   ``transkript_bis``, je mit einer Zeile in protokoll.jsonl. Einen Lauf mit
   unlesbarer lauf.json loescht nur ``loeschen``.
2. Datei pruefen (Code): Verknuepfungen, Dokumente und Dateien im Daten-Ordner
   werden abgelehnt.
3. Einwilligung (Mensch): im Terminal bestaetigen, ohne Terminal als Optionen.
4. Inhalt pruefen (Code): Ein .vtt muss sich lesen lassen und Text haben,
   eine Aufnahme muss Ton enthalten (``listen.probe_audio``, liest nur).
   Sonst entsteht kein Lauf, und die Datei bleibt, wo sie ist.
5. Lauf anlegen (Code): lauf.json mit Status ``angelegt`` und Fristen aus
   ``[klarheit]`` im Profil (audio_tage, transkript_tage), dann die Datei
   nach quelle/ verschieben; der Ursprung steht in lauf.json.
6. Erkennen (Modell, Whisper lokal): Eine Aufnahme erkennt
   ``listen.transcribe_file`` mit VAD; die Umwandlung in WAV entsteht im
   Lauf-Ordner und wird gleich geloescht. Ein .vtt liest ``transcript.read_vtt``.
7. Ablegen (Code): ``transcript.check`` markiert Wiederholungen, Luecken,
   Floskeln und unsichere Zeitmarken; segmente.jsonl und transkript.md entstehen, Status
   ``transkribiert``. Scheitert etwas, steht der Lauf auf ``fehler`` mit
   Grund; die Datei bleibt im Lauf-Ordner, und ``transkript <lauf-id>`` setzt
   fort, ohne neue Einwilligung (die steht im Lauf). Hilft ein neuer Versuch
   nicht (keine Rede erkannt), nennt die Ausgabe, wie die Datei zurueckkommt.

Kein Sprachmodell, kein Miro, nichts verlaesst den Rechner. Nur Whisper- und
VAD-Modell werden beim ersten Gebrauch einmalig heruntergeladen.
"""

import errno
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import partial
from importlib.util import find_spec
from pathlib import Path

from local_agents import listen, transcript
from local_agents.klarheit_catalog import CONVERSATION_TYPES, CatalogError, load_catalog
from local_agents.listen import ListenError
from local_agents.profile import Profile, ProfileError, load_profile
from local_agents.transcript import Segment, TranscriptError

ENV = "LOCAL_AGENTS_KLARHEIT_DIR"
DEFAULT_DATA_DIR = Path.home() / ".local" / "share" / "local-agents" / "klarheit"
COMMAND = "python -m local_agents.klarheit"

SCHEMA_VERSION = 1
RUN_FILE = "lauf.json"
SOURCE_DIR = "quelle"
SEGMENTS_FILE = "segmente.jsonl"
TRANSCRIPT_FILE = "transkript.md"
LOG_FILE = "protokoll.jsonl"  # im Daten-Ordner, neben den Laeufen
# Uebrig gebliebene Umwandlungen (listen.load_audio mit workdir); geloescht wie die Aufnahme.
CONVERSION_GLOB = "local-agents-ton-*"
RUN_ID = re.compile(r"\d{8}-\d{6}(-\d+)?")
ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")  # so schreibt create_run die Fristen; nur so vergleichen sie sich als Text

CREATED, TRANSCRIBED, FAILED = "angelegt", "transkribiert", "fehler"
AUDIO, VTT = "audio", "vtt"
DEFAULT_TYPE = "beratungsgespraech"
TYPE_LABELS = {"vorqualifizierung": "Vorqualifizierung", "beratungsgespraech": "Beratungsgespräch"}
# Endungen, die sicher keine Aufnahme sind; alles andere probiert afconvert (die Endung zaehlt sonst nicht).
NOT_AUDIO = (".txt", ".md", ".json", ".jsonl", ".csv", ".doc", ".docx", ".pdf", ".ppt", ".pptx", ".xls", ".xlsx")

# Fortschritt der Erkennung: eine Zeile je so viel erkanntem Ton, nicht je Segment.
PROGRESS_STEP_MS = 5 * 60_000

YES = ("j", "ja")
CONSENT_QUESTION = (
    "Haben alle Beteiligten, auch Kollegen, der Aufnahme und der lokalen Auswertung zugestimmt? (j/n) "
)
CUSTOMER_QUESTION = "Kunde (Enter = ohne): "
CONSENT_FLAGS = ("--einwilligung-am", "--einwilligung-durch", "--einwilligung-form")
NOTHING_CREATED = "Nichts angelegt, die Datei bleibt, wo sie ist."
NO_CONSENT = f"Ohne Einwilligung kein Transkript. {NOTHING_CREATED}"
NO_TERMINAL_CONSENT = (
    "Ohne Terminal braucht ein neuer Lauf die Einwilligung als Optionen: "
    f"--einwilligung-am JJJJ-MM-TT --einwilligung-durch TEXT --einwilligung-form TEXT.\n{NOTHING_CREATED}"
)

# Befehle: (Zahl der Argumente, Optionen mit Wert, Schalter)
COMMANDS = {
    "transkript": (1, ("--kunde", "--art", *CONSENT_FLAGS), ()),
    "liste": (0, (), ()),
    "loeschen": (1, (), ("--nur-audio", "--ja")),
    "einrichten": (0, (), ()),
}

Ask = Callable[[str], str]
Out = Callable[[str], None]


class KlarheitError(RuntimeError):
    """Ein Lauf laesst sich nicht anlegen, finden, lesen oder loeschen; der Text sagt, was zu tun ist."""


class _Usage(ValueError):
    """Falscher Aufruf; der Text nennt, was nicht stimmt."""


@dataclass(frozen=True)
class Consent:
    """Einwilligung als Selbstauskunft: wann, durch wen, in welcher Form."""

    am: date
    durch: str
    form: str


def _now() -> datetime:
    return datetime.now().astimezone()


def _print_error(line: str) -> None:
    """Eine Zeile auf stderr; was davor auf stdout stand, erscheint davor (auch in einer Pipe)."""
    sys.stdout.flush()
    print(line, file=sys.stderr)


def data_dir() -> Path:
    """Der Daten-Ordner aller Laeufe; die Umgebungsvariable wird bei jedem Aufruf gelesen."""
    return Path(os.environ.get(ENV) or DEFAULT_DATA_DIR).expanduser()


def _day(value: str) -> str:
    """ISO-Datum als "TT.MM.JJJJ"; was sich nicht lesen laesst, bleibt, wie es ist."""
    try:
        return date.fromisoformat(value[:10]).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return str(value)


# --- Ablage --------------------------------------------------------------------------------------


def _write_private(path: Path, text: str) -> None:
    """Schreibt erst daneben, dann an den Platz; die Datei ist nur fuer den Nutzer lesbar (0600)."""
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def write_run(folder: Path, data: dict) -> None:
    _write_private(folder / RUN_FILE, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _run_problem(data: object) -> str | None:
    """Was an einer gelesenen lauf.json nicht stimmt; None, wenn sie passt."""
    if not isinstance(data, dict):
        return "kein JSON-Objekt"
    if data.get("schema") != SCHEMA_VERSION:
        return f"Schema-Version {data.get('schema')!r}, erwartet {SCHEMA_VERSION}"
    for key in ("id", "angelegt", "art", "status"):
        if not isinstance(data.get(key), str):
            return f"Feld „{key}“ fehlt"
    for key, fields in (
        ("einwilligung", ("am", "durch", "form")),
        ("quelle", ("name", "ursprung", "art", "pfad")),
        ("fristen", ("audio_bis", "transkript_bis")),
    ):
        section = data.get(key)
        if not isinstance(section, dict) or not all(isinstance(section.get(field), str) for field in fields):
            return f"Abschnitt „{key}“ unvollständig"
    for field, value in data["fristen"].items():
        if field in ("audio_bis", "transkript_bis") and not _is_day(value):
            return f"Frist „{field}“ ist kein Datum JJJJ-MM-TT: {value!r}"  # sonst loeschte die Frist zu frueh
    return None


def _is_day(value: str) -> bool:
    if not ISO_DAY.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def read_run(folder: Path) -> dict:
    """Liest lauf.json; ``KlarheitError``, wenn sie fehlt oder nicht passt."""
    path = folder / RUN_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise KlarheitError(f"Lauf {folder.name}: {RUN_FILE} fehlt.") from exc
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise KlarheitError(f"Lauf {folder.name}: {RUN_FILE} lässt sich nicht lesen ({exc}).") from exc
    problem = _run_problem(data)
    if problem:
        raise KlarheitError(f"Lauf {folder.name}: {RUN_FILE} passt nicht ({problem}).")
    return data


def find_run(run_id: str) -> Path:
    """Der Ordner eines vorhandenen Laufs, sicher im Daten-Ordner; sonst ``KlarheitError``."""
    base = data_dir()
    if not RUN_ID.fullmatch(run_id):
        raise KlarheitError(f"„{run_id}“ ist keine Lauf-id (Form JJJJMMTT-HHMMSS). Alle Läufe: {COMMAND} liste")
    folder = base / run_id
    if folder.is_symlink() or not folder.is_dir():
        raise KlarheitError(f"Lauf {run_id} gibt es nicht in {base}. Alle Läufe: {COMMAND} liste")
    if folder.resolve().parent != base.resolve():
        raise KlarheitError(f"Lauf {run_id} liegt nicht im Daten-Ordner {base}.")
    return folder


def _is_run(argument: str) -> bool:
    return bool(RUN_ID.fullmatch(argument)) and (data_dir() / argument).is_dir()


def all_runs() -> list[tuple[Path, dict | None, str]]:
    """Alle Laeufe nach id: (Ordner, Inhalt von lauf.json oder None, Grund, wenn None)."""
    base = data_dir()
    if not base.is_dir():
        return []
    found = []
    for folder in sorted(base.iterdir()):
        if folder.is_symlink() or not folder.is_dir() or not RUN_ID.fullmatch(folder.name):
            continue
        try:
            found.append((folder, read_run(folder), ""))
        except KlarheitError as exc:
            found.append((folder, None, str(exc)))
    return found


def _source(folder: Path, data: dict) -> Path:
    return folder / data["quelle"]["pfad"]


def audio_files(folder: Path, data: dict) -> list[Path]:
    """Die Aufnahme des Laufs und uebrig gebliebene Umwandlungen; leer bei einem WebVTT."""
    found = list(folder.glob(CONVERSION_GLOB))
    if data["quelle"]["art"] == AUDIO:
        sources = folder / SOURCE_DIR
        found += [path for path in sorted(sources.iterdir()) if path.is_file()] if sources.is_dir() else []
    return found


def _audio_overdue(folder: Path, data: dict, today: date) -> bool:
    return data["fristen"]["audio_bis"] < today.isoformat() and bool(audio_files(folder, data))


def _transcript_overdue(data: dict, today: date) -> bool:
    return data["fristen"]["transkript_bis"] < today.isoformat()


def log_deletion(run_id: str, what: str, reason: str, now: datetime, err: Out) -> None:
    """Haengt eine Zeile an protokoll.jsonl: Lauf-id, was ("aufnahme"/"lauf"), wann, Grund ("frist"/"befehl").

    Ohne Inhalt: kein Kunde, kein Dateiname, kein Ursprung (Dateinamen
    enthalten oft den Kunden). Die Datei ist nur fuer den Nutzer lesbar.
    Laesst sie sich nicht schreiben, sagt es ``err``; geloescht ist trotzdem.
    """
    record = {"lauf": run_id, "geloescht": what, "am": now.isoformat(timespec="seconds"), "grund": reason}
    try:
        handle = os.open(data_dir() / LOG_FILE, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(handle, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError as exc:
        err(f"Die Löschung von Lauf {run_id} ließ sich nicht in {LOG_FILE} vermerken ({exc}).")


def _remaining(folder: Path) -> str:
    """Was nach einem gescheiterten Loeschen noch im Lauf-Ordner liegt, fuer die Meldung."""
    try:
        left = sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if not path.is_dir())
    except OSError:
        left = []
    return f"Noch da in {folder}: {', '.join(left)}" if left else f"Noch da: {folder}"


def delete_audio(folder: Path, data: dict, now: datetime) -> None:
    """Loescht die Aufnahme und Umwandlungsreste; vermerkt ``audio_geloescht`` in lauf.json."""
    for path in audio_files(folder, data):
        _remove(path)
    data["audio_geloescht"] = now.isoformat(timespec="seconds")
    write_run(folder, data)


def purge_overdue(now: datetime, out: Out, err: Out) -> None:
    """Loescht, was ueber der Frist ist (nur Code, bei jedem Aufruf von ``klarheit``).

    Nach ``transkript_bis`` den ganzen Lauf-Ordner, sonst nach ``audio_bis``
    die Aufnahme. Je Loeschung eine Zeile in protokoll.jsonl. Laeufe mit
    unlesbarer lauf.json, Verknuepfungen und fremde Ordner bleiben (siehe
    ``all_runs``). Scheitert das Loeschen, steht da, was noch liegt; die
    anderen Laeufe sind trotzdem dran.
    """
    today = now.date()
    for folder, data, _problem in all_runs():
        if data is None:
            continue
        run_id = data["id"]
        try:
            if _transcript_overdue(data, today):
                shutil.rmtree(folder)
                log_deletion(run_id, "lauf", "frist", now, err)
                out(f"Frist abgelaufen ({_day(data['fristen']['transkript_bis'])}): Lauf {run_id} ganz gelöscht.")
            elif _audio_overdue(folder, data, today):
                delete_audio(folder, data, now)
                log_deletion(run_id, "aufnahme", "frist", now, err)
                out(f"Frist abgelaufen ({_day(data['fristen']['audio_bis'])}): Aufnahme von Lauf {run_id} gelöscht.")
        except OSError as exc:
            err(f"Lauf {run_id}: Löschen nach Frist gescheitert ({exc}). {_remaining(folder)}")
            err(f"  Erneut: {COMMAND} loeschen {run_id}")


# --- Einwilligung --------------------------------------------------------------------------------


def parse_day(text: str, today: date) -> date:
    """Datum aus "JJJJ-MM-TT", "TT.MM.JJJJ" oder "heute"; leer heisst heute. ``ValueError`` mit Text."""
    text = text.strip()
    if text.casefold() in ("", "heute"):
        return today
    for pattern in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            day = datetime.strptime(text, pattern).date()
            break
        except ValueError:
            continue
    else:
        raise ValueError(f"„{text}“ ist kein Datum (JJJJ-MM-TT oder TT.MM.JJJJ).")
    if day > today:
        raise ValueError(f"Das Datum der Einwilligung ({day:%d.%m.%Y}) liegt in der Zukunft.")
    return day


def _ask(ask: Ask, prompt: str) -> str | None:
    """Die Antwort ohne Leerraum; None, wenn die Eingabe endet (Strg+D)."""
    try:
        return ask(prompt).strip()
    except EOFError:
        return None


def ask_consent(
    am: date | None, durch: str, form: str, ask: Ask | None, out: Out, today: date, name: str
) -> Consent | None:
    """Die Einwilligung fuer das Gespraech in der Datei ``name``, aus den Optionen und im Terminal.

    Ohne Terminal gelten alle drei Angaben als Optionen als Erklaerung; fehlt
    eine, ``KlarheitError``. Im Terminal wird immer gefragt (nur "j" oder "ja"
    gilt), damit keine Einwilligung aus einem frueheren Befehl (etwa aus der
    Shell-History) unbemerkt fuer ein neues Gespraech gilt: Stehen alle drei
    als Optionen da, zeigt es sie und fragt, ob sie fuer dieses Gespraech
    gelten; sonst fragt es, ob alle zugestimmt haben, und danach nach dem, was
    fehlt. None: keine Einwilligung (verneint oder Eingabe beendet).
    """
    if ask is None:
        if am is not None and durch and form:
            return Consent(am, durch, form)
        raise KlarheitError(NO_TERMINAL_CONSENT)
    if am is not None and durch and form:
        given = f"Einwilligung vom {am:%d.%m.%Y} durch {durch} ({form})."
        answer = _ask(ask, f"{given} Gilt sie für dieses Gespräch ({name})? (j/n) ")
        return Consent(am, durch, form) if answer is not None and answer.casefold() in YES else None
    answer = _ask(ask, CONSENT_QUESTION)
    if answer is None or answer.casefold() not in YES:
        return None
    while am is None:
        text = _ask(ask, f"Einwilligung am (JJJJ-MM-TT oder TT.MM.JJJJ, Enter = heute, {today:%d.%m.%Y}): ")
        if text is None:
            return None
        try:
            am = parse_day(text, today)
        except ValueError as exc:
            out(str(exc))
    while not durch:
        durch = _ask(ask, "Durch wen (alle, die zugestimmt haben, etwa Namen oder Rollen): ")
        if durch is None:
            return None
    while not form:
        form = _ask(ask, "Form (z. B. mündlich auf der Aufnahme, schriftlich, Einladung): ")
        if form is None:
            return None
    return Consent(am, durch, form)


# --- Lauf anlegen --------------------------------------------------------------------------------


def check_source(path: Path) -> Path:
    """Die Datei als absoluter Pfad, wenn sie als Quelle taugt; sonst ``KlarheitError``."""
    if path.is_symlink():
        raise KlarheitError(f"„{path}“ ist eine Verknüpfung. Bitte die Datei selbst angeben: {path.resolve()}")
    if not path.exists():
        raise KlarheitError(f"Datei nicht gefunden: {path}")
    if not path.is_file():
        raise KlarheitError(f"„{path}“ ist keine Datei.")
    if path.suffix.casefold() in NOT_AUDIO:
        raise KlarheitError(
            f"„{path.name}“ ist keine Aufnahme. Erwartet wird eine Audiodatei (etwa m4a, wav, mp3) "
            "oder ein WebVTT (.vtt)."
        )
    absolute = Path(os.path.abspath(path))
    if data_dir().resolve() in absolute.resolve().parents:
        raise KlarheitError(
            f"„{path.name}“ liegt schon im Daten-Ordner des Klarheitstools. Einen Lauf setzt "
            f"„{COMMAND} transkript <lauf-id>“ fort."
        )
    return absolute


def check_content(path: Path, probe: Callable[[Path], None] = listen.probe_audio) -> None:
    """Prueft vor dem Verschieben, ob sich die Datei transkribieren laesst; sonst ``KlarheitError``.

    Ein .vtt muss sich lesen lassen und mindestens einen Cue mit Text haben.
    Eine Aufnahme prueft ``probe`` (``listen.probe_audio`` liest nur die Angaben
    der Datei). So landet weder ein Foto noch ein kaputtes WebVTT im Lauf-Ordner,
    wo ein Fortsetzen nie gelingen koennte.
    """
    try:
        if path.suffix.casefold() == ".vtt":
            if not transcript.read_vtt(path):
                raise KlarheitError(f"„{path.name}“ enthält keinen Text (kein Cue mit Inhalt).")
        else:
            probe(path)
    except (TranscriptError, ListenError, KlarheitError) as exc:
        raise KlarheitError(f"{exc}\n{NOTHING_CREATED}") from exc


def _make_folder(base: Path, now: datetime) -> Path:
    """Neuer Lauf-Ordner mit Zeitstempel als Name; bei Gleichstand mit Zusatz. Nur fuer den Nutzer lesbar."""
    stamp = now.strftime("%Y%m%d-%H%M%S")
    try:
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        for number in range(1, 1000):
            folder = base / (stamp if number == 1 else f"{stamp}-{number}")
            try:
                folder.mkdir(mode=0o700)
            except FileExistsError:
                continue
            return folder
    except OSError as exc:
        raise KlarheitError(
            f"Im Daten-Ordner {base} lässt sich kein Lauf anlegen ({exc}). Anderer Ort: {ENV}.\n{NOTHING_CREATED}"
        ) from exc
    raise KlarheitError(f"In {base} gibt es schon zu viele Läufe mit dem Zeitstempel {stamp}.")


def _move(source: Path, target: Path) -> None:
    """Verschiebt; auf ein anderes Laufwerk per Kopie und Loeschen des Originals."""
    try:
        os.rename(source, target)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    shutil.copy2(source, target)
    try:
        source.unlink()
    except OSError:
        target.unlink(missing_ok=True)  # sonst gaebe es die Aufnahme zweimal
        raise


def create_run(source: Path, kunde: str | None, art: str, consent: Consent, profile: Profile, now: datetime) -> Path:
    """Legt den Lauf an und verschiebt ``source`` hinein; gibt den Lauf-Ordner zurueck.

    Zuerst steht lauf.json (Status ``angelegt``), dann wird verschoben.
    Scheitert das Verschieben, verschwindet der Ordner wieder, und die Datei
    bleibt am Ursprung. Alles, was scheitern kann, ohne den Ordner zu
    brauchen (etwa die Fristen), kommt vor dem Ordner.
    """
    relative = f"{SOURCE_DIR}/{source.name}"
    today = now.date()
    deadlines = {
        "audio_bis": (today + timedelta(days=profile.klarheit_audio_tage)).isoformat(),
        "transkript_bis": (today + timedelta(days=profile.klarheit_transkript_tage)).isoformat(),
    }
    folder = _make_folder(data_dir(), now)
    data = {
        "schema": SCHEMA_VERSION,
        "id": folder.name,
        "angelegt": now.isoformat(timespec="seconds"),
        "kunde": kunde,
        "art": art,
        "einwilligung": {"am": consent.am.isoformat(), "durch": consent.durch, "form": consent.form},
        "quelle": {
            "name": source.name,
            "ursprung": str(source),
            "art": VTT if source.suffix.casefold() == ".vtt" else AUDIO,
            "pfad": relative,
        },
        "status": CREATED,
        "fehler": None,
        "fristen": deadlines,
        "audio_geloescht": None,
        "transkribiert": None,
        "erkennung": None,
        "segmente": None,
        "dauer_ms": None,
        "hinweise": {},
    }
    try:
        write_run(folder, data)
        (folder / SOURCE_DIR).mkdir(mode=0o700)
        _move(source, folder / relative)
    except BaseException as exc:
        if source.exists():  # sonst liegt die Datei schon im Lauf (Strg+C danach); der Lauf bleibt
            shutil.rmtree(folder, ignore_errors=True)
        if isinstance(exc, OSError):
            raise KlarheitError(
                f"„{source.name}“ ließ sich nicht in den Lauf-Ordner verschieben ({exc}). "
                f"Nichts angelegt, die Datei liegt weiter in {source.parent}."
            ) from exc
        raise
    try:
        os.chmod(folder / relative, 0o600)
    except OSError:
        pass  # der Ordner ist ohnehin nur fuer den Nutzer lesbar
    return folder


# --- Transkription -------------------------------------------------------------------------------


@contextmanager
def _stderr_lines() -> Iterator[Out]:
    """Schreibt Zeilen auf das stderr von jetzt, auch waehrend Whisper stderr umleitet.

    ``listen.run_whisper`` lenkt Dateideskriptor 2 auf /dev/null, solange
    Whisper laeuft. Ein Duplikat davon zeigt weiter auf das Terminal. Ohne
    echten Deskriptor (etwa in Tests) geht es auf ``sys.stderr``.
    """
    sys.stdout.flush()  # was davor auf stdout stand, erscheint vor dem Fortschritt
    try:
        handle = os.dup(sys.stderr.fileno())
    except (AttributeError, OSError, ValueError):
        yield partial(_write_line, sys.stderr)
        return
    with os.fdopen(handle, "w", encoding="utf-8", errors="replace") as stream:
        yield partial(_write_line, stream)


def _write_line(stream, line: str) -> None:
    """Eine Zeile Fortschritt; scheitert das Schreiben (etwa geschlossene Pipe), faellt sie weg.

    Ein Fehler in ``on_segment`` braeche sonst die ganze Erkennung ab.
    """
    try:
        print(line, file=stream, flush=True)
    except (OSError, ValueError):
        pass


def progress_reporter(write: Out, step_ms: int = PROGRESS_STEP_MS) -> Callable[[Segment], None]:
    """Fuer ``on_segment``: eine Zeile "… mm:ss erkannt", sobald wieder ``step_ms`` Ton erkannt sind."""
    mark = step_ms

    def report(segment: Segment) -> None:
        nonlocal mark
        if segment.t1_ms >= mark:
            write(f"… {transcript.fmt_time(segment.t1_ms)} erkannt")
            mark = (segment.t1_ms // step_ms + 1) * step_ms

    return report


def _title(data: dict) -> str:
    parts = [f"Transkript {data['id']}", data.get("kunde") or "", TYPE_LABELS.get(data["art"], data["art"])]
    return " · ".join(part for part in parts if part)


def _fresh(folder: Path, data: dict) -> dict:
    """lauf.json, wie sie jetzt auf der Platte steht (ein anderer Aufruf kann sie geaendert haben); sonst ``data``."""
    try:
        return read_run(folder)
    except KlarheitError:
        return dict(data)


def _fail(folder: Path, data: dict, reason: str, out: Out, err: Out, retry: bool = True) -> None:
    """Vermerkt ``fehler`` mit Grund und sagt, wie es weitergeht.

    Liest lauf.json frisch: Hat ein anderer Aufruf den Lauf inzwischen fertig
    transkribiert, bleibt er ``transkribiert``, und nur dieser Aufruf ist
    gescheitert. ``retry``: ob ein neuer Versuch helfen kann; sonst steht da,
    wie die Datei an ihren Ursprung zurueckkommt.
    """
    err(f"Transkription gescheitert: {reason}")
    current = _fresh(folder, data)
    if current["status"] == TRANSCRIBED:
        out(f"Lauf {current['id']} hat inzwischen ein anderer Aufruf transkribiert; er bleibt so.")
        return
    current.update(status=FAILED, fehler=reason)
    try:
        write_run(folder, current)
    except OSError as exc:
        err(f"{RUN_FILE} ließ sich nicht schreiben ({exc}).")
    out(f"Lauf {current['id']} steht auf „{FAILED}“.")
    source = _source(folder, current)
    if not source.is_file():
        return
    out(f"Die Datei bleibt im Lauf-Ordner: {source}")
    if retry:
        out(f"Fortsetzen: {COMMAND} transkript {current['id']}")
        return
    out("Ein neuer Versuch ändert daran nichts.")
    out(f"  Zurückholen: mv {shlex.quote(str(source))} {shlex.quote(current['quelle']['ursprung'])}")
    out(f"  Danach den Lauf löschen: {COMMAND} loeschen {current['id']}")


def transcribe_run(
    folder: Path,
    profile: Profile,
    out: Out = print,
    transcriber: Callable[..., list[Segment]] = listen.transcribe_file,
    now: Callable[[], datetime] = _now,
    clock: Callable[[], float] = time.monotonic,
    err: Out = _print_error,
) -> int:
    """Transkribiert die Datei des Laufs, prueft und legt das Ergebnis ab; Rueckgabe wie ``main``.

    ``transcriber`` hat die Form von ``listen.transcribe_file`` (fuer Tests
    ersetzbar). Strg+C vermerkt ``fehler`` und geht dann weiter
    (``KeyboardInterrupt``); ebenso ein unerwarteter Fehler. Fehler gehen an
    ``err``, alles andere an ``out``.
    """
    data = read_run(folder)
    source = _source(folder, data)
    if not source.is_file():
        reason = (
            f"Die Aufnahme ist gelöscht ({_day(data['audio_geloescht'])})."
            if data.get("audio_geloescht")
            else f"Die Datei fehlt im Lauf-Ordner: {source}"
        )
        _fail(folder, data, reason, out, err)
        return 1
    started = clock()
    try:
        if data["quelle"]["art"] == VTT:
            out(f"Lese das WebVTT {source.name} …")
            segments = transcript.read_vtt(source)
            recognition = {"quelle": VTT}
        else:
            out(f"Erkenne die Aufnahme lokal mit Whisper ({profile.listen_model}, mit VAD); Strg+C bricht ab …")
            with _stderr_lines() as write:
                segments = transcriber(
                    source,
                    model=profile.listen_model,
                    language=profile.listen_language,
                    # Keine Vorgabe (initial_prompt): Mit "Gespräch mit <Kunde>." liess Whisper in der
                    # Abnahme am 2026-12-11 alle Zeilen einer schlecht erkannten Stimme weg.
                    initial_prompt="",
                    vad=True,
                    on_segment=progress_reporter(write),
                    loader=partial(listen.load_audio, workdir=folder),
                )
            recognition = {"modell": profile.listen_model, "sprache": profile.listen_language, "vad": True}
        if not segments:
            raise KlarheitError("Keine Rede erkannt (0 Segmente).")
        segments = transcript.check(segments)
        transcript.write_jsonl(segments, folder / SEGMENTS_FILE)
        _write_private(folder / TRANSCRIPT_FILE, transcript.to_markdown(segments, _title(data)))
        elapsed = clock() - started
        summary = transcript.summary(segments)
        recognition["sekunden"] = round(elapsed, 1)
        data = _fresh(folder, data)  # etwa ein audio_geloescht, das inzwischen eingetragen wurde, bleibt
        data.update(
            status=TRANSCRIBED,
            fehler=None,
            transkribiert=now().isoformat(timespec="seconds"),
            erkennung=recognition,
            segmente=summary.count,
            dauer_ms=summary.duration_ms,
            hinweise=summary.hints,
        )
        write_run(folder, data)
    except KeyboardInterrupt:
        _fail(folder, data, "Abgebrochen (Strg+C).", out, err)
        raise
    except (KlarheitError, TranscriptError) as exc:  # keine Rede, kaputtes WebVTT: ein neuer Versuch hilft nicht
        _fail(folder, data, str(exc), out, err, retry=False)
        return 1
    except (ListenError, OSError) as exc:
        _fail(folder, data, str(exc) or type(exc).__name__, out, err)
        return 1
    except Exception as exc:
        _fail(folder, data, f"Unerwarteter Fehler: {type(exc).__name__}: {exc}", out, err)
        raise
    out(f"Transkript fertig nach {transcript.fmt_duration(elapsed * 1000)}: {summary}")
    if any(summary.hints.values()):
        out("Markiert ist, was nach einem Fehler der Erkennung aussieht; entfernt ist nichts.")
    out(f"Lesen: {folder / TRANSCRIPT_FILE}")
    _deadline_note(data, out)
    return 0


def _deadline_note(data: dict, out: Out) -> None:
    fristen = data["fristen"]
    audio = "" if data["quelle"]["art"] == VTT else f"Aufnahme bis {_day(fristen['audio_bis'])}, "
    out(
        f"Fristen: {audio}Transkript bis {_day(fristen['transkript_bis'])}; danach löscht der nächste Aufruf. "
        f"Vorher löschen: {COMMAND} loeschen {data['id']}" + (" [--nur-audio]" if audio else "")
    )


def _ask_customer(ask: Ask | None) -> str | None:
    """Der Kunde im Terminal; Enter oder Ende der Eingabe heisst: ohne. Ohne Terminal None."""
    if ask is None:
        return None
    return _ask(ask, CUSTOMER_QUESTION) or None


def transcribe_command(
    target: str,
    options: dict,
    am: date | None,
    profile: Profile,
    ask: Ask | None,
    out: Out,
    now: Callable[[], datetime],
    transcriber: Callable[..., list[Segment]] = listen.transcribe_file,
    probe: Callable[[Path], None] = listen.probe_audio,
    err: Out = _print_error,
) -> int:
    """``transkript <datei|lauf-id>``: neuer Lauf oder Fortsetzen.

    ``options`` sind die Optionen von der Kommandozeile ("--kunde", "--art",
    "--einwilligung-durch", "--einwilligung-form"), ``am`` das geprueft
    gelesene Datum der Einwilligung (oder None).
    """
    if _is_run(target):
        folder = find_run(target)
        data = read_run(folder)
        if data["status"] == TRANSCRIBED:
            out(f"Lauf {data['id']} ist schon transkribiert: {folder / TRANSCRIPT_FILE}")
            return 0
        out(f"Setze Lauf {data['id']} fort (Einwilligung vom {_day(data['einwilligung']['am'])} steht im Lauf).")
        return transcribe_run(folder, profile, out, transcriber, now, err=err)
    if RUN_ID.fullmatch(target) and not Path(target).exists():
        raise KlarheitError(f"Lauf {target} gibt es nicht in {data_dir()}, eine Datei dieses Namens auch nicht.")
    source = check_source(Path(target))
    out(f"„{source.name}“ wird nach der Einwilligung in den Lauf-Ordner verschoben, nicht kopiert.")
    current = now()
    consent = ask_consent(
        am, options.get("--einwilligung-durch", ""), options.get("--einwilligung-form", ""),
        ask, out, current.date(), source.name,
    )  # fmt: skip
    if consent is None:
        err(NO_CONSENT)
        return 1
    if "--kunde" in options:
        kunde = options["--kunde"].strip() or None
    else:
        kunde = _ask_customer(ask)
    check_content(source, probe)
    folder = create_run(source, kunde, options.get("--art", DEFAULT_TYPE), consent, profile, current)
    out(f"Lauf {folder.name} angelegt: {folder}")
    out(f"Die Datei ist verschoben: {folder / SOURCE_DIR / source.name} (vorher: {source})")
    return transcribe_run(folder, profile, out, transcriber, now, err=err)


# --- Liste und Loeschen --------------------------------------------------------------------------


def _short(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def list_lines(today: date) -> list[str]:
    """Je Lauf eine Zeile: id, Datum, Kunde, Art, Status (bei ``fehler`` mit Grund), Audio, abgelaufene Fristen.

    Darunter, welche Laeufe nicht fertig sind und noch ihre Datei haben, mit
    den Befehlen zum Fortsetzen und Loeschen. "Nicht fertig" kann auch heissen,
    dass der Lauf gerade in einem anderen Terminal laeuft.
    """
    base = data_dir()
    runs = all_runs()
    if not runs:
        return [f"Keine Läufe in {base}."]
    lines = [f"Läufe in {base}:"]
    unfinished = []
    for folder, data, problem in runs:
        if data is None:
            lines.append(f"{folder.name:<17}  {problem}")
            continue
        audio = "ja" if audio_files(folder, data) else "nein"
        row = (
            f"{data['id']:<17}  {_day(data['angelegt'])}  {_short(data.get('kunde') or '–', 20):<20}  "
            f"{TYPE_LABELS.get(data['art'], data['art']):<17}  {data['status']:<13}  Audio: {audio}"
        )
        if data["status"] == FAILED and data.get("fehler"):
            row += f"  Grund: {_short(str(data['fehler']).splitlines()[0], 60)}"
        if _audio_overdue(folder, data, today):
            row += f"  ! Frist Aufnahme abgelaufen ({_day(data['fristen']['audio_bis'])})"
        if _transcript_overdue(data, today):
            row += f"  ! Frist Transkript abgelaufen ({_day(data['fristen']['transkript_bis'])})"
        lines.append(row)
        if data["status"] != TRANSCRIBED and _source(folder, data).is_file():
            unfinished.append(data["id"])
    if unfinished:
        lines += [
            f"Nicht fertig: {', '.join(unfinished)}.",
            f"  Fortsetzen: {COMMAND} transkript <lauf-id> · Löschen: {COMMAND} loeschen <lauf-id>",
        ]
    return lines


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def delete_run(
    run_id: str,
    only_audio: bool,
    yes: bool,
    ask: Ask | None,
    out: Out,
    now: Callable[[], datetime],
    err: Out = _print_error,
) -> int:
    """``loeschen``: den ganzen Lauf-Ordner oder nur die Aufnahme, nach Bestaetigung; mit Zeile im Protokoll."""
    folder = find_run(run_id)
    try:
        data: dict | None = read_run(folder)
    except KlarheitError:
        if only_audio:
            raise
        data = None  # ein kaputter Lauf laesst sich trotzdem ganz loeschen
    if only_audio:
        assert data is not None
        if data["quelle"]["art"] != AUDIO:
            out(f"Lauf {run_id} hat keine Aufnahme (Quelle ist ein WebVTT); nichts gelöscht.")
            return 0
        files = audio_files(folder, data)
        if not files:
            out(f"Die Aufnahme von Lauf {run_id} ist schon gelöscht.")
            return 0
        out(f"Zu löschen: die Aufnahme von Lauf {run_id}:")
        out("\n".join(f"  {path}" for path in files))
        if data["status"] == TRANSCRIBED:
            out("Transkript und lauf.json bleiben.")
        else:
            out(
                f"Achtung: Lauf {run_id} hat noch kein Transkript (Status „{data['status']}“). "
                "Ohne Aufnahme lässt er sich nicht mehr transkribieren."
            )
            out(f"  Den ganzen Lauf löschen: {COMMAND} loeschen {run_id}")
    else:
        out(f"Zu löschen: Lauf {run_id} ganz, {folder}")
        out("  mit allem darin: lauf.json, der Datei in quelle/ und dem Transkript, soweit vorhanden.")
    if not yes:
        if ask is None:
            err("Ohne Terminal nur mit --ja. Nichts gelöscht.")
            return 1
        answer = _ask(ask, "Wirklich löschen? (j/n) ")
        if answer is None or answer.casefold() not in YES:
            out("Abgebrochen, nichts gelöscht.")
            return 1
    current = now()
    try:
        if only_audio:
            delete_audio(folder, data, current)
        else:
            shutil.rmtree(folder)
    except OSError as exc:
        err(f"Löschen unvollständig ({exc}). {_remaining(folder)}")
        err(f"  Erneut: {COMMAND} loeschen {run_id}{' --nur-audio' if only_audio else ''}")
        return 1
    log_deletion(run_id, "aufnahme" if only_audio else "lauf", "befehl", current, err)
    out(f"Aufnahme von Lauf {run_id} gelöscht." if only_audio else f"Lauf {run_id} gelöscht.")
    if data is not None:
        out(f"Die Datei kam von: {data['quelle']['ursprung']}")
    return 0


# --- Einrichten ----------------------------------------------------------------------------------


def _has_module(name: str) -> bool:
    return find_spec(name) is not None


def setup(
    profile: Profile,
    out: Out = print,
    which: Callable[[str], str | None] = shutil.which,
    ensure_vad: Callable[[], Path] = listen.ensure_vad_model,
    has_module: Callable[[str], bool] = _has_module,
) -> int:
    """``einrichten``: prueft die Voraussetzungen und zeigt je Punkt das Ergebnis.

    ✓ passt, ! Warnung, · Hinweis, ✗ fehlt (dann Rueckgabe 1). Der Katalog
    ist fuer Stufe 1 kein Muss.
    """
    folder = data_dir()
    missing = 0
    out("Klarheitstool einrichten (Stufe 1: Transkript)")
    try:
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        out(f"✓ Daten-Ordner: {folder}")
    except OSError as exc:
        out(f"✗ Daten-Ordner {folder} lässt sich nicht anlegen ({exc}).")
        missing += 1
    if has_module("pywhispercpp"):
        out("✓ Spracherkennung (pywhispercpp) ist installiert.")
    else:
        out("✗ Spracherkennung (pywhispercpp) fehlt: .venv/bin/pip install -e . (ohne sie gehen nur .vtt-Dateien)")
        missing += 1
    if which(listen.AFCONVERT):
        out("✓ afconvert (macOS) wandelt m4a, mp3 und andere Formate um.")
    else:
        out("! afconvert fehlt: Es gehen nur WAV mit 16 kHz und 16 bit und .vtt-Dateien.")
    found = listen.find_model(profile.listen_model)
    if found is not None:
        out(f"✓ Whisper-Modell {profile.listen_model}: {found}")
    else:
        out(
            f"· Whisper-Modell {profile.listen_model} fehlt noch in {listen.model_dir()}; "
            "es wird beim ersten Lauf einmalig geladen."
        )
    try:
        out(f"✓ VAD-Modell (erkennt Sprechpausen): {ensure_vad()}")
    except ListenError as exc:
        out(f"✗ VAD-Modell: {exc}")
        missing += 1
    try:
        catalog = load_catalog(profile=profile)
        out(f"✓ Methodik-Katalog: {catalog.datei}, Version {catalog.katalog_version}")
    except (CatalogError, ProfileError, OSError) as exc:
        first = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        out(f"· Methodik-Katalog nicht ladbar (für Stufe 1 nicht nötig): {first}")
    out("Bereit für „transkript“." if not missing else f"Noch nicht bereit: {missing} Punkt(e) mit ✗.")
    return 1 if missing else 0


# --- Aufruf --------------------------------------------------------------------------------------


def _parse(args: list[str], count: int, valued: tuple[str, ...], switches: tuple[str, ...]) -> tuple[list[str], dict]:
    """Argumente und Optionen ("--name wert", "--name=wert", Schalter); ``_Usage`` bei Fehlern."""
    positional: list[str] = []
    options: dict = {}
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        if not arg.startswith("-") or arg == "-":
            positional.append(arg)
            continue
        name, equals, value = arg.partition("=")
        if name in options:
            raise _Usage(f"{name} steht doppelt.")
        if name in valued:
            if not equals:
                if not rest:
                    raise _Usage(f"{name} braucht einen Wert.")
                value = rest.pop(0)
            options[name] = value
        elif name in switches and not equals:
            options[name] = True
        else:
            raise _Usage(f"Unbekannte Option: {arg}")
    if len(positional) != count:
        raise _Usage("Falsche Zahl von Argumenten.")
    return positional, options


def _check_options(options: dict, today: date) -> date | None:
    """Prueft --art und die Einwilligung (Werte ohne Leerraum); gibt das Datum der Einwilligung zurueck."""
    art = options.get("--art", DEFAULT_TYPE)
    if art not in CONVERSATION_TYPES:
        raise _Usage(f"--art muss {' oder '.join(CONVERSATION_TYPES)} sein, nicht „{art}“.")
    for flag in CONSENT_FLAGS:
        if flag in options:
            options[flag] = options[flag].strip()
            if not options[flag]:
                raise _Usage(f"{flag} darf nicht leer sein.")
    if "--einwilligung-am" not in options:
        return None
    try:
        return parse_day(options["--einwilligung-am"], today)
    except ValueError as exc:
        raise _Usage(f"--einwilligung-am: {exc}") from exc


def main(
    argv: list[str],
    *,
    isatty: Callable[[], bool] = lambda: sys.stdin.isatty(),
    ask: Ask = input,
    out: Out = print,
    now: Callable[[], datetime] = _now,
    transcriber: Callable[..., list[Segment]] = listen.transcribe_file,
    probe: Callable[[Path], None] = listen.probe_audio,
    which: Callable[[str], str | None] = shutil.which,
    ensure_vad: Callable[[], Path] = listen.ensure_vad_model,
    has_module: Callable[[str], bool] = _has_module,
) -> int:
    """Einstieg; die Parameter nach ``argv`` sind fuer Tests ersetzbar."""
    from local_agents.errors import wants_help  # erst hier: errors laedt pydantic_ai

    if wants_help(argv[1:], __doc__):
        return 0
    args = argv[1:]
    if not args or args[0] not in COMMANDS:
        print(__doc__, file=sys.stderr)
        return 2
    command = args[0]
    am = None
    try:
        positional, options = _parse(args[1:], *COMMANDS[command])
        if command == "transkript":
            am = _check_options(options, now().date())
            if _is_run(positional[0]) and options:
                raise _Usage("Ein vorhandener Lauf geht mit seinen eigenen Angaben weiter; ohne Optionen aufrufen.")
    except _Usage as exc:
        print(f"{exc}\n\n{__doc__}", file=sys.stderr)
        return 2
    terminal = ask if isatty() else None
    try:
        purge_overdue(now(), out, _print_error)
        if command == "liste":
            out("\n".join(list_lines(now().date())))
            return 0
        if command == "loeschen":
            only_audio, yes = bool(options.get("--nur-audio")), bool(options.get("--ja"))
            return delete_run(positional[0], only_audio, yes, terminal, out, now)
        profile = load_profile()
        if command == "einrichten":
            return setup(profile, out, which, ensure_vad, has_module)
        return transcribe_command(positional[0], options, am, profile, terminal, out, now, transcriber, probe)
    except (KlarheitError, ProfileError, ListenError, TranscriptError) as exc:
        _print_error(str(exc))
        return 1
    except OSError as exc:
        _print_error(f"Datei oder Ordner nicht zugänglich: {exc}")
        return 1


if __name__ == "__main__":
    from local_agents.errors import guarded  # erst hier: errors laedt pydantic_ai

    sys.exit(guarded(main, sys.argv))
