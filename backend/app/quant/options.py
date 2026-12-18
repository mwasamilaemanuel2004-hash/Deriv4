"""Option strategy analytics.

A strategy is a set of legs; the analysis is computed on a price grid wide
enough to contain every strike, and unbounded profit or loss is reported as such
instead of being silently clipped to the edge of the grid. Premiums are per
contract unit and are included in the payoff, so a credit strategy shows the
credit it collects.
"""

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

from app.quant.stochastic import Greeks, black_scholes


class OptionStrategyError(ValueError):
    """The leg set is not well defined."""


@dataclass(frozen=True)
class Leg:
    """One option leg. ``quantity`` is positive for long, negative for short."""

    strike: float
    kind: str
    premium: float
    quantity: float = 1.0
    expiry_years: float | None = None

    def __post_init__(self) -> None:
        if self.strike <= 0:
            raise OptionStrategyError("strike must be positive")
        if self.kind.lower() not in {"call", "put"}:
            raise OptionStrategyError("kind must be 'call' or 'put'")
        if self.premium < 0:
            raise OptionStrategyError("premium must not be negative")
        if self.quantity == 0:
            raise OptionStrategyError("quantity must not be zero")

    @property
    def normalised_kind(self) -> str:
        return self.kind.lower()

    def intrinsic(self, spot: NDArray[np.float64]) -> NDArray[np.float64]:
        if self.normalised_kind == "call":
            return np.maximum(spot - self.strike, 0.0)
        return np.maximum(self.strike - spot, 0.0)

    def payoff(self, spot: NDArray[np.float64]) -> NDArray[np.float64]:
        return self.quantity * (self.intrinsic(spot) - self.premium)


@dataclass(frozen=True)
class StrategyAnalysis:
    max_profit: float | None
    max_loss: float | None
    breakevens: tuple[float, ...]
    profit_unbounded: bool
    loss_unbounded: bool
    grid_low: float
    grid_high: float
    payoff_at_grid_low: float
    payoff_at_grid_high: float

    def as_dict(self) -> dict[str, object]:
        return {
            "max_profit": self.max_profit,
            "max_loss": self.max_loss,
            "breakevens": list(self.breakevens),
            "profit_unbounded": self.profit_unbounded,
            "loss_unbounded": self.loss_unbounded,
            "grid_low": self.grid_low,
            "grid_high": self.grid_high,
            "payoff_at_grid_low": self.payoff_at_grid_low,
            "payoff_at_grid_high": self.payoff_at_grid_high,
        }


def payoff_curve(legs: tuple[Leg, ...], spot: ArrayLike) -> NDArray[np.float64]:
    """Total profit at expiry for a set of legs over the given prices."""

    if not legs:
        raise OptionStrategyError("at least one leg is required")
    prices = np.asarray(spot, dtype=float)
    if prices.ndim != 1 or prices.size == 0:
        raise OptionStrategyError("spot must be a non-empty 1-D array")
    if np.any(prices <= 0):
        raise OptionStrategyError("spot prices must be positive")
    total = np.zeros(prices.size)
    for leg in legs:
        total += leg.payoff(prices)
    return total


def analyse_strategy(
    legs: tuple[Leg, ...], *, grid_points: int = 4001, span: float = 3.0
) -> StrategyAnalysis:
    """Maximum profit, maximum loss and breakevens for a set of legs."""

    if not legs:
        raise OptionStrategyError("at least one leg is required")
    if grid_points < 3:
        raise OptionStrategyError("grid_points must be at least 3")
    strikes = [leg.strike for leg in legs]
    low = max(min(strikes) / (1.0 + span), 1e-6)
    high = max(strikes) * (1.0 + span)
    grid = np.linspace(low, high, grid_points)
    curve = payoff_curve(legs, grid)

    # Net exposure to the underlying at expiry decides whether an extreme is
    # unbounded: a long call can appreciate forever, a naked short call cannot
    # lose more than the grid shows.
    net_call = sum(leg.quantity for leg in legs if leg.normalised_kind == "call")
    profit_unbounded = net_call > 0
    loss_unbounded = net_call < 0

    max_profit = None if profit_unbounded else float(curve.max())
    max_loss = None if loss_unbounded else float(curve.min())
    breakevens = _breakevens(grid, curve)
    return StrategyAnalysis(
        max_profit=max_profit,
        max_loss=max_loss,
        breakevens=breakevens,
        profit_unbounded=profit_unbounded,
        loss_unbounded=loss_unbounded,
        grid_low=float(grid[0]),
        grid_high=float(grid[-1]),
        payoff_at_grid_low=float(curve[0]),
        payoff_at_grid_high=float(curve[-1]),
    )


