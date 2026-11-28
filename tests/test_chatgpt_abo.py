"""Tests fuer ChatGPT ueber das eigene Abo: Anmeldung im Schluesselbund, Anfragen, Anmelden im Browser.

Schluesselbund, OpenAI und der Ablauf im Browser sind nachgestellt (``FakeVault``,
``FakeOpenAI`` als Transport von httpx2, ``FakeFlow``); kein Test geht ins Netz
oder an den echten Schluesselbund.
"""

import json
import tempfile
import unittest
from pathlib import Path

import httpx2
from pydantic_ai import Agent, models
from pydantic_ai.exceptions import ModelAuthenticationError, UserError
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTCredentials, OpenAIChatGPTProvider

from local_agents import chatgpt_abo, keychain, llm
from local_agents.agent import MODEL_SETTINGS

models.ALLOW_MODEL_REQUESTS = False

PLAN_SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"


def credentials(**changes) -> OpenAIChatGPTCredentials:
    fields = {"client_id": "app_123", "access_token": "at-1", "refresh_token": "rt-1", "id_token": "id-1",
              "scope": PLAN_SCOPE}
    return OpenAIChatGPTCredentials(**(fields | changes))


class FakeVault:
    """Stellt den Schluesselbund nach: ein dict je Dienst, merkt sich jedes Schreiben."""

    def __init__(self, items: dict[str, str] | None = None) -> None:
        self.items = {service: text.encode() for service, text in (items or {}).items()}
        self.writes: list[tuple[str, str, dict]] = []

    def find(self, service: str) -> bytes | None:
        return self.items.get(service)

    def store(self, service: str, account: str, data: bytes) -> None:
        self.items[service] = data
        self.writes.append((service, account, json.loads(data)))


def signed_in(host_id: str | None = "urn:uuid:4711", **changes) -> FakeVault:
    return FakeVault({chatgpt_abo.SERVICE: chatgpt_abo.to_json(credentials(**changes), host_id)})


def sse(*events: dict) -> bytes:
    return "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()


def text_stream(text: str) -> bytes:
    """Eine gestreamte Antwort der Responses-API mit einem Text."""
    message = {"type": "message", "id": "msg_1", "status": "completed", "role": "assistant",
               "content": [{"type": "output_text", "text": text, "annotations": []}]}
    response = {"id": "resp_1", "object": "response", "created_at": 1764345600, "model": "gpt-6.1-sol",
                "parallel_tool_calls": True, "tool_choice": "auto", "tools": []}
    usage = {"input_tokens": 12, "output_tokens": 4, "total_tokens": 16, "input_tokens_details": {"cached_tokens": 0},
             "output_tokens_details": {"reasoning_tokens": 0}}
    return sse(
        {"type": "response.created", "sequence_number": 0, "response": response | {"status": "in_progress", "output": []}},
        {"type": "response.output_item.added", "sequence_number": 1, "output_index": 0,
         "item": message | {"status": "in_progress", "content": []}},
        {"type": "response.output_text.delta", "sequence_number": 2, "item_id": "msg_1", "output_index": 0,
         "content_index": 0, "delta": text, "logprobs": []},
        {"type": "response.output_item.done", "sequence_number": 3, "output_index": 0, "item": message},
        {"type": "response.completed", "sequence_number": 4,
         "response": response | {"status": "completed", "output": [message], "usage": usage}},
    )


class FakeOpenAI:
    """Stellt die Responses-API und den Token-Endpunkt nach; antwortet auf ``unauthorized`` erste Anfragen mit 401."""

    def __init__(self, unauthorized: int = 0) -> None:
        self.unauthorized = unauthorized
        self.requests: list[httpx2.Request] = []
        self.refreshes: list[dict] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        if request.url.host == "auth.openai.com":
            form = dict(item.split("=", 1) for item in request.content.decode().split("&"))
            self.refreshes.append(form)
            return httpx2.Response(200, json={"access_token": "at-2", "refresh_token": "rt-2"})
        if self.unauthorized:
            self.unauthorized -= 1
            return httpx2.Response(401, json={"error": {"message": "expired", "type": "invalid_request_error"}})
        return httpx2.Response(200, content=text_stream("Hallo aus dem Abo"),
                               headers={"content-type": "text/event-stream"})

    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests if request.url.path == "/v1/responses"]


