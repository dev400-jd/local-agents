"""Tests fuer den eigenen llama-server (llama.cpp) als zweiten lokalen Weg: Eintrag, Modellbau, Fehlertexte, Auswahl."""

import asyncio
import contextlib
import http.server
import io
import json
import threading
import unittest
from unittest import mock

import httpx2
from pydantic_ai import models as pydantic_models
from pydantic_ai.exceptions import ModelConnectionError, ModelHTTPError
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider


from local_agents import context_window, errors, llamacpp, llm, model_choice, runtime, search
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


def recording(sent: list[str], name: str) -> FunctionModel:
    """Ein Modell dieses Namens, das sich den Denkaufwand jeder Anfrage merkt."""

    def answer(messages, info):
        sent.append((info.model_settings or {}).get("openai_reasoning_effort", ""))
        return ModelResponse(parts=[TextPart("ok")])

    return FunctionModel(answer, model_name=name)


def ask(model, settings=None):
    message = [ModelRequest(parts=[UserPromptPart("hi")])]
    return asyncio.run(model.request(message, settings, ModelRequestParameters()))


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


class FixedAddresses(unittest.TestCase):
    """Feste Adressen: Die Tests haengen weder an LLAMACPP_BASE_URL noch an OLLAMA_BASE_URL der Umgebung."""

    def setUp(self) -> None:
        self.enterContext(mock.patch.object(llm.defaults, "LLAMACPP_BASE_URL", URL))
        self.enterContext(mock.patch.object(llm.defaults, "OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"))


class TestEntry(FixedAddresses):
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


class TestModel(FixedAddresses):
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
        with mock.patch.object(llamacpp, "api", server()), self.assertRaises(ModelConnectionError) as caught:
            ask(model)
        self.assertEqual(getattr(caught.exception, errors.ACCOUNT_ATTR), errors.LLAMACPP_ACCOUNT)
        text = errors.explain(caught.exception)
        self.assertIn("llama-server läuft nicht", text)
        self.assertIn("LLAMACPP_BASE_URL", text)
        self.assertNotIn("Ollama läuft nicht", text)

    def test_the_display_counts_the_server_as_local(self) -> None:
        model = self.build(f"llamacpp:{QWEN}")
        self.assertEqual(runtime.model_identity(model), (QWEN, ""))  # ein Konto hiesse „außerhalb“

    def test_another_loaded_model_is_refused_instead_of_answering(self) -> None:
        sent: list[str] = []
        model = llm.LocalServerModel(recording(sent, "gewollt"))
        with mock.patch.object(llamacpp, "api", server(**{"/v1/models": MODELS})):
            with self.assertRaises(llm.LlmSetupError) as caught:
                ask(model)
        self.assertIn(QWEN, str(caught.exception))
        self.assertIn("gewollt", str(caught.exception))
        self.assertEqual(sent, [])  # nichts ging an das falsche Modell

    def test_a_restart_with_another_model_is_noticed_by_the_same_instance(self) -> None:
        sent: list[str] = []
        model = llm.LocalServerModel(recording(sent, QWEN))
        with mock.patch.object(llamacpp, "api", server(**{"/v1/models": MODELS})):
            ask(model)
        other = {"data": [{"id": "anderes:Q4"}]}
        with mock.patch.object(llamacpp, "api", server(**{"/v1/models": other})), self.assertRaises(llm.LlmSetupError):
            ask(model)
        self.assertEqual(len(sent), 1)

    def test_a_broken_address_is_a_hint_not_a_crash(self) -> None:
        with self.assertRaises(llm.LlmSetupError):
            llm.choose("llamacpp:x", llamacpp_url="http://[::1:1/v1")

    def test_an_alias_of_the_loaded_model_is_enough(self) -> None:
        listed = {"data": [{"id": "datei.gguf", "aliases": [QWEN]}]}
        sent: list[str] = []
        with mock.patch.object(llamacpp, "api", server(**{"/v1/models": listed})):
            ask(llm.LocalServerModel(recording(sent, QWEN)))
        self.assertEqual(sent, [""])

    def test_effort_the_template_rejects_is_replaced(self) -> None:
        for given, expected in (("medium", "low"), ("minimal", "low"), ("max", "high"), ("low", "low"), ("high", "high")):
            sent: list[str] = []
            with mock.patch.object(llamacpp, "api", server()):
                ask(llm.LocalServerModel(recording(sent, QWEN)), {"openai_reasoning_effort": given, "max_tokens": 5})
            self.assertEqual(sent, [expected], given)

    def test_a_too_long_request_says_so(self) -> None:
        body = {"code": 400, "type": "exceed_context_size_error", "message": "request exceeds the available context size"}
        for sent in (body, {"error": body}):
            exc = ModelHTTPError(400, QWEN, sent)
            setattr(exc, errors.ACCOUNT_ATTR, errors.LLAMACPP_ACCOUNT)
            text = errors.explain(exc)
            self.assertIn("zu groß für das Kontextfenster", text)
            self.assertIn("-c", text)
            self.assertNotIn("Später erneut", text)

    def test_context_comes_from_props(self) -> None:
        profile = Profile(models={"status": f"llamacpp:{QWEN}"})
        with mock.patch.object(llamacpp, "api", server(**{"/props": PROPS})):
            self.assertEqual(llm.context_tokens(profile, "status"), 32768)
        with mock.patch.object(llamacpp, "api", server()):
            self.assertIsNone(llm.context_tokens(profile, "status"))


