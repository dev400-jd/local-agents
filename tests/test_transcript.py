"""Tests fuer das Transkript: WebVTT, Pruefung, JSONL und lesbare Fassung (ohne Whisper)."""

import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from local_agents import transcript
from local_agents.transcript import (
    GAP,
    GAP_MS,
    PHRASE,
    REPEAT,
    SLOW,
    SLOW_MIN_MS,
    Segment,
    TranscriptError,
    check,
    fmt_time,
    is_phrase,
    numbered,
    parse_vtt,
    read_jsonl,
    read_vtt,
    summary,
    to_markdown,
    write_jsonl,
)

MEASURED = Path(__file__).parent / "data" / "whisper_messung.txt"
_LINE = re.compile(r"^\[\s*([\d.]+)-\s*([\d.]+)\] (.*)$")
BOM = chr(0xFEFF)
LINE_SEPARATOR = chr(0x2028)
LOOP = "God. Damn old Hitschfest."


def measured(section: str) -> list[Segment]:
    """Die Segmente eines Abschnitts aus tests/data/whisper_messung.txt (echte Ausgabe von Whisper)."""
    segments, current = [], None
    for line in MEASURED.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            current = line[3:].split(":")[0]
        elif current == section and (match := _LINE.match(line)):
            t0, t1, text = match.groups()
            segments.append(Segment("", round(float(t0) * 1000), round(float(t1) * 1000), text))
    if not segments:
        raise AssertionError(f"Abschnitt {section} fehlt in {MEASURED}")
    return numbered(segments)


def seg(t0_s: float, t1_s: float, text: str, sprecher: str | None = None, hinweise=()) -> Segment:
    return Segment("", round(t0_s * 1000), round(t1_s * 1000), text, sprecher, tuple(hinweise))


def flagged(segments: list[Segment], hint: str) -> list[int]:
    return [index for index, segment in enumerate(segments) if hint in segment.hinweise]


TEAMS = """WEBVTT

3f1a2b9c-0d4e-4f5a-9b8c-7d6e5f4a3b2c/12-0
00:00:03.210 --> 00:00:05.880
<v Anna Beispiel>Guten Morgen zusammen.</v>

3f1a2b9c-0d4e-4f5a-9b8c-7d6e5f4a3b2c/13-0
00:00:06.000 --> 00:00:09.500
<v Max Muster>Morgen! Wir haben 12 Standorte.</v>
"""


class TestNumbered(unittest.TestCase):
    def test_ids_count_from_one_with_four_digits(self) -> None:
        segments = numbered([seg(0, 1, "a"), seg(1, 2, "b")])
        self.assertEqual([segment.id for segment in segments], ["S0001", "S0002"])
        self.assertEqual(transcript.segment_id(12345), "S12345")


