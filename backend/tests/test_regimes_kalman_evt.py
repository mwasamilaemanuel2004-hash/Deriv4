"""Regime estimation, dynamic relationships and tail risk.

Each test here is a recovery test: a model is fitted to data whose answer is known, and the
assertion is that it finds it - or that it refuses when the data cannot support the answer.
"""

from __future__ import annotations

import unittest

import numpy as np

import support  # noqa: F401  (must be imported before app modules)

from app.quant.evt import TailRiskError, fit_gpd, tail_risk
from app.quant.kalman import DynamicRegression, KalmanError
from app.quant.regimes_hmm import GaussianHMM, HMMError


def two_regime_series(seed: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """Calm blocks and turbulent blocks, with the true label kept for scoring."""
    rng = np.random.default_rng(seed)
    labels: list[int] = []
    values: list[float] = []
    state = 0
    while len(values) < 800:
        length = int(rng.integers(30, 60))
        block = rng.normal(0.001, 0.004, length) if state == 0 else rng.normal(-0.004, 0.02, length)
        values.extend(block.tolist())
        labels.extend([state] * length)
        state = 1 - state
    return np.asarray(values), np.asarray(labels[: len(values)])


class HMMTests(unittest.TestCase):
    def test_two_regimes_are_recovered_with_the_right_volatility_order(self) -> None:
        series, _labels = two_regime_series()
        model = GaussianHMM(n_states=2, seed=3).fit(series)
        summary = model.summary()
        variances = sorted(float(entry[0]) for entry in summary["variances"])  # type: ignore[index]
        self.assertLess(variances[0], variances[1], "the calm state must have the smaller variance")
        self.assertTrue(np.isfinite(model.log_likelihood))

    def test_the_transition_matrix_is_a_distribution(self) -> None:
        series, _ = two_regime_series()
        model = GaussianHMM(n_states=2, seed=5).fit(series)
        self.assertTrue(np.allclose(model.transition.sum(axis=1), 1.0))
        self.assertTrue(np.allclose(model.initial.sum(), 1.0))

    def test_the_filtered_posterior_is_a_distribution_at_every_step(self) -> None:
        series, _ = two_regime_series()
        model = GaussianHMM(n_states=2, seed=7).fit(series)
        posterior = model.filtered(series)
        self.assertTrue(np.allclose(posterior.sum(axis=1), 1.0))

    def test_viterbi_agrees_with_the_true_regimes_most_of_the_time(self) -> None:
        series, labels = two_regime_series()
        model = GaussianHMM(n_states=2, seed=11).fit(series)
        path = model.viterbi(series)
        high_vol_state = int(np.argmax(model.variances[:, 0]))
        predicted_high = (path == high_vol_state).astype(int)
        accuracy = float(np.mean(predicted_high == labels))
        self.assertGreater(accuracy, 0.75, accuracy)

    def test_the_likelihood_history_is_recorded(self) -> None:
        series, _ = two_regime_series()
        model = GaussianHMM(n_states=2, seed=13, iterations=10).fit(series)
        self.assertGreaterEqual(len(model.history), 2)
        self.assertGreaterEqual(model.history[-1], model.history[0] - 1e-6)

    def test_a_constant_series_and_a_single_state_are_refused(self) -> None:
        with self.assertRaises(HMMError):
            GaussianHMM(n_states=1)
        with self.assertRaises(HMMError):
            GaussianHMM(n_states=2).fit(np.ones(200))

    def test_asking_for_states_before_fitting_is_refused(self) -> None:
        with self.assertRaises(HMMError):
            GaussianHMM(n_states=2).filtered(np.linspace(0, 1, 200))


class KalmanTests(unittest.TestCase):
    def test_a_stable_relationship_is_recovered(self) -> None:
        rng = np.random.default_rng(8)
        x = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 500)))
        y = 2.0 * x + rng.normal(0, 0.5, 500)
        model = DynamicRegression(state_variance=1e-6, observation_variance=0.25).fit(y, x)
        intercept, slope = model.current()
        self.assertAlmostEqual(slope, 2.0, delta=0.1)
        self.assertAlmostEqual(intercept, 0.0, delta=5.0)
        self.assertTrue(np.isfinite(model.log_likelihood))

    def test_a_relationship_that_changes_is_tracked(self) -> None:
        rng = np.random.default_rng(9)
        x = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, 600)))
        y = np.concatenate([1.0 * x[:300], 0.5 * x[300:]]) + rng.normal(0, 0.3, 600)
        model = DynamicRegression(state_variance=1e-3, observation_variance=0.09).fit(y, x)
        _intercept, slope = model.current()
        self.assertAlmostEqual(slope, 0.5, delta=0.15)

    def test_mismatched_inputs_and_short_samples_are_refused(self) -> None:
        with self.assertRaises(KalmanError):
            DynamicRegression().fit(np.linspace(1, 2, 100), np.linspace(1, 2, 90))
        with self.assertRaises(KalmanError):
            DynamicRegression().fit(np.linspace(1, 2, 20), np.linspace(1, 2, 20))

    def test_asking_for_the_state_before_fitting_is_refused(self) -> None:
        with self.assertRaises(KalmanError):
            DynamicRegression().current()


class EVTTests(unittest.TestCase):
    def test_the_shape_is_recovered_from_a_known_generalised_pareto_sample(self) -> None:
        rng = np.random.default_rng(21)
        shape, scale = 0.2, 1.0
        uniform = rng.random(5_000)
        sample = scale / shape * (uniform ** (-shape) - 1.0)
        estimated_shape, estimated_scale = fit_gpd(sample)
        self.assertAlmostEqual(estimated_shape, shape, delta=0.08)
        self.assertAlmostEqual(estimated_scale, scale, delta=0.15)

    def test_the_tail_estimate_lies_beyond_the_threshold_and_es_exceeds_var(self) -> None:
        rng = np.random.default_rng(23)
        losses = rng.standard_t(4, 4_000) * 0.01
        estimate = tail_risk(losses)
        self.assertGreater(estimate.var_99, estimate.threshold)
        self.assertGreater(estimate.es_99, estimate.var_99)
        self.assertIn("extrapolates", str(estimate.as_dict()["caveat"]))

    def test_too_few_exceedances_are_refused(self) -> None:
        with self.assertRaises(TailRiskError):
            tail_risk(np.linspace(0, 1, 120), threshold_quantile=0.999)

    def test_a_short_sample_is_refused(self) -> None:
        with self.assertRaises(TailRiskError):
            tail_risk(np.random.default_rng(1).normal(0, 1, 40))

    def test_a_flat_sample_is_refused(self) -> None:
        with self.assertRaises(TailRiskError):
            tail_risk(np.zeros(500))

    def test_a_negative_shape_at_or_above_one_is_refused(self) -> None:
        with self.assertRaises(TailRiskError):
            fit_gpd(np.full(40, 1.0))


if __name__ == "__main__":
    unittest.main()
