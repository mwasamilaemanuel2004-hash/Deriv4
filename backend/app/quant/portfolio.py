"""Portfolio risk and allocation.

Risk numbers are reported as positive losses. Allocation optimisers are
long-only and fully invested (weights sum to one, no leverage) unless the caller
asks otherwise, because an optimiser that may short without a borrow model
produces weights nobody can implement.
"""

from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

TRADING_DAYS = 252


class PortfolioError(ValueError):
    """The inputs cannot support this calculation."""


def _vector(values: ArrayLike, name: str) -> NDArray[np.float64]:
    array = np.asarray(values, dtype=float)
    if array.ndim != 1 or array.size == 0:
        raise PortfolioError(f"{name} must be a non-empty 1-D array")
    if not np.all(np.isfinite(array)):
        raise PortfolioError(f"{name} must be finite")
    return array


def _covariance(covariance: ArrayLike) -> NDArray[np.float64]:
    matrix = np.asarray(covariance, dtype=float)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
        raise PortfolioError("covariance must be square")
    if not np.all(np.isfinite(matrix)):
        raise PortfolioError("covariance must be finite")
    if np.any(np.diag(matrix) <= 0):
        raise PortfolioError("covariance must have a positive diagonal")
    return matrix


def portfolio_return(weights: ArrayLike, mean_returns: ArrayLike) -> float:
    return float(np.dot(_vector(weights, "weights"), _vector(mean_returns, "mean_returns")))


def portfolio_volatility(weights: ArrayLike, covariance: ArrayLike) -> float:
    vector = _vector(weights, "weights")
    matrix = _covariance(covariance)
    if vector.size != matrix.shape[0]:
        raise PortfolioError("weights and covariance dimensions differ")
    variance = float(vector @ matrix @ vector)
    if variance < 0:
        raise PortfolioError("covariance produced a negative variance")
    return float(np.sqrt(variance))


def sharpe_ratio(
    weights: ArrayLike, mean_returns: ArrayLike, covariance: ArrayLike, risk_free: float = 0.0
) -> float:
    volatility = portfolio_volatility(weights, covariance)
    if volatility == 0:
        raise PortfolioError("portfolio volatility is zero")
    return (portfolio_return(weights, mean_returns) - risk_free) / volatility


def var_historical(returns: ArrayLike, level: float = 0.95) -> float:
    """Historical VaR as a positive loss at the given confidence level."""

    array = _vector(returns, "returns")
    if not 0.0 < level < 1.0:
        raise PortfolioError("level must be between 0 and 1")
    quantile = float(np.quantile(array, 1.0 - level))
    return max(-quantile, 0.0)


def var_parametric(mean: float, sigma: float, level: float = 0.95) -> float:
    """Normal VaR as a positive loss."""

    if sigma < 0:
        raise PortfolioError("sigma must not be negative")
    if not 0.0 < level < 1.0:
        raise PortfolioError("level must be between 0 and 1")
    from app.quant.volatility import _normal_quantile

    z = _normal_quantile(level)
    return max(-(mean - z * sigma), 0.0)


def cvar_historical(returns: ArrayLike, level: float = 0.95) -> float:
    """Mean loss beyond the VaR threshold (expected shortfall), positive."""

    array = _vector(returns, "returns")
    threshold = var_historical(array, level)
    tail = array[array <= -threshold] if threshold > 0 else array[array <= np.quantile(array, 1.0 - level)]
    if tail.size == 0:
        return float(threshold)
    return float(max(-tail.mean(), 0.0))


def max_drawdown(equity: ArrayLike) -> float:
    """Largest peak-to-trough decline as a positive fraction."""

    curve = _vector(equity, "equity")
    if np.any(curve <= 0):
        raise PortfolioError("equity must be strictly positive")
    peaks = np.maximum.accumulate(curve)
    return float(np.max(1.0 - curve / peaks))


def kelly_fraction(win_probability: float, payoff_ratio: float, *, cap: float = 0.25) -> float:
    """Kelly stake for a binary bet, capped because full Kelly is fragile.

    ``payoff_ratio`` is win amount per unit staked. The result is floored at
    zero: a negative edge means no position, not a short position.
    """

    if not 0.0 < win_probability < 1.0:
        raise PortfolioError("win_probability must be between 0 and 1")
    if payoff_ratio <= 0:
        raise PortfolioError("payoff_ratio must be positive")
    if not 0.0 < cap <= 1.0:
        raise PortfolioError("cap must be between 0 and 1")
    edge = win_probability * payoff_ratio - (1.0 - win_probability)
    return float(min(max(edge / payoff_ratio, 0.0), cap))


def _project_simplex(vector: NDArray[np.float64]) -> NDArray[np.float64]:
    """Euclidean projection onto the probability simplex."""

    size = vector.size
    ordered = np.sort(vector)[::-1]
    cumulative = np.cumsum(ordered) - 1.0
    index = np.arange(1, size + 1)
    condition = ordered - cumulative / index > 0
    rho = int(np.nonzero(condition)[0][-1])
    theta = cumulative[rho] / (rho + 1.0)
    return np.maximum(vector - theta, 0.0)


