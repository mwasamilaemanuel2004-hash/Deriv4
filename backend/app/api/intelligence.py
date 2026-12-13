"""Autonomous research intelligence endpoints.

Read endpoints report what the platform recorded. The POST endpoints only
enqueue work for the worker or ask the director to survey; nothing here
evaluates a strategy inside a request, and nothing here can promote a strategy
into live trading.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.enums import AuditOutcome
from app.intelligence.champion import current_champion
from app.intelligence.director import ResearchDirector
from app.models import DriftObservation, ResearchTask, StrategyChampion, StrategyEvaluation, User
from app.security.audit import record_audit
from app.security.rbac import require_permission
from app.workers import runtime

router = APIRouter(prefix="/api/intelligence", tags=["intelligence"])

Reader = Annotated[User, Depends(require_permission("intelligence.read"))]
Operator = Annotated[User, Depends(require_permission("intelligence.operate"))]
DbSession = Annotated[Session, Depends(get_db)]


class EvaluateRequest(BaseModel):
    division: str = Field(default="deriv", max_length=16)
    symbol: str = Field(min_length=1, max_length=48)
    strategy: str = Field(default="trend.sma_cross", max_length=64)


def _now() -> datetime:
    return datetime.now(UTC)


def _evaluation_row(row: StrategyEvaluation) -> dict[str, object]:
    return {
        "id": row.id,
        "strategy_key": row.strategy_key,
        "fingerprint": row.fingerprint,
        "division": row.division,
        "symbol": row.symbol,
        "dataset_version": row.dataset_version,
        "dataset_hash": row.dataset_hash,
        "sample_size": row.sample_size,
        "status": row.status,
        "in_sample_return": row.in_sample_return,
        "out_of_sample_return": row.out_of_sample_return,
        "walk_forward_positive": row.walk_forward_positive,
        "trades": row.trades,
        "gates": row.gates,
        "reasons": row.reasons,
        "created_at": row.created_at.isoformat(),
    }


def _champion_row(row: StrategyChampion) -> dict[str, object]:
    return {
        "id": row.id,
        "division": row.division,
        "symbol": row.symbol,
        "strategy_key": row.strategy_key,
        "fingerprint": row.fingerprint,
        "evaluation_id": row.evaluation_id,
        "status": row.status,
        "out_of_sample_return": row.out_of_sample_return,
        "promoted_at": row.promoted_at.isoformat(),
        "promoted_by": row.promoted_by,
        "superseded_at": row.superseded_at.isoformat() if row.superseded_at else None,
        "live_eligible": False,
    }


@router.get("/summary")
def intelligence_summary(session: DbSession, user: Reader) -> dict[str, object]:
    tasks = session.scalars(select(ResearchTask).order_by(ResearchTask.priority, ResearchTask.id)).all()
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for task in tasks:
        by_status[task.status] = by_status.get(task.status, 0) + 1
        by_kind[task.kind] = by_kind.get(task.kind, 0) + 1
    champions = session.scalars(
        select(StrategyChampion).where(StrategyChampion.superseded_at.is_(None))
    ).all()
    drift = session.scalars(select(DriftObservation).order_by(DriftObservation.id.desc()).limit(20)).all()
    return {
        "as_of": _now().isoformat(),
        "tasks": {
            "total": len(tasks),
            "by_status": by_status,
            "by_kind": by_kind,
            "open": [
                {
                    "key": task.key,
                    "kind": task.kind,
                    "division": task.division,
                    "symbol": task.symbol,
                    "strategy": task.strategy,
                    "status": task.status,
                    "priority": task.priority,
                    "reason": task.reason,
                    "updated_at": task.updated_at.isoformat(),
                }
                for task in tasks
                if task.status in ("proposed", "queued", "running")
            ][:25],
        },
        "champions": [_champion_row(row) for row in champions],
        "drift": [
            {
                "division": row.division,
                "symbol": row.symbol,
                "strategy_key": row.strategy_key,
                "baseline": row.baseline,
                "observed": row.observed,
                "verdict": row.verdict,
                "created_at": row.created_at.isoformat(),
            }
            for row in drift
        ],
        "live_eligible_champions": 0,
        "note": "champions are research designations; live execution requires risk approval and an authorization",
    }


@router.get("/tasks")
def list_tasks(session: DbSession, user: Reader, limit: int = 50) -> dict[str, object]:
    rows = session.scalars(
        select(ResearchTask).order_by(ResearchTask.priority, ResearchTask.id).limit(min(limit, 200))
    ).all()
    return {
        "tasks": [
            {
                "key": row.key,
                "kind": row.kind,
                "division": row.division,
                "symbol": row.symbol,
                "strategy": row.strategy,
                "status": row.status,
                "priority": row.priority,
                "reason": row.reason,
                "job_name": row.job_name,
                "updated_at": row.updated_at.isoformat(),
            }
            for row in rows
        ]
    }


@router.get("/evaluations")
def list_evaluations(
    session: DbSession, user: Reader, division: str | None = None, symbol: str | None = None, limit: int = 50
) -> dict[str, object]:
    query = select(StrategyEvaluation).order_by(StrategyEvaluation.id.desc()).limit(min(limit, 200))
    if division:
        query = query.where(StrategyEvaluation.division == division)
    if symbol:
        query = query.where(StrategyEvaluation.symbol == symbol)
    rows = session.scalars(query).all()
    return {"evaluations": [_evaluation_row(row) for row in rows]}


@router.get("/champions")
def list_champions(session: DbSession, user: Reader, include_superseded: bool = False) -> dict[str, object]:
    query = select(StrategyChampion).order_by(StrategyChampion.id.desc())
    if not include_superseded:
        query = query.where(StrategyChampion.superseded_at.is_(None))
    rows = session.scalars(query).all()
    return {"champions": [_champion_row(row) for row in rows]}


@router.post("/survey")
def survey(session: DbSession, user: Operator) -> dict[str, object]:
    """Ask the director to look for gaps. It queues jobs; it does not run them."""

    tasks = ResearchDirector().dispatch(session, _now())
    record_audit(
        db=session,
        actor_user_id=user.id,
        action="intelligence.survey",
        outcome=AuditOutcome.SUCCESS,
        detail={"tasks": len(tasks)},
    )
    return {"dispatched": len(tasks), "tasks": [task.key for task in tasks]}


@router.post("/evaluate")
def evaluate(session: DbSession, user: Operator, body: EvaluateRequest) -> dict[str, object]:
    """Enqueue one champion/challenger evaluation for the worker."""

    champion = current_champion(session, body.division, body.symbol)
    job = runtime.enqueue(
        session,
        name=f"intelligence.champion:{body.division}:{body.symbol}:{body.strategy}",
        kind="intelligence.champion",
        payload={"division": body.division, "symbol": body.symbol, "strategy": body.strategy},
        cadence_minutes=1440,
        priority=40,
        now=_now(),
    )
    record_audit(
        db=session,
        actor_user_id=user.id,
        action="intelligence.evaluate",
        outcome=AuditOutcome.SUCCESS,
        detail={"job": job.name, "division": body.division, "symbol": body.symbol},
    )
    return {
        "job": job.name,
        "queued": True,
        "current_champion": _champion_row(champion) if champion else None,
        "note": "the worker evaluates; a promotion is recorded only when every gate passes",
    }


@router.get("/drift")
def list_drift(session: DbSession, user: Reader, limit: int = 50) -> dict[str, object]:
    rows = session.scalars(
        select(DriftObservation).order_by(DriftObservation.id.desc()).limit(min(limit, 200))
    ).all()
    return {
        "observations": [
            {
                "id": row.id,
                "division": row.division,
                "symbol": row.symbol,
                "strategy_key": row.strategy_key,
                "metric": row.metric,
                "baseline": row.baseline,
                "observed": row.observed,
                "delta": row.delta,
                "threshold": row.threshold,
                "verdict": row.verdict,
                "detail": row.detail,
                "created_at": row.created_at.isoformat(),
            }
            for row in rows
        ]
    }


@router.get("/champions/{division}/{symbol}")
def champion_for(session: DbSession, user: Reader, division: str, symbol: str) -> dict[str, object]:
    row = current_champion(session, division, symbol)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no champion for {division}/{symbol}")
    return _champion_row(row)
