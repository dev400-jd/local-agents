"""Tests fuer die Spracheingabe (ohne Mikrofon und ohne Whisper)."""

import contextlib
import hashlib
import io
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

os.environ["LOCAL_AGENTS_WHISPER"] = "/gibt/es/nicht/whisper"  # nie den echten Modellordner

from local_agents import listen as listen_module  # noqa: E402
from local_agents.listen import Endpointer, ListenError, clean, listen  # noqa: E402
from local_agents.planner_agent import hear  # noqa: E402
from local_agents.profile import Profile  # noqa: E402
from local_agents.transcript import Segment  # noqa: E402

QUIET, LOUD = 0.002, 0.2


def blocks_until_end(levels: list[float], **settings) -> int | None:
    endpointer = Endpointer(**settings)
    for index, level in enumerate(levels, start=1):
        if endpointer.feed(level):
            return index
    return None


class TestEndpointer(unittest.TestCase):
    def test_stops_after_silence_following_speech(self) -> None:
        levels = [QUIET] * 5 + [LOUD] * 10 + [QUIET] * 30
        self.assertEqual(blocks_until_end(levels, silence=1.5), 5 + 10 + 15)

    def test_short_pause_does_not_end_the_recording(self) -> None:
        levels = [QUIET] * 3 + [LOUD] * 5 + [QUIET] * 10 + [LOUD] * 5 + [QUIET] * 15
        self.assertEqual(blocks_until_end(levels, silence=1.5), len(levels))

    def test_gives_up_if_nobody_speaks(self) -> None:
        endpointer = Endpointer(wait=2.0)
        ended = [endpointer.feed(QUIET) for _ in range(20)]
        self.assertEqual((ended.index(True), endpointer.spoke), (19, False))

    def test_single_click_is_not_speech(self) -> None:
        endpointer = Endpointer(wait=1.0)
        for level in [QUIET] * 3 + [LOUD] + [QUIET] * 6:
            endpointer.feed(level)
        self.assertFalse(endpointer.spoke)

    def test_threshold_follows_room_noise(self) -> None:
        noisy = Endpointer()
        for _ in range(3):
            noisy.feed(0.05)
        self.assertAlmostEqual(noisy.threshold, 0.15)
        self.assertEqual(Endpointer().threshold, 0.01)

    def test_hard_limit(self) -> None:
        self.assertEqual(blocks_until_end([QUIET] * 3 + [LOUD] * 100, limit=5.0), 50)


class TestListen(unittest.TestCase):
    def test_transcribes_the_recording(self) -> None:
        calls = []

        def transcriber(audio, model, language):
            calls.append((audio, model, language))
            return "ja passt"

        self.assertEqual(listen("small", "de", lambda: "AUDIO", transcriber), "ja passt")
        self.assertEqual(calls, [("AUDIO", "small", "de")])

    def test_silence_is_not_transcribed(self) -> None:
        self.assertEqual(listen(recorder=lambda: None, transcriber=self.fail), "")

    def test_clean_joins_segments(self) -> None:
        self.assertEqual(clean([" Ja,  passt. ", " ", "Danke."]), "Ja, passt. Danke.")


