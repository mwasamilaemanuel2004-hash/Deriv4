"""The LLM router, exercised against a real local HTTP server.

The server is a real socket serving the OpenAI and Anthropic request shapes, so these
tests cover the code that will run in production: serialisation, headers, status
handling, retries, fallback and parsing. No provider is mocked.

The properties that matter most:

* A credential alone never makes a provider ``available``.
* A provider is only ``available`` after a request to it actually succeeded.
* A rejected credential is never retried and is reported as ``unavailable``.
* Sensitive requests never reach a non-local provider.
* An API key never appears in a repr, a snapshot or an audit record.
"""

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import support  # noqa: F401  (must be imported before app modules)

from app.llm import providers
from app.llm.contracts import (
    Health,
    LlmError,
    ModelRole,
    ModelSpec,
    PermanentProviderError,
    ProviderKind,
    ProviderSpec,
    RouteRequest,
)
from app.llm.router import LlmRouter

API_KEY = "sk-test-do-not-log-1234567890"


class _Handler(BaseHTTPRequestHandler):
    """A provider stub whose behaviour is set by the test that starts it."""

    protocol_version = "HTTP/1.1"
    responses: list[tuple[int, dict[str, object]]] = []
    requests: list[dict[str, object]] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server naming
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")
        _Handler.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
        status, payload = (
            _Handler.responses.pop(0) if _Handler.responses else (200, _openai_payload("fallback"))
        )
        encoded = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, *args: object) -> None:  # keep the test output clean
        return


