"""AFIBD Parts 4, 7 and 10: incident reports, lessons and accountability.

Three questions this module answers with the same discipline as the loss engine:

* What exactly is this incident? (a complete report, not a log line)
* May we change anything because of it? (only with a reproducible test and an approval)
* Is this agent or strategy still allowed to act? (a scorecard, not a feeling)

The rules that matter: one loss never justifies retraining, activity is never a virtue, and a
lesson without a test is an opinion.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

ZERO = Decimal("0")


class GovernanceError(ValueError):
    """The record is incomplete or the request is not allowed."""


class RecoveryStatus(StrEnum):
    DETECTED = "detected"
    RESPONDED = "responded"
    RECONCILED = "reconciled"
    VERIFIED = "verified"
    UNRESOLVED = "unresolved"


@dataclass(frozen=True)
class IncidentReport:
    incident_key: str
    component: str
    severity: str
    detected_at: datetime
    observed: str
    expected: str
    root_cause: str | None
    confidence: Decimal
    evidence: tuple[str, ...]
    alternatives: tuple[str, ...]
    immediate_response: tuple[str, ...]
    corrective_action: str | None = None
    preventive_action: str | None = None
    test_results: str | None = None
    recovery_status: RecoveryStatus = RecoveryStatus.DETECTED

    def __post_init__(self) -> None:
        if not self.incident_key.strip() or not self.component.strip():
            raise GovernanceError("an incident needs a key and a component")
        if self.detected_at.tzinfo is None:
            raise GovernanceError("detected_at must be timezone-aware")
        if not ZERO <= self.confidence <= Decimal("1"):
            raise GovernanceError("confidence must be between 0 and 1")
        if not self.evidence:
            raise GovernanceError("an incident report needs evidence")
        if self.root_cause is None and self.confidence != ZERO:
            raise GovernanceError("an unknown root cause must carry zero confidence")

    def complete(self) -> bool:
        return all(
            (
                self.root_cause,
                self.corrective_action,
                self.preventive_action,
                self.test_results,
                self.recovery_status is RecoveryStatus.VERIFIED,
            )
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "incident_id": self.incident_key,
            "component": self.component,
            "severity": self.severity,
            "time_detected": self.detected_at.isoformat(),
            "observed": self.observed,
            "expected": self.expected,
            "root_cause": self.root_cause,
            "confidence": str(self.confidence),
            "supporting_evidence": list(self.evidence),
            "alternative_explanations": list(self.alternatives),
            "immediate_response": list(self.immediate_response),
            "corrective_action": self.corrective_action,
            "preventive_action": self.preventive_action,
            "test_results": self.test_results,
            "recovery_status": self.recovery_status.value,
            "complete": self.complete(),
        }


class LessonCategory(StrEnum):
    MARKET_BEHAVIOUR = "market_behaviour"
    STRATEGY = "strategy"
    EXECUTION = "execution"
    RISK = "risk"
    DATA = "data"
    AI_REASONING = "ai_reasoning"
    CONNECTOR = "connector"
    INFRASTRUCTURE = "infrastructure"


#: A single loss is an observation, not a dataset. Below this there is nothing to learn from
#: by retraining; the correct action is to record the lesson and wait.
MIN_EVIDENCE_TRADES = 20


@dataclass(frozen=True)
class Lesson:
    incident_key: str
    category: LessonCategory
    failed_assumption: str
    reproducible_test: str
    dataset_version: str
    evidence_trades: int
    before: dict[str, Decimal] = field(default_factory=dict)
    after: dict[str, Decimal] = field(default_factory=dict)
    approved_by: str | None = None
    approved_at: datetime | None = None

    def __post_init__(self) -> None:
        if not self.failed_assumption.strip():
            raise GovernanceError("a lesson must name the assumption that failed")
        if not self.reproducible_test.strip():
            raise GovernanceError("a lesson without a reproducible test is an opinion")
        if not self.dataset_version.strip():
            raise GovernanceError("a lesson must reference a dataset version")
        if self.evidence_trades < 0:
            raise GovernanceError("evidence_trades cannot be negative")
        if self.approved_by is not None and self.approved_at is None:
            raise GovernanceError("an approval needs a time")
        if self.approved_at is not None and self.approved_at.tzinfo is None:
            raise GovernanceError("approved_at must be timezone-aware")

    @property
    def retraining_allowed(self) -> bool:
        return self.evidence_trades >= MIN_EVIDENCE_TRADES and bool(self.reproducible_test)

    @property
    def deployed(self) -> bool:
        return self.approved_by is not None and self.retraining_allowed

    def approve(self, *, approved_by: str, now: datetime) -> Lesson:
        if not self.retraining_allowed:
            raise GovernanceError(
                f"a lesson needs at least {MIN_EVIDENCE_TRADES} trades and a reproducible test"
            )
        if not approved_by.strip():
            raise GovernanceError("an approval needs a named approver")
        return Lesson(
            incident_key=self.incident_key,
            category=self.category,
            failed_assumption=self.failed_assumption,
            reproducible_test=self.reproducible_test,
            dataset_version=self.dataset_version,
            evidence_trades=self.evidence_trades,
            before=self.before,
            after=self.after,
            approved_by=approved_by,
            approved_at=now,
        )

    def improvement(self, metric: str) -> Decimal | None:
        if metric not in self.before or metric not in self.after:
            return None
        return self.after[metric] - self.before[metric]


@dataclass(frozen=True)
class AgentScorecard:
    agent_id: str
    decisions: int
    decisions_correct: int
    instructions_followed: int
    instructions_checked: int
    tasks_completed: int
    tasks_assigned: int
    failures: int
    recoveries: int
    false_positives: int
    false_negatives: int

    def __post_init__(self) -> None:
        for name in (
            "decisions",
            "decisions_correct",
            "instructions_followed",
            "instructions_checked",
            "tasks_completed",
            "tasks_assigned",
            "failures",
            "recoveries",
            "false_positives",
            "false_negatives",
        ):
            if getattr(self, name) < 0:
                raise GovernanceError(f"{name} cannot be negative")
        if self.decisions_correct > self.decisions:
            raise GovernanceError("correct decisions cannot exceed decisions")
        if self.instructions_followed > self.instructions_checked:
            raise GovernanceError("followed instructions cannot exceed checked")
        if self.tasks_completed > self.tasks_assigned:
            raise GovernanceError("completed tasks cannot exceed assigned")

    def accuracy(self) -> Decimal:
        return (
            ZERO
            if not self.decisions
            else (Decimal(self.decisions_correct) / Decimal(self.decisions)).quantize(Decimal("0.0001"))
        )

    def compliance(self) -> Decimal:
        return (
            ZERO
            if not self.instructions_checked
            else (Decimal(self.instructions_followed) / Decimal(self.instructions_checked)).quantize(
                Decimal("0.0001")
            )
        )

    def completion(self) -> Decimal:
        return (
            ZERO
            if not self.tasks_assigned
            else (Decimal(self.tasks_completed) / Decimal(self.tasks_assigned)).quantize(Decimal("0.0001"))
        )

    def verdict(self) -> str:
        """ACTIVE, RESTRICT, or DISABLE. Activity alone never earns ACTIVE."""
        if self.decisions < 10:
            return "RESTRICT"
        if self.accuracy() < Decimal("0.4") or self.compliance() < Decimal("0.8"):
            return "DISABLE"
        if self.failures > 3 and self.recoveries == 0:
            return "DISABLE"
        if self.accuracy() < Decimal("0.55") or self.completion() < Decimal("0.8"):
            return "RESTRICT"
        return "ACTIVE"


@dataclass(frozen=True)
class StrategyScorecard:
    strategy_key: str
    trades: int
    net_pnl: Decimal
    gross_profit: Decimal
    gross_loss: Decimal
    max_drawdown_pct: Decimal
    sharpe: Decimal
    out_of_sample_stable: bool
    times_paused: int = 0

    def __post_init__(self) -> None:
        if self.trades < 0:
            raise GovernanceError("trades cannot be negative")
        if self.gross_profit < ZERO or self.gross_loss < ZERO:
            raise GovernanceError("gross figures cannot be negative")
        if self.max_drawdown_pct < ZERO:
            raise GovernanceError("drawdown cannot be negative")

    def expectancy(self) -> Decimal:
        return ZERO if not self.trades else (self.net_pnl / Decimal(self.trades)).quantize(Decimal("0.0001"))

    def profit_factor(self) -> Decimal | None:
        if self.gross_loss == ZERO:
            return None
        return (self.gross_profit / self.gross_loss).quantize(Decimal("0.0001"))

    def verdict(self, *, minimum_trades: int = 30) -> str:
        """ELIGIBLE, REVIEW, or SUSPEND. Trade count is never evidence of quality."""
        if self.trades < minimum_trades:
            return "REVIEW"
        factor = self.profit_factor()
        if self.times_paused >= 2 or not self.out_of_sample_stable:
            return "SUSPEND"
        if self.expectancy() <= ZERO or factor is None or factor < Decimal("1.1"):
            return "REVIEW"
        if self.max_drawdown_pct > Decimal("20"):
            return "REVIEW"
        return "ELIGIBLE"


def utc_now() -> datetime:
    return datetime.now(UTC)
