"""Single-process job worker.

The existing database is the queue: ``automation_jobs`` holds the schedule and
``job_runs`` holds execution history. No Redis, Celery or Kafka is introduced
because the workload (a handful of research jobs per hour) does not justify a
second stateful system, and one more dependency is one more thing to secure.

Guarantees:

* a job is claimed with a conditional ``UPDATE`` on its current status, so two
  workers cannot both take it;
* every run is recorded before it starts and closed on every exit path;
* retries use exponential backoff with a maximum attempt count, then the job is
  dead-lettered and disabled instead of retrying forever;
* a run left ``running`` by a crashed worker is failed on the next start and its
  job is made runnable again;
* a handler exception or timeout is contained; it never kills the loop;
* one run per (job, minute) slot, enforced by a unique idempotency key.

What this deliberately does not do: cancel a handler mid-flight. Cancellation
marks the job disabled and the loop stops picking it up; a run already inside a
handler finishes and its result is recorded.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.enums import AuditOutcome, JobStatus, WorkerState
from app.models import AutomationJob, JobRun, WorkerHeartbeat
from app.security.audit import record_audit
from app.security.redaction import redact

# A failed or dead-lettered run is evidence. Retention never deletes it.
PRESERVED_RUN_STATUSES = (JobStatus.RUNNING.value, JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value)


class WorkerError(RuntimeError):
    """Raised when the worker cannot proceed."""


class UnknownJobKind(WorkerError):
    """A job kind has no registered handler."""


@dataclass(frozen=True)
class WorkerConfig:
    worker_id: str = "worker-1"
    max_attempts: int = 3
    base_backoff_seconds: float = 2.0
    max_backoff_seconds: float = 300.0
    timeout_seconds: float = 120.0
    lease_seconds: float = 300.0
    retention_days: int = 30
    stale_run_seconds: float = 900.0
    heartbeat_stale_seconds: float = 90.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")
        if self.base_backoff_seconds <= 0 or self.max_backoff_seconds < self.base_backoff_seconds:
            raise ValueError("backoff bounds are invalid")
        if self.timeout_seconds <= 0 or self.stale_run_seconds <= 0:
            raise ValueError("timeouts must be positive")

    def backoff_seconds(self, failures: int) -> float:
        if failures < 1:
            raise ValueError("failures must be at least 1")
        delay = self.base_backoff_seconds * (2 ** (failures - 1))
        return min(delay, self.max_backoff_seconds)


@dataclass(frozen=True)
class HandlerResult:
    status: str  # "succeeded" | "skipped"
    detail: dict[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status not in {"succeeded", "skipped"}:
            raise ValueError("handler result status must be succeeded or skipped")


class JobHandler(Protocol):
    kind: str

    async def run(
        self, session: Session, job: AutomationJob, payload: dict[str, object]
    ) -> HandlerResult: ...


class HandlerRegistry:
    def __init__(self, handlers: Sequence[JobHandler]) -> None:
        self._handlers = {handler.kind: handler for handler in handlers}
        if len(self._handlers) != len(handlers):
            raise WorkerError("duplicate job kind registered")

    def get(self, kind: str) -> JobHandler:
        handler = self._handlers.get(kind)
        if handler is None:
            raise UnknownJobKind(f"no handler is registered for job kind {kind!r}")
        return handler

    def kinds(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))


def _utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; treat every stored moment as UTC."""

    return value if value.tzinfo else value.replace(tzinfo=UTC)


def slot_key(job_name: str, moment: datetime) -> str:
    return f"{job_name}:{moment.strftime('%Y%m%dT%H%M')}"


def consecutive_failures(session: Session, job_id: int) -> int:
    statuses = session.scalars(
        select(JobRun.status)
        .where(JobRun.job_id == job_id)
        .order_by(JobRun.started_at.desc(), JobRun.id.desc())
    ).all()
    failures = 0
    for status in statuses:
        if status in {"failed", "dead_letter"}:
            failures += 1
        else:
            break
    return failures


def recover_stale_runs(session: Session, config: WorkerConfig, now: datetime) -> int:
    """Fail runs whose worker died, and make their jobs runnable again."""

    cutoff = now - timedelta(seconds=config.stale_run_seconds)
    stale = session.scalars(
        select(JobRun).where(JobRun.status == JobStatus.RUNNING.value, JobRun.started_at < cutoff)
    ).all()
    for run in stale:
        run.status = JobStatus.FAILED.value
        run.finished_at = now
        run.error = "worker restart: the run did not finish and was reclaimed"
        job = session.get(AutomationJob, run.job_id)
        if job is not None and job.status == JobStatus.RUNNING.value:
            job.status = JobStatus.FAILED.value
            job.next_run_at = now
    if stale:
        session.commit()
    return len(stale)


