"""Spracheingabe: eine gesprochene Antwort aufnehmen und lokal in Text umsetzen.

Das Mikrofon liest ``sounddevice``; die Aufnahme endet von selbst, sobald nach
dem Sprechen eine Weile Stille ist. Den Text erkennt Whisper (``pywhispercpp``,
laeuft auf dem Rechner). Das Modell wird beim ersten Gebrauch einmal
heruntergeladen und liegt dann in ``DEFAULT_MODEL_DIR``. Ton und Text verlassen
den Rechner nicht.

Aufnahmen als Datei (etwa ein Kundengespraech von 60 bis 90 Minuten) setzt
``transcribe_file`` in Segmente mit Zeitmarken um (siehe transcript.py):

1. Ton lesen (Code): ``load_audio`` liest die Datei als 16 kHz mono. Ob sie
   schon WAV mit 16 kHz und 16 bit ist, prueft das ``wave``-Modul am Inhalt,
   nicht an der Endung; alles andere wandelt macOS ``afconvert`` in eine
   temporaere WAV um, die danach sofort wieder geloescht wird. Mehrere
   Kanaele werden gemittelt. ``probe_audio`` prueft vorher, ohne etwas zu
   schreiben, ob die Datei ueberhaupt Ton enthaelt.
2. Modelle bereitstellen (Code): ``prepare_whisper`` laedt beim ersten
   Gebrauch das Whisper-Modell und mit ``ensure_vad_model`` das Silero-Modell,
   das Sprechpausen erkennt (VAD), mit Pruefung der SHA-256-Summe. Ohne VAD
   erfindet Whisper in langer Stille Saetze und wiederholt sie in Schleifen.
   Strg+C bricht hier sofort ab; eine halb geladene Datei bleibt nicht liegen.
3. Erkennen (Modell, Whisper lokal): Erkennung mit VAD; jedes fertige Segment
   meldet ``on_segment`` (Fortschritt), Strg+C bricht sauber ab.

Ausprobieren: python -m local_agents.listen
"""

import contextlib
import hashlib
import http.client
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import urllib.request
import wave
from collections.abc import Callable, Iterable
from dataclasses import replace
from functools import partial
from pathlib import Path

from local_agents.transcript import Segment, clean_text, numbered, segment_id

DEFAULT_MODEL = "large-v3-turbo"
DEFAULT_MODEL_DIR = Path.home() / ".local" / "share" / "local-agents" / "whisper"
SAMPLE_RATE = 16000  # erwartet Whisper
BLOCK_SECONDS = 0.1
# Die ersten Bloecke messen das Grundrauschen des Raums.
CALIBRATION_BLOCKS = 3
# Sprache ist deutlich lauter als das Grundrauschen, mindestens aber so laut.
NOISE_FACTOR = 3.0
MIN_THRESHOLD = 0.01
# So viele laute Bloecke am Stueck gelten als Sprechbeginn (kein Tastenklick).
START_BLOCKS = 2


class ListenError(RuntimeError):
    """Mikrofon oder Spracherkennung stehen nicht zur Verfuegung."""


class Endpointer:
    """Entscheidet aus der Lautstaerke je Block, wann die Aufnahme endet.

    ``feed`` bekommt die Lautstaerke (RMS) eines Blocks und gibt True zurueck,
    sobald Schluss ist: nach ``silence`` Sekunden Stille im Anschluss an Sprache,
    nach ``wait`` Sekunden ohne Sprechbeginn oder nach ``limit`` Sekunden.
    """

    def __init__(self, silence: float = 1.5, wait: float = 8.0, limit: float = 45.0) -> None:
        self.silence_blocks = round(silence / BLOCK_SECONDS)
        self.wait_blocks = round(wait / BLOCK_SECONDS)
        self.limit_blocks = round(limit / BLOCK_SECONDS)
        self.blocks = 0
        self.noise: list[float] = []
        self.loud_run = 0
        self.quiet_run = 0
        self.spoke = False

    @property
    def threshold(self) -> float:
        noise = sum(self.noise) / len(self.noise) if self.noise else 0.0
        return max(noise * NOISE_FACTOR, MIN_THRESHOLD)

    def feed(self, level: float) -> bool:
        self.blocks += 1
        if len(self.noise) < CALIBRATION_BLOCKS:
            self.noise.append(level)
            return False
        if level > self.threshold:
            self.loud_run += 1
            self.quiet_run = 0
            self.spoke = self.spoke or self.loud_run >= START_BLOCKS
        else:
            self.loud_run = 0
            self.quiet_run += 1
        if self.spoke and self.quiet_run >= self.silence_blocks:
            return True
        if not self.spoke and self.blocks >= self.wait_blocks:
            return True
        return self.blocks >= self.limit_blocks


