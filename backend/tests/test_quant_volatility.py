import unittest

import numpy as np

from app.quant.volatility import (
    VolatilityError,
    ewma_volatility,
    forecast_interval,
    garch11_fit,
    garch11_forecast,
    historical_volatility,
    log_returns,
    realized_volatility,
)


def simulate_garch(omega: float, alpha: float, beta: float, size: int, seed: int = 3):
    generator = np.random.default_rng(seed)
    variance = np.empty(size)
    returns = np.empty(size)
    variance[0] = omega / (1.0 - alpha - beta)
    returns[0] = np.sqrt(variance[0]) * generator.standard_normal()
    for index in range(1, size):
        variance[index] = omega + alpha * returns[index - 1] ** 2 + beta * variance[index - 1]
        returns[index] = np.sqrt(variance[index]) * generator.standard_normal()
    return returns


class ReturnTests(unittest.TestCase):
    def test_log_returns_of_a_doubling_are_log_two(self) -> None:
        values = log_returns([100.0, 200.0])
        self.assertAlmostEqual(values[0], np.log(2.0))

    def test_non_positive_prices_are_refused(self) -> None:
        with self.assertRaises(VolatilityError):
            log_returns([100.0, 0.0])

    def test_short_samples_are_refused(self) -> None:
        with self.assertRaises(VolatilityError):
            historical_volatility([0.01] * 10)


class EstimatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.returns = simulate_garch(0.02 / 252, 0.08, 0.90, 4000)

    def test_historical_volatility_matches_the_sample_standard_deviation(self) -> None:
        expected = float(np.std(self.returns, ddof=1) * np.sqrt(252))
        self.assertAlmostEqual(historical_volatility(self.returns), expected)

    def test_realised_volatility_is_close_to_historical_for_zero_mean_data(self) -> None:
        realised = realized_volatility(self.returns)
        historical = historical_volatility(self.returns)
        self.assertLess(abs(realised - historical) / historical, 0.15)

    def test_ewma_with_zero_decay_is_the_last_squared_return(self) -> None:
        series = np.array([0.01] * 40 + [0.05])
        value = ewma_volatility(series, decay=0.0)
        self.assertAlmostEqual(value, 0.05 * np.sqrt(252))

    def test_ewma_reacts_to_a_volatility_burst(self) -> None:
        calm = np.full(200, 0.001)
        burst = np.concatenate([calm, np.full(50, 0.05)])
        self.assertGreater(ewma_volatility(burst), ewma_volatility(calm) * 5)


class GarchTests(unittest.TestCase):
    def test_parameters_are_recovered_from_a_simulated_series(self) -> None:
        omega, alpha, beta = 0.02 / 252, 0.08, 0.90
        returns = simulate_garch(omega, alpha, beta, 4000, seed=5)
        fit = garch11_fit(returns)
        self.assertTrue(fit.converged)
        self.assertLess(abs(fit.persistence - (alpha + beta)), 0.06)
        self.assertGreater(fit.alpha, 0.0)
        self.assertGreater(fit.beta, 0.0)
        self.assertLess(fit.alpha + fit.beta, 1.0)

    def test_unconditional_volatility_is_near_the_simulated_level(self) -> None:
        omega, alpha, beta = 0.02 / 252, 0.08, 0.90
        returns = simulate_garch(omega, alpha, beta, 4000, seed=5)
        expected = float(np.sqrt(omega / (1.0 - alpha - beta)) * np.sqrt(252))
        fit = garch11_fit(returns)
        self.assertLess(abs(fit.unconditional_volatility - expected) / expected, 0.15)

    def test_fit_reports_an_ewma_baseline_to_beat(self) -> None:
        fit = garch11_fit(simulate_garch(0.02 / 252, 0.08, 0.90, 2000))
        self.assertGreater(fit.ewma_volatility, 0.0)
        self.assertGreater(fit.forecast_volatility, 0.0)

    def test_forecast_decays_towards_the_unconditional_level(self) -> None:
        fit = garch11_fit(simulate_garch(0.02 / 252, 0.08, 0.90, 2000))
        forecast = garch11_forecast(fit, 0.0, fit.omega / max(1.0 - fit.persistence, 1e-9), 60)
        self.assertEqual(forecast.shape, (60,))
        self.assertLess(abs(forecast[-1] - fit.unconditional_volatility), 0.02)

    def test_forecast_interval_widens_with_the_horizon(self) -> None:
        fit = garch11_fit(simulate_garch(0.02 / 252, 0.08, 0.90, 2000))
        one_day = forecast_interval(fit, 0.0, 1e-6, 1)
        ten_days = forecast_interval(fit, 0.0, 1e-6, 10)
        self.assertLess(one_day[1], ten_days[1])
        self.assertAlmostEqual(one_day[0], -one_day[1])

    def test_constant_returns_are_refused(self) -> None:
        with self.assertRaises(VolatilityError):
            garch11_fit(np.zeros(100))

    def test_horizon_must_be_positive(self) -> None:
        fit = garch11_fit(simulate_garch(0.02 / 252, 0.08, 0.90, 500))
        with self.assertRaises(VolatilityError):
            garch11_forecast(fit, 0.0, 1e-6, 0)


if __name__ == "__main__":
    unittest.main()
