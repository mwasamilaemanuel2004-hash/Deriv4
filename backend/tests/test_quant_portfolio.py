import unittest

import numpy as np

from app.quant.portfolio import (
    PortfolioError,
    cvar_historical,
    efficient_frontier,
    kelly_fraction,
    max_drawdown,
    max_sharpe_weights,
    min_variance_weights,
    portfolio_volatility,
    risk_parity_weights,
    sharpe_ratio,
    var_historical,
    var_parametric,
)


class RiskMetricTests(unittest.TestCase):
    def test_historical_var_is_the_negative_tail_quantile(self) -> None:
        returns = np.array([-0.10, -0.05, -0.02, 0.0, 0.01, 0.02, 0.03, 0.04, 0.05, 0.06])
        # The 5% quantile of ten observations interpolates between the first two,
        # giving -7.75%. VaR is reported as the positive loss, 7.75%.
        self.assertAlmostEqual(var_historical(returns, 0.95), 0.0775)

    def test_var_is_never_reported_as_a_gain(self) -> None:
        self.assertEqual(var_historical(np.array([0.01, 0.02, 0.03]), 0.95), 0.0)

    def test_cvar_is_at_least_as_large_as_var(self) -> None:
        generator = np.random.default_rng(0)
        returns = generator.standard_normal(5000) * 0.01
        self.assertGreaterEqual(cvar_historical(returns, 0.95), var_historical(returns, 0.95))

    def test_parametric_var_matches_the_normal_quantile(self) -> None:
        # 95% one-sided normal quantile is 1.6449.
        self.assertAlmostEqual(var_parametric(0.0, 0.01, 0.95), 0.016449, places=6)

    def test_max_drawdown_of_a_known_curve(self) -> None:
        equity = [100.0, 120.0, 60.0, 90.0]
        self.assertAlmostEqual(max_drawdown(equity), 0.5)

    def test_monotonic_growth_has_no_drawdown(self) -> None:
        self.assertEqual(max_drawdown([100.0, 101.0, 102.0]), 0.0)

    def test_negative_equity_is_refused(self) -> None:
        with self.assertRaises(PortfolioError):
            max_drawdown([100.0, -1.0])


class KellyTests(unittest.TestCase):
    def test_kelly_matches_the_closed_form_for_a_fair_coin(self) -> None:
        # p=0.55, b=1 -> f* = p - q = 0.10
        self.assertAlmostEqual(kelly_fraction(0.55, 1.0), 0.10)

    def test_negative_edge_means_no_position(self) -> None:
        self.assertEqual(kelly_fraction(0.45, 1.0), 0.0)

    def test_cap_is_enforced(self) -> None:
        self.assertAlmostEqual(kelly_fraction(0.9, 5.0, cap=0.2), 0.2)

    def test_invalid_probability_is_refused(self) -> None:
        with self.assertRaises(PortfolioError):
            kelly_fraction(1.0, 1.0)


class AllocationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.covariance = np.array([[0.04, 0.006], [0.006, 0.09]])
        self.means = np.array([0.08, 0.12])

    def test_min_variance_weights_sum_to_one_and_are_long_only(self) -> None:
        weights = min_variance_weights(self.covariance)
        self.assertAlmostEqual(float(weights.sum()), 1.0, places=9)
        self.assertTrue(np.all(weights >= -1e-12))
        self.assertLess(weights[1], weights[0])

    def test_min_variance_matches_the_analytic_two_asset_solution(self) -> None:
        # w1 = (s2^2 - cov) / (s1^2 + s2^2 - 2 cov)
        expected = (0.09 - 0.006) / (0.04 + 0.09 - 2 * 0.006)
        weights = min_variance_weights(self.covariance)
        self.assertAlmostEqual(float(weights[0]), expected, places=6)

    def test_risk_parity_equals_inverse_volatility_for_uncorrelated_assets(self) -> None:
        covariance = np.array([[0.01, 0.0], [0.0, 0.04]])
        weights = risk_parity_weights(covariance)
        self.assertAlmostEqual(float(weights[0]), 2.0 / 3.0, places=6)
        self.assertAlmostEqual(float(weights[1]), 1.0 / 3.0, places=6)

    def test_risk_parity_equalises_risk_contributions(self) -> None:
        weights = risk_parity_weights(self.covariance)
        contributions = weights * (self.covariance @ weights)
        self.assertAlmostEqual(float(contributions[0]), float(contributions[1]), places=6)

    def test_max_sharpe_beats_naive_equal_weights(self) -> None:
        tangency = max_sharpe_weights(self.means, self.covariance, risk_free=0.02)
        equal = np.array([0.5, 0.5])
        self.assertGreater(
            sharpe_ratio(tangency, self.means, self.covariance, 0.02),
            sharpe_ratio(equal, self.means, self.covariance, 0.02),
        )

    def test_max_sharpe_weights_are_a_valid_portfolio(self) -> None:
        weights = max_sharpe_weights(self.means, self.covariance, risk_free=0.02)
        self.assertAlmostEqual(float(weights.sum()), 1.0, places=9)
        self.assertTrue(np.all(weights >= -1e-12))

    def test_frontier_is_upward_sloping_and_starts_near_min_variance(self) -> None:
        frontier = efficient_frontier(self.means, self.covariance, points=8)
        self.assertGreater(len(frontier), 3)
        returns = [point.target_return for point in frontier]
        self.assertGreaterEqual(returns[-1], returns[0])
        minimum = min_variance_weights(self.covariance)
        self.assertLess(
            abs(frontier[0].volatility - portfolio_volatility(minimum, self.covariance)),
            0.02,
        )

    def test_dimension_mismatch_is_refused(self) -> None:
        with self.assertRaises(PortfolioError):
            portfolio_volatility([1.0], self.covariance)

    def test_singular_covariance_is_refused(self) -> None:
        with self.assertRaises(PortfolioError):
            min_variance_weights(np.array([[0.0, 0.0], [0.0, 0.0]]))


if __name__ == "__main__":
    unittest.main()
