"""Contracts for the backtesting department.

The status vocabulary is a ladder, not a label. ``LADDER`` fixes the order, and
``gates.decide`` may only move one rung at a time. Nothing here can enable
execution: ``GateDecision.execution_permitted`` is always ``False`` and exists so
that a caller reading the payload cannot mistake a passed gate for permission.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

GateStatus = Literal[
    "RESEARCH_ONLY",
    "BACKTEST_RUNNING",
    "BACKTEST_FAILED",
    "INCONCLUSIVE",
    "IN_SAMPLE_PASSED",
    "OUT_OF_SAMPLE_PASSED",
    "WALK_FORWARD_PASSED",
    "ROBUSTNESS_PASSED",
    "DEMO_RUNNING",
    "DEMO_VALIDATED",
    "PAPER_ELIGIBLE",
    "OWNER_APPROVAL_REQUIRED",
    "REJECTED",
]

#: The order in which evidence must be earned. Statuses outside this tuple are
#: terminal or transient and cannot be reached by accumulating evidence.
LADDER: tuple[str, ...] = (
    "RESEARCH_ONLY",
    "IN_SAMPLE_PASSED",
    "OUT_OF_SAMPLE_PASSED",
    "WALK_FORWARD_PASSED",
    "ROBUSTNESS_PASSED",
    "DEMO_RUNNING",
    "DEMO_VALIDATED",
    "PAPER_ELIGIBLE",
    "OWNER_APPROVAL_REQUIRED",
)

TERMINAL: tuple[str, ...] = ("BACKTEST_FAILED", "REJECTED")

CoverageStatus = Literal[
    "TESTED",
    "TESTED_AND_REJECTED",
    "DATA_AVAILABLE_UNTESTED",
    "DATA_REQUIRED",
    "INSTRUMENT_UNSUPPORTED",
]

CapabilityStatus = Literal["IMPLEMENTED", "PARTIAL", "ABSENT"]

Severity = Literal["INFO", "LOW", "MEDIUM", "HIGH"]


@dataclass(frozen=True)
class Requirement:
    """One thing the next rung needs, and whether it is present."""

    key: str
    description: str
    met: bool

    def as_dict(self) -> dict[str, object]:
        return {"key": self.key, "description": self.description, "met": self.met}


@dataclass(frozen=True)
class GateEvidence:
    """Everything a gate decision is allowed to look at.

    ``report`` is the mapping produced by ``ProofReport.as_dict`` — the same
    mapping ``BacktestRecord.metrics`` stores. A gate never re-runs a backtest and
    never reads a live feed, so the decision is reproducible from the record.
    """

    report: dict[str, Any]
    oos_independent: bool = False
    multiple_testing: dict[str, Any] | None = None
    demo: dict[str, Any] | None = None
    risk_clear: bool = False
    owner_approved: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.report.get("status"),
            "oos_independent": self.oos_independent,
            "multiple_testing": self.multiple_testing,
            "demo": self.demo,
            "risk_clear": self.risk_clear,
            "owner_approved": self.owner_approved,
        }


@dataclass(frozen=True)
class GateDecision:
    status: str
    satisfied: tuple[str, ...]
    missing: tuple[Requirement, ...]
    reasons: tuple[str, ...]
    next_action: str
    execution_permitted: bool = False
    note: str = (
        "A gate decision records evidence, not permission. Paper or live execution "
        "needs Hard Risk and owner authorisation outside this decision."
    )

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "satisfied": list(self.satisfied),
            "missing": [item.as_dict() for item in self.missing],
            "reasons": list(self.reasons),
            "next_action": self.next_action,
            "execution_permitted": self.execution_permitted,
            "note": self.note,
        }


@dataclass(frozen=True)
class Weakness:
    code: str
    title: str
    severity: Severity
    evidence: dict[str, object]
    recommendation: str

    def as_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "title": self.title,
            "severity": self.severity,
            "evidence": dict(self.evidence),
            "recommendation": self.recommendation,
        }


@dataclass(frozen=True)
class RoleSpec:
    """One of the department's specialised roles.

    ``capability`` describes the code that exists today, not the ambition. A role
    marked ``ABSENT`` has no implementation, and saying so is the point.
    """

    role_id: str
    title: str
    capability: CapabilityStatus
    implementation: str
    question: str
    limitations: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "role_id": self.role_id,
            "title": self.title,
            "capability": self.capability,
            "implementation": self.implementation,
            "question": self.question,
            "limitations": self.limitations,
        }


@dataclass(frozen=True)
class CoverageCell:
    division: str
    instrument: str
    timeframe: str
    status: CoverageStatus
    source_ids: tuple[str, ...] = ()
    backtests: int = 0
    last_status: str | None = None
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "division": self.division,
            "instrument": self.instrument,
            "timeframe": self.timeframe,
            "status": self.status,
            "source_ids": list(self.source_ids),
            "backtests": self.backtests,
            "last_status": self.last_status,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class DivisionCoverage:
    division: str
    title: str
    adapter_state: str
    data_status: CoverageStatus
    decision_sources: tuple[str, ...]
    declared_instruments: tuple[str, ...]
    timeframes: tuple[str, ...]
    cells: tuple[CoverageCell, ...]
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "division": self.division,
            "title": self.title,
            "adapter_state": self.adapter_state,
            "data_status": self.data_status,
            "decision_sources": list(self.decision_sources),
            "declared_instruments": list(self.declared_instruments),
            "timeframes": list(self.timeframes),
            "cells": [cell.as_dict() for cell in self.cells],
            "reasons": list(self.reasons),
        }
