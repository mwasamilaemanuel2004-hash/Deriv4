"""Unconstrained minimisation.

A small Nelder-Mead simplex, used where a model needs maximum likelihood and
``scipy`` is not a dependency of this project. It is not a replacement for a
proper optimiser: it has no gradient information, so callers must re-fit from
several starts when the likelihood surface may be multi-modal.
"""

from collections.abc import Callable, Sequence

import numpy as np
from numpy.typing import NDArray

DEFAULT_TOLERANCE = 1e-10
DEFAULT_MAX_ITERATIONS = 4000


class OptimisationError(RuntimeError):
    """The objective could not be evaluated."""


def nelder_mead(
    objective: Callable[[np.ndarray], float],
    start: Sequence[float] | NDArray[np.float64],
    *,
    step: float = 0.15,
    tolerance: float = DEFAULT_TOLERANCE,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
) -> tuple[np.ndarray, float, bool]:
    """Minimise ``objective`` and return ``(parameters, value, converged)``."""

    x0 = np.asarray(start, dtype=float)
    if x0.ndim != 1 or x0.size == 0:
        raise OptimisationError("start must be a non-empty 1-D sequence")

    n = x0.size
    simplex = np.empty((n + 1, n))
    simplex[0] = x0
    for i in range(n):
        point = x0.copy()
        point[i] += step if point[i] == 0 else step * abs(point[i])
        simplex[i + 1] = point

    values = np.empty(n + 1)
    for i in range(n + 1):
        values[i] = _evaluate(objective, simplex[i])

    alpha, gamma, rho, sigma = 1.0, 2.0, 0.5, 0.5
    for _ in range(max_iterations):
        order = np.argsort(values)
        simplex = simplex[order]
        values = values[order]
        if abs(values[-1] - values[0]) <= tolerance * (abs(values[0]) + tolerance):
            return simplex[0], float(values[0]), True

        centroid = simplex[:-1].mean(axis=0)
        reflected = centroid + alpha * (centroid - simplex[-1])
        reflected_value = _evaluate(objective, reflected)
        if reflected_value < values[0]:
            expanded = centroid + gamma * (reflected - centroid)
            expanded_value = _evaluate(objective, expanded)
            if expanded_value < reflected_value:
                simplex[-1], values[-1] = expanded, expanded_value
            else:
                simplex[-1], values[-1] = reflected, reflected_value
            continue
        if reflected_value < values[-2]:
            simplex[-1], values[-1] = reflected, reflected_value
            continue

        contracted = centroid + rho * (simplex[-1] - centroid)
        contracted_value = _evaluate(objective, contracted)
        if contracted_value < values[-1]:
            simplex[-1], values[-1] = contracted, contracted_value
            continue

        for i in range(1, n + 1):
            simplex[i] = simplex[0] + sigma * (simplex[i] - simplex[0])
            values[i] = _evaluate(objective, simplex[i])

    order = np.argsort(values)
    return simplex[order[0]], float(values[order[0]]), False


def _evaluate(objective: Callable[[np.ndarray], float], point: np.ndarray) -> float:
    value = float(objective(point))
    return value if np.isfinite(value) else np.inf