class TestAddressGuard(FixedAddresses):
    def test_no_request_leaves_the_machine(self) -> None:
        with mock.patch.object(llamacpp._OPENER, "open") as opened:
            for url in ("http://10.1.2.3:9931/v1", "http://example.invalid/v1", "", "kein url"):
                with mock.patch.object(llm.defaults, "LLAMACPP_BASE_URL", url):
                    self.assertEqual(llamacpp.models(), [], url)
                    self.assertIsNone(llamacpp.context_tokens(), url)
        opened.assert_not_called()

    def test_context_window_tool_names_the_server_instead_of_not_local(self) -> None:
        profile = Profile(models={"default": f"llamacpp:{QWEN}"})
        self.assertEqual(context_window.remote_names(profile), [])
        for argv in (["x"], ["x", "einrichten"]):
            out = io.StringIO()
            with mock.patch.object(context_window, "load_profile", return_value=profile), mock.patch.object(
                context_window, "states", return_value=[]
            ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                context_window.main(argv)
            self.assertIn("llama-server", out.getvalue())
            self.assertNotIn("Nicht lokal", out.getvalue())
            self.assertNotIn("nicht lokal", out.getvalue())


class TestDirectWay(FixedAddresses):
    """Gegen Stubs auf diesem Rechner: ein „Proxy“ aus der Umgebung sieht nichts, keine Weiterleitung hinaus."""

    def setUp(self) -> None:
        super().setUp()
        self.enterContext(pydantic_models.override_allow_model_requests(True))  # nur an den Stub

    def stub(self, status: int = 200, headers: dict | None = None) -> tuple[str, list[str]]:
        seen: list[str] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def reply(handler) -> None:
                seen.append(f"{handler.command} {handler.path}")
                if handler.command == "POST":
                    handler.rfile.read(int(handler.headers.get("Content-Length", 0)))
                    body = {"id": "1", "object": "chat.completion", "created": 1, "model": QWEN, "choices": [
                        {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}]}
                else:
                    body = MODELS
                handler.send_response(status)
                for key, value in (headers or {}).items():
                    handler.send_header(key, value)
                data = json.dumps(body).encode()
                handler.send_header("Content-Type", "application/json")
                handler.send_header("Content-Length", str(len(data)))
                handler.end_headers()
                handler.wfile.write(data)

            do_GET = do_POST = reply

            def log_message(handler, *args) -> None:
                pass

        stub = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        self.addCleanup(stub.server_close)
        self.addCleanup(stub.shutdown)
        return f"http://127.0.0.1:{stub.server_address[1]}", seen

    def test_an_http_proxy_is_passed_by(self) -> None:
        target, at_target = self.stub()
        proxy, at_proxy = self.stub()
        env = {name: proxy for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY")}
        with mock.patch.dict("os.environ", {**env, "no_proxy": "", "NO_PROXY": ""}), mock.patch.object(
            llm.defaults, "LLAMACPP_BASE_URL", f"{target}/v1"
        ):
            self.assertEqual(llamacpp.served_names(), [QWEN])
            answer = ask(llm.LocalServerModel(llamacpp.model(QWEN)))
        self.assertEqual(answer.parts[0].content, "ok")
        self.assertEqual(at_proxy, [])
        self.assertIn("POST /v1/chat/completions", at_target)

    def test_a_redirect_is_not_followed(self) -> None:
        target, _ = self.stub(302, {"Location": "http://192.0.2.1:9/away"})
        with mock.patch.object(llm.defaults, "LLAMACPP_BASE_URL", f"{target}/v1"):
            with self.assertRaises(llamacpp.LlamaCppError) as caught:
                llamacpp.api("/v1/models")
        self.assertIn("302", str(caught.exception))

    def test_the_model_path_cannot_reach_another_machine(self) -> None:
        client = llamacpp._direct_client()

        async def go() -> None:
            async with client:
                await client.get("http://192.0.2.1:9/away")

        with self.assertRaises(httpx2.ConnectError) as caught:
            asyncio.run(go())
        self.assertIn("nur dieser Rechner", str(caught.exception))

    def test_the_provider_replaces_its_client_after_a_closed_loop(self) -> None:
        target, at_target = self.stub()
        with mock.patch.object(llm.defaults, "LLAMACPP_BASE_URL", f"{target}/v1"):
            model = llm.LocalServerModel(llamacpp.model(QWEN))
            for _ in range(3):  # jedes asyncio.run ist eine neue Schleife

                async def go() -> None:
                    async with model:
                        await model.request(
                            [ModelRequest(parts=[UserPromptPart("hi")])], None, ModelRequestParameters()
                        )

                asyncio.run(go())
        self.assertEqual(at_target.count("POST /v1/chat/completions"), 3)


class TestChoice(FixedAddresses):
    def setUp(self) -> None:
        super().setUp()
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
