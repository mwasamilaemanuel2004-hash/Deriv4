"""Regime detection.

Two filters, both fitted by maximum likelihood on the series they are given:

- ``kalman_local_level``: a random-walk-plus-noise state estimate, which is what
  separates "the level moved" from "the observation was noisy".
- ``gaussian_hmm_fit``: a two-or-more-state hidden Markov model, whose states are
  ordered by mean so ``0`` is always the low state. A regime label is a summary
  of the fitted model, not a prediction of what happens next.
"""

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

from app.quant.optimize import nelder_mead


class RegimeError(ValueError):
    """The series cannot support this model."""


def _series(values: ArrayLike, minimum: int = 20) -> NDArray[np.float64]:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1 or array.size < minimum:
        raise RegimeError(f"series needs at least {minimum} observations")
    if not np.all(np.isfinite(array)):
        raise RegimeError("series must be finite")
    return array


@dataclass(frozen=True)
class KalmanFit:
    levels: tuple[float, ...]
    process_variance: float
    observation_variance: float
    log_likelihood: float
    converged: bool
    observations: int

    def as_dict(self) -> dict[str, object]:
        return {
            "process_variance": self.process_variance,
            "observation_variance": self.observation_variance,
            "log_likelihood": self.log_likelihood,
            "converged": self.converged,
            "observations": self.observations,
            "latest_level": self.levels[-1] if self.levels else None,
        }


def _kalman_run(
    observations: NDArray[np.float64], process_variance: float, observation_variance: float
) -> tuple[NDArray[np.float64], float]:
    level = float(observations[0])
    variance = float(observations.var()) if observations.size > 1 else observation_variance
    levels = np.empty(observations.size)
    log_likelihood = 0.0
    for index, observation in enumerate(observations):
        predicted = level
        predicted_variance = variance + process_variance
        innovation = observation - predicted
        innovation_variance = predicted_variance + observation_variance
        if innovation_variance <= 0:
            raise RegimeError("innovation variance collapsed to zero")
        log_likelihood += -0.5 * (
            np.log(2.0 * np.pi * innovation_variance) + innovation**2 / innovation_variance
        )
        gain = predicted_variance / innovation_variance
        level = predicted + gain * innovation
        variance = (1.0 - gain) * predicted_variance
        levels[index] = level
    return levels, float(log_likelihood)


def kalman_local_level(observations: ArrayLike) -> KalmanFit:
    """Fit a local-level state space model by maximum likelihood."""

    values = _series(observations)
    spread = float(values.var())
    if spread <= 0:
        raise RegimeError("series has zero variance")

    def objective(parameters: NDArray) -> float:
        process = float(np.exp(parameters[0]))
        observation = float(np.exp(parameters[1]))
        try:
            _, log_likelihood = _kalman_run(values, process, observation)
        except RegimeError:
            return np.inf
        return -log_likelihood

    point, value, converged = nelder_mead(
        objective, np.array([np.log(spread * 0.1), np.log(spread)]), max_iterations=1500
    )
    process, observation = float(np.exp(point[0])), float(np.exp(point[1]))
    levels, log_likelihood = _kalman_run(values, process, observation)
    return KalmanFit(
        levels=tuple(float(value) for value in levels),
        process_variance=process,
        observation_variance=observation,
        log_likelihood=log_likelihood,
        converged=bool(converged),
        observations=int(values.size),
    )


@dataclass(frozen=True)
class HMMFit:
    means: tuple[float, ...]
    variances: tuple[float, ...]
    transition: tuple[tuple[float, ...], ...]
    initial: tuple[float, ...]
    posteriors: tuple[tuple[float, ...], ...]
    states: tuple[int, ...]
    log_likelihood: float
    converged: bool
    iterations: int

    def as_dict(self) -> dict[str, object]:
        return {
            "means": list(self.means),
            "variances": list(self.variances),
            "transition": [list(row) for row in self.transition],
            "initial": list(self.initial),
            "log_likelihood": self.log_likelihood,
            "converged": self.converged,
            "iterations": self.iterations,
            "state_counts": {str(state): self.states.count(state) for state in sorted(set(self.states))},
        }


