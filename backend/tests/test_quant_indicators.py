import unittest
from unittest import mock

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


class DemaTemaTests(unittest.TestCase):
    def test_dema_matches_hand_computation(self) -> None:
        # EMA(2) of [1,2,3,4] is [nan,1.5,2.5,3.5]; its EMA is [nan,nan,2,3].
        # DEMA = 2*EMA - EMA(EMA), so index 2 is 2*2.5-2=3 and index 3 is 2*3.5-3=4.
        result = indicators.dema([1.0, 2.0, 3.0, 4.0], 2)
        self.assertTrue(np.isnan(result[0]))
        self.assertTrue(np.isnan(result[1]))
        self.assertAlmostEqual(result[2], 3.0)
        self.assertAlmostEqual(result[3], 4.0)

    def test_tema_matches_hand_computation(self) -> None:
        # Third EMA of [1,2,3,4] with window 2 first exists at index 3:
        # 3*3.5 - 3*3.0 + 2.5 = 4.0.
        result = indicators.tema([1.0, 2.0, 3.0, 4.0], 2)
        self.assertEqual(int(np.isnan(result[:3]).sum()), 3)
        self.assertAlmostEqual(result[3], 4.0)

    def test_reduced_lag_averages_return_the_price_on_a_straight_line(self) -> None:
        line = np.arange(1.0, 21.0)
        self.assertAlmostEqual(float(indicators.dema(line, 4)[-1]), 20.0)
        self.assertAlmostEqual(float(indicators.tema(line, 4)[-1]), 20.0)

    def test_constant_series_keeps_the_constant(self) -> None:
        flat = [7.0] * 30
        self.assertAlmostEqual(float(indicators.dema(flat, 5)[-1]), 7.0)
        self.assertAlmostEqual(float(indicators.tema(flat, 5)[-1]), 7.0)

    def test_short_series_is_all_nan(self) -> None:
        self.assertTrue(np.all(np.isnan(indicators.dema([1.0, 2.0], 3))))
        self.assertTrue(np.all(np.isnan(indicators.tema([1.0, 2.0], 3))))