# A finished job stays claimable: its next cadence is what makes it due again.
# Without this a scheduled job would run exactly once and then sit in
# ``succeeded`` forever.
CLAIMABLE_STATUSES = (
    JobStatus.PENDING.value,
    JobStatus.FAILED.value,
    JobStatus.SUCCEEDED.value,
    JobStatus.SKIPPED.value,
)


def claim_next_job(
    session: Session,
    now: datetime,
    *,
    worker_id: str | None = None,
    lease_seconds: float = 300.0,
) -> AutomationJob | None:
    """Take one due job, guarding the transition so it is claimed exactly once.

    Lower ``priority`` numbers are served first, then the earliest ``next_run_at``.
    The claim writes a lease so a worker that dies mid-run can be detected
    without waiting for a restart.
    """

    candidates = session.scalars(
        select(AutomationJob)
        .where(
            AutomationJob.enabled.is_(True),
            AutomationJob.status.in_(CLAIMABLE_STATUSES),
            (AutomationJob.next_run_at.is_(None)) | (AutomationJob.next_run_at <= now),
        )
        .order_by(
            AutomationJob.priority.asc(),
            AutomationJob.next_run_at.asc().nullsfirst(),
            AutomationJob.id.asc(),
        )
        .limit(5)
    ).all()
    for candidate in candidates:
        result = session.execute(
            update(AutomationJob)
            .where(AutomationJob.id == candidate.id, AutomationJob.status == candidate.status)
            .values(
                status=JobStatus.RUNNING.value,
                claimed_by=worker_id,
                lease_expires_at=now + timedelta(seconds=lease_seconds),
            )
        )
        session.commit()
        if getattr(result, "rowcount", 0) == 1:
            session.refresh(candidate)
            return candidate
    return None


def prune_history(session: Session, now: datetime, *, retention_days: int = 30) -> int:
    """Drop finished runs older than the retention window.

    Failures are kept: a dead-lettered run is the only record of why a job broke,
    so deleting it would erase the evidence an investigation depends on. The
    queue and the job definitions are never touched. The deletion itself is
    recorded as an audit event so the history cannot shrink silently.
    """

    cutoff = now - timedelta(days=retention_days)
    result = session.execute(
        delete(JobRun)
        .where(
            JobRun.started_at < cutoff,
            JobRun.status.not_in(PRESERVED_RUN_STATUSES),
            JobRun.error.is_(None),
        )
        .execution_options(synchronize_session=False)
    )
    session.commit()
    pruned = int(getattr(result, "rowcount", 0) or 0)
    if pruned:
        record_audit(
            action="worker.retention.prune",
            resource_type="job_runs",
            outcome=AuditOutcome.SUCCESS,
            detail={"deleted": pruned, "retention_days": retention_days},
            db=session,
        )
    return pruned


def recover_expired_leases(session: Session, now: datetime) -> int:
    """Fail runs whose worker stopped renewing its lease, and re-arm the job."""

    expired = session.scalars(
        select(AutomationJob).where(
            AutomationJob.status == JobStatus.RUNNING.value,
            AutomationJob.lease_expires_at.is_not(None),
            AutomationJob.lease_expires_at < now,
        )
    ).all()
    for job in expired:
        stale_runs = session.scalars(
            select(JobRun).where(JobRun.job_id == job.id, JobRun.status == JobStatus.RUNNING.value)
        ).all()
        for run in stale_runs:
            run.status = JobStatus.FAILED.value
            run.finished_at = now
            run.error = f"lease expired: {job.claimed_by or 'unknown worker'} stopped renewing"
        job.status = JobStatus.FAILED.value
        job.claimed_by = None
        job.lease_expires_at = None
        job.next_run_at = now
    if expired:
        session.commit()
    return len(expired)


def _cadence_minutes(job: AutomationJob) -> int:
    payload = job.payload or {}
    cadence = payload.get("cadence_minutes")
    if isinstance(cadence, int) and cadence > 0:
        return cadence
    schedule = (job.schedule or "").strip()
    if schedule.startswith("every ") and schedule.endswith("m"):
        try:
            return max(1, int(schedule[len("every ") : -1]))
        except ValueError:
            pass
    return 60


