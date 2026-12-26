"""The reference point a strategy return is missing.

A 40% return means nothing on its own. Buy-and-hold over the same bars, with the
same costs, is the cheapest honest reference: it is the return an operator would
have earned by doing nothing clever. A strategy that cannot beat it has not
demonstrated skill, however good its profit factor looks.

The benchmark buys at the first close and sells at the last, paying one round
trip of costs. It is not a total-return index and it ignores funding, dividends
and financing; the note returned with every measurement says so.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from app.research.backtest import CostModel
from app.research.series import PriceSeries

Verdict = Literal["OUTPERFORMED", "MATCHED", "UNDERPERFORMED"]

NOTE = (
    "Buy-and-hold over the same bars, one round trip of costs. It is not a "
    "total-return index: dividends, funding and financing are ignored, so a "
    "long holding period understates the true cost of doing nothing."
)


def return_pct(equity: tuple[float, ...] | list[float]) -> float | None:
    """Percent change from the first equity point to the last."""

    if len(equity) < 2 or equity[0] == 0:
        return None
    return (equity[-1] / equity[0] - 1.0) * 100.0


@dataclass(frozen=True)
class Benchmark:
    net_return_pct: float
    max_drawdown_pct: float
    bars: int
    cost_bps: float
    note: str = NOTE

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": "buy_and_hold",
            "net_return_pct": round(self.net_return_pct, 6),
            "max_drawdown_pct": round(self.max_drawdown_pct, 6),
            "bars": self.bars,
            "cost_bps": round(self.cost_bps, 6),
            "note": self.note,
        }


@dataclass(frozen=True)
class Comparison:
    verdict: Verdict
    strategy_return_pct: float
    benchmark_return_pct: float
    excess_return_pct: float
    tolerance_pct: float
    note: str

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": "buy_and_hold",
            "verdict": self.verdict,
            "strategy_return_pct": round(self.strategy_return_pct, 6),
            "benchmark_return_pct": round(self.benchmark_return_pct, 6),
            "excess_return_pct": round(self.excess_return_pct, 6),
            "tolerance_pct": self.tolerance_pct,
            "note": self.note,
        }


def buy_and_hold(series: PriceSeries, *, costs: CostModel | None = None) -> Benchmark:
    model = costs or CostModel()
    first = series.prices[0]
    last = series.prices[-1]
    gross = (last / first - 1.0) * 100.0
    net = gross - model.total_bps / 100.0
    peak = series.prices[0]
    worst = 0.0
    for price in series.prices:
        peak = max(peak, price)
        worst = max(worst, (peak - price) / peak * 100.0)
    return Benchmark(
        net_return_pct=net,
        max_drawdown_pct=worst,
        bars=len(series.prices),
        cost_bps=model.total_bps,
    )


def compare(
    strategy_return: float,
    benchmark: Benchmark,
    *,
    tolerance_pct: float = 1.0,
) -> Comparison:
    """Classify a strategy return against the benchmark.

    ``tolerance_pct`` is the band inside which the two are called equal. A
    strategy that beats the benchmark by less than that has not demonstrated an
    edge over holding, and calling it outperformance would be generous.
    """

    if tolerance_pct < 0:
        raise ValueError("tolerance_pct cannot be negative")
    excess = strategy_return - benchmark.net_return_pct
    if excess > tolerance_pct:
        verdict: Verdict = "OUTPERFORMED"
    elif excess < -tolerance_pct:
        verdict = "UNDERPERFORMED"
    else:
        verdict = "MATCHED"
    return Comparison(
        verdict=verdict,
        strategy_return_pct=strategy_return,
        benchmark_return_pct=benchmark.net_return_pct,
        excess_return_pct=excess,
        tolerance_pct=tolerance_pct,
        note=(
            "Compared with buy-and-hold over the same bars. The caller states which "
            "window the strategy return covers. " + benchmark.note
        ),
    )


def stored(report: Mapping[str, Any]) -> dict[str, Any]:
    """The benchmark block a record carries, or an empty mapping.

    A record written before benchmarking existed has no block. Returning an empty
    mapping keeps "never measured" distinguishable from "measured and matched".
    """

    value = report.get("benchmark")
    return dict(value) if isinstance(value, dict) else {}
