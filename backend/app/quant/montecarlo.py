"""Monte Carlo: what the strategy's distribution looks like, not just its best run.

A backtest is one path. A strategy decision made from one path is a decision made from a
sample of size one, so this module resamples the returns the strategy actually produced and
reports the distribution a caller can reason about: drawdowns, terminal outcomes and the
probability of hitting a ruin threshold.

The resampling is a **block bootstrap**, not i.i.d. resampling: returns cluster, and an
i.i.d. shuffle would destroy the autocorrelation that produces the drawdowns we are trying
to estimate. Blocks of a stated length are drawn with replacement, which keeps short-range
dependence while breaking the long-range dependence of the original ordering.

Two honesty rules:

* The distribution is only as good as the return sample. With fewer than 30 observations the
  module refuses, because a bootstrap of 20 returns produces confident nonsense.
* Ruin is defined by the caller's threshold and is reported as a probability, never as a
  certainty: "12% of paths ended below 80% of start" is a statement, "the strategy survives"
  is not.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

MIN_OBSERVATIONS = 30


class MonteCarloError(ValueError):
    """The sample cannot support a simulation."""


@dataclass(frozen=True)
class SimulationSummary:
    """What the simulated paths say, in the units the caller supplied."""

    paths: int
    horizon: int
    block: int
    median_terminal_return: float
    p05_terminal_return: float
    p95_terminal_return: float
    median_max_drawdown: float
    p95_max_drawdown: float
    ruin_probability: float
    ruin_threshold: float
    seed: int

    def as_dict(self) -> dict[str, object]:
        return {
            "paths": self.paths,
            "horizon": self.horizon,
            "block": self.block,
            "median_terminal_return": round(self.median_terminal_return, 6),
            "p05_terminal_return": round(self.p05_terminal_return, 6),
            "p95_terminal_return": round(self.p95_terminal_return, 6),
            "median_max_drawdown": round(self.median_max_drawdown, 6),
            "p95_max_drawdown": round(self.p95_max_drawdown, 6),
            "ruin_probability": round(self.ruin_probability, 6),
            "ruin_threshold": round(self.ruin_threshold, 6),
            "seed": self.seed,
            "method": "block bootstrap (i.i.d. resampling would erase the clustering)",
        }


def _sample(values: ArrayLike, name: str = "returns") -> NDArray[np.float64]:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1:
        raise MonteCarloError(f"{name} must be one-dimensional")
    if array.size < MIN_OBSERVATIONS:
        raise MonteCarloError(f"{name} needs at least {MIN_OBSERVATIONS} observations")
    if not np.all(np.isfinite(array)):
        raise MonteCarloError(f"{name} must be finite")
    return array


def block_bootstrap(
    returns: ArrayLike,
    *,
    paths: int = 1_000,
    horizon: int = 250,
    block: int = 5,
    seed: int = 7,
) -> NDArray[np.float64]:
    """Draw ``paths`` samples of ``horizon`` returns, keeping blocks of dependence."""
    sample = _sample(returns)
    if paths < 1:
        raise MonteCarloError("paths must be positive")
    if horizon < 1:
        raise MonteCarloError("horizon must be positive")
    if not 1 <= block <= sample.size:
        raise MonteCarloError(f"block must be between 1 and the sample size ({sample.size})")
    rng = np.random.default_rng(seed)
    draws = sample.size // block
    output = np.empty((paths, horizon), dtype=float)
    for path in range(paths):
        starts = rng.integers(0, sample.size - block + 1, size=horizon)
        taken: list[float] = []
        for start in starts:
            taken.extend(sample[start : start + block].tolist())
            if len(taken) >= horizon:
                break
        if len(taken) < horizon:
            extra = rng.integers(0, sample.size, size=horizon - len(taken))
            taken.extend(sample[extra].tolist())
        output[path] = np.asarray(taken[:horizon], dtype=float)
    _ = draws
    return output


def equity_paths(returns: NDArray[np.float64], *, start: float = 1.0) -> NDArray[np.float64]:
    """Compound a path. ``start`` is the equity at the first decision."""
    if start <= 0:
        raise MonteCarloError("start must be positive")
    return start * np.cumprod(1.0 + np.asarray(returns, dtype=float), axis=-1)


def max_drawdowns(equity: NDArray[np.float64]) -> NDArray[np.float64]:
    """Worst peak-to-trough decline per path, as a positive fraction."""
    values = np.asarray(equity, dtype=float)
    if values.ndim not in (1, 2):
        raise MonteCarloError("equity must be one path or a matrix of paths")
    peaks = np.maximum.accumulate(values, axis=-1)
    if np.any(peaks <= 0):
        raise MonteCarloError("equity must stay positive to measure a drawdown")
    return (peaks - values) / peaks


def simulate(
    returns: ArrayLike,
    *,
    paths: int = 1_000,
    horizon: int = 250,
    block: int = 5,
    seed: int = 7,
    ruin_threshold: float = 0.8,
) -> SimulationSummary:
    """The distribution a strategy decision should be made from."""
    if not 0.0 < ruin_threshold < 1.0:
        raise MonteCarloError("ruin_threshold is a fraction of starting equity, between 0 and 1")
    draws = block_bootstrap(returns, paths=paths, horizon=horizon, block=block, seed=seed)
    equity = equity_paths(draws)
    terminal = equity[:, -1] - 1.0
    drawdowns = max_drawdowns(equity).max(axis=1)
    ruined = float(np.mean(equity.min(axis=1) <= ruin_threshold))
    return SimulationSummary(
        paths=paths,
        horizon=horizon,
        block=block,
        median_terminal_return=float(np.median(terminal)),
        p05_terminal_return=float(np.percentile(terminal, 5)),
        p95_terminal_return=float(np.percentile(terminal, 95)),
        median_max_drawdown=float(np.median(drawdowns)),
        p95_max_drawdown=float(np.percentile(drawdowns, 95)),
        ruin_probability=ruined,
        ruin_threshold=ruin_threshold,
        seed=seed,
    )


def geometric_paths(
    *,
    mu: float,
    sigma: float,
    horizon: int,
    paths: int = 1_000,
    seed: int = 11,
    start: float = 1.0,
    steps_per_year: int = 252,
) -> NDArray[np.float64]:
    """Brownian price paths, for stress tests where the assumption is the point.

    ``mu`` is an annual drift and ``sigma`` an annual volatility. Because the process is
    stated, its mean can be checked analytically - which is exactly why it is offered
    beside the bootstrap, where no such check exists.
    """
    if sigma < 0:
        raise MonteCarloError("sigma cannot be negative")
    if steps_per_year <= 0:
        raise MonteCarloError("steps_per_year must be positive")
    if horizon < 1 or paths < 1:
        raise MonteCarloError("horizon and paths must be positive")
    rng = np.random.default_rng(seed)
    dt = 1.0 / steps_per_year
    shocks = rng.standard_normal((paths, horizon))
    log_increments = (mu - 0.5 * sigma**2) * dt + sigma * np.sqrt(dt) * shocks
    return start * np.exp(np.cumsum(log_increments, axis=1))
