"""What a model is for, what a provider is, and what a route decided."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class ModelRole(StrEnum):
    """The job a model is chosen to do, not the vendor it came from."""

    SUPREME_REASONING = "supreme_reasoning"
    GENERAL = "general"
    CODING = "coding"
    RESEARCH = "research"
    QUANTITATIVE = "quantitative"
    TRADING = "trading"
    VISION = "vision"
    SECURITY = "security"
    FAST = "fast"
    LOCAL_PRIVATE = "local_private"
    CRITIC = "critic"


class ProviderKind(StrEnum):
    OPENAI_COMPATIBLE = "openai_compatible"
    ANTHROPIC_COMPATIBLE = "anthropic_compatible"


class LatencyClass(StrEnum):
    FAST = "fast"
    STANDARD = "standard"
    SLOW = "slow"


class Health(StrEnum):
    """Derived from requests, never from configuration."""

    UNCONFIGURED = "unconfigured"
    UNVERIFIED = "unverified"
    AVAILABLE = "available"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"


class LlmError(ValueError):
    """A request could not be routed or completed."""


class TransientProviderError(LlmError):
    """Worth retrying: timeout, connection failure, 429 or 5xx."""


class PermanentProviderError(LlmError):
    """Not worth retrying with this provider: bad request, bad model, bad key."""


class AuthProviderError(PermanentProviderError):
    """The credential was rejected. The provider is unusable until it is fixed."""


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    provider_id: str
    roles: frozenset[ModelRole]
    context_window: int
    max_output_tokens: int
    input_cost_per_mtok: float
    output_cost_per_mtok: float
    latency: LatencyClass = LatencyClass.STANDARD
    structured_output: bool = True

    def __post_init__(self) -> None:
        if not self.model_id or not self.provider_id:
            raise LlmError("a model needs an id and a provider")
        if not self.roles:
            raise LlmError(f"{self.model_id} declares no role, so nothing can route to it")
        if self.context_window <= 0 or self.max_output_tokens <= 0:
            raise LlmError(f"{self.model_id} needs a positive context window and output limit")
        if self.input_cost_per_mtok < 0 or self.output_cost_per_mtok < 0:
            raise LlmError(f"{self.model_id} cannot have a negative price")

    def estimated_cost(self, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens / 1_000_000 * self.input_cost_per_mtok
            + output_tokens / 1_000_000 * self.output_cost_per_mtok
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "model_id": self.model_id,
            "provider_id": self.provider_id,
            "roles": sorted(role.value for role in self.roles),
            "context_window": self.context_window,
            "max_output_tokens": self.max_output_tokens,
            "input_cost_per_mtok": self.input_cost_per_mtok,
            "output_cost_per_mtok": self.output_cost_per_mtok,
            "latency": str(self.latency),
            "structured_output": self.structured_output,
        }


@dataclass(frozen=True)
class ProviderSpec:
    """A provider endpoint and its credential.

    ``api_key`` is excluded from ``repr`` and from ``as_dict`` so a traceback or a
    log line cannot leak it. Nothing in this package ever formats the key.
    """

    provider_id: str
    kind: ProviderKind
    base_url: str
    api_key: str | None = None
    timeout_seconds: float = 30.0
    max_retries: int = 2
    models: tuple[ModelSpec, ...] = field(default_factory=tuple)
    requires_key: bool = True

    def __post_init__(self) -> None:
        if not self.provider_id or not self.base_url:
            raise LlmError("a provider needs an id and a base URL")
        if self.timeout_seconds <= 0:
            raise LlmError("timeout_seconds must be positive")
        if self.max_retries < 0:
            raise LlmError("max_retries cannot be negative")
        for model in self.models:
            if model.provider_id != self.provider_id:
                raise LlmError(
                    f"{model.model_id} claims provider {model.provider_id}, not {self.provider_id}"
                )

    @property
    def configured(self) -> bool:
        """A key is present when one is required. This is not availability."""

        return not self.requires_key or bool(self.api_key)

    def __repr__(self) -> str:
        key = "set" if self.api_key else "absent"
        return (
            f"ProviderSpec(provider_id={self.provider_id!r}, kind={self.kind!r}, "
            f"base_url={self.base_url!r}, api_key=<{key}>, models={len(self.models)})"
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "kind": str(self.kind),
            "base_url": self.base_url,
            "api_key": "<set>" if self.api_key else None,
            "configured": self.configured,
            "models": [model.as_dict() for model in self.models],
        }


@dataclass(frozen=True)
class RouteRequest:
    """What the caller needs, stated in capability terms."""

    role: ModelRole
    prompt: str
    system: str | None = None
    max_output_tokens: int = 1024
    budget_usd: float = 0.25
    sensitive: bool = False
    required_keys: tuple[str, ...] = ()
    minimum_context: int = 0

    def __post_init__(self) -> None:
        if not self.prompt.strip():
            raise LlmError("a prompt is required")
        if self.max_output_tokens <= 0:
            raise LlmError("max_output_tokens must be positive")
        if self.budget_usd < 0:
            raise LlmError("budget_usd cannot be negative")


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cost_usd: float

    def as_dict(self) -> dict[str, object]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 6),
        }


@dataclass(frozen=True)
class Attempt:
    """One request to one provider. Recorded whether it worked or not."""

    provider_id: str
    model_id: str
    outcome: str
    latency_ms: int
    error: str | None = None
    status_code: int | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "outcome": self.outcome,
            "latency_ms": self.latency_ms,
            "error": self.error,
            "status_code": self.status_code,
        }


@dataclass(frozen=True)
class RouteDecision:
    """Which model answered, and which were refused before it."""

    model_id: str | None
    provider_id: str | None
    reason: str
    rejected: tuple[tuple[str, str], ...] = ()

    @property
    def routed(self) -> bool:
        return self.model_id is not None

    def as_dict(self) -> dict[str, object]:
        return {
            "model_id": self.model_id,
            "provider_id": self.provider_id,
            "reason": self.reason,
            "rejected": [{"model_id": model, "reason": reason} for model, reason in self.rejected],
        }


@dataclass(frozen=True)
class LlmResult:
    """The outcome of one routed call."""

    ok: bool
    text: str | None
    model_id: str | None
    provider_id: str | None
    usage: Usage | None
    attempts: tuple[Attempt, ...]
    decision: RouteDecision
    fallback_used: bool = False
    error: str | None = None
    data: dict[str, object] | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "text": self.text,
            "model_id": self.model_id,
            "provider_id": self.provider_id,
            "usage": None if self.usage is None else self.usage.as_dict(),
            "attempts": [attempt.as_dict() for attempt in self.attempts],
            "decision": self.decision.as_dict(),
            "fallback_used": self.fallback_used,
            "error": self.error,
            "data": self.data,
        }