def model_dir() -> Path:
    return Path(os.environ.get("LOCAL_AGENTS_WHISPER", DEFAULT_MODEL_DIR))


def find_model(model: str) -> Path | None:
    """Die Datei des Whisper-Modells, wenn sie schon da ist; sonst None.

    Geprueft werden genau die Namen, unter denen pywhispercpp sie findet: ein
    Pfad, ``<model>`` oder ``<model>.bin`` im Modellordner und
    ``ggml-<model>.bin``, wie es sie herunterlaedt. Ein aehnlicher Name zaehlt
    nicht: ``ggml-large-v3-turbo.bin`` ist nicht ``large-v3``.
    """
    folder = model_dir()
    for candidate in (Path(model), folder / model, folder / f"{model}.bin", folder / f"ggml-{model}.bin"):
        if candidate.is_file():
            return candidate
    return None


def record(endpointer: Endpointer | None = None):
    """Nimmt vom Standardmikrofon auf, bis der Sprecher fertig ist.

    Gibt die Aufnahme als float32-Array (16 kHz, mono) zurueck oder None, wenn
    niemand gesprochen hat.
    """
    try:
        import numpy as np
        import sounddevice as sd
    except (ImportError, OSError) as exc:
        raise ListenError(f"Mikrofonaufnahme nicht installiert ({exc}). Siehe README.") from exc
    endpointer = endpointer or Endpointer()
    block = int(SAMPLE_RATE * BLOCK_SECONDS)
    chunks = []
    try:
        with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=block) as stream:
            while True:
                data, _overflowed = stream.read(block)
                chunks.append(data.copy())
                if endpointer.feed(float(np.sqrt(np.mean(np.square(data))))):
                    break
    except Exception as exc:  # PortAudio meldet eigene Fehlerklassen
        raise ListenError(
            f"Kein Zugriff auf das Mikrofon ({exc}). Freigabe: Systemeinstellungen -> "
            "Datenschutz & Sicherheit -> Mikrofon, fuer das Terminal."
        ) from exc
    if not endpointer.spoke:
        return None
    return np.concatenate(chunks).reshape(-1)


def transcribe(audio, model: str = DEFAULT_MODEL, language: str = "de") -> str:
    """Setzt die Aufnahme mit Whisper in Text um."""
    try:
        from pywhispercpp.model import Model
    except ImportError as exc:
        raise ListenError(f"Spracherkennung nicht installiert ({exc}). Siehe README.") from exc
    folder = model_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if find_model(model) is None:
        print(f"Lade das Spracherkennungsmodell {model} einmalig herunter ...", file=sys.stderr)
    try:
        whisper = Model(model, models_dir=str(folder), redirect_whispercpp_logs_to=None)
        segments = whisper.transcribe(audio, language=language, print_progress=False)
    except Exception as exc:
        raise ListenError(f"Spracherkennung gescheitert: {exc}") from exc
    return clean(segment.text for segment in segments)


def clean(parts: Iterable[str]) -> str:
    """Fuegt die erkannten Stuecke zu einer Zeile zusammen."""
    return " ".join(" ".join(part.split()) for part in parts if part.strip())


