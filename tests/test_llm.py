"""Tests fuer die Modellschicht: Aufloesung, Freigabe, Huelle, Hinweis und Protokoll.

Freigabe und Protokoll liegen in temporaeren Ordnern; kein Test fragt ein echtes
Modell oder den echten Schluesselbund.
"""

import json
import os
import re
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

from pydantic_ai import Agent, models
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers import infer_provider_class
from pydantic_ai.providers.ollama import OllamaProvider

from local_agents import (
    asana_actions,
    asana_describe,
    asana_tasks,
    ask,
    feedback,
    llm,
    meeting_agent,
    message_agent,
    planner_agent,
    scrum_master,
    search,
    status_agent,
    stories,
)
from local_agents.agent import MODEL_SETTINGS
from local_agents.profile import Profile, ProfileError

models.ALLOW_MODEL_REQUESTS = False

HERE = "http://127.0.0.1:11434/v1"
ELSEWHERE = "http://gpu-server.example:11434/v1"
PACKAGE = Path(llm.__file__).resolve().parent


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
            "claude-abo:sonnet": ("claude-abo", "sonnet", True),
            "claude-abo:claude-opus-4-8": ("claude-abo", "claude-opus-4-8", True),
            "chatgpt-abo:gpt-6.1-sol": ("chatgpt-abo", "gpt-6.1-sol", True),
            "gpt-oss:120b-cloud": ("ollama-cloud", "gpt-oss:120b-cloud", True),
            # Eine abgeleitete Variante bleibt Ollama Cloud, auch wenn der Name nicht auf -cloud endet.
            "gpt-oss:120b-cloud-ctx16k": ("ollama-cloud", "gpt-oss:120b-cloud-ctx16k", True),
            "ollama:gpt-oss:120b-cloud": ("ollama-cloud", "gpt-oss:120b-cloud", True),
            # Ollama listet Cloud-Modelle auch mit dem Tag "cloud".
            "glm-4.6:cloud": ("ollama-cloud", "glm-4.6:cloud", True),
            "glm-4.6:cloud-ctx16k": ("ollama-cloud", "glm-4.6:cloud-ctx16k", True),
            "ollama:kimi-k2-thinking:cloud": ("ollama-cloud", "kimi-k2-thinking:cloud", True),
            "wordcloud:7b": (llm.LOCAL, "wordcloud:7b", False),
            # Ollama achtet nicht auf Gross- und Kleinschreibung: auch das ist Ollama Cloud.
            "GPT-OSS:120B-CLOUD": ("ollama-cloud", "GPT-OSS:120B-CLOUD", True),
            "Glm-4.6:Cloud": ("ollama-cloud", "Glm-4.6:Cloud", True),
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
        with mock.patch.dict(llm.PLANNED, {"kuenftig-abo": "ein künftiges Abo"}):
            self.assertIn("späteren Stufe", str(self.refusal("kuenftig-abo:modell")))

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


WHERE = {"openai": "OpenAI", "ollama-cloud": "Ollama Cloud", "ollama-fern": "gpu-server.example",
         "claude-abo": "Claude-Abo", "chatgpt-abo": "ChatGPT-Abo"}


def consent(account: str, agents: list[str], **extra) -> dict:
    """Eine gueltige Freigabe, wie ``einrichten`` sie schreibt."""
    entry = {"agenten": agents, "datum": "2026-11-28T10:00:00", "hintergrund": False, "wo": WHERE[account], **extra}
    return {"fassung": llm.NOTICE_VERSION, "fingerabdruck": llm.fingerprint(), "konten": {account: entry}}


class LlmCase(unittest.TestCase):
    """Freigabe und Protokoll in einem temporaeren Ordner, Hinweise gesammelt statt auf stderr."""

    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.consent_file = self.folder / llm.CONSENT_NAME
        self.protocol = self.folder / llm.PROTOCOL_NAME
        self.notices: list[str] = []
        llm._NOTICED.clear()
        self.addCleanup(llm._NOTICED.clear)
        self.enterContext(mock.patch.dict(os.environ, {llm.ONLY_LOCAL_ENV: ""}))
        self.enterContext(mock.patch.object(llm.defaults, "OLLAMA_BASE_URL", HERE))

    def grant(self, account: str, agents: list[str], **extra) -> None:
        self.consent_file.write_text(json.dumps(consent(account, agents, **extra)), encoding="utf-8")

    def build(self, profile: Profile, agent: str, key: str = "sk-test", **options):
        return llm.model_for(
            profile,
            agent,
            notice=self.notices.append,
            consent_file=self.consent_file,
            protocol=self.protocol,
            secret=lambda env, service: key,
            **options,
        )

    def refused(self, profile: Profile, agent: str, **options) -> str:
        with self.assertRaises(llm.LlmError) as caught:
            self.build(profile, agent, **options)
        return str(caught.exception)


class TestLocalUnchanged(LlmCase):
    def test_local_model_is_the_plain_ollama_model(self) -> None:
        for models_entry, expected in (({}, llm.defaults.MODEL_NAME), ({"status": "qwen3.5:9b-q8_0"}, "qwen3.5:9b-q8_0"),
                                       ({"status": "ollama:mistral:7b"}, "mistral:7b")):
            model = self.build(Profile(models=models_entry), "status")
            self.assertIs(type(model), OpenAIChatModel)
            self.assertEqual(model.model_name, expected)
            self.assertIsInstance(model._provider, OllamaProvider)
            self.assertEqual(str(model.client.base_url).rstrip("/"), HERE.rstrip("/"))
        self.assertEqual(self.notices, [])
        self.assertFalse(self.protocol.exists())

    def test_local_needs_no_consent_even_with_the_switch(self) -> None:
        with mock.patch.dict(os.environ, {llm.ONLY_LOCAL_ENV: "1"}):
            self.assertIs(type(self.build(Profile(), "fragen")), OpenAIChatModel)