def _openai_payload(text: str, prompt_tokens: int = 120, completion_tokens: int = 30) -> dict[str, object]:
    return {
        "choices": [{"message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }


def _anthropic_payload(text: str) -> dict[str, object]:
    return {
        "content": [{"type": "text", "text": text}],
        "usage": {"input_tokens": 100, "output_tokens": 20},
    }


class ServerCase(unittest.TestCase):
    """Starts one real HTTP server per test class."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        _Handler.responses = []
        _Handler.requests = []


def model(provider_id: str, model_id: str, roles: set[ModelRole], **kwargs: object) -> ModelSpec:
    defaults: dict[str, object] = {
        "context_window": 32_000,
        "max_output_tokens": 4_096,
        "input_cost_per_mtok": 1.0,
        "output_cost_per_mtok": 2.0,
    }
    defaults.update(kwargs)
    return ModelSpec(
        model_id=model_id,
        provider_id=provider_id,
        roles=frozenset(roles),
        **defaults,  # type: ignore[arg-type]
    )


def openai_provider(
    base_url: str, provider_id: str = "primary", key: str | None = API_KEY, **kwargs: object
) -> ProviderSpec:
    defaults: dict[str, object] = {"max_retries": 0}
    defaults.update(kwargs)
    return ProviderSpec(
        provider_id=provider_id,
        kind=ProviderKind.OPENAI_COMPATIBLE,
        base_url=base_url,
        api_key=key,
        models=(model(provider_id, f"{provider_id}-general", {ModelRole.GENERAL}),),
        **defaults,  # type: ignore[arg-type]
    )


class AvailabilityTests(ServerCase):
    def test_a_key_alone_is_not_availability(self) -> None:
        router = LlmRouter((openai_provider(self.base_url),))
        self.assertIs(router.health("primary"), Health.UNVERIFIED)
        self.assertEqual(router.snapshot()["available_models"], [])
        self.assertEqual(_Handler.requests, [])

    def test_no_credential_means_no_request_is_attempted(self) -> None:
        router = LlmRouter((openai_provider(self.base_url, key=None),))
        self.assertIs(router.health("primary"), Health.UNCONFIGURED)
        result = router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello"))
        self.assertFalse(result.ok)
        self.assertEqual(_Handler.requests, [])
        self.assertTrue(any("no credential" in reason for _, reason in result.decision.rejected))

    def test_a_successful_request_makes_the_provider_available(self) -> None:
        _Handler.responses = [(200, _openai_payload("the answer"))]
        router = LlmRouter((openai_provider(self.base_url),))
        result = router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello"))
        self.assertTrue(result.ok)
        self.assertEqual(result.text, "the answer")
        self.assertIs(router.health("primary"), Health.AVAILABLE)
        self.assertEqual(router.snapshot()["available_models"], ["primary-general"])

    def test_health_returns_to_unverified_when_evidence_is_stale(self) -> None:
        now = [0.0]
        _Handler.responses = [(200, _openai_payload("ok"))]
        router = LlmRouter((openai_provider(self.base_url),), health_ttl_seconds=10, clock=lambda: now[0])
        router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello"))
        self.assertIs(router.health("primary"), Health.AVAILABLE)
        now[0] = 11.0
        self.assertIs(router.health("primary"), Health.UNVERIFIED)

    def test_the_request_carries_the_key_in_a_header_not_the_body(self) -> None:
        _Handler.responses = [(200, _openai_payload("ok"))]
        router = LlmRouter((openai_provider(self.base_url),))
        router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello"))
        sent = _Handler.requests[0]
        self.assertEqual(sent["path"], "/chat/completions")
        headers = {name.lower(): value for name, value in sent["headers"].items()}
        self.assertEqual(headers["authorization"], f"Bearer {API_KEY}")
        self.assertNotIn(API_KEY, json.dumps(sent["body"]))


class FailureTests(ServerCase):
    def test_a_rejected_credential_is_not_retried_and_is_unavailable(self) -> None:
        _Handler.responses = [(401, {"error": "bad key"})]
        router = LlmRouter((openai_provider(self.base_url, max_retries=3),))
        result = router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello"))
        self.assertFalse(result.ok)
        self.assertEqual(len(_Handler.requests), 1)
        self.assertIs(router.health("primary"), Health.UNAVAILABLE)
        self.assertNotIn(API_KEY, json.dumps(result.as_dict()))

    def test_a_transient_failure_is_retried_then_succeeds(self) -> None:
        _Handler.responses = [(500, {"error": "boom"}), (200, _openai_payload("second attempt"))]
        router = LlmRouter((openai_provider(self.base_url, max_retries=2),))
        result = router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello"))
        self.assertTrue(result.ok)
        self.assertEqual(result.text, "second attempt")
        self.assertEqual(len(_Handler.requests), 2)
        self.assertEqual([attempt.outcome for attempt in result.attempts], ["transient", "succeeded"])

    def test_retries_are_bounded_and_then_it_falls_back(self) -> None:
        _Handler.responses = [
            (500, {"error": "boom"}),
            (500, {"error": "boom"}),
            (200, _openai_payload("from the fallback")),
        ]
        primary = openai_provider(self.base_url, "primary", max_retries=1)
        secondary = ProviderSpec(
            provider_id="secondary",
            kind=ProviderKind.OPENAI_COMPATIBLE,
            base_url=self.base_url,
            api_key=API_KEY,
            models=(model("secondary", "secondary-general", {ModelRole.GENERAL}),),
            max_retries=0,
        )
        router = LlmRouter((primary, secondary))
        result = router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello"))
        self.assertTrue(result.ok)
        self.assertEqual(result.provider_id, "secondary")
        self.assertTrue(result.fallback_used)
        self.assertIs(router.health("primary"), Health.DEGRADED)

    def test_a_permanent_failure_moves_to_the_next_candidate(self) -> None:
        _Handler.responses = [(400, {"error": "bad request"}), (200, _openai_payload("fine"))]
        primary = openai_provider(self.base_url, "primary")
        secondary = ProviderSpec(
            provider_id="secondary",
            kind=ProviderKind.OPENAI_COMPATIBLE,
            base_url=self.base_url,
            api_key=API_KEY,
            models=(model("secondary", "secondary-general", {ModelRole.GENERAL}),),
            max_retries=0,
        )
        router = LlmRouter((primary, secondary))
        result = router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello"))
        self.assertTrue(result.ok)
        self.assertEqual(result.provider_id, "secondary")

    def test_every_candidate_failing_is_reported_not_raised(self) -> None:
        _Handler.responses = [(500, {"error": "boom"}), (500, {"error": "boom"})]
        primary = openai_provider(self.base_url, "primary")
        secondary = ProviderSpec(
            provider_id="secondary",
            kind=ProviderKind.OPENAI_COMPATIBLE,
            base_url=self.base_url,
            api_key=API_KEY,
            models=(model("secondary", "secondary-general", {ModelRole.GENERAL}),),
            max_retries=0,
        )
        router = LlmRouter((primary, secondary))
        result = router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello"))
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "every candidate failed")
        self.assertEqual(len(result.attempts), 2)


class RoutingTests(ServerCase):
    def test_a_sensitive_request_never_reaches_a_non_local_model(self) -> None:
        local = ProviderSpec(
            provider_id="local",
            kind=ProviderKind.OPENAI_COMPATIBLE,
            base_url=self.base_url,
            api_key=None,
            requires_key=False,
            models=(model("local", "local-general", {ModelRole.LOCAL_PRIVATE, ModelRole.GENERAL}),),
        )
        router = LlmRouter((openai_provider(self.base_url), local))
        decision = router.decide(RouteRequest(role=ModelRole.GENERAL, prompt="secret", sensitive=True))
        self.assertEqual(decision.model_id, "local-general")
        self.assertTrue(any("not local" in reason for _, reason in decision.rejected))

    def test_a_sensitive_request_with_no_local_model_is_refused(self) -> None:
        provider = ProviderSpec(
            provider_id="remote",
            kind=ProviderKind.OPENAI_COMPATIBLE,
            base_url=self.base_url,
            api_key=API_KEY,
            models=(model("remote", "remote-general", {ModelRole.GENERAL}),),
        )
        router = LlmRouter((provider,))
        result = router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="secret", sensitive=True))
        self.assertFalse(result.ok)
        self.assertEqual(_Handler.requests, [])

    def test_a_budget_that_cannot_cover_the_call_is_refused_before_any_request(self) -> None:
        expensive = ProviderSpec(
            provider_id="pricey",
            kind=ProviderKind.OPENAI_COMPATIBLE,
            base_url=self.base_url,
            api_key=API_KEY,
            models=(
                model(
                    "pricey",
                    "pricey-general",
                    {ModelRole.GENERAL},
                    input_cost_per_mtok=1000.0,
                    output_cost_per_mtok=1000.0,
                ),
            ),
        )
        router = LlmRouter((expensive,))
        result = router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello", budget_usd=0.001))
        self.assertFalse(result.ok)
        self.assertEqual(_Handler.requests, [])
        self.assertIn("budget", result.decision.rejected[0][1])

    def test_a_role_no_model_declares_is_refused_with_the_reason(self) -> None:
        router = LlmRouter((openai_provider(self.base_url),))
        decision = router.decide(RouteRequest(role=ModelRole.VISION, prompt="describe this chart"))
        self.assertFalse(decision.routed)
        self.assertTrue(all("does not declare role" in reason for _, reason in decision.rejected))

    def test_the_cheapest_viable_model_is_chosen(self) -> None:
        cheap = ProviderSpec(
            provider_id="cheap",
            kind=ProviderKind.OPENAI_COMPATIBLE,
            base_url=self.base_url,
            api_key=API_KEY,
            models=(model("cheap", "cheap-general", {ModelRole.GENERAL}, input_cost_per_mtok=0.1),),
        )
        dear = ProviderSpec(
            provider_id="dear",
            kind=ProviderKind.OPENAI_COMPATIBLE,
            base_url=self.base_url,
            api_key=API_KEY,
            models=(model("dear", "dear-general", {ModelRole.GENERAL}, input_cost_per_mtok=50.0),),
        )
        router = LlmRouter((dear, cheap))
        self.assertEqual(
            router.decide(RouteRequest(role=ModelRole.GENERAL, prompt="hello")).model_id, "cheap-general"
        )


class StructuredOutputTests(ServerCase):
    def test_a_response_missing_a_required_key_is_rejected(self) -> None:
        _Handler.responses = [(200, _openai_payload('{"summary": "no verdict here"}'))]
        router = LlmRouter((openai_provider(self.base_url),))
        result = router.complete(
            RouteRequest(role=ModelRole.GENERAL, prompt="return a verdict", required_keys=("verdict",))
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.attempts[0].outcome, "invalid_output")

    def test_a_valid_structured_response_is_parsed(self) -> None:
        _Handler.responses = [(200, _openai_payload('{"verdict": "wait", "confidence": 0.4}'))]
        router = LlmRouter((openai_provider(self.base_url),))
        result = router.complete(
            RouteRequest(role=ModelRole.GENERAL, prompt="return a verdict", required_keys=("verdict",))
        )
        self.assertTrue(result.ok)
        self.assertEqual(json.loads(result.text or "{}")["verdict"], "wait")

    def test_non_json_output_is_rejected_rather_than_parsed_loosely(self) -> None:
        _Handler.responses = [(200, _openai_payload("verdict: wait"))]
        router = LlmRouter((openai_provider(self.base_url),))
        result = router.complete(
            RouteRequest(role=ModelRole.GENERAL, prompt="return a verdict", required_keys=("verdict",))
        )
        self.assertFalse(result.ok)


class AccountingTests(ServerCase):
    def test_usage_and_cost_are_recorded_from_the_response(self) -> None:
        _Handler.responses = [
            (200, _openai_payload("ok", prompt_tokens=1_000_000, completion_tokens=1_000_000))
        ]
        router = LlmRouter((openai_provider(self.base_url),))
        result = router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello", budget_usd=10.0))
        self.assertTrue(result.ok)
        self.assertEqual(result.usage.input_tokens, 1_000_000)
        self.assertAlmostEqual(result.usage.cost_usd, 3.0, places=6)
        self.assertAlmostEqual(router.ledger().cost_usd, 3.0, places=6)
        self.assertEqual(router.ledger().calls, 1)

    def test_a_failed_call_is_not_billed(self) -> None:
        _Handler.responses = [(500, {"error": "boom"})]
        router = LlmRouter((openai_provider(self.base_url),))
        router.complete(RouteRequest(role=ModelRole.GENERAL, prompt="hello"))
        self.assertEqual(router.ledger().calls, 0)
        self.assertEqual(router.ledger().cost_usd, 0.0)


class SecretHandlingTests(ServerCase):
    def test_the_key_is_absent_from_repr_and_snapshot(self) -> None:
        provider = openai_provider(self.base_url)
        self.assertNotIn(API_KEY, repr(provider))
        self.assertNotIn(API_KEY, json.dumps(provider.as_dict()))
        router = LlmRouter((provider,))
        self.assertNotIn(API_KEY, json.dumps(router.snapshot()))

    def test_a_base_url_that_is_not_http_is_refused(self) -> None:
        # A file:// base URL would turn a model call into a local file read.
        provider = ProviderSpec(
            "p",
            ProviderKind.OPENAI_COMPATIBLE,
            "file:///etc/passwd",
            API_KEY,
            models=(model("p", "m", {ModelRole.GENERAL}),),
        )
        with self.assertRaises(PermanentProviderError):
            providers.complete(provider, "m", RouteRequest(role=ModelRole.GENERAL, prompt="hello"))

    def test_the_anthropic_shape_is_supported(self) -> None:
        _Handler.responses = [(200, _anthropic_payload("from anthropic shape"))]
        provider = ProviderSpec(
            provider_id="claude",
            kind=ProviderKind.ANTHROPIC_COMPATIBLE,
            base_url=self.base_url,
            api_key=API_KEY,
            models=(model("claude", "claude-general", {ModelRole.SUPREME_REASONING}),),
        )
        router = LlmRouter((provider,))
        result = router.complete(RouteRequest(role=ModelRole.SUPREME_REASONING, prompt="hello"))
        self.assertTrue(result.ok)
        self.assertEqual(result.text, "from anthropic shape")
        sent = _Handler.requests[0]
        self.assertEqual(sent["path"], "/v1/messages")
        # HTTP header names are case-insensitive; urllib normalises the case it sends.
        headers = {name.lower(): value for name, value in sent["headers"].items()}
        self.assertEqual(headers["x-api-key"], API_KEY)


class ConfigurationTests(unittest.TestCase):
    def test_a_router_with_no_provider_is_refused(self) -> None:
        with self.assertRaises(LlmError):
            LlmRouter(())

    def test_duplicate_provider_ids_are_refused(self) -> None:
        first = ProviderSpec("dup", ProviderKind.OPENAI_COMPATIBLE, "http://localhost:1", API_KEY)
        second = ProviderSpec("dup", ProviderKind.OPENAI_COMPATIBLE, "http://localhost:2", API_KEY)
        with self.assertRaises(LlmError):
            LlmRouter((first, second))

    def test_a_model_that_names_another_provider_is_refused(self) -> None:
        with self.assertRaises(LlmError):
            ProviderSpec(
                "p",
                ProviderKind.OPENAI_COMPATIBLE,
                "http://localhost:1",
                API_KEY,
                models=(model("other", "m", {ModelRole.GENERAL}),),
            )

    def test_a_model_with_no_role_is_refused(self) -> None:
        with self.assertRaises(LlmError):
            ModelSpec("m", "p", frozenset(), 1000, 100, 0.0, 0.0)

    def test_providers_without_a_key_requirement_are_configured(self) -> None:
        provider = ProviderSpec(
            "local",
            ProviderKind.OPENAI_COMPATIBLE,
            "http://127.0.0.1:11434/v1",
            None,
            requires_key=False,
            models=(model("local", "llama", {ModelRole.LOCAL_PRIVATE}),),
        )
        self.assertTrue(provider.configured)
        self.assertIs(LlmRouter((provider,)).health("local"), Health.UNVERIFIED)

    def test_the_http_client_refuses_an_unconfigured_provider(self) -> None:
        provider = ProviderSpec(
            "p",
            ProviderKind.OPENAI_COMPATIBLE,
            "http://127.0.0.1:1",
            None,
            models=(model("p", "m", {ModelRole.GENERAL}),),
        )
        with self.assertRaises(PermanentProviderError):
            providers.complete(provider, "m", RouteRequest(role=ModelRole.GENERAL, prompt="hello"))


if __name__ == "__main__":
    unittest.main()


class ConfigurationFromEnvironmentTests(unittest.TestCase):
    def _env(self, **overrides: object) -> dict[str, str]:
        import json as _json

        payload = [
            {
                "provider_id": "openai",
                "kind": "openai_compatible",
                "base_url": "https://api.example.com/v1",
                "api_key_env": "OPENAI_KEY",
                "models": [
                    {
                        "model_id": "reasoner",
                        "roles": ["supreme_reasoning", "general"],
                        "context_window": 200000,
                        "max_output_tokens": 8192,
                        "input_cost_per_mtok": 1.25,
                        "output_cost_per_mtok": 10.0,
                    }
                ],
            }
        ]
        env = {"LLM_PROVIDERS": _json.dumps(payload), "OPENAI_KEY": "sk-from-env"}
        env.update({key: str(value) for key, value in overrides.items()})
        return env

    def test_an_absent_configuration_means_no_providers(self) -> None:
        from app.llm.config import providers_from_env

        self.assertEqual(providers_from_env({}), ())
        self.assertEqual(providers_from_env({"LLM_PROVIDERS": "  "}), ())

    def test_a_provider_reads_its_key_from_the_named_variable(self) -> None:
        from app.llm.config import providers_from_env

        providers = providers_from_env(self._env())
        self.assertEqual(len(providers), 1)
        self.assertTrue(providers[0].configured)
        self.assertIn(ModelRole.SUPREME_REASONING, providers[0].models[0].roles)

    def test_the_configuration_never_holds_the_secret(self) -> None:
        from app.llm.config import providers_from_env

        env = self._env()
        self.assertNotIn("sk-from-env", env["LLM_PROVIDERS"])
        self.assertNotIn("sk-from-env", json.dumps(providers_from_env(env)[0].as_dict()))

    def test_a_missing_key_variable_leaves_the_provider_unconfigured(self) -> None:
        from app.llm.config import providers_from_env

        env = self._env()
        env.pop("OPENAI_KEY")
        provider = providers_from_env(env)[0]
        self.assertFalse(provider.configured)
        self.assertIs(LlmRouter((provider,)).health("openai"), Health.UNCONFIGURED)

    def test_malformed_configuration_is_refused_loudly(self) -> None:
        from app.llm.config import providers_from_env

        with self.assertRaises(LlmError):
            providers_from_env({"LLM_PROVIDERS": "{not json"})
        with self.assertRaises(LlmError):
            providers_from_env({"LLM_PROVIDERS": '{"provider_id": "x"}'})
        with self.assertRaises(LlmError):
            providers_from_env({"LLM_PROVIDERS": '[{"provider_id": "x", "base_url": "u", "models": []}]'})

    def test_an_unknown_role_is_refused(self) -> None:
        from app.llm.config import providers_from_env

        env = self._env()
        payload = json.loads(env["LLM_PROVIDERS"])
        payload[0]["models"][0]["roles"] = ["wizardry"]
        env["LLM_PROVIDERS"] = json.dumps(payload)
        with self.assertRaises(LlmError):
            providers_from_env(env)
