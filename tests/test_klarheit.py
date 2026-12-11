"""Tests fuer den Befehl klarheit (Stufe 1): Einwilligung, Lauf, Transkript, Liste, Loeschen, Einrichten.

Alles laeuft in temporaeren Ordnern (LOCAL_AGENTS_KLARHEIT_DIR). Whisper und die Pruefung der Aufnahme
(afinfo) sind nachgebaut; nie der echte Datenordner, das echte Profil oder der echte Katalog.
"""

import contextlib
import errno
import io
import json
import os
import stat
import sys
import tempfile
import unittest
import wave
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ["LOCAL_AGENTS_PROFILE"] = "/gibt/es/nicht/profile.toml"  # nie das echte Profil
os.environ["LOCAL_AGENTS_KLARHEIT_KATALOG"] = "/gibt/es/nicht/klarheit-katalog.toml"  # nie den echten Katalog
os.environ["LOCAL_AGENTS_KLARHEIT_DIR"] = "/gibt/es/nicht/klarheit"  # nie den echten Datenordner
os.environ["LOCAL_AGENTS_WHISPER"] = "/gibt/es/nicht/whisper"  # nie die echten Modelle

from local_agents import klarheit, listen, transcript  # noqa: E402
from local_agents.klarheit import CONSENT_QUESTION, CUSTOMER_QUESTION, progress_reporter  # noqa: E402
from local_agents.listen import ListenError  # noqa: E402
from local_agents.transcript import Segment  # noqa: E402

NOW = datetime(2026, 12, 10, 14, 30, 12, tzinfo=timezone(timedelta(hours=1)))
RUN_ID = "20261210-143012"
EXAMPLE_CATALOG = Path(__file__).resolve().parent.parent / "klarheit.example.toml"
CONSENT = [
    "--einwilligung-am", "2026-12-10",
    "--einwilligung-durch", "alle Beteiligten",
    "--einwilligung-form", "mündlich auf der Aufnahme",
]  # fmt: skip

VTT = """WEBVTT

00:00:01.000 --> 00:00:04.000
<v Beraterin>Erster Satz der Beraterin, ein Platzhalter.

00:00:05.000 --> 00:00:09.000
<v Kunde>Erster Satz des Kunden, ein Platzhalter.

00:01:00.000 --> 00:01:03.000
<v Kunde>Untertitel im Auftrag des ZDF
"""

# Wie Whisper sie liefern wuerde; die letzten drei wiederholen sich (Schleife der Erkennung).
AUDIO_SEGMENTS = [
    Segment("S0001", 0, 60_000, "Platzhalter eins."),
    Segment("S0002", 60_000, 240_000, "Platzhalter zwei."),
    Segment("S0003", 240_000, 330_000, "Platzhalter drei."),
    Segment("S0004", 330_000, 400_000, "Platzhalter drei."),
    Segment("S0005", 400_000, 660_000, "Platzhalter drei."),
]


class FakeTranscriber:
    """Nachbau von ``listen.transcribe_file``: meldet die Segmente ueber ``on_segment`` und gibt sie zurueck."""

    def __init__(self, segments=AUDIO_SEGMENTS, error: BaseException | None = None) -> None:
        self.segments = list(segments)
        self.error = error
        self.calls: list[tuple[Path, dict]] = []

    def __call__(self, path, **kwargs):
        self.calls.append((Path(path), kwargs))
        if self.error is not None:
            raise self.error
        for segment in self.segments:
            kwargs["on_segment"](segment)
        return list(self.segments)


class KlarheitCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.data = self.root / "daten"
        self.inbox = self.root / "eingang"
        self.inbox.mkdir()
        env = mock.patch.dict(os.environ, {"LOCAL_AGENTS_KLARHEIT_DIR": str(self.data)})
        env.start()
        self.addCleanup(env.stop)
        self.prompts: list[str] = []

    def recording(self, name: str = "gespraech.m4a", content: bytes = b"kein echter Ton") -> Path:
        path = self.inbox / name
        path.write_bytes(content)
        return path

    def vtt(self, name: str = "gespraech.vtt", content: str = VTT) -> Path:
        path = self.inbox / name
        path.write_text(content, encoding="utf-8")
        return path

    def run_main(self, *args, answers=None, tty=None, transcriber=None, now=NOW, probe=None, **extra):
        """(Rueckgabe, stdout als Text, stderr als Text); ``answers`` sind die Eingaben im Terminal.

        Die Pruefung der Aufnahme nimmt ohne ``probe`` alles an (die Testdateien sind kein echter Ton).
        """
        lines: list[str] = []
        replies = list(answers or [])
        self.prompts = []

        def ask(prompt: str) -> str:
            self.prompts.append(prompt)
            if not replies:
                raise EOFError
            return replies.pop(0)

        terminal = answers is not None if tty is None else tty
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = klarheit.main(
                ["klarheit", *map(str, args)],
                isatty=lambda: terminal,
                ask=ask,
                out=lines.append,
                now=lambda: now,
                transcriber=transcriber if transcriber is not None else FakeTranscriber(),
                probe=probe if probe is not None else (lambda path: None),
                **extra,
            )
        return code, "\n".join(lines), err.getvalue()

    def runs(self) -> list[Path]:
        return sorted(path for path in self.data.iterdir() if path.is_dir()) if self.data.is_dir() else []

    def run_data(self, run_id: str = RUN_ID) -> dict:
        return json.loads((self.data / run_id / "lauf.json").read_text(encoding="utf-8"))

    def new_run(self, source: Path, *options, transcriber=None, now=NOW) -> str:
        code, out, err = self.run_main("transkript", source, *CONSENT, *options, transcriber=transcriber, now=now)
        self.assertEqual(code, 0, out + err)
        return now.strftime("%Y%m%d-%H%M%S")

    def protocol(self) -> list[dict]:
        path = self.data / "protokoll.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


