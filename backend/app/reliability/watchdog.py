"""AFIBD Part 1 and Part 9: nothing fails silently, and every alert explains itself.

A component that stops doing its job is the failure mode that hurts most, because nothing
crashes: the agent simply goes quiet, the scheduler misses a window, the feed freezes. This
module turns those silences into findings, and turns findings into messages that answer the
six questions an operator actually needs. Silence is the only outcome it refuses to produce.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

ZERO = Decimal("0")


class WatchdogError(ValueError):
    """The monitoring input is malformed, not merely quiet."""


class Component(StrEnum):
    MOTHER_BRAIN = "mother_brain"
    AGENTS = "agents"
    STRATEGY_ENGINE = "strategy_engine"
    QUANT = "quant"
    MARKET_DATA = "market_data"
    CONNECTOR = "connector"
    GATEWAY = "gateway"
    RISK = "risk"
    PORTFOLIO = "portfolio"
    RAG = "rag"
    JOBS = "jobs"
    SCHEDULER = "scheduler"
    DATABASE = "database"
    FRONTEND = "frontend"
    EXTERNAL_API = "external_api"


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    DEGRADED = "degraded"
    CRITICAL = "critical"
    EMERGENCY = "emergency"

    @property
    def rank(self) -> int:
        return {"info": 0, "warning": 1, "degraded": 2, "critical": 3, "emergency": 4}[self.value]


class FindingCode(StrEnum):
    INACTIVE = "inactive"
    MISSED_TASKS = "missed_tasks"
    STALE_DATA = "stale_data"
    REPEATED_ERRORS = "repeated_errors"
    EXCESSIVE_LATENCY = "excessive_latency"
    RESOURCE_PRESSURE = "resource_pressure"
    INVALID_SIGNAL = "invalid_signal"
    UNEXPECTED_POSITION = "unexpected_position"
    ACCOUNT_MISMATCH = "account_mismatch"
    MODEL_DEGRADATION = "model_degradation"
    STRATEGY_DEGRADATION = "strategy_degradation"
    INSTRUCTION_VIOLATION = "instruction_violation"


@dataclass(frozen=True)
class ComponentReport:
    """What one component last reported. Absentees are reported, not assumed healthy."""

    component: Component
    last_seen: datetime
    heartbeat_seconds: int = 60
    tasks_expected: int = 0
    tasks_completed: int = 0
    data_age_seconds: int | None = None
    error_count: int = 0
    latency_ms: int | None = None
    memory_pct: Decimal | None = None
    signal_valid: bool = True
    position_matches: bool = True
    model_stable: bool = True
    instruction_ok: bool = True

    def __post_init__(self) -> None:
        if self.heartbeat_seconds <= 0:
            raise WatchdogError("heartbeat_seconds must be positive")
        if self.tasks_expected < 0 or self.tasks_completed < 0 or self.error_count < 0:
            raise WatchdogError("counts cannot be negative")
        if self.tasks_completed > self.tasks_expected:
            raise WatchdogError("tasks_completed cannot exceed tasks_expected")
        if self.data_age_seconds is not None and self.data_age_seconds < 0:
            raise WatchdogError("data_age_seconds cannot be negative")
        if self.memory_pct is not None and not ZERO <= self.memory_pct <= Decimal("100"):
            raise WatchdogError("memory_pct must be between 0 and 100")


@dataclass(frozen=True)
class Finding:
    component: Component
    code: FindingCode
    severity: Severity
    observed: str
    expected: str

    def message(self, *, did: str, remains: str, approval: bool) -> str:
        return (
            f"WHAT HAPPENED: {self.component.value} {self.code.value} - {self.observed}\n"
            f"WHY IT MATTERS: expected {self.expected}\n"
            f"COMPONENT: {self.component.value}\n"
            f"WHAT THE SYSTEM DID: {did}\n"
            f"WHAT REMAINS: {remains}\n"
            f"USER APPROVAL REQUIRED: {'yes' if approval else 'no'}"
        )


def _finding(
    component: Component, code: FindingCode, severity: Severity, observed: str, expected: str
) -> Finding:
    return Finding(component, code, severity, observed, expected)


def evaluate(
    now: datetime,
    reports: tuple[ComponentReport, ...],
    *,
    error_budget: int = 5,
    latency_budget_ms: int = 2000,
) -> tuple[Finding, ...]:
    """Every silence becomes a finding. Nothing is filtered here; routing decides."""
    if now.tzinfo is None:
        raise WatchdogError("now must be timezone-aware")
    findings: list[Finding] = []
    for report in reports:
        age = now - report.last_seen
        if age > timedelta(seconds=report.heartbeat_seconds * 3):
            findings.append(
                _finding(
                    report.component,
                    FindingCode.INACTIVE,
                    Severity.CRITICAL
                    if age > timedelta(seconds=report.heartbeat_seconds * 10)
                    else Severity.DEGRADED,
                    f"last heartbeat {int(age.total_seconds())}s ago",
                    f"a heartbeat every {report.heartbeat_seconds}s",
                )
            )
        if report.tasks_expected and report.tasks_completed < report.tasks_expected:
            findings.append(
                _finding(
                    report.component,
                    FindingCode.MISSED_TASKS,
                    Severity.WARNING,
                    f"{report.tasks_completed} of {report.tasks_expected} tasks completed",
                    "every scheduled task accounted for",
                )
            )
        if report.data_age_seconds is not None and report.data_age_seconds > 60:
            findings.append(
                _finding(
                    report.component,
                    FindingCode.STALE_DATA,
                    Severity.DEGRADED,
                    f"data {report.data_age_seconds}s old",
                    "data under 60s old",
                )
            )
        if report.error_count > error_budget:
            findings.append(
                _finding(
                    report.component,
                    FindingCode.REPEATED_ERRORS,
                    Severity.DEGRADED,
                    f"{report.error_count} errors against a budget of {error_budget}",
                    "errors inside the budget",
                )
            )
        if report.latency_ms is not None and report.latency_ms > latency_budget_ms:
            findings.append(
                _finding(
                    report.component,
                    FindingCode.EXCESSIVE_LATENCY,
                    Severity.WARNING,
                    f"{report.latency_ms}ms against {latency_budget_ms}ms",
                    "latency inside the budget",
                )
            )
        if report.memory_pct is not None and report.memory_pct > Decimal("90"):
            findings.append(
                _finding(
                    report.component,
                    FindingCode.RESOURCE_PRESSURE,
                    Severity.CRITICAL if report.memory_pct > Decimal("97") else Severity.DEGRADED,
                    f"memory at {report.memory_pct}%",
                    "memory below 90%",
                )
            )
        if not report.signal_valid:
            findings.append(
                _finding(
                    report.component,
                    FindingCode.INVALID_SIGNAL,
                    Severity.WARNING,
                    "produced an invalid signal",
                    "only valid signals",
                )
            )
        if not report.position_matches:
            findings.append(
                _finding(
                    report.component,
                    FindingCode.UNEXPECTED_POSITION,
                    Severity.CRITICAL,
                    "position does not match the ledger",
                    "positions reconciled with the venue",
                )
            )
        if not report.model_stable:
            findings.append(
                _finding(
                    report.component,
                    FindingCode.MODEL_DEGRADATION,
                    Severity.DEGRADED,
                    "model metrics deteriorated",
                    "model inside its validated envelope",
                )
            )
        if not report.instruction_ok:
            findings.append(
                _finding(
                    report.component,
                    FindingCode.INSTRUCTION_VIOLATION,
                    Severity.CRITICAL,
                    "acted against its instructions",
                    "actions inside the instruction hierarchy",
                )
            )
    return tuple(findings)


@dataclass
class _Group:
    severity: Severity
    count: int
    first_seen: datetime
    last_seen: datetime


def fingerprint(finding: Finding) -> str:
    return f"{finding.component.value}:{finding.code.value}"


class Notifier:
    """Dedupes, groups and escalates. A repeat is not a new alert; it is stronger evidence."""

    def __init__(
        self,
        *,
        window: timedelta = timedelta(minutes=10),
        repeat_for_escalation: int = 3,
        max_severity: Severity = Severity.EMERGENCY,
    ) -> None:
        self.window = window
        self.repeat_for_escalation = repeat_for_escalation
        self.max_severity = max_severity
        self._groups: dict[str, _Group] = {}
        self.outbox: list[dict[str, object]] = []

    def notify(
        self,
        finding: Finding,
        now: datetime,
        *,
        did: str = "recorded the incident",
        remains: str = "awaiting operator review",
    ) -> dict[str, object] | None:
        """Return the message sent, or None when it was folded into an open group."""
        key = fingerprint(finding)
        group = self._groups.get(key)
        if group is None or now - group.last_seen > self.window:
            self._groups[key] = _Group(finding.severity, 1, now, now)
            message = self._message(finding, finding.severity, 1, did, remains)
            self.outbox.append(message)
            return message
        group.count += 1
        group.last_seen = now
        if group.count < self.repeat_for_escalation:
            return None
        escalated = self._escalate(group.severity)
        if escalated.rank <= group.severity.rank:
            return None
        group.severity = escalated
        group.count = 0
        message = self._message(
            finding, escalated, 1, did, f"repeated {self.repeat_for_escalation}x; {remains}"
        )
        self.outbox.append(message)
        return message

    def _escalate(self, severity: Severity) -> Severity:
        order = [Severity.INFO, Severity.WARNING, Severity.DEGRADED, Severity.CRITICAL, Severity.EMERGENCY]
        index = order.index(severity)
        candidate = order[min(index + 1, len(order) - 1)]
        return candidate if candidate.rank <= self.max_severity.rank else self.max_severity

    @staticmethod
    def _message(
        finding: Finding, severity: Severity, count: int, did: str, remains: str
    ) -> dict[str, object]:
        approval = severity.rank >= Severity.CRITICAL.rank
        return {
            "fingerprint": fingerprint(finding),
            "severity": severity.value,
            "count": count,
            "body": finding.message(did=did, remains=remains, approval=approval),
            "approval_required": approval,
        }

    def summary(self) -> dict[str, object]:
        return {
            "sent": len(self.outbox),
            "groups": {
                key: {"severity": group.severity.value, "count": group.count}
                for key, group in self._groups.items()
            },
        }