class TestConsent(LlmCase):
    CLOUD = Profile(models={"status": "gpt-oss:120b-cloud"})

    def test_without_consent_nothing_is_built(self) -> None:
        text = self.refused(self.CLOUD, "status")
        self.assertIn("status soll über Ollama Cloud laufen (gpt-oss:120b-cloud), das ist nicht freigegeben.", text)
        self.assertIn("python -m local_agents.llm einrichten", text)
        self.assertEqual(self.notices, [])

    def test_consent_counts_per_account_and_agent(self) -> None:
        self.grant("ollama-cloud", ["fragen"])
        self.assertIn("nicht freigegeben", self.refused(self.CLOUD, "status"))
        self.grant("openai", ["status"])
        self.assertIn("nicht freigegeben", self.refused(self.CLOUD, "status"))
        self.grant("ollama-cloud", ["status"])
        self.assertTrue(llm.is_cloud(self.build(self.CLOUD, "status")))

    def test_old_version_or_changed_texts_need_a_new_consent(self) -> None:
        data = consent("ollama-cloud", ["status"])
        self.consent_file.write_text(json.dumps({**data, "fassung": llm.NOTICE_VERSION - 1}), encoding="utf-8")
        self.assertIn("neu fällig", self.refused(self.CLOUD, "status"))
        self.grant("ollama-cloud", ["status"])
        self.assertEqual(llm.consent_problem(llm.load_consent(self.consent_file), "ollama-cloud", "status"), "")
        changed = llm.DataClass("Termine", "Ein geänderter Satz.")
        with mock.patch.dict(llm.CLASSES, {"termine": changed}):
            self.assertIn("neu fällig", self.refused(self.CLOUD, "status"))

    def test_broken_file_is_no_consent(self) -> None:
        self.consent_file.write_text("{kaputt", encoding="utf-8")
        self.assertIn("nicht lesbar", self.refused(self.CLOUD, "status"))
        data = consent("ollama-cloud", [])
        data["konten"]["ollama-cloud"]["agenten"] = "status, fragen"  # Text statt Liste
        self.consent_file.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("nicht freigegeben", self.refused(self.CLOUD, "status"))
        data["konten"] = ["ollama-cloud"]
        self.consent_file.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("nicht freigegeben", self.refused(self.CLOUD, "status"))

    def test_unattended_needs_consent_for_the_background(self) -> None:
        self.grant("ollama-cloud", ["status"])
        self.assertIn("ohne dich am Rechner", self.refused(self.CLOUD, "status", unattended=True))
        self.grant("ollama-cloud", ["status"], hintergrund=True)
        self.assertTrue(llm.is_cloud(self.build(self.CLOUD, "status", unattended=True)))

    def test_hard_switch_refuses_everything_outside(self) -> None:
        self.grant("ollama-cloud", ["status"])
        with mock.patch.dict(os.environ, {llm.ONLY_LOCAL_ENV: "1"}):
            self.assertIn("LOCAL_AGENTS_NUR_LOKAL=1", self.refused(self.CLOUD, "status"))
            self.assertIn("LOCAL_AGENTS_NUR_LOKAL=1", self.refused(self.CLOUD, "status", measuring=True))

    def test_remote_ollama_host_needs_consent(self) -> None:
        with mock.patch.object(llm.defaults, "OLLAMA_BASE_URL", ELSEWHERE):
            self.assertIn("Ollama auf einem anderen Rechner", self.refused(Profile(), "status"))
            self.grant("ollama-fern", ["status"])
            model = self.build(Profile(), "status")
        self.assertTrue(llm.is_cloud(model))
        self.assertEqual(str(model.wrapped.client.base_url).rstrip("/"), ELSEWHERE)
        # Die Freigabe gilt fuer diesen einen Rechner, nicht fuer jeden fremden.
        with mock.patch.object(llm.defaults, "OLLAMA_BASE_URL", "http://anderer-server.example:11434/v1"):
            self.assertIn("nur für gpu-server.example", self.refused(Profile(), "status"))

    def test_measuring_needs_the_key_but_no_consent(self) -> None:
        profile = Profile(models={"status": "openai:gpt-5-mini"})
        self.assertIn("nicht freigegeben", self.refused(profile, "status"))
        text = self.refused(profile, "status", measuring=True, key="")
        self.assertIn("python -m local_agents.llm schluessel openai", text)
        self.assertIn("OPENAI_API_KEY", text)
        self.assertTrue(llm.is_cloud(self.build(profile, "status", measuring=True)))

    def test_feedback_has_its_own_consent(self) -> None:
        profile = Profile(models={"planner": "gpt-oss:120b-cloud"})
        self.grant("ollama-cloud", ["planner"])
        self.assertTrue(llm.is_cloud(self.build(profile, "planner")))
        self.assertIn("rueckmeldung soll über Ollama Cloud", self.refused(profile, "rueckmeldung"))

    def test_check_tests_without_building(self) -> None:
        profile = Profile(models={"planner": "gpt-oss:120b-cloud", "status": "openai:gpt-5-mini"})
        self.grant("ollama-cloud", ["planner"])

        def check(*agents: str, key: str = "sk-test") -> None:
            llm.check(profile, *agents, consent_file=self.consent_file, secret=lambda env, service: key)

        check("planner", "kalender")  # kalender ist lokal
        with self.assertRaises(llm.CloudNotAllowed) as caught:
            check("planner", "rueckmeldung")
        self.assertIn("rueckmeldung soll über Ollama Cloud", str(caught.exception))
        self.consent_file.write_text(json.dumps(consent("openai", ["status"])), encoding="utf-8")
        with self.assertRaises(llm.LlmSetupError):
            check("status", key="")
        self.assertEqual((self.notices, self.protocol.exists()), ([], False))


class TestRecheck(LlmCase):
    """Die Huelle prueft die Freigabe vor jeder Anfrage: Ein Widerruf erreicht auch laufende Dienste."""

    CLOUD = Profile(models={"scrum_master": "gpt-oss:120b-cloud"})

    def built(self, seen: list, **options) -> llm.CloudModel:
        model = self.build(self.CLOUD, "scrum_master", **options)
        model.wrapped = FunctionModel(lambda messages, info: seen.append(1) or ModelResponse(parts=[TextPart("ok")]))
        return model

    def ask(self, model) -> str:
        return Agent(instructions="Auftrag").run_sync("Frage", model=model).output

    def test_revoking_stops_a_model_that_is_already_built(self) -> None:
        self.grant("ollama-cloud", ["scrum_master"])
        seen: list = []
        model = self.built(seen)
        self.assertEqual(self.ask(model), "ok")
        llm.revoke("ollama-cloud", self.consent_file)
        with self.assertRaises(llm.CloudNotAllowed) as caught:
            self.ask(model)
        self.assertIn("scrum_master soll über Ollama Cloud laufen", str(caught.exception))
        self.assertEqual(len(seen), 1)  # die zweite Anfrage ging nicht hinaus
        self.assertEqual(len(llm.read_protocol(self.protocol)), 1)

    def test_new_notice_texts_and_the_switch_reach_it_too(self) -> None:
        self.grant("ollama-cloud", ["scrum_master"])
        seen: list = []
        model = self.built(seen)
        with mock.patch.dict(llm.CLASSES, {"stories": llm.DataClass("Stories", "Ein geänderter Satz.")}):
            with self.assertRaises(llm.CloudNotAllowed):
                self.ask(model)
        with mock.patch.dict(os.environ, {llm.ONLY_LOCAL_ENV: "1"}):
            with self.assertRaises(llm.CloudNotAllowed):
                self.ask(model)
        self.assertEqual(seen, [])

    def test_measuring_checks_only_the_switch(self) -> None:
        seen: list = []
        model = self.built(seen, measuring=True)
        self.assertEqual(self.ask(model), "ok")
        with mock.patch.dict(os.environ, {llm.ONLY_LOCAL_ENV: "1"}):
            with self.assertRaises(llm.CloudNotAllowed):
                self.ask(model)
        self.assertEqual(len(seen), 1)


