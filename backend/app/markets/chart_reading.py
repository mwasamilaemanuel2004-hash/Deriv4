"""Read a chart: measure the environment, then say what fits in it.

Chart-reading products show one indicator per pane and leave the synthesis to the
reader. The synthesis is what decides a trade, so it is the part that must be measured
rather than eyeballed. This module computes a fixed set of environment metrics from
OHLC candles, names the environment they agree on, reports the metrics that disagree,
and maps that environment to the strategy families that suit it.

It extends Market Behaviour & Personality Intelligence (``app/markets/behaviour.py``)
rather than replacing it. MBPI profiles an instrument over its whole history from
closes; this reads the *current* environment on a specific timeframe from full OHLC.
The two are cross-checked: when MBPI's regime and this read disagree, the disagreement
is reported and confidence falls, because two measurements of the same market that
disagree are evidence of uncertainty, not of a tie to break.

Three rules hold throughout:

1. **Every number is computed here**, from prices, with no model call. A language model
   may read the output and explain it; it may not invent it.
2. **A label carries its evidence.** ``environment`` never appears without the metrics
   that produced it and the condition that would invalidate it.
3. **Conflicting evidence is reported, not averaged away.** When the metrics disagree
   the result says ``indeterminate`` and names the disagreement. A forced label is worse
   than an honest "this chart is not saying one thing".

Volume is optional. Deriv candles carry no volume, so every volume-derived metric is
``None`` rather than zero, and classification works without it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from app.markets.behaviour import build_profile
from app.research.series import CandleSeries, PriceSeries

Environment = Literal[
    "trending_up",
    "trending_down",
    "breakout_expansion",
    "ranging_quiet",
    "ranging_volatile",
    "exhaustion",
    "indeterminate",
]

#: What each environment means for strategy selection. ``suits`` names families the
#: strategy registry already knows; ``avoids`` names the ones this environment punishes.
PLAYBOOK: dict[str, dict[str, object]] = {
    "trending_up": {
        "suits": ("trend", "momentum", "breakout"),
        "avoids": ("mean_reversion",),
        "reason": "price advances with directional efficiency, so pullbacks are shallow",
        "invalidation": "efficiency ratio falls below 0.20 or the last swing low breaks",
    },
    "trending_down": {
        "suits": ("trend", "momentum", "breakout"),
        "avoids": ("mean_reversion",),
        "reason": "price declines with directional efficiency, so rallies are shallow",
        "invalidation": "efficiency ratio falls below 0.20 or the last swing high breaks",
    },
    "breakout_expansion": {
        "suits": ("breakout", "momentum"),
        "avoids": ("mean_reversion",),
        "reason": "the range expanded while volatility rose, so price left its previous bounds",
        "invalidation": "price closes back inside the prior range twice",
    },
    "ranging_quiet": {
        "suits": ("mean_reversion",),
        "avoids": ("trend", "breakout", "momentum"),
        "reason": "no directional efficiency and low volatility, so moves revert",
        "invalidation": "volatility exceeds its own median or price closes outside the range",
    },
    "ranging_volatile": {
        "suits": ("mean_reversion",),
        "avoids": ("trend", "breakout"),
        "reason": "no directional efficiency but wide swings, so stops must exceed the noise",
        "invalidation": "efficiency ratio rises above 0.35 or volatility collapses",
    },
    "exhaustion": {
        "suits": (),
        "avoids": ("trend", "momentum", "breakout", "mean_reversion"),
        "reason": "momentum is decaying while counter-trend wicks appear",
        "invalidation": "momentum resumes with a new extreme in the trend direction",
    },
    "indeterminate": {
        "suits": (),
        "avoids": (),
        "reason": "the metrics disagree or there are too few bars to judge",
        "invalidation": "a later window resolves the disagreement",
    },
}

#: Chart environment to the regime name MBPI uses, where one exists.
MBPI_EQUIVALENT: dict[str, str | None] = {
    "trending_up": "trend_up",
    "trending_down": "trend_down",
    "ranging_quiet": "range",
    "ranging_volatile": "range",
    "breakout_expansion": None,
    "exhaustion": None,
    "indeterminate": None,
}

#: A read needs at least one full window of bars; below that the percentile and the
#: swing counts are computed from too few observations to name an environment.
MIN_READ_BARS = 40


class ChartReadError(ValueError):
    """The series cannot be read."""


@dataclass(frozen=True)
class Metrics:
    bars: int
    efficiency_ratio: float
    r_squared: float
    slope_per_bar_atr: float
    atr_pct: float
    volatility_percentile: float
    range_expansion: float
    structure: str
    higher_highs: int
    higher_lows: int
    lower_highs: int
    lower_lows: int
    body_ratio: float
    upper_wick_share: float
    lower_wick_share: float
    momentum_decay: float
    volume_trend: float | None
    resistance: float | None
    support: float | None

    def as_dict(self) -> dict[str, object]:
        return {
            "bars": self.bars,
            "efficiency_ratio": round(self.efficiency_ratio, 4),
            "r_squared": round(self.r_squared, 4),
            "slope_per_bar_atr": round(self.slope_per_bar_atr, 4),
            "atr_pct": round(self.atr_pct, 6),
            "volatility_percentile": round(self.volatility_percentile, 4),
            "range_expansion": round(self.range_expansion, 4),
            "structure": self.structure,
            "higher_highs": self.higher_highs,
            "higher_lows": self.higher_lows,
            "lower_highs": self.lower_highs,
            "lower_lows": self.lower_lows,
            "body_ratio": round(self.body_ratio, 4),
            "upper_wick_share": round(self.upper_wick_share, 4),
            "lower_wick_share": round(self.lower_wick_share, 4),
            "momentum_decay": round(self.momentum_decay, 4),
            "volume_trend": None if self.volume_trend is None else round(self.volume_trend, 4),
            "resistance": None if self.resistance is None else round(self.resistance, 8),
            "support": None if self.support is None else round(self.support, 8),
        }


@dataclass(frozen=True)
class ChartRead:
    symbol: str
    division: str
    source: str
    timeframe: str
    environment: Environment
    confidence: float
    metrics: Metrics
    agreeing: tuple[str, ...]
    conflicting: tuple[str, ...]
    suits: tuple[str, ...]
    avoids: tuple[str, ...]
    reason: str
    invalidation: str
    mbpi_regime: str
    compatibility: dict[str, float]
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "division": self.division,
            "source": self.source,
            "timeframe": self.timeframe,
            "environment": self.environment,
            "confidence": round(self.confidence, 4),
            "metrics": self.metrics.as_dict(),
            "agreeing": list(self.agreeing),
            "conflicting": list(self.conflicting),
            "suits": list(self.suits),
            "avoids": list(self.avoids),
            "reason": self.reason,
            "invalidation": self.invalidation,
            "mbpi_regime": self.mbpi_regime,
            "compatibility": {key: round(value, 4) for key, value in sorted(self.compatibility.items())},
            "notes": list(self.notes),
        }


def _true_range(previous_close: float, candle) -> float:
    return max(
        candle.high - candle.low,
        abs(candle.high - previous_close),
        abs(candle.low - previous_close),
    )


def _atr(candles, period: int = 14) -> list[float]:
    ranges = [_true_range(candles[index - 1].close, candles[index]) for index in range(1, len(candles))]
    if len(ranges) < period:
        return []
    atr: list[float] = [sum(ranges[:period]) / period]
    for value in ranges[period:]:
        atr.append((atr[-1] * (period - 1) + value) / period)
    return atr


def _efficiency_ratio(closes: list[float], window: int) -> float:
    if len(closes) < window + 1:
        return 0.0
    tail = closes[-(window + 1) :]
    travelled = sum(abs(b - a) for a, b in zip(tail, tail[1:], strict=False))
    if travelled == 0:
        return 0.0
    return abs(tail[-1] - tail[0]) / travelled


def _regression(values: list[float]) -> tuple[float, float]:
    """Least-squares slope and R² of ``values`` against their index."""
    count = len(values)
    if count < 3:
        return 0.0, 0.0
    xs = list(range(count))
    mean_x = sum(xs) / count
    mean_y = sum(values) / count
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return 0.0, 0.0
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, values, strict=False))
    slope = sxy / sxx
    ss_tot = sum((y - mean_y) ** 2 for y in values)
    if ss_tot == 0:
        return slope, 0.0
    ss_res = sum((y - (mean_y + slope * (x - mean_x))) ** 2 for x, y in zip(xs, values, strict=False))
    return slope, max(0.0, 1.0 - ss_res / ss_tot)


def _pivots(candles, lookback: int = 2) -> tuple[list[float], list[float]]:
    highs: list[float] = []
    lows: list[float] = []
    for index in range(lookback, len(candles) - lookback):
        window = candles[index - lookback : index + lookback + 1]
        candle = candles[index]
        if candle.high == max(item.high for item in window):
            highs.append(candle.high)
        if candle.low == min(item.low for item in window):
            lows.append(candle.low)
    return highs, lows


def _count_structure(values: list[float]) -> tuple[int, int]:
    rises = sum(1 for a, b in zip(values, values[1:], strict=False) if b > a)
    falls = sum(1 for a, b in zip(values, values[1:], strict=False) if b < a)
    return rises, falls


def _nearest_level(candidates: list[float], price: float, *, above: bool) -> float | None:
    side = [value for value in candidates if (value > price if above else value < price)]
    if not side:
        return None
    return min(side) if above else max(side)


def measure(series: CandleSeries, *, window: int = 40) -> Metrics:
    candles = series.candles
    if len(candles) < MIN_READ_BARS:
        raise ChartReadError(f"a chart read needs at least {MIN_READ_BARS} bars, got {len(candles)}")
    span = min(window, len(candles) - 1)
    tail = candles[-span:]
    closes = [candle.close for candle in tail]

    atr_series = _atr(candles, period=min(14, len(candles) - 1))
    if not atr_series:
        raise ChartReadError("not enough bars to compute ATR")
    atr_now = atr_series[-1]
    price = closes[-1]
    atr_pct = atr_now / price if price else 0.0

    history = atr_series[-span:] if len(atr_series) >= span else atr_series
    volatility_percentile = sum(1 for value in history if value <= atr_now) / len(history)

    half = max(2, span // 2)
    recent_range = max(candle.high for candle in tail[-half:]) - min(candle.low for candle in tail[-half:])
    prior_range = max(candle.high for candle in tail[:half]) - min(candle.low for candle in tail[:half])
    range_expansion = (recent_range / prior_range) if prior_range > 0 else 1.0

    pivot_highs, pivot_lows = _pivots(tail)
    hh, lh = _count_structure(pivot_highs)
    hl, ll = _count_structure(pivot_lows)
    if hh > lh and hl > ll:
        structure = "higher_highs_and_higher_lows"
    elif lh > hh and ll > hl:
        structure = "lower_highs_and_lower_lows"
    elif hh == lh and hl == ll:
        structure = "no_structure"
    else:
        structure = "mixed"

    ranges = [candle.high - candle.low for candle in tail]
    bodies = [abs(candle.close - candle.open) for candle in tail]
    total_range = sum(ranges) or 1.0
    body_ratio = sum(bodies) / total_range
    upper = sum(candle.high - max(candle.open, candle.close) for candle in tail) / total_range
    lower = sum(min(candle.open, candle.close) - candle.low for candle in tail) / total_range

    slope, r_squared = _regression([math.log(value) for value in closes])
    recent_leg = max(2, span // 4)
    momentum_recent = closes[-1] - closes[-recent_leg]
    momentum_prior = closes[-recent_leg] - closes[0]
    momentum_decay = 0.0
    if abs(momentum_prior) > 0:
        momentum_decay = 1.0 - abs(momentum_recent) / abs(momentum_prior)

    volume_trend: float | None = None
    if all(candle.volume > 0 for candle in tail):
        first = sum(candle.volume for candle in tail[:half]) / half
        second = sum(candle.volume for candle in tail[half:]) / max(1, len(tail) - half)
        if first > 0:
            volume_trend = second / first

    return Metrics(
        bars=len(candles),
        efficiency_ratio=_efficiency_ratio(closes, min(20, len(closes) - 1)),
        r_squared=r_squared,
        slope_per_bar_atr=(slope * price / atr_now) if atr_now else 0.0,
        atr_pct=atr_pct,
        volatility_percentile=volatility_percentile,
        range_expansion=range_expansion,
        structure=structure,
        higher_highs=hh,
        higher_lows=hl,
        lower_highs=lh,
        lower_lows=ll,
        body_ratio=body_ratio,
        upper_wick_share=upper,
        lower_wick_share=lower,
        momentum_decay=momentum_decay,
        volume_trend=volume_trend,
        resistance=_nearest_level(pivot_highs, price, above=True),
        support=_nearest_level(pivot_lows, price, above=False),
    )


def read_chart(series: CandleSeries, *, window: int = 40) -> ChartRead:
    """Measure the environment and name it, with the evidence that produced the name."""
    metrics = measure(series, window=window)
    notes: list[str] = []
    if metrics.volume_trend is None:
        notes.append("volume is absent or zero on these bars, so no volume-derived metric is reported")

    trending_up = (
        metrics.efficiency_ratio >= 0.35 and metrics.r_squared >= 0.5 and metrics.slope_per_bar_atr > 0
    )
    trending_down = (
        metrics.efficiency_ratio >= 0.35 and metrics.r_squared >= 0.5 and metrics.slope_per_bar_atr < 0
    )
    flat = metrics.efficiency_ratio < 0.20
    expanding = metrics.range_expansion >= 1.5 and metrics.volatility_percentile >= 0.7
    exhausted = (
        (metrics.slope_per_bar_atr > 0 and metrics.upper_wick_share > 0.45)
        or (metrics.slope_per_bar_atr < 0 and metrics.lower_wick_share > 0.45)
    ) and metrics.momentum_decay >= 0.5

    agreeing: list[str] = []
    conflicting: list[str] = []

    if trending_up or trending_down:
        direction = "up" if trending_up else "down"
        agreeing.append(f"efficiency ratio {metrics.efficiency_ratio:.2f} is at least 0.35")
        agreeing.append(f"R squared {metrics.r_squared:.2f} is at least 0.50")
        agreeing.append(f"slope {metrics.slope_per_bar_atr:+.2f} ATR per bar points {direction}")
        if direction == "up" and metrics.structure == "higher_highs_and_higher_lows":
            agreeing.append("swing structure is higher highs and higher lows")
        elif direction == "down" and metrics.structure == "lower_highs_and_lower_lows":
            agreeing.append("swing structure is lower highs and lower lows")
        elif metrics.structure == "mixed":
            conflicting.append("swing structure is mixed while the regression is directional")
        if exhausted:
            environment: Environment = "exhaustion"
            conflicting.append(
                f"momentum decay {metrics.momentum_decay:.2f} with counter-trend wicks "
                f"({metrics.upper_wick_share:.2f} upper, {metrics.lower_wick_share:.2f} lower)"
            )
        else:
            environment = "trending_up" if trending_up else "trending_down"
    elif flat:
        environment = "ranging_volatile" if metrics.volatility_percentile >= 0.65 else "ranging_quiet"
        agreeing.append(f"efficiency ratio {metrics.efficiency_ratio:.2f} is below 0.20")
        agreeing.append(f"volatility percentile {metrics.volatility_percentile:.2f}")
        if metrics.structure in ("higher_highs_and_higher_lows", "lower_highs_and_lower_lows"):
            conflicting.append(
                f"swing structure is {metrics.structure.replace('_', ' ')} while efficiency is low"
            )
    elif expanding:
        environment = "breakout_expansion"
        agreeing.append(f"range expansion {metrics.range_expansion:.2f} is at least 1.50")
        agreeing.append(f"volatility percentile {metrics.volatility_percentile:.2f} is at least 0.70")
    else:
        environment = "indeterminate"
        conflicting.append(
            f"efficiency ratio {metrics.efficiency_ratio:.2f}, R squared {metrics.r_squared:.2f}, "
            f"range expansion {metrics.range_expansion:.2f} and volatility percentile "
            f"{metrics.volatility_percentile:.2f} do not agree on one environment"
        )

    profile = build_profile(
        PriceSeries(
            symbol=series.symbol,
            division=series.division,
            source=series.source,
            prices=tuple(candle.close for candle in series.candles),
            timestamps=tuple(float(candle.start) for candle in series.candles),
        )
    )
    equivalent = MBPI_EQUIVALENT[environment]
    if equivalent is not None and equivalent != profile.regime:
        # Reported, and it lowers confidence through the ratio below. It does not
        # override the window: a whole-history profile and a 40-bar read measure
        # different spans, so disagreement is uncertainty, not a verdict.
        conflicting.append(
            f"instrument profile regime is {profile.regime} while this window reads {environment}"
        )

    playbook = PLAYBOOK[environment]
    total_checks = len(agreeing) + len(conflicting)
    confidence = (len(agreeing) / total_checks) if total_checks else 0.0
    if environment == "indeterminate":
        confidence = 0.0

    return ChartRead(
        symbol=series.symbol,
        division=series.division,
        source=series.source,
        timeframe=series.timeframe,
        environment=environment,
        confidence=confidence,
        metrics=metrics,
        agreeing=tuple(agreeing),
        conflicting=tuple(conflicting),
        suits=tuple(playbook["suits"]),  # type: ignore[arg-type]
        avoids=tuple(playbook["avoids"]),  # type: ignore[arg-type]
        reason=str(playbook["reason"]),
        invalidation=str(playbook["invalidation"]),
        mbpi_regime=profile.regime,
        compatibility=dict(profile.strategy_compatibility),
        notes=tuple(notes),
    )