class TestHear(unittest.TestCase):
    def hear(self, listener) -> tuple[str, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            answer = hear(Profile(listen_model="small"), listener)
        return answer, out.getvalue()

    def test_shows_what_was_understood(self) -> None:
        answer, text = self.hear(lambda model, language: f"Daily raus ({model}, {language})")
        self.assertEqual(answer, "Daily raus (small, de)")
        self.assertIn("Ich höre zu", text)
        self.assertIn("Verstanden: Daily raus (small, de)\n", text)

    def test_nothing_heard_or_broken_microphone_leads_to_typing(self) -> None:
        self.assertEqual(self.hear(lambda model, language: ""), ("", "\nIch höre zu … (Stille beendet die Aufnahme)\nIch habe nichts gehört.\n"))

        def broken(model: str, language: str) -> str:
            raise ListenError("kein Mikrofon")

        answer, text = self.hear(broken)
        self.assertEqual(answer, "")
        self.assertIn("(Spracheingabe nicht möglich: kein Mikrofon)", text)


def write_wav(path: Path, samples, rate: int, width: int = 2) -> Path:
    """Schreibt int16-Werte (Form (n,) oder (n, Kanaele)) als PCM-WAV."""
    data = np.asarray(samples, dtype=np.int16)
    channels = 1 if data.ndim == 1 else data.shape[1]
    raw = data.tobytes() if width == 2 else b"".join(int(v).to_bytes(width, "little", signed=True) for v in data.reshape(-1))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(width)
        wav.setframerate(rate)
        wav.writeframes(raw)
    return path


class Converter:
    """Nachbau von afconvert: schreibt eine WAV mit 16 kHz (Kanaele wie vorgegeben) und merkt sich die Aufrufe."""

    def __init__(self, samples=None, rate: int = 16000, fail: Exception | None = None) -> None:
        self.samples = np.array([1000, 2000, 3000], dtype=np.int16) if samples is None else samples
        self.rate = rate
        self.fail = fail
        self.calls: list[tuple[Path, Path]] = []

    def __call__(self, source: Path, target: Path) -> None:
        self.calls.append((source, target))
        write_wav(target, self.samples, self.rate)
        if self.fail is not None:
            raise self.fail


def no_converter(source: Path, target: Path) -> None:
    raise AssertionError(f"{source.name} haette direkt gelesen werden muessen")


class TestLoadAudio(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.dir = Path(self.folder.name)

    def test_reads_16k_mono_directly(self) -> None:
        path = write_wav(self.dir / "aufnahme.wav", [0, 16384, -32768, 32767], 16000)
        audio = listen_module.load_audio(path, converter=no_converter)
        self.assertEqual(audio.dtype, np.float32)
        np.testing.assert_allclose(audio, [0.0, 0.5, -1.0, 32767 / 32768])

    def test_suffix_does_not_matter(self) -> None:
        for name in ("AUFNAHME.WAV", "aufnahme", "aufnahme.m4a"):
            with self.subTest(name=name):
                path = write_wav(self.dir / name, [100, 200], 16000)
                self.assertEqual(len(listen_module.load_audio(path, converter=no_converter)), 2)

    def test_16k_stereo_is_mixed_directly(self) -> None:
        path = write_wav(self.dir / "zwei_spuren.wav", [[1000, 3000], [-1000, 1000]], 16000)
        audio = listen_module.load_audio(path, converter=no_converter)
        np.testing.assert_allclose(audio, [2000 / 32768, 0.0])

    def test_44k_stereo_goes_through_the_converter_and_is_mixed(self) -> None:
        source = write_wav(self.dir / "aufnahme.WAV", np.zeros((441, 2), dtype=np.int16), 44100)
        converter = Converter(samples=np.array([[0, 2000], [4000, 4000]], dtype=np.int16))
        audio = listen_module.load_audio(source, converter=converter, workdir=self.dir)
        np.testing.assert_allclose(audio, [1000 / 32768, 4000 / 32768])
        (called_source, target), = converter.calls
        self.assertEqual(called_source, source)
        self.assertEqual(target.parent.parent, self.dir)  # eigener Ordner unter workdir
        self.assertEqual(list(self.dir.iterdir()), [source])  # die temporaere WAV ist wieder weg

    def test_other_formats_go_through_the_converter(self) -> None:
        cases = {
            "aufnahme.m4a": lambda path: path.write_bytes(b"\x00\x00\x00\x20ftypM4A " + bytes(64)),
            "kaputt.wav": lambda path: path.write_bytes(b"kein Ton"),
            "24bit.wav": lambda path: write_wav(path, [1, 2, 3], 16000, width=3),
            "8khz.wav": lambda path: write_wav(path, [1, 2, 3], 8000),
        }
        for name, make in cases.items():
            with self.subTest(name=name):
                make(self.dir / name)
                converter = Converter()
                audio = listen_module.load_audio(self.dir / name, converter=converter)
                np.testing.assert_allclose(audio, np.array([1000, 2000, 3000]) / 32768)
                self.assertEqual(len(converter.calls), 1)
                self.assertFalse(converter.calls[0][1].parent.exists())  # Temp-Ordner geloescht

    def test_temporary_file_is_removed_when_conversion_fails(self) -> None:
        source = self.dir / "aufnahme.m4a"
        source.write_bytes(b"kein Ton")
        converter = Converter(fail=ListenError("afconvert scheitert"))
        with self.assertRaisesRegex(ListenError, "afconvert scheitert"):
            listen_module.load_audio(source, converter=converter, workdir=self.dir)
        self.assertEqual(list(self.dir.iterdir()), [source])

    def test_unusable_conversion(self) -> None:
        source = self.dir / "aufnahme.m4a"
        source.write_bytes(b"kein Ton")
        with self.assertRaisesRegex(ListenError, "keine WAV mit 16000 Hz"):
            listen_module.load_audio(source, converter=Converter(rate=44100))
        with self.assertRaisesRegex(ListenError, "keine WAV mit 16000 Hz"):
            listen_module.load_audio(source, converter=lambda source, target: None)

    def test_truncated_wav_is_read_up_to_the_last_whole_frame(self) -> None:
        path = write_wav(self.dir / "abgeschnitten.wav", [[1, 2], [3, 4], [5, 6]], 16000)
        path.write_bytes(path.read_bytes()[:-3])
        self.assertEqual(len(listen_module.load_audio(path, converter=no_converter)), 2)

    def test_missing_file(self) -> None:
        with self.assertRaisesRegex(ListenError, "Aufnahme nicht gefunden"):
            listen_module.load_audio(self.dir / "fehlt.m4a", converter=no_converter)
        with self.assertRaisesRegex(ListenError, "Aufnahme nicht gefunden"):
            listen_module.load_audio(self.dir, converter=no_converter)

    @unittest.skipUnless(shutil.which("afconvert"), "afconvert gibt es nur unter macOS")
    def test_real_afconvert_keeps_the_second_channel(self) -> None:
        # Gemessen: "afconvert -c 1" ohne --mix laesst den zweiten Kanal einfach weg.
        tone = (np.sin(np.arange(44100) * 2 * np.pi * 440 / 44100) * 16000).astype(np.int16)
        path = write_wav(self.dir / "rechts.wav", np.stack([np.zeros_like(tone), tone], axis=1), 44100)
        audio = listen_module.load_audio(path, workdir=self.dir)
        rms = float(np.sqrt(np.mean(np.square(audio))))
        self.assertAlmostEqual(len(audio), 16000, delta=10)
        self.assertAlmostEqual(rms, 16000 / 32768 / np.sqrt(2) / 2, delta=0.01)  # gemittelt: halbe Amplitude
        self.assertEqual(list(self.dir.iterdir()), [path])


class TestAfconvert(unittest.TestCase):
    def test_command_keeps_channels(self) -> None:
        calls = []

        def run(command, **settings):
            calls.append((command, settings))
            return subprocess.CompletedProcess(command, 0, "", "")

        listen_module.afconvert(Path("/a/in.m4a"), Path("/b/out.wav"), run=run, which=lambda name: f"/usr/bin/{name}")
        self.assertEqual(
            calls,
            [
                (
                    ["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@16000", "/a/in.m4a", "/b/out.wav"],
                    {"capture_output": True, "text": True},
                )
            ],
        )

    def test_failure_names_file_and_reason(self) -> None:
        def run(command, **settings):
            return subprocess.CompletedProcess(command, 1, "", "Error: Couldn't open input file ('typ?')\n")

        with self.assertRaises(ListenError) as caught:
            listen_module.afconvert(Path("/a/notiz.txt"), Path("/b/out.wav"), run=run, which=lambda name: name)
        self.assertIn("„notiz.txt“ lässt sich nicht in Ton umwandeln", str(caught.exception))
        self.assertIn("Couldn't open input file", str(caught.exception))

    def test_missing_afconvert_has_remedy(self) -> None:
        with self.assertRaises(ListenError) as caught:
            listen_module.afconvert(Path("a.m4a"), Path("b.wav"), run=self.fail, which=lambda name: None)
        self.assertIn("fehlt afconvert", str(caught.exception))
        self.assertIn("ffmpeg -i", str(caught.exception))


class TestProbeAudio(unittest.TestCase):
    """Pruefung vor dem Verschieben: liest nur, schreibt nichts."""

    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.dir = Path(self.folder.name)

    def probe(self, path: Path, returncode: int | None = 0, stderr: str = "") -> list:
        calls = []

        def run(command, **settings):
            calls.append(command)
            return subprocess.CompletedProcess(command, returncode, "", stderr)

        which = (lambda name: None) if returncode is None else (lambda name: f"/usr/bin/{name}")
        listen_module.probe_audio(path, run=run, which=which)
        return calls

    def test_16k_wav_needs_no_tool(self) -> None:
        path = write_wav(self.dir / "aufnahme.WAV", [1, 2, 3], 16000)
        self.assertEqual(self.probe(path, returncode=1), [])

    def test_other_files_ask_afinfo(self) -> None:
        path = self.dir / "aufnahme.m4a"
        path.write_bytes(b"Platzhalter")
        self.assertEqual(self.probe(path), [["/usr/bin/afinfo", str(path)]])
        with self.assertRaises(ListenError) as caught:
            self.probe(path, returncode=1, stderr="AudioFileOpen failed ('typ?')\n")
        self.assertIn("„aufnahme.m4a“ ist keine Aufnahme", str(caught.exception))
        self.assertIn("AudioFileOpen failed", str(caught.exception))

    def test_without_afinfo_the_question_stays_open(self) -> None:
        path = self.dir / "aufnahme.m4a"
        path.write_bytes(b"Platzhalter")
        self.assertEqual(self.probe(path, returncode=None), [])

    @unittest.skipUnless(shutil.which("afinfo"), "afinfo gibt es nur unter macOS")
    def test_real_afinfo(self) -> None:
        picture = self.dir / "board-foto.png"
        picture.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(64))
        empty = self.dir / "leer.m4a"
        empty.write_bytes(b"")
        for path in (picture, empty):
            with self.subTest(path=path.name), self.assertRaises(ListenError):
                listen_module.probe_audio(path)
        listen_module.probe_audio(write_wav(self.dir / "ton.wav", np.zeros(4410, dtype=np.int16), 44100))
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["board-foto.png", "leer.m4a", "ton.wav"])


