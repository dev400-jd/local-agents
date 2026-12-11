"""Tests fuer den Methodik-Katalog des Klarheitstools: Laden, Pruefen, Fundort, Anzeige.

Alle Tests arbeiten mit klarheit.example.toml (nur Platzhalter) oder mit
Abwandlungen davon; der echte Katalog und das echte Profil bleiben unberuehrt.
"""

import contextlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

os.environ["LOCAL_AGENTS_PROFILE"] = "/gibt/es/nicht/profile.toml"  # nie das echte Profil lesen
os.environ["LOCAL_AGENTS_KLARHEIT_KATALOG"] = "/gibt/es/nicht/klarheit-katalog.toml"  # nie den echten Katalog

from local_agents import klarheit_catalog  # noqa: E402
from local_agents.klarheit_catalog import (  # noqa: E402
    ENV,
    CatalogError,
    build_catalog,
    catalog_path,
    load_catalog,
    main,
    overview_lines,
)
from local_agents.profile import Profile  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "klarheit.example.toml"
# Was nie ins oeffentliche Repo darf: Adressen von Miro-Boards und Item-ids (19 Ziffern).
BOARD_URL = re.compile(r"miro\.com/app/board/")
ITEM_ID = re.compile(r"(?<!\d)\d{19}(?!\d)")


def example_data() -> dict:
    return tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))


def block_data(data: dict, block_id: str) -> dict:
    return next(block for block in data["block"] if block["id"] == block_id)


