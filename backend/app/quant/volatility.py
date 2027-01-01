"""Volatility estimation and forecasting.

Each estimator reports what it assumed and how much data it saw, so a forecast
can be refused when the sample is too small to support it. ``garch11_fit`` also
returns the EWMA forecast it must beat: a GARCH fit that does not improve on the
baseline is not evidence of anything.
"""

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

from app.quant.optimize import nelder_mead

MIN_OBSERVATIONS = 30


class VolatilityError(ValueError):
    """The series cannot support this estimator."""


def _returns(values: ArrayLike, name: str = "returns") -> NDArray[np.float64]:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1:
        raise VolatilityError(f"{name} must be one-dimensional")
    if array.size < MIN_OBSERVATIONS:
        raise VolatilityError(f"{name} needs at least {MIN_OBSERVATIONS} observations")
    if not np.all(np.isfinite(array)):
        raise VolatilityError(f"{name} must be finite")
    return array


def log_returns(prices: ArrayLike) -> NDArray[np.float64]:
    """Continuously compounded returns from a price series."""

    array = np.asarray(prices, dtype=float)
    if array.ndim != 1 or array.size < 2:
        raise VolatilityError("prices must be a 1-D series of at least two values")
    if not np.all(np.isfinite(array)) or np.any(array <= 0):
        raise VolatilityError("prices must be finite and strictly positive")
    return np.diff(np.log(array))


def historical_volatility(returns: ArrayLike, periods_per_year: int = 252, *, ddof: int = 1) -> float:
    """Annualised sample standard deviation of returns."""

    array = _returns(returns)
    return float(array.std(ddof=ddof) * np.sqrt(periods_per_year))


def realized_volatility(returns: ArrayLike, periods_per_year: int = 252) -> float:
    """Annualised root sum of squared returns (zero-mean estimator)."""

    array = _returns(returns)
    return float(np.sqrt(np.sum(array**2)) * np.sqrt(periods_per_year / array.size))


def ewma_volatility(returns: ArrayLike, decay: float = 0.94, periods_per_year: int = 252) -> float:
    """RiskMetrics EWMA volatility, annualised."""

    array = _returns(returns)
    if not 0.0 <= decay < 1.0:
        raise VolatilityError("decay must be in [0, 1)")
    variance = array[0] ** 2
    for value in array[1:]:
        variance = decay * variance + (1.0 - decay) * value**2
    return float(np.sqrt(variance) * np.sqrt(periods_per_year))


@dataclass(frozen=True)
class GarchFit:
    """A fitted GARCH(1,1) with the evidence needed to judge it."""

    omega: float
    alpha: float
    beta: float
    log_likelihood: float
    converged: bool
    observations: int
    periods_per_year: int
    unconditional_volatility: float
    ewma_volatility: float
    forecast_volatility: float

    @property
    def persistence(self) -> float:
        return self.alpha + self.beta

    def as_dict(self) -> dict[str, object]:
        return {
            "omega": self.omega,
            "alpha": self.alpha,
            "beta": self.beta,
            "persistence": self.persistence,
            "log_likelihood": self.log_likelihood,
            "converged": self.converged,
            "observations": self.observations,
            "periods_per_year": self.periods_per_year,
            "unconditional_volatility": self.unconditional_volatility,
            "ewma_volatility": self.ewma_volatility,
            "forecast_volatility": self.forecast_volatility,
        }


def _garch_variance(omega: float, alpha: float, beta: float, values: NDArray) -> NDArray:
    variance = np.empty(values.size)
    variance[0] = values.var()
    for index in range(1, values.size):
        variance[index] = omega + alpha * values[index - 1] ** 2 + beta * variance[index - 1]
    return variance


def _log_likelihood(omega: float, alpha: float, beta: float, values: NDArray) -> float:
    variance = _garch_variance(omega, alpha, beta, values)
    if np.any(variance <= 0):
        return -np.inf
    return float(-0.5 * np.sum(np.log(2.0 * np.pi) + np.log(variance) + values**2 / variance))


