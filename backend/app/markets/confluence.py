"""Multi-timeframe confluence: does the same chart say the same thing at every scale?

A trend on one timeframe is noise on another. Reading a single scale and calling it the
environment is the most common way a chart analysis is confidently wrong, so this module
resamples the same candles to coarser scales and compares the reads.

The verdict is deliberately narrow:

* ``aligned_up`` / ``aligned_down`` — every readable timeframe named the same direction;
* ``mixed`` — the timeframes disagree, and each one's read is reported;
* ``insufficient`` — too few bars to read more than one scale.

A factor that cannot be read (not enough bars after resampling) is listed in
``skipped_factors`` rather than silently dropped, because a confluence of two timeframes
presented as three is a false claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.markets.chart_reading import ChartRead, ChartReadError, read_chart
from app.research.series import Candle, CandleSeries, SeriesError

Verdict = Literal["aligned_up", "aligned_down", "mixed", "insufficient"]


class ConfluenceError(ValueError):
    """The series cannot be resampled as asked."""


def resample(series: CandleSeries, factor: int) -> CandleSeries:
    """Aggregate ``factor`` consecutive candles into one.

    The last group is kept even when it is incomplete, and the result says so through its
    own bar count rather than pretending the group was full.
    """
    if factor < 1:
        raise ConfluenceError("a resample factor is one or more")
    if factor == 1:
        return series
    groups: list[list[Candle]] = [
        list(series.candles[index : index + factor]) for index in range(0, len(series.candles), factor)
    ]
    candles = tuple(
        Candle(
            start=group[0].start,
            open=group[0].open,
            high=max(item.high for item in group),
            low=min(item.low for item in group),
            close=group[-1].close,
            volume=sum(item.volume for item in group),
        )
        for group in groups
        if group
    )
    return CandleSeries(
        symbol=series.symbol,
        division=series.division,
        source=f"{series.source}|resampled:{factor}",
        timeframe=f"{series.timeframe}x{factor}",
        interval_seconds=series.interval_seconds * factor,
        candles=candles,
    )


@dataclass(frozen=True)
class TimeframeRead:
    factor: int
    timeframe: str
    bars: int
    environment: str
    confidence: float
    direction: Literal["up", "down", "none"]

    def as_dict(self) -> dict[str, object]:
        return {
            "factor": self.factor,
            "timeframe": self.timeframe,
            "bars": self.bars,
            "environment": self.environment,
            "confidence": round(self.confidence, 4),
            "direction": self.direction,
        }


@dataclass(frozen=True)
class Confluence:
    symbol: str
    verdict: Verdict
    strength: float
    reads: tuple[TimeframeRead, ...]
    skipped_factors: tuple[int, ...]
    notes: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "verdict": self.verdict,
            "strength": round(self.strength, 4),
            "timeframes": [read.as_dict() for read in self.reads],
            "skipped_factors": list(self.skipped_factors),
            "notes": list(self.notes),
        }


def _direction(environment: str) -> Literal["up", "down", "none"]:
    if environment == "trending_up":
        return "up"
    if environment == "trending_down":
        return "down"
    return "none"


def read_confluence(
    series: CandleSeries,
    *,
    factors: tuple[int, ...] = (1, 4, 16),
    window: int = 40,
) -> Confluence:
    """Read every scale that has enough bars and compare the directions."""
    reads: list[TimeframeRead] = []
    skipped: list[int] = []
    for factor in factors:
        try:
            resampled = resample(series, factor)
            read: ChartRead = read_chart(resampled, window=window)
        except (ChartReadError, ConfluenceError, SeriesError):
            skipped.append(factor)
            continue
        reads.append(
            TimeframeRead(
                factor=factor,
                timeframe=resampled.timeframe,
                bars=len(resampled.candles),
                environment=read.environment,
                confidence=read.confidence,
                direction=_direction(read.environment),
            )
        )

    notes: list[str] = []
    if skipped:
        notes.append(
            "these factors were skipped because the series is too short to read them: "
            + ", ".join(str(factor) for factor in skipped)
        )
    directions = {read.direction for read in reads if read.direction != "none"}
    if len(reads) < 2:
        return Confluence(
            symbol=series.symbol,
            verdict="insufficient",
            strength=0.0,
            reads=tuple(reads),
            skipped_factors=tuple(skipped),
            notes=tuple(notes + ["at least two readable timeframes are needed to compare"]),
        )
    if len(directions) == 1:
        direction = next(iter(directions))
        agreeing = sum(1 for read in reads if read.direction == direction)
        return Confluence(
            symbol=series.symbol,
            verdict="aligned_up" if direction == "up" else "aligned_down",
            strength=agreeing / len(reads),
            reads=tuple(reads),
            skipped_factors=tuple(skipped),
            notes=tuple(notes),
        )
    return Confluence(
        symbol=series.symbol,
        verdict="mixed",
        strength=0.0,
        reads=tuple(reads),
        skipped_factors=tuple(skipped),
        notes=tuple(
            notes
            + [
                "the timeframes point in different directions, so no single directional "
                "verdict is produced: " + ", ".join(f"{read.timeframe}={read.environment}" for read in reads)
            ]
        ),
    )