class TestCloudModel(LlmCase):
    def test_key_goes_explicitly_to_the_provider_and_into_no_text(self) -> None:
        self.grant("openai", ["fragen"])
        environment = {"OPENAI_API_KEY": "sk-aus-der-umgebung", "OPENAI_BASE_URL": "http://anderswo.example/v1"}
        with mock.patch.dict(os.environ, environment):
            model = self.build(Profile(models={"fragen": "openai:gpt-5-mini"}), "fragen", key="sk-GEHEIM-4711")
        self.assertEqual(model.wrapped.client.api_key, "sk-GEHEIM-4711")
        self.assertEqual(str(model.wrapped.client.base_url).rstrip("/"), llm.OPENAI_URL)
        for text in (repr(model), str(model), repr(model.wrapped), "\n".join(self.notices)):
            self.assertNotIn("GEHEIM", text)

    def test_notice_once_per_process_and_account(self) -> None:
        self.grant("ollama-cloud", ["status", "fragen"])
        profile = Profile(models={"default": "gpt-oss:120b-cloud"})
        self.build(profile, "status")
        self.build(profile, "fragen")
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(
            self.notices[0],
            "Hinweis: status läuft über Ollama Cloud (gpt-oss:120b-cloud); deine Eingaben, Termine, Namen Dritter, "
            "Kundennamen, Arbeitsstand verlassen den Rechner. Übersicht: python -m local_agents.llm",
        )
        self.grant("openai", ["status"])
        self.build(Profile(models={"status": "openai:gpt-5-mini"}), "status")
        self.assertEqual(len(self.notices), 2)

    def wrapped(self, seen: list, neutral: bool = True) -> llm.CloudModel:
        def respond(messages, info) -> ModelResponse:
            return ModelResponse(parts=[TextPart("Antwort ANTWORT-0815")])

        class Recording(FunctionModel):
            async def request(self, messages, model_settings, parameters):
                seen.append(model_settings)
                return await super().request(messages, model_settings, parameters)

        return llm.CloudModel(
            Recording(respond, model_name="beispiel"), agent="fragen", account="openai",
            log_path=self.protocol, neutral_effort=neutral,
        )

    def run_agent(self, model) -> str:
        agent = Agent(instructions="Auftrag mit AUFTRAG-GEHEIM", model_settings=MODEL_SETTINGS)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # FunctionModel kennt "thinking" nicht
            return agent.run_sync("Frage mit KUNDE-ACME", model=model).output

    def test_effort_becomes_thinking_for_providers(self) -> None:
        seen: list = []
        self.assertEqual(self.run_agent(self.wrapped(seen)), "Antwort ANTWORT-0815")
        self.assertNotIn("openai_reasoning_effort", seen[0])
        self.assertEqual(seen[0]["thinking"], "low")
        self.assertEqual(seen[0]["max_tokens"], MODEL_SETTINGS["max_tokens"])

    def test_ollama_routes_keep_the_effort(self) -> None:
        seen: list = []
        self.run_agent(self.wrapped(seen, neutral=False))
        self.assertEqual(seen[0]["openai_reasoning_effort"], "low")
        self.assertNotIn("thinking", seen[0])

    def test_protocol_has_counts_but_no_content(self) -> None:
        self.run_agent(self.wrapped([]))
        text = self.protocol.read_text(encoding="utf-8")
        (line,) = [json.loads(row) for row in text.splitlines()]
        self.assertEqual(set(line), {"zeit", "agent", "konto", "modell", "zeichen", "antwort"})
        self.assertEqual((line["agent"], line["konto"], line["modell"]), ("fragen", "openai", "beispiel"))
        self.assertGreaterEqual(line["zeichen"], len("Auftrag mit AUFTRAG-GEHEIM") + len("Frage mit KUNDE-ACME"))
        self.assertEqual(line["antwort"], len("Antwort ANTWORT-0815"))
        for secret in ("AUFTRAG-GEHEIM", "KUNDE-ACME", "ANTWORT-0815"):
            self.assertNotIn(secret, text)

    def test_unwritable_protocol_sends_nothing(self) -> None:
        seen: list = []
        model = self.wrapped(seen)
        model.log_path = self.folder / "datei" / "cloud.jsonl"
        (self.folder / "datei").write_text("kein Ordner", encoding="utf-8")
        with self.assertRaises(llm.LlmError):
            self.run_agent(model)
        self.assertEqual(seen, [])

    def test_provider_errors_are_marked_with_the_account(self) -> None:
        from pydantic_ai.exceptions import ModelAuthenticationError

        from local_agents import errors

        def respond(messages, info):
            raise ModelAuthenticationError("gpt-5-mini", "invalid key")

        model = llm.CloudModel(FunctionModel(respond), agent="fragen", account="openai", log_path=self.protocol)
        with self.assertRaises(ModelAuthenticationError) as caught:
            self.run_agent(model)
        self.assertIn("schluessel openai", errors.explain(caught.exception))
        (line,) = llm.read_protocol(self.protocol)
        self.assertEqual((line["fehler"], line["antwort"]), ("ModelAuthenticationError", 0))
        self.assertNotIn("invalid key", self.protocol.read_text(encoding="utf-8"))

    def test_only_a_failed_connection_counts_as_not_sent(self) -> None:
        from pydantic_ai.exceptions import ModelConnectionError

        for phase, not_sent in (("pool", True), ("connect", True), ("write", False), ("read", False), (None, False)):
            self.protocol.unlink(missing_ok=True)

            def respond(messages, info):
                raise ModelConnectionError("gpt-5-mini", "Connection error.", phase=phase)

            model = llm.CloudModel(FunctionModel(respond), agent="fragen", account="openai", log_path=self.protocol)
            with self.subTest(phase=phase), self.assertRaises(ModelConnectionError):
                self.run_agent(model)
            (line,) = llm.read_protocol(self.protocol)
            self.assertEqual((line["fehler"], line.get(llm.NOT_SENT, False)), ("ModelConnectionError", not_sent))

    def test_streamed_requests_are_logged_too(self) -> None:
        async def stream(messages, info):
            yield "Antwort "
            yield "im Strom"

        model = llm.CloudModel(FunctionModel(stream_function=stream), agent="fragen", account="openai",
                               log_path=self.protocol)
        agent = Agent(instructions="Auftrag")

        async def run() -> str:
            async with agent.run_stream("Frage", model=model) as result:
                return await result.get_output()

        import asyncio

        self.assertEqual(asyncio.run(run()), "Antwort im Strom")
        (line,) = llm.read_protocol(self.protocol)
        self.assertEqual(line["antwort"], len("Antwort im Strom"))


NOT_SIGNED_IN = "claude ist nicht angemeldet.\nAnmelden mit: claude auth login --claudeai"
NOT_INSTALLED = "die claude-CLI ist nicht installiert oder nicht im PATH.\nInstallieren: https://code.claude.com"


class EmptyVault:
    """Ein leerer Schluesselbund fuer chatgpt_abo.login_problem."""

    def find(self, service: str) -> bytes | None:
        return None


class TestClaudeSubscription(LlmCase):
    """Das Claude-Abo ueber die eigene claude-CLI: Anmeldung statt Schluessel, sonst wie jedes Konto."""

    PROFILE = Profile(models={"fragen": "claude-abo:sonnet"})

    def build_abo(self, problem: str = "", **options):
        asked: list[str] = []

        def login(account) -> str:
            asked.append(account.id)
            return problem

        return llm.model_for(
            self.PROFILE, "fragen", notice=self.notices.append, consent_file=self.consent_file,
            protocol=self.protocol, secret=self.fail, login=login, **options,
        ), asked

    def test_note_says_personal_use_with_sources(self) -> None:
        note = llm.ACCOUNTS["claude-abo"].note
        for words in ("Verbraucher-Abo", "Datenschutz-Einstellung bei claude.ai", "eigenen Gebrauch",
                      "anderen diesen Weg anzubieten, ist nicht erlaubt", "Limits deines Abos"):
            self.assertIn(words, note.text)
        for url in ("https://code.claude.com/docs/en/data-usage", "https://code.claude.com/docs/en/legal-and-compliance",
                    "https://support.claude.com/en/articles/15036540"):
            self.assertIn(url, note.source)

    def test_consent_first_then_the_login(self) -> None:
        with self.assertRaises(llm.CloudNotAllowed) as caught:
            self.build_abo()
        self.assertIn("Anmeldung, falls noch nicht geschehen: claude auth login --claudeai", str(caught.exception))
        self.grant("claude-abo", ["fragen"])
        with self.assertRaises(llm.LlmSetupError) as caught:
            self.build_abo(NOT_SIGNED_IN)
        self.assertEqual(str(caught.exception), "fragen soll über Claude-Abo laufen (sonnet), aber " + NOT_SIGNED_IN)
        with self.assertRaises(llm.LlmSetupError) as caught:
            self.build_abo(NOT_INSTALLED)
        self.assertIn("aber die claude-CLI ist nicht installiert", str(caught.exception))
        self.assertNotIn("claude auth login", str(caught.exception))  # Anmelden hilft da nicht
        model, asked = self.build_abo()
        self.assertEqual(asked, ["claude-abo"])
        self.assertTrue(llm.is_cloud(model))
        self.assertIsInstance(model.wrapped, llm.claude_abo.ClaudeCliModel)
        self.assertEqual(model.wrapped.model_name, "sonnet")
        self.assertEqual(self.notices, [
            "Hinweis: fragen läuft über Claude-Abo (sonnet); deine Eingaben, Stories, Dokumente, Asana-Inhalte, "
            "Asana-Projektnamen, Termine, Kundennamen, Namen Dritter, Arbeitsstand verlassen den Rechner. "
            "Übersicht: python -m local_agents.llm"
        ])

    def test_measuring_needs_the_login_but_no_consent(self) -> None:
        with self.assertRaises(llm.LlmSetupError):
            self.build_abo(NOT_SIGNED_IN, measuring=True)
        self.assertTrue(llm.is_cloud(self.build_abo(measuring=True)[0]))

    def test_check_tests_the_login_too(self) -> None:
        self.grant("claude-abo", ["fragen"])
        llm.check(self.PROFILE, "fragen", consent_file=self.consent_file, login=lambda account: "")
        with self.assertRaises(llm.LlmSetupError):
            llm.check(self.PROFILE, "fragen", consent_file=self.consent_file, login=lambda account: "abgemeldet.")

    def test_a_request_goes_through_the_cli_with_low_effort_and_is_logged(self) -> None:
        self.grant("claude-abo", ["fragen"])
        model, _ = self.build_abo()
        calls: list[dict] = []

        def cli(argv, **kwargs):
            calls.append({"argv": argv, **kwargs})
            data = {"type": "result", "subtype": "success", "is_error": False, "structured_output": {"text": "Antwort"},
                    "usage": {"input_tokens": 5, "output_tokens": 3}, "modelUsage": {"claude-sonnet-5-5": {}}}
            return llm.claude_abo.subprocess.CompletedProcess(argv, 0, json.dumps(data), "")

        model.wrapped._run = cli
        agent = Agent(instructions="Auftrag", model_settings=MODEL_SETTINGS)
        with models.override_allow_model_requests(True):
            self.assertEqual(agent.run_sync("Frage", model=model).output, "Antwort")
        argv = calls[0]["argv"]
        self.assertEqual(argv[argv.index("--effort") + 1], "low")
        (line,) = llm.read_protocol(self.protocol)
        self.assertEqual((line["konto"], line["modell"], line["antwort"]), ("claude-abo", "sonnet", len("Antwort")))
        # Der Kurzname zeigt auf das jeweils aktuelle Modell; welches gerechnet hat, steht daneben.
        self.assertEqual(line[llm.USED], "claude-sonnet-5-5")
        self.assertIn("sonnet → claude-sonnet-5-5", llm.protocol_lines([line])[0])

    def test_overview_and_setup_check_the_login_once(self) -> None:
        profile = Profile(models={"fragen": "claude-abo:sonnet", "status": "claude-abo:sonnet"})
        asked: list[str] = []

        def login(account) -> str:
            asked.append(account.id)
            return NOT_SIGNED_IN

        rows = {row.agent: row for row in llm.overview(profile, consent_file=self.consent_file, base_url=HERE,
                                                         login=login)}
        self.assertEqual(asked, ["claude-abo"])
        self.assertEqual((rows["fragen"].login, rows["fragen"].key), (NOT_SIGNED_IN, None))
        self.assertIsNone(rows["kalender"].login)
        self.assertIn("außerhalb: Claude-Abo · Anmeldung: fehlt (claude ist nicht angemeldet. Anmelden mit: "
                      "claude auth login --claudeai) · nicht freigegeben",
                      "\n".join(llm.overview_lines(list(rows.values()), [])))
        printed: list[str] = []
        code = llm.setup(profile, lambda prompt: self.fail("fragt nicht"), printed.append,
                         consent_file=self.consent_file, base_url=HERE, login=login)
        self.assertEqual(code, 1)
        self.assertEqual(printed[-1], "Die Anmeldung bei Claude-Abo fehlt: " + NOT_SIGNED_IN)
        self.assertFalse(self.consent_file.exists())

    def test_overview_and_setup_name_the_reason_not_only_the_command(self) -> None:
        rows = llm.overview(self.PROFILE, consent_file=self.consent_file, base_url=HERE,
                            login=lambda account: NOT_INSTALLED)
        line = "\n".join(llm.overview_lines(rows, []))
        self.assertIn("Anmeldung: fehlt (die claude-CLI ist nicht installiert oder nicht im PATH. Installieren: "
                      "https://code.claude.com)", line)
        self.assertNotIn("claude auth login", line)
        printed: list[str] = []
        llm.setup(self.PROFILE, lambda prompt: self.fail("fragt nicht"), printed.append,
                  consent_file=self.consent_file, base_url=HERE, login=lambda account: NOT_INSTALLED)
        self.assertEqual(printed[-1], "Die Anmeldung bei Claude-Abo fehlt: " + NOT_INSTALLED)

    def test_setup_shows_the_note_and_grants(self) -> None:
        answers = iter(["", "ja"])
        printed: list[str] = []
        code = llm.setup(self.PROFILE, lambda prompt: next(answers), printed.append, consent_file=self.consent_file,
                         base_url=HERE, login=lambda account: "", now=lambda: llm.datetime(2026, 11, 28, 15, 0, 0))
        self.assertEqual(code, 0)
        text = "\n".join(printed)
        note = llm.ACCOUNTS["claude-abo"].note
        self.assertIn(f"Claude-Abo (Stand {note.date}): {note.text}", text)
        self.assertNotIn("das prüft dieses Programm nicht", text)
        self.assertEqual(llm.load_consent(self.consent_file)["konten"]["claude-abo"]["agenten"], ["fragen"])

    def test_context_window_is_large(self) -> None:
        self.assertEqual(llm.context_tokens(self.PROFILE, "fragen", self.fail), llm.CLAUDE_CONTEXT)
        self.assertEqual(llm.badge(Profile(models={"default": "claude-abo:sonnet"}), base_url=HERE),
                         "sonnet über Claude-Abo")