def _breakevens(grid: NDArray[np.float64], curve: NDArray[np.float64]) -> tuple[float, ...]:
    roots: list[float] = []
    for index in range(1, curve.size):
        previous, current = curve[index - 1], curve[index]
        if previous == 0.0:
            roots.append(float(grid[index - 1]))
        elif previous * current < 0.0:
            share = previous / (previous - current)
            roots.append(float(grid[index - 1] + share * (grid[index] - grid[index - 1])))
    if curve[-1] == 0.0:
        roots.append(float(grid[-1]))
    return tuple(roots)


def strategy_greeks(
    legs: tuple[Leg, ...],
    spot: float,
    rate: float,
    volatility: float,
    maturity: float,
) -> Greeks:
    """Aggregate Greeks for legs priced at the same volatility and maturity."""

    if not legs:
        raise OptionStrategyError("at least one leg is required")
    totals = {
        "price": 0.0,
        "delta": 0.0,
        "gamma": 0.0,
        "vega": 0.0,
        "theta": 0.0,
        "rho": 0.0,
        "vanna": 0.0,
        "volga": 0.0,
        "charm": 0.0,
    }
    for leg in legs:
        expiry = leg.expiry_years or maturity
        greeks = black_scholes(spot, leg.strike, rate, volatility, expiry, leg.normalised_kind)
        for name, value in greeks.as_dict().items():
            totals[name] += leg.quantity * value
    return Greeks(**totals)


def iron_condor(
    *,
    put_long: float,
    put_short: float,
    call_short: float,
    call_long: float,
    premiums: tuple[float, float, float, float],
    expiry_years: float | None = None,
) -> tuple[Leg, ...]:
    """Four-leg short-volatility structure with defined risk on both sides."""

    if not put_long < put_short < call_short < call_long:
        raise OptionStrategyError("strikes must satisfy put_long < put_short < call_short < call_long")
    return (
        Leg(put_long, "put", premiums[0], 1.0, expiry_years),
        Leg(put_short, "put", premiums[1], -1.0, expiry_years),
        Leg(call_short, "call", premiums[2], -1.0, expiry_years),
        Leg(call_long, "call", premiums[3], 1.0, expiry_years),
    )


def straddle(strike: float, call_premium: float, put_premium: float) -> tuple[Leg, ...]:
    return (Leg(strike, "call", call_premium, 1.0), Leg(strike, "put", put_premium, 1.0))


def strangle(
    put_strike: float, call_strike: float, put_premium: float, call_premium: float
) -> tuple[Leg, ...]:
    if put_strike >= call_strike:
        raise OptionStrategyError("put strike must be below the call strike")
    return (Leg(put_strike, "put", put_premium, 1.0), Leg(call_strike, "call", call_premium, 1.0))


def max_pain(open_interest: dict[float, tuple[float, float]]) -> float:
    """Strike at which the total value of open contracts is lowest.

    ``open_interest`` maps strike to ``(call_open_interest, put_open_interest)``.
    This is a statement about open interest only; it is not a forecast.
    """

    if not open_interest:
        raise OptionStrategyError("open_interest must not be empty")
    strikes = sorted(open_interest)
    best_strike = strikes[0]
    best_cost = float("inf")
    for candidate in strikes:
        cost = 0.0
        for strike in strikes:
            calls, puts = open_interest[strike]
            if calls < 0 or puts < 0:
                raise OptionStrategyError("open interest must not be negative")
            cost += calls * max(candidate - strike, 0.0)
            cost += puts * max(strike - candidate, 0.0)
        if cost < best_cost:
            best_cost, best_strike = cost, candidate
    return float(best_strike)


def put_call_ratio(call_volume: float, put_volume: float) -> float:
    if call_volume < 0 or put_volume < 0:
        raise OptionStrategyError("volumes must not be negative")
    if call_volume == 0:
        raise OptionStrategyError("call volume is zero; the ratio is undefined")
    return float(put_volume / call_volume)