async def execute_job(
    session: Session,
    job: AutomationJob,
    *,
    registry: HandlerRegistry,
    config: WorkerConfig,
    now: datetime,
) -> JobRun:
    attempt = consecutive_failures(session, job.id) + 1
    key = slot_key(job.name, now)
    duplicate = session.scalar(select(JobRun.id).where(JobRun.idempotency_key == key))
    run = JobRun(
        job_id=job.id,
        job_name=job.name,
        kind=job.kind,
        attempt=attempt,
        status=JobStatus.RUNNING.value,
        idempotency_key=None if duplicate else key,
        worker_id=config.worker_id,
        started_at=now,
        detail={},
    )
    session.add(run)
    session.commit()
    session.refresh(run)

    if duplicate is not None:
        return _finish(
            session,
            job,
            run,
            config,
            now,
            status="skipped",
            detail={"reason": "a run for this job already started in the same minute slot"},
            error=None,
        )

    try:
        handler = registry.get(job.kind)
    except UnknownJobKind as error:
        return _finish(session, job, run, config, now, status="failed", detail={}, error=str(error))

    try:
        outcome = await asyncio.wait_for(
            handler.run(session, job, dict(job.payload or {})), timeout=config.timeout_seconds
        )
    except TimeoutError:
        return _finish(
            session,
            job,
            run,
            config,
            now,
            status="failed",
            detail={"reason": "timeout"},
            error=f"job timed out after {config.timeout_seconds:.0f}s",
        )
    except Exception as error:  # noqa: BLE001 - one bad handler must not stop the worker
        session.rollback()
        return _finish(
            session,
            job,
            run,
            config,
            now,
            status="failed",
            detail={"reason": "handler error"},
            error=f"{type(error).__name__}: {error}",
        )

    return _finish(
        session,
        job,
        run,
        config,
        now,
        status=outcome.status,
        detail=dict(outcome.detail),
        error=None,
    )


def _finish(
    session: Session,
    job: AutomationJob,
    run: JobRun,
    config: WorkerConfig,
    now: datetime,
    *,
    status: str,
    detail: dict[str, object],
    error: str | None,
) -> JobRun:
    finished = datetime.now(UTC)
    run.status = status
    run.finished_at = finished
    run.duration_ms = max(0.0, (finished - _utc(run.started_at)).total_seconds() * 1000.0)
    run.error = redact(error) if error else None
    job.claimed_by = None
    job.lease_expires_at = None
    run.detail = {**detail, "job": job.name}
    # Sessions run with autoflush disabled; flush so the failure count sees this run.
    session.flush()

    if status == "failed":
        failures = consecutive_failures(session, job.id)
        if failures >= config.max_attempts:
            job.status = JobStatus.DEAD_LETTER.value
            job.enabled = False
            run.detail = {**run.detail, "dead_letter": True, "attempts": failures}
        else:
            job.status = JobStatus.FAILED.value
            job.next_run_at = now + timedelta(seconds=config.backoff_seconds(failures))
            run.detail = {**run.detail, "retry_in_seconds": config.backoff_seconds(failures)}
    else:
        job.status = JobStatus.SUCCEEDED.value if status == "succeeded" else JobStatus.SKIPPED.value
        job.next_run_at = now + timedelta(minutes=_cadence_minutes(job))
        job.last_run_at = now
    session.commit()
    session.refresh(run)
    return run


def heartbeat(
    session: Session,
    config: WorkerConfig,
    now: datetime,
    *,
    state: WorkerState,
    completed: bool = False,
    failed: bool = False,
    last_error: str | None = None,
) -> WorkerHeartbeat:
    row = session.scalar(select(WorkerHeartbeat).where(WorkerHeartbeat.worker_id == config.worker_id))
    if row is None:
        row = WorkerHeartbeat(
            worker_id=config.worker_id,
            status=state.value,
            started_at=now,
            last_seen_at=now,
            jobs_completed=0,
            jobs_failed=0,
            detail={},
        )
        session.add(row)
    row.status = state.value
    row.last_seen_at = now
    if completed:
        row.jobs_completed += 1
    if failed:
        row.jobs_failed += 1
    if last_error is not None:
        row.last_error = last_error
    session.commit()
    return row


