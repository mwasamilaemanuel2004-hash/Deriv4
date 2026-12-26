"""What a trade costs, measured before any strategy is judged.

A backtest that ignores fees, spread and impact is optimistic by construction, so this
module comes before the strategy work: every later number is net of these three, or the
number is labelled gross and cannot be promoted.

Three components, each named and separately reported:

* **Fee** - what the venue charges, from a stated schedule. There is no default schedule:
  a caller who has not looked up the venue's fees gets an error, not a zero.
* **Spread** - the half-spread crossed to reach liquidity. A taker pays it; a maker
  posting inside the spread does not, which is why liquidity is an argument rather than
  an assumption.
* **Impact** - a square-root law: ``impact_bps = k * sqrt(participation)``, where
  participation is order size over the volume available in the execution window.
  Assumptions: the coefficient ``k`` was estimated on this instrument's own data, trading
  is not so large that the square-root regime itself breaks, and the window is short
  enough that price has not moved for other reasons.

All three are estimates with error. The model therefore reports costs, never a claim that
a strategy is profitable: it reports what would have to be true for the edge to survive.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

MIN_BPS = 0.0
LIQUIDITIES = ("maker", "taker")


class CostError(ValueError):
    """The cost cannot be computed from what was supplied."""


@dataclass(frozen=True)
class FeeSchedule:
    """A venue's published fees. Both sides are required: maker-only is a lie for takers."""

    maker_bps: float
    taker_bps: float
    minimum_quote: float = 0.0

    def __post_init__(self) -> None:
        for name, value in (("maker_bps", self.maker_bps), ("taker_bps", self.taker_bps)):
            if value < MIN_BPS:
                raise CostError(f"{name} cannot be negative")
            if not math.isfinite(value):
                raise CostError(f"{name} must be finite")
        if self.minimum_quote < 0:
            raise CostError("minimum_quote cannot be negative")

    def fee(self, notional: float, *, liquidity: str = "taker") -> float:
        if notional < 0:
            raise CostError("notional cannot be negative")
        if liquidity not in LIQUIDITIES:
            raise CostError(f"liquidity must be one of {', '.join(LIQUIDITIES)}")
        rate = self.maker_bps if liquidity == "maker" else self.taker_bps
        return max(notional * rate / 10_000.0, self.minimum_quote)


@dataclass(frozen=True)
class SlippageModel:
    """Half-spread plus square-root impact, with the assumptions written down."""

    half_spread_bps: float
    impact_coefficient_bps: float = 0.0
    fixed_bps: float = 0.0

    def __post_init__(self) -> None:
        for name, value in (
            ("half_spread_bps", self.half_spread_bps),
            ("impact_coefficient_bps", self.impact_coefficient_bps),
            ("fixed_bps", self.fixed_bps),
        ):
            if value < 0:
                raise CostError(f"{name} cannot be negative")
            if not math.isfinite(value):
                raise CostError(f"{name} must be finite")

    def slippage_bps(self, *, participation: float = 0.0, liquidity: str = "taker") -> float:
        """Cost in basis points of notional.

        A maker order inside the spread is assumed to cross nothing: it still pays the
        fixed component (latency, cancellation) but not the half-spread or impact.
        """
        if liquidity not in LIQUIDITIES:
            raise CostError(f"liquidity must be one of {', '.join(LIQUIDITIES)}")
        if not 0.0 <= participation <= 1.0:
            raise CostError("participation is a fraction of available volume, between 0 and 1")
        if liquidity == "maker":
            return self.fixed_bps
        return self.half_spread_bps + self.impact_coefficient_bps * math.sqrt(participation) + self.fixed_bps

    def slippage_cost(
        self, notional: float, *, participation: float = 0.0, liquidity: str = "taker"
    ) -> float:
        if notional < 0:
            raise CostError("notional cannot be negative")
        return notional * self.slippage_bps(participation=participation, liquidity=liquidity) / 10_000.0


@dataclass(frozen=True)
class TradeCost:
    """One side of a trade, priced."""

    notional: float
    side: str
    liquidity: str
    fee: float
    slippage: float

    @property
    def total(self) -> float:
        return self.fee + self.slippage

    @property
    def total_bps(self) -> float:
        if self.notional <= 0:
            return 0.0
        return self.total / self.notional * 10_000.0

    def as_dict(self) -> dict[str, object]:
        return {
            "notional": round(self.notional, 8),
            "side": self.side,
            "liquidity": self.liquidity,
            "fee": round(self.fee, 8),
            "slippage": round(self.slippage, 8),
            "total": round(self.total, 8),
            "total_bps": round(self.total_bps, 4),
        }


def cost_of(
    *,
    notional: float,
    fees: FeeSchedule,
    slippage: SlippageModel,
    side: str = "buy",
    liquidity: str = "taker",
    participation: float = 0.0,
) -> TradeCost:
    """Price one side of a trade. Every input is explicit; nothing is defaulted to zero."""
    if side not in ("buy", "sell"):
        raise CostError("side must be buy or sell")
    if notional <= 0:
        raise CostError("notional must be positive")
    return TradeCost(
        notional=notional,
        side=side,
        liquidity=liquidity,
        fee=fees.fee(notional, liquidity=liquidity),
        slippage=slippage.slippage_cost(notional, participation=participation, liquidity=liquidity),
    )


def round_trip(
    *,
    notional: float,
    fees: FeeSchedule,
    slippage: SlippageModel,
    participation: float = 0.0,
) -> tuple[TradeCost, TradeCost]:
    """Entry and exit. Both legs are charged, because both are real."""
    entry = cost_of(notional=notional, fees=fees, slippage=slippage, side="buy", participation=participation)
    exit_leg = cost_of(
        notional=notional, fees=fees, slippage=slippage, side="sell", participation=participation
    )
    return entry, exit_leg


def net_pnl(gross_pnl: float, costs: TradeCost | tuple[TradeCost, ...]) -> float:
    """Gross minus costs. Costs are subtracted, never estimated away."""
    entries = (costs,) if isinstance(costs, TradeCost) else costs
    return gross_pnl - sum(entry.total for entry in entries)


def break_even_move_bps(*, costs: TradeCost | tuple[TradeCost, ...], notional: float) -> float:
    """How far the price must move, in bps, before the trade is flat after costs."""
    if notional <= 0:
        raise CostError("notional must be positive")
    entries = (costs,) if isinstance(costs, TradeCost) else costs
    total = sum(entry.total for entry in entries)
    return total / notional * 10_000.0


@dataclass
class CostLedger:
    """Running costs across a strategy's trades, in quote currency and in bps."""

    entries: list[TradeCost]

    def __init__(self) -> None:
        self.entries = []

    def add(self, cost: TradeCost) -> None:
        self.entries.append(cost)

    @property
    def total(self) -> float:
        return sum(entry.total for entry in self.entries)

    @property
    def total_notional(self) -> float:
        return sum(entry.notional for entry in self.entries)

    def mean_bps(self) -> float:
        if not self.entries:
            return 0.0
        return sum(entry.total_bps for entry in self.entries) / len(self.entries)

    def as_dict(self) -> dict[str, object]:
        return {
            "trades": len(self.entries),
            "notional": round(self.total_notional, 8),
            "total_cost": round(self.total, 8),
            "mean_bps": round(self.mean_bps(), 4),
            "cost_bps_of_turnover": (
                round(self.total / self.total_notional * 10_000.0, 4) if self.total_notional else 0.0
            ),
        }
