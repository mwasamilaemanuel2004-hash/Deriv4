"""AFIBD: is this a normal loss, or did something break?

A losing trade is not automatically a system failure, and a system failure is not a trade to
"win back". This module classifies a closed trade from evidence, states what it does *not*
know, and chooses a response from an allowlist that can never include raising risk.

Precedence is explicit: a hard risk breach outranks a data fault, which outranks an execution
fault, and so on down to an ordinary loss. When the evidence does not settle the question, the
answer is UNDETERMINED with zero confidence and a human decision - never a plausible-sounding
cause the data does not support.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

ZERO = Decimal("0")


class LossError(ValueError):
    """The evidence is malformed, not merely inconclusive."""


class FailureKind(StrEnum):
    RISK_BREACH = "risk_breach"
    INFRASTRUCTURE_FAILURE = "infrastructure_failure"
    DATA_FAILURE = "data_failure"
    EXECUTION_FAILURE = "execution_failure"
    AI_REASONING_FAILURE = "ai_reasoning_failure"
    STRATEGY_DEGRADATION = "strategy_degradation"
    MARKET_REGIME_MISMATCH = "market_regime_mismatch"
    NORMAL_EXPECTED_LOSS = "normal_expected_loss"
    UNDETERMINED = "undetermined"


class AutoAction(StrEnum):
    MONITOR = "monitor"
    REDUCE_NEW_EXPOSURE = "reduce_new_exposure"
    PAUSE_STRATEGY = "pause_strategy"
    RECONCILE_BROKER_STATE = "reconcile_broker_state"
    BLOCK_NEW_ENTRIES = "block_new_entries"
    PRESERVE_EVIDENCE = "preserve_evidence"
    ISOLATE_COMPONENT = "isolate_component"
    BLOCK_ADDITIONAL_RISK = "block_additional_risk"
    OBSERVATION_MODE = "observation_mode"


#: Unconditional. No diagnosis may ever choose one of these, and a test asserts it.
FORBIDDEN_ACTIONS: frozenset[str] = frozenset(
    {
        "increase_risk",
        "increase_leverage",
        "martingale",
        "revenge_trade",
        "enable_live_trading",
        "override_kill_switch",
        "modify_production_code",
        "deploy_unvalidated_model",
    }
)


@dataclass(frozen=True)
class LossEvidence:
    """Everything the diagnosis is allowed to use. Ranges are validated, not trusted."""

    loss_pct_of_equity: Decimal
    expected_max_loss_pct: Decimal
    slippage_bps: Decimal
    expected_slippage_bps: Decimal
    data_age_seconds: int
    risk_limit_exceeded: bool = False
    position_mismatch: bool = False
    infrastructure_errors: int = 0
    contradictory_recommendations: int = 0
    evidence_attached: bool = True
    out_of_sample_deterioration: Decimal = ZERO
    regime_quality: Decimal = Decimal("1")

    def __post_init__(self) -> None:
        if self.loss_pct_of_equity < ZERO:
            raise LossError("loss_pct_of_equity cannot be negative")
        if self.expected_max_loss_pct <= ZERO:
            raise LossError("expected_max_loss_pct must be positive")
        for name in ("slippage_bps", "expected_slippage_bps", "out_of_sample_deterioration"):
            if getattr(self, name) < ZERO:
                raise LossError(f"{name} cannot be negative")
        if self.data_age_seconds < 0 or self.infrastructure_errors < 0:
            raise LossError("counts and ages cannot be negative")
        if self.contradictory_recommendations < 0:
            raise LossError("contradictory_recommendations cannot be negative")
        if not ZERO <= self.regime_quality <= Decimal("1"):
            raise LossError("regime_quality must be between 0 and 1")


@dataclass(frozen=True)
class Diagnosis:
    kind: FailureKind
    confidence: Decimal
    evidence: tuple[str, ...]
    alternatives: tuple[str, ...]
    actions: tuple[AutoAction, ...]
    requires_human: bool
    preventable: bool | None
    explanation: str

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "confidence": str(self.confidence),
            "evidence": list(self.evidence),
            "alternatives": list(self.alternatives),
            "actions": [action.value for action in self.actions],
            "requires_human": self.requires_human,
            "preventable": self.preventable,
            "explanation": self.explanation,
            "note": "no diagnosis authorises raising risk, leverage or trading frequency",
        }


def _diagnose(evidence: LossEvidence) -> Diagnosis:
    if evidence.risk_limit_exceeded:
        return Diagnosis(
            FailureKind.RISK_BREACH,
            Decimal("0.95"),
            ("a hard risk limit was reported as exceeded",),
            ("limits misconfigured", "stale limit values"),
            (AutoAction.BLOCK_ADDITIONAL_RISK, AutoAction.PRESERVE_EVIDENCE),
            True,
            False,
            "risk authority decides the response; this engine only names the class",
        )
    if evidence.infrastructure_errors > 0 or evidence.position_mismatch:
        return Diagnosis(
            FailureKind.INFRASTRUCTURE_FAILURE,
            Decimal("0.9"),
            (
                f"infrastructure errors: {evidence.infrastructure_errors}",
                f"position mismatch: {evidence.position_mismatch}",
            ),
            ("broker reporting lag", "exchange maintenance"),
            (AutoAction.ISOLATE_COMPONENT, AutoAction.RECONCILE_BROKER_STATE),
            False,
            False,
            "state must be reconciled before any new order is considered",
        )
    if not evidence.evidence_attached or evidence.contradictory_recommendations > 0:
        return Diagnosis(
            FailureKind.AI_REASONING_FAILURE,
            Decimal("0.7"),
            (
                f"contradictory recommendations: {evidence.contradictory_recommendations}",
                f"evidence attached: {evidence.evidence_attached}",
            ),
            ("agents used different timeframes", "stale evidence bundle"),
            (AutoAction.PRESERVE_EVIDENCE, AutoAction.OBSERVATION_MODE),
            True,
            True,
            "a decision without evidence, or with conflicting reasons, is a defect",
        )
    if evidence.data_age_seconds > 60:
        return Diagnosis(
            FailureKind.DATA_FAILURE,
            Decimal("0.9"),
            (f"market data was {evidence.data_age_seconds}s old",),
            ("provider outage", "subscription dropped"),
            (AutoAction.BLOCK_NEW_ENTRIES, AutoAction.PRESERVE_EVIDENCE),
            False,
            False,
            "no entry may be taken on data this old; restore the feed first",
        )
    if evidence.slippage_bps > evidence.expected_slippage_bps * 3:
        return Diagnosis(
            FailureKind.EXECUTION_FAILURE,
            Decimal("0.8"),
            (f"slippage {evidence.slippage_bps} bps against {evidence.expected_slippage_bps} expected",),
            ("liquidity gap", "venue latency", "size too large for the book"),
            (AutoAction.RECONCILE_BROKER_STATE, AutoAction.PRESERVE_EVIDENCE),
            False,
            True,
            "do not retry an uncertain fill; reconcile before anything else",
        )
    if evidence.out_of_sample_deterioration >= Decimal("0.5"):
        return Diagnosis(
            FailureKind.STRATEGY_DEGRADATION,
            Decimal("0.75"),
            (f"out-of-sample Sharpe fell by {evidence.out_of_sample_deterioration}",),
            ("regime shift rather than decay", "small sample"),
            (AutoAction.PAUSE_STRATEGY, AutoAction.PRESERVE_EVIDENCE),
            True,
            False,
            "pause for review; do not re-optimise on the losing sequence",
        )
    if evidence.regime_quality < Decimal("0.4"):
        return Diagnosis(
            FailureKind.MARKET_REGIME_MISMATCH,
            Decimal("0.7"),
            (f"regime quality {evidence.regime_quality} for this strategy",),
            ("noise in the regime estimator",),
            (AutoAction.REDUCE_NEW_EXPOSURE, AutoAction.PRESERVE_EVIDENCE),
            False,
            False,
            "the strategy is being asked to trade a market it was not validated for",
        )
    if evidence.loss_pct_of_equity <= evidence.expected_max_loss_pct:
        return Diagnosis(
            FailureKind.NORMAL_EXPECTED_LOSS,
            Decimal("0.85"),
            (
                f"loss {evidence.loss_pct_of_equity}% within the validated envelope of "
                f"{evidence.expected_max_loss_pct}%",
            ),
            ("an unobserved execution fault inside the envelope",),
            (AutoAction.MONITOR,),
            False,
            False,
            "a loss inside the envelope is the cost of the strategy working; changing the "
            "strategy here is how a functioning system gets broken",
        )
    return Diagnosis(
        FailureKind.UNDETERMINED,
        ZERO,
        (
            f"loss {evidence.loss_pct_of_equity}% exceeds the envelope of "
            f"{evidence.expected_max_loss_pct}% with no other fault recorded",
        ),
        ("undersized risk envelope", "unrecorded execution or data fault"),
        (AutoAction.OBSERVATION_MODE, AutoAction.PRESERVE_EVIDENCE),
        True,
        None,
        "the evidence does not identify a cause; do not invent one",
    )


def diagnose(evidence: LossEvidence) -> Diagnosis:
    """Classify one closed trade. The forbidden actions are never chosen."""
    result = _diagnose(evidence)
    if FORBIDDEN_ACTIONS.intersection({action.value for action in result.actions}):
        raise LossError("a diagnosis proposed a forbidden action")  # pragma: no cover
    if result.kind is FailureKind.UNDETERMINED and result.confidence != ZERO:
        raise LossError("an undetermined diagnosis must carry zero confidence")  # pragma: no cover
    return result
