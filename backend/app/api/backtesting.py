"""Backtesting department API.

Every endpoint here reads evidence that already exists — a stored ``BacktestRecord``
or the declarations in the registry. Nothing on this router runs a backtest, and
nothing on it can place an order. The gate endpoint returns a decision, and the
decision says in its own payload that it is not permission to trade.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtesting import coverage as coverage_matrix
from app.backtesting import department, gates, improvements, weaknesses
from app.backtesting.contracts import LADDER, GateEvidence
from app.database import get_db
from app.models import BacktestRecord, StrategyDefinition, StrategyVersion, User
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/backtesting", tags=["backtesting"])

ResearchReader = Annotated[User, Depends(require_permission("research.read"))]
ResearchOperator = Annotated[User, Depends(require_permission("research.operate"))]
DbSession = Annotated[Session, Depends(get_db)]


class GateIn(BaseModel):
    """Evidence the caller may supply.

    Risk clearance and owner authorisation are deliberately absent. A request
    body cannot assert either, so this endpoint can never report the top two
    rungs as reached — those are recorded where the risk authority and the owner
    act, not here.
    """

    oos_independent: bool = True
    multiple_testing: dict[str, Any] | None = None
    demo: dict[str, Any] | None = None


class CompareIn(BaseModel):
    champion_record_id: int = Field(gt=0)
    candidate_record_id: int = Field(gt=0)


def _record(session: Session, record_id: int) -> tuple[BacktestRecord, str]:
    row = session.get(BacktestRecord, record_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown backtest record: {record_id}")
    division = session.scalar(
        select(StrategyDefinition.division)
        .join(StrategyVersion, StrategyVersion.strategy_id == StrategyDefinition.id)
        .where(StrategyVersion.id == row.strategy_version_id)
    )
    return row, str(division or "")


@router.get("/department", response_model=dict[str, object])
def department_roster(_: ResearchReader) -> dict[str, object]:
    payload = department.roster().as_dict()
    policy = gates.GatePolicy()
    payload["gate_policy"] = {
        "min_trades": policy.min_trades,
        "min_oos_profit_factor": policy.min_oos_profit_factor,
        "min_positive_window_fraction": policy.min_positive_window_fraction,
        "max_ruin_probability": policy.max_ruin_probability,
        "min_deflated_sharpe": policy.min_deflated_sharpe,
        "max_overfitting_probability": policy.max_overfitting_probability,
        "min_demo_trades": policy.min_demo_trades,
    }
    payload["ladder"] = list(LADDER)
    return payload


@router.get("/coverage", response_model=dict[str, object])
def coverage(_: ResearchReader, session: DbSession) -> dict[str, object]:
    return coverage_matrix.build(session).as_dict()


@router.post("/records/{record_id}/gate", response_model=dict[str, object])
def gate(record_id: int, body: GateIn, _: ResearchOperator, session: DbSession) -> dict[str, object]:
    row, _division = _record(session, record_id)
    evidence = GateEvidence(
        report=dict(row.metrics),
        oos_independent=body.oos_independent,
        multiple_testing=body.multiple_testing,
        demo=body.demo,
    )
    decision = gates.decide(evidence)
    findings = weaknesses.detect(
        report=dict(row.metrics),
        multiple_testing=body.multiple_testing,
        demo=body.demo,
    )
    return {
        "record_id": row.id,
        "symbol": row.symbol,
        "timeframe": row.timeframe,
        "decision": decision.as_dict(),
        "weaknesses": [item.as_dict() for item in findings],
        "evidence": evidence.as_dict(),
        "note": (
            "Risk clearance and owner authorisation are not accepted from this "
            "endpoint, so PAPER_ELIGIBLE and OWNER_APPROVAL_REQUIRED cannot be "
            "reported here."
        ),
    }


@router.get("/records/{record_id}/weaknesses", response_model=list[dict[str, object]])
def record_weaknesses(record_id: int, _: ResearchReader, session: DbSession) -> list[dict[str, object]]:
    row, _division = _record(session, record_id)
    return [item.as_dict() for item in weaknesses.detect(report=dict(row.metrics))]


@router.post("/compare", response_model=dict[str, object])
def compare(body: CompareIn, _user: ResearchOperator, session: DbSession) -> dict[str, object]:
    champion, _champion_division = _record(session, body.champion_record_id)
    candidate, _candidate_division = _record(session, body.candidate_record_id)
    result = improvements.compare(dict(champion.metrics), dict(candidate.metrics))
    return {
        "champion_record_id": champion.id,
        "candidate_record_id": candidate.id,
        "comparison": result.as_dict(),
        "note": "The champion is not modified. Accepting a comparison does not create a version.",
    }