def listen(
    model: str = DEFAULT_MODEL,
    language: str = "de",
    recorder: Callable[[], object] = record,
    transcriber: Callable[..., str] = transcribe,
) -> str:
    """Nimmt eine gesprochene Antwort auf und gibt sie als Text zurueck.

    Leer, wenn niemand gesprochen hat. ``ListenError``, wenn Mikrofon oder
    Spracherkennung nicht funktionieren.
    """
    audio = recorder()
    if audio is None:
        return ""
    return transcriber(audio, model, language)


# --- Aufnahmen als Datei --------------------------------------------------------------------------

# Silero-VAD fuer whisper.cpp in der gemessenen Fassung (mit VAD keine Schleifen nach langer Stille).
VAD_MODEL = "ggml-silero-v5.1.2.bin"
VAD_URL = f"https://huggingface.co/ggml-org/whisper-vad/resolve/main/{VAD_MODEL}"
VAD_SHA256 = "29940d98d42b91fbd05ce489f3ecf7c72f0a42f027e4875919a28fb4c04ea2cf"
VAD_SIZE = 885_098
AFCONVERT = "afconvert"
AFINFO = "afinfo"
ABORTED = "Transkription abgebrochen; es ist nichts gespeichert."
# So meldet whisper.cpp einen Abschnitt ohne Sprache; das ist kein Text.
BLANK_MARKERS = ("[BLANK_AUDIO]",)

# Ein Lauf von Whisper, fuer Tests ersetzbar. Schluesselwoerter: model, language, initial_prompt, vad,
# new_segment_callback, abort_callback. Gibt Rohsegmente zurueck (t0/t1 in 10-ms-Schritten, text).
WhisperRun = Callable[..., list]


def vad_model_path() -> Path:
    """Wo das VAD-Modell liegt: im Modellordner von Whisper (``LOCAL_AGENTS_WHISPER``)."""
    return model_dir() / VAD_MODEL


def download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _vad_remedy(path: Path) -> str:
    target = shlex.quote(str(path))
    return (
        f"Von Hand laden:\n  curl -L --fail -o {target} {VAD_URL}\n"
        f"und prüfen: shasum -a 256 {target}\n(erwartet: {VAD_SHA256})"
    )


