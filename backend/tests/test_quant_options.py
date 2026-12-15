import unittest

import numpy as np

from app.quant.options import (
    Leg,
    OptionStrategyError,
    analyse_strategy,
    iron_condor,
    max_pain,
    payoff_curve,
    put_call_ratio,
    straddle,
    strangle,
    strategy_greeks,
)


class PayoffTests(unittest.TestCase):
    def test_long_call_payoff_is_the_intrinsic_value_minus_premium(self) -> None:
        leg = Leg(100.0, "call", premium=5.0, quantity=1.0)
        curve = payoff_curve((leg,), [80.0, 100.0, 120.0])
        self.assertAlmostEqual(curve[0], -5.0)
        self.assertAlmostEqual(curve[1], -5.0)
        self.assertAlmostEqual(curve[2], 15.0)

    def test_short_put_payoff_is_capped_at_the_premium(self) -> None:
        leg = Leg(100.0, "put", premium=4.0, quantity=-1.0)
        curve = payoff_curve((leg,), [120.0])
        self.assertAlmostEqual(curve[0], 4.0)

    def test_empty_leg_set_is_refused(self) -> None:
        with self.assertRaises(OptionStrategyError):
            payoff_curve((), [100.0])


class StrategyAnalysisTests(unittest.TestCase):
    def test_long_call_profit_is_unbounded_and_loss_is_the_premium(self) -> None:
        analysis = analyse_strategy((Leg(100.0, "call", 5.0, 1.0),))
        self.assertTrue(analysis.profit_unbounded)
        self.assertFalse(analysis.loss_unbounded)
        self.assertIsNone(analysis.max_profit)
        self.assertAlmostEqual(analysis.max_loss, -5.0, places=4)

    def test_short_call_loss_is_unbounded(self) -> None:
        analysis = analyse_strategy((Leg(100.0, "call", 5.0, -1.0),))
        self.assertTrue(analysis.loss_unbounded)
        self.assertAlmostEqual(analysis.max_profit, 5.0, places=4)

    def test_iron_condor_has_both_extremes_bounded(self) -> None:
        legs = iron_condor(
            put_long=80.0,
            put_short=90.0,
            call_short=110.0,
            call_long=120.0,
            premiums=(1.0, 3.0, 3.0, 1.0),
        )
        analysis = analyse_strategy(legs)
        self.assertFalse(analysis.profit_unbounded)
        self.assertFalse(analysis.loss_unbounded)
        self.assertAlmostEqual(analysis.max_profit, 4.0, places=3)
        self.assertAlmostEqual(analysis.max_loss, -6.0, places=3)

    def test_iron_condor_breakevens_are_where_the_curve_crosses_zero(self) -> None:
        legs = iron_condor(
            put_long=80.0,
            put_short=90.0,
            call_short=110.0,
            call_long=120.0,
            premiums=(1.0, 3.0, 3.0, 1.0),
        )
        analysis = analyse_strategy(legs, grid_points=20001)
        self.assertEqual(len(analysis.breakevens), 2)
        self.assertAlmostEqual(analysis.breakevens[0], 86.0, delta=0.02)
        self.assertAlmostEqual(analysis.breakevens[1], 114.0, delta=0.02)

    def test_straddle_breakevens_are_strike_plus_minus_premiums(self) -> None:
        analysis = analyse_strategy(straddle(100.0, 6.0, 5.0), grid_points=20001)
        self.assertTrue(analysis.profit_unbounded)
        self.assertEqual(len(analysis.breakevens), 2)
        self.assertAlmostEqual(analysis.breakevens[0], 89.0, delta=0.02)
        self.assertAlmostEqual(analysis.breakevens[1], 111.0, delta=0.02)

    def test_strangle_requires_ordered_strikes(self) -> None:
        with self.assertRaises(OptionStrategyError):
            strangle(110.0, 100.0, 3.0, 3.0)


class GreeksAggregationTests(unittest.TestCase):
    def test_straddle_delta_is_zero_only_at_the_forward_strike(self) -> None:
        # delta = N(d1) + (N(d1) - 1) = 2N(d1) - 1, so a straddle is delta-neutral
        # only where d1 = 0, i.e. K = S exp((r + sigma^2/2) T). At K = S it is not.
        at_spot = strategy_greeks(
            straddle(100.0, 6.0, 5.0), spot=100.0, rate=0.0, volatility=0.2, maturity=1.0
        )
        forward_strike = 100.0 * np.exp((0.05 + 0.5 * 0.2**2) * 1.0)
        at_forward = strategy_greeks(
            straddle(forward_strike, 6.0, 5.0), spot=100.0, rate=0.05, volatility=0.2, maturity=1.0
        )
        self.assertAlmostEqual(at_spot.delta, 0.0796558, places=6)
        # 1e-6, not machine precision: the normal CDF uses a 7-term
        # approximation with ~1e-7 accuracy.
        self.assertAlmostEqual(at_forward.delta, 0.0, delta=1e-6)
        self.assertGreater(at_forward.gamma, 0.0)
        self.assertGreater(at_forward.vega, 0.0)

    def test_short_straddle_flips_the_signs(self) -> None:
        long_legs = straddle(100.0, 6.0, 5.0)
        short_legs = tuple(Leg(leg.strike, leg.kind, leg.premium, -1.0) for leg in long_legs)
        long_greeks = strategy_greeks(long_legs, 100.0, 0.05, 0.2, 1.0)
        short_greeks = strategy_greeks(short_legs, 100.0, 0.05, 0.2, 1.0)
        self.assertAlmostEqual(short_greeks.gamma, -long_greeks.gamma, places=10)


class OpenInterestTests(unittest.TestCase):
    def test_max_pain_picks_the_strike_that_minimises_payout(self) -> None:
        chain = {
            90.0: (10.0, 900.0),
            100.0: (500.0, 500.0),
            110.0: (900.0, 10.0),
        }
        self.assertEqual(max_pain(chain), 100.0)

    def test_max_pain_of_a_single_strike_is_that_strike(self) -> None:
        self.assertEqual(max_pain({100.0: (10.0, 10.0)}), 100.0)

    def test_put_call_ratio_is_puts_over_calls(self) -> None:
        self.assertAlmostEqual(put_call_ratio(200.0, 150.0), 0.75)

    def test_zero_call_volume_makes_the_ratio_undefined(self) -> None:
        with self.assertRaises(OptionStrategyError):
            put_call_ratio(0.0, 100.0)

    def test_negative_open_interest_is_refused(self) -> None:
        with self.assertRaises(OptionStrategyError):
            max_pain({100.0: (-1.0, 5.0)})


class LegValidationTests(unittest.TestCase):
    def test_zero_quantity_is_refused(self) -> None:
        with self.assertRaises(OptionStrategyError):
            Leg(100.0, "call", 5.0, 0.0)

    def test_negative_premium_is_refused(self) -> None:
        with self.assertRaises(OptionStrategyError):
            Leg(100.0, "call", -1.0)

    def test_unknown_kind_is_refused(self) -> None:
        with self.assertRaises(OptionStrategyError):
            Leg(100.0, "straddle", 1.0)


if __name__ == "__main__":
    unittest.main()