class KamaTests(unittest.TestCase):
    def test_constant_series_stays_constant(self) -> None:
        result = indicators.kama([5.0] * 20, 5)
        self.assertTrue(np.isnan(result[4]))
        self.assertTrue(np.allclose(result[5:], 5.0))

    def test_adapts_faster_in_a_trend_than_in_chop(self) -> None:
        # The efficiency ratio is 1 on a straight line and near 0 in chop, so a
        # bar-to-bar step of the average is an order of magnitude larger in the
        # trend. The distance to the last price is not a measure of adaptivity:
        # in chop the average sits at the mean, which happens to be near the price.
        trend = np.arange(1.0, 61.0)
        chop = np.array([10.0, 11.0, 10.0, 11.0] * 15)
        trend_step = abs(float(indicators.kama(trend, 10)[-1]) - float(indicators.kama(trend, 10)[-2]))
        chop_step = abs(float(indicators.kama(chop, 10)[-1]) - float(indicators.kama(chop, 10)[-2]))
        self.assertGreater(trend_step, 10.0 * chop_step)

    def test_rejects_a_fast_window_above_slow(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.kama([1.0] * 20, 5, fast=10, slow=5)

    def test_short_series_is_all_nan(self) -> None:
        self.assertTrue(np.all(np.isnan(indicators.kama([1.0, 2.0], 5))))


class RsiTests(unittest.TestCase):
    def test_monotone_rise_is_one_hundred(self) -> None:
        result = indicators.rsi(np.arange(1.0, 30.0), 5)
        self.assertAlmostEqual(float(result[-1]), 100.0)

    def test_monotone_fall_is_zero(self) -> None:
        result = indicators.rsi(np.arange(30.0, 1.0, -1.0), 5)
        self.assertAlmostEqual(float(result[-1]), 0.0)

    def test_flat_series_is_fifty(self) -> None:
        result = indicators.rsi([7.0] * 20, 5)
        self.assertAlmostEqual(float(result[-1]), 50.0)

    def test_warmup_is_nan_and_the_series_stays_in_range(self) -> None:
        values = np.array([10.0, 11.0, 10.5, 12.0, 11.5, 11.0, 12.5, 13.0, 12.0, 12.5] * 3)
        result = indicators.rsi(values, 6)
        self.assertEqual(int(np.isnan(result[:6]).sum()), 6)
        finite = result[6:]
        self.assertTrue(np.all(finite >= 0.0) and np.all(finite <= 100.0))

    def test_window_below_two_is_rejected(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.rsi([1.0, 2.0, 3.0], 1)


class StochasticTests(unittest.TestCase):
    def test_close_at_the_window_high_is_one_hundred(self) -> None:
        result = indicators.stochastic([1.0, 2.0, 3.0], [0.0, 1.0, 2.0], [1.0, 2.0, 3.0], 3, 1)
        self.assertAlmostEqual(float(result.percent_k[-1]), 100.0)

    def test_close_at_the_window_low_is_zero(self) -> None:
        result = indicators.stochastic([3.0, 2.0, 1.0], [2.0, 1.0, 0.0], [2.0, 1.0, 0.0], 3, 1)
        self.assertAlmostEqual(float(result.percent_k[-1]), 0.0)

    def test_zero_range_is_nan_not_fifty(self) -> None:
        result = indicators.stochastic([5.0, 5.0, 5.0], [5.0, 5.0, 5.0], [5.0, 5.0, 5.0], 3, 2)
        self.assertTrue(np.isnan(result.percent_k[-1]))

    def test_percent_d_is_the_mean_of_percent_k(self) -> None:
        highs = [2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
        lows = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]
        closes = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
        result = indicators.stochastic(highs, lows, closes, 3, 3)
        self.assertAlmostEqual(float(result.percent_d[-1]), float(np.mean(result.percent_k[-3:])))


class MacdTests(unittest.TestCase):
    def test_constant_series_has_a_flat_macd(self) -> None:
        result = indicators.macd([5.0] * 60, 3, 6, 3)
        self.assertAlmostEqual(float(result.line[-1]), 0.0)
        self.assertAlmostEqual(float(result.signal[-1]), 0.0)
        self.assertAlmostEqual(float(result.histogram[-1]), 0.0)

    def test_line_starts_after_the_slow_window(self) -> None:
        result = indicators.macd(np.arange(1.0, 30.0), 3, 6, 3)
        self.assertEqual(int(np.isnan(result.line[:5]).sum()), 5)
        self.assertTrue(np.isfinite(result.line[5]))

    def test_fast_above_slow_is_rejected(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.macd([1.0] * 40, 10, 10, 3)


class AdxTests(unittest.TestCase):
    def test_uptrend_gives_positive_di_and_a_high_adx(self) -> None:
        highs = np.arange(1.0, 40.0) + 0.5
        lows = highs - 1.0
        closes = highs - 0.2
        result = indicators.adx(highs, lows, closes, 5)
        self.assertGreater(float(result.plus_di[-1]), 0.0)
        self.assertAlmostEqual(float(result.minus_di[-1]), 0.0)
        self.assertAlmostEqual(float(result.adx[-1]), 100.0)

    def test_downtrend_mirrors_the_uptrend(self) -> None:
        highs = np.arange(40.0, 1.0, -1.0)
        lows = highs - 1.0
        closes = highs - 0.2
        result = indicators.adx(highs, lows, closes, 5)
        self.assertAlmostEqual(float(result.plus_di[-1]), 0.0)
        self.assertGreater(float(result.minus_di[-1]), 0.0)

    def test_stays_within_bounds(self) -> None:
        highs = np.array([10.0, 11.0, 10.5, 12.0, 11.5, 11.0, 12.5, 13.0, 12.0, 12.5] * 3)
        lows = highs - 1.0
        closes = highs - 0.4
        result = indicators.adx(highs, lows, closes, 6)
        finite = result.adx[np.isfinite(result.adx)]
        self.assertTrue(np.all(finite >= 0.0) and np.all(finite <= 100.0 + 1e-9))

    def test_short_series_is_all_nan(self) -> None:
        result = indicators.adx([1.0, 2.0], [0.5, 1.5], [0.8, 1.8], 5)
        self.assertTrue(np.all(np.isnan(result.adx)))


class AroonTests(unittest.TestCase):
    def test_rising_series_puts_the_extreme_on_the_current_bar(self) -> None:
        highs = np.arange(1.0, 40.0)
        lows = highs - 1.0
        result = indicators.aroon(highs, lows, 5)
        self.assertAlmostEqual(float(result.up[-1]), 100.0)
        self.assertAlmostEqual(float(result.down[-1]), 0.0)

    def test_falling_series_mirrors_it(self) -> None:
        highs = np.arange(40.0, 1.0, -1.0)
        lows = highs - 1.0
        result = indicators.aroon(highs, lows, 5)
        self.assertAlmostEqual(float(result.up[-1]), 0.0)
        self.assertAlmostEqual(float(result.down[-1]), 100.0)

    def test_oscillator_is_the_difference(self) -> None:
        highs = np.arange(1.0, 40.0)
        lows = highs - 1.0
        result = indicators.aroon(highs, lows, 5)
        self.assertTrue(np.allclose(result.oscillator, result.up - result.down, equal_nan=True))


class BollingerTests(unittest.TestCase):
    def test_bands_match_hand_computation(self) -> None:
        # Window [1,2,3]: mean 2, population deviation sqrt(2/3).
        result = indicators.bollinger([1.0, 2.0, 3.0, 4.0, 5.0], 3, 2.0)
        self.assertAlmostEqual(float(result.middle[2]), 2.0)
        self.assertAlmostEqual(float(result.upper[2]), 2.0 + 2.0 * np.sqrt(2.0 / 3.0))
        self.assertAlmostEqual(float(result.lower[2]), 2.0 - 2.0 * np.sqrt(2.0 / 3.0))

    def test_percent_b_is_the_position_between_the_bands(self) -> None:
        result = indicators.bollinger([1.0, 2.0, 3.0, 4.0, 5.0], 3, 2.0)
        expected = (5.0 - float(result.lower[4])) / (float(result.upper[4]) - float(result.lower[4]))
        self.assertAlmostEqual(float(result.percent_b[4]), expected)
        self.assertAlmostEqual(
            float(result.percent_b[2]),
            (3.0 - float(result.lower[2])) / (float(result.upper[2]) - float(result.lower[2])),
        )

    def test_constant_series_has_no_band_width(self) -> None:
        result = indicators.bollinger([5.0] * 10, 3, 2.0)
        self.assertAlmostEqual(float(result.upper[-1]), 5.0)
        self.assertAlmostEqual(float(result.lower[-1]), 5.0)
        self.assertTrue(np.isnan(result.percent_b[-1]))

    def test_non_positive_deviations_are_rejected(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.bollinger([1.0, 2.0, 3.0], 3, 0.0)


class KeltnerTests(unittest.TestCase):
    def test_constant_series_collapses_the_bands(self) -> None:
        result = indicators.keltner([5.0] * 20, [5.0] * 20, [5.0] * 20, 5, 2.0, 5)
        self.assertAlmostEqual(float(result.middle[-1]), 5.0)
        self.assertAlmostEqual(float(result.upper[-1]), 5.0)
        self.assertAlmostEqual(float(result.lower[-1]), 5.0)

    def test_bands_are_the_atr_multiple_apart(self) -> None:
        highs = np.arange(1.0, 40.0) + 0.5
        lows = highs - 1.0
        closes = highs - 0.2
        result = indicators.keltner(highs, lows, closes, 5, 2.0, 5)
        band = float(result.upper[-1]) - float(result.middle[-1])
        self.assertAlmostEqual(band, 2.0 * float(indicators.atr(highs, lows, closes, 5)[-1]))

    def test_non_positive_multiplier_is_rejected(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.keltner([2.0] * 5, [1.0] * 5, [1.5] * 5, 3, -1.0, 3)


class DonchianTests(unittest.TestCase):
    def test_channel_tracks_the_window_extremes(self) -> None:
        result = indicators.donchian([1.0, 2.0, 3.0, 4.0], [0.0, 1.0, 2.0, 3.0], 2)
        self.assertTrue(np.isnan(result.upper[0]))
        self.assertAlmostEqual(float(result.upper[1]), 2.0)
        self.assertAlmostEqual(float(result.upper[3]), 4.0)
        self.assertAlmostEqual(float(result.lower[3]), 2.0)
        self.assertAlmostEqual(float(result.middle[3]), 3.0)

    def test_upper_is_never_below_lower(self) -> None:
        highs = np.array([10.0, 11.0, 10.5, 12.0, 11.5, 11.0, 12.5, 13.0])
        lows = highs - 1.5
        result = indicators.donchian(highs, lows, 3)
        finite = np.isfinite(result.upper)
        self.assertTrue(np.all(result.upper[finite] >= result.lower[finite]))


class IchimokuTests(unittest.TestCase):
    def test_lines_match_hand_computation(self) -> None:
        highs = np.arange(1.0, 11.0)
        lows = highs - 1.0
        closes = highs - 0.5
        result = indicators.ichimoku(highs, lows, closes, 3, 5, 7, 2)
        # tenkan = (highest high + lowest low)/2 over 3 bars: (10 + 7)/2.
        self.assertAlmostEqual(float(result.conversion[-1]), 8.5)
        # kijun over 5 bars: (10 + 5)/2.
        self.assertAlmostEqual(float(result.base[-1]), 7.5)

    def test_spans_are_displaced_and_cannot_see_the_future(self) -> None:
        highs = np.arange(1.0, 11.0)
        lows = highs - 1.0
        closes = highs - 0.5
        shift = 3
        result = indicators.ichimoku(highs, lows, closes, 3, 5, 7, shift)
        self.assertTrue(np.all(np.isnan(result.span_a[:shift])))
        raw = (result.conversion + result.base) / 2.0
        self.assertAlmostEqual(float(result.span_a[-1]), float(raw[-1 - shift]))

    def test_a_changed_bar_moves_only_the_displaced_value(self) -> None:
        shift = 2
        highs = list(np.arange(1.0, 21.0))
        lows = [value - 1.0 for value in highs]
        closes = [value - 0.5 for value in highs]
        before = indicators.ichimoku(highs, lows, closes, 3, 5, 7, shift)

        # A bar so late that its displaced value falls off the end changes nothing.
        late = list(highs)
        late[-1] += 50.0
        unchanged = indicators.ichimoku(late, lows, closes, 3, 5, 7, shift)
        self.assertTrue(np.allclose(before.span_a, unchanged.span_a, equal_nan=True))
        self.assertTrue(np.allclose(before.span_b, unchanged.span_b, equal_nan=True))

        # A bar early enough that its displaced value is still in the array moves
        # exactly that index and nothing before it.
        early = list(highs)
        early[10] += 50.0
        shifted = indicators.ichimoku(early, lows, closes, 3, 5, 7, shift)
        self.assertNotAlmostEqual(float(before.span_a[10 + shift]), float(shifted.span_a[10 + shift]))
        self.assertTrue(
            np.allclose(before.span_a[: 10 + shift], shifted.span_a[: 10 + shift], equal_nan=True)
        )

    def test_negative_displacement_is_rejected(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.ichimoku([2.0] * 5, [1.0] * 5, [1.5] * 5, 2, 3, 4, -1)


class VwapTests(unittest.TestCase):
    def test_cumulative_vwap_matches_hand_computation(self) -> None:
        # Typical prices are 4/3 and 10/3, with equal volume, so the running
        # average is 4/3 and then (4/3 + 10/3)/2 = 7/3.
        result = indicators.vwap([2.0, 4.0], [1.0, 3.0], [1.0, 3.0], [10.0, 10.0])
        self.assertAlmostEqual(float(result[0]), 4.0 / 3.0)
        self.assertAlmostEqual(float(result[1]), 7.0 / 3.0)

    def test_anchor_restarts_the_accumulation(self) -> None:
        result = indicators.vwap([2.0, 4.0], [1.0, 3.0], [1.0, 3.0], [10.0, 10.0], anchor=1)
        self.assertTrue(np.isnan(result[0]))
        self.assertAlmostEqual(float(result[1]), 10.0 / 3.0)

    def test_zero_volume_is_nan_rather_than_zero(self) -> None:
        result = indicators.vwap([2.0, 2.0], [1.0, 1.0], [1.0, 1.0], [0.0, 0.0])
        self.assertTrue(np.all(np.isnan(result)))

    def test_invalid_inputs_are_rejected(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.vwap([2.0, 2.0], [1.0, 1.0], [1.0, 1.0], [10.0])
        with self.assertRaises(IndicatorError):
            indicators.vwap([2.0, 2.0], [1.0, 1.0], [1.0, 1.0], [-1.0, 10.0])
        with self.assertRaises(IndicatorError):
            indicators.vwap([2.0, 2.0], [1.0, 1.0], [1.0, 1.0], [10.0, 10.0], anchor=5)


class ObvTests(unittest.TestCase):
    def test_signed_volume_accumulates(self) -> None:
        result = indicators.obv([1.0, 2.0, 1.5, 2.0], [10.0, 20.0, 30.0, 40.0])
        self.assertAlmostEqual(float(result[0]), 0.0)
        self.assertAlmostEqual(float(result[1]), 20.0)
        self.assertAlmostEqual(float(result[2]), -10.0)
        self.assertAlmostEqual(float(result[3]), 30.0)

    def test_length_mismatch_is_rejected(self) -> None:
        with self.assertRaises(IndicatorError):
            indicators.obv([1.0, 2.0], [10.0])


class LookaheadTests(unittest.TestCase):
    """A bar must never change because a later bar changed."""

    def _series(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        rng = np.random.default_rng(11)
        close = 100.0 + np.cumsum(rng.normal(0.0, 1.0, 80))
        high = close + rng.uniform(0.1, 1.5, 80)
        low = close - rng.uniform(0.1, 1.5, 80)
        volume = rng.uniform(100.0, 1000.0, 80)
        return close, high, low, volume

    def _every_indicator(
        self,
        close: np.ndarray,
        high: np.ndarray,
        low: np.ndarray,
        volume: np.ndarray,
    ) -> dict[str, list[np.ndarray]]:
        calls = {
            "sma": lambda: [indicators.sma(close, 10)],
            "ema": lambda: [indicators.ema(close, 10)],
            "wma": lambda: [indicators.wma(close, 10)],
            "hma": lambda: [indicators.hma(close, 9)],
            "vwma": lambda: [indicators.vwma(close, volume, 10)],
            "dema": lambda: [indicators.dema(close, 10)],
            "tema": lambda: [indicators.tema(close, 10)],
            "kama": lambda: [indicators.kama(close, 10)],
            "rsi": lambda: [indicators.rsi(close, 14)],
            "stochastic": lambda: list(indicators.stochastic(high, low, close, 14, 3)),
            "macd": lambda: list(indicators.macd(close, 12, 26, 9)),
            "adx": lambda: list(indicators.adx(high, low, close, 14)),
            "aroon": lambda: list(indicators.aroon(high, low, 25)),
            "bollinger": lambda: list(indicators.bollinger(close, 20, 2.0)),
            "keltner": lambda: list(indicators.keltner(high, low, close, 20, 2.0, 20)),
            "donchian": lambda: list(indicators.donchian(high, low, 20)),
            "ichimoku": lambda: list(indicators.ichimoku(high, low, close)),
            "atr": lambda: [indicators.atr(high, low, close, 14)],
            "vwap": lambda: [indicators.vwap(high, low, close, volume, anchor=20)],
            "obv": lambda: [indicators.obv(close, volume)],
            "crossover": lambda: [indicators.crossover(indicators.sma(close, 10), indicators.sma(close, 20))],
            "trend_strength": lambda: [indicators.trend_strength(close, 20)],
        }
        return {name: call() for name, call in calls.items()}

    def test_no_indicator_revises_an_earlier_bar(self) -> None:
        close, high, low, volume = self._series()
        before = self._every_indicator(close, high, low, volume)

        shocked = (close.copy(), high.copy(), low.copy(), volume.copy())
        shocked[0][-1] = close[-1] * 1.25
        shocked[1][-1] = high[-1] * 1.40
        shocked[2][-1] = low[-1] * 0.80
        shocked[3][-1] = volume[-1] * 50.0
        after = self._every_indicator(*shocked)

        for name, lines in before.items():
            for index, (left, right) in enumerate(zip(lines, after[name], strict=True)):
                np.testing.assert_allclose(
                    left[:-1],
                    right[:-1],
                    err_msg=f"{name} line {index} revised a bar before the one that changed",
                )

    def test_adx_starts_at_the_conventional_bar(self) -> None:
        close, high, low, _ = self._series()
        result = indicators.adx(high, low, close, 14)
        # +DI needs a previous close plus a full window of smoothed ranges, and
        # ADX needs a full window of DX on top of that.
        self.assertEqual(int(np.argmax(np.isfinite(result.plus_di))), 14)
        self.assertEqual(int(np.argmax(np.isfinite(result.minus_di))), 14)
        self.assertEqual(int(np.argmax(np.isfinite(result.adx))), 27)


class LookaheadMetaTests(unittest.TestCase):
    """The look-ahead check must fail when an indicator actually peeks.

    Without this, a later edit could weaken ``LookaheadTests`` to the point where
    it passes for every implementation and nobody would notice.
    """

    def _run_lookahead_check(self) -> unittest.TestResult:
        case = LookaheadTests("test_no_indicator_revises_an_earlier_bar")
        result = unittest.TestResult()
        case.run(result)
        return result

    def _assert_caught(self, replacement) -> None:
        with mock.patch.object(indicators, "sma", replacement):
            result = self._run_lookahead_check()
        self.assertTrue(
            result.failures or result.errors,
            "the look-ahead check passed against an implementation that peeks ahead",
        )

    def test_centred_window_is_caught(self) -> None:
        def centred(values, window):
            values = np.asarray(values, float)
            out = np.full(values.size, np.nan)
            half = window // 2
            for index in range(values.size):
                low = index - half
                if low >= 0 and low + window <= values.size:
                    out[index] = values[low : low + window].mean()
            return out

        self._assert_caught(centred)

    def test_one_bar_shift_is_caught(self) -> None:
        def shifted(values, window):
            values = np.asarray(values, float)
            out = np.full(values.size, np.nan)
            for index in range(values.size):
                if index + 1 + window <= values.size:
                    out[index] = values[index + 1 : index + 1 + window].mean()
            return out

        self._assert_caught(shifted)

    def test_the_real_sma_passes_the_same_check(self) -> None:
        result = self._run_lookahead_check()
        self.assertFalse(result.failures or result.errors, "the real SMA failed the look-ahead check")