class TestStoredSignIn(unittest.TestCase):
    def test_json_round_trip_keeps_every_field(self) -> None:
        text = chatgpt_abo.to_json(credentials(), "urn:uuid:4711")
        self.assertEqual(chatgpt_abo.from_json(text), (credentials(), "urn:uuid:4711"))
        for broken in ("[]", "{}", '{"client_id": "a", "access_token": "b"}', "kaputt",
                       json.dumps({"client_id": "", "access_token": "b", "refresh_token": "c"})):
            with self.assertRaises(ValueError, msg=broken):
                chatgpt_abo.from_json(broken)

    def test_load_and_save_go_to_the_keychain(self) -> None:
        import anyio

        vault = signed_in()
        source = chatgpt_abo.KeychainCredentials(vault)
        self.assertEqual(anyio.run(source.load), credentials())
        for number in (2, 3):  # jedes Erneuern wird gespeichert: Refresh-Tokens gelten nur einmal
            anyio.run(source.save, credentials(access_token=f"at-{number}", refresh_token=f"rt-{number}"))
        self.assertEqual([write[2]["refresh_token"] for write in vault.writes], ["rt-2", "rt-3"])
        self.assertEqual({write[2]["host_id"] for write in vault.writes}, {"urn:uuid:4711"})
        self.assertEqual({write[0] for write in vault.writes}, {"local-agents-chatgpt"})

    def test_missing_or_broken_sign_in_is_an_authentication_error(self) -> None:
        import anyio
        from openai import OpenAIError

        for vault in (FakeVault(), FakeVault({chatgpt_abo.SERVICE: "kaputt"})):
            with self.assertRaises(chatgpt_abo.ChatGPTSignInMissing) as caught:
                anyio.run(chatgpt_abo.KeychainCredentials(vault).load)
            self.assertIsInstance(caught.exception, ModelAuthenticationError)
            self.assertIsInstance(caught.exception, OpenAIError)  # das SDK wiederholt ihn nicht

    def test_login_problem(self) -> None:
        command = "python -m local_agents.llm anmelden chatgpt"
        self.assertEqual(chatgpt_abo.login_problem(signed_in()), "")
        self.assertEqual(chatgpt_abo.login_problem(FakeVault()), f"du bist nicht angemeldet.\nAnmelden mit: {command}")
        broken = chatgpt_abo.login_problem(FakeVault({chatgpt_abo.SERVICE: "kaputt"}))
        self.assertTrue(broken.startswith("die gespeicherte Anmeldung ist nicht lesbar ("), broken)
        self.assertTrue(broken.endswith(f"\nNeu anmelden mit: {command}"), broken)
        self.assertEqual(chatgpt_abo.login_problem(signed_in(scope="openid offline_access")),
                         "die Anmeldung erlaubt die Nutzung deines ChatGPT-Plans nicht.\n"
                         f"Neu anmelden und die Nutzung erlauben: {command}")

        class Refusing(FakeVault):
            def find(self, service: str) -> bytes | None:
                raise keychain.KeychainError("Der Schlüsselbund hat local-agents-chatgpt nicht gelesen (…).",
                                             "Zugriff abgelehnt, Code -128")

        # Neu anmelden hilft hier nicht (es registrierte die App ein zweites Mal): kein Befehl dazu.
        refused = chatgpt_abo.login_problem(Refusing())
        self.assertTrue(refused.startswith("der Schlüsselbund gibt die Anmeldung nicht heraus "
                                           "(Zugriff abgelehnt, Code -128).\nDen Zugriff erlauben"), refused)
        self.assertNotIn(command, refused)


