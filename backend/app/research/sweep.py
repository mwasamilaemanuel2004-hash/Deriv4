"""Walk-forward parameter sweep over the moving-average crossover.

A sweep is a search, so its output is the best of N candidates. The best of N is
upward-biased by construction: on a series with no edge at all, some candidate
still wins. This module therefore returns the whole distribution, the rank of the
winner in the in-sample ordering, and a fixed list of caveats, and it never
labels a candidate "profitable". The status of each candidate is the status
`app.research.backtest.evaluate` gave it, reasons included.
"""

from dataclasses import dataclass, field
from statistics import median

from app.research.backtest import CostModel, ProofReport, ValidationPolicy, evaluate
from app.research.series import PriceSeries
from app.research.strategies import build_spec

STRATEGY_KEY = "trend.sma_cross"

CAVEATS: tuple[str, ...] = (
    "The best of N trials is upward-biased: on a series with no edge, some "
    "candidate still wins. The median and the share of positive candidates "
    "describe the search; the winner does not.",
    "Selecting on out-of-sample results consumes them. A selected candidate needs "
    "a further untouched period before its performance means anything.",
    "A candidate whose status is not 'validated' failed at least one gate. Read "
    "its reasons before reading its profit.",
    "Transaction costs, spread and slippage are the cost model's assumption, not a "
    "measurement of this market.",
)


class SweepError(ValueError):
    """The sweep cannot be run with these parameters."""


@dataclass(frozen=True)
class Candidate:
    fast: int
    slow: int
    status: str
    in_sample_net_profit: float | None
    out_of_sample_net_profit: float | None
    out_of_sample_profit_factor: float | None
    positive_window_fraction: float
    reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def key(self) -> str:
        return f"{STRATEGY_KEY}[{self.fast}/{self.slow}]"

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "fast": self.fast,
            "slow": self.slow,
            "status": self.status,
            "in_sample_net_profit": self.in_sample_net_profit,
            "out_of_sample_net_profit": self.out_of_sample_net_profit,
            "out_of_sample_profit_factor": self.out_of_sample_profit_factor,
            "positive_window_fraction": round(self.positive_window_fraction, 6),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class SweepReport:
    symbol: str
    division: str
    source: str
    sample_size: int
    trials: int
    candidates: tuple[Candidate, ...]
    best: Candidate | None
    median_out_of_sample_net_profit: float | None
    positive_fraction: float
    in_sample_rank_of_best: int | None
    selection_rule: str
    caveats: tuple[str, ...] = CAVEATS

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "division": self.division,
            "source": self.source,
            "sample_size": self.sample_size,
            "trials": self.trials,
            "best": self.best.as_dict() if self.best else None,
            "median_out_of_sample_net_profit": self.median_out_of_sample_net_profit,
            "positive_fraction": round(self.positive_fraction, 6),
            "in_sample_rank_of_best": self.in_sample_rank_of_best,
            "selection_rule": self.selection_rule,
            "candidates": [candidate.as_dict() for candidate in self.candidates],
            "caveats": list(self.caveats),
        }


def _candidate(report: ProofReport) -> Candidate:
    windows = report.walk_forward
    positive = sum(1 for window in windows if window.net_profit > 0)
    fraction = positive / len(windows) if windows else 0.0
    return Candidate(
        fast=int(report.spec.resolved()["fast"]),
        slow=int(report.spec.resolved()["slow"]),
        status=report.status,
        in_sample_net_profit=_number(report.in_sample.get("net_profit")),
        out_of_sample_net_profit=_number(report.out_of_sample.get("net_profit")),
        out_of_sample_profit_factor=_number(report.out_of_sample.get("profit_factor")),
        positive_window_fraction=fraction,
        reasons=report.reasons,
    )


def _number(value: float | int | None) -> float | None:
    return None if value is None else float(value)


def _pairs(fast: tuple[int, ...], slow: tuple[int, ...]) -> list[tuple[int, int]]:
    pairs: list[tuple[int, int]] = []
    for fast_window in fast:
        for slow_window in slow:
            if int(fast_window) < 2 or int(slow_window) < 2:
                raise SweepError("every window must be at least 2")
            if int(fast_window) >= int(slow_window):
                continue
            pairs.append((int(fast_window), int(slow_window)))
    return pairs


def sweep_moving_average_crossover(
    series: PriceSeries,
    *,
    fast: tuple[int, ...] = (4, 6, 8, 10, 12, 16),
    slow: tuple[int, ...] = (12, 18, 24, 30, 40, 50),
    costs: CostModel | None = None,
    policy: ValidationPolicy | None = None,
    starting_equity: float = 10_000.0,
    seed: int = 0,
) -> SweepReport:
    """Evaluate every ``fast``/``slow`` pair and report the search honestly."""

    pairs = _pairs(fast, slow)
    if len(pairs) < 2:
        raise SweepError("a sweep needs at least two valid fast/slow pairs")

    candidates = tuple(
        _candidate(
            evaluate(
                series,
                build_spec(STRATEGY_KEY, {"fast": fast_window, "slow": slow_window}),
                costs=costs,
                policy=policy,
                starting_equity=starting_equity,
                seed=seed,
            )
        )
        for fast_window, slow_window in pairs
    )

    # A candidate the gate could not measure is not a candidate: it has no
    # out-of-sample result to compare, and including it would let an
    # `insufficient_data` row win on a default of zero.
    measured = [
        candidate
        for candidate in candidates
        if candidate.status != "insufficient_data" and candidate.out_of_sample_net_profit is not None
    ]
    best = (
        max(measured, key=lambda candidate: candidate.out_of_sample_net_profit or 0.0) if measured else None
    )
    ranked_in_sample = sorted(
        measured, key=lambda candidate: candidate.in_sample_net_profit or 0.0, reverse=True
    )
    rank = ranked_in_sample.index(best) + 1 if best is not None and best in ranked_in_sample else None

    return SweepReport(
        symbol=series.symbol,
        division=series.division,
        source=series.source,
        sample_size=len(series),
        trials=len(candidates),
        candidates=candidates,
        best=best,
        median_out_of_sample_net_profit=(
            median([candidate.out_of_sample_net_profit or 0.0 for candidate in measured])
            if measured
            else None
        ),
        positive_fraction=(
            sum(1 for candidate in measured if (candidate.out_of_sample_net_profit or 0.0) > 0)
            / len(measured)
            if measured
            else 0.0
        ),
        in_sample_rank_of_best=rank,
        selection_rule=(
            "highest out-of-sample net profit among candidates the proof gate could "
            "measure; the winner's status and reasons are reported with it"
        ),
    )
