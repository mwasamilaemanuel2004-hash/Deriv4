"""Dynamic risk: adjust today's risk budget, never above the class ceiling.

A fixed risk-per-trade is the safest default and the wrong answer in every state of the world.
When the regime is hostile, volatility is extreme, drawdown is accumulating or the data is
stale, the correct budget is smaller. When conditions are clean, the correct budget is the
class base, not more.

So the multiplier ranges from 0.25x to 1.0x of the class budget. It can fall immediately and
recover only to the ceiling. Raising risk above the class base is not a dynamic adjustment;
it is a Hard Risk limit change, and this module refuses to pretend otherwise.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.capital.classes import CapitalPosition

FLOOR_MULTIPLIER = Decimal("0.25")
CEILING_MULTIPLIER = Decimal("1.0")


class ConditionError(ValueError):
    """The market-condition inputs are outside their defined ranges."""


@dataclass(frozen=True)
class MarketCondition:
    """What the system knows about conditions right now. Ranges are validated, not trusted."""

    regime_quality: Decimal  # 0..1: how well the strategy's regime evidence holds
    volatility_percentile: Decimal  # 0..1: where current volatility sits historically
    recent_drawdown_pct: Decimal  # >= 0: drawdown from peak, in percent of equity
    data_age_seconds: int  # age of the freshest required feed

    def __post_init__(self) -> None:
        for name in ("regime_quality", "volatility_percentile"):
            value = getattr(self, name)
            if not value.is_finite() or not Decimal("0") <= value <= Decimal("1"):
                raise ConditionError(f"{name} must be between 0 and 1")
        if not self.recent_drawdown_pct.is_finite() or self.recent_drawdown_pct < 0:
            raise ConditionError("recent_drawdown_pct cannot be negative")
        if self.data_age_seconds < 0:
            raise ConditionError("data_age_seconds cannot be negative")


@dataclass(frozen=True)
class RiskBudget:
    base: Decimal
    effective: Decimal
    multiplier: Decimal
    reasons: tuple[str, ...]
    halted: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "base": str(self.base),
            "effective": str(self.effective),
            "multiplier": str(self.multiplier),
            "reasons": list(self.reasons),
            "halted": self.halted,
            "ceiling": "the class base; a higher budget needs a Hard Risk limit change",
        }


def budget_for(
    position: CapitalPosition, condition: MarketCondition, *, data_budget_seconds: int = 60
) -> RiskBudget:
    """Scale the class risk budget down for hostile conditions; never scale it up."""
    base = position.risk_budget
    multiplier = CEILING_MULTIPLIER
    reasons: list[str] = []

    if condition.data_age_seconds > data_budget_seconds:
        return RiskBudget(
            base=base,
            effective=Decimal("0"),
            multiplier=Decimal("0"),
            reasons=(
                f"DATA_STALE: freshest feed is {condition.data_age_seconds}s old, "
                f"budget is {data_budget_seconds}s",
            ),
            halted=True,
        )

    if condition.regime_quality < Decimal("0.5"):
        multiplier *= Decimal("0.5")
        reasons.append(f"REGIME_UNPROVEN: quality {condition.regime_quality} below 0.5")
    elif condition.regime_quality < Decimal("0.75"):
        multiplier *= Decimal("0.75")
        reasons.append(f"REGIME_MIXED: quality {condition.regime_quality} below 0.75")

    if condition.volatility_percentile > Decimal("0.9"):
        multiplier *= Decimal("0.5")
        reasons.append(f"VOLATILITY_EXTREME: {condition.volatility_percentile} percentile")
    elif condition.volatility_percentile > Decimal("0.8"):
        multiplier *= Decimal("0.75")
        reasons.append(f"VOLATILITY_HIGH: {condition.volatility_percentile} percentile")

    if condition.recent_drawdown_pct >= Decimal("20"):
        multiplier *= Decimal("0.25")
        reasons.append(f"DRAWDOWN_SEVERE: {condition.recent_drawdown_pct}% from peak")
    elif condition.recent_drawdown_pct >= Decimal("10"):
        multiplier *= Decimal("0.5")
        reasons.append(f"DRAWDOWN_ACTIVE: {condition.recent_drawdown_pct}% from peak")

    if multiplier < FLOOR_MULTIPLIER:
        multiplier = FLOOR_MULTIPLIER
        reasons.append("FLOOR_APPLIED: 0.25x of the class budget is the minimum that still trades")
    if multiplier > CEILING_MULTIPLIER:  # pragma: no cover - defensive
        multiplier = CEILING_MULTIPLIER
    if not reasons:
        reasons.append("CONDITIONS_CLEAN: class base budget in force")
    effective = (base * multiplier).quantize(Decimal("0.0001"))
    return RiskBudget(
        base=base, effective=effective, multiplier=multiplier, reasons=tuple(reasons), halted=False
    )