class TestConsent(KlarheitCase):
    def test_no_means_nothing_happens(self) -> None:
        source = self.recording()
        transcriber = FakeTranscriber()
        code, _out, err = self.run_main("transkript", source, answers=["n"], transcriber=transcriber)
        self.assertEqual(code, 1)
        self.assertIn("Ohne Einwilligung kein Transkript", err)
        self.assertTrue(source.is_file())
        self.assertEqual(self.runs(), [])
        self.assertEqual(transcriber.calls, [])
        self.assertEqual(self.prompts, [CONSENT_QUESTION])

    def test_only_j_or_ja_counts(self) -> None:
        source = self.recording()
        for answer in ("jein", "yes", "", "nein"):
            code, _out, _err = self.run_main("transkript", source, answers=[answer])
            self.assertEqual(code, 1, answer)
        self.assertTrue(source.is_file())
        self.assertEqual(self.runs(), [])
        code, _out, _err = self.run_main("transkript", source, answers=["Ja", "", "alle Beteiligten", "schriftlich"])
        self.assertEqual(code, 0)
        consent = self.run_data()["einwilligung"]
        self.assertEqual(consent, {"am": "2026-12-10", "durch": "alle Beteiligten", "form": "schriftlich"})

    def test_end_of_input_means_no_consent(self) -> None:
        source = self.recording()
        code, _out, _err = self.run_main("transkript", source, answers=[])
        self.assertEqual(code, 1)
        self.assertTrue(source.is_file())
        self.assertEqual(self.runs(), [])

    def test_without_terminal_all_three_options_are_needed(self) -> None:
        source = self.recording()
        for options in ([], CONSENT[:2], CONSENT[:4]):
            code, _out, err = self.run_main("transkript", source, *options, tty=False)
            self.assertEqual(code, 1, options)
            self.assertIn("--einwilligung-am", err)
        self.assertTrue(source.is_file())
        self.assertEqual(self.runs(), [])

    def test_without_terminal_all_three_options_need_no_question(self) -> None:
        code, _out, _err = self.run_main("transkript", self.vtt(), *CONSENT, tty=False)
        self.assertEqual(code, 0)
        self.assertEqual(self.prompts, [])

    def test_in_the_terminal_given_options_are_shown_and_confirmed(self) -> None:
        source = self.vtt()
        code, _out, err = self.run_main("transkript", source, *CONSENT, answers=["n"])
        self.assertEqual(code, 1)
        self.assertIn("Ohne Einwilligung kein Transkript", err)
        self.assertEqual(
            self.prompts,
            [
                "Einwilligung vom 10.12.2026 durch alle Beteiligten (mündlich auf der Aufnahme). "
                "Gilt sie für dieses Gespräch (gespraech.vtt)? (j/n) "
            ],
        )
        self.assertTrue(source.is_file())
        self.assertEqual(self.runs(), [])
        code, _out, _err = self.run_main("transkript", source, *CONSENT, answers=["j"])
        self.assertEqual(code, 0)
        self.assertEqual(self.prompts[1:], [CUSTOMER_QUESTION])

    def test_terminal_asks_only_what_is_missing(self) -> None:
        source = self.vtt()
        code, _out, _err = self.run_main(
            "transkript", source, "--einwilligung-am", "09.12.2026", answers=["j", "Kundin und Kollege", "Einladung"]
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(self.prompts), 4)
        self.assertEqual(self.prompts[0], CONSENT_QUESTION)
        self.assertTrue(self.prompts[1].startswith("Durch wen"))
        self.assertTrue(self.prompts[2].startswith("Form"))
        self.assertEqual(self.prompts[3], CUSTOMER_QUESTION)
        consent = self.run_data()["einwilligung"]
        self.assertEqual(consent, {"am": "2026-12-09", "durch": "Kundin und Kollege", "form": "Einladung"})

    def test_terminal_asks_for_the_customer_unless_given(self) -> None:
        answers = ["j", "", "alle", "mündlich", "  Beispiel GmbH "]
        code, _out, _err = self.run_main("transkript", self.vtt("eins.vtt"), answers=answers)
        self.assertEqual(code, 0)
        self.assertEqual(self.run_data()["kunde"], "Beispiel GmbH")
        later = NOW + timedelta(minutes=1)
        code, _out, _err = self.run_main("transkript", self.vtt("zwei.vtt"), "--kunde", "Muster AG", *CONSENT,
                                         answers=["j"], now=later)  # fmt: skip
        self.assertEqual(code, 0)
        self.assertNotIn(CUSTOMER_QUESTION, self.prompts)
        self.assertEqual(self.run_data("20261210-143112")["kunde"], "Muster AG")

    def test_terminal_asks_again_after_a_bad_date(self) -> None:
        answers = ["j", "gestern", "2026-12-01", "alle", "mündlich"]
        code, out, _err = self.run_main("transkript", self.vtt(), answers=answers)
        self.assertEqual(code, 0)
        self.assertIn("kein Datum", out)
        self.assertEqual(self.run_data()["einwilligung"]["am"], "2026-12-01")

    def test_bad_or_future_date_option_is_a_wrong_call(self) -> None:
        source = self.recording()
        for day in ("morgen", "2026-13-01", "2026-12-11"):
            options = ["--einwilligung-am", day, *CONSENT[2:]]
            code, _out, err = self.run_main("transkript", source, *options, tty=False)
            self.assertEqual(code, 2, day)
            self.assertIn("--einwilligung-am", err)
        self.assertTrue(source.is_file())
        self.assertEqual(self.runs(), [])

    def test_empty_consent_option_is_a_wrong_call(self) -> None:
        options = [*CONSENT[:3], " ", *CONSENT[4:]]
        code, _out, err = self.run_main("transkript", self.recording(), *options, tty=False)
        self.assertEqual(code, 2)
        self.assertIn("darf nicht leer sein", err)