def ensure_vad_model(fetch: Callable[[str], bytes] = download) -> Path:
    """Gibt den Pfad des VAD-Modells zurueck und laedt es, falls es fehlt.

    Eine vorhandene Datei mit falscher Pruefsumme wird nicht benutzt, sondern
    (mit Hinweis) neu geladen. Die neue Datei kommt erst nach der Pruefung von
    Groesse und SHA-256 an ihren Platz. ``ListenError`` mit dem curl-Befehl,
    wenn das Laden scheitert oder die Pruefsumme nicht stimmt.
    """
    path = vad_model_path()
    if path.is_file():
        if _sha256(path.read_bytes()) == VAD_SHA256:
            return path
        print(f"Das VAD-Modell {path} hat nicht die erwartete Prüfsumme; ich lade es neu …", file=sys.stderr)
    else:
        print(
            f"Lade das VAD-Modell (erkennt Sprechpausen, {VAD_SIZE // 1000} KB) einmalig herunter …", file=sys.stderr
        )
    try:
        data = fetch(VAD_URL)
    except (OSError, http.client.HTTPException) as exc:  # URLError und Zeitueberschreitung sind OSError
        raise ListenError(f"Das VAD-Modell ließ sich nicht laden ({exc}).\n{_vad_remedy(path)}") from exc
    if len(data) != VAD_SIZE or _sha256(data) != VAD_SHA256:
        raise ListenError(
            f"Das geladene VAD-Modell hat nicht die erwartete Prüfsumme und wird nicht benutzt.\n{_vad_remedy(path)}"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{VAD_MODEL}.", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return path


def afconvert(
    source: Path,
    target: Path,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> None:
    """Wandelt ``source`` mit macOS ``afconvert`` in WAV um: 16 kHz, 16 bit, Kanaele wie im Original.

    Gemischt wird danach in ``load_audio``: ``afconvert -c 1`` laesst ohne
    ``--mix`` einfach die weiteren Kanaele weg (gemessen), und ``--mix``
    scheitert, wenn es nichts umzuwandeln gibt. Die Kanaele bleiben so auch
    fuer das Trennen der Spuren erhalten (Stufe 4).
    """
    tool = which(AFCONVERT)
    if tool is None:
        raise ListenError(
            "Zum Umwandeln der Aufnahme fehlt afconvert (gehört zu macOS).\n"
            "Abhilfe: die Aufnahme vorher als WAV mit 16 kHz und 16 bit speichern, etwa mit "
            "„ffmpeg -i <aufnahme> -ar 16000 -ac 1 -c:a pcm_s16le <aufnahme>.wav“."
        )
    # Absolute Pfade: Ein Dateiname mit "-" vorne waere sonst eine Option.
    command = [tool, "-f", "WAVE", "-d", f"LEI16@{SAMPLE_RATE}", str(Path(source).absolute()), str(Path(target).absolute())]
    result = run(command, capture_output=True, text=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip() or f"Rückgabewert {result.returncode}"
        raise ListenError(
            f"„{source.name}“ lässt sich nicht in Ton umwandeln (afconvert: {detail}).\n"
            "Ist es eine Audiodatei, etwa m4a, mp3, wav, aiff oder caf?"
        )


def _is_wav16(path: Path) -> bool:
    """Ob die Datei eine WAV mit 16 kHz und 16 bit ist; liest nur den Kopf."""
    try:
        with wave.open(str(path), "rb") as wav:
            return (wav.getsampwidth(), wav.getframerate(), wav.getcomptype()) == (2, SAMPLE_RATE, "NONE")
    except (wave.Error, EOFError, OSError):
        return False


def probe_audio(
    path: Path,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
) -> None:
    """Prueft, ohne etwas zu schreiben, ob ``path`` Ton enthaelt; sonst ``ListenError``.

    Eine WAV mit 16 kHz und 16 bit geht ohne weiteres Werkzeug. Alles andere
    fragt macOS ``afinfo`` (liest nur die Angaben der Datei, keinen Ton).
    Fehlt ``afinfo``, bleibt die Frage offen und es gibt keinen Fehler: Dann
    entscheidet erst die Umwandlung.
    """
    if _is_wav16(path):
        return
    tool = which(AFINFO)
    if tool is None:
        return
    try:
        result = run([tool, str(Path(path).absolute())], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return  # das Werkzeug antwortet nicht; entscheiden soll die Umwandlung
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or "").strip().splitlines()
        detail = lines[0] if lines else f"Rückgabewert {result.returncode}"
        raise ListenError(
            f"„{path.name}“ ist keine Aufnahme, die sich lesen lässt (afinfo: {detail}).\n"
            "Erwartet wird eine Audiodatei, etwa m4a, mp3, wav, aiff oder caf, oder ein WebVTT (.vtt)."
        )


def _read_wav(path: Path):
    """Der Ton einer WAV mit 16 kHz und 16 bit als float32 mono (Kanaele gemittelt); sonst None."""
    import numpy as np

    try:
        with wave.open(str(path), "rb") as wav:
            layout = (wav.getsampwidth(), wav.getframerate(), wav.getcomptype())
            channels = wav.getnchannels()
            if layout != (2, SAMPLE_RATE, "NONE") or channels < 1:
                return None
            raw = wav.readframes(wav.getnframes())
    except (wave.Error, EOFError):  # keine WAV oder eine, die das wave-Modul nicht kennt
        return None
    except OSError as exc:
        raise ListenError(f"„{path.name}“ lässt sich nicht lesen ({exc}).") from exc
    usable = len(raw) - len(raw) % (2 * channels)  # eine abgeschnittene Datei endet mitten im Frame
    samples = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1, dtype=np.float32)
    return samples


def load_audio(
    path: str | Path,
    converter: Callable[[Path, Path], None] = afconvert,
    workdir: str | Path | None = None,
):
    """Liest eine Aufnahme als float32-Array, 16 kHz, mono.

    Was schon WAV mit 16 kHz und 16 bit ist, liest das ``wave``-Modul direkt;
    die Endung zaehlt nicht (auch ``.WAV``, auch eine WAV ohne Endung). Alles
    andere wandelt ``converter`` in eine temporaere WAV um, in einem eigenen
    Ordner unter ``workdir`` (sonst im Temp-Ordner des Systems); sie wird
    gleich nach dem Lesen geloescht, auch wenn etwas scheitert. Mehrere
    Kanaele werden gemittelt; Berater und Kunde auf getrennten Spuren
    auseinanderzuhalten kommt erst in Stufe 4.

    ``ListenError``, wenn die Datei fehlt, nicht lesbar ist oder sich nicht
    umwandeln laesst.
    """
    try:
        import numpy  # noqa: F401
    except ImportError as exc:
        raise ListenError(f"Spracherkennung nicht installiert ({exc}). Siehe README.") from exc
    source = Path(path)
    if not source.is_file():
        raise ListenError(f"Aufnahme nicht gefunden: {source}")
    audio = _read_wav(source)
    if audio is not None:
        return audio
    with tempfile.TemporaryDirectory(prefix="local-agents-ton-", dir=workdir) as folder:
        target = Path(folder) / "ton.wav"
        converter(source, target)
        audio = _read_wav(target) if target.is_file() else None
    if audio is None:
        raise ListenError(f"„{source.name}“: Die Umwandlung hat keine WAV mit {SAMPLE_RATE} Hz und 16 bit ergeben.")
    return audio


def _segment(raw) -> Segment | None:
    """Ein Rohsegment von Whisper als ``Segment`` (ohne Kennung); None, wenn es keinen Text hat."""
    text = clean_text(str(raw.text))
    if not text or text in BLANK_MARKERS:
        return None
    return Segment("", int(raw.t0) * 10, int(raw.t1) * 10, text)


def provide_model(model: str) -> str:
    """Pfad des Whisper-Modells; fehlt es, laedt pywhispercpp es einmalig herunter.

    Der Fortschritt steht auf stderr. Bricht das Laden ab (Strg+C, Netzfehler),
    wird die halbe Datei entfernt; pywhispercpp naehme sie sonst beim naechsten
    Mal unbesehen. ``ListenError``, wenn das Paket fehlt, Whisper den Namen
    nicht kennt oder das Laden scheitert.
    """
    try:
        from pywhispercpp import utils
    except ImportError as exc:
        raise ListenError(f"Spracherkennung nicht installiert ({exc}). Siehe README.") from exc
    found = find_model(model)
    if found is not None:
        return str(found)
    folder = model_dir()
    folder.mkdir(parents=True, exist_ok=True)
    print(f"Lade das Spracherkennungsmodell {model} einmalig herunter ...", file=sys.stderr)
    target = folder / f"ggml-{model}.bin"  # dorthin schreibt pywhispercpp
    try:
        path = utils.resolve_model_path(model, str(folder))
    except BaseException as exc:
        target.unlink(missing_ok=True)  # es fehlte vorher (find_model), also ist es ein Rest dieses Versuchs
        if isinstance(exc, Exception):
            raise ListenError(f"Das Whisper-Modell {model} ließ sich nicht laden ({exc}).") from exc
        raise
    if not path:
        raise ListenError(f"Whisper kennt das Modell „{model}“ nicht (listen_model im Profil prüfen).")
    return path


def prepare_whisper(model: str, vad: bool) -> WhisperRun:
    """Stellt Whisper- und VAD-Modell bereit und gibt den Lauf von ``run_whisper`` dafuer zurueck.

    Laeuft vor der Erkennung und ausserhalb von ``_interrupt_as_flag``, damit
    Strg+C beim ersten, langen Herunterladen sofort wirkt.
    """
    model_path = provide_model(model)
    vad_path = str(ensure_vad_model()) if vad else None
    return partial(run_whisper, model_path=model_path, vad_model_path=vad_path)


def run_whisper(
    audio,
    *,
    model: str,
    language: str,
    initial_prompt: str,
    vad: bool,
    new_segment_callback: Callable[[object], None] | None,
    abort_callback: Callable[[], bool] | None,
    model_path: str | None = None,
    vad_model_path: str | None = None,
) -> list:
    """Whisper ueber ``pywhispercpp``, lokal; mit ``vad`` und dem Modell aus ``ensure_vad_model``.

    ``model_path`` und ``vad_model_path`` kommen aus ``prepare_whisper``; ohne
    sie stellt ``run_whisper`` die Modelle selbst bereit. Die Meldungen von
    whisper.cpp (bei VAD mehrere Zeilen je Sprechabschnitt) gehen nach
    /dev/null; solange Whisper laeuft, gilt das fuer alles, was der Prozess auf
    stderr schreibt.
    """
    try:
        from pywhispercpp import utils
        from pywhispercpp.model import Model
    except ImportError as exc:
        raise ListenError(f"Spracherkennung nicht installiert ({exc}). Siehe README.") from exc
    model_path = model_path or provide_model(model)
    params: dict = {"language": language, "print_progress": False, "vad": vad}
    if vad:
        params["vad_model_path"] = vad_model_path or str(ensure_vad_model())
    if initial_prompt.strip():
        params["initial_prompt"] = initial_prompt
    try:
        with utils.redirect_stderr(to=None):
            whisper = Model(model_path, redirect_whispercpp_logs_to=False)  # umgeleitet ist schon
            segments = whisper.transcribe(
                audio, new_segment_callback=new_segment_callback, abort_callback=abort_callback, **params
            )
            del whisper  # gibt den Speicher frei, solange die Meldungen noch umgeleitet sind
    except ListenError:
        raise
    except Exception as exc:
        raise ListenError(f"Spracherkennung gescheitert: {exc}") from exc
    return segments


@contextlib.contextmanager
def _interrupt_as_flag(flag: list[bool]):
    """Solange Whisper laeuft, setzt Strg+C nur ``flag``, statt ``KeyboardInterrupt`` zu werfen.

    Python fuehrt den Signal-Handler erst aus, wenn wieder Python-Code laeuft,
    also in einem Callback mitten in whisper.cpp; eine Ausnahme liefe dort durch
    C++-Code. Mit der Marke bricht ``abort_callback`` den Lauf sauber ab, und
    ``transcribe_file`` wirft danach ``KeyboardInterrupt``. Nur im Hauptthread
    und nur, wenn niemand sonst SIGINT selbst behandelt.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    previous = signal.getsignal(signal.SIGINT)
    if previous is not signal.default_int_handler:
        yield
        return
    signal.signal(signal.SIGINT, lambda signum, frame: flag.append(True))
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous)


def transcribe_file(
    path: str | Path,
    model: str = DEFAULT_MODEL,
    language: str = "de",
    initial_prompt: str = "",
    vad: bool = True,
    on_segment: Callable[[Segment], None] | None = None,
    should_abort: Callable[[], bool] | None = None,
    loader: Callable[[str | Path], object] = load_audio,
    whisper: WhisperRun | None = None,
) -> list[Segment]:
    """Setzt eine Aufnahme lokal in nummerierte Segmente mit Zeitmarken um.

    ``t0_ms``/``t1_ms`` sind Millisekunden ab Beginn der Aufnahme (Whisper
    zaehlt in 10-ms-Schritten). Segmente ohne Text fallen weg, Leerraum wird
    zusammengefasst; Hinweise setzt erst ``transcript.check``.
    ``initial_prompt`` gibt Whisper eine Vorgabe (Namen, Fachbegriffe); klarheit
    nutzt sie nicht mehr: Mit Vorgabe liess Whisper in der Abnahme am
    2026-12-11 alle Zeilen einer schlecht erkannten Stimme weg.

    ``on_segment`` bekommt jedes fertige Segment schon waehrend des Laufs, mit
    derselben Kennung wie im Ergebnis; Whisper liefert sie in Schueben (je
    Abschnitt von bis zu 30 s Ton mehrere auf einmal). Strg+C (im Hauptthread)
    bricht beim Laden der Modelle sofort und waehrend der Erkennung sauber ab,
    danach kommt ``KeyboardInterrupt``.

    ``should_abort`` ist fuer einen Aufruf ausserhalb des Hauptthreads gedacht
    (geplant: "Mein Tag"), wo Strg+C nicht ankommt; heute nutzt es kein
    Aufrufer. Gibt ``should_abort()`` True zurueck, bricht Whisper mitten im
    Lauf ab (``abort_callback`` von whisper.cpp) und ``transcribe_file`` endet
    mit ``ListenError``; ein halbes Ergebnis gibt es nicht. ``should_abort``
    wird sehr oft gefragt (gemessen rund 100-mal je Sekunde) und muss schnell
    antworten. Ein Fehler in einem der beiden Callbacks bricht ebenso ab und
    wird danach weitergereicht.

    Solange Whisper laeuft, verschluckt ``run_whisper`` alles, was der Prozess
    auf stderr (Deskriptor 2) schreibt, auch ``print(..., file=sys.stderr)``.
    Fortschritt gehoert deshalb nach stdout oder auf ein Duplikat von stderr,
    das vor dem Lauf angelegt wird (so ``klarheit._stderr_lines``).

    ``loader`` und ``whisper`` (siehe ``WhisperRun``) sind fuer Tests ersetzbar;
    ohne ``whisper`` stellt ``prepare_whisper`` die Modelle bereit und es laeuft
    ``run_whisper``.
    """
    audio = loader(path)
    if len(audio) == 0:
        raise ListenError(f"„{Path(path).name}“ enthält keinen Ton.")
    if should_abort is not None and should_abort():
        raise ListenError(ABORTED)
    failures: list[BaseException] = []
    interrupted: list[bool] = []
    aborted = False
    progress = 0

    def segment_ready(raw) -> None:
        nonlocal progress
        try:
            segment = None if failures else _segment(raw)
            if segment is None:
                return
            progress += 1
            on_segment(replace(segment, id=segment_id(progress)))
        except BaseException as exc:  # nicht durch whisper.cpp werfen; nach dem Lauf weiterreichen
            failures.append(exc)

    def abort() -> bool:
        nonlocal aborted
        try:
            if failures or interrupted or aborted:
                return True
            aborted = should_abort is not None and bool(should_abort())
            return aborted
        except BaseException as exc:
            failures.append(exc)
            return True

    run = whisper or prepare_whisper(model, vad)  # Laden der Modelle noch ohne die Marke fuer Strg+C
    with _interrupt_as_flag(interrupted):
        raw_segments = run(
            audio,
            model=model,
            language=language,
            initial_prompt=initial_prompt,
            vad=vad,
            new_segment_callback=segment_ready if on_segment is not None else None,
            abort_callback=abort,  # immer: auch Strg+C kommt hierueber an
        )
    if failures:
        raise failures[0]
    if interrupted:
        raise KeyboardInterrupt
    if aborted:
        raise ListenError(ABORTED)
    return numbered(segment for segment in map(_segment, raw_segments) if segment is not None)


def main(argv: list[str]) -> int:
    from local_agents.profile import ProfileError, load_profile

    try:
        profile = load_profile()
        print("Ich höre zu … (Stille beendet die Aufnahme)", flush=True)
        text = listen(profile.listen_model, profile.listen_language)
    except (ProfileError, ListenError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(f"Verstanden: {text}" if text else "Ich habe nichts gehört.")
    return 0


if __name__ == "__main__":
    from local_agents.errors import guarded  # erst hier: errors laedt pydantic_ai

    sys.exit(guarded(main, sys.argv))
