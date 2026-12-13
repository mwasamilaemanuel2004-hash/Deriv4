"""Deterministic strategy specifications.

A strategy is a pure function from a price series to a position per bar
(``1`` long, ``-1`` short, ``0`` flat). The position for bar ``i`` uses prices
up to bar ``i - 1`` only, so a backtest cannot see the bar it trades. There is
no randomness and no fitting here: parameters are declared, and validation is
what decides whether they are worth anything.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from hashlib import sha256
from json import dumps
from statistics import fmean, pstdev

from app.research.series import PriceSeries

FAMILIES = ("trend", "momentum", "mean_reversion", "breakout")


class StrategyError(ValueError):
    """The specification cannot be evaluated."""


@dataclass(frozen=True)
class StrategySpec:
    key: str
    family: str
    params: Mapping[str, float] = field(default_factory=dict)
    allow_short: bool = True

    def __post_init__(self) -> None:
        if self.family not in FAMILIES:
            raise StrategyError(f"unknown strategy family: {self.family}")
        if not self.key or len(self.key) > 64:
            raise StrategyError("strategy key must be 1-64 characters")
        for name, value in self.params.items():
            if not isinstance(value, int | float) or value != value:  # NaN check
                raise StrategyError(f"parameter {name} must be a finite number")

    def fingerprint(self) -> str:
        payload = {
            "key": self.key,
            "family": self.family,
            "params": dict(sorted(self.params.items())),
            "allow_short": self.allow_short,
        }
        return sha256(dumps(payload, sort_keys=True).encode()).hexdigest()[:16]

    def resolved(self) -> dict[str, float]:
        defaults: dict[str, dict[str, float]] = {
            "trend": {"fast": 8, "slow": 24},
            "momentum": {"lookback": 12, "threshold": 0.0},
            "mean_reversion": {"lookback": 20, "entry_z": 1.5, "exit_z": 0.5},
            "breakout": {"lookback": 20, "exit_lookback": 10},
        }
        merged = dict(defaults[self.family])
        merged.update({name: float(value) for name, value in self.params.items()})
        unknown = set(merged) - set(defaults[self.family])
        if unknown:
            raise StrategyError(f"unknown parameters for {self.family}: {sorted(unknown)}")
        return merged


def _sma(values: tuple[float, ...], index: int, window: int) -> float | None:
    if window < 1 or index + 1 < window:
        return None
    return fmean(values[index - window + 1 : index + 1])


def _rolling_stats(values: tuple[float, ...], index: int, window: int) -> tuple[float, float] | None:
    if window < 2 or index + 1 < window:
        return None
    window_values = values[index - window + 1 : index + 1]
    deviation = pstdev(window_values)
    return fmean(window_values), deviation


def positions_for(spec: StrategySpec, series: PriceSeries) -> tuple[int, ...]:
    """Position held during each bar, decided from data before that bar."""
    params = spec.resolved()
    prices = series.prices
    positions: list[int] = []
    held = 0
    for index in range(len(prices)):
        signal_index = index - 1
        position = 0
        if signal_index >= 0:
            position = _signal(spec.family, params, prices, signal_index, held)
        if not spec.allow_short:
            position = max(position, 0)
        positions.append(position)
        held = position
    return tuple(positions)


def _signal(
    family: str,
    params: Mapping[str, float],
    prices: tuple[float, ...],
    index: int,
    held: int,
) -> int:
    if family == "trend":
        fast = int(params["fast"])
        slow = int(params["slow"])
        if fast >= slow:
            raise StrategyError("trend fast window must be shorter than slow window")
        fast_value = _sma(prices, index, fast)
        slow_value = _sma(prices, index, slow)
        if fast_value is None or slow_value is None:
            return 0
        return 1 if fast_value > slow_value else -1

    if family == "momentum":
        lookback = int(params["lookback"])
        threshold = params["threshold"]
        if index - lookback < 0:
            return 0
        change = prices[index] / prices[index - lookback] - 1.0
        if change > threshold:
            return 1
        if change < -threshold:
            return -1
        return 0

    if family == "mean_reversion":
        lookback = int(params["lookback"])
        stats = _rolling_stats(prices, index, lookback)
        if stats is None:
            return 0
        mean, deviation = stats
        if deviation == 0:
            return 0
        z_score = (prices[index] - mean) / deviation
        if z_score > params["entry_z"]:
            return -1
        if z_score < -params["entry_z"]:
            return 1
        if abs(z_score) < params["exit_z"]:
            return 0
        return held

    if family == "breakout":
        lookback = int(params["lookback"])
        exit_lookback = int(params["exit_lookback"])
        if index - lookback < 0:
            return 0
        window = prices[index - lookback : index]
        if prices[index] >= max(window):
            return 1
        if prices[index] <= min(window):
            return -1
        if held != 0 and index - exit_lookback >= 0:
            recent = prices[index - exit_lookback : index]
            if held == 1 and prices[index] < fmean(recent):
                return 0
            if held == -1 and prices[index] > fmean(recent):
                return 0
        return held

    raise StrategyError(f"unknown strategy family: {family}")


def catalogue() -> tuple[StrategySpec, ...]:
    """The reference strategies the platform can evaluate today."""
    return (
        StrategySpec(key="trend.sma_cross", family="trend", params={"fast": 8, "slow": 24}),
        StrategySpec(key="momentum.lookback", family="momentum", params={"lookback": 12}),
        StrategySpec(key="mean_reversion.zscore", family="mean_reversion", params={"lookback": 20}),
        StrategySpec(key="breakout.channel", family="breakout", params={"lookback": 20}),
    )


def build_spec(key: str, params: Mapping[str, float] | None = None) -> StrategySpec:
    for spec in catalogue():
        if spec.key == key:
            return StrategySpec(
                key=key,
                family=spec.family,
                params=params if params is not None else dict(spec.params),
                allow_short=spec.allow_short,
            )
    raise StrategyError(f"unknown strategy: {key}")
