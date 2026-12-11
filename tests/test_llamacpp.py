"""Tests fuer den eigenen llama-server (llama.cpp) als zweiten lokalen Weg: Eintrag, Modellbau, Fehlertexte, Auswahl."""

import asyncio
import unittest
from unittest import mock

from pydantic_ai.exceptions import ModelConnectionError
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from local_agents import context_window, errors, llamacpp, llm, model_choice, search
from local_agents.model_choice import Installed
from local_agents.profile import Profile

URL = "http://127.0.0.1:9931/v1"
QWEN = "unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS"
MODELS = {"data": [{"id": QWEN, "meta": {"size": 20_000_000_000, "n_params": 35_000_000_000}}]}
PROPS = {"default_generation_settings": {"n_ctx": 32768}}


def server(**paths):
    """Ein llama-server, der nur die genannten Pfade kennt."""

    def call(path: str) -> dict:
        if path not in paths:
            raise llamacpp.LlamaCppError(f"llama-server ist nicht erreichbar: {path}")
        return paths[path]

    return call


class TestServerReading(unittest.TestCase):
    def test_root_drops_the_v1_path(self) -> None:
        self.assertEqual(llamacpp.root("http://127.0.0.1:9931/v1/"), "http://127.0.0.1:9931")
        self.assertEqual(llamacpp.root("http://127.0.0.1:9931"), "http://127.0.0.1:9931")

    def test_models_with_size_parameters_and_context(self) -> None:
        found = llamacpp.models(server(**{"/v1/models": MODELS, "/props": PROPS}))
        self.assertEqual(found, [llamacpp.LlamaModel(QWEN, 20_000_000_000, 35_000_000_000, 32768)])

    def test_server_off_means_no_models_and_no_error(self) -> None:
        self.assertEqual(llamacpp.models(server()), [])
        self.assertIsNone(llamacpp.context_tokens(server()))

    def test_missing_props_leaves_the_context_open(self) -> None:
        found = llamacpp.models(server(**{"/v1/models": MODELS}))
        self.assertEqual([model.context for model in found], [None])

    def test_odd_entries_are_skipped(self) -> None:
        odd = {"data": [None, {"id": ""}, {"id": 5}, {"id": "ok", "meta": "x"}]}
        self.assertEqual([model.id for model in llamacpp.models(server(**{"/v1/models": odd}))], ["ok"])

    def test_unreachable_port_raises_the_own_error(self) -> None:
        with self.assertRaises(llamacpp.LlamaCppError):
            llamacpp.api("/props", "http://127.0.0.1:9")  # Port 9 (discard): nichts lauscht


class TestEntry(unittest.TestCase):
    def test_prefix_keeps_the_colon_in_the_name(self) -> None:
        choice = llm.choose(f"llamacpp:{QWEN}", llamacpp_url=URL)
        self.assertEqual((choice.name, choice.remote, choice.account, choice.server), (QWEN, False, llm.LOCAL, "llamacpp"))
        self.assertEqual(choice.label, "llama.cpp (lokal)")

    def test_ollama_entries_stay_ollama(self) -> None:
        self.assertEqual(llm.choose("gpt-oss:20b").server, "ollama")
        self.assertEqual(llm.choose("ollama:mistral:7b").label, "Ollama (lokal)")

    def test_a_server_on_another_machine_is_an_error_not_a_way_out(self) -> None:
        with self.assertRaises(llm.LlmSetupError) as caught:
            llm.choose("llamacpp:x", llamacpp_url="http://10.1.2.3:9931/v1")
        self.assertIn("10.1.2.3", str(caught.exception))
        self.assertFalse(llm.is_remote("gpt-oss:20b"))
        with mock.patch.object(llm.defaults, "LLAMACPP_BASE_URL", "http://10.1.2.3:9931/v1"):
            self.assertTrue(llm.is_remote("llamacpp:x"))  # unklar gilt als ausserhalb

    def test_empty_name_is_refused(self) -> None:
        with self.assertRaises(llm.LlmSetupError):
            llm.choose("llamacpp:")

    def test_no_account_and_the_notice_fingerprint_stays(self) -> None:
        self.assertNotIn("llamacpp", llm.ACCOUNTS)
        self.assertNotIn("llamacpp", llm.PREFIXES)
        self.assertEqual(llm.fingerprint(), llm.NOTICE_FINGERPRINT)  # sonst verfielen alle Freigaben


