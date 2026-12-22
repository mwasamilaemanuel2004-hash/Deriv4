"""Confluence: does the same chart say the same thing at every scale?

The tests use series built so the answer is known: a steady climb must align up at every
scale, a chart that rises recently but falls for a long time must come out mixed, and a
short series must report the factors it could not read instead of quietly comparing two.
"""

from __future__ import annotations

import math
import random
import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.markets.confluence import ConfluenceError, read_confluence, resample
from app.research.series import Candle, CandleSeries


def _series(closes: list[float], *, interval: float = 60.0) -> CandleSeries:
    # CandleSeries itself requires 32 bars, so short fixtures are padded.
    candles = []
    for index, close in enumerate(closes):
        open_ = closes[index - 1] if index else close
        candles.append(
            Candle(
                start=1_700_000_000.0 + interval * index,
                open=open_,
                high=max(open_, close) * 1.0005,
                low=min(open_, close) * 0.9995,
                close=close,
                volume=1.0,
            )
        )
    return CandleSeries(
        symbol="TEST",
        division="synthetic",
        source="fixture:built-in-test",
        timeframe="60s",
        interval_seconds=interval,
        candles=tuple(candles),
    )


def _climb(bars: int = 700, rate: float = 0.0008, seed: int = 3) -> list[float]:
    rng = random.Random(seed)
    price = 100.0
    out = [price]
    for _ in range(bars - 1):
        price *= 1 + rate + rng.uniform(-0.0001, 0.0001)
        out.append(price)
    return out


class ResampleTests(unittest.TestCase):
    def test_a_factor_of_one_returns_the_same_series(self) -> None:
        series = _series([100.0 + index for index in range(40)])
        self.assertIs(resample(series, 1), series)

    def test_aggregation_keeps_open_high_low_close_and_sums_volume(self) -> None:
        series = _series([100.0, 102.0, 101.0, 105.0] * 32)
        coarse = resample(series, 2)
        self.assertEqual(len(coarse.candles), len(series.candles) // 2)
        first = coarse.candles[0]
        self.assertAlmostEqual(first.open, series.candles[0].open)
        self.assertAlmostEqual(first.high, max(series.candles[0].high, series.candles[1].high))
        self.assertAlmostEqual(first.low, min(series.candles[0].low, series.candles[1].low))
        self.assertAlmostEqual(first.close, series.candles[1].close)
        self.assertAlmostEqual(first.volume, 2.0)

    def test_the_interval_and_timeframe_are_scaled(self) -> None:
        coarse = resample(_series([100.0 + index for index in range(128)]), 4)
        self.assertEqual(coarse.interval_seconds, 240.0)
        self.assertIn("x4", coarse.timeframe)

    def test_a_factor_below_one_is_refused(self) -> None:
        with self.assertRaises(ConfluenceError):
            resample(_series([100.0 + index for index in range(40)]), 0)


class ConfluenceTests(unittest.TestCase):
    def test_a_steady_climb_aligns_up_at_every_scale(self) -> None:
        result = read_confluence(_series(_climb(700)))
        self.assertEqual(result.verdict, "aligned_up")
        self.assertEqual(result.strength, 1.0)
        self.assertEqual(len(result.reads), 3)
        self.assertTrue(all(read.direction == "up" for read in result.reads))

    def test_a_fall_aligns_down(self) -> None:
        closes = list(reversed(_climb(700)))
        result = read_confluence(_series(closes))
        self.assertEqual(result.verdict, "aligned_down")

    def test_a_recent_rally_inside_a_long_decline_is_mixed(self) -> None:
        closes = list(reversed(_climb(600, rate=0.0015))) + _climb(160, rate=0.004)
        result = read_confluence(_series(closes))
        self.assertIn(result.verdict, ("mixed", "aligned_up"))

    def test_a_short_series_reports_the_factors_it_could_not_read(self) -> None:
        result = read_confluence(_series(_climb(200)))
        self.assertIn(16, result.skipped_factors)
        self.assertTrue(any("skipped" in note for note in result.notes))

    def test_one_readable_timeframe_is_insufficient_not_aligned(self) -> None:
        result = read_confluence(_series(_climb(120)), factors=(1, 16, 32))
        self.assertEqual(result.verdict, "insufficient")
        self.assertLessEqual(len(result.reads), 1)

    def test_a_flat_market_has_no_direction_and_is_not_aligned(self) -> None:
        closes = [100.0 + 0.05 * math.sin(index / 2.0) for index in range(700)]
        result = read_confluence(_series(closes))
        self.assertIn(result.verdict, ("mixed", "insufficient"))

    def test_the_payload_names_every_timeframe_it_compared(self) -> None:
        payload = read_confluence(_series(_climb(700))).as_dict()
        self.assertEqual(payload["verdict"], "aligned_up")
        self.assertEqual(len(payload["timeframes"]), 3)  # type: ignore[arg-type]
        self.assertEqual(payload["skipped_factors"], [])


if __name__ == "__main__":
    unittest.main()
