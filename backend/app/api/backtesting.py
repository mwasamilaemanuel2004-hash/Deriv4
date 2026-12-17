"""Backtesting department API.

Most endpoints here read evidence that already exists — a stored ``BacktestRecord``,
an ingested dataset, or the declarations in the registry. Two of them run work:
``POST /campaign`` evaluates the runnable cells and stores a record for each, and
``POST /portfolio`` re-runs a strategy across symbols to measure co-movement.

Nothing on this router can place an order. The gate endpoint returns a decision,
and the decision says in its own payload that it is not permission to trade.
"""

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtesting import campaign, demo, department, gates, improvements, portfolio, provenance, weaknesses
from app.backtesting import coverage as coverage_matrix
from app.backtesting.contracts import LADDER, GateEvidence
from app.data import datasets
from app.database import get_db
from app.models import BacktestRecord, StrategyDefinition, StrategyVersion, User
from app.research.backtest import CostModel, run_backtest
from app.research.series import PriceSeries
from app.research.strategies import StrategyError, build_spec
from app.security.audit import record_audit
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
    #: Use the fills recorded in this build instead of the ``demo`` numbers.
    use_recorded_demo: bool = False


class CompareIn(BaseModel):
    champion_record_id: int = Field(gt=0)
    candidate_record_id: int = Field(gt=0)


class CampaignIn(BaseModel):
    divisions: list[str] | None = None
    strategies: list[str] | None = None
    limit: int | None = Field(default=None, gt=0, le=200)


class PortfolioIn(BaseModel):
    strategy_key: str
    symbols: list[str] = Field(min_length=1, max_length=12)
    timeframe: str = "1d"
    division: str | None = None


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


def _strategy_key(row: BacktestRecord) -> str | None:
    spec = dict(row.metrics).get("spec")
    if isinstance(spec, dict):
        key = spec.get("key")
        if isinstance(key, str):
            return key
    return None


def _recorded_demo(session: Session, row: BacktestRecord) -> dict[str, object] | None:
    """Demo evidence from stored fills, or ``None`` when the key is unknown."""

    key = _strategy_key(row)
    if key is None:
        return None
    fills = demo.collect(session, key)
    evidence = demo.measure(fills, backtest_expectancy=demo.backtest_expectancy(dict(row.metrics)))
    return {**evidence.gate_payload, "evidence": evidence.as_dict()}


def _series_for_symbol(
    session: Session, symbol: str, timeframe: str, division: str | None
) -> tuple[str, object] | None:
    for row in datasets.dataset_rows(session):
        if str(row["symbol"]) != symbol or str(row["timeframe"]) != timeframe:
            continue
        if division is not None and str(row["division"]) != division:
            continue
        if row["latest_version"] is None:
            continue
        version = datasets.latest_version(
            session, str(row["division"]), symbol, timeframe
        )
        if version is None:
            continue
        return str(row["division"]), datasets.version_series(version)
    return None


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
    recorded = _recorded_demo(session, row) if body.use_recorded_demo else None
    demo_payload: dict[str, Any] | None = body.demo
    if recorded is not None:
        demo_payload = recorded
    elif body.use_recorded_demo:
        demo_payload = None
    evidence = GateEvidence(
        report=dict(row.metrics),
        oos_independent=body.oos_independent,
        multiple_testing=body.multiple_testing,
        demo=demo_payload,
    )
    decision = gates.decide(evidence)
    findings = weaknesses.detect(
        report=dict(row.metrics),
        multiple_testing=body.multiple_testing,
        demo=demo_payload,
    )
    return {
        "record_id": row.id,
        "symbol": row.symbol,
        "timeframe": row.timeframe,
        "decision": decision.as_dict(),
        "weaknesses": [item.as_dict() for item in findings],
        "evidence": evidence.as_dict(),
        "demo_source": "recorded" if recorded is not None else ("caller" if body.demo else "none"),
        "note": (
            "Risk clearance and owner authorisation are not accepted from this "
            "endpoint, so PAPER_ELIGIBLE and OWNER_APPROVAL_REQUIRED cannot be "
            "reported here. With use_recorded_demo, the demo numbers are measured "
            "from stored fills rather than accepted from the caller."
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


@router.get("/plan", response_model=dict[str, object])
def plan(_: ResearchReader, session: DbSession) -> dict[str, object]:
    return campaign.plan(session).as_dict()


@router.post("/campaign", response_model=dict[str, object])
def run_campaign(body: CampaignIn, user: ResearchOperator, session: DbSession) -> dict[str, object]:
    try:
        specs = [build_spec(key) for key in body.strategies] if body.strategies else None
    except StrategyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    campaign_plan = campaign.plan(session, strategies=specs, divisions=body.divisions)
    result = campaign.run(session, campaign_plan, limit=body.limit, created_by=user.id)
    payload = result.as_dict()
    payload["plan"] = campaign_plan.as_dict()
    record_audit(
        action="backtesting.campaign.run",
        actor_user_id=user.id,
        resource_type="backtest_records",
        detail={
            "stored": len(result.stored),
            "failed": len(result.failed),
            "skipped": len(result.skipped),
        },
        db=session,
    )
    return payload


@router.get("/records/{record_id}/reproduce", response_model=dict[str, object])
def reproduce(record_id: int, _: ResearchReader, session: DbSession) -> dict[str, object]:
    row, division = _record(session, record_id)
    version = datasets.latest_version(session, division, row.symbol, row.timeframe)
    if version is None:
        return {
            "record_id": row.id,
            "status": "UNAVAILABLE",
            "reproducible": False,
            "reasons": [
                "the series this record was made from is not stored in this build, "
                "so the fingerprint cannot be recomputed"
            ],
            "stored": dict(row.provenance or {}),
            "current": None,
        }
    result = provenance.verify(row.provenance, datasets.version_series(version))
    return {"record_id": row.id, **result.as_dict()}


@router.get("/records/{record_id}/demo-evidence", response_model=dict[str, object])
def demo_evidence(record_id: int, _: ResearchReader, session: DbSession) -> dict[str, object]:
    row, _division = _record(session, record_id)
    recorded = _recorded_demo(session, row)
    if recorded is None:
        return {
            "record_id": row.id,
            "status": "UNAVAILABLE",
            "reasons": ["the record does not name a strategy key, so no fills can be attributed"],
        }
    return {"record_id": row.id, "strategy_key": _strategy_key(row), **recorded}


@router.post("/portfolio", response_model=dict[str, object])
def portfolio_analysis(
    body: PortfolioIn, _: ResearchOperator, session: DbSession
) -> dict[str, object]:
    try:
        spec = build_spec(body.strategy_key)
    except StrategyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    costs = CostModel()
    equity: dict[str, list[float]] = {}
    skipped: list[dict[str, object]] = []
    for symbol in body.symbols:
        found = _series_for_symbol(session, symbol, body.timeframe, body.division)
        if found is None:
            skipped.append(
                {
                    "symbol": symbol,
                    "reason": "no stored dataset for this symbol and timeframe, so it cannot be run",
                }
            )
            continue
        _found_division, series = found
        outcome = run_backtest(cast(PriceSeries, series), spec, costs=costs)
        equity[symbol] = list(outcome.equity)
    if not equity:
        return {
            "strategy_key": body.strategy_key,
            "status": "UNAVAILABLE",
            "skipped": skipped,
            "reasons": ["none of the requested symbols has a stored dataset"],
        }
    report = portfolio.analyse(portfolio.legs_from_equity(equity))
    return {
        "strategy_key": body.strategy_key,
        "status": "MEASURED",
        "skipped": skipped,
        **report.as_dict(),
    }
