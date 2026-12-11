"""Transkript eines Gespraechs: Segmente mit Zeitmarken, lesen, pruefen, zeigen.

Ein Segment ist ein Stueck erkannter Rede mit Anfang und Ende in Millisekunden,
einer festen Kennung ("S0001", ...), dem Sprecher, falls bekannt, und den
Hinweisen der Pruefung. An diesen Kennungen und Zeitmarken haengen spaeter alle
Belege; deshalb vergibt sie der Code und nie ein Modell.

Aufruf:
  python -m local_agents.transcript <segmente.jsonl>   lesbare Fassung mit Hinweisen
  python -m local_agents.transcript <datei.vtt>        dasselbe fuer ein WebVTT (etwa aus Teams)

Der Ablauf:
1. Segmente bilden (Code): aus Whisper (``listen.transcribe_file``) oder aus
   einer WebVTT-Datei (``read_vtt``, ``parse_vtt``); ``numbered`` vergibt die
   Kennungen.
2. Pruefen (Code): ``check`` markiert, was nach einem Fehler der Erkennung
   aussieht: Schleifen (``wiederholung``), lange Abschnitte ohne Text
   (``luecke_davor``), bekannte Abspann-Floskeln, die Whisper bei Stille
   erfindet (``floskel``), und Segmente, die fuer ihre Wortzahl zu lange
   dauern (``zeit_unsicher``). Markiert wird nur, entfernt wird nichts.
3. Ablegen und zeigen (Code): ``write_jsonl``/``read_jsonl`` legen die
   Segmente als JSONL ab, eine Zeile je Segment; ``to_markdown`` und
   ``summary`` zeigen sie fuer Menschen.

Kein Modell, kein Netz: Das Modul liest und schreibt nur lokale Dateien.
"""

import html
import json
import os
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from pathlib import Path

# Mehr als so viel Abstand zum vorigen Segment gilt als Luecke (Stille oder verschluckte Rede).
GAP_MS = 30_000
# So oft hintereinander gleicher Text gilt als Schleife der Erkennung.
REPEAT_MIN = 3
# Ein Segment, das laenger als SLOW_MIN_MS dauert und weniger als SLOW_WORDS_PER_S Woerter je Sekunde
# hat, ueberspannt vermutlich Stille. Gemessen 2026-12-11: Mit VAD legte whisper.cpp zwei Saetze vor
# und nach 40 s Stille in ein Segment (13 Woerter in 47 s); auch die Zeitmarken je Wort steckten die
# Stille in ein Wort. Die Zeitmarke des Segments taugt dann nicht zum Nachhoeren. Gesprochen wird
# sonst rund 2 bis 3 Woerter je Sekunde.
SLOW_MIN_MS = 10_000
SLOW_WORDS_PER_S = 1.0

REPEAT = "wiederholung"
GAP = "luecke_davor"
PHRASE = "floskel"
SLOW = "zeit_unsicher"
HINTS = (REPEAT, GAP, PHRASE, SLOW)
HINT_LABELS = {REPEAT: "Wiederholung", GAP: "Lücke davor", PHRASE: "Floskel", SLOW: "Zeit unsicher"}

# Abspann und Geraeusch-Notizen, die Whisper bei Stille oder Musik im Deutschen erfindet. Geprueft wird
# der kleingeschriebene Text des Segments; die meisten Muster gelten nur fuer den Anfang oder das ganze
# Segment, damit ein Satz, der das Wort nur enthaelt, keinen Hinweis bekommt.
PHRASES = tuple(
    re.compile(pattern)
    for pattern in (
        r"^\W*untertitel",  # etwa "Untertitel im Auftrag des ZDF" oder "Untertitelung des ZDF fuer funk"
        r"^\W*(copyright|©)",
        r"amara\.org",
        r"\bswr\s*20\d\d\b",
        r"^\W*(vielen\s+)?dank(e)?\s+(für['’]?s|für das)\s+zu(schauen|sehen|hören)",
        r"^\W*(und\s+)?bis\s+zum\s+nächsten\s+mal\W*$",
        r"^\W*(abonniert?|abonnieren)\b.*\bkanal",
        r"^\W*(musik|applaus|♪)\W*$",
    )
)