class TestRun(KlarheitCase):
    def test_new_run_has_its_own_folder_and_lauf_json(self) -> None:
        source = self.vtt()
        run_id = self.new_run(source, "--kunde", "Beispiel GmbH", "--art", "vorqualifizierung")
        self.assertEqual(run_id, RUN_ID)
        self.assertEqual([path.name for path in self.runs()], [RUN_ID])
        data = self.run_data()
        self.assertEqual(data["schema"], 1)
        self.assertEqual(data["id"], RUN_ID)
        self.assertEqual(data["angelegt"], "2026-12-10T14:30:12+01:00")
        self.assertEqual(data["kunde"], "Beispiel GmbH")
        self.assertEqual(data["art"], "vorqualifizierung")
        consent = {"am": "2026-12-10", "durch": "alle Beteiligten", "form": "mündlich auf der Aufnahme"}
        self.assertEqual(data["einwilligung"], consent)
        self.assertEqual(
            data["quelle"],
            {"name": "gespraech.vtt", "ursprung": str(source), "art": "vtt", "pfad": "quelle/gespraech.vtt"},
        )
        self.assertEqual(data["fristen"], {"audio_bis": "2026-12-24", "transkript_bis": "2027-03-10"})
        self.assertIsNone(data["audio_geloescht"])
        self.assertTrue(Path(data["quelle"]["ursprung"]).is_absolute())
        for path in self.data.rglob("*"):
            self.assertNotIn("Beispiel", path.name)

    def test_without_art_it_is_a_beratungsgespraech(self) -> None:
        self.new_run(self.vtt())
        data = self.run_data()
        self.assertEqual(data["art"], "beratungsgespraech")
        self.assertIsNone(data["kunde"])

    def test_deadlines_come_from_the_profile(self) -> None:
        profile = self.root / "profile.toml"
        profile.write_text("[klarheit]\naudio_tage = 3\ntranskript_tage = 30\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"LOCAL_AGENTS_PROFILE": str(profile)}):
            self.new_run(self.vtt())
        self.assertEqual(self.run_data()["fristen"], {"audio_bis": "2026-12-13", "transkript_bis": "2027-01-09"})

    def test_run_in_the_same_second_gets_a_suffix(self) -> None:
        self.new_run(self.vtt("eins.vtt"))
        self.new_run(self.vtt("zwei.vtt"))
        self.assertEqual([path.name for path in self.runs()], [RUN_ID, f"{RUN_ID}-2"])
        self.assertEqual(self.run_data(f"{RUN_ID}-2")["quelle"]["name"], "zwei.vtt")

    def test_the_file_is_moved_not_copied(self) -> None:
        source = self.recording(content=b"Ton als Platzhalter")
        code, out, _err = self.run_main("transkript", source, *CONSENT)
        self.assertEqual(code, 0)
        target = self.data / RUN_ID / "quelle" / "gespraech.m4a"
        self.assertFalse(source.exists())
        self.assertEqual(target.read_bytes(), b"Ton als Platzhalter")
        self.assertIn(f"Die Datei ist verschoben: {target} (vorher: {source})", out)
        self.assertEqual(self.run_data()["quelle"]["ursprung"], str(source))

    def test_move_to_another_drive_copies_and_removes_the_original(self) -> None:
        source = self.recording(content=b"Ton als Platzhalter")
        real_rename = os.rename

        def rename(old, new):
            if Path(old) == source:
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            return real_rename(old, new)

        with mock.patch("local_agents.klarheit.os.rename", side_effect=rename):
            code, _out, _err = self.run_main("transkript", source, *CONSENT)
        self.assertEqual(code, 0)
        self.assertFalse(source.exists())
        self.assertEqual((self.data / RUN_ID / "quelle" / "gespraech.m4a").read_bytes(), b"Ton als Platzhalter")

    def test_failed_move_leaves_no_run_and_the_file_where_it_was(self) -> None:
        source = self.recording()
        with mock.patch.object(klarheit, "_move", side_effect=PermissionError(13, "Keine Berechtigung")):
            code, _out, err = self.run_main("transkript", source, *CONSENT)
        self.assertEqual(code, 1)
        self.assertIn("ließ sich nicht in den Lauf-Ordner verschieben", err)
        self.assertTrue(source.is_file())
        self.assertEqual(self.runs(), [])

    def test_ctrl_c_right_after_the_move_keeps_the_run(self) -> None:
        source = self.recording(content=b"Ton als Platzhalter")
        real_move = klarheit._move

        def move_then_interrupt(old, new):
            real_move(old, new)
            raise KeyboardInterrupt

        with mock.patch.object(klarheit, "_move", side_effect=move_then_interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.run_main("transkript", source, *CONSENT)
        self.assertFalse(source.exists())
        self.assertEqual((self.data / RUN_ID / "quelle" / "gespraech.m4a").read_bytes(), b"Ton als Platzhalter")
        self.assertEqual(self.run_data()["status"], "angelegt")
        code, _out, _err = self.run_main("transkript", RUN_ID)  # der Lauf laesst sich fortsetzen
        self.assertEqual(code, 0)

    def test_links_documents_and_missing_files_are_refused(self) -> None:
        target = self.recording()
        link = self.inbox / "verknuepfung.m4a"
        link.symlink_to(target)
        document = self.recording("notizen.docx")
        for path, text in (
            (link, "Verknüpfung"),
            (document, "keine Aufnahme"),
            (self.inbox / "fehlt.m4a", "Datei nicht gefunden"),
            (self.inbox, "keine Datei"),
            ("20261201-000000", "gibt es nicht"),
        ):
            code, _out, err = self.run_main("transkript", path, *CONSENT)
            self.assertEqual(code, 1, path)
            self.assertIn(text, err)
        self.assertTrue(link.is_symlink() and target.is_file() and document.is_file())
        self.assertEqual(self.runs(), [])

    def test_content_is_checked_before_the_move(self) -> None:
        checked: list[Path] = []

        def no_sound(path: Path) -> None:
            checked.append(path)
            raise ListenError(f"„{path.name}“ ist keine Aufnahme, die sich lesen lässt (afinfo: Platzhalter).")

        picture = self.recording("board-foto.png")
        code, out, err = self.run_main("transkript", picture, *CONSENT, probe=no_sound)
        self.assertEqual(code, 1)
        self.assertEqual(checked, [picture])
        self.assertIn("ist keine Aufnahme", err)
        self.assertIn("Nichts angelegt, die Datei bleibt, wo sie ist.", err)
        self.assertNotIn("Fortsetzen", out)
        for content, text in (
            ("WEBVTT\n\n00:00:01.000 --> irgendwann\nText\n", "Zeitangabe nicht lesbar"),
            ("WEBVTT\n", "enthält keinen Text"),
            ("Kein WebVTT\n", "keine WebVTT-Datei"),
        ):
            source = self.vtt(content=content)
            # Ein .vtt fragt probe nicht.
            code, _out, err = self.run_main("transkript", source, *CONSENT, probe=self.fail)
            self.assertEqual(code, 1, content)
            self.assertIn(text, err)
            self.assertIn("Nichts angelegt", err)
            self.assertTrue(source.is_file())
        self.assertTrue(picture.is_file())
        self.assertEqual(self.runs(), [])

    def test_deadlines_are_computed_before_the_folder_exists(self) -> None:
        source = self.vtt()
        consent = klarheit.Consent(NOW.date(), "alle", "mündlich")
        # Das Profil laesst so viele Tage nicht zu; create_run soll trotzdem keinen leeren Ordner hinterlassen.
        profile = klarheit.Profile(klarheit_transkript_tage=10**9)
        with self.assertRaises(OverflowError):
            klarheit.create_run(source, None, "beratungsgespraech", consent, profile, NOW)
        self.assertEqual(self.runs(), [])
        self.assertTrue(source.is_file())

    def test_data_folder_that_is_a_file_is_a_clear_error(self) -> None:
        blocker = self.root / "kein-ordner"
        blocker.write_text("Platzhalter", encoding="utf-8")
        source = self.vtt()
        with mock.patch.dict(os.environ, {"LOCAL_AGENTS_KLARHEIT_DIR": str(blocker)}):
            code, _out, err = self.run_main("transkript", source, *CONSENT)
        self.assertEqual(code, 1)
        self.assertIn(f"Im Daten-Ordner {blocker} lässt sich kein Lauf anlegen", err)
        self.assertNotIn("Traceback", err)
        self.assertTrue(source.is_file())

    def test_a_file_inside_the_data_folder_is_refused(self) -> None:
        self.new_run(self.recording())
        inside = self.data / RUN_ID / "quelle" / "gespraech.m4a"
        code, _out, err = self.run_main("transkript", inside, *CONSENT)
        self.assertEqual(code, 1)
        self.assertIn("liegt schon im Daten-Ordner", err)
        self.assertEqual(len(self.runs()), 1)

    def test_run_folder_and_files_are_private(self) -> None:
        self.new_run(self.vtt())
        folder = self.data / RUN_ID
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        for name in ("lauf.json", "segmente.jsonl", "transkript.md", "quelle/gespraech.vtt"):
            self.assertEqual(stat.S_IMODE((folder / name).stat().st_mode), 0o600, name)


class TestTranscript(KlarheitCase):
    def test_vtt_all_the_way_with_the_real_parser(self) -> None:
        code, out, _err = self.run_main("transkript", self.vtt(), "--kunde", "Beispiel GmbH", *CONSENT)
        self.assertEqual(code, 0)
        folder = self.data / RUN_ID
        segments = transcript.read_jsonl(folder / "segmente.jsonl")
        self.assertEqual([segment.id for segment in segments], ["S0001", "S0002", "S0003"])
        self.assertEqual(segments[0].sprecher, "Beraterin")
        self.assertEqual(segments[2].hinweise, ("luecke_davor", "floskel"))
        markdown = (folder / "transkript.md").read_text(encoding="utf-8")
        self.assertTrue(markdown.startswith(f"# Transkript {RUN_ID} · Beispiel GmbH · Beratungsgespräch"))
        self.assertIn("**Kunde**", markdown)
        self.assertIn("Erster Satz des Kunden, ein Platzhalter.", markdown)
        data = self.run_data()
        self.assertEqual(data["status"], "transkribiert")
        self.assertIsNone(data["fehler"])
        self.assertEqual(data["segmente"], 3)
        self.assertEqual(data["dauer_ms"], 63_000)
        self.assertEqual(data["hinweise"], {"wiederholung": 0, "luecke_davor": 1, "floskel": 1, "zeit_unsicher": 0})
        self.assertEqual(data["erkennung"]["quelle"], "vtt")
        self.assertEqual(data["transkribiert"], "2026-12-10T14:30:12+01:00")
        self.assertIn("Transkript fertig", out)
        self.assertIn("3 Segmente", out)
        self.assertIn(f"Lesen: {folder / 'transkript.md'}", out)
        self.assertIn("Fristen: Transkript bis 10.03.2027", out)

    def test_audio_runs_whisper_with_settings_from_the_profile(self) -> None:
        transcriber = FakeTranscriber()
        code, out, err = self.run_main(
            "transkript", self.recording(), "--kunde", "Beispiel GmbH", *CONSENT, transcriber=transcriber
        )
        self.assertEqual(code, 0, err)
        folder = self.data / RUN_ID
        [(path, settings)] = transcriber.calls
        self.assertEqual(path, folder / "quelle" / "gespraech.m4a")
        self.assertEqual(settings["model"], "large-v3-turbo")
        self.assertEqual(settings["language"], "de")
        self.assertIs(settings["vad"], True)
        self.assertEqual(settings["initial_prompt"], "")  # der Kundenname geht nicht an Whisper
        loader = settings["loader"]
        self.assertIs(loader.func, listen.load_audio)
        self.assertEqual(loader.keywords, {"workdir": folder})  # die Umwandlung entsteht im Lauf-Ordner
        data = self.run_data()
        self.assertEqual(data["hinweise"]["wiederholung"], 2)
        self.assertEqual(data["erkennung"]["modell"], "large-v3-turbo")
        self.assertEqual(data["segmente"], 5)
        self.assertIn("Fristen: Aufnahme bis 24.12.2026, Transkript bis 10.03.2027", out)
        self.assertIn("2 × Wiederholung", out)

    def test_progress_now_and_then_not_per_segment(self) -> None:
        code, _out, err = self.run_main("transkript", self.recording(), *CONSENT)
        self.assertEqual(code, 0)
        progress = [line for line in err.splitlines() if "erkannt" in line]
        self.assertEqual(progress, ["… 05:30 erkannt", "… 11:00 erkannt"])

    def test_progress_reporter_skips_ahead_after_a_long_segment(self) -> None:
        lines: list[str] = []
        report = progress_reporter(lines.append, step_ms=1000)
        for t1 in (500, 1000, 1500, 4200, 4900, 5000):
            report(Segment("", 0, t1, "x"))
        self.assertEqual(lines, ["… 00:01 erkannt", "… 00:04 erkannt", "… 00:05 erkannt"])

    def test_a_failing_progress_line_does_not_stop_the_recognition(self) -> None:
        class Closed:
            def write(self, text):
                raise BrokenPipeError(32, "Broken pipe")

            def flush(self):
                raise BrokenPipeError(32, "Broken pipe")

        klarheit._write_line(Closed(), "… 05:00 erkannt")  # kein Fehler

    def test_audio_through_the_real_transcribe_file(self) -> None:
        """Echtes ``load_audio`` (WAV im Lauf-Ordner) und ``transcribe_file``; nur Whisper selbst ist nachgebaut."""
        source = self.inbox / "aufnahme.wav"
        with wave.open(str(source), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16_000)
            wav.writeframes(b"\x00\x00" * 16_000)
        heard: list[int] = []

        def whisper(audio, **settings):
            heard.append(len(audio))
            raw = SimpleNamespace(t0=0, t1=150, text="  Platzhalter   aus dem Nachbau. ")
            settings["new_segment_callback"](raw)
            return [raw]

        transcriber = partial(listen.transcribe_file, whisper=whisper)
        code, _out, err = self.run_main("transkript", source, *CONSENT, transcriber=transcriber)
        self.assertEqual(code, 0, err)
        self.assertEqual(heard, [16_000])
        folder = self.data / RUN_ID
        [segment] = transcript.read_jsonl(folder / "segmente.jsonl")
        self.assertEqual((segment.id, segment.t1_ms, segment.text), ("S0001", 1500, "Platzhalter aus dem Nachbau."))
        self.assertEqual(list(folder.glob("local-agents-ton-*")), [])

    def test_failure_is_noted_and_the_run_can_be_continued(self) -> None:
        source = self.recording()
        code, out, err = self.run_main(
            "transkript", source, *CONSENT, transcriber=FakeTranscriber(error=ListenError("Whisper ist kaputt."))
        )
        self.assertEqual(code, 1)
        self.assertIn("Transkription gescheitert: Whisper ist kaputt.", err)
        self.assertIn(f"Fortsetzen: python -m local_agents.klarheit transkript {RUN_ID}", out)
        data = self.run_data()
        self.assertEqual((data["status"], data["fehler"]), ("fehler", "Whisper ist kaputt."))
        self.assertTrue((self.data / RUN_ID / "quelle" / "gespraech.m4a").is_file())
        self.assertFalse(source.exists())
        self.assertFalse((self.data / RUN_ID / "segmente.jsonl").exists())
        # Fortsetzen fragt nicht noch einmal nach der Einwilligung (ohne Antworten im Terminal).
        transcriber = FakeTranscriber()
        code, out, _err = self.run_main("transkript", RUN_ID, answers=[], transcriber=transcriber)
        self.assertEqual(code, 0)
        self.assertEqual(self.prompts, [])
        self.assertIn("Einwilligung vom 10.12.2026 steht im Lauf", out)
        self.assertEqual(len(transcriber.calls), 1)
        data = self.run_data()
        self.assertEqual((data["status"], data["fehler"]), ("transkribiert", None))
        self.assertEqual(len(self.runs()), 1)

    def test_ctrl_c_is_noted_and_goes_on(self) -> None:
        with self.assertRaises(KeyboardInterrupt):
            interrupted = FakeTranscriber(error=KeyboardInterrupt())
            self.run_main("transkript", self.recording(), *CONSENT, transcriber=interrupted)
        data = self.run_data()
        self.assertEqual(data["status"], "fehler")
        self.assertIn("Abgebrochen", data["fehler"])

    def test_unexpected_error_is_noted_and_raised(self) -> None:
        with self.assertRaises(RuntimeError):
            broken = FakeTranscriber(error=RuntimeError("x"))
            self.run_main("transkript", self.recording(), *CONSENT, transcriber=broken)
        self.assertIn("Unerwarteter Fehler", self.run_data()["fehler"])

    def test_no_speech_is_a_failure_and_says_how_to_get_the_file_back(self) -> None:
        source = self.recording()
        code, out, _err = self.run_main("transkript", source, *CONSENT, transcriber=FakeTranscriber([]))
        self.assertEqual(code, 1)
        self.assertEqual(self.run_data()["fehler"], "Keine Rede erkannt (0 Segmente).")
        self.assertNotIn("Fortsetzen", out)
        inside = self.data / RUN_ID / "quelle" / "gespraech.m4a"
        self.assertIn(f"Zurückholen: mv {inside} {source}", out)
        self.assertIn(f"loeschen {RUN_ID}", out)

    def test_unreadable_vtt_in_a_continued_run_is_a_failure(self) -> None:
        source = self.vtt()
        with mock.patch.object(klarheit, "transcribe_run", return_value=1):
            self.run_main("transkript", source, *CONSENT)  # Lauf angelegt, noch nicht transkribiert
        inside = self.data / RUN_ID / "quelle" / "gespraech.vtt"
        inside.write_text("WEBVTT\n\n00:00:01.000 --> irgendwann\nText\n", encoding="utf-8")
        code, out, err = self.run_main("transkript", RUN_ID)
        self.assertEqual(code, 1)
        self.assertIn("Zeitangabe nicht lesbar", err)
        self.assertEqual(self.run_data()["status"], "fehler")
        self.assertIn("Zurückholen: mv", out)

    def test_a_run_finished_meanwhile_by_another_call_stays_finished(self) -> None:
        source = self.recording()
        with mock.patch.object(klarheit, "transcribe_run", return_value=1):
            self.run_main("transkript", source, *CONSENT)
        folder = self.data / RUN_ID
        profile = klarheit.Profile()
        lines: list[str] = []

        class SlowAndFailing:
            """Waehrend dieser Lauf noch erkennt, wird ein zweiter Aufruf fertig; danach scheitert der erste."""

            def __call__(self, path, **kwargs):
                second = klarheit.transcribe_run(folder, profile, lines.append, FakeTranscriber(), lambda: NOW,
                                                 err=lines.append)  # fmt: skip
                assert second == 0
                raise ListenError("Whisper ist kaputt.")

        with contextlib.redirect_stderr(io.StringIO()):  # Fortschritt des zweiten Aufrufs
            code = klarheit.transcribe_run(
                folder, profile, lines.append, SlowAndFailing(), lambda: NOW, err=lines.append
            )
        self.assertEqual(code, 1)
        data = self.run_data()
        self.assertEqual((data["status"], data["fehler"], data["segmente"]), ("transkribiert", None, 5))
        self.assertIn("Transkription gescheitert: Whisper ist kaputt.", lines)
        self.assertIn(f"Lauf {RUN_ID} hat inzwischen ein anderer Aufruf transkribiert; er bleibt so.", lines)

    def test_success_keeps_what_another_call_wrote_meanwhile(self) -> None:
        source = self.recording()
        with mock.patch.object(klarheit, "transcribe_run", return_value=1):
            self.run_main("transkript", source, *CONSENT)
        later = NOW + timedelta(hours=1)

        class DeletedMeanwhile(FakeTranscriber):
            def __call__(inner, path, **kwargs):
                code, _out, _err = self.run_main("loeschen", RUN_ID, "--nur-audio", "--ja", now=later)
                assert code == 0
                return super().__call__(path, **kwargs)

        code, _out, _err = self.run_main("transkript", RUN_ID, transcriber=DeletedMeanwhile())
        self.assertEqual(code, 0)
        data = self.run_data()
        self.assertEqual((data["status"], data["audio_geloescht"]), ("transkribiert", later.isoformat()))

    def test_errors_go_to_err_after_what_went_to_out(self) -> None:
        stream = io.StringIO()
        with mock.patch.object(sys, "stdout") as stdout, contextlib.redirect_stderr(stream):
            klarheit._print_error("Fehlerzeile")
        stdout.flush.assert_called_once_with()
        self.assertEqual(stream.getvalue(), "Fehlerzeile\n")

    def test_a_transcribed_run_is_not_done_again(self) -> None:
        self.new_run(self.vtt())
        transcriber = FakeTranscriber()
        code, out, _err = self.run_main("transkript", RUN_ID, transcriber=transcriber)
        self.assertEqual(code, 0)
        self.assertIn("schon transkribiert", out)
        self.assertEqual(transcriber.calls, [])

    def test_continuing_a_run_takes_no_options(self) -> None:
        self.new_run(self.vtt())
        code, _out, err = self.run_main("transkript", RUN_ID, "--kunde", "Beispiel GmbH")
        self.assertEqual(code, 2)
        self.assertIn("ohne Optionen", err)

    def test_continuing_after_the_audio_is_deleted_fails(self) -> None:
        self.run_main("transkript", self.recording(), *CONSENT, transcriber=FakeTranscriber(error=ListenError("x")))
        self.assertEqual(self.run_main("loeschen", RUN_ID, "--nur-audio", "--ja")[0], 0)
        code, _out, err = self.run_main("transkript", RUN_ID)
        self.assertEqual(code, 1)
        self.assertIn("Die Aufnahme ist gelöscht", err)


class TestList(KlarheitCase):
    def test_no_runs(self) -> None:
        code, out, _err = self.run_main("liste")
        self.assertEqual(code, 0)
        self.assertEqual(out, f"Keine Läufe in {self.data}.")

    def test_rows_with_customer_type_status_and_audio(self) -> None:
        self.new_run(self.recording(), "--kunde", "Beispiel GmbH", "--art", "vorqualifizierung")
        self.new_run(self.vtt(), now=NOW + timedelta(minutes=1))
        code, out, _err = self.run_main("liste")
        self.assertEqual(code, 0)
        rows = out.splitlines()
        self.assertEqual(rows[0], f"Läufe in {self.data}:")
        self.assertTrue(rows[1].startswith(RUN_ID))
        for text in ("10.12.2026", "Beispiel GmbH", "Vorqualifizierung", "transkribiert", "Audio: ja"):
            self.assertIn(text, rows[1])
        for text in ("20261210-143112", "–", "Beratungsgespräch", "Audio: nein"):
            self.assertIn(text, rows[2])
        self.assertNotIn("Frist", out)

    def test_overdue_audio_and_runs_are_deleted_on_the_next_call(self) -> None:
        self.new_run(self.recording(), "--kunde", "Beispiel GmbH")
        self.new_run(self.vtt(), now=NOW + timedelta(minutes=1))
        folder = self.data / RUN_ID
        code, out, _err = self.run_main("liste", now=NOW + timedelta(days=14))
        self.assertEqual(code, 0)
        self.assertNotIn("Frist", out)  # bis einschliesslich audio_bis bleibt die Aufnahme
        self.assertTrue((folder / "quelle" / "gespraech.m4a").is_file())
        code, out, _err = self.run_main("liste", now=NOW + timedelta(days=15))
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith(f"Frist abgelaufen (24.12.2026): Aufnahme von Lauf {RUN_ID} gelöscht."))
        self.assertFalse((folder / "quelle" / "gespraech.m4a").exists())
        for name in ("lauf.json", "segmente.jsonl", "transkript.md"):
            self.assertTrue((folder / name).is_file(), name)
        self.assertEqual(self.run_data()["audio_geloescht"], (NOW + timedelta(days=15)).isoformat())
        rows = [line for line in out.splitlines() if line.startswith("2026")]
        self.assertIn("Audio: nein", rows[0])
        self.assertNotIn("Frist", rows[1])  # ein WebVTT hat keine Aufnahme
        code, out, _err = self.run_main("transkript", self.vtt("neu.vtt"), *CONSENT, now=NOW + timedelta(days=91))
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith(f"Frist abgelaufen (10.03.2027): Lauf {RUN_ID} ganz gelöscht."))
        self.assertIn("Lauf 20261210-143112 ganz gelöscht.", out)
        self.assertEqual([path.name for path in self.runs()], ["20270311-143012"])  # nur der neue Lauf
        protocol = self.protocol()
        self.assertEqual(
            [(line["lauf"], line["geloescht"], line["grund"]) for line in protocol],
            [(RUN_ID, "aufnahme", "frist"), (RUN_ID, "lauf", "frist"), ("20261210-143112", "lauf", "frist")],
        )
        self.assertEqual(protocol[0]["am"], (NOW + timedelta(days=15)).isoformat())
        text = (self.data / "protokoll.jsonl").read_text(encoding="utf-8")
        for secret in ("Beispiel", "gespraech", str(self.inbox)):
            self.assertNotIn(secret, text)  # ohne Inhalt: kein Kunde, kein Dateiname, kein Ursprung
        self.assertEqual(stat.S_IMODE((self.data / "protokoll.jsonl").stat().st_mode), 0o600)

    def test_every_command_deletes_what_is_due(self) -> None:
        later = NOW + timedelta(days=100)
        for args in (("liste",), ("einrichten",), ("loeschen", "20261201-000000", "--ja"), ("transkript", RUN_ID)):
            self.new_run(self.vtt())
            with mock.patch.object(klarheit, "setup", return_value=0):
                self.run_main(*args, now=later)
            self.assertEqual(self.runs(), [], args)

    def test_a_broken_run_is_never_deleted_by_deadline(self) -> None:
        broken = self.data / "20200101-000000"
        broken.mkdir(parents=True)
        (broken / "lauf.json").write_text("{kaputt", encoding="utf-8")
        outside = self.root / "fremd"
        outside.mkdir()
        (self.data / "20200102-000000").symlink_to(outside)
        code, _out, _err = self.run_main("liste", now=NOW + timedelta(days=1000))
        self.assertEqual(code, 0)
        self.assertTrue((broken / "lauf.json").is_file())
        self.assertTrue(outside.is_dir())
        self.assertEqual(self.protocol(), [])

    def test_a_deadline_that_is_no_date_deletes_nothing(self) -> None:
        self.new_run(self.recording())
        folder = self.data / RUN_ID
        for value in ("", "bald", "2027-3-1", "20270301", "2027-02-30"):
            with self.subTest(value=value):
                data = json.loads((folder / "lauf.json").read_text(encoding="utf-8"))
                data["fristen"]["transkript_bis"] = data["fristen"]["audio_bis"] = value
                (folder / "lauf.json").write_text(json.dumps(data), encoding="utf-8")
                code, out, _err = self.run_main("liste", now=NOW + timedelta(days=1000))
                self.assertEqual(code, 0)
                self.assertIn("ist kein Datum JJJJ-MM-TT", out)
                self.assertTrue((folder / "quelle" / "gespraech.m4a").is_file())
                self.assertEqual(self.protocol(), [])

    def test_a_failed_deletion_says_what_is_left(self) -> None:
        self.new_run(self.vtt())
        with mock.patch.object(klarheit.shutil, "rmtree", side_effect=PermissionError(13, "Keine Berechtigung")):
            code, _out, err = self.run_main("liste", now=NOW + timedelta(days=100))
        self.assertEqual(code, 0)
        self.assertIn(f"Lauf {RUN_ID}: Löschen nach Frist gescheitert", err)
        self.assertIn("lauf.json", err)
        self.assertIn(f"loeschen {RUN_ID}", err)
        self.assertEqual(self.protocol(), [])

    def test_failed_and_unfinished_runs_show_reason_and_next_step(self) -> None:
        failing = FakeTranscriber(error=ListenError("Whisper ist kaputt."))
        self.run_main("transkript", self.recording(), *CONSENT, transcriber=failing)
        with mock.patch.object(klarheit, "transcribe_run", return_value=1):
            self.run_main("transkript", self.recording("zwei.m4a"), *CONSENT, now=NOW + timedelta(minutes=1))
        _code, out, _err = self.run_main("liste")
        rows = out.splitlines()
        self.assertIn("fehler", rows[1])
        self.assertIn("Grund: Whisper ist kaputt.", rows[1])
        self.assertIn("angelegt", rows[2])
        self.assertEqual(rows[3], f"Nicht fertig: {RUN_ID}, 20261210-143112.")
        self.assertIn("Fortsetzen: python -m local_agents.klarheit transkript <lauf-id>", rows[4])

    def test_a_broken_run_does_not_stop_the_list(self) -> None:
        self.new_run(self.vtt())
        broken = self.data / "20261201-000000"
        broken.mkdir()
        (broken / "lauf.json").write_text("{kaputt", encoding="utf-8")
        (self.data / "notizen").mkdir()  # kein Lauf
        code, out, _err = self.run_main("liste")
        self.assertEqual(code, 0)
        self.assertIn("20261201-000000    Lauf 20261201-000000: lauf.json lässt sich nicht lesen", out)
        self.assertIn(RUN_ID, out)
        self.assertNotIn("notizen", out)


