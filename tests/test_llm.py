"""Tests fuer die Modellschicht: Aufloesung der Eintraege unter [models]."""

import unittest

from pydantic_ai import models
from pydantic_ai.providers import infer_provider_class

from local_agents import llm
from local_agents.profile import ProfileError

models.ALLOW_MODEL_REQUESTS = False

HERE = "http://127.0.0.1:11434/v1"
ELSEWHERE = "http://gpu-server.example:11434/v1"


class TestChoose(unittest.TestCase):
    def test_resolution_table(self) -> None:
        table = {
            "gpt-oss:20b": (llm.LOCAL, "gpt-oss:20b", False),
            "deepseek-r1:14b": (llm.LOCAL, "deepseek-r1:14b", False),
            "qwen3.5:9b-q8_0": (llm.LOCAL, "qwen3.5:9b-q8_0", False),
            "bge-m3": (llm.LOCAL, "bge-m3", False),
            "hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF:Q4_K_M": (
                llm.LOCAL, "hf.co/bartowski/Llama-3.2-1B-Instruct-GGUF:Q4_K_M", False,
            ),
            "ollama:mistral:7b": (llm.LOCAL, "mistral:7b", False),
            "ollama:gpt-oss:20b": (llm.LOCAL, "gpt-oss:20b", False),
            "openai:gpt-5-mini": ("openai", "gpt-5-mini", True),
            "gpt-oss:120b-cloud": ("ollama-cloud", "gpt-oss:120b-cloud", True),
            # Eine abgeleitete Variante bleibt Ollama Cloud, auch wenn der Name nicht auf -cloud endet.
            "gpt-oss:120b-cloud-ctx16k": ("ollama-cloud", "gpt-oss:120b-cloud-ctx16k", True),
            "ollama:gpt-oss:120b-cloud": ("ollama-cloud", "gpt-oss:120b-cloud", True),
        }
        for spec, expected in table.items():
            choice = llm.choose(spec, HERE)
            self.assertEqual((choice.account, choice.name, choice.remote), expected, spec)
            self.assertEqual(choice.spec, spec)

    def test_empty_means_the_default_model(self) -> None:
        choice = llm.choose("", HERE)
        self.assertEqual((choice.account, choice.name, choice.remote), (llm.LOCAL, llm.defaults.MODEL_NAME, False))
        self.assertEqual(choice.spec, "")

    def test_loopback_hosts_are_local(self) -> None:
        for url in ("http://127.0.0.1:11434/v1", "http://localhost:11434/v1", "http://[::1]:11434/v1", "http://127.0.0.2/v1"):
            self.assertFalse(llm.choose("gpt-oss:20b", url).remote, url)

    def test_other_host_is_remote_ollama(self) -> None:
        for spec in ("gpt-oss:20b", "ollama:mistral:7b", "gpt-oss:120b-cloud"):
            choice = llm.choose(spec, ELSEWHERE)
            self.assertEqual((choice.account, choice.remote, choice.where), ("ollama-fern", True, "gpu-server.example"))
        self.assertTrue(llm.choose("gpt-oss:20b", "http://0.0.0.0:11434/v1").remote)  # im Zweifel ausserhalb

    def test_provider_prefixes_ignore_the_ollama_host(self) -> None:
        self.assertEqual(llm.choose("openai:gpt-5-mini", ELSEWHERE).account, "openai")

    def test_ambiguous_and_unknown_prefixes_are_refused(self) -> None:
        for spec in ("mistral:7b", "cerebras:gpt-oss-120b", "anthropic:claude-sonnet-4-5", "gateway/openai:gpt-5"):
            with self.assertRaises(llm.LlmSetupError, msg=spec) as caught:
                llm.choose(spec, HERE)
            self.assertIn(f"„ollama:{spec}“", str(caught.exception))
        self.assertIn("„ollama:mistral:7b“", str(self.refusal("mistral:7b")))

    def test_planned_routes_are_not_built_yet(self) -> None:
        for spec in ("claude-abo:sonnet", "chatgpt-abo:gpt-5"):
            self.assertIn("späteren Stufe", str(self.refusal(spec)))

    def test_missing_name_after_prefix(self) -> None:
        for spec in ("openai:", "ollama:"):
            self.assertIn("fehlt der Modellname", str(self.refusal(spec)))

    def test_errors_are_profile_errors(self) -> None:
        # Vorhandene "except ProfileError" in den Einstiegen fangen sie damit schon ab.
        self.assertTrue(issubclass(llm.LlmError, ProfileError))
        self.assertTrue(issubclass(llm.CloudNotAllowed, llm.LlmError))

    def test_is_remote_fails_closed(self) -> None:
        self.assertFalse(llm.is_remote("gpt-oss:20b", HERE))
        self.assertTrue(llm.is_remote("gpt-oss:20b", ELSEWHERE))
        self.assertTrue(llm.is_remote("mistral:7b", HERE))

    def refusal(self, spec: str) -> llm.LlmError:
        with self.assertRaises(llm.LlmError) as caught:
            llm.choose(spec, HERE)
        return caught.exception


class TestRegistry(unittest.TestCase):
    def test_foreign_prefixes_match_pydantic_ai(self) -> None:
        for prefix in sorted(llm.FOREIGN_PREFIXES):
            try:
                infer_provider_class(prefix)
            except ImportError:
                pass  # bekannt, nur das Paket fehlt
            except ValueError:
                self.fail(f"{prefix} kennt Pydantic AI nicht (mehr)")

    def test_every_account_has_a_sourced_note(self) -> None:
        for account in llm.ACCOUNTS.values():
            self.assertTrue(account.note.text and account.note.source and account.note.date, account.id)
            self.assertNotIn(account.id, (llm.LOCAL,))

    def test_registered_prefixes_are_not_planned_or_ollama(self) -> None:
        for prefix in llm.PREFIXES:
            self.assertNotIn(prefix, llm.PLANNED)
            self.assertNotEqual(prefix, "ollama")


if __name__ == "__main__":
    unittest.main()
