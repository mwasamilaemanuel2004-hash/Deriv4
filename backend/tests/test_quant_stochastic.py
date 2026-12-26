import unittest

import numpy as np

from app.quant.stochastic import (
    PricingError,
    binomial_price,
    black_scholes,
    gbm_paths,
    implied_volatility,
    jump_diffusion_paths,
    monte_carlo_european,
    ou_paths,
    pde_price,
)

SPOT = 100.0
STRIKE = 100.0
RATE = 0.05
SIGMA = 0.2
MATURITY = 1.0


class BlackScholesTests(unittest.TestCase):
    """Published values for S=K=100, r=5%, sigma=20%, T=1."""

    def setUp(self) -> None:
        self.call = black_scholes(SPOT, STRIKE, RATE, SIGMA, MATURITY, "call")
        self.put = black_scholes(SPOT, STRIKE, RATE, SIGMA, MATURITY, "put")

    def test_call_price_matches_the_reference_value(self) -> None:
        self.assertAlmostEqual(self.call.price, 10.4506, places=4)

    def test_put_price_matches_the_reference_value(self) -> None:
        self.assertAlmostEqual(self.put.price, 5.5735, places=4)

    def test_greeks_match_the_reference_values(self) -> None:
        self.assertAlmostEqual(self.call.delta, 0.6368, places=4)
        self.assertAlmostEqual(self.call.gamma, 0.018762, places=6)
        self.assertAlmostEqual(self.call.vega, 37.524, places=3)
        self.assertAlmostEqual(self.call.theta, -6.414, places=3)
        self.assertAlmostEqual(self.call.rho, 53.2325, places=3)

    def test_put_call_parity_holds_to_machine_precision(self) -> None:
        parity = self.call.price - self.put.price
        expected = SPOT - STRIKE * np.exp(-RATE * MATURITY)
        self.assertAlmostEqual(parity, expected, places=10)

    def test_delta_bounds_and_signs(self) -> None:
        self.assertGreater(self.call.delta, 0.0)
        self.assertLess(self.call.delta, 1.0)
        self.assertLess(self.put.delta, 0.0)
        self.assertGreater(self.put.delta, -1.0)
        self.assertGreater(self.call.gamma, 0.0)

    def test_higher_order_greeks_have_the_expected_sign(self) -> None:
        self.assertLess(self.call.vanna, 0.0)
        self.assertGreater(self.call.volga, 0.0)
        self.assertLess(self.call.charm, 0.0)

    def test_invalid_inputs_are_refused(self) -> None:
        with self.assertRaises(PricingError):
            black_scholes(SPOT, STRIKE, RATE, 0.0, MATURITY)
        with self.assertRaises(PricingError):
            black_scholes(SPOT, STRIKE, RATE, SIGMA, 0.0)
        with self.assertRaises(PricingError):
            black_scholes(SPOT, STRIKE, RATE, SIGMA, MATURITY, "straddle")


class ImpliedVolatilityTests(unittest.TestCase):
    def test_round_trip_recovers_the_input_volatility(self) -> None:
        for sigma in (0.08, 0.2, 0.65):
            price = black_scholes(SPOT, STRIKE, RATE, sigma, MATURITY, "call").price
            self.assertAlmostEqual(implied_volatility(price, SPOT, STRIKE, RATE, MATURITY), sigma, places=6)

    def test_put_round_trip_also_works(self) -> None:
        price = black_scholes(SPOT, 90.0, RATE, 0.35, 0.5, "put").price
        self.assertAlmostEqual(implied_volatility(price, SPOT, 90.0, RATE, 0.5, "put"), 0.35, places=6)

    def test_impossible_price_is_refused(self) -> None:
        with self.assertRaises(PricingError):
            implied_volatility(500.0, SPOT, STRIKE, RATE, MATURITY)