class TestDelete(KlarheitCase):
    def setUp(self) -> None:
        super().setUp()
        self.source = self.recording()
        self.new_run(self.source)
        self.folder = self.data / RUN_ID

    def test_without_terminal_only_with_ja(self) -> None:
        code, out, err = self.run_main("loeschen", RUN_ID, tty=False)
        self.assertEqual(code, 1)
        self.assertIn("nur mit --ja", err)
        self.assertIn(f"Zu löschen: Lauf {RUN_ID} ganz", out)  # keine Ankuendigung, die nach Loeschen klingt
        self.assertTrue(self.folder.is_dir())
        lines: list[str] = []
        code = klarheit.delete_run(RUN_ID, False, False, None, lines.append, lambda: NOW, err=lines.append)
        self.assertEqual(code, 1)
        self.assertEqual(lines[-1], "Ohne Terminal nur mit --ja. Nichts gelöscht.")  # auch ueber err, nicht stderr

    def test_ja_deletes_the_whole_run(self) -> None:
        code, out, _err = self.run_main("loeschen", RUN_ID, "--ja")
        self.assertEqual(code, 0)
        self.assertFalse(self.folder.exists())
        self.assertIn(f"Die Datei kam von: {self.source}", out)
        line = {"lauf": RUN_ID, "geloescht": "lauf", "am": NOW.isoformat(), "grund": "befehl"}
        self.assertEqual(self.protocol(), [line])

    def test_a_failed_deletion_says_what_is_left(self) -> None:
        with mock.patch.object(klarheit.shutil, "rmtree", side_effect=PermissionError(13, "Keine Berechtigung")):
            code, _out, err = self.run_main("loeschen", RUN_ID, "--ja")
        self.assertEqual(code, 1)
        self.assertIn("Löschen unvollständig", err)
        self.assertIn("quelle/gespraech.m4a", err)
        self.assertIn(f"Erneut: python -m local_agents.klarheit loeschen {RUN_ID}", err)
        self.assertEqual(self.protocol(), [])

    def test_terminal_asks_and_only_j_deletes(self) -> None:
        code, out, _err = self.run_main("loeschen", RUN_ID, answers=["n"])
        self.assertEqual(code, 1)
        self.assertIn("Abgebrochen, nichts gelöscht.", out)
        self.assertTrue(self.folder.is_dir())
        code, _out, _err = self.run_main("loeschen", RUN_ID, answers=["j"])
        self.assertEqual(code, 0)
        self.assertFalse(self.folder.exists())

    def test_only_audio_keeps_the_transcript(self) -> None:
        leftover = self.folder / "local-agents-ton-abc"  # Umwandlung, die ein harter Abbruch zuruecklaesst
        leftover.mkdir()
        (leftover / "ton.wav").write_bytes(b"Platzhalter")
        code, out, _err = self.run_main("loeschen", RUN_ID, "--nur-audio", "--ja", now=NOW + timedelta(hours=1))
        self.assertEqual(code, 0)
        self.assertIn("Aufnahme von Lauf", out)
        self.assertIn("Transkript und lauf.json bleiben.", out)
        self.assertEqual([line["geloescht"] for line in self.protocol()], ["aufnahme"])
        self.assertFalse((self.folder / "quelle" / "gespraech.m4a").exists())
        self.assertFalse(leftover.exists())
        for name in ("lauf.json", "segmente.jsonl", "transkript.md"):
            self.assertTrue((self.folder / name).is_file(), name)
        self.assertEqual(self.run_data()["audio_geloescht"], "2026-12-10T15:30:12+01:00")
        code, out, _err = self.run_main("loeschen", RUN_ID, "--nur-audio", "--ja")
        self.assertEqual(code, 0)
        self.assertIn("schon gelöscht", out)

    def test_only_audio_of_a_run_without_transcript_warns(self) -> None:
        failing = FakeTranscriber(error=ListenError("Whisper ist kaputt."))
        later = NOW + timedelta(minutes=1)
        self.run_main("transkript", self.recording("zwei.m4a"), *CONSENT, transcriber=failing, now=later)
        code, out, _err = self.run_main("loeschen", "20261210-143112", "--nur-audio", answers=["n"])
        self.assertEqual(code, 1)
        self.assertNotIn("Transkript und lauf.json bleiben.", out)
        self.assertIn("hat noch kein Transkript (Status „fehler“)", out)
        self.assertIn("Ohne Aufnahme lässt er sich nicht mehr transkribieren.", out)
        self.assertIn("Den ganzen Lauf löschen: python -m local_agents.klarheit loeschen 20261210-143112", out)

    def test_only_audio_of_a_vtt_run_deletes_nothing(self) -> None:
        self.new_run(self.vtt(), now=NOW + timedelta(minutes=1))
        folder = self.data / "20261210-143112"
        code, out, _err = self.run_main("loeschen", folder.name, "--nur-audio", "--ja")
        self.assertEqual(code, 0)
        self.assertIn("keine Aufnahme", out)
        self.assertTrue((folder / "quelle" / "gespraech.vtt").is_file())

    def test_a_broken_run_can_still_be_deleted_whole(self) -> None:
        (self.folder / "lauf.json").write_text("{kaputt", encoding="utf-8")
        code, _out, _err = self.run_main("loeschen", RUN_ID, "--nur-audio", "--ja")
        self.assertEqual(code, 1)
        code, _out, _err = self.run_main("loeschen", RUN_ID, "--ja")
        self.assertEqual(code, 0)
        self.assertFalse(self.folder.exists())

    def test_nothing_outside_the_data_folder(self) -> None:
        outside = self.root / "fremd"
        outside.mkdir()
        (outside / "wichtig.txt").write_text("bleibt", encoding="utf-8")
        (self.data / "20261201-000000").symlink_to(outside)
        for run_id in ("../fremd", "..", str(outside), "20261201-000000", "20261209-000000"):
            code, _out, err = self.run_main("loeschen", run_id, "--ja")
            self.assertEqual(code, 1, run_id)
            self.assertTrue(err)
        self.assertTrue((outside / "wichtig.txt").is_file())
        self.assertTrue(self.folder.is_dir())