class TestRequests(unittest.TestCase):
    """Anfragen ueber Pydantic AI mit dem Weg openai-chatgpt; OpenAI ist ein Transport von httpx2."""

    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def run_agent(self, vault: FakeVault, openai: FakeOpenAI) -> str:
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(openai))
        model = llm.CloudModel(chatgpt_abo.build("gpt-6.1-sol", vault, http_client=client), agent="fragen",
                               account="chatgpt-abo", log_path=self.folder / "cloud.jsonl")
        agent = Agent(instructions="Auftrag", model_settings=MODEL_SETTINGS)
        with models.override_allow_model_requests(True):
            return agent.run_sync("Frage", model=model).output

    def test_model_and_provider(self) -> None:
        model = chatgpt_abo.build("gpt-6.1-sol", FakeVault())
        self.assertIsInstance(model, OpenAIResponsesModel)
        self.assertIsInstance(model._provider, OpenAIChatGPTProvider)
        self.assertTrue(model.profile.get("openai_responses_requires_streaming"))
        self.assertGreater(chatgpt_abo.context_window("gpt-6.1-sol"), 16000)

    def test_run_sync_streams_without_storing_and_without_output_limit(self) -> None:
        openai = FakeOpenAI()
        self.assertEqual(self.run_agent(signed_in(), openai), "Hallo aus dem Abo")
        (body,) = openai.bodies()
        self.assertIs(body["stream"], True)
        self.assertIs(body["store"], False)
        for dropped in ("max_output_tokens", "temperature", "top_p"):
            self.assertNotIn(dropped, body)
        self.assertEqual(body["reasoning"]["effort"], "low")
        self.assertEqual(openai.requests[0].headers["authorization"], "Bearer at-1")
        (line,) = llm.read_protocol(self.folder / "cloud.jsonl")
        self.assertEqual((line["konto"], line["antwort"]), ("chatgpt-abo", len("Hallo aus dem Abo")))

    def test_expired_token_is_refreshed_and_saved_at_once(self) -> None:
        vault, openai = signed_in(), FakeOpenAI(unauthorized=1)
        self.assertEqual(self.run_agent(vault, openai), "Hallo aus dem Abo")
        self.assertEqual(openai.refreshes[0]["refresh_token"], "rt-1")
        (write,) = vault.writes
        self.assertEqual((write[2]["access_token"], write[2]["refresh_token"], write[2]["host_id"]),
                         ("at-2", "rt-2", "urn:uuid:4711"))
        self.assertEqual(openai.requests[-1].headers["authorization"], "Bearer at-2")

    def test_without_sign_in_nothing_goes_out(self) -> None:
        openai = FakeOpenAI()
        with self.assertRaises(chatgpt_abo.ChatGPTSignInMissing):
            self.run_agent(FakeVault(), openai)
        self.assertEqual(openai.requests, [])


class FakeFlow:
    """Stellt OpenAIChatGPTOAuthFlow nach: merkt sich, womit er gebaut wurde, und liefert ``result``."""

    made: list["FakeFlow"] = []

    def __init__(self, result: object, **options) -> None:
        self.result, self.options, self.extra = result, options, None
        FakeFlow.made.append(self)

    def authorization_url(self, *, scope=None, extra_params=None) -> str:
        self.extra = extra_params
        return "https://auth.openai.com/api/accounts/authorize?state=abc"

    async def exchange_code_from_callback(self):
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


