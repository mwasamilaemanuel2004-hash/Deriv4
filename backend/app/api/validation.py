"""Institutional validation centre endpoints.

The validation centre reports what was actually executed and recorded. It never
runs a check inside a request: a POST enqueues a job for the worker, and the GET
endpoints read the stored runs. A check that has never run is reported as
``never_run``; a worker that has never started is ``absent``.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.data import datasets
from app.database import get_db
from app.enums import AuditOutcome
from app.markets.readiness import readiness_summary
from app.models import AutomationJob, JobRun, QuantumBenchmark, User, ValidationRun
from app.security.audit import record_audit
from app.security.rbac import require_permission
from app.workers import runtime
from app.workers.handlers import latest_validation

router = APIRouter(prefix="/api/validation", tags=["validation"])

SystemReader = Annotated[User, Depends(require_permission("system.read"))]
SystemOperator = Annotated[User, Depends(require_permission("system.operate"))]
DbSession = Annotated[Session, Depends(get_db)]

VALIDATION_KINDS = {
    "risk_scenarios": "validation.risk",
    "security": "validation.security",
    "replay": "validation.replay",
    "quantum_scaling": "research.quantum_scaling",
    "report": "ops.report",
    "capability": "validation.capability",
}


class RunRequest(BaseModel):
    kind: str = Field(pattern="^(risk_scenarios|security|replay|quantum_scaling|report|capability)$")
    symbol: str | None = Field(default=None, max_length=48)
    strategy: str = Field(default="trend.sma_cross", max_length=64)
    sizes: list[int] | None = None


def _worker_config() -> runtime.WorkerConfig:
    from app.config import settings

    return runtime.WorkerConfig(worker_id=settings.worker_id)


def _job_rows(session: Session) -> list[dict[str, object]]:
    rows = session.scalars(select(AutomationJob).order_by(AutomationJob.name)).all()
    return [
        {
            "name": row.name,
            "kind": row.kind,
            "enabled": row.enabled,
            "status": row.status,
            "schedule": row.schedule,
            "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
            "next_run_at": row.next_run_at.isoformat() if row.next_run_at else None,
        }
        for row in rows
    ]


@router.get("/summary")
def summary(user: SystemReader, db: DbSession) -> dict[str, object]:
    now = datetime.now(UTC)
    config = _worker_config()
    latest = {
        kind: latest_validation(db, kind)
        for kind in ("risk_scenarios", "security", "replay", "quantum_scaling", "ops.report", "capability")
    }
    benchmarks = db.scalar(select(func.count()).select_from(QuantumBenchmark)) or 0
    hardware_runs = (
        db.scalar(
            select(func.count()).select_from(QuantumBenchmark).where(QuantumBenchmark.is_hardware.is_(True))
        )
        or 0
    )
    runs = db.scalar(select(func.count()).select_from(ValidationRun)) or 0
    failed_runs = (
        db.scalar(select(func.count()).select_from(ValidationRun).where(ValidationRun.status == "failed"))
        or 0
    )
    last_runs = db.scalars(select(JobRun).order_by(JobRun.id.desc()).limit(5)).all()
    return {
        "generated_at": now.isoformat(),
        "worker": runtime.worker_health(db, config, now),
        "queue": runtime.queue_snapshot(db, now),
        "jobs": _job_rows(db),
        "datasets": datasets.dataset_rows(db),
        "stale_datasets": datasets.stale_datasets(db, now, 7200),
        "divisions": readiness_summary(db, now=now),
        "validation": latest,
        "counts": {
            "validation_runs": int(runs),
            "failed_runs": int(failed_runs),
            "quantum_benchmarks": int(benchmarks),
            "hardware_benchmarks": int(hardware_runs),
        },
        "recent_runs": [
            {
                "id": run.id,
                "job": run.job_name,
                "kind": run.kind,
                "status": run.status,
                "attempt": run.attempt,
                "started_at": run.started_at.isoformat(),
                "finished_at": run.finished_at.isoformat() if run.finished_at else None,
                "error": run.error,
            }
            for run in last_runs
        ],
        "blockers": [
            "No dataset is ingested: capability scores are measured on synthetic ground truth and "
            "can reach harness_only, never verified.",
            "No execution gateway: order-level validation scenarios are blocked.",
            "No quantum hardware: benchmarks run on the statevector simulator only.",
            "No adapters beyond Deriv: six divisions have no data source.",
        ],
        "hardware": {
            "quantum": "unavailable",
            "note": "no hardware benchmark has been recorded; simulator results are labelled as such",
        },
    }


@router.post("/run", status_code=202)
def enqueue_run(body: RunRequest, request: Request, user: SystemOperator, db: DbSession) -> dict[str, object]:
    kind = VALIDATION_KINDS[body.kind]
    payload: dict[str, object] = {}
    if body.kind == "replay":
        payload = {"symbol": body.symbol or "R_100", "strategy": body.strategy}
    elif body.kind == "quantum_scaling":
        payload = {"sizes": body.sizes or [4, 6, 8, 10]}
    job = runtime.enqueue(
        db,
        name=f"validation-{body.kind}",
        kind=kind,
        payload=payload,
        cadence_minutes=1440,
    )
    record_audit(
        action="validation.enqueue",
        actor_user_id=user.id,
        resource_type="automation_job",
        resource_id=job.id,
        outcome=AuditOutcome.SUCCESS,
        detail={"kind": body.kind, "job": job.name},
        request=request,
    )
    return {
        "job": job.name,
        "kind": kind,
        "status": job.status,
        "note": "the worker runs this job; poll /api/validation/summary for the recorded result",
    }


@router.post("/jobs/{name}/cancel")
def cancel(name: str, request: Request, user: SystemOperator, db: DbSession) -> dict[str, object]:
    try:
        result = runtime.cancel_job(db, name)
    except runtime.WorkerError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    record_audit(
        action="validation.cancel",
        actor_user_id=user.id,
        resource_type="automation_job",
        resource_id=name,
        outcome=AuditOutcome.SUCCESS,
        detail=result,
        request=request,
    )
    return result


@router.get("/runs")
def runs(
    user: SystemReader,
    db: DbSession,
    kind: str | None = None,
    limit: int = 20,
) -> list[dict[str, object]]:
    statement = select(ValidationRun).order_by(ValidationRun.id.desc()).limit(max(1, min(limit, 100)))
    if kind is not None:
        statement = statement.where(ValidationRun.kind == kind)
    return [
        {
            "id": row.id,
            "kind": row.kind,
            "status": row.status,
            "total": row.total,
            "passed": row.passed,
            "failed": row.failed,
            "started_at": row.started_at.isoformat(),
            "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        }
        for row in db.scalars(statement).all()
    ]


@router.get("/runs/{run_id}")
def run_detail(run_id: int, user: SystemReader, db: DbSession) -> dict[str, object]:
    row = db.get(ValidationRun, run_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No validation run with that id.")
    return {
        "id": row.id,
        "kind": row.kind,
        "status": row.status,
        "total": row.total,
        "passed": row.passed,
        "failed": row.failed,
        "results": row.results,
        "evidence": row.evidence,
        "triggered_by": row.triggered_by,
        "started_at": row.started_at.isoformat(),
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }
