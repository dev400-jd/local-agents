"""Tests fuer die Wahl des Modells je Agent: installierte lokale Ollama-Modelle und der Eintrag unter [models]."""

import os
import stat
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from local_agents import agent as defaults
from local_agents import model_choice
from local_agents.context_window import OllamaError
from local_agents.model_choice import ChoiceError, Installed
from local_agents.profile import Profile, ProfileError, load_profile

TAGS = {
    "models": [
        {"name": "gpt-oss:20b", "size": 13_793_441_566, "details": {"family": "gpt-oss", "parameter_size": "20.9B", "quantization_level": "MXFP4"}},
        {"name": "gpt-oss:20b-ctx16k", "size": 13_793_441_582, "details": {"family": "gpt-oss", "parameter_size": "20.9B", "quantization_level": "MXFP4"}},
        {"name": "bge-m3:latest", "size": 1_157_672_605, "details": {"family": "bert", "parameter_size": "566.70M", "quantization_level": "F16"}},
        {"name": "gpt-oss:120b-cloud", "size": 384, "remote_host": "https://ollama.com:443", "details": {}},
        {"name": "glm-4.6:cloud", "size": 384, "details": {}},
        {"name": "mistral:7b", "size": 4_100_000_000, "details": {"family": "llama", "parameter_size": "7.2B", "quantization_level": "Q4_K_M"}},
        {"name": "alt:latest", "size": 1_000_000_000, "details": {"family": "llama"}},
    ]
}
SHOW = {
    "gpt-oss:20b": {"capabilities": ["completion", "tools", "thinking"], "parameters": "temperature 1"},
    "gpt-oss:20b-ctx16k": {"capabilities": ["completion", "tools", "thinking"], "parameters": "num_ctx 16384\ntemperature 1"},
    "bge-m3:latest": {"capabilities": ["embedding"]},
    "mistral:7b": {"capabilities": ["completion"]},
}


class FakeOllama:
    """Antwortet wie /api/tags und /api/show; ein Modell ohne Eintrag in SHOW laesst /api/show scheitern."""

    def __init__(self) -> None:
        self.paths: list[tuple[str, object]] = []

    def __call__(self, path: str, payload: dict | None) -> dict:
        self.paths.append((path, payload))
        if path == "/api/tags":
            return TAGS
        if path == "/api/show" and payload is not None and payload["model"] in SHOW:
            return SHOW[payload["model"]]
        raise OllamaError("Ollama meldet 404")