class TestSignIn(unittest.TestCase):
    def setUp(self) -> None:
        FakeFlow.made.clear()
        self.printed: list[str] = []
        self.opened: list[str] = []

    def sign_in(self, vault: FakeVault, result: object) -> str:
        return chatgpt_abo.sign_in(
            self.printed.append, self.opened.append, vault=vault,
            flow_factory=lambda **options: FakeFlow(result, **options),
        )

    def test_first_sign_in_stores_everything_with_a_new_installation_id(self) -> None:
        vault = FakeVault()
        text = self.sign_in(vault, credentials())
        self.assertIn("Angemeldet beim ChatGPT-Abo", text)
        self.assertEqual(self.opened, ["https://auth.openai.com/api/accounts/authorize?state=abc"])
        self.assertIn(self.opened[0], "\n".join(self.printed))
        (flow,) = FakeFlow.made
        self.assertEqual((flow.options["app_name"], flow.options["client_id"]), ("local-agents", None))
        self.assertTrue(flow.options["host_id"].startswith("urn:uuid:"))
        (write,) = vault.writes
        self.assertEqual((write[2]["refresh_token"], write[2]["host_id"]), ("rt-1", flow.options["host_id"]))

    def test_a_new_sign_in_reuses_registration_and_installation(self) -> None:
        vault = signed_in()
        self.sign_in(vault, credentials(refresh_token="rt-neu"))
        (flow,) = FakeFlow.made
        self.assertEqual((flow.options["client_id"], flow.options["host_id"], flow.extra), ("app_123", "urn:uuid:4711", None))
        self.assertEqual(vault.writes[0][2]["refresh_token"], "rt-neu")

    def test_without_plan_usage_it_says_so_and_asks_again_next_time(self) -> None:
        vault = FakeVault()
        with self.assertRaises(chatgpt_abo.SignInError) as caught:
            self.sign_in(vault, credentials(scope="openid offline_access"))
        self.assertIn("ohne Erlaubnis", str(caught.exception))
        self.assertEqual(len(vault.writes), 1)  # die Registrierung bleibt fuer den naechsten Versuch
        self.sign_in(vault, credentials())
        self.assertEqual(FakeFlow.made[-1].extra, {"prompt": "consent"})

    def test_failures_store_nothing(self) -> None:
        for failure, words in ((TimeoutError(), "innerhalb von 5 Minuten"), (UserError("Authorization failed: access_denied"),
                               "access_denied"), (OSError("Address already in use"), "127.0.0.1:1455")):
            vault = FakeVault()
            with self.assertRaises(chatgpt_abo.SignInError) as caught:
                self.sign_in(vault, failure)
            self.assertIn(words, str(caught.exception))
            self.assertEqual(vault.writes, [])

    def test_network_failure_during_the_token_exchange_is_explained(self) -> None:
        from local_agents import errors

        vault = FakeVault()
        with self.assertRaises(chatgpt_abo.SignInError) as caught:
            self.sign_in(vault, httpx2.ConnectError("[Errno 8] nodename nor servname provided"))
        text = errors.explain(caught.exception)
        self.assertIn("OpenAI ist bei der Anmeldung nicht erreichbar (ConnectError). Nichts gespeichert", text)
        self.assertIn(chatgpt_abo.LOGIN_COMMAND, text)
        self.assertEqual(vault.writes, [])

    def test_unreadable_keychain_stops_before_a_second_registration(self) -> None:
        class Refusing(FakeVault):
            def find(self, service: str) -> bytes | None:
                raise keychain.KeychainError("nicht gelesen.", "Zugriff abgelehnt, Code -128")

        vault = Refusing()
        with self.assertRaises(chatgpt_abo.SignInError) as caught:
            self.sign_in(vault, credentials())
        self.assertIn("gibt die bisherige Anmeldung (local-agents-chatgpt) nicht heraus (Zugriff abgelehnt, Code -128)",
                      str(caught.exception))
        self.assertEqual((FakeFlow.made, vault.writes, self.opened), ([], [], []))
        # Unlesbarer Inhalt dagegen: neu registrieren.
        self.sign_in(FakeVault({chatgpt_abo.SERVICE: "kaputt"}), credentials())
        self.assertIsNone(FakeFlow.made[-1].options["client_id"])

    def test_signed_in_but_not_stored_says_so(self) -> None:
        class Full(FakeVault):
            def store(self, service: str, account: str, data: bytes) -> None:
                raise keychain.KeychainError("nicht gespeichert.", "Zugriff abgelehnt, Code -128")

        with self.assertRaises(chatgpt_abo.SignInError) as caught:
            self.sign_in(Full(), credentials())
        self.assertIn("Angemeldet, aber der Schlüsselbund hat die Anmeldung nicht gespeichert", str(caught.exception))
        self.assertIn(chatgpt_abo.LOGIN_COMMAND, str(caught.exception))


if __name__ == "__main__":
    unittest.main()
