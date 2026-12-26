"""Institutional research and validation endpoints.

Every number here comes from a real series fetched by an adapter or from a
recorded run. When no adapter exists the endpoint answers ``409`` with the
reason instead of returning a placeholder. Nothing in this router places an
order, and a backtest status is derived from the full validation battery.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data import sources
from app.database import get_db
from app.enums import AuditOutcome, MarketDivision
from app.markets import behaviour
from app.models import AutomationJob, BacktestRecord, MarketBehaviourProfile, User
from app.orchestration import risk_metrics
from app.research import backtest, strategies
from app.research.datafeed import DataUnavailable, SeriesRequest, source_for
from app.research.scheduler import default_jobs, ensure_jobs, run_lab_cycle
from app.research.series import PriceSeries
from app.security.audit import record_audit
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/research", tags=["research"])

ResearchReader = Annotated[User, Depends(require_permission("research.read"))]
ResearchOperator = Annotated[User, Depends(require_permission("research.operate"))]
DbSession = Annotated[Session, Depends(get_db)]


class CostModelIn(BaseModel):
    fee_bps: float = Field(default=0.0, ge=0, le=500)
    spread_bps: float = Field(default=1.0, ge=0, le=500)
    slippage_bps: float = Field(default=0.5, ge=0, le=500)
    funding_bps: float | None = Field(default=None, ge=-500, le=500)
    funding_interval_hours: float = Field(default=8.0, gt=0, le=24)


class StrategyIn(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    params: dict[str, float] = Field(default_factory=dict)


class BacktestIn(BaseModel):
    division: str = "deriv"
    symbol: str = Field(min_length=1, max_length=48)
    count: int = Field(default=500, ge=32, le=5000)
    strategy: StrategyIn
    costs: CostModelIn = Field(default_factory=CostModelIn)
    starting_equity: float = Field(default=10_000.0, gt=0)
    timeframe: str = Field(default="ticks", max_length=16)


class ProfileIn(BaseModel):
    division: str = "deriv"
    symbol: str = Field(min_length=1, max_length=48)
    count: int = Field(default=500, ge=32, le=5000)


class BacktestOut(BaseModel):
    id: int
    symbol: str
    timeframe: str
    status: str
    report: dict[str, object]
    created_at: datetime


class ProfileOut(BaseModel):
    division: str
    symbol: str
    regime: str
    volatility: float | None
    trend_strength: float | None
    version: int
    sample_size: int
    confidence: str
    risk_profile: str
    strategy_compatibility: dict[str, float]
    session_behaviour: dict[str, float]
    pattern_frequency: dict[str, float]
    valid_from: datetime
    note: str = (
        "Measured from the instrument's own bars. Volatility is per bar, not annualised. "
        "Compatibility scores are descriptive, not a performance claim."
    )


class JobOut(BaseModel):
    name: str
    division: str
    symbol: str
    cadence_minutes: int
    status: str
    last_run_at: datetime | None
    next_run_at: datetime | None
    last_outcome: dict[str, object] | None


class LabRunOut(BaseModel):
    job: str
    division: str
    symbol: str
    status: str
    series_bars: int
    detail: dict[str, object]


class StrategyOut(BaseModel):
    key: str
    family: str
    params: dict[str, float]
    fingerprint: str


class RiskOut(BaseModel):
    symbol: str
    division: str
    source: str
    bars: int
    measurements: dict[str, object]


async def _load_series(division: str, symbol: str, count: int) -> PriceSeries:
    source = source_for(division)
    return await source.fetch(SeriesRequest(division=division, symbol=symbol, count=count))


@router.get("/strategies", response_model=list[StrategyOut])
def list_strategies(_: ResearchReader) -> list[StrategyOut]:
    return [
        StrategyOut(
            key=spec.key,
            family=spec.family,
            params=dict(spec.resolved()),
            fingerprint=spec.fingerprint(),
        )
        for spec in strategies.catalogue()
    ]


@router.post("/backtests", response_model=BacktestOut, status_code=201)
async def run_backtest(
    payload: BacktestIn,
    request: Request,
    user: ResearchOperator,
    db: DbSession,
) -> BacktestOut:
    try:
        spec = strategies.build_spec(payload.strategy.key, payload.strategy.params)
    except strategies.StrategyError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    try:
        series = await _load_series(payload.division, payload.symbol, payload.count)
    except DataUnavailable as error:
        record_audit(
            action="research.backtest",
            actor_user_id=user.id,
            resource_type="market_data",
            resource_id=payload.symbol,
            outcome=AuditOutcome.FAILURE,
            request=request,
            detail={"reason": str(error)},
        )
        raise HTTPException(status_code=409, detail=str(error)) from error

    costs = backtest.CostModel(
        fee_bps=payload.costs.fee_bps,
        spread_bps=payload.costs.spread_bps,
        slippage_bps=payload.costs.slippage_bps,
        funding_bps=payload.costs.funding_bps,
        funding_interval_hours=payload.costs.funding_interval_hours,
    )
    report = backtest.evaluate(series, spec, costs=costs, starting_equity=payload.starting_equity)
    record = backtest.persist_report(db, report, created_by=user.id, timeframe=payload.timeframe)
    record_audit(
        action="research.backtest",
        actor_user_id=user.id,
        resource_type="backtest_record",
        resource_id=str(record.id),
        outcome=AuditOutcome.SUCCESS,
        request=request,
        detail={"symbol": payload.symbol, "strategy": spec.key, "status": report.status},
    )
    return BacktestOut(
        id=record.id,
        symbol=record.symbol,
        timeframe=record.timeframe,
        status=record.status,
        report=dict(record.metrics),
        created_at=record.started_at,
    )


@router.get("/backtests", response_model=list[BacktestOut])
def list_backtests(
    _: ResearchReader, db: DbSession, limit: int = Query(default=25, ge=1, le=100)
) -> list[BacktestOut]:
    rows = db.scalars(select(BacktestRecord).order_by(BacktestRecord.id.desc()).limit(limit)).all()
    return [
        BacktestOut(
            id=row.id,
            symbol=row.symbol,
            timeframe=row.timeframe,
            status=row.status,
            report=dict(row.metrics),
            created_at=row.started_at,
        )
        for row in rows
    ]


@router.post("/profiles", response_model=ProfileOut, status_code=201)
async def build_profile(
    payload: ProfileIn,
    request: Request,
    user: ResearchOperator,
    db: DbSession,
) -> ProfileOut:
    try:
        series = await _load_series(payload.division, payload.symbol, payload.count)
    except DataUnavailable as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    profile = behaviour.build_profile(series)
    row = behaviour.persist_profile(db, profile)
    record_audit(
        action="research.profile",
        actor_user_id=user.id,
        resource_type="market_behaviour_profile",
        resource_id=str(row.id),
        outcome=AuditOutcome.SUCCESS,
        request=request,
        detail={"symbol": payload.symbol, "regime": profile.regime},
    )
    return _profile_out(row)


@router.get("/profiles", response_model=list[ProfileOut])
def list_profiles(
    _: ResearchReader, db: DbSession, limit: int = Query(default=25, ge=1, le=100)
) -> list[ProfileOut]:
    rows = db.scalars(
        select(MarketBehaviourProfile).order_by(MarketBehaviourProfile.id.desc()).limit(limit)
    ).all()
    return [_profile_out(row) for row in rows]


def _float_map(value: object) -> dict[str, float]:
    if not isinstance(value, dict):
        return {}
    return {str(key): float(item) for key, item in value.items() if isinstance(item, int | float)}


def _as_int(value: object, default: int = 0) -> int:
    return int(value) if isinstance(value, int | float | str) else default


def _profile_out(row: MarketBehaviourProfile) -> ProfileOut:
    features = dict(row.features or {})
    return ProfileOut(
        division=row.division,
        symbol=row.symbol,
        regime=row.regime,
        volatility=float(row.volatility) if row.volatility is not None else None,
        trend_strength=float(row.trend_strength) if row.trend_strength is not None else None,
        version=row.version,
        sample_size=row.sample_size,
        confidence=str(features.get("confidence", "low")),
        risk_profile=str(features.get("risk_profile", "unknown")),
        strategy_compatibility=_float_map(features.get("strategy_compatibility")),
        session_behaviour=_float_map(features.get("session_behaviour")),
        pattern_frequency=_float_map(features.get("pattern_frequency")),
        valid_from=row.valid_from,
    )


def _jobs_out(db: Session) -> list[JobOut]:
    rows = db.scalars(
        select(AutomationJob).where(AutomationJob.kind == "research.lab").order_by(AutomationJob.name)
    ).all()
    jobs = []
    for row in rows:
        payload = dict(row.payload or {})
        outcome = payload.get("last_outcome")
        jobs.append(
            JobOut(
                name=row.name,
                division=str(payload.get("division", "")),
                symbol=str(payload.get("symbol", "")),
                cadence_minutes=_as_int(payload.get("cadence_minutes"), 0),
                status=row.status,
                last_run_at=row.last_run_at,
                next_run_at=row.next_run_at,
                last_outcome=dict(outcome) if isinstance(outcome, dict) else None,
            )
        )
    return jobs


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(_: ResearchReader, db: DbSession) -> list[JobOut]:
    return _jobs_out(db)


@router.get("/labs", response_model=list[JobOut])
def declared_labs(_: ResearchReader, db: DbSession) -> list[JobOut]:
    """The labs this deployment can run today, with their recorded state."""
    ensure_jobs(db, default_jobs())
    return _jobs_out(db)


@router.post("/labs/{name}/run", response_model=LabRunOut)
async def run_lab(
    name: str,
    request: Request,
    user: ResearchOperator,
    db: DbSession,
) -> LabRunOut:
    job = next((item for item in default_jobs() if item.name == name), None)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Unknown lab job: {name}")
    outcome = await run_lab_cycle(db, job)
    record_audit(
        action="research.lab.run",
        actor_user_id=user.id,
        resource_type="automation_job",
        resource_id=name,
        outcome=(AuditOutcome.SUCCESS if outcome.status == "completed" else AuditOutcome.FAILURE),
        request=request,
        detail={"status": outcome.status, "detail": outcome.detail},
    )
    if outcome.status == "skipped_no_data":
        raise HTTPException(
            status_code=409,
            detail={
                "status": outcome.status,
                "reason": outcome.detail.get("reason", "no data available"),
            },
        )
    return LabRunOut(
        job=outcome.job.name,
        division=outcome.job.division,
        symbol=outcome.job.symbol,
        status=outcome.status,
        series_bars=outcome.series_bars,
        detail=outcome.detail,
    )


@router.get("/risk/{symbol}", response_model=RiskOut)
async def instrument_risk(
    symbol: str,
    _: ResearchReader,
    division: str = "deriv",
    count: int = Query(default=1000, ge=32, le=5000),
) -> RiskOut:
    try:
        series = await _load_series(division, symbol, count)
    except DataUnavailable as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    returns = series.returns
    equity: list[float] = [10_000.0]
    for value in returns:
        equity.append(equity[-1] * (1.0 + value))
    measurement = risk_metrics.measure(returns=returns, equity=tuple(equity))
    return RiskOut(
        symbol=series.symbol,
        division=series.division,
        source=series.source,
        bars=len(series),
        measurements={
            **measurement.as_dict(),
            "note": (
                "VaR and CVaR are measured on the fetched bars at 95%. They describe the "
                "sample, not a forecast, and are not a position-size recommendation."
            ),
            "measured_at": datetime.now(UTC).isoformat(),
        },
    )


class DataSourceOut(BaseModel):
    id: str
    provider: str
    url: str
    licence: str
    licence_url: str
    status: str
    usage: list[str]
    divisions: list[str]
    timeframes: list[str]
    instruments: str
    verified_at: str
    notes: str


class DataCoverageOut(BaseModel):
    divisions: dict[str, list[str]]
    sources: list[DataSourceOut]
    note: str


@router.get("/data-sources", response_model=DataCoverageOut)
async def data_sources(_: ResearchReader) -> DataCoverageOut:
    """What data exists per division and what it may be used for.

    Only sources whose licence permits a decision are listed under a division,
    so a division with an empty list has no decision-grade history.
    """

    return DataCoverageOut(
        divisions={
            division.value: [entry.id for entry in sources.usable_sources(division, sources.Usage.DECISION)]
            for division in MarketDivision
        },
        sources=[DataSourceOut(**row) for row in sources.registry_rows()],
        note=(
            "A source absent from a division's list may still be readable for research; "
            "see docs/data/DATA_LICENSING_PROVENANCE.md. No entry here is a live connection."
        ),
    )


@router.get("/data-sources/{source_id}", response_model=DataSourceOut)
async def data_source(source_id: str, _: ResearchReader) -> DataSourceOut:
    try:
        return DataSourceOut(**sources.source(source_id).as_dict())
    except sources.SourceNotPermitted as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
