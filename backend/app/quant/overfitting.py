"""Is this Sharpe ratio real, or is it the maximum of many attempts?

A parameter search reports the best result it found. That best result is a maximum, and the
maximum of N noisy estimates is biased upward by roughly the spread of the noise times the
expected maximum of N draws. Ignoring that is how a search over 200 combinations produces a
"discovered" strategy with no edge.

This module implements the standard corrections:

* **Probabilistic Sharpe Ratio (PSR)** - the probability the true Sharpe exceeds a benchmark,
  given the sample length, skew and kurtosis.
* **Expected maximum Sharpe** - the value a search of N independent trials would produce from
  noise alone.
* **Deflated Sharpe Ratio (DSR)** - PSR with that expected maximum as the benchmark, so the
  number reported is "probability the edge survives the search", not "probability the edge
  is positive".
* **Probability of Backtest Overfitting (PBO)** via combinatorially symmetric cross-validation
  (CSCV): split the return matrix into blocks, choose the in-sample winner on every
  symmetric split, and count how often it lands below the out-of-sample median.

All four are mechanical; none of them knows whether the strategy makes sense. They reduce one
specific error - selection under multiple testing - and the module says so.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from statistics import NormalDist

import numpy as np
from numpy.typing import ArrayLike, NDArray

MIN_OBSERVATIONS = 30

EULER_MASCHERONI = 0.5772156649015329
_NORMAL = NormalDist()


class OverfittingError(ValueError):
    """The inputs cannot support the correction."""


def sharpe_ratio(returns: ArrayLike, *, periods_per_year: int = 252, ddof: int = 1) -> float:
    values = np.asarray(returns, dtype=float)
    if values.ndim != 1 or values.size < 2:
        raise OverfittingError("returns must be a 1-D series of at least two values")
    deviation = float(np.std(values, ddof=ddof))
    if deviation == 0.0:
        raise OverfittingError("a zero-variance series has no Sharpe ratio")
    return float(np.mean(values)) / deviation * math.sqrt(periods_per_year)


def _moments(returns: ArrayLike) -> tuple[int, float, float, float, float]:
    values = np.asarray(returns, dtype=float)
    if values.ndim != 1:
        raise OverfittingError("returns must be one-dimensional")
    if values.size < MIN_OBSERVATIONS:
        raise OverfittingError(f"at least {MIN_OBSERVATIONS} observations are required")
    if not np.all(np.isfinite(values)):
        raise OverfittingError("returns must be finite")
    mean = float(np.mean(values))
    deviation = float(np.std(values, ddof=1))
    if deviation == 0.0:
        raise OverfittingError("a zero-variance series has no Sharpe ratio")
    skew = float(np.mean(((values - mean) / deviation) ** 3))
    kurt = float(np.mean(((values - mean) / deviation) ** 4))
    return values.size, mean / deviation, skew, kurt, deviation


def probabilistic_sharpe(
    returns: ArrayLike, *, benchmark_sharpe: float = 0.0, periods_per_year: int = 252
) -> float:
    """P(true Sharpe > benchmark), accounting for sample length, skew and kurtosis."""
    count, sr, skew, kurt, _ = _moments(returns)
    return _psr(count, sr, skew, kurt, benchmark_sharpe / math.sqrt(periods_per_year))


def _psr(count: int, sr: float, skew: float, kurt: float, benchmark: float) -> float:
    numerator = (sr - benchmark) * math.sqrt(count - 1)
    spread = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr**2
    if spread <= 0.0:
        raise OverfittingError("the moment combination makes the statistic undefined")
    return float(_NORMAL.cdf(numerator / math.sqrt(spread)))


def expected_max_sharpe(trials: int, *, sharpe_variance: float) -> float:
    """What the best of ``trials`` independent noise estimates would look like."""
    if trials < 1:
        raise OverfittingError("trials must be at least 1")
    if sharpe_variance < 0:
        raise OverfittingError("sharpe_variance cannot be negative")
    if trials == 1:
        return 0.0
    a = _NORMAL.inv_cdf(1.0 - 1.0 / trials)
    b = _NORMAL.inv_cdf(1.0 - 1.0 / (trials * math.e))
    return math.sqrt(sharpe_variance) * ((1.0 - EULER_MASCHERONI) * a + EULER_MASCHERONI * b)


def deflated_sharpe(
    returns: ArrayLike,
    *,
    trials: int,
    sharpe_variance: float | None = None,
    periods_per_year: int = 252,
) -> dict[str, float]:
    """PSR against the expected maximum of ``trials`` attempts.

    ``sharpe_variance`` defaults to the variance the sample itself implies, which is the
    conservative choice when the trials were not recorded individually.
    """
    count, sr, skew, kurt, deviation = _moments(returns)
    if sharpe_variance is None:
        sharpe_variance = (1.0 + 0.5 * sr**2) / count
    benchmark = expected_max_sharpe(trials, sharpe_variance=sharpe_variance)
    psr = _psr(count, sr, skew, kurt, 0.0)
    dsr = _psr(count, sr, skew, kurt, benchmark)
    return {
        "sharpe": sr * math.sqrt(periods_per_year),
        "periodic_sharpe": sr,
        "observations": float(count),
        "trials": float(trials),
        "expected_max_benchmark": benchmark,
        "psr": psr,
        "deflated_sharpe_probability": dsr,
        "skew": skew,
        "kurtosis": kurt,
        "annualised_volatility": deviation * math.sqrt(periods_per_year),
    }


@dataclass(frozen=True)
class PBOResult:
    probability: float
    splits: int
    blocks: int
    logits: tuple[float, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "probability_of_backtest_overfitting": round(self.probability, 6),
            "splits": self.splits,
            "blocks": self.blocks,
            "mean_logit": round(float(np.mean(self.logits)) if self.logits else 0.0, 6),
            "verdict": "overfit" if self.probability > 0.5 else "not_overfit",
            "caveat": (
                "CSCV measures selection bias within this matrix; it cannot detect an edge "
                "that exists in the data but not in the market"
            ),
        }


def pbo(returns: ArrayLike, *, blocks: int = 10) -> PBOResult:
    """Probability that the in-sample winner underperforms out of sample.

    ``returns`` has shape (observations, strategies). Blocks must be even, because every
    split is symmetric: half the blocks in sample, the complementary half out of sample.
    """
    matrix = np.asarray(returns, dtype=float)
    if matrix.ndim != 2:
        raise OverfittingError("returns must be a (observations, strategies) matrix")
    rows, columns = matrix.shape
    if columns < 2:
        raise OverfittingError("PBO needs at least two strategies to choose between")
    if blocks < 2 or blocks % 2 != 0:
        raise OverfittingError("blocks must be an even number of at least 2")
    if rows < blocks * 5:
        raise OverfittingError(f"at least {blocks * 5} observations are required for {blocks} blocks")
    edges = np.linspace(0, rows, blocks + 1, dtype=int)
    chunks = [matrix[edges[index] : edges[index + 1]] for index in range(blocks)]
    logits: list[float] = []
    for chosen in itertools.combinations(range(blocks), blocks // 2):
        inside = np.vstack([chunks[index] for index in chosen])
        outside = np.vstack([chunks[index] for index in range(blocks) if index not in chosen])
        inside_scores = _matrix_sharpe(inside)
        outside_scores = _matrix_sharpe(outside)
        best = int(np.argmax(inside_scores))
        rank = int(np.sum(outside_scores <= outside_scores[best]))
        percentile = rank / columns
        if percentile <= 0.0 or percentile >= 1.0:
            continue
        logits.append(math.log(percentile / (1.0 - percentile)))
    if not logits:
        raise OverfittingError("no usable splits: the strategies rank identically")
    probability = float(np.mean(np.asarray(logits) <= 0.0))
    return PBOResult(
        probability=probability,
        splits=len(logits),
        blocks=blocks,
        logits=tuple(float(value) for value in logits),
    )


def _matrix_sharpe(block: NDArray[np.float64]) -> NDArray[np.float64]:
    means = block.mean(axis=0)
    deviations = block.std(axis=0, ddof=1)
    deviations = np.where(deviations == 0.0, np.nan, deviations)
    scores = means / deviations
    return np.nan_to_num(scores, nan=-np.inf)
