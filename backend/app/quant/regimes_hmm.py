"""Hidden Markov regimes: estimate the states instead of naming them.

The rule-based regime label in ``app/quant/regimes.py`` answers "what does this look like
now" from thresholds. This module answers a different question: "what states could have
generated these returns, how persistent is each, and how sure are we right now". A
transition matrix that says a calm state lasts about 40 bars is a fact a sizing rule can
use; the word "ranging" is not.

Model: a Gaussian HMM with diagonal covariances, fitted by Baum-Welch (EM) in log space.
Initial means are spread over the observed quantiles and initial variances are the sample
variance, so the fit starts from the data rather than from a lucky guess.

Limits, stated rather than discovered later: the number of states is chosen by the caller,
not selected by the model; EM finds a local optimum, so two seeds can disagree; and state
labels are not ordered by meaning, so a caller must inspect the fitted means before naming
them. The module reports the log-likelihood history so convergence can be judged instead
of assumed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from numpy.typing import ArrayLike, NDArray

MIN_OBSERVATIONS = 100


class HMMError(ValueError):
    """The data or the model specification cannot support a fit."""


def _logsumexp(values: NDArray[np.float64], axis: int) -> NDArray[np.float64]:
    peak = np.max(values, axis=axis, keepdims=True)
    peak = np.where(np.isfinite(peak), peak, 0.0)
    total = peak + np.log(np.sum(np.exp(values - peak), axis=axis, keepdims=True))
    return np.asarray(np.squeeze(total, axis=axis), dtype=float)


@dataclass
class GaussianHMM:
    """Diagonal-covariance Gaussian HMM fitted with Baum-Welch."""

    n_states: int = 2
    iterations: int = 200
    tolerance: float = 1e-6
    seed: int = 0
    means: NDArray[np.float64] = field(default_factory=lambda: np.zeros((0, 1)))
    variances: NDArray[np.float64] = field(default_factory=lambda: np.zeros((0, 1)))
    transition: NDArray[np.float64] = field(default_factory=lambda: np.zeros((0, 0)))
    initial: NDArray[np.float64] = field(default_factory=lambda: np.zeros(0))
    log_likelihood: float = float("-inf")
    history: list[float] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.n_states < 2:
            raise HMMError("a regime model needs at least two states")
        if self.iterations < 1:
            raise HMMError("iterations must be positive")

    def _matrix(self, X: ArrayLike) -> NDArray[np.float64]:
        array = np.asarray(X, dtype=float)
        if array.ndim == 1:
            array = array.reshape(-1, 1)
        if array.ndim != 2:
            raise HMMError("X must be (observations, features)")
        if array.shape[0] < MIN_OBSERVATIONS:
            raise HMMError(f"at least {MIN_OBSERVATIONS} observations are required")
        if not np.all(np.isfinite(array)):
            raise HMMError("X must be finite")
        if np.any(np.std(array, axis=0) == 0.0):
            raise HMMError("a constant feature carries no regime information")
        return array

    def _emissions(self, X: NDArray[np.float64]) -> NDArray[np.float64]:
        features = X.shape[1]
        log_norm = -0.5 * (features * np.log(2.0 * np.pi) + np.log(self.variances).sum(axis=1))
        difference = X[:, None, :] - self.means[None, :, :]
        quadratic = np.sum(difference**2 / self.variances[None, :, :], axis=2)
        return log_norm[None, :] - 0.5 * quadratic

    def _forward_backward(
        self, emissions: NDArray[np.float64]
    ) -> tuple[NDArray[np.float64], NDArray[np.float64], float]:
        count = emissions.shape[0]
        log_transition = np.log(self.transition)
        alpha = np.empty((count, self.n_states))
        alpha[0] = np.log(self.initial) + emissions[0]
        for step in range(1, count):
            alpha[step] = emissions[step] + _logsumexp(alpha[step - 1][:, None] + log_transition, axis=0)
        log_likelihood = float(_logsumexp(alpha[-1], axis=0))
        beta = np.zeros((count, self.n_states))
        for step in range(count - 2, -1, -1):
            beta[step] = _logsumexp(log_transition + (emissions[step + 1] + beta[step + 1])[None, :], axis=1)
        return alpha, beta, log_likelihood

    def fit(self, X: ArrayLike) -> GaussianHMM:
        data = self._matrix(X)
        count, features = data.shape
        rng = np.random.default_rng(self.seed)
        quantiles = np.linspace(0.15, 0.85, self.n_states)
        self.means = np.column_stack(
            [np.quantile(data[:, index], quantiles) for index in range(features)]
        ).reshape(self.n_states, features)
        variance = np.var(data, axis=0, ddof=1)
        self.variances = np.tile(np.maximum(variance * 1.5, 1e-12), (self.n_states, 1))
        self.transition = np.full((self.n_states, self.n_states), (1.0 - 0.9) / (self.n_states - 1))
        np.fill_diagonal(self.transition, 0.9)
        self.initial = np.full(self.n_states, 1.0 / self.n_states)
        self.history = []
        self.log_likelihood = float("-inf")
        for _ in range(self.iterations):
            emissions = self._emissions(data)
            alpha, beta, log_likelihood = self._forward_backward(emissions)
            self.history.append(log_likelihood)
            gamma = np.exp(alpha + beta - log_likelihood)
            gamma = np.clip(gamma, 1e-300, None)
            gamma /= gamma.sum(axis=1, keepdims=True)
            log_transition = np.log(self.transition)
            xi_total = np.zeros((self.n_states, self.n_states))
            for step in range(count - 1):
                term = (
                    alpha[step][:, None]
                    + log_transition
                    + (emissions[step + 1] + beta[step + 1])[None, :]
                    - log_likelihood
                )
                xi_total += np.exp(term)
            weights = gamma.sum(axis=0)
            self.initial = gamma[0] / gamma[0].sum()
            self.transition = xi_total / np.clip(xi_total.sum(axis=1, keepdims=True), 1e-300, None)
            self.means = (gamma.T @ data) / np.clip(weights[:, None], 1e-300, None)
            difference = data[:, None, :] - self.means[None, :, :]
            weighted = np.einsum("tk,tkf->kf", gamma, difference**2)
            self.variances = np.clip(weighted / np.clip(weights[:, None], 1e-300, None), 1e-12, None)
            improvement = log_likelihood - self.log_likelihood
            self.log_likelihood = log_likelihood
            if self.history and 0.0 <= improvement < self.tolerance:
                break
        if not np.all(np.isfinite(self.transition)) or not np.all(np.isfinite(self.means)):
            raise HMMError("the fit diverged; try a different seed or fewer states")
        _ = rng
        return self

    def filtered(self, X: ArrayLike) -> NDArray[np.float64]:
        """P(state at t | observations up to t), the only form usable in a live decision."""
        if self.transition.size == 0:
            raise HMMError("fit the model before asking for states")
        data = self._matrix(X)
        emissions = self._emissions(data)
        alpha, _, _log_likelihood = self._forward_backward(emissions)
        # Each row is normalised by the likelihood *up to that step*; dividing by the total
        # likelihood would mix in observations the filter has not seen yet.
        normaliser = _logsumexp(alpha, axis=1)
        posterior = np.exp(alpha - normaliser[:, None])
        return posterior / posterior.sum(axis=1, keepdims=True)

    def viterbi(self, X: ArrayLike) -> NDArray[np.int64]:
        """The single most likely state path, for explaining a past regime, never for sizing."""
        if self.transition.size == 0:
            raise HMMError("fit the model before asking for states")
        data = self._matrix(X)
        emissions = self._emissions(data)
        count = data.shape[0]
        log_transition = np.log(self.transition)
        score = np.empty((count, self.n_states))
        back = np.zeros((count, self.n_states), dtype=np.int64)
        score[0] = np.log(self.initial) + emissions[0]
        for step in range(1, count):
            candidates = score[step - 1][:, None] + log_transition
            back[step] = np.argmax(candidates, axis=0)
            score[step] = emissions[step] + np.max(candidates, axis=0)
        path = np.zeros(count, dtype=np.int64)
        path[-1] = int(np.argmax(score[-1]))
        for step in range(count - 2, -1, -1):
            path[step] = back[step + 1][path[step + 1]]
        return path

    def summary(self) -> dict[str, object]:
        if self.transition.size == 0:
            raise HMMError("fit the model before summarising it")
        return {
            "states": self.n_states,
            "log_likelihood": round(self.log_likelihood, 4),
            "iterations_run": len(self.history),
            "means": np.round(self.means, 8).tolist(),
            "variances": np.round(self.variances, 10).tolist(),
            "transition": np.round(self.transition, 6).tolist(),
            "persistence_bars": np.round(
                1.0 / np.clip(1.0 - np.diag(self.transition), 1e-12, None), 2
            ).tolist(),
            "caveat": "state labels follow the fit, not economics; inspect the means before naming them",
        }