class TestExample(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = load_catalog(EXAMPLE)

    def test_example_is_valid_with_all_six_blocks(self) -> None:
        self.assertEqual(
            [block.id for block in self.catalog.bloecke],
            ["status_quo", "probleme", "ziele", "echte_ziele", "huerden", "weg"],
        )
        self.assertEqual(self.catalog.gespraechsarten, ("vorqualifizierung", "beratungsgespraech"))
        self.assertRegex(self.catalog.katalog_version, r"^beispiel-1\+[0-9a-f]{12}$")
        self.assertEqual(self.catalog.datei, str(EXAMPLE))

    def test_colors_of_the_template(self) -> None:
        colors = {block.id: block.farbe for block in self.catalog.bloecke}
        self.assertEqual(
            colors,
            {
                "status_quo": "light_yellow",
                "probleme": "red",
                "ziele": "light_green",
                "echte_ziele": "green",
                "huerden": "orange",
                "weg": "blue",
            },
        )

    def test_block_for_color(self) -> None:
        self.assertEqual(self.catalog.block_for_color("red").id, "probleme")
        self.assertEqual(self.catalog.block_for_color("green").id, "echte_ziele")
        self.assertIsNone(self.catalog.block_for_color("violet"))

    def test_lookups(self) -> None:
        self.assertEqual(self.catalog.block("weg").label, "Weg")
        self.assertEqual(self.catalog.hilfsfrage("we_1").text, "Platzhalter: Hilfsfrage zum Weg 1")
        self.assertEqual([f.id for f in self.catalog.facetten("probleme")], ["problem", "ursache"])
        self.assertEqual(self.catalog.block_of_facette("baustein").id, "weg")
        for lookup, key in ((self.catalog.block, "gibt_es_nicht"), (self.catalog.hilfsfrage, "xx_9")):
            with self.assertRaises(KeyError):
                lookup(key)

    def test_gap_rules_per_conversation_type(self) -> None:
        advice = {luecke.id for _, luecke in self.catalog.luecken("beratungsgespraech")}
        pre = {luecke.id for _, luecke in self.catalog.luecken("vorqualifizierung")}
        self.assertIn("sq_ohne_staerken", advice)
        self.assertNotIn("sq_ohne_staerken", pre)
        self.assertEqual(advice - pre, {"sq_ohne_staerken"})
        block, luecke = next(item for item in self.catalog.luecken("vorqualifizierung") if item[1].id == "pr_leer")
        self.assertEqual((block.id, luecke.regel), ("probleme", "block_leer"))
        with self.assertRaises(KeyError):
            list(self.catalog.luecken("workshop"))

    def test_allowed_relations(self) -> None:
        self.assertTrue(self.catalog.bezug_erlaubt("probleme.ursache", "probleme.problem"))
        self.assertTrue(self.catalog.bezug_erlaubt("echte_ziele.zeitpunkt", "ziele.ergebnis"))  # ganzer Block
        self.assertFalse(self.catalog.bezug_erlaubt("probleme.problem", "probleme.ursache"))
        self.assertFalse(self.catalog.bezug_erlaubt("ziele.ergebnis", "huerden.budget"))

    def test_catalog_is_frozen(self) -> None:
        with self.assertRaises(Exception):
            self.catalog.version = "anders"  # type: ignore[misc]

    def test_example_only_contains_placeholders(self) -> None:
        """Das Repo ist oeffentlich: Kein Wortlaut des Leitfadens im Beispiel."""
        data = example_data()
        texts = [data["quelle"]]
        for block in data["block"]:
            texts.append(block["leitfrage"])
            texts += [item["text"] for item in block.get("hilfsfrage", []) + block.get("nicht_tun", [])]
            texts += [luecke["hinweis"] for luecke in block.get("luecke", []) if "hinweis" in luecke]
        for values in (*data["marken"].values(), *data["woerter"].values()):
            texts += values
        for gruppe in data["fragengruppe"]:
            texts += [gruppe["name"], *gruppe["fragen"]]
        for text in texts:
            self.assertTrue(text.startswith("Platzhalter"), text)
        self.assertNotIn("miro.com", EXAMPLE.read_text(encoding="utf-8"))  # kein Link auf ein Board


class TestNoBoardIdsInRepo(unittest.TestCase):
    """Das Repo ist oeffentlich: keine Board-Adresse und keine Item-id in einer Datei, die Git sieht.

    Den Wortlaut des Leitfadens kann ein Test nicht suchen, ohne ihn selbst zu enthalten.
    """

    def test_no_board_url_or_item_id(self) -> None:
        git = shutil.which("git")
        if git is None:
            self.skipTest("git fehlt")
        listed = subprocess.run(
            [git, "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=ROOT, capture_output=True, check=False,
        )  # fmt: skip
        if listed.returncode != 0:
            self.skipTest("kein Git-Repo")
        found = []
        for name in filter(None, listed.stdout.decode("utf-8").split("\0")):
            try:
                text = (ROOT / name).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue  # Binaerdatei oder inzwischen geloescht
            found += [f"{name}: {pattern.pattern}" for pattern in (BOARD_URL, ITEM_ID) if pattern.search(text)]
        self.assertEqual(found, [])


class TestProblems(unittest.TestCase):
    """Jeder Mangel kommt als CatalogError mit deutschem Text, alle auf einmal."""

    def problems(self, data: dict) -> str:
        with self.assertRaises(CatalogError) as caught:
            build_catalog(data, "test.toml")
        return str(caught.exception)

    def test_duplicate_color(self) -> None:
        data = example_data()
        block_data(data, "ziele")["farbe"] = "green"
        text = self.problems(data)
        self.assertIn("Farbe „green“ gehört zu mehreren Blöcken (ziele, echte_ziele)", text)

    def test_color_outside_palette(self) -> None:
        data = example_data()
        block_data(data, "weg")["farbe"] = "hellblau"
        self.assertIn("block[weg].farbe: unbekannter Wert „hellblau“", self.problems(data))

    def test_missing_block(self) -> None:
        data = example_data()
        data["block"] = [block for block in data["block"] if block["id"] != "huerden"]
        # die Regel hu_ohne_baustein verschwindet mit; der Bezug weg.baustein -> huerden bleibt gueltig
        self.assertIn("block[huerden] fehlt", self.problems(data))

    def test_duplicate_block_and_shared_number(self) -> None:
        data = example_data()
        block_data(data, "weg")["nr"] = 3
        self.assertIn("Nummer 3 tragen mehrere Blöcke (huerden, weg)", self.problems(data))
        self.assertEqual(load_catalog(EXAMPLE).block("echte_ziele").nr, 2)  # ziele und echte_ziele duerfen

    def test_unknown_follow_up_question(self) -> None:
        data = example_data()
        block_data(data, "probleme")["luecke"][1]["folgefragen"] = ["pr_9"]
        self.assertIn("block[probleme].luecke[pr_ohne_ursache].folgefragen: „pr_9“ ist keine Hilfsfrage", self.problems(data))

    def test_follow_up_questions_required(self) -> None:
        data = example_data()
        block_data(data, "probleme")["luecke"][1]["folgefragen"] = []
        self.assertIn("block[probleme].luecke[pr_ohne_ursache].folgefragen: braucht mindestens einen Eintrag", self.problems(data))

    def test_unknown_facet_in_rule(self) -> None:
        data = example_data()
        block_data(data, "status_quo")["luecke"][1]["facetten"] = ["staerke"]
        self.assertIn("„staerke“ ist keine Facette des Blocks status_quo", self.problems(data))
        data = example_data()
        block_data(data, "huerden")["luecke"][1]["fehlt_facette"] = "bausteine"
        self.assertIn("fehlt_facette: „bausteine“ ist keine Facette im Katalog", self.problems(data))

    def test_unknown_rule(self) -> None:
        data = example_data()
        block_data(data, "weg")["luecke"][0]["regel"] = "facette_leer"
        self.assertIn("unbekannte Regel „facette_leer“", self.problems(data))

    def test_rule_needs_exactly_its_fields(self) -> None:
        data = example_data()
        luecke = block_data(data, "status_quo")["luecke"][0]
        luecke["facetten"] = ["staerken"]  # block_leer kennt keine Facetten
        del block_data(data, "probleme")["luecke"][1]["fehlt_facette"]
        text = self.problems(data)
        self.assertIn("block[status_quo].luecke[sq_leer]: facetten passt nicht zur Regel block_leer", text)
        self.assertIn("block[probleme].luecke[pr_ohne_ursache]: Regel karte_ohne_bezug braucht fehlt_facette", text)

    def test_rule_without_allowed_relation(self) -> None:
        data = example_data()
        data["bezug"] = [bezug for bezug in data["bezug"] if bezug["von"] != "weg.baustein"]
        self.assertIn("kein [[bezug]] von weg.baustein nach huerden.personen", self.problems(data))

    def test_unknown_relation_target(self) -> None:
        data = example_data()
        data["bezug"].append({"von": "ziele.messgroesse", "nach": "ziele.problem"})
        data["bezug"].append({"von": "kunde", "nach": "ziele"})
        text = self.problems(data)
        self.assertIn("nach „ziele.problem“: ziele hat keine Facette problem", text)
        self.assertIn("von „kunde“: unbekannter Block", text)

    def test_relation_with_dot_but_without_facet(self) -> None:
        data = example_data()
        data["bezug"].append({"von": "probleme.", "nach": "status_quo"})
        data["bezug"].append({"von": "ziele", "nach": "huerden."})
        text = self.problems(data)
        self.assertIn("von „probleme.“: nach dem Punkt fehlt die Facette", text)
        self.assertIn("nach „huerden.“: nach dem Punkt fehlt die Facette", text)

    def test_extra_field_is_a_typo(self) -> None:
        data = example_data()
        block_data(data, "ziele")["hilfsfrage"][0]["txt"] = "Platzhalter"
        data["karte"]["max_zeichn"] = 50
        text = self.problems(data)
        self.assertIn("block[ziele].hilfsfrage[zi_1].txt: unbekanntes Feld (Tippfehler?)", text)
        self.assertIn("karte.max_zeichn: unbekanntes Feld (Tippfehler?)", text)
        self.assertIn("2 Mängel", text)

    def test_applies_to_outside_conversation_types(self) -> None:
        data = example_data()
        data["gespraechsarten"] = ["beratungsgespraech"]
        block_data(data, "weg")["luecke"][0]["gilt_fuer"] = ["vorqualifizierung"]
        self.assertIn("gilt_fuer: „vorqualifizierung“ steht nicht unter gespraechsarten", self.problems(data))
        data = example_data()
        data["gespraechsarten"].append("workshop")
        self.assertIn("gespraechsarten: unbekannter Wert „workshop“", self.problems(data))

    def test_empty_version(self) -> None:
        data = example_data()
        data["version"] = "  "
        self.assertIn("version: darf nicht leer sein", self.problems(data))
        del data["version"]
        self.assertIn("version: Pflichtfeld fehlt", self.problems(data))

    def test_card_limits(self) -> None:
        data = example_data()
        data["karte"] = {"max_zeichen": 0, "min_woerter": 5, "max_woerter": 3}
        text = self.problems(data)
        self.assertIn("karte.max_zeichen: muss größer als 0 sein", text)
        self.assertIn("min_woerter (5) ist größer als max_woerter (3)", text)

    def test_duplicate_ids(self) -> None:
        data = example_data()
        block_data(data, "weg")["hilfsfrage"].append({"id": "sq_1", "text": "Platzhalter"})
        block_data(data, "weg")["facette"][0]["fragen"] = ["sq_1"]
        text = self.problems(data)
        self.assertIn("hilfsfrage-id „sq_1“ steht mehrfach", text)

    def test_facet_questions_belong_to_the_block(self) -> None:
        data = example_data()
        block_data(data, "weg")["facette"][0]["fragen"] = ["sq_1"]
        self.assertIn("block[weg].facette[naechster_schritt].fragen: „sq_1“ ist keine Hilfsfrage dieses Blocks", self.problems(data))

    def test_wrong_types_and_values(self) -> None:
        data = example_data()
        block_data(data, "ziele")["nr"] = "2"
        block_data(data, "ziele")["nicht_tun"][0]["art"] = "pflicht"
        data["fragengruppe"][0]["behandlung"] = "ignorieren"
        with self.assertRaises(CatalogError) as caught:
            build_catalog(data)
        self.assertIn("block[ziele].nr: braucht eine ganze Zahl", str(caught.exception))
        block_data(data, "ziele")["nr"] = 2
        text = self.problems(data)
        self.assertIn("nicht_tun[zi_nicht_1].art: unbekannter Wert „pflicht“", text)
        self.assertIn("fragengruppe[gruppe_1].behandlung: unbekannter Wert „ignorieren“", text)

    def test_all_problems_at_once(self) -> None:
        data = example_data()
        block_data(data, "weg")["farbe"] = "orange"
        block_data(data, "probleme")["luecke"][1]["folgefragen"] = ["pr_9"]
        data["version"] = "x"
        data["karte"]["min_woerter"] = 9
        self.assertIn("3 Mängel", self.problems(data))


class TestLoad(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def write(self, text: str, name: str = "katalog.toml") -> Path:
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_toml_syntax_error_names_file_and_place(self) -> None:
        path = self.write('version = "1"\n[karte\n')
        with self.assertRaises(CatalogError) as caught:
            load_catalog(path)
        self.assertIn(str(path), str(caught.exception))
        self.assertIn("TOML-Fehler", str(caught.exception))
        self.assertIn("line 2", str(caught.exception))

    def test_not_utf8(self) -> None:
        path = self.folder / "katalog.toml"
        path.write_bytes(b'version = "\xff"\n')
        with self.assertRaises(CatalogError):
            load_catalog(path)

    def test_missing_file_points_to_example_and_maintainers(self) -> None:
        with self.assertRaises(CatalogError) as caught:
            load_catalog(self.folder / "fehlt.toml")
        text = str(caught.exception)
        self.assertIn("klarheit.example.toml", text)
        self.assertIn("Methodik-Verantwortlichen", text)
        self.assertIn(ENV, text)

    def test_version_changes_with_every_change(self) -> None:
        text = EXAMPLE.read_text(encoding="utf-8")
        first = load_catalog(self.write(text)).katalog_version
        self.assertEqual(load_catalog(self.write(text, "kopie.toml")).katalog_version, first)
        changed = load_catalog(self.write(text + "\n# nur ein Kommentar\n")).katalog_version
        self.assertNotEqual(changed, first)
        self.assertTrue(changed.startswith("beispiel-1+"))

    def test_place_order_argument_environment_profile_default(self) -> None:
        profile = Profile(klarheit_katalog="~/aus-dem-profil.toml")
        with mock.patch.dict(os.environ, {ENV: "/aus/der/umgebung.toml"}):
            self.assertEqual(catalog_path("/als/argument.toml", profile), Path("/als/argument.toml"))
            self.assertEqual(catalog_path(None, profile), Path("/aus/der/umgebung.toml"))
        with mock.patch.dict(os.environ, {ENV: ""}):
            self.assertEqual(catalog_path(None, profile), Path.home() / "aus-dem-profil.toml")
            with mock.patch.object(klarheit_catalog, "DEFAULT_CATALOG_PATH", Path("/standard.toml")):
                self.assertEqual(catalog_path(None, Profile()), Path("/standard.toml"))

    def test_profile_is_read_only_when_needed(self) -> None:
        with mock.patch.object(klarheit_catalog, "load_profile", side_effect=AssertionError("Profil gelesen")):
            self.assertEqual(catalog_path("/als/argument.toml"), Path("/als/argument.toml"))
            with mock.patch.dict(os.environ, {ENV: "/aus/der/umgebung.toml"}):
                self.assertEqual(catalog_path(), Path("/aus/der/umgebung.toml"))

    def test_profile_from_file_when_nothing_else(self) -> None:
        catalog_file = self.write(EXAMPLE.read_text(encoding="utf-8"))
        profile_file = self.write(f'[klarheit]\nkatalog = "{catalog_file}"\n', "profile.toml")
        with mock.patch.dict(os.environ, {ENV: "", "LOCAL_AGENTS_PROFILE": str(profile_file)}):
            self.assertEqual(load_catalog().datei, str(catalog_file))


class TestOverview(unittest.TestCase):
    def test_overview_names_blocks_and_counts_without_texts(self) -> None:
        text = "\n".join(overview_lines(load_catalog(EXAMPLE)))
        self.assertIn("0  Status Quo (status_quo) · Farbe light_yellow · Seite aktuell", text)
        self.assertIn("Hilfsfragen 2 · Nicht tun 2 (Verbote 1, Empfehlungen 1) · Facetten 2 · Lücken 2", text)
        self.assertNotIn("Platzhalter", text)  # weder Quelle noch Leitfragen noch andere Texte

    def test_full_overview_shows_all_texts(self) -> None:
        text = "\n".join(overview_lines(load_catalog(EXAMPLE), full=True))
        self.assertIn("Quelle: Platzhalter", text)
        self.assertIn("Leitfrage: Platzhalter: Leitfrage zum Weg", text)
        self.assertIn("we_1: Platzhalter: Hilfsfrage zum Weg 1", text)
        self.assertIn("zi_nicht_2 (empfehlung): Platzhalter: Empfehlung bei den Zielen 1", text)
        self.assertIn("hu_ohne_baustein: Karte mit personen oder budget ohne baustein mit Bezug darauf", text)
        self.assertIn("Folgefrage: Platzhalter: Hilfsfrage zum Weg 1", text)
        self.assertIn("weg.baustein → huerden", text)
        self.assertIn("Fragengruppe gruppe_1 (keine_karte)", text)

    def test_multiline_text_stays_in_its_column(self) -> None:
        data = example_data()
        block_data(data, "weg")["hilfsfrage"][0]["text"] = "Platzhalter: Zeile 1\nZeile 2"
        text = "\n".join(overview_lines(build_catalog(data), full=True))
        self.assertIn("     we_1: Platzhalter: Zeile 1\n       Zeile 2", text)


class TestMain(unittest.TestCase):
    def run_main(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["klarheit_catalog", *args])
        return code, out.getvalue(), err.getvalue()

    def test_valid_catalog_exits_0(self) -> None:
        code, out, err = self.run_main(str(EXAMPLE))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Version: beispiel-1+", out)
        code, out, _ = self.run_main("--voll", str(EXAMPLE))
        self.assertEqual(code, 0)
        self.assertIn("sq_1: Platzhalter: Hilfsfrage zum Status Quo 1", out)

    def test_problems_exit_1_on_stderr(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "katalog.toml"
            path.write_text(EXAMPLE.read_text(encoding="utf-8").replace('farbe = "blue"', 'farbe = "red"'), encoding="utf-8")
            code, out, err = self.run_main(str(path))
        self.assertEqual((code, out), (1, ""))
        self.assertIn("Farbe „red“ gehört zu mehreren Blöcken", err)

    def test_missing_catalog_exits_1(self) -> None:
        code, _, err = self.run_main()  # Fundort aus der Umgebung, dort gibt es nichts
        self.assertEqual(code, 1)
        self.assertIn("Kein Methodik-Katalog", err)

    def test_wrong_call_exits_2(self) -> None:
        for args in (("a.toml", "b.toml"), ("--kurz",), ("--voll", "--voll")):
            with self.subTest(args=args):
                code, _, err = self.run_main(*args)
                self.assertEqual(code, 2)
                self.assertIn("Aufruf:", err)

    def test_help(self) -> None:
        code, out, _ = self.run_main("--help")
        self.assertEqual(code, 0)
        self.assertIn("python -m local_agents.klarheit_catalog", out)


if __name__ == "__main__":
    unittest.main()
