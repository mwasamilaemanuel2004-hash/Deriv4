"""Tail risk beyond the sample: the peaks-over-threshold estimate.

A 99th percentile computed from 300 returns is the third-worst observation. It says
nothing about the 99.9th, and it cannot extrapolate, because it has never seen one. Extreme
value theory does extrapolate, at a price: it assumes the exceedances over a high threshold
follow a generalised Pareto distribution, and that assumption is only as good as the
threshold and the sample.

Method of moments fit of the GPD (stable, closed form, no optimiser):

* shape ``xi = (1 - mean^2 / variance) / 2``
* scale ``beta = mean * (1 - xi)``

Then, for a tail probability ``p`` above the threshold (``n`` observations, ``n_u``
exceedances):

* ``VaR_p = u + beta / xi * ((n / n_u * p)^(-xi) - 1)``
* ``ES_q = (VaR_q + beta - xi * u) / (1 - xi)``

Refusals: fewer than 100 observations, fewer than 20 exceedances (the fit is then a guess
with a formula attached), a zero-variance sample, and a shape estimate at or beyond 1 -
where the mean of the tail does not exist and an "expected shortfall" would be a number
invented by the arithmetic.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike

MIN_OBSERVATIONS = 100
MIN_EXCEEDANCES = 20


class TailRiskError(ValueError):
    """The sample cannot support a tail estimate."""


@dataclass(frozen=True)
class TailRisk:
    threshold: float
    exceedances: int
    observations: int
    shape: float
    scale: float
    var_99: float
    es_99: float
    method: str = "generalised Pareto (peaks over threshold)"

    def as_dict(self) -> dict[str, object]:
        return {
            "threshold": round(self.threshold, 8),
            "exceedances": self.exceedances,
            "observations": self.observations,
            "shape_xi": round(self.shape, 6),
            "scale_beta": round(self.scale, 8),
            "var_99": round(self.var_99, 8),
            "es_99": round(self.es_99, 8),
            "method": self.method,
            "caveat": (
                "the estimate extrapolates beyond the sample; a wrong threshold or a "
                "non-stationary tail makes it wrong without warning"
            ),
        }


def fit_gpd(excesses: ArrayLike) -> tuple[float, float]:
    """Method-of-moments GPD shape and scale for positive exceedances."""
    values = np.asarray(excesses, dtype=float)
    if values.ndim != 1:
        raise TailRiskError("excesses must be one-dimensional")
    if values.size < MIN_EXCEEDANCES:
        raise TailRiskError(f"at least {MIN_EXCEEDANCES} exceedances are required")
    if np.any(values <= 0):
        raise TailRiskError("excesses are strictly above the threshold, so all must be positive")
    mean = float(np.mean(values))
    variance = float(np.var(values, ddof=1))
    if variance == 0.0:
        raise TailRiskError("zero-variance exceedances give no shape estimate")
    shape = (1.0 - mean**2 / variance) / 2.0
    if shape >= 1.0:
        raise TailRiskError("an estimated shape at or above 1 has no finite mean")
    scale = mean * (1.0 - shape)
    if scale <= 0.0:
        raise TailRiskError("the fitted scale is not positive")
    return shape, scale


def tail_risk(
    losses: ArrayLike,
    *,
    threshold_quantile: float = 0.95,
    tail_probability: float = 0.01,
) -> TailRisk:
    """VaR and expected shortfall from the fitted tail, at ``tail_probability``."""
    values = np.asarray(losses, dtype=float)
    if values.ndim != 1:
        raise TailRiskError("losses must be one-dimensional")
    if values.size < MIN_OBSERVATIONS:
        raise TailRiskError(f"at least {MIN_OBSERVATIONS} observations are required")
    if not np.all(np.isfinite(values)):
        raise TailRiskError("losses must be finite")
    if not 0.0 < threshold_quantile < 1.0:
        raise TailRiskError("threshold_quantile is a fraction between 0 and 1")
    if not 0.0 < tail_probability < 1.0 - threshold_quantile:
        raise TailRiskError("tail_probability must lie beyond the threshold quantile")

    threshold = float(np.quantile(values, threshold_quantile))
    exceedances = values[values > threshold] - threshold
    if exceedances.size < MIN_EXCEEDANCES:
        raise TailRiskError(
            f"only {exceedances.size} exceedances above {threshold:.6f}; "
            f"{MIN_EXCEEDANCES} are required before extrapolating"
        )
    shape, scale = fit_gpd(exceedances)
    # ``tail_probability`` is the tail mass beyond the quantile (0.01 for a 99% VaR), so the
    # exceedance ratio uses it directly: n/n_u * p.
    ratio = values.size / exceedances.size * tail_probability
    if shape == 0.0:
        var = threshold + scale * np.log(ratio)
    else:
        var = threshold + scale / shape * (ratio ** (-shape) - 1.0)
    es = (var + scale - shape * threshold) / (1.0 - shape)
    if not np.isfinite(var) or not np.isfinite(es):
        raise TailRiskError("the fitted tail produced a non-finite estimate")
    return TailRisk(
        threshold=threshold,
        exceedances=int(exceedances.size),
        observations=int(values.size),
        shape=shape,
        scale=scale,
        var_99=float(var),
        es_99=float(es),
    )