class TestFindModel(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.models = Path(self.folder.name)
        patcher = mock.patch.dict(os.environ, {"LOCAL_AGENTS_WHISPER": str(self.models)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_only_the_exact_names_count(self) -> None:
        for name in ("ggml-large-v3-turbo.bin", "ggml-small.en-tdrz.bin", "ggml-small-q5_1.bin"):
            (self.models / name).write_bytes(b"x")
        self.assertIsNone(listen_module.find_model("large-v3"))
        self.assertIsNone(listen_module.find_model("small"))
        self.assertEqual(listen_module.find_model("large-v3-turbo"), self.models / "ggml-large-v3-turbo.bin")
        (self.models / "eigenes.bin").write_bytes(b"x")
        self.assertEqual(listen_module.find_model("eigenes"), self.models / "eigenes.bin")
        self.assertEqual(listen_module.find_model(str(self.models / "eigenes.bin")), self.models / "eigenes.bin")


class TestProvideModel(unittest.TestCase):
    """Laden des Whisper-Modells mit nachgebautem pywhispercpp (kein Netz)."""

    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.models = Path(self.folder.name) / "whisper"
        self.error: BaseException | None = None
        self.resolved: list[str] = []
        test = self

        def resolve_model_path(model, folder):
            test.resolved.append(model)
            target = Path(folder) / f"ggml-{model}.bin"
            target.write_bytes(b"halb")  # wie pywhispercpp: direkt an den Zielpfad
            if test.error is not None:
                raise test.error
            return str(target) if model != "unbekannt" else None

        utils = types.ModuleType("pywhispercpp.utils")
        utils.resolve_model_path = resolve_model_path
        package = types.ModuleType("pywhispercpp")
        package.utils = utils
        for patcher in (
            mock.patch.dict(sys.modules, {"pywhispercpp": package, "pywhispercpp.utils": utils}),
            mock.patch.dict(os.environ, {"LOCAL_AGENTS_WHISPER": str(self.models)}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def provide(self, model: str = "small") -> str:
        with contextlib.redirect_stderr(io.StringIO()):
            return listen_module.provide_model(model)

    def test_downloads_once(self) -> None:
        self.assertEqual(self.provide(), str(self.models / "ggml-small.bin"))
        self.assertEqual(self.provide(), str(self.models / "ggml-small.bin"))
        self.assertEqual(self.resolved, ["small"])

    def test_ctrl_c_while_loading_leaves_no_half_file(self) -> None:
        self.error = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.provide()
        self.assertEqual(list(self.models.iterdir()), [])

    def test_network_error_leaves_no_half_file(self) -> None:
        self.error = ConnectionError("Netz weg")
        with self.assertRaisesRegex(ListenError, "Das Whisper-Modell small ließ sich nicht laden \\(Netz weg\\)"):
            self.provide()
        self.assertEqual(list(self.models.iterdir()), [])

    def test_unknown_model(self) -> None:
        with self.assertRaisesRegex(ListenError, "kennt das Modell „unbekannt“ nicht"):
            self.provide("unbekannt")


FAKE_VAD = b"silero" * 100


class TestEnsureVadModel(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.dir = Path(self.folder.name) / "whisper"
        for patcher in (
            mock.patch.dict(os.environ, {"LOCAL_AGENTS_WHISPER": str(self.dir)}),
            mock.patch.object(listen_module, "VAD_SHA256", hashlib.sha256(FAKE_VAD).hexdigest()),
            mock.patch.object(listen_module, "VAD_SIZE", len(FAKE_VAD)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.path = self.dir / listen_module.VAD_MODEL
        self.fetched: list[str] = []

    def fetch(self, data: bytes = FAKE_VAD, error: Exception | None = None):
        def fetch(url: str) -> bytes:
            self.fetched.append(url)
            if error is not None:
                raise error
            return data

        return fetch

    def ensure(self, fetch) -> tuple[Path, str]:
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            path = listen_module.ensure_vad_model(fetch=fetch)
        return path, err.getvalue()

    def test_constants_match_the_measured_model(self) -> None:
        self.assertEqual(listen_module.VAD_MODEL, "ggml-silero-v5.1.2.bin")
        self.assertTrue(listen_module.VAD_URL.startswith("https://huggingface.co/ggml-org/whisper-vad/"))
        self.assertTrue(listen_module.VAD_URL.endswith("/ggml-silero-v5.1.2.bin"))
        self.assertEqual(listen_module.vad_model_path(), self.path)

    def test_downloads_once_when_missing(self) -> None:
        path, err = self.ensure(self.fetch())
        self.assertEqual((path, path.read_bytes()), (self.path, FAKE_VAD))
        self.assertEqual(self.fetched, [listen_module.VAD_URL])
        self.assertIn("einmalig herunter", err)
        self.assertEqual(self.ensure(self.fetch(error=AssertionError("nicht noch einmal laden")))[0], self.path)
        self.assertEqual(len(self.fetched), 1)
        self.assertEqual([p.name for p in self.dir.iterdir()], [listen_module.VAD_MODEL])

    def test_wrong_checksum_is_not_installed(self) -> None:
        for data in (FAKE_VAD[:-1] + b"X", FAKE_VAD + b"!"):
            with self.subTest(size=len(data)):
                with self.assertRaises(ListenError) as caught:
                    self.ensure(self.fetch(data))
                self.assertIn("nicht die erwartete Prüfsumme", str(caught.exception))
                self.assertIn(f"curl -L --fail -o {self.path} {listen_module.VAD_URL}", str(caught.exception))
                self.assertFalse(self.dir.exists() and any(self.dir.iterdir()))

    def test_existing_file_with_wrong_checksum_is_replaced(self) -> None:
        self.dir.mkdir(parents=True)
        self.path.write_bytes(b"halb geladen")
        path, err = self.ensure(self.fetch())
        self.assertEqual(path.read_bytes(), FAKE_VAD)
        self.assertIn("nicht die erwartete Prüfsumme; ich lade es neu", err)

    def test_existing_bad_file_is_not_used_when_download_fails(self) -> None:
        self.dir.mkdir(parents=True)
        self.path.write_bytes(b"halb geladen")
        with self.assertRaises(ListenError) as caught:
            self.ensure(self.fetch(error=urllib.error.URLError("keine Verbindung")))
        self.assertIn("ließ sich nicht laden", str(caught.exception))
        self.assertIn("keine Verbindung", str(caught.exception))
        self.assertIn("shasum -a 256", str(caught.exception))

    def test_network_errors(self) -> None:
        for error in (TimeoutError("Zeit"), urllib.error.HTTPError(listen_module.VAD_URL, 404, "Not Found", {}, None)):
            with self.subTest(error=type(error).__name__):
                with self.assertRaisesRegex(ListenError, "ließ sich nicht laden"):
                    self.ensure(self.fetch(error=error))


class FakeWhisper:
    """Nachbau eines Whisper-Laufs: liefert Rohsegmente (t0/t1 in 10-ms-Schritten) und ruft die Callbacks."""

    def __init__(self, raw: list, after_segment=None) -> None:
        self.raw = raw
        self.after_segment = after_segment  # laeuft nach jedem Segment, etwa ein simuliertes Strg+C
        self.calls: list[dict] = []
        self.audio = None

    def __call__(self, audio, **settings) -> list:
        self.audio = audio
        self.calls.append(settings)
        done = []
        for raw in self.raw:
            abort = settings["abort_callback"]
            if abort is not None and abort():
                return done
            done.append(raw)
            if settings["new_segment_callback"] is not None:
                settings["new_segment_callback"](raw)
            if self.after_segment is not None:
                self.after_segment()
        return done


def raw(t0: int, t1: int, text: str) -> SimpleNamespace:
    return SimpleNamespace(t0=t0, t1=t1, text=text)


RAW = [
    raw(3, 412, " Guten Tag,  wir haben  240 Mitarbeiter. "),
    raw(412, 500, "   "),
    raw(500, 700, "[BLANK_AUDIO]"),
    raw(700, 1234, "Das Budget liegt bei 75.000 Euro."),
]
AUDIO = np.zeros(1600, dtype=np.float32)


class TestTranscribeFile(unittest.TestCase):
    def transcribe(self, whisper, **settings) -> list[Segment]:
        loaded = []

        def loader(path):
            loaded.append(path)
            return AUDIO

        segments = listen_module.transcribe_file("gespraech.m4a", loader=loader, whisper=whisper, **settings)
        self.assertEqual(loaded, ["gespraech.m4a"])
        return segments

    def test_times_ids_and_text(self) -> None:
        self.assertEqual(
            self.transcribe(FakeWhisper(RAW)),
            [
                Segment("S0001", 30, 4120, "Guten Tag, wir haben 240 Mitarbeiter."),
                Segment("S0002", 7000, 12340, "Das Budget liegt bei 75.000 Euro."),
            ],
        )

    def test_settings_reach_whisper(self) -> None:
        whisper = FakeWhisper(RAW)
        self.transcribe(whisper)
        self.assertIs(whisper.audio, AUDIO)
        (settings,) = whisper.calls
        self.assertFalse(settings.pop("abort_callback")())  # immer da, damit Strg+C ankommt
        self.assertEqual(
            settings,
            {
                "model": listen_module.DEFAULT_MODEL,
                "language": "de",
                "initial_prompt": "",
                "vad": True,
                "new_segment_callback": None,
            },
        )
        whisper = FakeWhisper(RAW)
        self.transcribe(whisper, model="small", language="en", initial_prompt="Muster GmbH, Kennzahlen", vad=False)
        settings = whisper.calls[0]
        self.assertEqual(
            (settings["model"], settings["language"], settings["initial_prompt"], settings["vad"]),
            ("small", "en", "Muster GmbH, Kennzahlen", False),
        )

    def test_progress_has_the_same_ids_as_the_result(self) -> None:
        seen = []
        segments = self.transcribe(FakeWhisper(RAW), on_segment=seen.append)
        self.assertEqual(seen, segments)

    def test_abort_during_the_run(self) -> None:
        seen = []
        with self.assertRaisesRegex(ListenError, "abgebrochen"):
            self.transcribe(FakeWhisper(RAW), on_segment=seen.append, should_abort=lambda: bool(seen))
        self.assertEqual([segment.id for segment in seen], ["S0001"])

    def test_abort_before_the_run(self) -> None:
        with self.assertRaisesRegex(ListenError, "abgebrochen"):
            self.transcribe(self.fail, should_abort=lambda: True)

    def test_error_in_progress_stops_the_run_and_is_raised(self) -> None:
        whisper = FakeWhisper(RAW)
        calls = []

        def broken(segment: Segment) -> None:
            calls.append(segment.id)
            raise ValueError("Anzeige kaputt")

        with self.assertRaisesRegex(ValueError, "Anzeige kaputt"):
            self.transcribe(whisper, on_segment=broken)
        self.assertEqual(calls, ["S0001"])  # danach fragt Whisper nach Abbruch und hoert auf

    def test_error_in_should_abort_is_raised(self) -> None:
        def broken() -> bool:
            raise ValueError("Abfrage kaputt")

        with self.assertRaisesRegex(ValueError, "Abfrage kaputt"):
            self.transcribe(FakeWhisper(RAW), should_abort=self.second_call(broken))

    def second_call(self, then):
        """Erster Aufruf False (vor dem Lauf), danach ``then``."""
        calls = []

        def should_abort() -> bool:
            calls.append(1)
            return False if len(calls) == 1 else then()

        return should_abort

    def test_empty_audio(self) -> None:
        with self.assertRaisesRegex(ListenError, "enthält keinen Ton"):
            listen_module.transcribe_file("leer.wav", loader=lambda path: AUDIO[:0], whisper=self.fail)

    def test_models_are_provided_before_ctrl_c_becomes_a_flag(self) -> None:
        handlers = []
        prepared = []

        def prepare(model, vad):
            prepared.append((model, vad))
            handlers.append(signal.getsignal(signal.SIGINT))

            def run(audio, **settings):
                handlers.append(signal.getsignal(signal.SIGINT))
                return RAW

            return run

        with mock.patch.object(listen_module, "prepare_whisper", prepare):
            segments = listen_module.transcribe_file("x.wav", model="small", vad=False, loader=lambda path: AUDIO)
            listen_module.transcribe_file("x.wav", loader=lambda path: AUDIO, whisper=FakeWhisper(RAW))
        self.assertEqual(len(segments), 2)
        self.assertEqual(prepared, [("small", False)])  # mit eigenem whisper (Tests) wird nichts bereitgestellt
        self.assertIs(handlers[0], signal.default_int_handler)  # beim Laden wirkt Strg+C sofort
        self.assertIsNot(handlers[1], signal.default_int_handler)  # waehrend der Erkennung nur als Marke


class TestInterrupt(unittest.TestCase):
    """Strg+C waehrend Whisper laeuft: Marke statt Ausnahme im Callback, danach KeyboardInterrupt."""

    def setUp(self) -> None:
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def tearDown(self) -> None:
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)  # wiederhergestellt

    @staticmethod
    def press_ctrl_c() -> None:
        """Ruft den Handler, den Python bei SIGINT ausfuehren wuerde."""
        signal.getsignal(signal.SIGINT)(signal.SIGINT, None)

    def test_ctrl_c_stops_whisper_and_raises_afterwards(self) -> None:
        whisper = FakeWhisper(RAW, after_segment=self.press_ctrl_c)
        seen = []
        with self.assertRaises(KeyboardInterrupt):
            listen_module.transcribe_file("x.wav", loader=lambda path: AUDIO, whisper=whisper, on_segment=seen.append)
        self.assertEqual([segment.id for segment in seen], ["S0001"])  # danach hat Whisper aufgehoert

    def test_ctrl_c_without_callbacks(self) -> None:
        with self.assertRaises(KeyboardInterrupt):
            listen_module.transcribe_file(
                "x.wav", loader=lambda path: AUDIO, whisper=FakeWhisper(RAW, after_segment=self.press_ctrl_c)
            )

    def test_handler_is_restored_after_errors(self) -> None:
        def broken(audio, **settings):
            raise ListenError("Whisper kaputt")

        with self.assertRaisesRegex(ListenError, "Whisper kaputt"):
            listen_module.transcribe_file("x.wav", loader=lambda path: AUDIO, whisper=broken)

    def test_own_handler_and_other_threads_are_left_alone(self) -> None:
        seen = []

        def whisper(audio, **settings):
            seen.append(signal.getsignal(signal.SIGINT))
            return []

        def own(signum, frame):
            return None

        previous = signal.signal(signal.SIGINT, own)
        try:
            listen_module.transcribe_file("x.wav", loader=lambda path: AUDIO, whisper=whisper)
        finally:
            signal.signal(signal.SIGINT, previous)
        worker = threading.Thread(
            target=listen_module.transcribe_file, args=("x.wav",), kwargs={"loader": lambda path: AUDIO, "whisper": whisper}
        )
        worker.start()
        worker.join()
        self.assertEqual(seen, [own, signal.default_int_handler])


class TestRunWhisper(unittest.TestCase):
    """Die Anbindung an pywhispercpp, mit nachgebautem Paket (kein Modell, kein Whisper)."""

    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.models = Path(self.folder.name)
        (self.models / "ggml-small.bin").write_bytes(b"")
        self.made: list[tuple[str, dict]] = []
        self.transcribed: list[dict] = []
        self.redirected: list[object] = []
        test = self

        class Model:
            def __init__(self, model, **settings) -> None:
                test.made.append((model, settings))

            def transcribe(self, audio, **settings):
                test.transcribed.append(settings)
                if getattr(test, "error", None):
                    raise test.error
                return [raw(0, 100, "Hallo")]

        @contextlib.contextmanager
        def redirect_stderr(to=False):
            self.redirected.append(to)
            yield

        utils = types.ModuleType("pywhispercpp.utils")
        utils.redirect_stderr = redirect_stderr
        utils.resolve_model_path = lambda model, folder: str(Path(folder) / f"ggml-{model}.bin")
        model_module = types.ModuleType("pywhispercpp.model")
        model_module.Model = Model
        package = types.ModuleType("pywhispercpp")
        package.utils, package.model = utils, model_module
        modules = {"pywhispercpp": package, "pywhispercpp.utils": utils, "pywhispercpp.model": model_module}
        for patcher in (
            mock.patch.dict(sys.modules, modules),
            mock.patch.dict(os.environ, {"LOCAL_AGENTS_WHISPER": str(self.models)}),
            mock.patch.object(listen_module, "ensure_vad_model", lambda: Path("/modelle/vad.bin")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_whisper(self, **settings) -> list:
        defaults = {
            "model": "small",
            "language": "de",
            "initial_prompt": "",
            "vad": True,
            "new_segment_callback": None,
            "abort_callback": None,
        }
        return listen_module.run_whisper(AUDIO, **(defaults | settings))

    def test_vad_and_settings(self) -> None:
        def progress(segment):
            return None

        def abort():
            return False

        self.assertEqual([r.text for r in self.run_whisper(new_segment_callback=progress, abort_callback=abort)], ["Hallo"])
        self.assertEqual(self.made, [(str(self.models / "ggml-small.bin"), {"redirect_whispercpp_logs_to": False})])
        self.assertEqual(
            self.transcribed,
            [
                {
                    "new_segment_callback": progress,
                    "abort_callback": abort,
                    "language": "de",
                    "print_progress": False,
                    "vad": True,
                    "vad_model_path": "/modelle/vad.bin",
                }
            ],
        )
        self.assertEqual(self.redirected, [None])  # Meldungen von whisper.cpp nach /dev/null

    def test_without_vad_with_prompt(self) -> None:
        self.run_whisper(vad=False, initial_prompt="Muster GmbH")
        settings = self.transcribed[0]
        self.assertEqual((settings["vad"], settings["initial_prompt"]), (False, "Muster GmbH"))
        self.assertNotIn("vad_model_path", settings)

    def test_whisper_errors_become_listen_errors(self) -> None:
        self.error = RuntimeError("Metal kaputt")
        with self.assertRaisesRegex(ListenError, "Spracherkennung gescheitert: Metal kaputt"):
            self.run_whisper()

    def test_prepared_paths_are_used(self) -> None:
        with mock.patch.object(listen_module, "ensure_vad_model", self.fail):
            run = listen_module.prepare_whisper("small", vad=False)
            run(AUDIO, model="small", language="de", initial_prompt="", vad=False,
                new_segment_callback=None, abort_callback=None)  # fmt: skip
            self.run_whisper(model_path="/modelle/eigenes.bin", vad_model_path="/modelle/vad-eigen.bin")
        self.assertEqual([made[0] for made in self.made], [str(self.models / "ggml-small.bin"), "/modelle/eigenes.bin"])
        self.assertEqual(self.transcribed[1]["vad_model_path"], "/modelle/vad-eigen.bin")


if __name__ == "__main__":
    unittest.main()
