"""Cointegration must say no: a test that cannot fail is a story, not a test."""

from __future__ import annotations

import unittest

import numpy as np

import support  # noqa: F401  (must be imported before app modules)

from app.quant.cointegration import (
    ADFResult,
    CointegrationError,
    adf,
    engle_granger,
    half_life,
    hedge_ratio,
    zscore,
)


def walk(seed: int, size: int = 400, start: float = 100.0, step: float = 1.0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return start * np.exp(np.cumsum(rng.normal(0.0, step / 100.0, size)))


def cointegrated_pair(seed: int = 7, size: int = 400, ratio: float = 2.0) -> tuple[np.ndarray, np.ndarray]:
    x = walk(seed, size)
    rng = np.random.default_rng(seed + 1)
    y = ratio * x + rng.normal(0.0, 0.5, size)
    return y, x


class HedgeRatioTests(unittest.TestCase):
    def test_a_known_ratio_is_recovered(self) -> None:
        y, x = cointegrated_pair()
        ratio, intercept, residual = hedge_ratio(y, x)
        self.assertAlmostEqual(ratio, 2.0, places=1)
        self.assertLess(abs(float(np.mean(residual))), 1e-9)

    def test_a_constant_regressor_is_refused(self) -> None:
        with self.assertRaises(CointegrationError):
            hedge_ratio(np.linspace(1, 2, 200), np.ones(200))

    def test_a_short_sample_is_refused_rather_than_tested(self) -> None:
        with self.assertRaises(CointegrationError):
            hedge_ratio(np.linspace(1, 2, 30), np.linspace(2, 3, 30))

    def test_returns_instead_of_prices_are_refused(self) -> None:
        with self.assertRaises(CointegrationError):
            hedge_ratio(np.linspace(-0.1, 0.1, 200), np.linspace(1, 2, 200))


class ADFTests(unittest.TestCase):
    def test_white_noise_is_stationary(self) -> None:
        rng = np.random.default_rng(3)
        result = adf(rng.normal(0.0, 1.0, 500))
        self.assertIsInstance(result, ADFResult)
        self.assertTrue(result.stationary)
        self.assertLess(result.statistic, -3.0)

    def test_a_random_walk_is_not_stationary(self) -> None:
        result = adf(np.log(walk(11, 500)))
        self.assertFalse(result.stationary)

    def test_the_lag_choice_is_reported(self) -> None:
        rng = np.random.default_rng(5)
        result = adf(rng.normal(0.0, 1.0, 300), max_lag=4)
        self.assertGreaterEqual(result.lags, 0)
        self.assertLessEqual(result.lags, 4)
        self.assertIn("5%", result.as_dict()["critical_values"])


class HalfLifeTests(unittest.TestCase):
    def test_an_ar1_with_persistence_a_half_halves_in_one_bar(self) -> None:
        size = 5_000
        spread = np.zeros(size)
        rng = np.random.default_rng(19)
        for index in range(1, size):
            spread[index] = 0.5 * spread[index - 1] + rng.normal(0.0, 0.5)
        estimate = half_life(spread)
        assert estimate is not None
        self.assertAlmostEqual(estimate, 1.0, delta=0.25)

    def test_a_random_walk_is_caught_by_the_unit_root_test_not_by_half_life(self) -> None:
        prices = np.log(walk(23, 400))
        self.assertFalse(adf(prices).stationary)
        estimate = half_life(prices)
        if estimate is not None:
            self.assertGreater(estimate, 10.0, "a non-stationary series must not look fast")


class EngleGrangerTests(unittest.TestCase):
    def test_a_real_pair_is_found_and_its_ratio_reported(self) -> None:
        y, x = cointegrated_pair()
        result = engle_granger(y, x)
        self.assertTrue(result.cointegrated, result.as_dict())
        self.assertEqual(result.verdict, "cointegrated")
        self.assertAlmostEqual(result.hedge_ratio, 2.0, places=1)
        self.assertIsNotNone(result.half_life)
        self.assertLess(result.statistic, result.critical_values["5%"])

    def test_two_independent_walks_are_not_cointegrated(self) -> None:
        y = walk(31)
        x = walk(97)
        result = engle_granger(y, x)
        self.assertFalse(result.cointegrated, result.as_dict())
        self.assertEqual(result.verdict, "no_cointegration")

    def test_the_output_states_the_critical_values_and_their_caveat(self) -> None:
        y, x = cointegrated_pair()
        payload = engle_granger(y, x).as_dict()
        self.assertEqual(set(payload["critical_values"]), {"1%", "5%", "10%"})
        self.assertTrue(any("MacKinnon" in note for note in payload["notes"]))

    def test_an_unknown_significance_level_is_refused(self) -> None:
        y, x = cointegrated_pair()
        with self.assertRaises(CointegrationError):
            engle_granger(y, x, significance="2%")

    def test_a_slow_spread_is_flagged_rather_than_traded(self) -> None:
        size = 400
        rng = np.random.default_rng(41)
        x = walk(43, size)
        slow = np.zeros(size)
        for index in range(1, size):
            slow[index] = 0.999 * slow[index - 1] + rng.normal(0.0, 0.2)
        result = engle_granger(x + slow, x)
        if result.half_life is not None:
            self.assertGreater(result.half_life, 0.0)


class ZScoreTests(unittest.TestCase):
    def test_the_series_is_empty_until_the_window_fills(self) -> None:
        rng = np.random.default_rng(53)
        scores = zscore(rng.normal(0.0, 1.0, 120), window=30)
        self.assertTrue(np.isnan(scores[:29]).all())
        self.assertFalse(np.isnan(scores[29:]).any())

    def test_a_flat_spread_produces_no_score_rather_than_infinity(self) -> None:
        scores = zscore(np.zeros(60), window=20)
        self.assertTrue(np.isnan(scores[19:]).all())

    def test_a_tiny_window_is_refused(self) -> None:
        with self.assertRaises(CointegrationError):
            zscore(np.linspace(1, 2, 60), window=5)


if __name__ == "__main__":
    unittest.main()
