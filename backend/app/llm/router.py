"""One router for every department: selection, verification, fallback, accounting.

Selection is deterministic and explainable. Each candidate is rejected with a stated
reason, so "why did it use that model" has an answer that is not a guess.

Health is evidence, not configuration:

* ``UNCONFIGURED`` — no credential; no request is ever attempted.
* ``UNVERIFIED`` — configured, but no successful request has been observed, or the
  last success is older than ``health_ttl_seconds``. A key on its own never makes a
  provider available.
* ``AVAILABLE`` — a request succeeded within the TTL.
* ``DEGRADED`` — a transient failure after a success, still inside the TTL.
* ``UNAVAILABLE`` — the credential was rejected, or a non-transient failure occurred.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime

from app.llm import providers
from app.llm.contracts import (
    Attempt,
    AuthProviderError,
    Health,
    LlmError,
    LlmResult,
    ModelRole,
    ModelSpec,
    PermanentProviderError,
    ProviderSpec,
    RouteDecision,
    RouteRequest,
    TransientProviderError,
    Usage,
)

#: How long a successful request keeps a provider ``AVAILABLE``.
DEFAULT_HEALTH_TTL_SECONDS = 900.0

#: Latency preference used only to break ties between equally priced candidates.
_LATENCY_ORDER = {"fast": 0, "standard": 1, "slow": 2}


@dataclass
class _State:
    last_success: float | None = None
    last_success_wall: str | None = None
    last_failure: str | None = None
    last_failure_after_success: bool = False
    successes: int = 0
    failures: int = 0
    unavailable: bool = False


@dataclass(frozen=True)
class Ledger:
    """Spend accumulated by this router instance."""

    calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float

    def as_dict(self) -> dict[str, object]:
        return {
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 6),
        }


class LlmRouter:
    def __init__(
        self,
        providers_: tuple[ProviderSpec, ...],
        *,
        health_ttl_seconds: float = DEFAULT_HEALTH_TTL_SECONDS,
        clock: object | None = None,
    ) -> None:
        if not providers_:
            raise LlmError("a router needs at least one provider")
        seen: set[str] = set()
        for provider in providers_:
            if provider.provider_id in seen:
                raise LlmError(f"duplicate provider id {provider.provider_id}")
            seen.add(provider.provider_id)
        self._providers = {provider.provider_id: provider for provider in providers_}
        self._models = tuple(model for provider in providers_ for model in provider.models)
        self._state: dict[str, _State] = {provider.provider_id: _State() for provider in providers_}
        self._ttl = health_ttl_seconds
        self._clock = clock or time.monotonic
        self._calls = 0
        self._input_tokens = 0
        self._output_tokens = 0
        self._cost = 0.0
        self._attempts: list[Attempt] = []

    # -- introspection -----------------------------------------------------

    def health(self, provider_id: str) -> Health:
        provider = self._providers.get(provider_id)
        if provider is None:
            raise LlmError(f"unknown provider {provider_id}")
        state = self._state[provider_id]
        if not provider.configured:
            return Health.UNCONFIGURED
        if state.unavailable:
            return Health.UNAVAILABLE
        if state.last_success is None:
            return Health.DEGRADED if state.last_failure else Health.UNVERIFIED
        if self._now() - state.last_success > self._ttl:
            return Health.UNVERIFIED
        return (
            Health.DEGRADED if state.last_failure and state.last_failure_after_success else Health.AVAILABLE
        )

    def snapshot(self) -> dict[str, object]:
        """A truthful status page: what exists, what was verified, what was spent."""

        return {
            "providers": [
                {
                    **provider.as_dict(),
                    "health": str(self.health(provider.provider_id)),
                    "last_success": self._state[provider.provider_id].last_success_wall,
                    "last_failure": self._state[provider.provider_id].last_failure,
                    "successes": self._state[provider.provider_id].successes,
                    "failures": self._state[provider.provider_id].failures,
                }
                for provider in self._providers.values()
            ],
            "ledger": self.ledger().as_dict(),
            "attempts": [attempt.as_dict() for attempt in self._attempts[-50:]],
            "available_models": [
                model.model_id
                for model in self._models
                if self.health(model.provider_id) in (Health.AVAILABLE, Health.DEGRADED)
            ],
        }

    def ledger(self) -> Ledger:
        return Ledger(
            calls=self._calls,
            input_tokens=self._input_tokens,
            output_tokens=self._output_tokens,
            cost_usd=self._cost,
        )

    def _now(self) -> float:
        clock = self._clock
        return float(clock() if callable(clock) else time.monotonic())

    # -- selection ---------------------------------------------------------

    def candidates(self, request: RouteRequest) -> tuple[tuple[ModelSpec, ...], tuple[tuple[str, str], ...]]:
        """Models that could serve ``request``, best first, and why others were not."""
        prompt_tokens = max(1, (len(request.prompt) + len(request.system or "")) // 4)
        rejected: list[tuple[str, str]] = []
        viable: list[tuple[float, int, ModelSpec]] = []
        for model in self._models:
            if request.role not in model.roles:
                rejected.append((model.model_id, f"does not declare role {request.role}"))
                continue
            if request.sensitive and ModelRole.LOCAL_PRIVATE not in model.roles:
                rejected.append((model.model_id, "request is sensitive and the model is not local/private"))
                continue
            if request.required_keys and not model.structured_output:
                rejected.append(
                    (model.model_id, "structured output was required but the model cannot emit it")
                )
                continue
            needed = prompt_tokens + request.max_output_tokens
            if model.context_window < max(needed, request.minimum_context):
                rejected.append(
                    (
                        model.model_id,
                        f"context window {model.context_window} is below the {needed} tokens needed",
                    )
                )
                continue
            if request.max_output_tokens > model.max_output_tokens:
                rejected.append(
                    (
                        model.model_id,
                        f"output limit {model.max_output_tokens} is below the {request.max_output_tokens} asked for",
                    )
                )
                continue
            estimate = model.estimated_cost(prompt_tokens, request.max_output_tokens)
            if estimate > request.budget_usd:
                rejected.append(
                    (
                        model.model_id,
                        f"estimated ${estimate:.4f} exceeds the ${request.budget_usd:.4f} budget",
                    )
                )
                continue
            health = self.health(model.provider_id)
            if health is Health.UNCONFIGURED:
                rejected.append((model.model_id, f"provider {model.provider_id} has no credential"))
                continue
            if health is Health.UNAVAILABLE:
                rejected.append((model.model_id, f"provider {model.provider_id} is unavailable"))
                continue
            viable.append((estimate, _LATENCY_ORDER[str(model.latency)], model))
        viable.sort(key=lambda item: (item[0], item[1], item[2].model_id))
        return tuple(model for _, _, model in viable), tuple(rejected)

    def decide(self, request: RouteRequest) -> RouteDecision:
        models, rejected = self.candidates(request)
        if not models:
            return RouteDecision(
                model_id=None,
                provider_id=None,
                reason="no model satisfies the role, budget, context and privacy requirements",
                rejected=rejected,
            )
        best = models[0]
        return RouteDecision(
            model_id=best.model_id,
            provider_id=best.provider_id,
            reason=(
                f"{best.model_id} is the cheapest candidate that declares {request.role} and fits the "
                f"context, budget and privacy requirements"
            ),
            rejected=rejected,
        )

    # -- execution ---------------------------------------------------------

    def complete(self, request: RouteRequest) -> LlmResult:
        """Route, call, verify, fall back, and account. Never raises for provider faults."""
        models, rejected = self.candidates(request)
        decision = self.decide(request)
        if not models:
            return LlmResult(
                ok=False,
                text=None,
                model_id=None,
                provider_id=None,
                usage=None,
                attempts=(),
                decision=decision,
                error=decision.reason,
            )

        attempts: list[Attempt] = []
        for position, model in enumerate(models):
            provider = self._providers[model.provider_id]
            result, model_attempts = self._call(provider, model, request)
            attempts.extend(model_attempts)
            self._attempts.extend(model_attempts)
            if result is None:
                continue
            text, usage = result
            self._calls += 1
            self._input_tokens += usage.input_tokens
            self._output_tokens += usage.output_tokens
            self._cost += usage.cost_usd
            return LlmResult(
                ok=True,
                text=text,
                model_id=model.model_id,
                provider_id=model.provider_id,
                usage=usage,
                attempts=tuple(attempts),
                decision=decision,
                fallback_used=position > 0,
            )
        return LlmResult(
            ok=False,
            text=None,
            model_id=None,
            provider_id=None,
            usage=None,
            attempts=tuple(attempts),
            decision=decision,
            fallback_used=len(models) > 1,
            error="every candidate failed",
        )

    def _call(
        self, provider: ProviderSpec, model: ModelSpec, request: RouteRequest
    ) -> tuple[tuple[str, Usage] | None, list[Attempt]]:
        state = self._state[provider.provider_id]
        attempts: list[Attempt] = []
        for attempt_number in range(provider.max_retries + 1):
            try:
                completion = providers.complete(provider, model.model_id, request)
            except AuthProviderError as error:
                state.unavailable = True
                state.failures += 1
                state.last_failure = str(error)
                attempts.append(
                    Attempt(provider.provider_id, model.model_id, "auth_failed", 0, str(error), 401)
                )
                return None, attempts
            except TransientProviderError as error:
                state.failures += 1
                state.last_failure = str(error)
                state.last_failure_after_success = state.last_success is not None
                attempts.append(Attempt(provider.provider_id, model.model_id, "transient", 0, str(error)))
                if attempt_number < provider.max_retries:
                    continue
                return None, attempts
            except PermanentProviderError as error:
                state.failures += 1
                state.last_failure = str(error)
                state.last_failure_after_success = state.last_success is not None
                attempts.append(Attempt(provider.provider_id, model.model_id, "rejected", 0, str(error)))
                return None, attempts

            payload: dict[str, object] | None = None
            if request.required_keys:
                payload = _structured(completion.text, request.required_keys)
                if payload is None:
                    state.failures += 1
                    state.last_failure = "the response did not satisfy the required keys"
                    attempts.append(
                        Attempt(
                            provider.provider_id,
                            model.model_id,
                            "invalid_output",
                            completion.latency_ms,
                            state.last_failure,
                            completion.status_code,
                        )
                    )
                    return None, attempts

            state.last_success = self._now()
            state.last_success_wall = datetime.now(UTC).isoformat()
            state.successes += 1
            state.last_failure = None
            state.last_failure_after_success = False
            attempts.append(
                Attempt(
                    provider.provider_id,
                    model.model_id,
                    "succeeded",
                    completion.latency_ms,
                    None,
                    completion.status_code,
                )
            )
            usage = Usage(
                input_tokens=completion.input_tokens,
                output_tokens=completion.output_tokens,
                cost_usd=model.estimated_cost(completion.input_tokens, completion.output_tokens),
            )
            return (completion.text, usage), attempts
        return None, attempts


def _structured(text: str, required_keys: tuple[str, ...]) -> dict[str, object] | None:
    """Parse JSON and check the keys the caller asked for. ``None`` means invalid."""
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    missing = [key for key in required_keys if key not in payload]
    return None if missing else payload
