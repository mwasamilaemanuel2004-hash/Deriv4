"""Can this instrument be traded with this balance at this risk?

A trade is unsuitable when the smallest stake the venue accepts already costs
more than the risk budget, or when spread and commission consume the edge. The
check is arithmetic on numbers the caller supplies; it never assumes a venue
specification it was not given.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class InstrumentCosts:
    symbol: str
    min_stake: Decimal
    #: Round-turn cost in account currency for the smallest stake.
    spread_cost: Decimal = Decimal(0)
    commission: Decimal = Decimal(0)
    #: Stop distance as a fraction of price, when the caller knows it.
    stop_distance_pct: Decimal | None = None


@dataclass(frozen=True)
class Suitability:
    symbol: str
    suitable: bool
    risk_budget: Decimal
    total_cost: Decimal
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "suitable": self.suitable,
            "risk_budget": f"{self.risk_budget:.4f}",
            "total_cost": f"{self.total_cost:.4f}",
            "reasons": list(self.reasons),
        }


def assess(*, equity: Decimal, risk_fraction: Decimal, costs: InstrumentCosts) -> Suitability:
    if equity <= 0:
        raise ValueError("equity must be positive")
    if not (Decimal(0) < risk_fraction <= Decimal("1")):
        raise ValueError("risk_fraction must be a fraction between 0 and 1")

    budget = equity * risk_fraction
    total_cost = costs.min_stake + costs.spread_cost + costs.commission
    reasons: list[str] = []

    if costs.min_stake > budget:
        reasons.append(
            f"the minimum stake {costs.min_stake} exceeds the {risk_fraction:.2%} risk budget {budget:.4f}"
        )
    if total_cost > budget:
        reasons.append(
            f"the smallest trade costs {total_cost:.4f} before any market move, more than the risk budget"
        )
    if costs.stop_distance_pct is not None and costs.stop_distance_pct <= 0:
        reasons.append("the stop distance is zero, so risk per unit cannot be bounded")

    suitable = not reasons
    if suitable:
        reasons.append(f"the smallest trade costs {total_cost:.4f} against a risk budget of {budget:.4f}")
    return Suitability(
        symbol=costs.symbol,
        suitable=suitable,
        risk_budget=budget,
        total_cost=total_cost,
        reasons=tuple(reasons),
    )