class TestChatGPTSubscription(LlmCase):
    """Das ChatGPT-Abo (Sign in with ChatGPT): Anmeldung im Schluesselbund statt Schluessel."""

    PROFILE = Profile(models={"asana_aktion": "chatgpt-abo:gpt-6.1-sol"})

    def build_abo(self, problem: str = "", **options):
        return llm.model_for(
            self.PROFILE, "asana_aktion", notice=self.notices.append, consent_file=self.consent_file,
            protocol=self.protocol, secret=self.fail, login=lambda account: problem, **options,
        )

    def test_note_only_documented_facts_with_sources(self) -> None:
        note = llm.ACCOUNTS["chatgpt-abo"].note
        for words in ("Verbraucher-Abo", "Open-Source- und lokal betriebene Apps", "nicht dokumentiert",
                      "Datenkontrollen", "gegen deinen Plan"):
            self.assertIn(words, note.text)
        for url in ("https://developers.openai.com/siwc/token-sharing-open-source",
                    "https://help.openai.com/en/articles/20001542"):
            self.assertIn(url, note.source)

    def test_consent_then_login_then_the_model(self) -> None:
        from pydantic_ai.models.openai import OpenAIResponsesModel
        from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTProvider

        self.assertIn("Anmeldung, falls noch nicht geschehen: python -m local_agents.llm anmelden chatgpt",
                      self.refused(self.PROFILE, "asana_aktion"))
        self.grant("chatgpt-abo", ["asana_aktion"])
        with self.assertRaises(llm.LlmSetupError) as caught:
            self.build_abo(llm.chatgpt_abo.login_problem(EmptyVault()))
        self.assertEqual(str(caught.exception), "asana_aktion soll über ChatGPT-Abo laufen (gpt-6.1-sol), aber "
                         "du bist nicht angemeldet.\nAnmelden mit: python -m local_agents.llm anmelden chatgpt")
        model = self.build_abo()
        self.assertIsInstance(model.wrapped, OpenAIResponsesModel)
        self.assertIsInstance(model.wrapped._provider, OpenAIChatGPTProvider)
        self.assertEqual(model.wrapped.model_name, "gpt-6.1-sol")
        self.assertTrue(model.neutral_effort)

    def test_overview_names_the_sign_in_command(self) -> None:
        rows = llm.overview(self.PROFILE, consent_file=self.consent_file, base_url=HERE,
                            login=lambda account: llm.chatgpt_abo.login_problem(EmptyVault()))
        self.assertIn("außerhalb: ChatGPT-Abo · Anmeldung: fehlt (du bist nicht angemeldet. Anmelden mit: "
                      "python -m local_agents.llm anmelden chatgpt) · nicht freigegeben",
                      "\n".join(llm.overview_lines(rows, [])))
        rows = llm.overview(self.PROFILE, consent_file=self.consent_file, base_url=HERE, login=lambda account: "")
        self.assertIn("außerhalb: ChatGPT-Abo · Anmeldung: ja · nicht freigegeben", "\n".join(llm.overview_lines(rows, [])))

    def test_context_window_from_the_model_profile(self) -> None:
        self.assertGreaterEqual(llm.context_tokens(self.PROFILE, "asana_aktion", self.fail), 16000)

    def test_sign_in_command(self) -> None:
        self.assertIn("claude auth login --claudeai", llm.sign_in("claude"))
        with mock.patch.object(llm.chatgpt_abo, "sign_in", return_value="Angemeldet.") as signing:
            self.assertEqual(llm.sign_in("chatgpt", print), "Angemeldet.")
        signing.assert_called_once_with(print)
        with self.assertRaises(llm.LlmSetupError):
            llm.sign_in("openai")

    def test_sign_in_needs_a_terminal_and_no_profile(self) -> None:
        import io

        err = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO("")), mock.patch("sys.stderr", err), \
                mock.patch.object(llm.chatgpt_abo, "sign_in", side_effect=AssertionError("nicht am Terminal")):
            self.assertEqual(llm.main(["llm", "anmelden", "chatgpt"]), 1)
        self.assertIn("anmelden läuft nur am Terminal", err.getvalue())
        out = io.StringIO()
        terminal = mock.Mock(isatty=lambda: True)
        environment = {"LOCAL_AGENTS_PROFILE": str(self.folder / "fehlt.toml")}
        with mock.patch.dict(os.environ, environment), mock.patch("sys.stdin", terminal), \
                mock.patch("sys.stdout", out), mock.patch.object(llm.chatgpt_abo, "sign_in", return_value="Angemeldet."):
            self.assertEqual(llm.main(["llm", "anmelden", "chatgpt"]), 0)
        self.assertEqual(out.getvalue(), "Angemeldet.\n")


class TestContextTokens(unittest.TestCase):
    def test_local_asks_ollama_remote_reads_the_model_profile(self) -> None:
        def ollama(path: str, payload: dict | None) -> dict:
            return {"parameters": "num_ctx 16384"} if payload == {"model": "gpt-oss:20b-ctx16k"} else {}

        with mock.patch.object(llm.defaults, "OLLAMA_BASE_URL", HERE):
            self.assertEqual(llm.context_tokens(Profile(models={"fragen": "gpt-oss:20b-ctx16k"}), "fragen", ollama), 16384)
            self.assertIsNone(llm.context_tokens(Profile(models={"fragen": "gpt-oss:20b"}), "fragen", ollama))
            self.assertEqual(llm.context_tokens(Profile(models={"fragen": "openai:gpt-5-mini"}), "fragen", self.fail), 400000)
            self.assertIsNone(llm.context_tokens(Profile(models={"fragen": "gpt-oss:120b-cloud"}), "fragen", self.fail))
            self.assertIsNone(llm.context_tokens(Profile(models={"fragen": "mistral:7b"}), "fragen", self.fail))
        with mock.patch.object(llm.defaults, "OLLAMA_BASE_URL", ELSEWHERE):  # einen fremden Ollama nicht fragen
            self.assertIsNone(llm.context_tokens(Profile(), "fragen", self.fail))


