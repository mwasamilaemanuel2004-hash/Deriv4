"""Aggregation, storage, feed recovery and the ingestion gate.

The acceptance criteria for MAI-01 are recovery criteria: data must round-trip, a duplicate
must not become two bars, an interrupted feed must be detectable, and a bad series must never
reach the store.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

import support  # noqa: F401  (must be imported before app modules)

from app.marketdata.aggregate import align_on_close, bars_from_trades, latest_closed, resample
from app.marketdata.contracts import (
    Bar,
    FeedState,
    MarketDataError,
    Provenance,
    SourceKind,
    Timeframe,
    Trade,
)
from app.marketdata.feed import FeedMonitor
from app.marketdata.pipeline import DataPipeline, IngestStatus
from app.marketdata.providers import PROVIDERS, by_venue, coverage_gaps, verified_venues
from app.marketdata.store import BarStore

BASE = datetime(2026, 2, 2, 0, 0, tzinfo=UTC)


def provenance() -> Provenance:
    return Provenance(provider="deriv", retrieved_at=BASE + timedelta(days=1))


def minute_bars(count: int = 60, *, symbol: str = "R_100", start: int = 0) -> list[Bar]:
    bars = []
    for index in range(count):
        opened = BASE + timedelta(minutes=start + index)
        price = 100.0 + index
        bars.append(
            Bar(
                symbol=symbol,
                timeframe=Timeframe.M1,
                open_time=opened,
                close_time=opened + timedelta(minutes=1),
                open=price,
                high=price + 1.0,
                low=price - 1.0,
                close=price + 0.5,
                volume=10.0 + index,
                trades=2,
                provenance=provenance(),
            )
        )
    return bars


class AggregationTests(unittest.TestCase):
    def test_bars_from_trades_bucket_into_ohlcv(self) -> None:
        trades = [
            Trade("R_100", 100.0, 1.0, BASE + timedelta(seconds=5)),
            Trade("R_100", 102.0, 2.0, BASE + timedelta(seconds=20)),
            Trade("R_100", 99.0, 1.5, BASE + timedelta(seconds=40)),
            Trade("R_100", 101.0, 1.0, BASE + timedelta(seconds=90)),
        ]
        bars = bars_from_trades(
            trades, timeframe=Timeframe.M1, provider="deriv", retrieved_at=BASE + timedelta(minutes=5)
        )
        self.assertEqual(len(bars), 2)
        first = bars[0]
        self.assertEqual((first.open, first.high, first.low, first.close), (100.0, 102.0, 99.0, 99.0))
        self.assertAlmostEqual(first.volume, 4.5)
        self.assertEqual(first.trades, 3)

    def test_out_of_order_trades_are_sorted_not_trusted(self) -> None:
        trades = [
            Trade("R_100", 101.0, 1.0, BASE + timedelta(seconds=40)),
            Trade("R_100", 100.0, 1.0, BASE + timedelta(seconds=5)),
        ]
        bars = bars_from_trades(
            trades, timeframe=Timeframe.M1, provider="deriv", retrieved_at=BASE + timedelta(minutes=5)
        )
        self.assertEqual(bars[0].open, 100.0)
        self.assertEqual(bars[0].close, 101.0)

    def test_five_one_minute_bars_make_one_complete_five_minute_bar(self) -> None:
        coarse = resample(minute_bars(15), Timeframe.M5)
        self.assertEqual(len(coarse), 3)
        first = coarse[0]
        self.assertEqual(first.open_time, BASE)
        self.assertEqual(first.close_time, BASE + timedelta(minutes=5))
        self.assertEqual(first.open, 100.0)
        self.assertAlmostEqual(first.high, 105.0)
        self.assertEqual(first.close, 104.5)
        self.assertAlmostEqual(first.volume, sum(10.0 + index for index in range(5)))

    def test_a_partial_bucket_is_dropped_unless_explicitly_allowed(self) -> None:
        bars = minute_bars(7)
        self.assertEqual(len(resample(bars, Timeframe.M5)), 1)
        self.assertEqual(len(resample(bars, Timeframe.M5, allow_partial=True)), 2)

    def test_a_target_that_is_not_coarser_is_refused(self) -> None:
        coarse = resample(minute_bars(10), Timeframe.M5)
        with self.assertRaises(MarketDataError):
            resample(coarse, Timeframe.M1)

    def test_latest_closed_never_returns_a_bar_still_forming(self) -> None:
        bars = minute_bars(10)
        decision = bars[5].open_time + timedelta(seconds=30)
        bar = latest_closed(bars, now=decision)
        assert bar is not None
        self.assertEqual(bar.close_time, bars[5].open_time)

    def test_alignment_keeps_only_shared_close_times(self) -> None:
        first = minute_bars(10, symbol="R_100")
        second = minute_bars(8, symbol="R_75", start=2)
        aligned = align_on_close(first, second)
        self.assertEqual(len(aligned), 8)
        self.assertEqual(aligned[0][0].close_time, aligned[0][1].close_time)


class StoreTests(unittest.TestCase):
    def test_round_trip_preserves_every_field(self) -> None:
        with BarStore() as store:
            bars = minute_bars(20)
            store.upsert(bars)
            restored = store.series("R_100", Timeframe.M1)
            self.assertEqual(len(restored), 20)
            self.assertEqual(restored[0].fingerprint(), bars[0].fingerprint())
            self.assertEqual(restored[0].provenance.provider, "deriv")

    def test_reingesting_the_same_bar_updates_rather_than_duplicates(self) -> None:
        with BarStore() as store:
            bars = minute_bars(5)
            inserted, replaced = store.upsert(bars)
            self.assertEqual((inserted, replaced), (5, 0))
            inserted, replaced = store.upsert(bars)
            self.assertEqual((inserted, replaced), (0, 5))
            self.assertEqual(len(store.series("R_100", Timeframe.M1)), 5)

    def test_a_restart_keeps_the_data(self) -> None:
        directory = tempfile.mkdtemp()
        path = Path(directory) / "bars.sqlite"
        with BarStore(path) as store:
            store.upsert(minute_bars(10))
        with BarStore(path) as store:
            self.assertEqual(len(store.series("R_100", Timeframe.M1)), 10)

    def test_coverage_reports_gaps_inside_the_span(self) -> None:
        with BarStore() as store:
            bars = minute_bars(10)
            store.upsert(bars[:4] + bars[7:])
            coverage = store.coverage("R_100", Timeframe.M1)
            self.assertEqual(coverage.rows, 7)
            self.assertEqual(coverage.missing_inside_span, 3)
            self.assertFalse(coverage.as_dict()["complete"])
            self.assertEqual(len(store.gaps("R_100", Timeframe.M1)), 1)

    def test_the_ingest_log_records_what_happened(self) -> None:
        with BarStore() as store:
            store.upsert(minute_bars(3))
            log = store.ingest_log()
            self.assertEqual(len(log), 1)
            self.assertEqual(log[0]["rows_written"], 3)


class FeedTests(unittest.TestCase):
    def test_a_new_feed_is_connecting_not_connected(self) -> None:
        monitor = FeedMonitor("deriv", Timeframe.M1)
        self.assertEqual(monitor.evaluated(now=BASE), FeedState.CONNECTING)
        self.assertFalse(monitor.usable(now=BASE))

    def test_a_received_bar_connects_and_latency_is_measured(self) -> None:
        monitor = FeedMonitor("deriv", Timeframe.M1)
        bar = minute_bars(1)[0]
        monitor.received(bar, received_at=bar.close_time + timedelta(seconds=2))
        self.assertEqual(monitor.evaluated(now=bar.close_time + timedelta(seconds=3)), FeedState.CONNECTED)
        summary = monitor.summary(now=bar.close_time + timedelta(seconds=3))
        self.assertAlmostEqual(float(summary["latency_p95_seconds"]), 2.0)

    def test_silence_beyond_two_bars_makes_it_stale_and_unusable(self) -> None:
        monitor = FeedMonitor("deriv", Timeframe.M1)
        bar = minute_bars(1)[0]
        monitor.received(bar, received_at=bar.close_time)
        later = bar.close_time + timedelta(minutes=3)
        self.assertEqual(monitor.evaluated(now=later), FeedState.STALE)
        self.assertFalse(monitor.usable(now=later))

    def test_a_disconnect_and_reconnect_are_counted(self) -> None:
        monitor = FeedMonitor("deriv", Timeframe.M1)
        monitor.received(minute_bars(1)[0], received_at=minute_bars(1)[0].close_time)
        monitor.disconnected(now=BASE + timedelta(minutes=2))
        self.assertEqual(monitor.state, FeedState.DISCONNECTED)
        self.assertEqual(monitor.reconnects, 1)
        again = minute_bars(2)[1]
        monitor.received(again, received_at=again.close_time)
        self.assertEqual(monitor.evaluated(now=again.close_time), FeedState.CONNECTED)

    def test_a_gap_between_bars_is_counted(self) -> None:
        monitor = FeedMonitor("deriv", Timeframe.M1)
        bars = minute_bars(3)
        for bar in [bars[0], bars[2]]:
            monitor.received(bar, received_at=bar.close_time)
        self.assertEqual(monitor.gaps, 1)

    def test_a_failure_is_not_cleared_by_the_clock(self) -> None:
        monitor = FeedMonitor("deriv", Timeframe.M1)
        monitor.failed(now=BASE, reason="socket reset")
        self.assertEqual(monitor.evaluated(now=BASE + timedelta(hours=1)), FeedState.FAILED)
        self.assertEqual(monitor.summary(now=BASE)["last_error"], "socket reset")


class PipelineTests(unittest.TestCase):
    def test_a_verified_series_is_stored(self) -> None:
        with BarStore() as store:
            pipeline = DataPipeline(store)
            bars = minute_bars(10)
            result = pipeline.ingest(bars, now=bars[-1].close_time + timedelta(minutes=1))
            self.assertTrue(result.accepted, result.as_dict())
            self.assertEqual(result.inserted, 10)
            self.assertEqual(len(store.series("R_100", Timeframe.M1)), 10)

    def test_a_series_with_a_gap_is_refused_and_nothing_is_written(self) -> None:
        with BarStore() as store:
            pipeline = DataPipeline(store)
            bars = minute_bars(10)
            result = pipeline.ingest(bars[:3] + bars[6:], now=bars[-1].close_time + timedelta(minutes=1))
            self.assertEqual(result.status, IngestStatus.REFUSED)
            self.assertIn("GAP", result.reasons)
            self.assertEqual(len(store.series("R_100", Timeframe.M1)), 0)

    def test_future_bars_are_refused(self) -> None:
        with BarStore() as store:
            pipeline = DataPipeline(store)
            bars = minute_bars(10)
            result = pipeline.ingest(bars, now=bars[4].close_time)
            self.assertEqual(result.status, IngestStatus.REFUSED)
            self.assertIn("FUTURE_DATA", result.reasons)

    def test_fixtures_are_refused_unless_explicitly_allowed(self) -> None:
        with BarStore() as store:
            pipeline = DataPipeline(store)
            bars = [
                Bar(
                    symbol=bar.symbol,
                    timeframe=bar.timeframe,
                    open_time=bar.open_time,
                    close_time=bar.close_time,
                    open=bar.open,
                    high=bar.high,
                    low=bar.low,
                    close=bar.close,
                    volume=bar.volume,
                    provenance=Provenance("pytest", BASE, SourceKind.FIXTURE),
                )
                for bar in minute_bars(5)
            ]
            now = bars[-1].close_time + timedelta(minutes=1)
            self.assertIn("FIXTURE_IN_PRODUCTION_PATH", pipeline.ingest(bars, now=now).reasons)
            self.assertTrue(pipeline.ingest(bars, now=now, allow_fixtures=True).accepted)

    def test_a_reingest_is_reported_as_replacement_not_duplication(self) -> None:
        with BarStore() as store:
            pipeline = DataPipeline(store)
            bars = minute_bars(5)
            now = bars[-1].close_time + timedelta(minutes=1)
            pipeline.ingest(bars, now=now)
            second = pipeline.ingest(bars, now=now)
            self.assertTrue(second.accepted)
            self.assertEqual(second.replaced, 5)
            self.assertEqual(len(store.series("R_100", Timeframe.M1)), 5)


class ProviderMatrixTests(unittest.TestCase):
    def test_only_deriv_is_verified_here(self) -> None:
        self.assertEqual(verified_venues(), ("deriv",))

    def test_blocked_venues_say_why(self) -> None:
        self.assertEqual(by_venue("binance").state.value, "blocked")
        self.assertIn("451", by_venue("binance").evidence)

    def test_unavailable_venues_do_not_claim_fields(self) -> None:
        exness = by_venue("exness_mt5")
        self.assertEqual(exness.fields_available(), ())
        self.assertEqual(exness.state.value, "unavailable")

    def test_no_verified_provider_supplies_a_book(self) -> None:
        fields = {gap.field_name for gap in coverage_gaps()}
        self.assertIn("order_book", fields)
        self.assertTrue(all(provider.order_book is False for provider in PROVIDERS))

    def test_an_unknown_venue_raises(self) -> None:
        with self.assertRaises(KeyError):
            by_venue("venue.that.does.not.exist")


if __name__ == "__main__":
    unittest.main()
