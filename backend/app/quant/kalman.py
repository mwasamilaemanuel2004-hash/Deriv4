"""A Kalman filter for relationships that do not stay still.

A rolling OLS hedge ratio is a guess about the past: it treats the last N bars as one
regime and gives the most recent bar the same weight as the oldest. A Kalman filter states
the relationship as a state that evolves - ``beta_t = beta_{t-1} + noise`` - and updates it
as each observation arrives, so the ratio can drift without a window that has to be chosen.

Model:

* state: ``[intercept, slope]``, random walk with variance ``state_variance``
* observation: ``y_t = intercept_t + slope_t * x_t + noise``, variance ``observation_variance``
* both variances are caller-supplied, because estimating them requires assumptions this
  module should not hide. The log-likelihood is returned so a grid over them is possible.

What it is not: an alpha generator. It estimates a relationship; whether that relationship
is stable, tradable, or even real is what ``app/quant/cointegration.py`` is for.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from numpy.typing import ArrayLike, NDArray

MIN_OBSERVATIONS = 60


class KalmanError(ValueError):
    """The inputs cannot support the filter."""


@dataclass
class DynamicRegression:
    """Kalman-filtered intercept and slope of ``y`` on ``x``."""

    state_variance: float = 1e-4
    observation_variance: float = 1e-3
    intercepts: NDArray[np.float64] = field(default_factory=lambda: np.zeros(0))
    slopes: NDArray[np.float64] = field(default_factory=lambda: np.zeros(0))
    residual_variance: float = 0.0
    log_likelihood: float = float("-inf")

    def __post_init__(self) -> None:
        if self.state_variance < 0 or self.observation_variance <= 0:
            raise KalmanError("state_variance >= 0 and observation_variance > 0 are required")

    def fit(self, y: ArrayLike, x: ArrayLike) -> DynamicRegression:
        dependent = np.asarray(y, dtype=float)
        regressor = np.asarray(x, dtype=float)
        if dependent.ndim != 1 or regressor.ndim != 1:
            raise KalmanError("y and x must be one-dimensional")
        if dependent.size != regressor.size:
            raise KalmanError("y and x must have the same length")
        if dependent.size < MIN_OBSERVATIONS:
            raise KalmanError(f"at least {MIN_OBSERVATIONS} observations are required")
        if not (np.all(np.isfinite(dependent)) and np.all(np.isfinite(regressor))):
            raise KalmanError("y and x must be finite")

        state = np.array([0.0, 1.0], dtype=float)
        covariance = np.eye(2) * 1.0
        process = np.eye(2) * self.state_variance
        measurement_variance = self.observation_variance
        intercepts = np.empty(dependent.size)
        slopes = np.empty(dependent.size)
        residuals = np.empty(dependent.size)
        log_likelihood = 0.0

        for index in range(dependent.size):
            observation = np.array([1.0, regressor[index]])
            covariance = covariance + process
            predicted = float(observation @ state)
            innovation = float(dependent[index]) - predicted
            innovation_variance = float(observation @ covariance @ observation) + measurement_variance
            gain = (covariance @ observation) / innovation_variance
            state = state + gain * innovation
            covariance = covariance - np.outer(gain, observation @ covariance)
            covariance = 0.5 * (covariance + covariance.T)
            intercepts[index] = state[0]
            slopes[index] = state[1]
            residuals[index] = innovation
            log_likelihood += -0.5 * (
                np.log(2.0 * np.pi * innovation_variance) + innovation**2 / innovation_variance
            )

        self.intercepts = intercepts
        self.slopes = slopes
        self.residual_variance = float(np.var(residuals, ddof=1))
        self.log_likelihood = float(log_likelihood)
        return self

    def current(self) -> tuple[float, float]:
        """The latest estimate, which is the only one a live decision may use."""
        if self.slopes.size == 0:
            raise KalmanError("fit the model before asking for its state")
        return float(self.intercepts[-1]), float(self.slopes[-1])

    def summary(self) -> dict[str, object]:
        if self.slopes.size == 0:
            raise KalmanError("fit the model before summarising it")
        intercept, slope = self.current()
        return {
            "intercept": round(intercept, 8),
            "slope": round(slope, 8),
            "residual_variance": round(self.residual_variance, 12),
            "log_likelihood": round(self.log_likelihood, 4),
            "state_variance": self.state_variance,
            "observation_variance": self.observation_variance,
            "slope_range": [round(float(np.min(self.slopes)), 8), round(float(np.max(self.slopes)), 8)],
        }