class NumericalConvergenceTests(unittest.TestCase):
    def test_binomial_tree_converges_to_black_scholes(self) -> None:
        closed_form = black_scholes(SPOT, STRIKE, RATE, SIGMA, MATURITY).price
        coarse = binomial_price(SPOT, STRIKE, RATE, SIGMA, MATURITY, steps=50)
        fine = binomial_price(SPOT, STRIKE, RATE, SIGMA, MATURITY, steps=2000)
        self.assertLess(abs(fine - closed_form), abs(coarse - closed_form) + 1e-9)
        self.assertLess(abs(fine - closed_form), 0.02)

    def test_finite_difference_converges_to_black_scholes(self) -> None:
        closed_form = black_scholes(SPOT, STRIKE, RATE, SIGMA, MATURITY).price
        coarse = pde_price(SPOT, STRIKE, RATE, SIGMA, MATURITY, space_steps=40, time_steps=40)
        fine = pde_price(SPOT, STRIKE, RATE, SIGMA, MATURITY, space_steps=400, time_steps=400)
        self.assertLess(abs(fine - closed_form), abs(coarse - closed_form) + 1e-9)
        self.assertLess(abs(fine - closed_form), 0.02)

    def test_finite_difference_handles_a_put(self) -> None:
        closed_form = black_scholes(SPOT, 110.0, RATE, SIGMA, MATURITY, "put").price
        solved = pde_price(SPOT, 110.0, RATE, SIGMA, MATURITY, "put", space_steps=300, time_steps=300)
        self.assertAlmostEqual(solved, closed_form, delta=0.02)

    def test_monte_carlo_agrees_within_its_own_interval(self) -> None:
        closed_form = black_scholes(SPOT, STRIKE, RATE, SIGMA, MATURITY).price
        result = monte_carlo_european(SPOT, STRIKE, RATE, SIGMA, MATURITY, paths=40000, seed=17)
        low, high = result.confidence_interval
        self.assertLess(low, closed_form)
        self.assertGreater(high, closed_form)
        self.assertGreater(result.standard_error, 0.0)


class ProcessTests(unittest.TestCase):
    def test_gbm_terminal_distribution_matches_its_moments(self) -> None:
        paths = gbm_paths(100.0, 0.1, 0.25, 1.0, steps=252, paths=40000, seed=4)
        terminal = paths[:, -1]
        expected_mean = 100.0 * np.exp(0.1)
        self.assertLess(abs(terminal.mean() - expected_mean) / expected_mean, 0.01)
        # log terminal price is normal with sd sigma*sqrt(T)
        log_change = np.log(terminal / 100.0)
        self.assertLess(abs(log_change.std(ddof=1) - 0.25), 0.01)

    def test_gbm_paths_start_at_the_spot(self) -> None:
        paths = gbm_paths(250.0, 0.0, 0.3, 1.0, steps=10, paths=5, seed=1)
        self.assertTrue(np.allclose(paths[:, 0], 250.0))
        self.assertEqual(paths.shape, (5, 11))

    def test_ou_paths_revert_to_the_mean(self) -> None:
        paths = ou_paths(
            mean=50.0, speed=5.0, sigma=2.0, start=80.0, maturity=5.0, steps=500, paths=4000, seed=9
        )
        self.assertLess(abs(paths[:, -1].mean() - 50.0), 0.3)
        self.assertLess(paths[:, -1].std(), 2.0)

    def test_ou_stationary_variance_matches_the_theory(self) -> None:
        speed, sigma = 2.0, 1.5
        paths = ou_paths(
            mean=0.0, speed=speed, sigma=sigma, start=0.0, maturity=20.0, steps=2000, paths=20000, seed=2
        )
        theoretical = np.sqrt(sigma**2 / (2.0 * speed))
        self.assertLess(abs(paths[:, -1].std() - theoretical) / theoretical, 0.05)

    def test_jump_diffusion_produces_fatter_tails_than_gbm(self) -> None:
        diffusion = gbm_paths(100.0, 0.0, 0.2, 1.0, steps=252, paths=20000, seed=6)[:, -1]
        jumps = jump_diffusion_paths(
            100.0,
            0.0,
            0.2,
            1.0,
            intensity=5.0,
            jump_mean=-0.05,
            jump_std=0.1,
            steps=252,
            paths=20000,
            seed=6,
        )[:, -1]
        self.assertGreater(np.std(np.log(jumps / 100.0)), np.std(np.log(diffusion / 100.0)))


if __name__ == "__main__":
    unittest.main()