_TIME = re.compile(r"(?:(\d+):)?([0-5]\d):([0-5]\d)[.,](\d{3})")
_TIMING = re.compile(r"^\s*(\S+)\s+-->\s+(\S+)(?:\s.*)?$")
_VOICE = re.compile(r"<v(?:\.[^\s>]*)*(?:[ \t]+([^>]*))?>")
_TAG = re.compile(r"<[^>]*>")
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u200e\u200f\ufeff"))
_WORD = re.compile(r"\w+")


class TranscriptError(ValueError):
    """Eine Transkript-Datei laesst sich nicht lesen; der Text nennt Datei und Zeile."""


@dataclass(frozen=True)
class Segment:
    """Ein Stueck erkannter Rede.

    ``t0_ms``/``t1_ms`` zaehlen ab Beginn der Aufnahme. ``sprecher`` steht nur da,
    wenn die Quelle ihn nennt (etwa ``<v Name>`` im WebVTT); Whisper allein
    kennt keine Sprecher. ``hinweise`` setzt ``check``.
    """

    id: str
    t0_ms: int
    t1_ms: int
    text: str
    sprecher: str | None = None
    hinweise: tuple[str, ...] = ()


@dataclass(frozen=True)
class Summary:
    """Ueberblick: Dauer bis zum Ende des letzten Segments, Zahl der Segmente, Zahl je Hinweis."""

    duration_ms: int
    count: int
    hints: dict[str, int]

    def __str__(self) -> str:
        found = [f"{number} × {HINT_LABELS.get(hint, hint)}" for hint, number in self.hints.items() if number]
        line = f"{fmt_time(self.duration_ms)} · {self.count} Segment{'' if self.count == 1 else 'e'}"
        return line + (f" · Hinweise: {', '.join(found)}" if found else " · keine Hinweise")


def segment_id(number: int) -> str:
    """Kennung des ``number``-ten Segments (ab 1): "S0001"."""
    return f"S{number:04d}"


def numbered(segmente: Iterable[Segment]) -> list[Segment]:
    """Vergibt die Kennungen der Reihe nach, "S0001", "S0002", ..."""
    return [replace(segment, id=segment_id(number)) for number, segment in enumerate(segmente, start=1)]


def clean_text(text: str) -> str:
    """Leerraum zusammenfassen und unsichtbare Zeichen entfernen."""
    return " ".join(text.translate(_INVISIBLE).split())


# --- WebVTT ---------------------------------------------------------------------------------------


def _ms(match: re.Match) -> int:
    hours, minutes, seconds, millis = match.groups()
    return ((int(hours or 0) * 60 + int(minutes)) * 60 + int(seconds)) * 1000 + int(millis)


def _cue_text(lines: list[str]) -> tuple[str, str | None]:
    """Text und Sprecher eines Cues: ``<v Name>`` gibt den Sprecher, andere Tags fallen weg."""
    payload = "\n".join(lines)
    voice = _VOICE.search(payload)
    speaker = clean_text(html.unescape(voice.group(1) or "")) if voice else ""
    text = clean_text(html.unescape(_TAG.sub("", payload)))
    return text, speaker or None