class TestInstalled(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(mock.patch.object(defaults, "OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"))

    def test_local_models_sorted_cloud_marked(self) -> None:
        ollama = FakeOllama()
        found = model_choice.installed_models(ollama)
        self.assertEqual(
            [(model.name, model.local) for model in found],
            [
                ("alt:latest", True), ("bge-m3:latest", True), ("glm-4.6:cloud", False), ("gpt-oss:120b-cloud", False),
                ("gpt-oss:20b", True), ("gpt-oss:20b-ctx16k", True), ("mistral:7b", True),
            ],
        )
        self.assertEqual(
            [model.name for model in model_choice.choosable(found)], ["alt:latest", "gpt-oss:20b", "gpt-oss:20b-ctx16k", "mistral:7b"]
        )
        asked = [payload["model"] for path, payload in ollama.paths if path == "/api/show"]
        self.assertNotIn("gpt-oss:120b-cloud", asked)  # nach Cloud-Modellen fragt es gar nicht
        self.assertNotIn("glm-4.6:cloud", asked)

    def test_what_writes_text_and_what_does_not(self) -> None:
        found = {model.name: model for model in model_choice.installed_models(FakeOllama())}
        self.assertFalse(found["bge-m3:latest"].usable)  # nur Embeddings
        self.assertTrue(found["gpt-oss:20b"].usable)
        self.assertTrue(found["alt:latest"].usable)  # ohne Angabe von Ollama: kein Embedding-Familie, also ja
        self.assertFalse(Installed("x", family="nomic-bert").usable)
        self.assertEqual(found["gpt-oss:20b-ctx16k"].context, 16384)
        self.assertIsNone(found["gpt-oss:20b"].context)
        self.assertFalse(found["mistral:7b"].tools)
        self.assertTrue(found["alt:latest"].tools)  # unbekannt gilt als ja

    def test_detail(self) -> None:
        found = {model.name: model for model in model_choice.installed_models(FakeOllama())}
        self.assertEqual(found["gpt-oss:20b-ctx16k"].detail, "20.9B · MXFP4 · 13,8 GB · Kontext 16K")
        self.assertEqual(found["mistral:7b"].detail, "7.2B · Q4_K_M · 4,1 GB · ohne Werkzeuge")
        self.assertEqual(Installed("x", context=16000).detail, "Kontext 16K")

    def test_ollama_on_another_machine_offers_nothing(self) -> None:
        ollama = FakeOllama()
        with self.assertRaises(ChoiceError) as caught:
            model_choice.installed_models(ollama, "http://gpu-server.example:11434/v1")
        self.assertIn("gpu-server.example", str(caught.exception))
        self.assertEqual(ollama.paths, [])

    def test_ollama_down_is_an_ollama_error(self) -> None:
        def down(path: str, payload: dict | None) -> dict:
            raise OllamaError("Ollama ist nicht erreichbar: Connection refused")

        with self.assertRaises(OllamaError):
            model_choice.installed_models(down)

    def test_a_cloud_model_without_cloud_in_its_name(self) -> None:
        tags = {"models": [{"name": "mein-gpt:latest", "remote_host": "https://ollama.com:443"}, {"name": "ollama:v1"}]}
        found = model_choice.installed_models(lambda path, payload: tags if path == "/api/tags" else {"capabilities": ["completion"]})
        self.assertEqual([(model.name, model.local) for model in found], [("mein-gpt:latest", False), ("ollama:v1", True)])
        self.assertFalse(model_choice.find_installed("mein-gpt", found).local)
        self.assertEqual(model_choice.find_installed("ollama:v1", found).name, "ollama:v1")  # ein Modell, das so heisst
        self.assertEqual(model_choice.find_installed("ollama:V1", found).name, "ollama:v1")  # auch anders geschrieben
        only_v1 = [model_choice.Installed("v1:latest")]
        self.assertEqual(model_choice.find_installed("ollama:v1", only_v1).name, "v1:latest")  # Vorsilbe wie im Profil
        # Ein Eintrag fuer das Modell „ollama:v1“ (im Profil ollama:ollama:v1) ist nicht v1:latest.
        row = next(row for row in model_choice.assignments(Profile(models={"fragen": "ollama:ollama:v1"})) if row.agent == "fragen")
        self.assertEqual(row.name, "ollama:v1")
        self.assertIsNone(row.installed(only_v1))

    def test_find_installed(self) -> None:
        found = model_choice.installed_models(FakeOllama())
        self.assertEqual(model_choice.find_installed("gpt-oss:20b", found).name, "gpt-oss:20b")
        self.assertEqual(model_choice.find_installed("ollama:mistral:7b", found).name, "mistral:7b")
        self.assertEqual(model_choice.find_installed("alt", found).name, "alt:latest")
        self.assertIsNone(model_choice.find_installed("gpt-oss", found))  # nur :latest wird ergaenzt
        self.assertIsNone(model_choice.find_installed("qwen3.8:27b", found))
        self.assertEqual(model_choice.find_installed("ALT", found).name, "alt:latest")  # wie Ollama: Schreibung egal
        self.assertEqual(model_choice.find_installed("GPT-OSS:20B", found).name, "gpt-oss:20b")
        self.assertIsNone(model_choice.find_installed("", found))

    def test_outside(self) -> None:
        self.assertEqual(model_choice.outside("gpt-oss:120b-cloud"), "Ollama Cloud")
        self.assertEqual(model_choice.outside("GPT-OSS:120B-CLOUD"), "Ollama Cloud")  # Ollama achtet nicht auf Schreibung
        self.assertEqual(model_choice.outside("ollama:glm-4.6:cloud"), "Ollama Cloud")
        self.assertEqual(model_choice.outside("openai:gpt-5-mini"), "OpenAI")
        self.assertEqual(model_choice.outside("chatgpt-abo:x"), "ChatGPT-Abo")
        self.assertEqual(model_choice.outside("mistral:7b"), "")  # ein Ollama-Name, der nur so aussieht
        self.assertEqual(model_choice.outside("gpt-oss:20b"), "")

    def test_spec_for(self) -> None:
        self.assertEqual(model_choice.spec_for("gpt-oss:20b"), "gpt-oss:20b")
        self.assertEqual(model_choice.spec_for("mistral:7b"), "ollama:mistral:7b")  # sieht aus wie ein Anbieter
        self.assertEqual(model_choice.spec_for("claude-abo:x"), "ollama:claude-abo:x")
        self.assertEqual(model_choice.spec_for("bge-m3:latest"), "bge-m3:latest")

    def test_find_agent(self) -> None:
        self.assertEqual(model_choice.find_agent("Fragen"), "fragen")
        self.assertEqual(model_choice.find_agent("standard"), "default")
        self.assertEqual(model_choice.find_agent("default"), "default")
        self.assertIsNone(model_choice.find_agent("gespraech"))


class TestAssignments(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(mock.patch.object(defaults, "OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"))
        self.enterContext(mock.patch.object(defaults, "MODEL_NAME", "gpt-oss:20b"))

    def test_rows_and_sources(self) -> None:
        profile = Profile(models={"default": "gpt-oss:20b-ctx16k", "fragen": "qwen3.8:27b-mlx", "planner": "mistral-x:1", "nachricht": "claude-abo:sonnet"})
        rows = {row.agent: row for row in model_choice.assignments(profile)}
        self.assertEqual(list(rows)[0], "default")
        self.assertEqual((rows["default"].name, rows["default"].source), ("gpt-oss:20b-ctx16k", "eigener Eintrag"))
        self.assertEqual((rows["fragen"].name, rows["fragen"].source), ("qwen3.8:27b-mlx", "eigener Eintrag"))
        self.assertEqual((rows["kalender"].name, rows["kalender"].source, rows["kalender"].own), ("gpt-oss:20b-ctx16k", "Standard", ""))
        self.assertEqual((rows["rueckmeldung"].name, rows["rueckmeldung"].source), ("mistral-x:1", "wie planner"))
        self.assertTrue(rows["nachricht"].remote)
        self.assertEqual(rows["nachricht"].name, "sonnet")
        self.assertEqual(rows["fragen"].label, "Gesprächs-Agent")

    def test_without_profile_entries_the_code_decides(self) -> None:
        rows = {row.agent: row for row in model_choice.assignments(Profile())}
        self.assertEqual((rows["default"].name, rows["default"].source), ("gpt-oss:20b", "aus dem Code"))
        self.assertEqual(rows["status"].source, "Standard")

    def test_the_installed_model_of_a_row(self) -> None:
        found = model_choice.installed_models(FakeOllama())
        profile = Profile(models={"fragen": "ALT", "status": "ollama:mistral:7b", "nachricht": "gpt-oss:120b-cloud", "termin": "fehlt:1b"})
        rows = {row.agent: row for row in model_choice.assignments(profile)}
        self.assertEqual(rows["fragen"].installed(found).name, "alt:latest")
        self.assertEqual(rows["status"].installed(found).name, "mistral:7b")
        self.assertIsNone(rows["nachricht"].installed(found))  # ausserhalb
        self.assertIsNone(rows["termin"].installed(found))  # nicht installiert

    def test_standard_name_and_followers(self) -> None:
        profile = Profile(models={"default": "gpt-oss:20b-ctx16k", "fragen": "qwen3.8:27b-mlx", "planner": "mistral-x:1"})
        self.assertEqual(model_choice.standard_name(profile, "fragen"), "gpt-oss:20b-ctx16k")
        self.assertEqual(model_choice.standard_name(profile, "rueckmeldung"), "mistral-x:1")
        self.assertEqual(model_choice.standard_name(profile, "default"), "gpt-oss:20b")
        self.assertEqual(model_choice.followers(profile, "planner"), ["rueckmeldung"])
        following = model_choice.followers(profile, "default")
        self.assertIn("kalender", following)
        self.assertNotIn("fragen", following)
        self.assertNotIn("rueckmeldung", following)


PROFILE_TEXT = """\
# Mein Profil
[person]
name = "Alex Beispiel"

[models]
# Kommentar ueber den Eintraegen
default = "gpt-oss:20b-ctx16k"   # Standard fuer alle
fragen = "qwen-turbo:iq3-m-ctx16k"
# status = "qwen3.5:9b-q8_0"

# gehoert schon zum naechsten Block
[telegram]
enabled = false
"""


class TestWriteModel(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "profile.toml"
        self.path.write_text(PROFILE_TEXT, encoding="utf-8")
        self.path.chmod(0o640)

    def text(self) -> str:
        return self.path.read_text(encoding="utf-8")

    def test_replace_keeps_comments_and_everything_else(self) -> None:
        models = model_choice.write_model("default", "gemma4:26b", self.path)
        self.assertEqual(models, {"default": "gemma4:26b", "fragen": "qwen-turbo:iq3-m-ctx16k"})
        self.assertEqual(self.text(), PROFILE_TEXT.replace('default = "gpt-oss:20b-ctx16k"', 'default = "gemma4:26b"'))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o640)
        self.assertEqual(load_profile(self.path).models["default"], "gemma4:26b")
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["profile.toml"])  # keine Zwischendatei

    def test_new_entry_goes_after_the_last_one(self) -> None:
        model_choice.write_model("status", "gpt-oss:20b", self.path)
        self.assertEqual(
            self.text(),
            PROFILE_TEXT.replace(
                'fragen = "qwen-turbo:iq3-m-ctx16k"\n', 'fragen = "qwen-turbo:iq3-m-ctx16k"\nstatus = "gpt-oss:20b"\n'
            ),
        )
        self.assertEqual(tomllib.loads(self.text())["telegram"], {"enabled": False})

    def test_remove_an_entry(self) -> None:
        models = model_choice.write_model("fragen", "", self.path)
        self.assertEqual(models, {"default": "gpt-oss:20b-ctx16k"})
        self.assertEqual(self.text(), PROFILE_TEXT.replace('fragen = "qwen-turbo:iq3-m-ctx16k"\n', ""))

    def test_removing_what_is_not_there_changes_nothing(self) -> None:
        before = self.path.stat().st_mtime_ns
        self.assertEqual(model_choice.write_model("status", "", self.path), {"default": "gpt-oss:20b-ctx16k", "fragen": "qwen-turbo:iq3-m-ctx16k"})
        self.assertEqual(self.text(), PROFILE_TEXT)
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_a_name_that_looks_like_a_provider(self) -> None:
        model_choice.write_model("fragen", "ollama:mistral:7b", self.path)
        self.assertEqual(load_profile(self.path).models["fragen"], "ollama:mistral:7b")

    def test_without_section_it_is_appended(self) -> None:
        self.path.write_text('[person]\nname = "Alex"', encoding="utf-8")  # ohne Zeilenende am Schluss
        model_choice.write_model("fragen", "gpt-oss:20b", self.path)
        self.assertEqual(self.text(), '[person]\nname = "Alex"\n\n[models]\nfragen = "gpt-oss:20b"\n')

    def test_without_file_it_is_created_only_for_you(self) -> None:
        path = self.folder / "neu" / "profile.toml"
        model_choice.write_model("default", "gpt-oss:20b", path)
        self.assertEqual(path.read_text(encoding="utf-8"), '[models]\ndefault = "gpt-oss:20b"\n')
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_quoted_key_and_other_value(self) -> None:
        self.path.write_text('[models]\n"fragen" = "a"  # bleibt\nstatus = 3\n', encoding="utf-8")
        models = model_choice.write_model("fragen", "b", self.path)
        self.assertEqual(self.text(), '[models]\n"fragen" = "b"  # bleibt\nstatus = 3\n')
        self.assertEqual(models, {"fragen": "b", "status": "3"})  # wie load_profile

    def test_a_value_that_is_not_text_is_replaced(self) -> None:
        self.path.write_text("[models]\nfragen = 3\n", encoding="utf-8")
        model_choice.write_model("fragen", "gpt-oss:20b", self.path)
        self.assertEqual(self.text(), '[models]\nfragen = "gpt-oss:20b"\n')

    def test_unicode_line_separators_in_comments_stay(self) -> None:
        for separator in ("\u2028", "\u2029", "\x85"):
            with self.subTest(repr(separator)):
                text = f'[models]\n# Notiz:{separator}fragen = "qwen" war zu langsam\nfragen = "gpt-oss:20b"\n\n[telegram]\nenabled = false\n'
                self.path.write_text(text, encoding="utf-8")
                self.assertEqual(model_choice.write_model("fragen", "", self.path), {})
                self.assertEqual(self.text(), text.replace('fragen = "gpt-oss:20b"\n', ""))
                model_choice.write_model("fragen", "b", self.path)
                self.assertEqual(self.text(), text.replace('fragen = "gpt-oss:20b"\n', "").replace("[models]\n", '[models]\nfragen = "b"\n'))

    def test_windows_line_endings_stay(self) -> None:
        self.path.write_bytes(b'[models]\r\ndefault = "a"\r\n')
        model_choice.write_model("fragen", "b", self.path)
        self.assertEqual(self.path.read_bytes(), b'[models]\r\ndefault = "a"\r\nfragen = "b"\r\n')

    def test_unsafe_profiles_stay_as_they_are(self) -> None:
        cases = {
            "dotted": 'models.default = "a"\n[person]\nname = "x"\n',  # [models] waere doppelt
            "multiline": '[models]\nfragen = """a\nb"""\n',
            "inline": 'models = { default = "a" }\n',
        }
        for name, text in cases.items():
            with self.subTest(name):
                self.path.write_text(text, encoding="utf-8")
                with self.assertRaises(ChoiceError) as caught:
                    model_choice.write_model("fragen", "gpt-oss:20b", self.path)
                self.assertIn('Bitte von Hand: unter [models] fragen = "gpt-oss:20b"', str(caught.exception))
                self.assertEqual(self.text(), text)

    def test_broken_profile_is_a_profile_error(self) -> None:
        self.path.write_text("[models\n", encoding="utf-8")
        with self.assertRaises(ProfileError):
            model_choice.write_model("fragen", "gpt-oss:20b", self.path)
        self.assertEqual(self.text(), "[models\n")

    def test_symlink_writes_the_target(self) -> None:
        link = self.folder / "link.toml"
        link.symlink_to(self.path)
        model_choice.write_model("status", "gpt-oss:20b", link)
        self.assertTrue(link.is_symlink())
        self.assertIn('status = "gpt-oss:20b"', self.text())

    def test_an_unreadable_profile_is_a_profile_error(self) -> None:
        self.path.write_bytes(PROFILE_TEXT.encode("utf-8") + "# Kunde Müller\n".encode("latin-1"))
        for call in (lambda: model_choice.read_models(self.path), lambda: model_choice.write_model("status", "x:1", self.path)):
            with self.assertRaises(ProfileError) as caught:
                call()
            self.assertIn("nicht in UTF-8 gespeichert", str(caught.exception))
        folder = self.folder / "ordner.toml"
        folder.mkdir()
        self.assertEqual(model_choice.read_models(folder), {})  # kein Profil: nichts

    def test_read_models(self) -> None:
        self.assertEqual(model_choice.read_models(self.path), {"default": "gpt-oss:20b-ctx16k", "fragen": "qwen-turbo:iq3-m-ctx16k"})
        self.assertEqual(model_choice.read_models(self.folder / "fehlt.toml"), {})
        self.path.write_text("[models\n", encoding="utf-8")
        with self.assertRaises(ProfileError):
            model_choice.read_models(self.path)

    def test_several_changes_in_one_write(self) -> None:
        models = model_choice.write_models({"default": "gemma4:26b", "fragen": "", "status": ""}, self.path)
        self.assertEqual(models, {"default": "gemma4:26b"})
        self.assertEqual(self.text(), PROFILE_TEXT.replace('"gpt-oss:20b-ctx16k"', '"gemma4:26b"').replace('fragen = "qwen-turbo:iq3-m-ctx16k"\n', ""))

    def test_short_path(self) -> None:
        self.assertEqual(model_choice.short_path(Path.home() / ".config" / "x.toml"), os.path.join("~", ".config", "x.toml"))
        self.assertEqual(model_choice.short_path(Path("/etc/x.toml")), "/etc/x.toml")


if __name__ == "__main__":
    unittest.main()