def worker_health(session: Session, config: WorkerConfig, now: datetime) -> dict[str, object]:
    row = session.scalar(select(WorkerHeartbeat).where(WorkerHeartbeat.worker_id == config.worker_id))
    if row is None:
        return {
            "worker_id": config.worker_id,
            "state": WorkerState.ABSENT.value,
            "age_seconds": None,
            "detail": "no heartbeat has been recorded; start the worker process",
        }
    age = max(0.0, (now - _utc(row.last_seen_at)).total_seconds())
    state = WorkerState.STALE if age > config.heartbeat_stale_seconds else WorkerState(row.status)
    return {
        "worker_id": row.worker_id,
        "state": state.value,
        "age_seconds": round(age, 1),
        "jobs_completed": row.jobs_completed,
        "jobs_failed": row.jobs_failed,
        "last_error": row.last_error,
    }


def queue_snapshot(session: Session, now: datetime) -> dict[str, object]:
    counts = dict(
        session.execute(select(AutomationJob.status, func.count()).group_by(AutomationJob.status)).all()
    )
    due = session.scalar(
        select(func.count())
        .select_from(AutomationJob)
        .where(
            AutomationJob.enabled.is_(True),
            AutomationJob.status.in_(CLAIMABLE_STATUSES),
            (AutomationJob.next_run_at.is_(None)) | (AutomationJob.next_run_at <= now),
        )
    )
    return {
        "jobs": int(sum(counts.values())),
        "by_status": {str(status): int(count) for status, count in counts.items()},
        "due": int(due or 0),
    }


def enqueue(
    session: Session,
    *,
    name: str,
    kind: str,
    payload: dict[str, object] | None = None,
    cadence_minutes: int = 60,
    priority: int = 100,
    now: datetime | None = None,
) -> AutomationJob:
    """Create or re-arm a job. Idempotent by name so a caller cannot duplicate work."""

    moment = now or datetime.now(UTC)
    row = session.scalar(select(AutomationJob).where(AutomationJob.name == name))
    if row is None:
        row = AutomationJob(
            name=name,
            kind=kind,
            schedule=f"every {cadence_minutes}m",
            enabled=True,
            status=JobStatus.PENDING.value,
            next_run_at=moment,
            priority=priority,
            payload={**(payload or {}), "cadence_minutes": cadence_minutes},
        )
        session.add(row)
    else:
        if row.kind != kind:
            raise WorkerError(f"job {name!r} already exists with kind {row.kind!r}")
        row.payload = {**(payload or {}), "cadence_minutes": cadence_minutes}
        row.priority = priority
        if row.status in (JobStatus.DEAD_LETTER.value, JobStatus.DISABLED.value):
            row.status = JobStatus.PENDING.value
            row.enabled = True
        row.next_run_at = moment
    session.commit()
    session.refresh(row)
    return row


def cancel_job(session: Session, name: str) -> dict[str, object]:
    row = session.scalar(select(AutomationJob).where(AutomationJob.name == name))
    if row is None:
        raise WorkerError(f"no job named {name!r}")
    row.enabled = False
    row.status = JobStatus.DISABLED.value
    payload = dict(row.payload or {})
    payload["cancel_requested"] = True
    row.payload = payload
    session.commit()
    return {
        "job": name,
        "status": row.status,
        "note": "a run already inside a handler finishes and is recorded",
    }


async def run_once(
    session: Session,
    *,
    registry: HandlerRegistry,
    config: WorkerConfig,
    now: datetime | None = None,
) -> JobRun | None:
    moment = now or datetime.now(UTC)
    recover_stale_runs(session, config, moment)
    recover_expired_leases(session, moment)
    prune_history(session, moment, retention_days=config.retention_days)
    heartbeat(session, config, moment, state=WorkerState.BUSY)
    job = claim_next_job(session, moment, worker_id=config.worker_id, lease_seconds=config.lease_seconds)
    if job is None:
        heartbeat(session, config, moment, state=WorkerState.IDLE)
        return None
    run = await execute_job(session, job, registry=registry, config=config, now=moment)
    succeeded = run.status in {JobStatus.SUCCEEDED.value, JobStatus.SKIPPED.value}
    heartbeat(
        session,
        config,
        datetime.now(UTC),
        state=WorkerState.IDLE,
        completed=succeeded,
        failed=not succeeded,
        last_error=run.error,
    )
    return run


async def run_until_idle(
    session: Session,
    *,
    registry: HandlerRegistry,
    config: WorkerConfig,
    max_iterations: int = 25,
    now: datetime | None = None,
) -> list[JobRun]:
    runs: list[JobRun] = []
    for _ in range(max_iterations):
        run = await run_once(session, registry=registry, config=config, now=now)
        if run is None:
            break
        runs.append(run)
        if run.status == JobStatus.FAILED.value:
            # Stop draining after a failure so a broken job cannot spin the queue.
            break
    return runs