def _unpack(parameters: NDArray) -> tuple[float, float, float]:
    omega = float(np.exp(parameters[0]))
    total = float(1.0 / (1.0 + np.exp(-parameters[1])))
    share = float(1.0 / (1.0 + np.exp(-parameters[2])))
    total = min(max(total, 1e-6), 0.999999)
    return omega, total * share, total * (1.0 - share)


def garch11_fit(returns: ArrayLike, periods_per_year: int = 252) -> GarchFit:
    """Fit GARCH(1,1) by maximum likelihood from several starting points."""

    values = _returns(returns)
    variance = float(values.var())
    if variance <= 0:
        raise VolatilityError("returns have zero variance; GARCH is undefined")

    best: tuple[NDArray, float, bool] | None = None
    for total in (0.90, 0.95, 0.98):
        for share in (0.05, 0.15, 0.35):
            start = np.array(
                [
                    np.log(variance * (1.0 - total)),
                    np.log(total / (1.0 - total)),
                    np.log(share / (1.0 - share)),
                ]
            )
            point, value, converged = nelder_mead(
                lambda parameters: -_log_likelihood(*_unpack(parameters), values),
                start,
                max_iterations=2000,
            )
            if best is None or value < best[1]:
                best = (point, value, converged)
    assert best is not None
    omega, alpha, beta = _unpack(best[0])
    variance_path = _garch_variance(omega, alpha, beta, values)
    unconditional = float(np.sqrt(omega / max(1.0 - alpha - beta, 1e-9)) * np.sqrt(periods_per_year))
    next_variance = float(omega + alpha * values[-1] ** 2 + beta * variance_path[-1])
    return GarchFit(
        omega=omega,
        alpha=alpha,
        beta=beta,
        log_likelihood=-best[1],
        converged=bool(best[2]),
        observations=int(values.size),
        periods_per_year=periods_per_year,
        unconditional_volatility=unconditional,
        ewma_volatility=ewma_volatility(values, 0.94, periods_per_year),
        forecast_volatility=float(np.sqrt(next_variance) * np.sqrt(periods_per_year)),
    )


def garch11_forecast(
    fit: GarchFit, last_return: float, last_variance: float, horizon: int
) -> NDArray[np.float64]:
    """Annualised volatility forecast for each step of ``horizon``."""

    if horizon < 1:
        raise VolatilityError("horizon must be at least 1")
    forecasts = np.empty(horizon)
    variance = fit.omega + fit.alpha * last_return**2 + fit.beta * last_variance
    for step in range(horizon):
        forecasts[step] = np.sqrt(variance) * np.sqrt(fit.periods_per_year)
        variance = fit.omega + fit.persistence * variance
    return forecasts


def forecast_interval(
    fit: GarchFit,
    last_return: float,
    last_variance: float,
    horizon: int,
    level: float = 0.95,
) -> tuple[float, float]:
    """Return interval for the cumulative return over ``horizon`` bars.

    Uses the Gaussian conditional assumption of the model, so it understates fat
    tails. It is reported as a model interval, not a probability guarantee.
    """

    if not 0.0 < level < 1.0:
        raise VolatilityError("level must be between 0 and 1")
    annualised = garch11_forecast(fit, last_return, last_variance, horizon)
    variances = (annualised / np.sqrt(fit.periods_per_year)) ** 2
    sigma = float(np.sqrt(variances.sum()))
    # Inverse normal CDF via the Acklam rational approximation.
    z = _normal_quantile(0.5 + level / 2.0)
    return -z * sigma, z * sigma


def _normal_quantile(probability: float) -> float:
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00, 3.754408661907416e00]
    low, high = 0.02425, 1 - 0.02425
    if probability < low:
        q: float = float(np.sqrt(-2 * np.log(probability)))
        return float(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1
        )
    if probability > high:
        q = float(np.sqrt(-2 * np.log(1 - probability)))
        return -float(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1
        )
    q = probability - 0.5
    r = q * q
    return (
        float(((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
        * q
        / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1)
    )