def _emission(observations: NDArray[np.float64], means: NDArray, variances: NDArray) -> NDArray:
    size = observations.size
    states = means.size
    density = np.empty((size, states))
    for state in range(states):
        variance = max(float(variances[state]), 1e-12)
        density[:, state] = np.exp(-0.5 * (observations - means[state]) ** 2 / variance) / np.sqrt(
            2.0 * np.pi * variance
        )
    return np.maximum(density, 1e-300)


def _forward_backward(
    density: NDArray, transition: NDArray, initial: NDArray
) -> tuple[NDArray, NDArray, float]:
    size, states = density.shape
    alpha = np.empty((size, states))
    scales = np.empty(size)
    alpha[0] = initial * density[0]
    scales[0] = alpha[0].sum()
    alpha[0] /= scales[0]
    for index in range(1, size):
        alpha[index] = (alpha[index - 1] @ transition) * density[index]
        scales[index] = alpha[index].sum()
        alpha[index] /= scales[index]
    beta = np.ones((size, states))
    for index in range(size - 2, -1, -1):
        beta[index] = (transition @ (density[index + 1] * beta[index + 1])) / scales[index + 1]
    gamma = alpha * beta
    gamma /= gamma.sum(axis=1, keepdims=True)
    xi_sum = np.zeros((states, states))
    for index in range(size - 1):
        xi = (alpha[index][:, None] * transition * (density[index + 1] * beta[index + 1])[None, :]) / scales[
            index + 1
        ]
        xi_sum += xi
    log_likelihood = float(np.sum(np.log(scales)))
    return gamma, xi_sum, log_likelihood


def gaussian_hmm_fit(
    observations: ArrayLike, *, states: int = 2, iterations: int = 300, tolerance: float = 1e-8
) -> HMMFit:
    """Fit a Gaussian hidden Markov model with Baum-Welch (EM)."""

    values = _series(observations)
    if states < 2 or states > 5:
        raise RegimeError("states must be between 2 and 5")
    if values.size < states * 10:
        raise RegimeError("series is too short for this many states")
    quantiles = np.quantile(values, np.linspace(0.5 / states, 1.0 - 0.5 / states, states))
    means = np.sort(quantiles)
    variances = np.full(states, max(float(values.var()), 1e-12))
    transition = np.full((states, states), 0.1 / max(states - 1, 1))
    np.fill_diagonal(transition, 0.9)
    initial = np.full(states, 1.0 / states)

    previous = -np.inf
    log_likelihood = previous
    converged = False
    used = 0
    for iteration in range(1, iterations + 1):
        used = iteration
        density = _emission(values, means, variances)
        gamma, xi_sum, log_likelihood = _forward_backward(density, transition, initial)
        weights = gamma.sum(axis=0) + 1e-12
        means = (gamma * values[:, None]).sum(axis=0) / weights
        variances = np.maximum((gamma * (values[:, None] - means) ** 2).sum(axis=0) / weights, 1e-12)
        row_totals = xi_sum.sum(axis=1, keepdims=True) + 1e-12
        transition = xi_sum / row_totals
        initial = gamma[0] / gamma[0].sum()
        if abs(log_likelihood - previous) < tolerance * (abs(previous) + tolerance):
            converged = True
            break
        previous = log_likelihood

    density = _emission(values, means, variances)
    gamma, _, log_likelihood = _forward_backward(density, transition, initial)
    order = np.argsort(means)
    means = means[order]
    variances = variances[order]
    transition = transition[np.ix_(order, order)]
    initial = initial[order]
    gamma = gamma[:, order]
    raw_states = np.argmax(gamma, axis=1)
    return HMMFit(
        means=tuple(float(value) for value in means),
        variances=tuple(float(value) for value in variances),
        transition=tuple(tuple(float(value) for value in row) for row in transition),
        initial=tuple(float(value) for value in initial),
        posteriors=tuple(tuple(float(value) for value in row) for row in gamma),
        states=tuple(int(value) for value in raw_states),
        log_likelihood=float(log_likelihood),
        converged=bool(converged),
        iterations=used,
    )


def current_regime(fit: HMMFit) -> int:
    """Most probable state at the last observation."""

    return fit.states[-1] if fit.states else 0