class TestTables(unittest.TestCase):
    MODEL_AGENTS = (
        ask.AGENT_NAME, asana_tasks.AGENT_NAME, asana_actions.AGENT_NAME, asana_describe.AGENT_NAME,
        meeting_agent.AGENT_NAME, message_agent.AGENT_NAME, feedback.AGENT_NAME, planner_agent.AGENT_NAME,
        status_agent.AGENT_NAME, scrum_master.AGENT_NAME, stories.AGENT_NAME, "kalender", "asana", "datei",
    )

    def test_every_agent_with_a_model_says_what_leaves(self) -> None:
        self.assertEqual(set(llm.AGENT_CLASSES), set(self.MODEL_AGENTS))
        for agent, data in llm.AGENT_CLASSES.items():
            self.assertTrue(data.classes and data.detail and data.label, agent)
            self.assertLessEqual(set(data.classes), set(llm.CLASSES), agent)

    def test_notice_names_what_the_code_sends(self) -> None:
        # Wer die Frage als Prompt nimmt, nennt "deine Eingaben".
        for agent in ("kalender", "asana", "planner", "status", "fragen", "asana_aufgaben", "asana_aktion", "datei"):
            self.assertIn("eigener_text", llm.AGENT_CLASSES[agent].classes, agent)
        # Einordnungen und uebernommene Nachrichten im Suchindex tragen Termintitel, Organisator,
        # Kundenname und Stresslevel (search.store_passages); fragen schickt sie mit.
        fragen = llm.AGENT_CLASSES["fragen"]
        self.assertLessEqual({"termine", "kundenprofil", "personen"}, set(fragen.classes))
        for words in ("Einordnungen von Terminen", "Kundenname", "Stresslevel"):
            self.assertIn(words, fragen.detail)
        # Der Nachrichten-Agent nennt dem Modell den Absender (message_agent.facts).
        self.assertIn("dein Vorname als Absender", llm.AGENT_CLASSES["nachricht"].detail)

    def test_presets_only_name_known_agents(self) -> None:
        self.assertEqual(set(llm.PRESETS), {"Steuern", "Tag", "Wissen", "Alle"})
        for name, agents in llm.PRESETS.items():
            self.assertLessEqual(set(agents), set(llm.AGENT_CLASSES), name)
        self.assertEqual(set(llm.PRESETS["Alle"]), set(llm.AGENT_CLASSES))

    def test_largest_amounts_match_the_code(self) -> None:
        def german(number: int) -> str:
            return f"{number:,}".replace(",", ".")

        self.assertIn(german(ask.ENTRY_BUDGET), llm.AGENT_CLASSES["fragen"].detail)
        self.assertIn(german(ask.LARGE_BUDGET), llm.AGENT_CLASSES["fragen"].detail)
        self.assertIn(german(asana_describe.SMALL_BUDGET), llm.AGENT_CLASSES["asana_beschreibung"].detail)
        self.assertIn(german(asana_describe.LARGE_BUDGET), llm.AGENT_CLASSES["asana_beschreibung"].detail)
        from local_agents.agent import MAX_FILE_CHARS

        self.assertIn(german(MAX_FILE_CHARS), llm.AGENT_CLASSES["datei"].detail)

    def test_fingerprint_matches_the_version(self) -> None:
        self.assertEqual(
            llm.fingerprint(),
            llm.NOTICE_FINGERPRINT,
            f"Die Hinweise haben sich geändert: NOTICE_VERSION erhöhen und NOTICE_FINGERPRINT = "
            f"\"{llm.fingerprint()}\" setzen. Damit ist die Freigabe neu fällig.",
        )


class TestEmbeddingsStayLocal(unittest.TestCase):
    def test_only_local_embedding_models(self) -> None:
        with mock.patch.object(llm.defaults, "OLLAMA_BASE_URL", HERE):
            self.assertTrue(callable(search.local_embedder("bge-m3")))
            for name in ("openai:text-embedding-3-small", "bge-m3-cloud", "mistral:embed"):
                with self.assertRaises(search.EmbeddingError, msg=name):
                    search.local_embedder(name)
        with mock.patch.object(llm.defaults, "OLLAMA_BASE_URL", ELSEWHERE):
            with self.assertRaises(search.EmbeddingError) as caught:
                search.local_embedder("bge-m3")
        self.assertIn("nur lokal", str(caught.exception))

    def test_meaning_search_falls_back_to_words(self) -> None:
        index = search.Index(":memory:")
        self.addCleanup(index.close)
        notes: list[str] = []
        with mock.patch.object(llm.defaults, "OLLAMA_BASE_URL", ELSEWHERE):
            self.assertIsNone(search.prepare_meaning(index, Profile(search_embeddings="bge-m3"), notes))
        self.assertTrue(notes[0].startswith("Bedeutungssuche nicht verfügbar, nur Wortsuche: Embeddings laufen nur lokal"))


