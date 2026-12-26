"""Cointegration: does this spread actually hold together, or does it only look like it?

Pairs and market-neutral work begin with one question: are these two price series tethered,
or are they two random walks that happened to drift together in the sample? A test that can
say no is the difference between a strategy and a story.

The implementation is Engle-Granger:

1. Regress ``y`` on ``x`` and keep the residual (the spread).
2. Test the residual for a unit root with an augmented Dickey-Fuller regression, lags
   chosen by AIC up to a stated maximum.
3. Compare the statistic with cointegration critical values - which are tighter than plain
   ADF critical values, because the residual was estimated rather than observed.
4. Report the hedge ratio, the half-life of a deviation, and the verdict in words.

Two honesty rules are enforced in code:

* **A short sample is refused, not tested.** With fewer than 60 observations the test has
  almost no power, so it would return "no cointegration" for a genuinely cointegrated pair
  and look authoritative while doing it.
* **A constant series is refused.** A constant regressor makes the hedge ratio undefined,
  and dividing by near-zero variance produces a huge statistic that means nothing.

The critical values are the widely cited large-sample Engle-Granger values for one
regressor with a constant. They are approximations, not exact finite-sample quantiles: for
small samples the MacKinnon response surface should be used, and this module says so in
its own output rather than hiding it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

MIN_OBSERVATIONS = 60

#: Engle-Granger, one regressor, constant included, large sample.
COINTEGRATION_CRITICAL: dict[str, float] = {"1%": -3.90, "5%": -3.34, "10%": -3.04}

#: Plain ADF with a constant, large sample. Used when testing a single series.
ADF_CRITICAL: dict[str, float] = {"1%": -3.43, "5%": -2.86, "10%": -2.57}


class CointegrationError(ValueError):
    """The series cannot support the test."""


@dataclass(frozen=True)
class ADFResult:
    statistic: float
    lags: int
    observations: int
    critical_values: dict[str, float]

    @property
    def stationary(self) -> bool:
        return self.statistic < self.critical_values["5%"]

    def as_dict(self) -> dict[str, object]:
        return {
            "statistic": round(self.statistic, 4),
            "lags": self.lags,
            "observations": self.observations,
            "critical_values": dict(self.critical_values),
            "stationary_at_5pct": self.stationary,
        }


@dataclass(frozen=True)
class CointegrationResult:
    """Everything needed to decide whether to keep looking, and nothing more."""

    hedge_ratio: float
    intercept: float
    statistic: float
    lags: int
    observations: int
    critical_values: dict[str, float]
    half_life: float | None
    spread_std: float
    cointegrated: bool
    verdict: str
    notes: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "hedge_ratio": round(self.hedge_ratio, 6),
            "intercept": round(self.intercept, 6),
            "statistic": round(self.statistic, 4),
            "lags": self.lags,
            "observations": self.observations,
            "critical_values": dict(self.critical_values),
            "half_life": None if self.half_life is None else round(self.half_life, 4),
            "spread_std": round(self.spread_std, 6),
            "cointegrated": self.cointegrated,
            "verdict": self.verdict,
            "notes": list(self.notes),
        }


def _vector(values: ArrayLike, name: str) -> NDArray[np.float64]:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1:
        raise CointegrationError(f"{name} must be one-dimensional")
    if array.size < MIN_OBSERVATIONS:
        raise CointegrationError(f"{name} needs at least {MIN_OBSERVATIONS} observations, got {array.size}")
    if not np.all(np.isfinite(array)):
        raise CointegrationError(f"{name} must be finite")
    return array


def _levels(prices: ArrayLike, name: str) -> NDArray[np.float64]:
    array = _vector(prices, name)
    if np.any(array <= 0):
        raise CointegrationError(f"{name} must be strictly positive; pass prices, not returns")
    return array


def hedge_ratio(y: ArrayLike, x: ArrayLike) -> tuple[float, float, NDArray[np.float64]]:
    """OLS ``y = intercept + ratio * x``; returns (ratio, intercept, residual)."""
    dependent = _levels(y, "y")
    regressor = _levels(x, "x")
    if dependent.size != regressor.size:
        raise CointegrationError("y and x must have the same length")
    if float(np.std(regressor)) == 0.0:
        raise CointegrationError("x is constant, so no hedge ratio exists")
    design = np.column_stack([np.ones_like(regressor), regressor])
    coefficients, *_ = np.linalg.lstsq(design, dependent, rcond=None)
    fit = design @ coefficients
    return float(coefficients[1]), float(coefficients[0]), dependent - fit


def _adf_statistic(residual: NDArray[np.float64], lags: int) -> tuple[float, int]:
    dependent = np.diff(residual)
    lagged_level = residual[:-1]
    columns = [np.ones_like(lagged_level), lagged_level]
    for lag in range(1, lags + 1):
        columns.append(np.concatenate([np.zeros(lag), dependent[:-lag]]))
    design = np.column_stack(columns)
    target = dependent
    coefficients, *_ = np.linalg.lstsq(design, target, rcond=None)
    residuals = target - design @ coefficients
    degrees = target.size - design.shape[1]
    if degrees <= 0:
        raise CointegrationError("not enough observations for this lag length")
    variance = float(residuals @ residuals) / degrees
    covariance = variance * np.linalg.inv(design.T @ design)
    standard_error = math.sqrt(float(covariance[1, 1]))
    if standard_error == 0.0:
        raise CointegrationError("the regression is degenerate; the statistic is undefined")
    return float(coefficients[1] / standard_error), degrees


def _aic(residual: NDArray[np.float64], lags: int) -> float:
    dependent = np.diff(residual)
    lagged_level = residual[:-1]
    columns = [np.ones_like(lagged_level), lagged_level]
    for lag in range(1, lags + 1):
        columns.append(np.concatenate([np.zeros(lag), dependent[:-lag]]))
    design = np.column_stack(columns)
    coefficients, *_ = np.linalg.lstsq(design, dependent, rcond=None)
    residuals = dependent - design @ coefficients
    variance = float(residuals @ residuals) / dependent.size
    if variance <= 0.0:
        return -math.inf
    return dependent.size * math.log(variance) + 2 * (2 + lags)


def adf(
    values: ArrayLike,
    *,
    max_lag: int | None = None,
    critical_values: dict[str, float] | None = None,
) -> ADFResult:
    """Augmented Dickey-Fuller unit-root test with a constant and AIC-chosen lags."""
    series = _vector(values, "values")
    if max_lag is None:
        max_lag = int(min(10, max(1, math.floor(series.size ** (1 / 3)))))
    if max_lag < 0:
        raise CointegrationError("max_lag cannot be negative")
    best_lags = 0
    best_aic = math.inf
    for lags in range(max_lag + 1):
        try:
            score = _aic(series, lags)
        except CointegrationError:
            continue
        if score < best_aic:
            best_aic = score
            best_lags = lags
    statistic, observations = _adf_statistic(series, best_lags)
    return ADFResult(
        statistic=statistic,
        lags=best_lags,
        observations=observations,
        critical_values=dict(critical_values or ADF_CRITICAL),
    )


def half_life(spread: ArrayLike) -> float | None:
    """Bars for a deviation to halve, from ``Δs = c + φ s_prev``. ``None`` when φ >= 0."""
    values = _vector(spread, "spread")
    dependent = np.diff(values)
    lagged = values[:-1]
    design = np.column_stack([np.ones_like(lagged), lagged])
    coefficients, *_ = np.linalg.lstsq(design, dependent, rcond=None)
    phi = float(coefficients[1])
    if phi >= 0.0 or phi <= -1.0:
        return None
    return -math.log(2.0) / math.log(1.0 + phi)


def engle_granger(
    y: ArrayLike,
    x: ArrayLike,
    *,
    max_lag: int | None = None,
    significance: str = "5%",
) -> CointegrationResult:
    """Test whether ``y - ratio * x`` is stationary, and report what the test assumed."""
    if significance not in COINTEGRATION_CRITICAL:
        raise CointegrationError(f"significance must be one of {', '.join(COINTEGRATION_CRITICAL)}")
    ratio, intercept, residual = hedge_ratio(y, x)
    test = adf(residual, max_lag=max_lag, critical_values=COINTEGRATION_CRITICAL)
    cut = COINTEGRATION_CRITICAL[significance]
    cointegrated = test.statistic < cut
    life = half_life(residual)
    if cointegrated:
        verdict = "cointegrated"
        if life is None:
            verdict = "cointegrated_but_not_mean_reverting"
    else:
        verdict = "no_cointegration"
    notes = [
        "critical values are large-sample Engle-Granger approximations for one regressor "
        "with a constant; small samples need the MacKinnon response surface",
        "the residual was estimated, which is why these cut-offs are tighter than plain ADF",
    ]
    if life is not None and life > test.observations / 2:
        notes.append("half-life exceeds half the sample; the spread is too slow to trade on this window")
    return CointegrationResult(
        hedge_ratio=ratio,
        intercept=intercept,
        statistic=test.statistic,
        lags=test.lags,
        observations=test.observations,
        critical_values=dict(COINTEGRATION_CRITICAL),
        half_life=life,
        spread_std=float(np.std(residual, ddof=1)),
        cointegrated=cointegrated,
        verdict=verdict,
        notes=tuple(notes),
    )


def zscore(spread: ArrayLike, window: int = 60) -> NDArray[np.float64]:
    """Rolling z-score of a spread, ``NaN`` until the window is full.

    A signal computed before the window fills would be a signal computed on unknown
    variance, so those points are left empty rather than filled with a guess.
    """
    values = np.asarray(spread, dtype=float)
    if values.ndim != 1:
        raise CointegrationError("spread must be one-dimensional")
    if window < 10:
        raise CointegrationError("a z-score window below 10 is noise, not a measurement")
    if values.size < window:
        raise CointegrationError(f"spread needs at least {window} observations")
    scores = np.full(values.size, np.nan)
    for index in range(window - 1, values.size):
        window_values = values[index - window + 1 : index + 1]
        deviation = float(np.std(window_values, ddof=1))
        if deviation == 0.0:
            continue
        scores[index] = (values[index] - float(np.mean(window_values))) / deviation
    return scores