class TestReadVtt(unittest.TestCase):
    def test_teams_file_with_cue_ids_and_voices(self) -> None:
        self.assertEqual(
            parse_vtt(TEAMS),
            [
                Segment("S0001", 3210, 5880, "Guten Morgen zusammen.", "Anna Beispiel"),
                Segment("S0002", 6000, 9500, "Morgen! Wir haben 12 Standorte.", "Max Muster"),
            ],
        )

    def test_skips_header_note_style_and_region_blocks(self) -> None:
        text = (
            "WEBVTT - Besprechung\nKind: captions\nLanguage: de\n\n"
            "REGION\nid:unten\nwidth:40%\n\n"
            "STYLE\n::cue { color: yellow }\n\n"
            "NOTE Das ist ein Kommentar\nueber zwei Zeilen\n\n"
            "NOTE\n00:00:01.000 --> 00:00:02.000 steht in einer Notiz\n\n"
            "00:00:01.000 --> 00:00:02.000 region:unten align:start\nErster Satz.\n\n"
            "NOTE mitten drin\n\n"
            "00:00:03.000 --> 00:00:04.000\nZweiter Satz.\n"
        )
        self.assertEqual([segment.text for segment in parse_vtt(text)], ["Erster Satz.", "Zweiter Satz."])

    def test_short_and_long_times(self) -> None:
        text = "WEBVTT\n\n00:05.000 --> 00:07.250\nkurz\n\n01:02:03.004 --> 101:00:00.000\nlang\n"
        segments = parse_vtt(text)
        self.assertEqual([(s.t0_ms, s.t1_ms) for s in segments], [(5000, 7250), (3723004, 363600000)])

    def test_multiline_cue_becomes_one_line(self) -> None:
        text = "WEBVTT\n\n1\n00:00:01.000 --> 00:00:04.000\n<v Anna>Wir haben\n  zwei   Werke\nin Bayern.</v>\n"
        self.assertEqual(parse_vtt(text), [Segment("S0001", 1000, 4000, "Wir haben zwei Werke in Bayern.", "Anna")])

    def test_voice_with_class_and_other_tags(self) -> None:
        text = (
            "WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n"
            "<v.loud.first Max Muster><c.yellow>Das</c> ist <i>wirklich</i> <b>wichtig</b>"
            "<00:00:02.500> <u>so</u>.</v>\n"
        )
        self.assertEqual(parse_vtt(text)[0], Segment("S0001", 1000, 4000, "Das ist wirklich wichtig so.", "Max Muster"))

    def test_voice_without_end_tag_and_without_voice(self) -> None:
        text = "WEBVTT\n\n00:01.000 --> 00:02.000\n<v Anna>Ja.\n\n00:03.000 --> 00:04.000\nNiemand genannt.\n"
        self.assertEqual([(s.sprecher, s.text) for s in parse_vtt(text)], [("Anna", "Ja."), (None, "Niemand genannt.")])

    def test_html_entities(self) -> None:
        text = "WEBVTT\n\n00:01.000 --> 00:02.000\n<v M&amp;A Team>Kosten &lt; 5 &amp; Nutzen &gt; 3&nbsp;!&lrm;</v>\n"
        segment = parse_vtt(text)[0]
        self.assertEqual((segment.text, segment.sprecher), ("Kosten < 5 & Nutzen > 3 !", "M&A Team"))

    def test_empty_cues_are_dropped_and_ids_stay_continuous(self) -> None:
        text = (
            "WEBVTT\n\n00:01.000 --> 00:02.000\nEins\n\n00:02.000 --> 00:03.000\n<v Anna></v>\n\n"
            "00:03.000 --> 00:04.000\n\n00:04.000 --> 00:05.000\nZwei\n"
        )
        self.assertEqual([(s.id, s.text) for s in parse_vtt(text)], [("S0001", "Eins"), ("S0002", "Zwei")])

    def test_block_without_timing_is_skipped(self) -> None:
        text = "WEBVTT\n\nnur eine Zeile\nohne Zeit\n\n00:01.000 --> 00:02.000\nEins\n"
        self.assertEqual([s.text for s in parse_vtt(text)], ["Eins"])

    def test_cue_right_after_the_header_without_blank_line(self) -> None:
        text = "WEBVTT\n00:01.000 --> 00:02.000\nEins\n\n00:03.000 --> 00:04.000\nZwei\n"
        self.assertEqual([(s.id, s.text) for s in parse_vtt(text)], [("S0001", "Eins"), ("S0002", "Zwei")])
        with_metadata = "WEBVTT\nKind: captions\n00:01.000 --> 00:02.000\nEins\n\n00:03.000 --> 00:04.000\nZwei\n"
        self.assertEqual([s.text for s in parse_vtt(with_metadata)], ["Eins", "Zwei"])
        with self.assertRaisesRegex(TranscriptError, "Zeile 2: Zeitangabe nicht lesbar"):
            parse_vtt("WEBVTT\n00:01.000 --> irgendwann\nEins\n")

    def test_end_before_start_names_the_line(self) -> None:
        text = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nEins\n\n01:00.000 --> 00:01.000\nZwei\n"
        expected = r"Zeile 6: Das Ende liegt vor dem Anfang: 01:00\.000 --> 00:01\.000"
        with self.assertRaisesRegex(TranscriptError, expected):
            parse_vtt(text)
        self.assertEqual(len(parse_vtt("WEBVTT\n\n00:01.000 --> 00:01.000\nKurz\n")), 1)  # gleich ist erlaubt

    def test_reads_files_with_bom_and_windows_line_ends(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "teams.vtt"
            path.write_bytes((BOM + TEAMS.replace("\n", "\r\n")).encode("utf-8"))
            self.assertEqual(read_vtt(path), parse_vtt(TEAMS))
            self.assertEqual(read_vtt(str(path)), parse_vtt(TEAMS))

    def test_missing_header(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "falsch.vtt"
            path.write_text("WEBVTTX\n\n00:01.000 --> 00:02.000\nEins\n", encoding="utf-8")
            with self.assertRaisesRegex(TranscriptError, "falsch.vtt: keine WebVTT-Datei"):
                read_vtt(path)

    def test_unreadable_timing_names_the_line(self) -> None:
        text = "WEBVTT\n\n00:01.000 --> 00:02.000\nEins\n\n7\n00:61.000 --> 00:62.000\nZwei\n"
        with self.assertRaisesRegex(TranscriptError, r"Zeile 7: Zeitangabe nicht lesbar: 00:61\.000 --> 00:62\.000"):
            parse_vtt(text)

    def test_missing_file(self) -> None:
        with self.assertRaisesRegex(TranscriptError, "Datei nicht gefunden"):
            read_vtt("/gibt/es/nicht/gespraech.vtt")

    def test_read_vtt_always_takes_a_path(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "WEBVTT Export Kunde.vtt"
            path.write_text(TEAMS, encoding="utf-8")
            self.assertEqual(read_vtt(str(path)), parse_vtt(TEAMS))
        for name in ("WEBVTT-fehlt.vtt", "WEBVTT Export fehlt.vtt", "WEBVTT"):
            with self.subTest(name=name), self.assertRaisesRegex(TranscriptError, f"Datei nicht gefunden: {name}"):
                read_vtt(name)

    def test_errors_name_the_source(self) -> None:
        with self.assertRaisesRegex(TranscriptError, "^Teams-Export: keine WebVTT-Datei"):
            parse_vtt("Kein WebVTT", "Teams-Export")
        with self.assertRaisesRegex(TranscriptError, "^WebVTT: keine WebVTT-Datei"):
            parse_vtt("")


class TestCheckWithMeasurements(unittest.TestCase):
    """Echte Ausgabe von Whisper aus der Messung (tests/data/whisper_messung.txt)."""

    def test_loop_without_vad(self) -> None:
        segments = check(measured("ohne_vad_stille"))
        # 0: richtige Zahl (50.000). 1-7: siebenmal dieselbe erfundene Zeile mit 30.000, markiert ab der zweiten.
        # 8 und 9 weichen ab und unterbrechen die Schleife; 10-13: viermal gleich, markiert ab der zweiten.
        self.assertEqual(flagged(segments, REPEAT), [2, 3, 4, 5, 6, 7, 11, 12, 13])
        self.assertIn("50.000", segments[0].text)
        self.assertIn("30.000", segments[1].text)
        # Grenze: die erste erfundene Zeile ist keine Wiederholung; als 30 s mit 20 Woertern ist sie "zeit_unsicher"
        self.assertNotIn(REPEAT, segments[1].hinweise)
        self.assertIn(SLOW, segments[1].hinweise)
        self.assertEqual(flagged(segments, GAP), [])  # ohne VAD fuellt Whisper die Stille mit Text

    def test_interrupted_loop(self) -> None:
        segments = check(measured("ohne_vad_lang"))
        texts = [segment.text for segment in segments]
        marked = flagged(segments, REPEAT)
        self.assertEqual(texts.count(LOOP), 58)
        self.assertEqual(len(marked), 52)
        self.assertTrue(all(texts[index] == LOOP for index in marked))
        # "God." unterbricht viermal; die beiden letzten Zeilen nach der letzten Unterbrechung bleiben ohne Hinweis.
        self.assertEqual([texts[index] for index in range(len(texts)) if texts[index] == "God."], ["God."] * 4)
        self.assertEqual(texts[-3:-1], [LOOP, LOOP])
        self.assertEqual(flagged(segments[-3:], REPEAT), [])

    def test_gap_with_vad(self) -> None:
        segments = check(measured("mit_vad_stille"))
        self.assertEqual([s.hinweise for s in segments], [(), (GAP,)])


class TestCheck(unittest.TestCase):
    def test_three_in_a_row_is_a_loop_two_is_not(self) -> None:
        two = check([seg(0, 1, "Ja."), seg(1, 2, "Ja."), seg(2, 3, "Nein.")])
        three = check([seg(0, 1, "Ja, genau."), seg(1, 2, "ja genau"), seg(2, 3, "JA – GENAU!"), seg(3, 4, "Weiter.")])
        self.assertEqual(flagged(two, REPEAT), [])
        self.assertEqual(flagged(three, REPEAT), [1, 2])

    def test_same_text_from_different_speakers_is_no_loop(self) -> None:
        answers = check([seg(0, 1, "Ja.", "Anna"), seg(1, 2, "Ja.", "Bernd"), seg(2, 3, "Ja.", "Carla")])
        self.assertEqual(flagged(answers, REPEAT), [])
        loop = check([seg(0, 1, "Ja.", "Anna"), seg(1, 2, "Ja.", "Anna"), seg(2, 3, "Ja.", "Anna")])
        self.assertEqual(flagged(loop, REPEAT), [1, 2])
        broken = check([seg(0, 1, "Ja.", "Anna"), seg(1, 2, "Ja.", "Anna"), seg(2, 3, "Ja.", "Bernd")])
        self.assertEqual(flagged(broken, REPEAT), [])  # der Sprecherwechsel beendet die Folge
        empty = check([seg(0, 1, "...", "Anna"), seg(1, 2, "…", "Anna"), seg(2, 3, "!", "Anna")])
        self.assertEqual(flagged(empty, REPEAT), [])  # ohne Woerter keine Schleife

    def test_overlapping_segments_are_no_gap(self) -> None:
        segments = check(
            [seg(0, 60, " ".join(["Rede"] * 150), "Anna"), seg(10, 12, "Einwurf.", "Max"), seg(61, 63, "Weiter.", "Anna")]
        )
        self.assertEqual([s.hinweise for s in segments], [(), (), ()])
        markdown = to_markdown(segments, "Überlappung")
        self.assertNotIn("Lücke", markdown)

    def test_gap_needs_more_than_the_limit(self) -> None:
        segments = check(
            [
                Segment("", 40_000, 41_000, "erstes Segment nach langer Stille"),
                Segment("", 41_000 + GAP_MS, 72_000, "genau an der Grenze"),
                Segment("", 72_000 + GAP_MS + 1, 110_000, "knapp darueber"),
            ]
        )
        self.assertEqual([s.hinweise for s in segments], [(), (), (GAP,)])

    def test_too_slow_segment_spans_silence(self) -> None:
        # gemessen 2026-12-11: zwei Saetze vor und nach 40 s Stille in einem Segment
        merged = "Moment, ich hole kurz die Zahlen aus der Buchhaltung. Da bin ich wieder."
        segments = check(
            [
                Segment("", 47_000, 94_300, merged),
                Segment("", 94_700, 124_700, " ".join(["Wort"] * 75)),  # 30 s mit 2,5 Woertern je Sekunde
                Segment("", 125_000, 135_000, "Ja."),  # kurz genug, auch wenn es still war
            ]
        )
        self.assertEqual([s.hinweise for s in segments], [(SLOW,), (), ()])
        markdown = to_markdown(segments, "Stille im Segment")
        self.assertIn(f"- [00:47] {merged} *(Hinweis: Zeit unsicher)*\n", markdown)
        self.assertIn("- [02:05] Ja.\n", markdown)

    def test_too_slow_limits_and_numbers(self) -> None:
        exactly = check([Segment("", 0, 20_000, " ".join(["Wort"] * 20))])  # genau 1 Wort je Sekunde
        short = check([Segment("", 0, SLOW_MIN_MS, "Ja.")])  # genau an der Grenze der Dauer
        below = check([Segment("", 0, 20_000, " ".join(["Wort"] * 19))])
        self.assertEqual([exactly[0].hinweise, short[0].hinweise, below[0].hinweise], [(), (), (SLOW,)])
        # gemessen mit say: 14,65 s ohne Pause; Ziffernfolgen zaehlen je Gruppe, sonst waeren es nur 14 Woerter
        numbers = "Wir hatten 2022 rund 1.250.000 Euro Umsatz, 2023 1.480.000 und dieses Jahr voraussichtlich 1.720.000."
        self.assertEqual(check([Segment("", 0, 14_650, numbers)])[0].hinweise, ())

    def test_known_phrases(self) -> None:
        for text in (
            "Untertitel im Auftrag des ZDF, 2018",
            "Untertitelung des ZDF für funk, 2017",
            "Untertitel der Amara.org-Community",
            "Vielen Dank fürs Zuschauen!",
            "Danke für's Zuschauen.",
            "Bis zum nächsten Mal.",
            "Copyright WDR 2021",
            "© BR 2020",
            "SWR 2020",
            "[Musik]",
            "* Musik *",
            "Abonniert den Kanal!",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_phrase(text))

    def test_ordinary_sentences_are_not_phrases(self) -> None:
        for text in (
            "Wir haben ein Copyright-Problem mit dem Logo.",
            "Die Untertitel in unseren Schulungsvideos fehlen.",
            "Bis zum nächsten Mal haben wir die Zahlen.",
            "Die Musik im Werbespot kam gut an.",
            "Vielen Dank für die Zahlen.",
        ):
            with self.subTest(text=text):
                self.assertFalse(is_phrase(text))

    def test_marks_phrases(self) -> None:
        segments = check([seg(0, 5, "Wir brauchen 4 Techniker."), seg(5, 7, "Untertitel im Auftrag des ZDF, 2019")])
        self.assertEqual([s.hinweise for s in segments], [(), (PHRASE,)])

    def test_nothing_is_dropped_and_other_hints_stay(self) -> None:
        segments = [
            seg(0, 1, "Ja.", hinweise=("eigener", REPEAT)),  # veralteter Hinweis faellt weg, eigener bleibt
            seg(1, 2, "Ja."),
            seg(2, 3, "Ja."),
            seg(100, 101, "Vielen Dank fürs Zuschauen"),
        ]
        checked = check(segments)
        self.assertEqual([s.text for s in checked], [s.text for s in segments])
        self.assertEqual([s.hinweise for s in checked], [("eigener",), (REPEAT,), (REPEAT,), (GAP, PHRASE)])
        self.assertEqual(check(checked), checked)

    def test_empty(self) -> None:
        self.assertEqual(check([]), [])


class TestJsonl(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "transkript.jsonl"

    def test_round_trip(self) -> None:
        segments = [
            Segment("S0001", 0, 2500, "Größere Aufträge über 50.000 €", None, ()),
            Segment("S0002", 2500, 4000, "Zeile" + LINE_SEPARATOR + "mit Trenner", "Anna Beispiel", (REPEAT, GAP)),
        ]
        write_jsonl(segments, self.path)
        self.assertEqual(read_jsonl(self.path), segments)
        lines = self.path.read_text(encoding="utf-8").split("\n")
        self.assertEqual(len(lines), 3)  # zwei Zeilen und das Ende
        self.assertIn("Größere Aufträge über 50.000 €", lines[0])
        self.assertEqual(
            json.loads(lines[1]),
            {
                "id": "S0002",
                "t0_ms": 2500,
                "t1_ms": 4000,
                "text": "Zeile" + LINE_SEPARATOR + "mit Trenner",
                "sprecher": "Anna Beispiel",
                "hinweise": [REPEAT, GAP],
            },
        )

    def test_write_replaces_and_leaves_no_temporary_file(self) -> None:
        write_jsonl([seg(0, 1, "alt")], self.path)
        write_jsonl([], self.path)
        self.assertEqual(read_jsonl(self.path), [])
        self.assertEqual([p.name for p in Path(self.folder.name).iterdir()], ["transkript.jsonl"])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)  # Kundendaten: nur fuer den Nutzer

    def test_blank_lines_windows_line_ends_and_unknown_fields(self) -> None:
        self.path.write_bytes(
            b'\r\n{"id": "S0001", "t0_ms": 0, "t1_ms": 10, "text": "a", "rolle": "kunde"}\r\n\r\n   \n'
            b'{"id": "S0002", "t0_ms": 10, "t1_ms": 20, "text": "b", "sprecher": null, "hinweise": []}\n'
        )
        self.assertEqual(read_jsonl(self.path), [Segment("S0001", 0, 10, "a"), Segment("S0002", 10, 20, "b")])

    def test_errors_name_the_line(self) -> None:
        good = '{"id": "S0001", "t0_ms": 0, "t1_ms": 10, "text": "a"}'
        cases = {
            "{kaputt": "Zeile 3: kein gültiges JSON",
            '["S0001", 0, 10, "a"]': "Zeile 3: erwartet ein JSON-Objekt",
            '{"id": "S0002", "t1_ms": 10, "text": "a"}': "Zeile 3: Feld „t0_ms“ fehlt",
            '{"id": "S0002", "t0_ms": "0", "t1_ms": 10, "text": "a"}': "Zeile 3: Feld „t0_ms“ hat den falschen Typ",
            '{"id": "S0002", "t0_ms": true, "t1_ms": 10, "text": "a"}': "Zeile 3: Feld „t0_ms“ hat den falschen Typ",
            '{"id": "S0002", "t0_ms": 0, "t1_ms": 10, "text": "a", "sprecher": 5}': "Zeile 3: Feld „sprecher“",
            '{"id": "S0002", "t0_ms": 0, "t1_ms": 10, "text": "a", "hinweise": "x"}': "Zeile 3: Feld „hinweise“",
            '{"id": "S0002", "t0_ms": 20, "t1_ms": 10, "text": "a"}': "Zeile 3: Das Ende (t1_ms) liegt vor dem Anfang",
        }
        for line, message in cases.items():
            with self.subTest(line=line):
                self.path.write_text(f"{good}\n\n{line}\n", encoding="utf-8")
                with self.assertRaises(TranscriptError) as caught:
                    read_jsonl(self.path)
                self.assertIn(message, str(caught.exception))
                self.assertIn(str(self.path), str(caught.exception))

    def test_missing_file(self) -> None:
        with self.assertRaisesRegex(TranscriptError, "Datei nicht gefunden"):
            read_jsonl(self.path)


class TestFmtTime(unittest.TestCase):
    def test_minutes_and_hours(self) -> None:
        cases = {
            0: "00:00",
            999: "00:00",
            59_999: "00:59",
            61_000: "01:01",
            3_599_999: "59:59",
            3_600_000: "1:00:00",
            5_025_000: "1:23:45",
            36_000_000: "10:00:00",
            -5: "00:00",
        }
        for ms, expected in cases.items():
            with self.subTest(ms=ms):
                self.assertEqual(fmt_time(ms), expected)


class TestMarkdown(unittest.TestCase):
    def test_speakers_gaps_and_hints(self) -> None:
        segments = check(
            [
                seg(1, 4, "Guten Morgen.", "Anna"),
                seg(4, 6, "Wie geht es?", "Anna"),
                seg(6, 9, "Gut, danke.", "Max"),
                seg(60, 62, "Wieder da.", "Max"),
                seg(62, 63, "Untertitel im Auftrag des ZDF, 2018", "Max"),
            ]
        )
        self.assertEqual(
            to_markdown(segments, "Gespräch Muster GmbH"),
            "# Gespräch Muster GmbH\n\n"
            "*01:03 · 5 Segmente · Hinweise: 1 × Lücke davor, 1 × Floskel*\n\n"
            "**Anna**\n"
            "- [00:01] Guten Morgen.\n"
            "- [00:04] Wie geht es?\n\n"
            "**Max**\n"
            "- [00:06] Gut, danke.\n\n"
            "*— Lücke: 51 s ohne Text —*\n\n"
            "**Max**\n"
            "- [01:00] Wieder da.\n"
            "- [01:02] Untertitel im Auftrag des ZDF, 2018 *(Hinweis: Floskel)*\n",
        )

    def test_without_speakers_one_line_per_segment(self) -> None:
        segments = check([seg(0, 1, "Ja."), seg(1, 2, "Ja."), seg(2, 3, "Ja."), seg(3700, 3702, "Später.")])
        self.assertEqual(
            to_markdown(segments, "Aufnahme"),
            "# Aufnahme\n\n*1:01:42 · 4 Segmente · Hinweise: 2 × Wiederholung, 1 × Lücke davor*\n\n"
            "- [00:00] Ja.\n- [00:01] Ja. *(Hinweis: Wiederholung)*\n- [00:02] Ja. *(Hinweis: Wiederholung)*\n\n"
            "*— Lücke: 61 min 37 s ohne Text —*\n\n- [1:01:40] Später.\n",
        )

    def test_empty(self) -> None:
        self.assertEqual(to_markdown([], "Leer"), "# Leer\n\n*00:00 · 0 Segmente · keine Hinweise*\n")


class TestSummary(unittest.TestCase):
    def test_counts(self) -> None:
        segments = check(measured("ohne_vad_stille")) + [seg(400, 401, "x", hinweise=("eigener",))]
        found = summary(segments)
        self.assertEqual(found.duration_ms, 401_000)
        self.assertEqual(found.count, 17)
        # drei der erfundenen langen Segmente (24 bis 30 s) ueber dem Rauschen haben zu wenig Woerter fuer ihre Dauer
        self.assertEqual(found.hints, {REPEAT: 9, GAP: 0, PHRASE: 0, SLOW: 3, "eigener": 1})
        self.assertEqual(
            str(found), "06:41 · 17 Segmente · Hinweise: 9 × Wiederholung, 3 × Zeit unsicher, 1 × eigener"
        )

    def test_empty(self) -> None:
        self.assertEqual(summary([]).hints, {REPEAT: 0, GAP: 0, PHRASE: 0, SLOW: 0})

    def test_one_segment_is_singular(self) -> None:
        self.assertEqual(str(summary([seg(0, 1, "Ja.")])), "00:01 · 1 Segment · keine Hinweise")


class TestFmtDuration(unittest.TestCase):
    def test_seconds_and_minutes(self) -> None:
        cases = {0: "0 s", 59_999: "59 s", 60_000: "1 min 0 s", 3_697_000: "61 min 37 s", -5: "0 s", 1500.7: "1 s"}
        for ms, expected in cases.items():
            with self.subTest(ms=ms):
                self.assertEqual(transcript.fmt_duration(ms), expected)


class TestMain(unittest.TestCase):
    def run_main(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = transcript.main(["transcript", *args])
        return code, out.getvalue(), err.getvalue()

    def test_shows_jsonl_and_vtt(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            jsonl = Path(folder) / "lauf.jsonl"
            write_jsonl(measured("mit_vad_stille"), jsonl)
            vtt = Path(folder) / "teams.VTT"
            vtt.write_text(TEAMS, encoding="utf-8")
            code, out, err = self.run_main(str(jsonl))
            self.assertEqual((code, err), (0, ""))
            self.assertTrue(out.startswith("# lauf.jsonl\n"))
            self.assertIn("*— Lücke: 1 min 8 s ohne Text —*", out)  # check laeuft auch beim Anzeigen
            code, out, err = self.run_main(str(vtt))
            self.assertEqual((code, err), (0, ""))
            self.assertIn("**Anna Beispiel**\n- [00:03] Guten Morgen zusammen.", out)

    def test_wrong_call_and_errors(self) -> None:
        code, out, err = self.run_main()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("Aufruf:", err)
        code, _, err = self.run_main("/gibt/es/nicht/lauf.jsonl")
        self.assertEqual(code, 1)
        self.assertIn("Datei nicht gefunden", err)
        code, _, err = self.run_main("aufnahme.m4a")
        self.assertEqual(code, 1)
        self.assertIn(".jsonl oder .vtt", err)

    def test_help(self) -> None:
        code, out, _ = self.run_main("--hilfe")
        self.assertEqual(code, 0)
        self.assertIn("python -m local_agents.transcript", out)


if __name__ == "__main__":
    unittest.main()