class TestSetup(LlmCase):
    """``einrichten`` mit geskripteten Eingaben; die Freigabe landet in einem temporaeren Ordner."""

    PROFILE = Profile(models={"default": "gpt-oss:20b", "fragen": "openai:gpt-5-mini", "status": "openai:gpt-5-mini",
                              "asana_aktion": "openai:gpt-5-mini"})

    def run_setup(self, typed: list[str], profile: Profile | None = None, key: str = "sk-test") -> tuple[int, str]:
        answers = iter(typed)
        printed: list[str] = []
        code = llm.setup(
            profile or self.PROFILE,
            lambda prompt: next(answers),
            printed.append,
            now=lambda: llm.datetime(2026, 11, 28, 14, 3, 12),
            consent_file=self.consent_file,
            secret=lambda env, service: key,
            base_url=HERE,
        )
        return code, "\n".join(printed)

    def test_no_means_nothing_is_written(self) -> None:
        code, printed = self.run_setup(["", "nein"])
        self.assertEqual(code, 0)
        self.assertIn("Nicht freigegeben", printed)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_only_a_typed_yes_grants(self) -> None:
        for almost in ("j", "yes", "Ja bitte", ""):
            self.run_setup(["", almost])
            self.assertFalse(self.consent_file.exists(), almost)
        code, printed = self.run_setup(["", " Ja "])
        self.assertEqual(code, 0)
        data = json.loads(self.consent_file.read_text(encoding="utf-8"))
        self.assertEqual(data["fassung"], llm.NOTICE_VERSION)
        self.assertEqual(data["fingerabdruck"], llm.fingerprint())
        self.assertEqual(data["konten"]["openai"]["agenten"], ["asana_aktion", "fragen", "status"])
        self.assertFalse(data["konten"]["openai"]["hintergrund"])
        self.assertEqual(data["konten"]["openai"]["wo"], "OpenAI")
        copy = self.folder / data["konten"]["openai"]["text"]
        self.assertEqual(copy.name, f"cloud-freigabe-20261128-140312-openai-f{llm.NOTICE_VERSION}.txt")
        self.assertIn("Was den Rechner verlässt, wenn diese Agenten über OpenAI laufen", copy.read_text(encoding="utf-8"))
        self.assertIn("Freigegeben am 28.11.2026 14:03 für: status, fragen, asana_aktion", copy.read_text(encoding="utf-8"))
        self.assertTrue(llm.is_cloud(self.build(self.PROFILE, "fragen")))

    def test_notice_names_what_leaves_and_the_provider_terms(self) -> None:
        _, printed = self.run_setup(["", "nein"])
        self.assertIn("fragen (Gesprächs-Agent), Modell gpt-5-mini", printed)
        self.assertIn("bis 24.000 Zeichen", printed)
        self.assertIn(llm.CLASSES["dokumente"].text, printed)
        note = llm.ACCOUNTS["openai"].note
        self.assertIn(f"OpenAI (Stand {note.date}): {note.text}", printed)
        self.assertIn(f"Quelle: {note.source}", printed)
        self.assertIn(llm.STAYS_LOCAL, printed)
        self.assertIn(llm.ASK_FIRST, printed)
        self.assertNotIn(llm.TELEGRAM_TOO, printed)

    def test_preset_selects_only_agents_that_use_the_account(self) -> None:
        self.run_setup(["Steuern", "ja"])
        data = json.loads(self.consent_file.read_text(encoding="utf-8"))
        self.assertEqual(data["konten"]["openai"]["agenten"], ["asana_aktion", "status"])  # fragen ist nicht in Steuern

    def test_choosing_again_adds_and_keeps_what_was_granted(self) -> None:
        self.run_setup(["1", "ja"])  # status
        _, printed = self.run_setup(["2", "ja"])  # fragen
        data = json.loads(self.consent_file.read_text(encoding="utf-8"))
        self.assertEqual(data["konten"]["openai"]["agenten"], ["fragen", "status"])
        self.assertIn("Freigegeben für OpenAI: fragen.", printed)
        self.assertIn("Weiterhin freigegeben: status. Einen zurücknehmen: python -m local_agents.llm widerrufen "
                      "openai AGENT", printed)
        self.assertEqual(llm.revoke("openai", self.consent_file, agent="status"),
                         "Freigabe für status über OpenAI zurückgenommen, ab der nächsten Anfrage, auch in laufenden "
                         "Diensten.")
        self.assertEqual(llm.load_consent(self.consent_file)["konten"]["openai"]["agenten"], ["fragen"])
        self.assertEqual(llm.revoke("openai", self.consent_file, agent="status"), "status ist für OpenAI nicht freigegeben.")

    def test_an_old_version_is_not_kept(self) -> None:
        self.consent_file.write_text(json.dumps({**consent("openai", ["status"]), "fassung": 0}), encoding="utf-8")
        _, printed = self.run_setup(["2", "ja"])  # fragen
        self.assertEqual(json.loads(self.consent_file.read_text(encoding="utf-8"))["konten"]["openai"]["agenten"],
                         ["fragen"])
        self.assertNotIn("Weiterhin", printed)

    def test_planner_alone_names_the_feedback(self) -> None:
        profile = Profile(models={"planner": "gpt-oss:120b-cloud"})
        _, printed = self.run_setup(["Steuern", "nein"], profile)
        self.assertIn(llm.FEEDBACK_TOO, printed)
        _, printed = self.run_setup(["", "nein"], profile)  # Enter: beide
        self.assertNotIn(llm.FEEDBACK_TOO, printed)

    def test_numbers_choose_and_nonsense_grants_nothing(self) -> None:
        self.run_setup(["2", "ja"])
        data = json.loads(self.consent_file.read_text(encoding="utf-8"))
        self.assertEqual(len(data["konten"]["openai"]["agenten"]), 1)
        self.consent_file.unlink()
        _, printed = self.run_setup(["7 Bananen"])
        self.assertIn("nichts freigegeben", printed)
        self.assertFalse(self.consent_file.exists())

    def test_telegram_line_when_the_scrum_master_goes_outside(self) -> None:
        profile = Profile(models={"scrum_master": "gpt-oss:120b-cloud"}, telegram_enabled=True)
        _, printed = self.run_setup(["", "nein"], profile)
        self.assertIn(llm.TELEGRAM_TOO, printed)
        self.assertIn("Anmeldung: ollama signin", printed)

    def test_missing_key_stops_before_the_notice(self) -> None:
        code, printed = self.run_setup([], key="")
        self.assertEqual(code, 1)
        self.assertIn("python -m local_agents.llm schluessel openai", printed)
        self.assertFalse(self.consent_file.exists())

    def test_an_account_without_key_does_not_block_the_others(self) -> None:
        profile = Profile(models={"kalender": "gpt-oss:120b-cloud", "status": "openai:gpt-5-mini"})
        code, printed = self.run_setup(["", "ja"], profile, key="")
        self.assertEqual(code, 1)  # nicht vollstaendig eingerichtet
        self.assertIn("python -m local_agents.llm schluessel openai", printed)
        self.assertIn("Übersprungen: OpenAI.", printed)
        self.assertNotIn("über OpenAI laufen", printed)  # kein Hinweis fuer das uebersprungene Konto
        konten = llm.load_consent(self.consent_file)["konten"]
        self.assertEqual((konten["ollama-cloud"]["agenten"], "openai" in konten), (["kalender"], False))

    def test_nothing_outside_nothing_to_do(self) -> None:
        code, printed = self.run_setup([], Profile(models={"default": "gpt-oss:20b"}))
        self.assertEqual(code, 0)
        self.assertIn("nichts freizugeben", printed)

    def test_unclear_entries_are_named_first(self) -> None:
        code, printed = self.run_setup([], Profile(models={"stories": "mistral:7b"}))
        self.assertEqual(code, 1)
        self.assertIn("stories: „mistral:7b“ ist mehrdeutig", printed)

    def test_einrichten_needs_a_terminal(self) -> None:
        import io

        profile_file = self.folder / "profil.toml"
        profile_file.write_text('[models]\nfragen = "openai:gpt-5-mini"\n', encoding="utf-8")
        err = io.StringIO()
        environment = {"LOCAL_AGENTS_PROFILE": str(profile_file), "LOCAL_AGENTS_DB": str(self.folder / "agents.db")}
        with mock.patch.dict(os.environ, environment), mock.patch("sys.stdin", io.StringIO("ja\n")), \
                mock.patch("sys.stderr", err):
            self.assertEqual(llm.main(["llm", "einrichten"]), 1)
            self.assertEqual(llm.main(["llm", "schluessel", "openai"]), 1)
        self.assertIn("nur am Terminal", err.getvalue())
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["profil.toml"])


