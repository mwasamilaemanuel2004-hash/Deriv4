import unittest

import numpy as np

from app.quant import indicators
from app.quant.indicators import IndicatorError


class SimpleAverageTests(unittest.TestCase):
    def test_sma_matches_hand_computation_and_pads_warmup(self) -> None:
        values = [1.0, 2.0, 3.0, 4.0, 5.0]
        result = indicators.sma(values, 3)
        self.assertTrue(np.isnan(result[0]))
        self.assertTrue(np.isnan(result[1]))
        self.assertAlmostEqual(result[2], 2.0)
        self.assertAlmostEqual(result[3], 3.0)
        self.assertAlmostEqual(result[4], 4.0)

    def test_sma_is_the_same_length_as_the_input(self) -> None:
        result = indicators.sma(np.arange(50, dtype=float), 10)
        self.assertEqual(result.shape, (50,))

    def test_window_larger_than_series_returns_all_nan(self) -> None:
        result = indicators.sma([1.0, 2.0], 5)
        self.assertTrue(np.all(np.isnan(result)))


class ExponentialAverageTests(unittest.TestCase):
    def test_ema_seeds_with_the_first_window_mean(self) -> None:
        values = [10.0, 20.0, 30.0, 40.0]
        result = indicators.ema(values, 3)
        self.assertAlmostEqual(result[2], 20.0)
        # alpha = 2/(3+1) = 0.5
        self.assertAlmostEqual(result[3], 0.5 * 40.0 + 0.5 * 20.0)

    def test_ema_of_a_constant_series_is_that_constant(self) -> None:
        result = indicators.ema([7.0] * 20, 5)
        self.assertTrue(np.allclose(result[4:], 7.0))


class WeightedAverageTests(unittest.TestCase):
    def test_wma_weights_the_recent_bar_most(self) -> None:
        result = indicators.wma([1.0, 2.0, 3.0], 3)
        expected = (1 * 1.0 + 2 * 2.0 + 3 * 3.0) / 6.0
        self.assertAlmostEqual(result[2], expected)

    def test_hma_tracks_a_linear_ramp_closely(self) -> None:
        ramp = np.arange(1, 60, dtype=float)
        result = indicators.hma(ramp, 9)
        valid = result[~np.isnan(result)]
        self.assertGreater(valid.size, 20)
        # Hull averaging removes the lag of its own components: on a straight
        # line the average lands on the line, not behind it.
        self.assertTrue(np.allclose(valid[-5:], ramp[-5:], atol=1e-9))

    def test_vwma_weights_by_volume(self) -> None:
        result = indicators.vwma([10.0, 20.0], [1.0, 3.0], 2)
        self.assertAlmostEqual(result[1], (10.0 * 1.0 + 20.0 * 3.0) / 4.0)

    def test_vwma_with_zero_volume_is_nan_not_infinity(self) -> None:
        result = indicators.vwma([10.0, 20.0], [0.0, 0.0], 2)
        self.assertTrue(np.isnan(result[1]))


class CrossoverTests(unittest.TestCase):
    def test_crossover_reports_the_bar_the_lines_meet(self) -> None:
        fast = np.array([1.0, 2.0, 3.0, 2.0, 1.0])
        slow = np.array([2.0, 2.0, 2.0, 2.0, 2.0])
        events = indicators.crossover(fast, slow)
        self.assertEqual(events.tolist(), [0, 0, 1, -1, 0])

    def test_equal_values_are_not_a_cross(self) -> None:
        events = indicators.crossover(np.array([1.0, 1.0, 1.0]), np.array([1.0, 1.0, 1.0]))
        self.assertEqual(events.tolist(), [0, 0, 0])

    def test_nan_breaks_do_not_produce_a_cross(self) -> None:
        fast = np.array([1.0, np.nan, 3.0])
        slow = np.array([2.0, 2.0, 2.0])
        events = indicators.crossover(fast, slow)
        self.assertEqual(events.tolist(), [0, 0, 0])


class RangeAndTrendTests(unittest.TestCase):
    def test_atr_of_a_constant_range_equals_that_range(self) -> None:
        high = np.full(10, 11.0)
        low = np.full(10, 9.0)
        close = np.full(10, 10.0)
        result = indicators.atr(high, low, close, 5)
        self.assertAlmostEqual(result[-1], 2.0)

    def test_trend_strength_is_one_for_a_perfect_line(self) -> None:
        result = indicators.trend_strength(np.arange(30, dtype=float), 10)
        self.assertAlmostEqual(result[-1], 1.0, places=9)

    def test_trend_strength_is_near_zero_for_an_oscillation(self) -> None:
        values = np.array([0.0, 1.0] * 15)
        result = indicators.trend_strength(values, 8)
        self.assertLess(abs(result[-1]), 0.35)


class ValidationTests(unittest.TestCase):
    def test_non_finite_input_is_refused(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.sma([1.0, float("nan"), 3.0], 2)

    def test_negative_volume_is_refused(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.vwma([1.0, 2.0], [1.0, -1.0], 2)

    def test_zero_window_is_refused(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.sma([1.0, 2.0], 0)

    def test_mismatched_lengths_are_refused(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.vwma([1.0, 2.0], [1.0], 2)


if __name__ == "__main__":
    unittest.main()