class TestSetup(KlarheitCase):
    def setUp(self) -> None:
        super().setUp()
        self.models = self.root / "whisper"
        self.models.mkdir()
        paths = {"LOCAL_AGENTS_WHISPER": str(self.models), "LOCAL_AGENTS_KLARHEIT_KATALOG": str(EXAMPLE_CATALOG)}
        env = mock.patch.dict(os.environ, paths)
        env.start()
        self.addCleanup(env.stop)

    def setup_run(self, which=lambda name: f"/usr/bin/{name}", ensure_vad=None, has_module=None, **kw):
        code, out, _err = self.run_main(
            "einrichten",
            which=which,
            ensure_vad=ensure_vad or (lambda: self.models / "vad.bin"),
            has_module=has_module or (lambda name: True),
            **kw,
        )
        return code, out

    def test_everything_in_place(self) -> None:
        (self.models / "ggml-large-v3-turbo.bin").write_bytes(b"x")
        code, out = self.setup_run()
        self.assertEqual(code, 0, out)
        for text in (
            f"✓ Daten-Ordner: {self.data}",
            "✓ Spracherkennung",
            "✓ afconvert",
            f"✓ Whisper-Modell large-v3-turbo: {self.models / 'ggml-large-v3-turbo.bin'}",
            f"✓ VAD-Modell (erkennt Sprechpausen): {self.models / 'vad.bin'}",
            f"✓ Methodik-Katalog: {EXAMPLE_CATALOG}, Version",
            "Bereit",
        ):
            self.assertIn(text, out)
        self.assertNotIn("FileVault", out)
        self.assertNotIn("Time Machine", out)
        self.assertEqual(stat.S_IMODE(self.data.stat().st_mode), 0o700)

    def test_warnings_and_hints_do_not_fail(self) -> None:
        missing = mock.patch.dict(os.environ, {"LOCAL_AGENTS_KLARHEIT_KATALOG": str(self.root / "fehlt.toml")})
        with missing:
            code, out = self.setup_run(which=lambda name: None)
        self.assertEqual(code, 0, out)
        for text in (
            "! afconvert fehlt",
            f"· Whisper-Modell large-v3-turbo fehlt noch in {self.models}; es wird beim ersten Lauf einmalig geladen.",
            "· Methodik-Katalog nicht ladbar (für Stufe 1 nicht nötig): Kein Methodik-Katalog",
        ):
            self.assertIn(text, out)

    def test_a_similar_model_name_does_not_count(self) -> None:
        (self.models / "ggml-large-v3-turbo.bin").write_bytes(b"x")
        profile = self.root / "profile.toml"
        profile.write_text('[listen]\nmodel = "large-v3"\n', encoding="utf-8")
        with mock.patch.dict(os.environ, {"LOCAL_AGENTS_PROFILE": str(profile)}):
            code, out = self.setup_run()
        self.assertEqual(code, 0, out)
        self.assertIn("· Whisper-Modell large-v3 fehlt noch", out)

    def test_missing_vad_or_whisper_package_fails(self) -> None:
        def no_vad():
            raise ListenError("Das VAD-Modell ließ sich nicht laden.")

        code, out = self.setup_run(ensure_vad=no_vad)
        self.assertEqual(code, 1)
        self.assertIn("✗ VAD-Modell: Das VAD-Modell ließ sich nicht laden.", out)
        code, out = self.setup_run(has_module=lambda name: False)
        self.assertEqual(code, 1)
        self.assertIn("✗ Spracherkennung (pywhispercpp) fehlt", out)
        self.assertIn("Noch nicht bereit", out)