def read_vtt(path: str | Path) -> list[Segment]:
    """Liest eine WebVTT-Datei als nummerierte Segmente (siehe ``parse_vtt``).

    ``TranscriptError``, wenn die Datei fehlt, nicht lesbar oder kein gueltiges
    WebVTT ist.
    """
    source = Path(path)
    try:
        content = source.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise TranscriptError(f"Datei nicht gefunden: {source}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise TranscriptError(f"{source} lässt sich nicht lesen ({exc}).") from exc
    return parse_vtt(content, str(source))


def parse_vtt(text: str, name: str = "WebVTT") -> list[Segment]:
    """Liest den Inhalt eines WebVTT als nummerierte Segmente; ``name`` steht in Fehlermeldungen.

    Uebersprungen werden der Kopf und Bloecke mit NOTE, STYLE und REGION;
    Cue-Kennungen sind erlaubt. Der Kopf endet wie im WebVTT-Standard auch
    ohne Leerzeile an der ersten Zeile mit "-->". Zeiten als hh:mm:ss.mmm
    oder mm:ss.mmm. Ein Cue ueber mehrere Zeilen wird eine Zeile. ``<v Name>``
    (auch ``<v.klasse Name>``) gibt den Sprecher, bei mehreren Stimmen in einem
    Cue den ersten; andere Tags fallen weg, HTML-Entities werden aufgeloest.
    Cues ohne Text fallen weg. Eine Zeitzeile, die sich nicht lesen laesst
    oder deren Ende vor dem Anfang liegt, ist ein ``TranscriptError`` mit
    Zeilennummer.
    """
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first = lines[0] if lines else ""
    if first != "WEBVTT" and not first.startswith(("WEBVTT ", "WEBVTT\t")):
        raise TranscriptError(f"{name}: keine WebVTT-Datei, die erste Zeile muss „WEBVTT“ sein.")
    blocks: list[tuple[int, list[str]]] = []  # (Zeilennummer des Blocks, Zeilen)
    current: list[str] = []
    start = 1
    for number, line in enumerate(lines, start=1):
        if line.strip():
            if not current:
                start = number
            current.append(line)
        elif current:
            blocks.append((start, current))
            current = []
    if current:
        blocks.append((start, current))
    # Der erste Block ist der Kopf. Steht darin schon eine Zeitzeile (keine Leerzeile nach dem Kopf),
    # endet der Kopf davor, und dort beginnt der erste Cue (so liest ihn auch der WebVTT-Standard).
    head_start, head = blocks[0]
    cue = next((index for index, line in enumerate(head) if index > 0 and "-->" in line), None)
    if cue is not None:
        blocks.insert(1, (head_start + cue, head[cue:]))
    segments = []
    for start, block in blocks[1:]:
        if re.match(r"(NOTE|STYLE|REGION)(\s|$)", block[0]):
            continue
        timing = next((index for index, line in enumerate(block[:2]) if "-->" in line), None)
        if timing is None:
            continue  # kein Cue
        match = _TIMING.match(block[timing])
        times = [_TIME.fullmatch(value) for value in match.groups()] if match else [None]
        if not all(times):
            raise TranscriptError(f"{name}, Zeile {start + timing}: Zeitangabe nicht lesbar: {block[timing].strip()}")
        t0, t1 = (_ms(time) for time in times)
        if t1 < t0:
            raise TranscriptError(
                f"{name}, Zeile {start + timing}: Das Ende liegt vor dem Anfang: {block[timing].strip()}"
            )
        words, speaker = _cue_text(block[timing + 1 :])
        if words:
            segments.append(Segment("", t0, t1, words, speaker))
    return numbered(segments)


# --- Pruefung -------------------------------------------------------------------------------------


def normalized(text: str) -> str:
    """Text fuer Vergleiche: klein, nur Woerter und Zahlen."""
    return " ".join(_WORD.findall(text.casefold()))


def is_phrase(text: str) -> bool:
    """Ob der Text eine bekannte Abspann-Floskel von Whisper ist."""
    lowered = clean_text(text).casefold()
    return any(pattern.search(lowered) for pattern in PHRASES)


def _repeats(segmente: list[Segment]) -> set[int]:
    """Stellen, die zu einer Folge von mindestens ``REPEAT_MIN`` gleichen Texten gehoeren, ohne die erste.

    Gleich heisst: derselbe Sprecher und derselbe Text. Eine Schleife der
    Erkennung springt nicht von einer Person zur naechsten; drei kurze "Ja."
    von drei Personen sind echte Antworten.
    """
    marked: set[int] = set()
    start = 0
    keys = [(segment.sprecher, normalized(segment.text)) for segment in segmente]
    for index in range(1, len(keys) + 1):
        if index < len(keys) and keys[index] == keys[start]:
            continue
        if index - start >= REPEAT_MIN and keys[start][1]:
            marked.update(range(start + 1, index))
        start = index
    return marked


def _gaps(segments: list[Segment]) -> list[int]:
    """Je Segment der Abstand in ms zum spaetesten Ende der Segmente davor; beim ersten 0."""
    gaps = []
    latest: int | None = None
    for segment in segments:
        gaps.append(0 if latest is None else segment.t0_ms - latest)
        latest = segment.t1_ms if latest is None else max(latest, segment.t1_ms)
    return gaps


def _too_slow(segment: Segment) -> bool:
    """Ob das Segment fuer seine Wortzahl zu lange dauert (siehe ``SLOW_MIN_MS``)."""
    duration = segment.t1_ms - segment.t0_ms
    if duration <= SLOW_MIN_MS:
        return False
    # Wie normalized: "1.250.000" sind drei Woerter. Eine Ziffernfolge dauert gesprochen mehrere Sekunden;
    # als ein Wort gezaehlt, liesse sie einen Satz mit vielen Kennzahlen zu langsam erscheinen.
    words = len(_WORD.findall(segment.text))
    return words / (duration / 1000) < SLOW_WORDS_PER_S


def check(segmente: Iterable[Segment]) -> list[Segment]:
    """Gibt die Segmente mit neu berechneten Hinweisen zurueck; nichts faellt weg.

    - ``wiederholung``: Derselbe Sprecher sagt denselben Text (klein, ohne
      Satzzeichen) ``REPEAT_MIN``-mal oder oefter hintereinander; markiert
      sind alle ab dem zweiten. Eine Schleife, die ein abweichendes Segment unterbricht oder
      die den Text abwandelt, zerfaellt in Teile; Teile kuerzer als
      ``REPEAT_MIN`` bleiben ohne Hinweis, ebenso das erste Segment der Folge.
    - ``luecke_davor``: mehr als ``GAP_MS`` seit dem spaetesten Ende der
      Segmente davor (ueberlappende Segmente zweier Sprecher ergeben keine
      Luecke).
    - ``floskel``: bekannte Abspann-Floskel (``PHRASES``).
    - ``zeit_unsicher``: laenger als ``SLOW_MIN_MS`` mit weniger als
      ``SLOW_WORDS_PER_S`` Woertern je Sekunde; das Segment ueberspannt
      vermutlich Stille, Anfang und Ende stimmen dann nicht fuer jeden Satz
      darin, und eine Luecke kann darin verborgen sein.

    Andere Hinweise, die schon an einem Segment haengen, bleiben stehen. Ein
    zweiter Aufruf aendert nichts mehr.
    """
    segments = list(segmente)
    repeats = _repeats(segments)
    checked = []
    for index, (segment, gap) in enumerate(zip(segments, _gaps(segments), strict=True)):
        found = set()
        if index in repeats:
            found.add(REPEAT)
        if gap > GAP_MS:
            found.add(GAP)
        if is_phrase(segment.text):
            found.add(PHRASE)
        if _too_slow(segment):
            found.add(SLOW)
        others = tuple(hint for hint in segment.hinweise if hint not in HINTS)
        checked.append(replace(segment, hinweise=others + tuple(hint for hint in HINTS if hint in found)))
    return checked


# --- JSONL ----------------------------------------------------------------------------------------


def _record(segment: Segment) -> dict:
    return {
        "id": segment.id,
        "t0_ms": segment.t0_ms,
        "t1_ms": segment.t1_ms,
        "text": segment.text,
        "sprecher": segment.sprecher,
        "hinweise": list(segment.hinweise),
    }


def write_jsonl(segmente: Iterable[Segment], path: str | Path) -> Path:
    """Schreibt eine Zeile je Segment (UTF-8, Umlaute im Klartext).

    Erst in eine Datei daneben, dann an ihren Platz: Ein Abbruch hinterlaesst
    nie ein halbes Transkript. Die Datei ist nur fuer den Nutzer lesbar (0600).
    """
    target = Path(path)
    lines = "".join(json.dumps(_record(segment), ensure_ascii=False) + "\n" for segment in segmente)
    handle, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(lines)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return target


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_str(value: object) -> bool:
    return isinstance(value, str)


def _from_record(record: object, where: str) -> Segment:
    if not isinstance(record, dict):
        raise TranscriptError(f"{where}: erwartet ein JSON-Objekt je Zeile.")
    for key, valid in (("id", _is_str), ("t0_ms", _is_int), ("t1_ms", _is_int), ("text", _is_str)):
        if key not in record:
            raise TranscriptError(f"{where}: Feld „{key}“ fehlt.")
        if not valid(record[key]):
            raise TranscriptError(f"{where}: Feld „{key}“ hat den falschen Typ.")
    if record["t1_ms"] < record["t0_ms"]:
        raise TranscriptError(f"{where}: Das Ende (t1_ms) liegt vor dem Anfang (t0_ms).")
    speaker = record.get("sprecher")
    if speaker is not None and not isinstance(speaker, str):
        raise TranscriptError(f"{where}: Feld „sprecher“ muss Text oder null sein.")
    hints = record.get("hinweise", [])
    if not isinstance(hints, list) or not all(isinstance(hint, str) for hint in hints):
        raise TranscriptError(f"{where}: Feld „hinweise“ muss eine Liste von Texten sein.")
    return Segment(record["id"], record["t0_ms"], record["t1_ms"], record["text"], speaker, tuple(hints))


def read_jsonl(path: str | Path) -> list[Segment]:
    """Liest Segmente aus JSONL; leere Zeilen zaehlen nicht, unbekannte Felder werden ignoriert.

    Ein Fehler nennt Datei und Zeile (``TranscriptError``).
    """
    source = Path(path)
    try:
        content = source.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise TranscriptError(f"Datei nicht gefunden: {source}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise TranscriptError(f"{source} lässt sich nicht lesen ({exc}).") from exc
    segments = []
    # Nur an "\n" trennen: Zeichen wie U+2028 duerfen ungeschuetzt in einem JSON-Text stehen.
    for number, line in enumerate(content.split("\n"), start=1):
        if not line.strip():
            continue
        where = f"{source}, Zeile {number}"
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TranscriptError(f"{where}: kein gültiges JSON ({exc.msg}).") from exc
        segments.append(_from_record(record, where))
    return segments


# --- Lesbare Fassung ------------------------------------------------------------------------------


def fmt_time(ms: int) -> str:
    """Zeitmarke "mm:ss", ab einer Stunde "h:mm:ss"; Sekunden werden abgeschnitten."""
    seconds = max(int(ms), 0) // 1000
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


def fmt_duration(ms: float) -> str:
    """Dauer "42 s" oder "3 min 5 s"; Bruchteile einer Sekunde werden abgeschnitten."""
    seconds = max(int(ms), 0) // 1000
    return f"{seconds} s" if seconds < 60 else f"{seconds // 60} min {seconds % 60} s"


def to_markdown(segmente: Iterable[Segment], titel: str) -> str:
    """Lesbare Fassung: eine Zeile je Segment mit ``[mm:ss]``.

    Ein neuer Absatz beginnt, wenn der Sprecher wechselt (dann steht er fett
    darueber, sofern bekannt) oder nach einer Luecke von mehr als ``GAP_MS``
    (gemessen wie in ``check``);
    die Luecke steht als eigene Zeile da. Die Hinweise aus ``check`` stehen
    kursiv hinter dem Text.
    """
    segments = list(segmente)
    lines = [f"# {titel}", "", f"*{summary(segments)}*"]
    previous: Segment | None = None
    for segment, distance in zip(segments, _gaps(segments), strict=True):
        gap = distance > GAP_MS
        new_speaker = previous is None or segment.sprecher != previous.sprecher
        if previous is None or gap or new_speaker:
            lines.append("")
            if gap:
                lines += [f"*— Lücke: {fmt_duration(distance)} ohne Text —*", ""]
            if segment.sprecher and (new_speaker or gap):
                lines.append(f"**{segment.sprecher}**")
        shown = [HINT_LABELS.get(hint, hint) for hint in segment.hinweise if hint != GAP]
        note = f" *(Hinweis: {', '.join(shown)})*" if shown else ""
        lines.append(f"- [{fmt_time(segment.t0_ms)}] {segment.text}{note}")
        previous = segment
    return "\n".join(lines) + "\n"


def summary(segmente: Iterable[Segment]) -> Summary:
    """Dauer (Ende des letzten Segments), Zahl der Segmente und Zahl je Hinweis."""
    segments = list(segmente)
    counted = Counter(hint for segment in segments for hint in segment.hinweise)
    hints = {hint: counted.pop(hint, 0) for hint in HINTS} | dict(sorted(counted.items()))
    duration = max((segment.t1_ms for segment in segments), default=0)
    return Summary(duration, len(segments), hints)


def load(path: str | Path) -> list[Segment]:
    """Segmente aus .jsonl oder .vtt (nach der Endung), geprueft mit ``check``."""
    source = Path(path)
    suffix = source.suffix.casefold()
    if suffix == ".vtt":
        return check(read_vtt(source))
    if suffix == ".jsonl":
        return check(read_jsonl(source))
    raise TranscriptError(f"{source.name}: erwartet wird eine Datei auf .jsonl oder .vtt.")


def main(argv: list[str]) -> int:
    from local_agents.errors import wants_help  # erst hier: errors laedt pydantic_ai

    if wants_help(argv[1:], __doc__):
        return 0
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        segments = load(argv[1])
    except TranscriptError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(to_markdown(segments, Path(argv[1]).name), end="")
    return 0


if __name__ == "__main__":
    from local_agents.errors import guarded  # erst hier: errors laedt pydantic_ai

    sys.exit(guarded(main, sys.argv))
