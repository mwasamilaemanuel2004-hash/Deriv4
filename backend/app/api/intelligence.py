"""Autonomous research intelligence endpoints.

Read endpoints report what the platform recorded. The POST endpoints only
enqueue work for the worker or ask the director to survey; nothing here
evaluates a strategy inside a request, and nothing here can promote a strategy
into live trading.
"""

from datetime import UTC, datetime
from typing import Annotated, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.enums import AuditOutcome
from app.integrations import connectivity
from app.integrations.registry import integration_registry
from app.intelligence import generalist as generalist_layer
from app.intelligence.champion import (
    DemotionRefused,
    champion_history,
    current_champion,
    demote_champion,
    scope_row,
)
from app.intelligence.director import ResearchDirector
from app.models import (
    Dataset,
    DatasetVersion,
    DriftObservation,
    MarketBehaviourProfile,
    ResearchTask,
    StrategyChampion,
    StrategyChampionEvent,
    StrategyEvaluation,
    User,
)
from app.security.audit import record_audit
from app.security.rbac import has_permission, require_permission
from app.workers import runtime

router = APIRouter(prefix="/api/intelligence", tags=["intelligence"])

Reader = Annotated[User, Depends(require_permission("intelligence.read"))]
Operator = Annotated[User, Depends(require_permission("intelligence.operate"))]
GovernanceOperator = Annotated[User, Depends(require_permission("governance.operate"))]
DbSession = Annotated[Session, Depends(get_db)]

# Providers come from the registry so a new adapter cannot be forgotten here.
PROVIDERS = integration_registry.providers()


class EvaluateRequest(BaseModel):
    division: str = Field(default="deriv", max_length=16)
    symbol: str = Field(min_length=1, max_length=48)
    strategy: str = Field(default="trend.sma_cross", max_length=64)


class DemoteRequest(BaseModel):
    reason: str = Field(min_length=12, max_length=500)
    force: bool = False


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
        "evidence": row.evidence,
        "created_at": row.created_at.isoformat(),
    }


def _event_row(row: StrategyChampionEvent) -> dict[str, object]:
    return {
        "id": row.id,
        "champion_id": row.champion_id,
        "division": row.division,
        "symbol": row.symbol,
        "strategy_key": row.strategy_key,
        "action": row.action,
        "actor": row.actor,
        "reason": row.reason,
        "evidence": row.evidence,
        "created_at": row.created_at.isoformat(),
    }


def _count(session: Session, model: type) -> int:
    return int(session.scalar(select(func.count()).select_from(model)) or 0)


def _data_integrity(session: Session) -> dict[str, object]:
    """Counts an operator can check against the database, not a health claim."""

    providers = []
    for provider in PROVIDERS:
        observed = connectivity.latest(session, provider)
        providers.append(
            observed.as_dict()
            if observed is not None
            else {
                "provider": provider,
                "state": "unverified",
                "error": None,
                "observed_at": None,
                "retry_allowed": False,
            }
        )
    return {
        "datasets": _count(session, Dataset),
        "dataset_versions": _count(session, DatasetVersion),
        "behaviour_profiles": _count(session, MarketBehaviourProfile),
        "evaluations": _count(session, StrategyEvaluation),
        "champions": _count(session, StrategyChampion),
        "drift_observations": _count(session, DriftObservation),
        "champion_events": _count(session, StrategyChampionEvent),
        "providers": providers,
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


class GeneralistIn(BaseModel):
    objective: str = Field(min_length=3, max_length=500)


@router.post("/generalist", response_model=dict[str, object])
def generalist(objective: GeneralistIn, user: Reader, db: DbSession) -> dict[str, object]:
    """Plan for a stated objective and answer with the capabilities that exist.

    Read-only by construction: the layer refuses any capability that can act, and every
    report carries ``agi_claim: false`` with the scope that explains why.
    """
    report = generalist_layer.execute(objective.objective, session=db, user_id=user.id)
    return report.as_dict()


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
        "data_integrity": _data_integrity(session),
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
    """The scope row, whatever its state.

    A demoted champion still exists as a record, so reporting 404 would hide the
    decision that removed it. ``status`` says whether it is trusted.
    """

    row = scope_row(session, division, symbol)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no champion has ever existed for {division}/{symbol}")
    return _champion_row(row)


@router.get("/champions/{division}/{symbol}/history")
def champion_for_history(
    session: DbSession, user: Reader, division: str, symbol: str, limit: int = 50
) -> dict[str, object]:
    rows = champion_history(session, division, symbol, limit=min(limit, 200))
    return {"events": [_event_row(row) for row in rows]}


@router.post("/champions/{division}/{symbol}/demote")
def demote(
    session: DbSession,
    user: GovernanceOperator,
    division: str,
    symbol: str,
    body: DemoteRequest,
) -> dict[str, object]:
    """Remove a champion title after a human decision.

    Nothing in the worker calls this. Drift only opens an incident; a person with
    ``governance.operate`` decides, and a forced demotion needs ``admin.users``.
    """

    if body.force and not has_permission(session, user, "admin.users"):
        raise HTTPException(
            status_code=403,
            detail="forcing a demotion without the required degrading observations needs admin.users",
        )
    try:
        result = demote_champion(
            session,
            division,
            symbol,
            actor=user.email,
            reason=body.reason,
            force=body.force,
            now=_now(),
        )
    except DemotionRefused as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    record_audit(
        db=session,
        actor_user_id=user.id,
        action="intelligence.champion.demoted",
        resource_type="strategy_champion",
        resource_id=cast(int, result["champion_id"]),
        outcome=AuditOutcome.SUCCESS,
        detail={
            "division": division,
            "symbol": symbol,
            "reason": body.reason,
            "forced": body.force,
            "degrading_observations": result["degrading_observations"],
        },
    )
    return result