class TestCall(KlarheitCase):
    def test_wrong_calls_end_with_2(self) -> None:
        source = self.recording()
        for args in (
            (),
            ("unbekannt",),
            ("transkript",),
            ("transkript", source, "weiteres"),
            ("transkript", source, "--art", "workshop"),
            ("transkript", source, "--kunde"),
            ("transkript", source, "--kunde", "A", "--kunde", "B"),
            ("transkript", source, "--unbekannt"),
            ("liste", "extra"),
            ("loeschen",),
            ("loeschen", RUN_ID, "--nur-audio=1"),
        ):
            code, _out, err = self.run_main(*args, tty=False)
            self.assertEqual(code, 2, args)
            self.assertIn("Aufruf:", err)
        self.assertTrue(source.is_file())
        self.assertEqual(self.runs(), [])

    def test_help(self) -> None:
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code, _out, _err = self.run_main("--help")
        self.assertEqual(code, 0)
        self.assertIn("Aufruf:", stdout.getvalue())

    def test_broken_profile_is_reported(self) -> None:
        profile = self.root / "profile.toml"
        profile.write_text("[klarheit]\naudio_tage = 0\n", encoding="utf-8")
        with mock.patch.dict(os.environ, {"LOCAL_AGENTS_PROFILE": str(profile)}):
            code, _out, err = self.run_main("transkript", self.vtt(), *CONSENT)
        self.assertEqual(code, 1)
        self.assertIn("audio_tage", err)
        self.assertEqual(self.runs(), [])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root liest auch gesperrte Ordner")
    def test_unreadable_data_folder_is_a_message_not_a_traceback(self) -> None:
        self.new_run(self.vtt())
        self.data.chmod(0o000)
        self.addCleanup(self.data.chmod, 0o700)
        code, _out, err = self.run_main("liste")
        self.assertEqual(code, 1)
        self.assertIn("Datei oder Ordner nicht zugänglich", err)
        self.assertIn(str(self.data), err)

    def test_option_with_equals_sign(self) -> None:
        code, _out, _err = self.run_main("transkript", self.vtt(), "--art=vorqualifizierung", *CONSENT)
        self.assertEqual(code, 0)
        self.assertEqual(self.run_data()["art"], "vorqualifizierung")


if __name__ == "__main__":
    unittest.main()
