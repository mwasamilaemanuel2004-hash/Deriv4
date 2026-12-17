"""Multiple-testing corrections for a search, not a single test.

Two numbers matter when a research process tries many variants and reports the
best:

- **Deflated Sharpe Ratio** (Bailey & López de Prado, 2014) — the probability that
  the observed Sharpe exceeds what the *best of N* trials would produce on data
  with no edge at all. It needs the Sharpe of the selected trial, the number of
  trials, the variance of the Sharpe ratios across those trials, and the skew and
  kurtosis of the selected trial's returns.
- **Probability of Backtest Overfitting** (Bailey, Borwein, López de Prado & Zhu,
  2015) — via combinatorially symmetric cross-validation (CSCV). The return
  matrix is cut into blocks; for every split into in-sample and out-of-sample
  halves, the in-sample winner is ranked out-of-sample. PBO is the share of
  splits where the in-sample winner lands below the out-of-sample median.

Both are estimates under assumptions, and the assumptions are stated in the
report rather than buried here.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import combinations
from math import e, log, sqrt
from statistics import NormalDist, fmean, pstdev

EULER_GAMMA = 0.5772156649015329
NORMAL = NormalDist()

CAVEATS: tuple[str, ...] = (
    "Both corrections assume the trials are draws from one search. Trials run on "
    "different instruments or periods are not a single search and should not be pooled.",
    "The variance of trial Sharpe ratios is estimated from the trials you ran. Too "
    "few trials make it noisy in both directions.",
    "A high Deflated Sharpe says the result is unlikely under no edge. It does not "
    "say the edge exists, and it does not survive a change of market regime.",
    "PBO uses contiguous blocks. Autocorrelated returns make the blocks less "
    "independent than the method assumes.",
)


class MultipleTestingError(ValueError):
    """The inputs cannot support the requested correction."""


@dataclass(frozen=True)
class DeflatedSharpe:
    observed_sharpe: float
    expected_max_sharpe: float
    deflated_sharpe: float
    trials: int
    observations: int
    skew: float
    kurtosis: float

    @property
    def passes(self) -> bool:
        return self.deflated_sharpe >= 0.95

    def as_dict(self) -> dict[str, object]:
        return {
            "observed_sharpe": round(self.observed_sharpe, 6),
            "expected_max_sharpe": round(self.expected_max_sharpe, 6),
            "deflated_sharpe": round(self.deflated_sharpe, 6),
            "trials": self.trials,
            "observations": self.observations,
            "skew": round(self.skew, 6),
            "kurtosis": round(self.kurtosis, 6),
            "passes_95": self.passes,
        }


@dataclass(frozen=True)
class OverfittingProbability:
    probability: float
    trials: int
    observations: int
    blocks: int
    splits: int

    @property
    def passes(self) -> bool:
        return self.probability <= 0.5

    def as_dict(self) -> dict[str, object]:
        return {
            "probability": round(self.probability, 6),
            "trials": self.trials,
            "observations": self.observations,
            "blocks": self.blocks,
            "splits": self.splits,
            "passes_50": self.passes,
        }


@dataclass(frozen=True)
class MultipleTestingReport:
    deflated: DeflatedSharpe | None
    overfitting: OverfittingProbability | None
    trials: int
    caveats: tuple[str, ...] = field(default_factory=lambda: CAVEATS)

    @property
    def passed(self) -> bool:
        checks = [item for item in (self.deflated, self.overfitting) if item is not None]
        return bool(checks) and all(item.passes for item in checks)

    def as_dict(self) -> dict[str, object]:
        return {
            "trials": self.trials,
            "deflated_sharpe": self.deflated.as_dict() if self.deflated else None,
            "overfitting": self.overfitting.as_dict() if self.overfitting else None,
            "passed": self.passed,
            "caveats": list(self.caveats),
        }


def _sharpe(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 0.0
    deviation = pstdev(values)
    return 0.0 if deviation == 0.0 else fmean(values) / deviation


def _moments(values: Sequence[float]) -> tuple[float, float]:
    if len(values) < 2:
        return 0.0, 3.0
    mean = fmean(values)
    variance = fmean([(value - mean) ** 2 for value in values])
    if variance == 0.0:
        return 0.0, 3.0
    skew = fmean([(value - mean) ** 3 for value in values]) / variance**1.5
    kurtosis = fmean([(value - mean) ** 4 for value in values]) / variance**2
    return skew, kurtosis


def deflated_sharpe(
    returns: Sequence[float],
    trial_sharpes: Sequence[float],
) -> DeflatedSharpe:
    """Probability the selected trial's Sharpe beats the best-of-N expectation."""

    if len(returns) < 8:
        raise MultipleTestingError("deflated Sharpe needs at least 8 return observations")
    trials = len(trial_sharpes)
    if trials < 2:
        raise MultipleTestingError("deflated Sharpe needs at least 2 trials to estimate the search")

    observed = _sharpe(returns)
    spread = pstdev(trial_sharpes)
    if spread == 0.0:
        raise MultipleTestingError("trial Sharpe ratios have no variance, so N cannot be estimated")

    expected_max = spread * (
        (1.0 - EULER_GAMMA) * NORMAL.inv_cdf(1.0 - 1.0 / trials)
        + EULER_GAMMA * NORMAL.inv_cdf(1.0 - 1.0 / (trials * e))
    )
    skew, kurtosis = _moments(returns)
    denominator = 1.0 - skew * observed + ((kurtosis - 1.0) / 4.0) * observed**2
    if denominator <= 0.0:
        raise MultipleTestingError("return distribution makes the deflation denominator non-positive")

    statistic = (observed - expected_max) * sqrt(len(returns) - 1) / sqrt(denominator)
    return DeflatedSharpe(
        observed_sharpe=observed,
        expected_max_sharpe=expected_max,
        deflated_sharpe=NORMAL.cdf(statistic),
        trials=trials,
        observations=len(returns),
        skew=skew,
        kurtosis=kurtosis,
    )


