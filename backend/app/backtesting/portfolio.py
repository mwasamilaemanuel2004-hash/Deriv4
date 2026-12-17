"""Do two strategies carry the same risk?

Three profitable single-instrument backtests are not a portfolio. If all three
earn their money in the same conditions, adding them multiplies the bet instead of
spreading it, and the drawdown of the combined book is the drawdown of one idea
held three times.

This module measures the co-movement and nothing more. It takes the equity curves
of independent runs, computes the correlation of their bar returns, and combines
them equal-weighted so the drawdown of the combination can be read. It does not
model shared margin, joint position limits, simultaneous exposure caps or
financing. Those belong to a portfolio engine, and this is the measurement that
would justify building one.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

Verdict = Literal["DIVERSIFIED", "CONCENTRATED", "INSUFFICIENT"]

#: Above this average pairwise correlation, the legs are treated as one bet.
CONCENTRATION_THRESHOLD = 0.7

NOTE = (
    "Equal-weighted combination of independent runs. Shared margin, joint position "
    "limits and simultaneous exposure are not modelled, so this is a co-movement "
    "measurement, not a portfolio risk figure."
)


class PortfolioError(ValueError):
    """The legs cannot be compared."""


@dataclass(frozen=True)
class Leg:
    symbol: str
    equity: tuple[float, ...]

    def __post_init__(self) -> None:
        if len(self.equity) < 3:
            raise PortfolioError(f"{self.symbol}: at least three equity points are required")
        if any(point <= 0 for point in self.equity):
            raise PortfolioError(f"{self.symbol}: equity must stay positive")

    @property
    def returns(self) -> tuple[float, ...]:
        return tuple(
            later / earlier - 1.0 for earlier, later in zip(self.equity, self.equity[1:], strict=False)
        )


@dataclass(frozen=True)
class Correlation:
    left: str
    right: str
    value: float

    def as_dict(self) -> dict[str, object]:
        return {"left": self.left, "right": self.right, "value": round(self.value, 6)}


@dataclass(frozen=True)
class PortfolioReport:
    symbols: tuple[str, ...]
    bars: int
    correlations: tuple[Correlation, ...]
    average_correlation: float | None
    combined_return_pct: float
    combined_max_drawdown_pct: float
    verdict: Verdict
    reasons: tuple[str, ...]
    note: str = NOTE

    def as_dict(self) -> dict[str, object]:
        return {
            "symbols": list(self.symbols),
            "bars": self.bars,
            "correlations": [item.as_dict() for item in self.correlations],
            "average_correlation": (
                None if self.average_correlation is None else round(self.average_correlation, 6)
            ),
            "combined_return_pct": round(self.combined_return_pct, 6),
            "combined_max_drawdown_pct": round(self.combined_max_drawdown_pct, 6),
            "verdict": self.verdict,
            "reasons": list(self.reasons),
            "note": self.note,
        }


def correlation(left: Sequence[float], right: Sequence[float]) -> float | None:
    """Pearson correlation, or ``None`` when either side has no variance."""

    if len(left) != len(right) or len(left) < 3:
        return None
    mean_left = sum(left) / len(left)
    mean_right = sum(right) / len(right)
    cov = sum((a - mean_left) * (b - mean_right) for a, b in zip(left, right, strict=False))
    var_left = sum((a - mean_left) ** 2 for a in left)
    var_right = sum((b - mean_right) ** 2 for b in right)
    if var_left <= 0 or var_right <= 0:
        return None
    return cov / (var_left**0.5 * var_right**0.5)


def _drawdown_pct(series: Sequence[float]) -> float:
    peak = series[0]
    worst = 0.0
    for point in series:
        peak = max(peak, point)
        worst = max(worst, (peak - point) / peak * 100.0)
    return worst


def legs_from_equity(equity_by_symbol: Mapping[str, Iterable[float]]) -> tuple[Leg, ...]:
    return tuple(Leg(symbol=symbol, equity=tuple(points)) for symbol, points in equity_by_symbol.items())


def analyse(legs: Sequence[Leg]) -> PortfolioReport:
    if not legs:
        raise PortfolioError("at least one leg is required")
    lengths = {len(leg.equity) for leg in legs}
    if len(lengths) > 1:
        raise PortfolioError(f"legs must cover the same number of bars, got {sorted(lengths)}")

    symbols = tuple(leg.symbol for leg in legs)
    correlations: list[Correlation] = []
    for index, left in enumerate(legs):
        for right in legs[index + 1 :]:
            value = correlation(left.returns, right.returns)
            if value is not None:
                correlations.append(Correlation(left=left.symbol, right=right.symbol, value=value))

    average = sum(item.value for item in correlations) / len(correlations) if correlations else None

    normalised = [[point / leg.equity[0] for point in leg.equity] for leg in legs]
    combined = [sum(column) / len(normalised) for column in zip(*normalised, strict=False)]

    reasons: list[str] = []
    if len(legs) < 2:
        verdict: Verdict = "INSUFFICIENT"
        reasons.append("one leg cannot be correlated with anything")
    elif average is None:
        verdict = "INSUFFICIENT"
        reasons.append("no pair had variance in both return series, so nothing could be compared")
    elif average > CONCENTRATION_THRESHOLD:
        verdict = "CONCENTRATED"
        reasons.append(
            f"average pairwise correlation {average:.3f} is above {CONCENTRATION_THRESHOLD}: "
            "these legs move together, so adding them concentrates the bet"
        )
    else:
        verdict = "DIVERSIFIED"
        reasons.append(f"average pairwise correlation {average:.3f} is at or below the threshold")

    return PortfolioReport(
        symbols=symbols,
        bars=len(legs[0].equity),
        correlations=tuple(correlations),
        average_correlation=average,
        combined_return_pct=(combined[-1] / combined[0] - 1.0) * 100.0,
        combined_max_drawdown_pct=_drawdown_pct(combined),
        verdict=verdict,
        reasons=tuple(reasons),
    )


def stored(report: dict[str, Any]) -> dict[str, Any]:
    value = report.get("portfolio")
    return dict(value) if isinstance(value, dict) else {}
