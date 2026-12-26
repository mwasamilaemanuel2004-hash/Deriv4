import unittest

import numpy as np

from app.quant.regimes import (
    RegimeError,
    current_regime,
    gaussian_hmm_fit,
    kalman_local_level,
)


def two_regime_series(size: int = 600, seed: int = 11):
    generator = np.random.default_rng(seed)
    regimes = np.zeros(size, dtype=int)
    values = np.empty(size)
    state = 0
    for index in range(size):
        if generator.random() < 0.02:
            state = 1 - state
        regimes[index] = state
        values[index] = generator.normal(0.02 if state == 0 else -0.02, 0.005 if state == 0 else 0.03)
    return values, regimes


class KalmanTests(unittest.TestCase):
    def test_level_tracks_a_constant_signal(self) -> None:
        observations = np.full(200, 42.0) + np.random.default_rng(1).normal(0.0, 0.1, 200)
        fit = kalman_local_level(observations)
        self.assertLess(abs(fit.levels[-1] - 42.0), 0.1)
        self.assertGreater(fit.log_likelihood, 0.0)

    def test_noise_is_separated_from_a_step_change(self) -> None:
        generator = np.random.default_rng(2)
        observations = np.concatenate([generator.normal(10.0, 0.5, 150), generator.normal(20.0, 0.5, 150)])
        fit = kalman_local_level(observations)
        self.assertLess(fit.levels[100], 12.0)
        self.assertGreater(fit.levels[-1], 18.0)

    def test_process_variance_exceeds_observation_variance_at_a_step(self) -> None:
        generator = np.random.default_rng(3)
        observations = np.concatenate([generator.normal(0.0, 0.2, 200), generator.normal(5.0, 0.2, 200)])
        fit = kalman_local_level(observations)
        self.assertGreater(fit.process_variance, fit.observation_variance)

    def test_flat_series_is_refused(self) -> None:
        with self.assertRaises(RegimeError):
            kalman_local_level(np.zeros(100))

    def test_short_series_is_refused(self) -> None:
        with self.assertRaises(RegimeError):
            kalman_local_level([1.0, 2.0, 3.0])


class HiddenMarkovTests(unittest.TestCase):
    def test_two_simulated_regimes_are_recovered(self) -> None:
        values, truth = two_regime_series()
        fit = gaussian_hmm_fit(values, states=2)
        self.assertTrue(fit.converged)
        self.assertEqual(len(fit.means), 2)
        # States are ordered by mean, so state 0 is the low-mean regime. In this
        # simulation the low-mean regime is also the high-variance one.
        self.assertLess(fit.means[0], fit.means[1])
        self.assertGreater(abs(fit.means[1] - fit.means[0]), 0.03)
        self.assertGreater(max(fit.variances) / min(fit.variances), 5.0)

        mapped = np.where(truth == 0, 1, 0)
        accuracy = float(np.mean(np.array(fit.states) == mapped))
        self.assertGreater(accuracy, 0.75)

    def test_transition_matrix_rows_sum_to_one(self) -> None:
        values, _ = two_regime_series()
        fit = gaussian_hmm_fit(values, states=2)
        for row in fit.transition:
            self.assertAlmostEqual(sum(row), 1.0, places=9)

    def test_posteriors_are_probabilities(self) -> None:
        values, _ = two_regime_series()
        fit = gaussian_hmm_fit(values, states=2)
        for row in fit.posteriors:
            self.assertAlmostEqual(sum(row), 1.0, places=9)

    def test_current_regime_reports_the_last_state(self) -> None:
        values, _ = two_regime_series()
        fit = gaussian_hmm_fit(values, states=2)
        self.assertEqual(current_regime(fit), fit.states[-1])

    def test_three_states_are_supported(self) -> None:
        generator = np.random.default_rng(5)
        values = np.concatenate(
            [
                generator.normal(-1.0, 0.2, 200),
                generator.normal(0.0, 0.2, 200),
                generator.normal(1.0, 0.2, 200),
            ]
        )
        fit = gaussian_hmm_fit(values, states=3)
        self.assertEqual(len(fit.means), 3)
        self.assertLess(fit.means[0], fit.means[1])
        self.assertLess(fit.means[1], fit.means[2])

    def test_state_count_bounds_are_enforced(self) -> None:
        values, _ = two_regime_series()
        with self.assertRaises(RegimeError):
            gaussian_hmm_fit(values, states=1)
        with self.assertRaises(RegimeError):
            gaussian_hmm_fit(values, states=6)

    def test_too_short_a_series_is_refused(self) -> None:
        with self.assertRaises(RegimeError):
            gaussian_hmm_fit(np.random.default_rng(0).normal(0, 1, 20), states=3)


if __name__ == "__main__":
    unittest.main()
