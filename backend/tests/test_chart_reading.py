"""Reading a chart: does the environment label match what the prices did?

Each test builds a series whose answer is known by construction — a clean uptrend, a
flat range, a compressed range that breaks out — and asserts the reading names it. The
point is not that the classifier is clever; it is that the label is reproducible from
the numbers and that disagreement is reported instead of hidden.
"""

from __future__ import annotations

import math
import random
import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.markets.chart_reading import (
    MIN_READ_BARS,
    PLAYBOOK,
    ChartReadError,
    measure,
    read_chart,
)
from app.research.series import Candle, CandleSeries


def _series(candles: list[tuple[float, float, float, float]], *, volume: float = 0.0) -> CandleSeries:
    return CandleSeries(
        symbol="TEST",
        division="synthetic",
        source="fixture:built-in-test",
        timeframe="60s",
        interval_seconds=60.0,
        candles=tuple(
            Candle(start=1_700_000_000.0 + 60.0 * index, open=o, high=h, low=low, close=c, volume=volume)
            for index, (o, h, low, c) in enumerate(candles)
        ),
    )


def _trend(bars: int = 200, step: float = 0.0015, noise: float = 0.0004, seed: int = 7) -> CandleSeries:
    rng = random.Random(seed)
    price = 100.0
    candles = []
    for _ in range(bars):
        open_ = price
        price = price * (1 + step + rng.uniform(-noise, noise))
        close = price
        high = max(open_, close) * (1 + abs(rng.uniform(0, noise)))
        low = min(open_, close) * (1 - abs(rng.uniform(0, noise)))
        candles.append((open_, high, low, close))
    return _series(candles)


def _range(bars: int = 200, amplitude: float = 0.001, seed: int = 11) -> CandleSeries:
    rng = random.Random(seed)
    candles = []
    for index in range(bars):
        mid = 100.0 + amplitude * 100 * math.sin(index / 3.0)
        open_ = mid + rng.uniform(-0.02, 0.02)
        close = mid + rng.uniform(-0.02, 0.02)
        high = max(open_, close) + 0.05
        low = min(open_, close) - 0.05
        candles.append((open_, high, low, close))
    return _series(candles)


def _compression_then_breakout(bars: int = 200) -> CandleSeries:
    candles = []
    price = 100.0
    for index in range(bars):
        if index < bars - 30:
            span = 0.05
            open_ = price + (0.01 if index % 2 else -0.01)
            close = price + (-0.01 if index % 2 else 0.01)
            high = max(open_, close) + span * 0.2
            low = min(open_, close) - span * 0.2
        else:
            price = price * 1.02
            open_ = price / 1.02
            close = price
            high = close * 1.003
            low = open_ * 0.999
        candles.append((open_, high, low, close))
    return _series(candles)


class MetricTests(unittest.TestCase):
    def test_a_clean_trend_has_high_efficiency(self) -> None:
        metrics = measure(_trend())
        self.assertGreater(metrics.efficiency_ratio, 0.5)
        self.assertGreater(metrics.r_squared, 0.8)
        self.assertGreater(metrics.slope_per_bar_atr, 0)

    def test_a_range_has_low_efficiency(self) -> None:
        metrics = measure(_range())
        self.assertLess(metrics.efficiency_ratio, 0.2)

    def test_atr_is_a_fraction_of_price(self) -> None:
        metrics = measure(_trend())
        self.assertGreater(metrics.atr_pct, 0.0)
        self.assertLess(metrics.atr_pct, 0.2)

    def test_volume_is_none_rather_than_zero_when_absent(self) -> None:
        metrics = measure(_trend())
        self.assertIsNone(metrics.volume_trend)

    def test_volume_trend_is_measured_when_present(self) -> None:
        series = _trend()
        half = len(series.candles) - 20
        doubled = CandleSeries(
            symbol=series.symbol,
            division=series.division,
            source=series.source,
            timeframe=series.timeframe,
            interval_seconds=series.interval_seconds,
            candles=tuple(
                Candle(
                    start=candle.start,
                    open=candle.open,
                    high=candle.high,
                    low=candle.low,
                    close=candle.close,
                    volume=100.0 if index < half else 200.0,
                )
                for index, candle in enumerate(series.candles)
            ),
        )
        metrics = measure(doubled)
        self.assertIsNotNone(metrics.volume_trend)
        self.assertGreater(metrics.volume_trend or 0, 1.0)

    def test_support_and_resistance_straddle_the_price(self) -> None:
        series = _trend()
        metrics = measure(series)
        price = series.candles[-1].close
        if metrics.resistance is not None:
            self.assertGreater(metrics.resistance, price)
        if metrics.support is not None:
            self.assertLess(metrics.support, price)

    def test_too_few_bars_is_refused(self) -> None:
        # CandleSeries itself refuses fewer than 32 bars, so the shortest series that can
        # exist is used to prove the reader asks for a full window on top of that.
        short = _series([(100.0, 101.0, 99.0, 100.5)] * (MIN_READ_BARS - 4))
        with self.assertRaises(ChartReadError):
            measure(short)


class EnvironmentTests(unittest.TestCase):
    def test_an_uptrend_is_named(self) -> None:
        read = read_chart(_trend())
        self.assertEqual(read.environment, "trending_up")
        self.assertGreater(read.confidence, 0.5)
        self.assertIn("trend", read.suits)
        self.assertIn("mean_reversion", read.avoids)

    def test_a_downtrend_is_named(self) -> None:
        series = _trend(step=-0.0015)
        read = read_chart(series)
        self.assertEqual(read.environment, "trending_down")
        self.assertLess(read.metrics.slope_per_bar_atr, 0)

    def test_a_range_is_named_and_avoids_trend_following(self) -> None:
        read = read_chart(_range())
        self.assertIn(read.environment, ("ranging_quiet", "ranging_volatile"))
        self.assertIn("mean_reversion", read.suits)
        self.assertIn("trend", read.avoids)

    def test_a_compressed_range_that_breaks_out_is_named(self) -> None:
        read = read_chart(_compression_then_breakout(), window=40)
        self.assertIn(read.environment, ("breakout_expansion", "trending_up"))

    def test_every_environment_has_a_playbook_entry(self) -> None:
        self.assertEqual(len(PLAYBOOK), 7)
        for name, entry in PLAYBOOK.items():
            with self.subTest(environment=name):
                self.assertIn("suits", entry)
                self.assertIn("avoids", entry)
                self.assertTrue(entry["reason"])
                self.assertTrue(entry["invalidation"])

    def test_the_read_carries_the_evidence_that_produced_it(self) -> None:
        payload = read_chart(_trend()).as_dict()
        self.assertTrue(payload["agreeing"])
        self.assertIn("metrics", payload)
        self.assertIn("efficiency_ratio", payload["metrics"])
        self.assertTrue(payload["invalidation"])

    def test_the_instrument_profile_is_cross_checked(self) -> None:
        read = read_chart(_trend())
        self.assertIn(read.mbpi_regime, ("trend_up", "trend_down", "range"))
        self.assertIn("trend", read.compatibility)

    def test_a_disagreeing_profile_is_reported_not_hidden(self) -> None:
        read = read_chart(_trend())
        if read.mbpi_regime != "trend_up":
            self.assertTrue(any("instrument profile regime" in item for item in read.conflicting))
            self.assertLess(read.confidence, 1.0)


if __name__ == "__main__":
    unittest.main()
