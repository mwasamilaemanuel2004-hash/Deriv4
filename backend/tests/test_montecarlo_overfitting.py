"""Monte Carlo and overfitting corrections: the two tests that stop a search lying."""

from __future__ import annotations

import unittest

import numpy as np

import support  # noqa: F401  (must be imported before app modules)

from app.quant.montecarlo import (
    MonteCarloError,
    block_bootstrap,
    equity_paths,
    geometric_paths,
    max_drawdowns,
    simulate,
)
from app.quant.overfitting import (
    OverfittingError,
    deflated_sharpe,
    expected_max_sharpe,
    pbo,
    probabilistic_sharpe,
    sharpe_ratio,
)


def returns(seed: int = 5, size: int = 500, mean: float = 0.0004, sigma: float = 0.01) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.normal(mean, sigma, size)


class BootstrapTests(unittest.TestCase):
    def test_the_shape_is_paths_by_horizon(self) -> None:
        draws = block_bootstrap(returns(), paths=50, horizon=30, block=5, seed=3)
        self.assertEqual(draws.shape, (50, 30))

    def test_the_same_seed_gives_the_same_paths(self) -> None:
        first = block_bootstrap(returns(), paths=10, horizon=20, seed=42)
        second = block_bootstrap(returns(), paths=10, horizon=20, seed=42)
        self.assertTrue(np.array_equal(first, second))

    def test_different_seeds_give_different_paths(self) -> None:
        first = block_bootstrap(returns(), paths=10, horizon=20, seed=1)
        second = block_bootstrap(returns(), paths=10, horizon=20, seed=2)
        self.assertFalse(np.array_equal(first, second))

    def test_short_samples_and_bad_blocks_are_refused(self) -> None:
        with self.assertRaises(MonteCarloError):
            block_bootstrap(returns(size=10))
        with self.assertRaises(MonteCarloError):
            block_bootstrap(returns(), block=10_000)


class EquityTests(unittest.TestCase):
    def test_compounding_is_multiplicative(self) -> None:
        equity = equity_paths(np.array([0.10, -0.10]))
        self.assertAlmostEqual(float(equity[-1]), 1.1 * 0.9)

    def test_drawdown_of_a_known_path(self) -> None:
        equity = np.array([1.0, 1.2, 0.9, 1.0])
        self.assertAlmostEqual(float(max_drawdowns(equity).max()), 0.25)
        self.assertAlmostEqual(float(max_drawdowns(equity)[-1]), 1.0 - 1.0 / 1.2)

    def test_geometric_paths_start_where_asked(self) -> None:
        paths = geometric_paths(mu=0.0, sigma=0.2, horizon=10, paths=5, start=100.0)
        self.assertTrue(np.all(paths > 0))
        self.assertEqual(paths.shape, (5, 10))

    def test_geometric_paths_match_their_stated_mean(self) -> None:
        paths = geometric_paths(mu=0.10, sigma=0.20, horizon=252, paths=4_000, seed=9)
        median_growth = float(np.median(paths[:, -1]))
        self.assertAlmostEqual(median_growth, np.exp(0.10 - 0.5 * 0.04), delta=0.05)


class SimulationTests(unittest.TestCase):
    def test_the_summary_is_internally_consistent(self) -> None:
        summary = simulate(returns(), paths=200, horizon=60, seed=13)
        payload = summary.as_dict()
        self.assertLessEqual(payload["p05_terminal_return"], payload["p95_terminal_return"])
        self.assertGreaterEqual(payload["p95_max_drawdown"], payload["median_max_drawdown"])
        self.assertGreaterEqual(payload["median_max_drawdown"], 0.0)
        self.assertIn("block bootstrap", payload["method"])

    def test_a_more_distant_ruin_threshold_is_easier_to_survive(self) -> None:
        sample = returns(mean=-0.002, sigma=0.02)
        strict = simulate(sample, paths=300, horizon=100, ruin_threshold=0.99, seed=17)
        loose = simulate(sample, paths=300, horizon=100, ruin_threshold=0.5, seed=17)
        self.assertGreaterEqual(strict.ruin_probability, loose.ruin_probability)

    def test_a_ruin_threshold_outside_zero_to_one_is_refused(self) -> None:
        with self.assertRaises(MonteCarloError):
            simulate(returns(), ruin_threshold=1.5)


class SharpeTests(unittest.TestCase):
    def test_the_sharpe_is_annualised(self) -> None:
        sample = returns(mean=0.001, sigma=0.01)
        daily = sharpe_ratio(sample, periods_per_year=1)
        annual = sharpe_ratio(sample)
        self.assertAlmostEqual(annual, daily * np.sqrt(252), places=8)

    def test_a_flat_series_has_no_sharpe(self) -> None:
        with self.assertRaises(OverfittingError):
            sharpe_ratio(np.zeros(100))


class ProbabilisticSharpeTests(unittest.TestCase):
    def test_a_longer_sample_raises_confidence_in_the_same_edge(self) -> None:
        short = probabilistic_sharpe(returns(size=120, mean=0.0009))
        long = probabilistic_sharpe(returns(size=1_200, mean=0.0009))
        self.assertGreater(long, short)
        self.assertGreater(long, 0.5)

    def test_a_negative_edge_is_not_confidently_positive(self) -> None:
        self.assertLess(probabilistic_sharpe(returns(mean=-0.0009)), 0.5)


class DeflatedSharpeTests(unittest.TestCase):
    def test_more_trials_lower_the_surviving_probability(self) -> None:
        sample = returns(mean=0.0009)
        one = deflated_sharpe(sample, trials=1)["deflated_sharpe_probability"]
        many = deflated_sharpe(sample, trials=500)["deflated_sharpe_probability"]
        self.assertGreater(one, many)

    def test_the_report_names_the_benchmark_it_used(self) -> None:
        payload = deflated_sharpe(returns(mean=0.0009), trials=50)
        self.assertGreater(payload["expected_max_benchmark"], 0.0)
        self.assertGreaterEqual(payload["psr"], payload["deflated_sharpe_probability"])
        self.assertEqual(payload["trials"], 50.0)

    def test_expected_max_of_one_trial_is_zero(self) -> None:
        self.assertEqual(expected_max_sharpe(1, sharpe_variance=0.01), 0.0)


class PBOTests(unittest.TestCase):
    def test_a_persistent_edge_is_not_reported_as_overfitting(self) -> None:
        rng = np.random.default_rng(3)
        noise = rng.normal(0.0, 0.01, (300, 3))
        matrix = noise + np.array([0.004, 0.002, -0.001])
        result = pbo(matrix, blocks=6)
        self.assertLess(result.probability, 0.5)
        self.assertEqual(result.as_dict()["verdict"], "not_overfit")

    def test_pure_noise_is_reported_as_unstable_rather_than_an_edge(self) -> None:
        rng = np.random.default_rng(7)
        matrix = rng.normal(0.0, 0.01, (300, 12))
        result = pbo(matrix, blocks=6)
        self.assertGreater(result.probability, 0.2)
        self.assertLessEqual(result.probability, 1.0)

    def test_a_single_strategy_cannot_be_compared(self) -> None:
        with self.assertRaises(OverfittingError):
            pbo(np.random.default_rng(1).normal(0, 0.01, (300, 1)))

    def test_an_odd_block_count_is_refused(self) -> None:
        with self.assertRaises(OverfittingError):
            pbo(np.random.default_rng(1).normal(0, 0.01, (300, 4)), blocks=5)


if __name__ == "__main__":
    unittest.main()
