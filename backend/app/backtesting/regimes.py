"""Performance split by market regime.

The existing engine reports one number for the whole holdout. That number hides
the fact that a trend follower and a mean-reversion strategy cannot both be well
suited to the same market. This module slices the series into contiguous windows,
labels each window with the existing behaviour classifier, and runs the same
strategy and cost model on each window.

Two honest limits:

- The label comes from ``app.markets.behaviour.build_profile``, which classifies a
  window as ``trend_up``, ``trend_down`` or ``range`` from a linear fit. Volatility
  is recorded per window but not turned into a label, so "high volatility" is a
  number here, not a regime name.
- Windows are independent short tests, not one continuous equity curve. A strategy
  that only works when the position carries across a regime boundary will look
  worse here than it is.
"""

from dataclasses import dataclass, field
from statistics import fmean

from app.markets.behaviour import build_profile
from app.research.backtest import CostModel, run_backtest
from app.research.series import MIN_BARS, PriceSeries
from app.research.strategies import StrategySpec

MIN_BARS_PER_WINDOW = MIN_BARS * 2

CAVEATS: tuple[str, ...] = (
    "Each window is an independent test; positions do not carry across boundaries.",
    "Regime labels come from a linear fit over the window, so a window that turns "
    "mid-way is labelled by its dominant slope.",
    "Volatility is reported per window but is not a regime label. A 'high volatility' "
    "split is a threshold the reader chooses, not one this module asserts.",
    "Short windows produce few trades. A regime with one trade is an anecdote.",
)


class RegimeError(ValueError):
    """The series is too short to be split into regime windows."""


@dataclass(frozen=True)
class RegimeWindow:
    index: int
    regime: str
    start_index: int
    end_index: int
    bars: int
    volatility: float
    trend_strength: float
    net_profit: float
    trades: int
    profit_factor: float | None
    max_drawdown_pct: float

    def as_dict(self) -> dict[str, object]:
        return {
            "index": self.index,
            "regime": self.regime,
            "start_index": self.start_index,
            "end_index": self.end_index,
            "bars": self.bars,
            "volatility": round(self.volatility, 8),
            "trend_strength": round(self.trend_strength, 6),
            "net_profit": round(self.net_profit, 6),
            "trades": self.trades,
            "profit_factor": self.profit_factor,
            "max_drawdown_pct": round(self.max_drawdown_pct, 6),
        }


@dataclass(frozen=True)
class RegimeSummary:
    regime: str
    windows: int
    bars: int
    net_profit: float
    trades: int
    positive_windows: int
    mean_profit_factor: float | None
    worst_drawdown_pct: float
    mean_volatility: float

    def as_dict(self) -> dict[str, object]:
        return {
            "regime": self.regime,
            "windows": self.windows,
            "bars": self.bars,
            "net_profit": round(self.net_profit, 6),
            "trades": self.trades,
            "positive_windows": self.positive_windows,
            "mean_profit_factor": self.mean_profit_factor,
            "worst_drawdown_pct": round(self.worst_drawdown_pct, 6),
            "mean_volatility": round(self.mean_volatility, 8),
        }


@dataclass(frozen=True)
class RegimeReport:
    symbol: str
    division: str
    spec_key: str
    windows: tuple[RegimeWindow, ...]
    summaries: tuple[RegimeSummary, ...]
    caveats: tuple[str, ...] = field(default_factory=lambda: CAVEATS)

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "division": self.division,
            "spec_key": self.spec_key,
            "windows": [window.as_dict() for window in self.windows],
            "summaries": [summary.as_dict() for summary in self.summaries],
            "caveats": list(self.caveats),
        }


def analyse(
    series: PriceSeries,
    spec: StrategySpec,
    *,
    costs: CostModel | None = None,
    windows: int = 8,
    starting_equity: float = 10_000.0,
    bars_per_year: float = 252.0,
    seed: int = 0,
) -> RegimeReport:
    if windows < 2:
        raise RegimeError("at least two windows are required")
    size = len(series) // windows
    if size < MIN_BARS_PER_WINDOW:
        raise RegimeError(f"{len(series)} bars cannot fill {windows} windows of {MIN_BARS_PER_WINDOW} bars")

    cost_model = costs or CostModel()
    results: list[RegimeWindow] = []
    for index in range(windows):
        start = index * size
        stop = len(series) if index == windows - 1 else start + size
        window_series = series.slice(start, stop)
        profile = build_profile(window_series)
        result = run_backtest(
            window_series,
            spec,
            costs=cost_model,
            starting_equity=starting_equity,
            bars_per_year=bars_per_year,
            seed=seed,
        )
        results.append(
            RegimeWindow(
                index=index,
                regime=profile.regime,
                start_index=start,
                end_index=stop,
                bars=len(window_series),
                volatility=profile.volatility,
                trend_strength=profile.trend_strength,
                net_profit=float(result.metrics["net_profit"] or 0.0),
                trades=int(result.metrics["total_trades"] or 0),
                profit_factor=result.metrics["profit_factor"],
                max_drawdown_pct=float(result.metrics["max_drawdown_pct"] or 0.0),
            )
        )

    return RegimeReport(
        symbol=series.symbol,
        division=series.division,
        spec_key=spec.key,
        windows=tuple(results),
        summaries=_summaries(results),
    )


def _summaries(windows: list[RegimeWindow]) -> tuple[RegimeSummary, ...]:
    grouped: dict[str, list[RegimeWindow]] = {}
    for window in windows:
        grouped.setdefault(window.regime, []).append(window)
    summaries = []
    for regime, members in sorted(grouped.items()):
        factors = [item.profit_factor for item in members if item.profit_factor is not None]
        summaries.append(
            RegimeSummary(
                regime=regime,
                windows=len(members),
                bars=sum(item.bars for item in members),
                net_profit=sum(item.net_profit for item in members),
                trades=sum(item.trades for item in members),
                positive_windows=sum(1 for item in members if item.net_profit > 0),
                mean_profit_factor=round(fmean(factors), 6) if factors else None,
                worst_drawdown_pct=max(item.max_drawdown_pct for item in members),
                mean_volatility=fmean(item.volatility for item in members),
            )
        )
    return tuple(summaries)