def min_variance_weights(covariance: ArrayLike, *, iterations: int = 4000) -> NDArray[np.float64]:
    """Long-only, fully invested minimum-variance weights by projected gradient."""

    matrix = _covariance(covariance)
    size = matrix.shape[0]
    weights = np.full(size, 1.0 / size)
    step = 1.0 / (2.0 * np.max(np.linalg.eigvalsh(matrix)))
    for _ in range(iterations):
        gradient = 2.0 * matrix @ weights
        candidate = weights - step * gradient
        updated = _project_simplex(candidate)
        if np.max(np.abs(updated - weights)) < 1e-12:
            weights = updated
            break
        weights = updated
    return weights


def max_sharpe_weights(
    mean_returns: ArrayLike, covariance: ArrayLike, *, risk_free: float = 0.0, iterations: int = 4000
) -> NDArray[np.float64]:
    """Long-only tangency portfolio by projected gradient ascent on Sharpe."""

    means = _vector(mean_returns, "mean_returns")
    matrix = _covariance(covariance)
    if means.size != matrix.shape[0]:
        raise PortfolioError("mean_returns and covariance dimensions differ")
    excess = means - risk_free
    size = means.size
    weights = np.full(size, 1.0 / size)
    best = weights.copy()
    best_score = -np.inf
    rate = 1.0 / (np.max(np.abs(excess)) + np.max(np.linalg.eigvalsh(matrix)))
    for _ in range(iterations):
        variance = float(weights @ matrix @ weights)
        if variance <= 0:
            break
        score = float(weights @ excess) / np.sqrt(variance)
        if score > best_score:
            best_score, best = score, weights.copy()
        gradient = excess / np.sqrt(variance) - score * (matrix @ weights) / variance
        weights = _project_simplex(weights + rate * gradient)
    return best


def risk_parity_weights(covariance: ArrayLike, *, iterations: int = 2000) -> NDArray[np.float64]:
    """Equal risk contribution weights (long-only, fully invested)."""

    matrix = _covariance(covariance)
    size = matrix.shape[0]
    weights = 1.0 / np.sqrt(np.diag(matrix))
    weights /= weights.sum()
    target = 1.0 / size
    for _ in range(iterations):
        marginal = matrix @ weights
        contribution = weights * marginal
        total = contribution.sum()
        if total <= 0:
            raise PortfolioError("risk contributions are not positive")
        shares = contribution / total
        adjusted = weights * (target / shares) ** 0.5
        adjusted = adjusted / adjusted.sum()
        if np.max(np.abs(adjusted - weights)) < 1e-12:
            return adjusted
        weights = adjusted
    return weights


@dataclass(frozen=True)
class FrontierPoint:
    target_return: float
    volatility: float
    weights: tuple[float, ...]


def efficient_frontier(
    mean_returns: ArrayLike, covariance: ArrayLike, *, points: int = 12
) -> tuple[FrontierPoint, ...]:
    """Long-only frontier, traced by maximising ``w·mu - (lambda/2) w'Sw``.

    Large ``lambda`` produces the minimum-variance end, small ``lambda`` the
    maximum-return end. Only points at or above the minimum-variance return are
    returned, which is the efficient half of the curve.
    """

    means = _vector(mean_returns, "mean_returns")
    matrix = _covariance(covariance)
    if means.size != matrix.shape[0]:
        raise PortfolioError("mean_returns and covariance dimensions differ")
    if points < 2:
        raise PortfolioError("points must be at least 2")
    size = means.size
    largest = float(np.max(means)) if np.max(means) > 0 else 1.0
    frontier: list[FrontierPoint] = []
    minimum = min_variance_weights(matrix)
    minimum_return = float(minimum @ means)
    for index in range(points):
        lam = 10.0 ** (4.0 - 8.0 * index / (points - 1)) / max(largest, 1e-6)
        step = 1.0 / (np.max(np.abs(means)) + lam * np.max(np.linalg.eigvalsh(matrix)))
        weights = np.full(size, 1.0 / size)
        for _ in range(3000):
            gradient = means - lam * matrix @ weights
            updated = _project_simplex(weights + step * gradient)
            if np.max(np.abs(updated - weights)) < 1e-12:
                weights = updated
                break
            weights = updated
        realised = float(weights @ means)
        if realised + 1e-12 < minimum_return:
            continue
        variance = float(weights @ matrix @ weights)
        point = FrontierPoint(
            target_return=realised,
            volatility=float(np.sqrt(max(variance, 0.0))),
            weights=tuple(float(value) for value in weights),
        )
        if any(abs(point.target_return - seen.target_return) < 1e-6 for seen in frontier):
            continue
        frontier.append(point)
    return tuple(sorted(frontier, key=lambda entry: entry.target_return))