def probability_of_backtest_overfitting(
    matrix: Sequence[Sequence[float]],
    *,
    blocks: int = 10,
) -> OverfittingProbability:
    """CSCV estimate of the chance the in-sample winner is a loser out of sample.

    ``matrix`` is ``T`` rows by ``N`` columns: one return per period per trial, all
    trials measured over the same periods.
    """

    rows = len(matrix)
    if rows == 0:
        raise MultipleTestingError("the return matrix is empty")
    trials = len(matrix[0])
    if trials < 2:
        raise MultipleTestingError("overfitting probability needs at least 2 trials")
    if any(len(row) != trials for row in matrix):
        raise MultipleTestingError("every row of the return matrix must have the same number of trials")
    if blocks < 4 or blocks % 2 != 0:
        raise MultipleTestingError("blocks must be an even number of at least 4")

    usable = rows - (rows % blocks)
    if usable < blocks * 2:
        raise MultipleTestingError(f"{rows} observations cannot fill {blocks} blocks of at least 2 rows each")
    block_rows = usable // blocks
    partitions = [matrix[start : start + block_rows] for start in range(0, usable, block_rows)]

    overfit = 0
    splits = 0
    for chosen in combinations(range(blocks), blocks // 2):
        inside = [partitions[index] for index in chosen]
        outside = [partitions[index] for index in range(blocks) if index not in chosen]
        in_sample = [_sharpe([row[trial] for part in inside for row in part]) for trial in range(trials)]
        out_sample = [_sharpe([row[trial] for part in outside for row in part]) for trial in range(trials)]
        winner = max(range(trials), key=lambda trial: in_sample[trial])
        rank = sum(1 for value in out_sample if value <= out_sample[winner])
        relative = rank / (trials + 1)
        splits += 1
        if log(relative / (1.0 - relative)) <= 0.0:
            overfit += 1

    return OverfittingProbability(
        probability=overfit / splits if splits else 0.0,
        trials=trials,
        observations=usable,
        blocks=blocks,
        splits=splits,
    )


def equity_curve_matrix(curves: Sequence[Sequence[float]]) -> list[list[float]]:
    """Turn per-trial equity curves into the return matrix CSCV expects."""

    if not curves:
        raise MultipleTestingError("no equity curves were supplied")
    lengths = {len(curve) for curve in curves}
    if len(lengths) != 1:
        raise MultipleTestingError("every curve must cover the same number of bars")
    length = lengths.pop()
    if length < 3:
        raise MultipleTestingError("curves need at least 3 points to produce returns")
    return [
        [curve[index] / curve[index - 1] - 1.0 if curve[index - 1] else 0.0 for curve in curves]
        for index in range(1, length)
    ]


def report(
    *,
    returns: Sequence[float] | None = None,
    trial_sharpes: Sequence[float] | None = None,
    matrix: Sequence[Sequence[float]] | None = None,
    blocks: int = 10,
) -> MultipleTestingReport:
    """Run whichever corrections the supplied evidence supports."""

    trials = len(trial_sharpes) if trial_sharpes else (len(matrix[0]) if matrix else 0)
    deflated = None
    if returns and trial_sharpes:
        try:
            deflated = deflated_sharpe(returns, trial_sharpes)
        except MultipleTestingError:
            deflated = None
    overfitting = None
    if matrix:
        try:
            overfitting = probability_of_backtest_overfitting(matrix, blocks=blocks)
        except MultipleTestingError:
            overfitting = None
    return MultipleTestingReport(deflated=deflated, overfitting=overfitting, trials=trials)
