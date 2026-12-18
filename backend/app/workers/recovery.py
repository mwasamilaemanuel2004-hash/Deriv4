"""Supervised recovery: what may be repaired automatically, and what may not.

``runtime.run_once`` already reclaims stale runs, expired leases and old history
on every tick, and it does so silently. This module is the supervised path: an
operator or a scheduled job asks what looks wrong, then asks for the repairs, and
each one is counted and audited.

Three rules keep it from becoming an autonomous operator:

* It composes the primitives in :mod:`app.workers.runtime`; it does not
  reimplement them. The queue has exactly one implementation of each repair.
* It can only run the actions in :data:`Action`. An order, a position, a risk
  limit, the trading mode and the audit trail are named in :data:`FORBIDDEN` and
  refused before anything runs.
* ``assess`` never writes. It reports what *would* be reclaimed, and the counts
  are the same predicates the primitives use, so a caller can check the estimate
  against what ``apply`` then does.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.enums import AuditOutcome, JobStatus
from app.models import AutomationJob, JobRun
from app.security.audit import record_audit
from app.workers import runtime
from app.workers.runtime import PRESERVED_RUN_STATUSES, WorkerConfig


class RecoveryRefused(RuntimeError):
    """Raised when a caller asks for an action outside the allowlist."""


class Action(StrEnum):
    """The complete set of automatic repairs. Adding one is a code change."""

    RECLAIM_STALE_RUNS = "reclaim_stale_runs"
    RECLAIM_EXPIRED_LEASES = "reclaim_expired_leases"
    PRUNE_FINISHED_RUNS = "prune_finished_runs"


ALLOWED: frozenset[str] = frozenset(action.value for action in Action)

#: Things an automated caller may ask for and never receive. They are listed in
#: the response so a caller can tell "not implemented" from "not permitted".
FORBIDDEN: tuple[str, ...] = (
    "cancel_order",
    "close_position",
    "place_order",
    "change_risk_limit",
    "enable_live_trading",
    "disable_risk_guardian",
    "delete_audit_event",
    "rotate_secret",
)


@dataclass(frozen=True)
class Step:
    action: str
    count: int
    executed: bool
    detail: str

    def as_dict(self) -> dict[str, object]:
        return {
            "action": self.action,
            "count": self.count,
            "executed": self.executed,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class Assessment:
    assessed_at: str
    healthy: bool
    queue: dict[str, object]
    workers: dict[str, object]
    pending: dict[str, int]
    findings: tuple[dict[str, object], ...] = ()
    note: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "assessed_at": self.assessed_at,
            "healthy": self.healthy,
            "queue": self.queue,
            "workers": self.workers,
            "pending": self.pending,
            "findings": [dict(item) for item in self.findings],
            "note": self.note,
        }


@dataclass(frozen=True)
class RecoveryReport:
    started_at: str
    actions: tuple[Step, ...]
    refused: tuple[str, ...] = ()
    note: str = ""

    @property
    def repaired(self) -> int:
        return sum(step.count for step in self.actions if step.executed)

    def as_dict(self) -> dict[str, object]:
        return {
            "started_at": self.started_at,
            "repaired": self.repaired,
            "actions": [step.as_dict() for step in self.actions],
            "refused": list(self.refused),
            "forbidden": list(FORBIDDEN),
            "note": self.note,
        }


def _stale_run_count(session: Session, config: WorkerConfig, now: datetime) -> int:
    cutoff = now - timedelta(seconds=config.stale_run_seconds)
    return int(
        session.scalar(
            select(func.count())
            .select_from(JobRun)
            .where(JobRun.status == JobStatus.RUNNING.value, JobRun.started_at < cutoff)
        )
        or 0
    )


def _expired_lease_count(session: Session, now: datetime) -> int:
    return int(
        session.scalar(
            select(func.count())
            .select_from(AutomationJob)
            .where(
                AutomationJob.status == JobStatus.RUNNING.value,
                AutomationJob.lease_expires_at.is_not(None),
                AutomationJob.lease_expires_at < now,
            )
        )
        or 0
    )


def _prunable_run_count(session: Session, now: datetime, retention_days: int) -> int:
    cutoff = now - timedelta(days=retention_days)
    return int(
        session.scalar(
            select(func.count())
            .select_from(JobRun)
            .where(
                JobRun.started_at < cutoff,
                JobRun.status.not_in(PRESERVED_RUN_STATUSES),
                JobRun.error.is_(None),
            )
        )
        or 0
    )


def assess(
    session: Session,
    *,
    config: WorkerConfig | None = None,
    now: datetime | None = None,
) -> Assessment:
    """Diagnose the queue without writing anything."""

    moment = now or datetime.now(UTC)
    worker = config or WorkerConfig(worker_id="recovery")
    queue = runtime.queue_snapshot(session, moment)
    workers = runtime.worker_health(session, worker, moment)
    pending = {
        Action.RECLAIM_STALE_RUNS.value: _stale_run_count(session, worker, moment),
        Action.RECLAIM_EXPIRED_LEASES.value: _expired_lease_count(session, moment),
        Action.PRUNE_FINISHED_RUNS.value: _prunable_run_count(session, moment, worker.retention_days),
    }
    findings: list[dict[str, object]] = []
    state = str(workers.get("state"))
    if state in {"absent", "stale"}:
        findings.append(
            {
                "code": "worker_not_current",
                "severity": "warning",
                "detail": f"worker {workers.get('worker_id')} is {state}; "
                f"{queue.get('due', 0)} job(s) are due",
            }
        )
    if pending[Action.RECLAIM_STALE_RUNS.value]:
        findings.append(
            {
                "code": "stale_runs",
                "severity": "warning",
                "detail": f"{pending[Action.RECLAIM_STALE_RUNS.value]} run(s) outlived their "
                f"{worker.stale_run_seconds:.0f}s stale window",
            }
        )
    if pending[Action.RECLAIM_EXPIRED_LEASES.value]:
        findings.append(
            {
                "code": "expired_leases",
                "severity": "warning",
                "detail": f"{pending[Action.RECLAIM_EXPIRED_LEASES.value]} job lease(s) expired "
                f"without being renewed",
            }
        )
    if pending[Action.PRUNE_FINISHED_RUNS.value]:
        findings.append(
            {
                "code": "history_past_retention",
                "severity": "info",
                "detail": f"{pending[Action.PRUNE_FINISHED_RUNS.value]} finished run(s) are older "
                f"than {worker.retention_days} days",
            }
        )
    healthy = not any(item["severity"] == "warning" for item in findings)
    return Assessment(
        assessed_at=moment.isoformat(),
        healthy=healthy,
        queue=queue,
        workers=workers,
        pending=pending,
        findings=tuple(findings),
        note=(
            "assess writes nothing. The counts are the predicates the recovery primitives "
            "use, so apply() reports the same numbers it acted on."
        ),
    )


def _reclaim_stale_runs(session: Session, config: WorkerConfig, now: datetime) -> int:
    return runtime.recover_stale_runs(session, config, now)


def _reclaim_expired_leases(session: Session, config: WorkerConfig, now: datetime) -> int:
    return runtime.recover_expired_leases(session, now)


def _prune_finished_runs(session: Session, config: WorkerConfig, now: datetime) -> int:
    return runtime.prune_history(session, now, retention_days=config.retention_days)


_RUNNERS = {
    Action.RECLAIM_STALE_RUNS.value: _reclaim_stale_runs,
    Action.RECLAIM_EXPIRED_LEASES.value: _reclaim_expired_leases,
    Action.PRUNE_FINISHED_RUNS.value: _prune_finished_runs,
}


def apply(
    session: Session,
    *,
    actions: tuple[str, ...] | None = None,
    actor_user_id: int | None = None,
    config: WorkerConfig | None = None,
    now: datetime | None = None,
) -> RecoveryReport:
    """Run the allowlisted repairs, audit each one, and refuse the rest."""

    requested = tuple(actions) if actions is not None else tuple(ALLOWED)
    unknown = sorted(set(requested) - ALLOWED)
    if unknown:
        raise RecoveryRefused(
            "these actions are not permitted: "
            + ", ".join(unknown)
            + f"; the allowlist is {', '.join(sorted(ALLOWED))}"
        )
    moment = now or datetime.now(UTC)
    worker = config or WorkerConfig(worker_id="recovery")
    steps: list[Step] = []
    for name in sorted(requested):
        count = _RUNNERS[name](session, worker, moment)
        steps.append(
            Step(
                action=name,
                count=count,
                executed=True,
                detail="nothing to repair" if count == 0 else f"{count} repaired",
            )
        )
        record_audit(
            action=f"worker.recovery.{name}",
            actor_user_id=actor_user_id,
            resource_type="job_runs" if name != Action.RECLAIM_EXPIRED_LEASES.value else "automation_jobs",
            outcome=AuditOutcome.SUCCESS,
            detail={"repaired": count},
            db=session,
        )
    return RecoveryReport(
        started_at=moment.isoformat(),
        actions=tuple(steps),
        note=(
            "Only queue repairs are performed: reclaimed runs, expired leases and pruned "
            "history. No order, position, risk limit or trading mode is touched, and each "
            "action is written to the audit trail."
        ),
    )


def forbidden(names: tuple[str, ...]) -> tuple[str, ...]:
    """The subset of ``names`` that recovery will never perform."""

    return tuple(sorted(name for name in names if name in FORBIDDEN))