class TestRevokeKeyAndProtocol(LlmCase):
    def test_revoke_one_account_or_all(self) -> None:
        self.assertEqual(llm.revoke("", self.consent_file), "Es gibt keine Freigabe.")
        data = consent("openai", ["fragen"])
        data["konten"]["ollama-cloud"] = {"agenten": ["status"], "hintergrund": False}
        self.consent_file.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(
            llm.revoke("openai", self.consent_file),
            "Freigabe für OpenAI zurückgenommen, ab der nächsten Anfrage, auch in laufenden Diensten.",
        )
        self.assertEqual(list(llm.load_consent(self.consent_file)["konten"]), ["ollama-cloud"])
        self.assertIn("zurückgenommen", llm.revoke("", self.consent_file))
        self.assertFalse(self.consent_file.exists())

    def test_revoking_needs_no_working_profile(self) -> None:
        import io

        profile_file = self.folder / "profil.toml"
        profile_file.write_text("[models\nkaputt", encoding="utf-8")
        self.consent_file = self.folder / llm.CONSENT_NAME
        self.grant("openai", ["fragen"])
        environment = {"LOCAL_AGENTS_PROFILE": str(profile_file), "LOCAL_AGENTS_DB": str(self.folder / "agents.db")}
        out = io.StringIO()
        with mock.patch.dict(os.environ, environment), mock.patch("sys.stdout", out):
            self.assertEqual(llm.main(["llm", "protokoll"]), 0)
            self.assertEqual(llm.main(["llm", "widerrufen", "openai", "fragen"]), 0)
            with self.assertRaises(ProfileError):
                llm.main(["llm"])
        self.assertIn("Freigabe für fragen über OpenAI zurückgenommen", out.getvalue())
        self.assertEqual(llm.load_consent(self.consent_file)["konten"]["openai"]["agenten"], [])

    def test_store_key_names_only_the_service(self) -> None:
        stored: list[str] = []
        self.assertEqual(
            llm.store_key("openai", lambda service: stored.append(service) or True),
            "Schlüssel für OpenAI liegt im Schlüsselbund (local-agents-openai).",
        )
        self.assertEqual(stored, ["local-agents-openai"])
        with self.assertRaises(llm.LlmSetupError):
            llm.store_key("ollama-cloud", lambda service: True)  # dort gibt es keinen Schluessel
        with self.assertRaises(llm.LlmSetupError):
            llm.store_key("openai", lambda service: False)

    def test_protocol_lines_and_usage(self) -> None:
        self.assertEqual(llm.protocol_lines([]), ["Noch keine Anfrage hat den Rechner verlassen."])
        entries = [
            {"zeit": "2026-11-28T14:03:00", "agent": "fragen", "konto": "openai", "modell": "gpt-5-mini",
             "zeichen": 12345, "antwort": 1234},
            {"zeit": "2026-11-28T15:00:00", "agent": "status", "konto": "ollama-cloud", "modell": "gpt-oss:120b-cloud",
             "zeichen": 655, "antwort": 0, "fehler": "ModelConnectionError"},
            {"zeit": "2026-11-28T15:05:00", "agent": "status", "konto": "ollama-cloud", "modell": "gpt-oss:120b-cloud",
             "zeichen": 700, "antwort": 0, "fehler": "ModelConnectionError", llm.NOT_SENT: True},
        ]
        self.protocol.write_text("\n".join(json.dumps(e) for e in entries) + "\nkaputt\n", encoding="utf-8")
        self.assertEqual(
            llm.protocol_lines(llm.read_protocol(self.protocol)),
            [
                "28.11.2026 14:03  fragen  OpenAI  gpt-5-mini  12.345 Zeichen hin, 1.234 zurück",
                "28.11.2026 15:00  status  Ollama Cloud  gpt-oss:120b-cloud  655 Zeichen hin, 0 zurück, "
                "Fehler ModelConnectionError",
                "28.11.2026 15:05  status  Ollama Cloud  gpt-oss:120b-cloud  nicht gesendet (keine Verbindung), "
                "Fehler ModelConnectionError",
                "Gesendet seit 28.11.2026: 2 Anfragen, etwa 13.000 Zeichen; 1 Versuch ohne Verbindung, nicht gesendet.",
            ],
        )
        # Die Uebersicht nennt den Befehl fuer die einzelnen Anfragen, das Protokoll selbst nicht.
        self.assertEqual(
            llm.usage_line(entries[2:]),
            "Gesendet: noch nichts; 1 Versuch ohne Verbindung, nicht gesendet. Einzeln: python -m local_agents.llm protokoll",
        )


class TestOverview(LlmCase):
    def test_rows_show_place_key_and_consent(self) -> None:
        self.grant("openai", ["fragen"])
        profile = Profile(models={"fragen": "openai:gpt-5-mini", "status": "gpt-oss:120b-cloud", "stories": "mistral:7b"})
        rows = {row.agent: row for row in llm.overview(profile, consent_file=self.consent_file,
                                                         secret=lambda env, service: "", base_url=HERE)}
        self.assertEqual(set(rows), set(llm.AGENT_CLASSES))
        self.assertEqual((rows["fragen"].key, rows["fragen"].consent), (False, ""))
        self.assertIsNone(rows["status"].key)
        self.assertIn("nicht freigegeben", rows["status"].consent)
        self.assertIsNone(rows["stories"].choice)
        self.assertFalse(rows["kalender"].choice.remote)
        lines = llm.overview_lines(list(rows.values()), [])
        self.assertIn("außerhalb: OpenAI · Schlüssel: fehlt (python -m local_agents.llm schluessel openai) · freigegeben",
                      "\n".join(lines))
        self.assertIn("außerhalb: Ollama Cloud · Anmeldung: ollama signin · nicht freigegeben", "\n".join(lines))
        self.assertIn(f"Freigeben: {llm.SETUP_COMMAND}", lines)
        self.assertEqual(lines[-1], "Gesendet: noch nichts.")

    def test_badge_for_a_status_line(self) -> None:
        self.assertEqual(llm.badge(Profile(models={"default": "gpt-oss:20b"}), base_url=HERE), "gpt-oss:20b lokal")
        self.assertEqual(llm.badge(Profile(models={"default": "openai:gpt-5-mini"}), base_url=HERE), "gpt-5-mini über OpenAI")
        self.assertEqual(llm.badge(Profile(models={"default": "mistral:7b"}), base_url=HERE), "Modell unklar")


class TestSourceGuard(unittest.TestCase):
    """Nur die Modellschicht baut Modelle; Embeddings nur ueber den lokalen Weg."""

    ALLOWED = {
        # research.py misst bewusst lokale Ollama-Modelle (Digest aus /api/tags) und nur mit den Faellen aus dem Repo.
        "ollama_model(": {"agent.py", "llm.py", "research.py"},
        "OllamaProvider(": {"agent.py", "llm.py"},
        "ollama_embedder(": {"search.py"},
    }

    def test_model_construction_only_in_the_model_layer(self) -> None:
        for path in sorted(PACKAGE.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for needle, allowed in self.ALLOWED.items():
                if path.name not in allowed:
                    self.assertNotIn(needle, text, f"{path.name} baut selbst: {needle}")
        search_text = (PACKAGE / "search.py").read_text(encoding="utf-8")
        calls = re.findall(r"(?<!def )ollama_embedder\(", search_text)
        self.assertEqual(len(calls), 1, "ollama_embedder nur hinter local_embedder aufrufen")


if __name__ == "__main__":
    unittest.main()
