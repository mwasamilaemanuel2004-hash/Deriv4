"""AFIBD Parts 6, 8 and 11: contradiction adjudication, connector readiness, safe response.

Three checks that stop the two failure modes that cost the most in this domain: an agent that
is confidently wrong, and a connector that looks connected. The third - safe response - is the
only place where the system acts on its own, and it can only act downward.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

ZERO = Decimal("0")


class ReadinessError(ValueError):
    """A capability check or response request is malformed."""


# -- Part 6.3: contradiction detection ------------------------------------------------------


@dataclass(frozen=True)
class Recommendation:
    agent: str
    decision: str  # "trade" | "wait" | "exit" | "reduce"
    confidence: Decimal
    evidence_refs: tuple[str, ...]
    data_age_seconds: int

    def __post_init__(self) -> None:
        if not ZERO <= self.confidence <= Decimal("1"):
            raise ReadinessError("confidence must be between 0 and 1")
        if not self.agent.strip():
            raise ReadinessError("a recommendation needs an author")
        if self.data_age_seconds < 0:
            raise ReadinessError("data_age_seconds cannot be negative")


@dataclass(frozen=True)
class Adjudication:
    agreed: bool
    decision: str | None
    conflict: tuple[str, ...]
    evidence_gaps: tuple[str, ...]
    escalate: bool
    note: str

    def as_dict(self) -> dict[str, object]:
        return {
            "agreed": self.agreed,
            "decision": self.decision,
            "conflict": list(self.conflict),
            "evidence_gaps": list(self.evidence_gaps),
            "escalate": self.escalate,
            "note": self.note,
        }


def adjudicate(recommendations: tuple[Recommendation, ...], *, stale_after_seconds: int = 60) -> Adjudication:
    """Agreement is not evidence, and neither is a majority. Only evidence decides."""
    if not recommendations:
        raise ReadinessError("there is nothing to adjudicate")
    decisions = {item.decision for item in recommendations}
    gaps = [f"{item.agent} cites no evidence" for item in recommendations if not item.evidence_refs]
    gaps.extend(
        f"{item.agent} used data {item.data_age_seconds}s old"
        for item in recommendations
        if item.data_age_seconds > stale_after_seconds
    )
    if gaps:
        return Adjudication(
            False,
            None,
            tuple(sorted(decisions)),
            tuple(gaps),
            True,
            "an agent without fresh evidence cannot settle a disagreement",
        )
    if len(decisions) > 1:
        return Adjudication(
            False,
            None,
            tuple(sorted(decisions)),
            (),
            True,
            "agents disagree on evidence; Mother Brain decides after rechecking",
        )
    weakest = min(item.confidence for item in recommendations)
    if weakest < Decimal("0.5"):
        return Adjudication(False, None, (), (), True, f"agreement at confidence {weakest} is not agreement")
    return Adjudication(
        True, recommendations[0].decision, (), (), False, "agreement on cited, fresh evidence"
    )


# -- Part 8: connector readiness ------------------------------------------------------------


class ConnectorStatus(StrEnum):
    UNCONFIGURED = "unconfigured"
    UNVERIFIED = "unverified"
    READ_ONLY = "read_only"
    TRADE_READY = "trade_ready"
    DEGRADED = "degraded"
    DISCONNECTED = "disconnected"


@dataclass(frozen=True)
class ConnectorChecks:
    """Fifteen independent checks. A pass on one says nothing about the next."""

    dns: bool = False
    api_available: bool = False
    authenticated: bool = False
    market_data: bool = False
    historical_data: bool = False
    account_data: bool = False
    positions_synced: bool = False
    order_submit: bool = False
    order_modify: bool = False
    order_cancel: bool = False
    rate_limits_handled: bool = False
    reconnects: bool = False
    error_recovery: bool = False
    permissions_correct: bool = False
    security_config: bool = False
    verified_at: datetime | None = None

    def missing(self) -> tuple[str, ...]:
        return tuple(
            name
            for name in (
                "dns",
                "api_available",
                "authenticated",
                "market_data",
                "historical_data",
                "account_data",
                "positions_synced",
                "order_submit",
                "order_modify",
                "order_cancel",
                "rate_limits_handled",
                "reconnects",
                "error_recovery",
                "permissions_correct",
                "security_config",
            )
            if not getattr(self, name)
        )

    def status(self, *, trading_enabled: bool, degraded: bool = False) -> ConnectorStatus:
        """Authentication is not readiness. Trading needs every check, and permission."""
        if not self.dns or not self.api_available:
            return ConnectorStatus.DISCONNECTED
        if not self.authenticated:
            return ConnectorStatus.UNVERIFIED
        if degraded:
            return ConnectorStatus.DEGRADED
        if self.missing():
            return ConnectorStatus.READ_ONLY
        return ConnectorStatus.TRADE_READY if trading_enabled else ConnectorStatus.READ_ONLY

    def report(self, *, trading_enabled: bool, degraded: bool = False) -> dict[str, object]:
        passed = 15 - len(self.missing())
        return {
            "status": self.status(trading_enabled=trading_enabled, degraded=degraded).value,
            "checks_passed": passed,
            "checks_total": 15,
            "missing": list(self.missing()),
            "note": "trading_enabled is a deployment decision, not a verification result",
        }


# -- Part 11: safe automatic response -------------------------------------------------------


class ResponseAction(StrEnum):
    MONITOR = "monitor"
    PAUSE_STRATEGY = "pause_strategy"
    BLOCK_NEW_ORDERS = "block_new_orders"
    DISCONNECT_SESSION = "disconnect_session"
    RECONNECT_FEED = "reconnect_feed"
    RESTART_WORKER = "restart_worker"
    RECONCILE_STATE = "reconcile_state"
    OBSERVATION_MODE = "observation_mode"
    GENERATE_REPORT = "generate_report"


#: Never automated, at any confidence, in any state.
REFUSED_ACTIONS: frozenset[str] = frozenset(
    {
        "increase_risk",
        "increase_leverage",
        "override_kill_switch",
        "enable_live_trading",
        "change_permissions",
        "deploy_unvalidated_model",
        "modify_production_code",
        "retry_order",
    }
)


@dataclass(frozen=True)
class ResponsePlan:
    actions: tuple[ResponseAction, ...]
    blocked_reason: str | None
    reconcile_before_new_order: bool
    requires_human: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "actions": [action.value for action in self.actions],
            "blocked_reason": self.blocked_reason,
            "reconcile_before_new_order": self.reconcile_before_new_order,
            "requires_human": self.requires_human,
        }


def plan_response(
    *, diagnosis_kind: str, execution_state_uncertain: bool = False, kill_switch_active: bool = False
) -> ResponsePlan:
    """Choose only downward actions. An uncertain fill is reconciled before anything else."""
    if kill_switch_active and execution_state_uncertain:
        return ResponsePlan(
            (ResponseAction.RECONCILE_STATE, ResponseAction.OBSERVATION_MODE),
            "kill switch active and execution state uncertain",
            True,
            True,
        )
    table = {
        "normal_expected_loss": ((ResponseAction.MONITOR,), False, False),
        "market_regime_mismatch": (
            (ResponseAction.BLOCK_NEW_ORDERS, ResponseAction.GENERATE_REPORT),
            False,
            False,
        ),
        "strategy_degradation": (
            (ResponseAction.PAUSE_STRATEGY, ResponseAction.GENERATE_REPORT),
            False,
            True,
        ),
        "execution_failure": ((ResponseAction.RECONCILE_STATE, ResponseAction.BLOCK_NEW_ORDERS), True, False),
        "data_failure": ((ResponseAction.BLOCK_NEW_ORDERS, ResponseAction.RECONNECT_FEED), False, False),
        "ai_reasoning_failure": (
            (ResponseAction.OBSERVATION_MODE, ResponseAction.GENERATE_REPORT),
            False,
            True,
        ),
        "risk_breach": ((ResponseAction.BLOCK_NEW_ORDERS, ResponseAction.OBSERVATION_MODE), False, True),
        "infrastructure_failure": (
            (ResponseAction.RESTART_WORKER, ResponseAction.RECONCILE_STATE, ResponseAction.GENERATE_REPORT),
            False,
            False,
        ),
        "undetermined": ((ResponseAction.OBSERVATION_MODE, ResponseAction.GENERATE_REPORT), False, True),
    }
    actions, reconcile, human = table.get(
        diagnosis_kind, ((ResponseAction.OBSERVATION_MODE, ResponseAction.GENERATE_REPORT), False, True)
    )
    if execution_state_uncertain and ResponseAction.RECONCILE_STATE not in actions:
        actions = (ResponseAction.RECONCILE_STATE, *actions)
        reconcile = True
    return ResponsePlan(tuple(actions), None, reconcile, human)


def execute(plan: ResponsePlan, *, available: frozenset[str]) -> tuple[str, ...]:
    """Apply only what the deployment actually offers; never silently skip a needed step."""
    if REFUSED_ACTIONS.intersection(action.value for action in plan.actions):
        raise ReadinessError("a response plan proposed a refused action")  # pragma: no cover
    applied = tuple(action.value for action in plan.actions if action.value in available)
    missing = tuple(action.value for action in plan.actions if action.value not in available)
    if missing:
        raise ReadinessError(
            f"cannot execute {', '.join(missing)}; escalate to a human rather than report success"
        )
    return applied
