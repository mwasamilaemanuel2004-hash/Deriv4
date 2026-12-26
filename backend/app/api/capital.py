"""Capital planning API.

Three read-only answers: what a balance can trade, what a target demands, and
whether the current hour is the right one for a market. Nothing here places an
order or changes a limit.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.capital import checklist, feasibility, sessions, suitability, tiers
from app.enums import MarketDivision
from app.models import User
from app.orchestration.risk_guardian import RiskLimits
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/capital", tags=["capital"])

Reader = Annotated[User, Depends(require_permission("system.read"))]


class PlanOut(BaseModel):
    amount: str
    currency: str
    tier: str
    tier_label: str
    focus: list[str]
    caution: str
    growth: dict[str, object]


class SuitabilityIn(BaseModel):
    equity: Decimal = Field(gt=0)
    risk_fraction: Decimal = Field(default=Decimal("0.01"), gt=0, le=1)
    symbol: str = Field(min_length=1, max_length=32)
    min_stake: Decimal = Field(ge=0)
    spread_cost: Decimal = Field(default=Decimal(0), ge=0)
    commission: Decimal = Field(default=Decimal(0), ge=0)
    stop_distance_pct: Decimal | None = Field(default=None, ge=0)


class ChecklistIn(BaseModel):
    division: MarketDivision
    equity: Decimal = Field(gt=0)
    risk_amount: Decimal = Field(ge=0)
    reward_amount: Decimal = Field(ge=0)
    trades_today: int = Field(default=0, ge=0)
    daily_loss: Decimal = Field(default=Decimal(0), ge=0)
    stake: Decimal | None = Field(default=None, gt=0)
    previous_stake: Decimal | None = Field(default=None, gt=0)
    daily_loss_limit: Decimal | None = Field(default=None, gt=0)
    max_trades_per_day: int = Field(default=3, ge=1, le=20)


@router.get("/sessions")
def get_sessions(user: Reader, at: datetime | None = Query(default=None)) -> dict[str, object]:
    moment = at or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return {
        "at": moment.isoformat(),
        "timezone_note": "Windows are computed in UTC and shown in EAT (UTC+3).",
        "markets": sessions.snapshot(moment),
    }


@router.get("/plan", response_model=PlanOut)
def get_plan(
    user: Reader,
    amount: Decimal = Query(gt=0),
    currency: str = Query(default="USD", min_length=3, max_length=8),
    target: Decimal | None = Query(default=None, gt=0),
    days: int | None = Query(default=None, ge=1, le=3650),
) -> PlanOut:
    tier = tiers.classify(amount)
    profile = tiers.profile_for(tier)
    growth: dict[str, object]
    if target is None or days is None:
        growth = {
            "verdict": "not_requested",
            "reasons": ["supply target and days to evaluate a growth objective"],
        }
    else:
        growth = feasibility.plan(start=amount, target=target, days=days).as_dict()
    return PlanOut(
        amount=str(amount),
        currency=currency.upper(),
        tier=tier.value,
        tier_label=profile.label,
        focus=list(profile.focus),
        caution=profile.caution,
        growth=growth,
    )


@router.post("/suitability")
def post_suitability(user: Reader, payload: SuitabilityIn) -> dict[str, object]:
    result = suitability.assess(
        equity=payload.equity,
        risk_fraction=payload.risk_fraction,
        costs=suitability.InstrumentCosts(
            symbol=payload.symbol,
            min_stake=payload.min_stake,
            spread_cost=payload.spread_cost,
            commission=payload.commission,
            stop_distance_pct=payload.stop_distance_pct,
        ),
    )
    return result.as_dict()


@router.post("/checklist")
def post_checklist(user: Reader, payload: ChecklistIn) -> dict[str, object]:
    limits = RiskLimits(
        daily_loss_limit=payload.daily_loss_limit,
        max_drawdown_pct=None,
        max_consecutive_losses=None,
        max_exposure_pct=None,
        max_position_size_pct=None,
        max_correlated_exposure_pct=None,
    )
    result = checklist.evaluate(
        checklist.ProposedTrade(
            division=payload.division,
            risk_amount=payload.risk_amount,
            reward_amount=payload.reward_amount,
            trades_today=payload.trades_today,
            daily_loss=payload.daily_loss,
            stake=payload.stake,
            previous_stake=payload.previous_stake,
        ),
        equity=payload.equity,
        limits=limits,
        now=datetime.now(UTC),
        max_trades_per_day=payload.max_trades_per_day,
    )
    return result.as_dict()