class TestModel(unittest.TestCase):
    def build(self, entry: str):
        notices: list[str] = []
        with mock.patch.dict("os.environ", {llm.ONLY_LOCAL_ENV: "1"}):  # auch im reinen Lokalbetrieb
            model = llm.model_for(Profile(models={"status": entry}), "status", notice=notices.append)
        self.assertEqual(notices, [])
        return model

    def test_model_talks_to_the_server_without_hull_of_consent(self) -> None:
        model = self.build(f"llamacpp:{QWEN}")
        self.assertIsInstance(model, llm.LocalServerModel)
        inner = model.wrapped
        self.assertIs(type(inner), OpenAIChatModel)
        self.assertEqual(inner.model_name, QWEN)
        self.assertIsInstance(inner._provider, OpenAIProvider)
        self.assertEqual(str(inner.client.base_url).rstrip("/"), llm.defaults.LLAMACPP_BASE_URL.rstrip("/"))

    def test_errors_are_marked_with_the_server(self) -> None:
        def down(messages, info):
            raise ModelConnectionError(QWEN, "Connection error.")

        model = llm.LocalServerModel(FunctionModel(down))
        message = [ModelRequest(parts=[UserPromptPart("hi")])]
        with self.assertRaises(ModelConnectionError) as caught:
            asyncio.run(model.request(message, None, ModelRequestParameters()))
        self.assertEqual(getattr(caught.exception, errors.ACCOUNT_ATTR), errors.LLAMACPP_ACCOUNT)
        text = errors.explain(caught.exception)
        self.assertIn("llama-server läuft nicht", text)
        self.assertIn("LLAMACPP_BASE_URL", text)
        self.assertNotIn("Ollama läuft nicht", text)

    def test_context_comes_from_props(self) -> None:
        profile = Profile(models={"status": f"llamacpp:{QWEN}"})
        with mock.patch.object(llamacpp, "api", server(**{"/props": PROPS})):
            self.assertEqual(llm.context_tokens(profile, "status"), 32768)
        with mock.patch.object(llamacpp, "api", server()):
            self.assertIsNone(llm.context_tokens(profile, "status"))


class TestChoice(unittest.TestCase):
    def setUp(self) -> None:
        self.ollama = [Installed("gpt-oss:20b", capabilities=("completion", "tools"))]
        self.served = [llamacpp.LlamaModel(QWEN, 20_000_000_000, 35_000_000_000, 32768)]

    def available(self, **kwargs) -> list[Installed]:
        def tags(path, payload):
            if kwargs.get("ollama_down"):
                raise model_choice.OllamaError("aus")
            return {"models": [{"name": "gpt-oss:20b", "details": {}}]}

        return model_choice.available_models(tags, "http://127.0.0.1:11434", lambda: kwargs.get("served", self.served))

    def test_server_models_are_listed_with_their_profile_name(self) -> None:
        found = self.available()
        self.assertEqual([model.name for model in found], ["gpt-oss:20b", f"llamacpp:{QWEN}"])
        served = found[1]
        self.assertEqual(served.server, "llamacpp")
        self.assertTrue(served.local and served.usable and served.tools)
        self.assertEqual(served.detail, "35.0B · 20,0 GB · Kontext 32K")

    def test_ollama_down_still_lists_the_server_and_back(self) -> None:
        self.assertEqual([m.server for m in self.available(ollama_down=True)], ["llamacpp"])
        self.assertEqual([m.name for m in self.available(served=[])], ["gpt-oss:20b"])
        with self.assertRaises(model_choice.OllamaError):
            self.available(ollama_down=True, served=[])

    def test_entry_and_name_round_trip(self) -> None:
        found = model_choice.llamacpp_installed(self.served)
        name = found[0].name
        self.assertEqual(model_choice.spec_for(name), name)
        self.assertIs(model_choice.find_installed(name, found), found[0])
        row = model_choice.Assignment("status", name, name, "eigener Eintrag")
        self.assertEqual(row.name, QWEN)
        self.assertIs(row.installed(found), found[0])
        self.assertIsNone(model_choice.Assignment("status", "", "gpt-oss:20b", "Standard").installed(found))

    def test_the_bare_server_id_finds_the_server_model(self) -> None:
        found = model_choice.llamacpp_installed(self.served)
        self.assertIs(model_choice.find_installed(QWEN, found), found[0])
        self.assertIsNone(model_choice.find_installed("llamacpp:anderes", found))

    def test_ollama_entries_still_match_by_ollama_rules(self) -> None:
        row = model_choice.Assignment("status", "", "gpt-oss:20b", "Standard")
        self.assertIs(row.installed(self.ollama), self.ollama[0])

    def test_a_server_model_has_no_context_variant_and_no_embeddings(self) -> None:
        self.assertIsNone(context_window.local_name(f"llamacpp:{QWEN}"))
        self.assertEqual(context_window.local_name("gpt-oss:20b"), "gpt-oss:20b")
        with self.assertRaises(search.EmbeddingError):
            search.local_embedder(f"llamacpp:{QWEN}")


if __name__ == "__main__":
    unittest.main()
