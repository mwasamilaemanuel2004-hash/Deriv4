"""Routing by declared capability, with no invented availability.

A model appears as selectable only when it is both declared capable of the task and actually
configured. An unconfigured model is listed with the reason it cannot be used, because a router
that silently falls back to a model nobody configured produces confident answers from nowhere.
Execution is injected: this module never claims a provider responded.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum


class RouterError(ValueError):
    """The routing request is malformed."""


class NoModelAvailable(RouterError):
    """No configured model can serve the task. It lists what was considered and why not."""

    def __init__(self, task: str, considered: list[tuple[str, str]]) -> None:
        detail = "; ".join(f"{name}: {reason}" for name, reason in considered) or "none declared"
        super().__init__(f"no available model for {task}: {detail}")
        self.considered = tuple(considered)


class TaskKind(StrEnum):
    CODING = "coding"
    REASONING = "reasoning"
    RESEARCH = "research"
    QUANT = "quant"
    TRADING = "trading"
    VISION = "vision"
    SECURITY = "security"
    FAST = "fast"


@dataclass(frozen=True)
class ModelSpec:
    name: str
    provider: str
    capabilities: frozenset[TaskKind]
    context_window: int
    cost_per_1k_input: float
    cost_per_1k_output: float
    requires_env: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        if self.context_window <= 0:
            raise RouterError(f"{self.name}: context_window must be positive")
        if self.cost_per_1k_input < 0 or self.cost_per_1k_output < 0:
            raise RouterError(f"{self.name}: cost cannot be negative")

    @property
    def configured(self) -> bool:
        """A declared credential is not a verified one, but it is the only local signal."""
        return not self.requires_env or bool(os.environ.get(self.requires_env, "").strip())

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "provider": self.provider,
            "capabilities": sorted(kind.value for kind in self.capabilities),
            "context_window": self.context_window,
            "cost_per_1k_input": self.cost_per_1k_input,
            "cost_per_1k_output": self.cost_per_1k_output,
            "configured": self.configured,
            "requires_env": self.requires_env or None,
            "notes": self.notes,
            "verified": False,
        }


DEFAULT_MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        "gpt-class-reasoning",
        "openai",
        frozenset({TaskKind.REASONING, TaskKind.CODING, TaskKind.RESEARCH, TaskKind.QUANT, TaskKind.TRADING}),
        128_000,
        0.005,
        0.015,
        "OPENAI_API_KEY",
        "declared capability, no request made from this module",
    ),
    ModelSpec(
        "claude-class-reasoning",
        "anthropic",
        frozenset({TaskKind.REASONING, TaskKind.RESEARCH, TaskKind.SECURITY}),
        200_000,
        0.003,
        0.015,
        "ANTHROPIC_API_KEY",
        "declared capability",
    ),
    ModelSpec(
        "local-fast",
        "local",
        frozenset({TaskKind.FAST, TaskKind.CODING}),
        8_192,
        0.0,
        0.0,
        "",
        "local runtime declared; availability depends on the host having weights",
    ),
)


@dataclass
class Health:
    successes: int = 0
    failures: int = 0
    latency_ms_total: float = 0.0
    cost_total: float = 0.0

    @property
    def attempts(self) -> int:
        return self.successes + self.failures

    @property
    def failure_rate(self) -> float:
        return 0.0 if not self.attempts else self.failures / self.attempts

    @property
    def mean_latency_ms(self) -> float:
        return 0.0 if not self.attempts else self.latency_ms_total / self.attempts

    def as_dict(self) -> dict[str, object]:
        return {
            "successes": self.successes,
            "failures": self.failures,
            "failure_rate": round(self.failure_rate, 4),
            "mean_latency_ms": round(self.mean_latency_ms, 1),
            "cost_total": round(self.cost_total, 6),
        }


@dataclass
class Router:
    models: tuple[ModelSpec, ...] = DEFAULT_MODELS
    health: dict[str, Health] = field(default_factory=dict)
    max_failure_rate: float = 0.5

    def registry(self) -> list[dict[str, object]]:
        return [
            {**model.as_dict(), "health": self.health.get(model.name, Health()).as_dict()}
            for model in self.models
        ]

    def health_for(self, name: str) -> Health:
        return self.health.setdefault(name, Health())

    def degraded(self, name: str) -> bool:
        health = self.health.get(name)
        return bool(health and health.attempts >= 3 and health.failure_rate > self.max_failure_rate)

    def candidates(
        self, task: TaskKind, *, needs_context: int = 0, max_cost_per_1k: float | None = None
    ) -> list[ModelSpec]:
        """Every model that could serve the task, cheapest first. Unusable ones are excluded."""
        usable = [
            model
            for model in self.models
            if task in model.capabilities
            and model.configured
            and model.context_window >= needs_context
            and not self.degraded(model.name)
            and (max_cost_per_1k is None or model.cost_per_1k_input <= max_cost_per_1k)
        ]
        return sorted(
            usable, key=lambda model: (model.cost_per_1k_input, model.cost_per_1k_output, model.name)
        )

    def select(
        self, task: TaskKind, *, needs_context: int = 0, max_cost_per_1k: float | None = None
    ) -> ModelSpec:
        usable = self.candidates(task, needs_context=needs_context, max_cost_per_1k=max_cost_per_1k)
        if usable:
            return usable[0]
        considered = []
        for model in self.models:
            if task not in model.capabilities:
                considered.append((model.name, "does not declare this task"))
            elif not model.configured:
                considered.append((model.name, f"missing {model.requires_env}"))
            elif model.context_window < needs_context:
                considered.append((model.name, "context too small"))
            elif self.degraded(model.name):
                considered.append((model.name, "degraded by recent failures"))
            else:
                considered.append((model.name, "above the cost ceiling"))
        raise NoModelAvailable(task.value, considered)

    def call(
        self,
        task: TaskKind,
        prompt: str,
        *,
        invoke: Callable[[ModelSpec, str], str],
        needs_context: int = 0,
        max_cost_per_1k: float | None = None,
        estimated_output_tokens: int = 500,
    ) -> dict[str, object]:
        """Select, invoke, record. Failures are recorded and re-raised, never smoothed over."""
        model = self.select(task, needs_context=needs_context, max_cost_per_1k=max_cost_per_1k)
        health = self.health_for(model.name)
        started = _now_ms()
        try:
            text = invoke(model, prompt)
        except Exception:
            health.failures += 1
            raise
        health.successes += 1
        health.latency_ms_total += _now_ms() - started
        health.cost_total += (estimated_output_tokens / 1000) * model.cost_per_1k_output
        return {"model": model.name, "provider": model.provider, "output": text, "health": health.as_dict()}


def _now_ms() -> float:
    import time

    return time.perf_counter() * 1000
