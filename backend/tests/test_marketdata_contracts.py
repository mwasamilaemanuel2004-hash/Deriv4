"""Market data contract and validation tests.

Each test constructs the defect on purpose. A validator that passes everything is worse than
no validator, so the suite asserts rejections as carefully as acceptances.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from app.marketdata.contracts import (
    Bar,
    BookLevel,
    BookSnapshot,
    MarketDataError,
    Provenance,
    SourceKind,
    Timeframe,
)
from app.marketdata.validate import (
    look_ahead_violations,
    stale_bars,
    usable_for_evaluation,
    validate_bars,
)

BASE = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)


def provenance(kind: SourceKind = SourceKind.PUBLIC_API, provider: str = "deriv") -> Provenance:
    return Provenance(provider=provider, retrieved_at=BASE + timedelta(hours=2), source_kind=kind)


def make_bars(
    count: int = 60,
    *,
    start: int = 0,
    volume: float = 10.0,
    gap_at: int | None = None,
    volume_spike: bool = False,
) -> list[Bar]:
    bars: list[Bar] = []
    for index in range(count):
        offset = index if gap_at is None or index < gap_at else index + 3
        opened = BASE + timedelta(minutes=start + offset)
        bars.append(
            Bar(
                symbol="R_100",
                timeframe=Timeframe.M1,
                open_time=opened,
                close_time=opened + timedelta(minutes=1),
                open=100.0 + index,
                high=101.0 + index,
                low=99.0 + index,
                close=100.5 + index,
                volume=volume * 500 if volume_spike and index == count // 2 else volume,
                provenance=provenance(),
                trades=3,
            )
        )
    return bars


class ContractTests(unittest.TestCase):
    def test_a_naive_timestamp_is_refused(self) -> None:
        with self.assertRaises(MarketDataError):
            Provenance(provider="deriv", retrieved_at=datetime(2026, 1, 1))

    def test_an_unnamed_provider_is_refused(self) -> None:
        with self.assertRaises(MarketDataError):
            Provenance(provider="  ", retrieved_at=BASE)

    def test_a_misaligned_close_time_is_refused(self) -> None:
        with self.assertRaises(MarketDataError):
            Bar(
                symbol="R_100",
                timeframe=Timeframe.M5,
                open_time=BASE,
                close_time=BASE + timedelta(minutes=1),
                open=1,
                high=2,
                low=0.5,
                close=1.5,
                volume=1,
                provenance=provenance(),
            )

    def test_impossible_ohlc_is_refused(self) -> None:
        with self.assertRaises(MarketDataError):
            Bar(
                symbol="R_100",
                timeframe=Timeframe.M1,
                open_time=BASE,
                close_time=BASE + timedelta(minutes=1),
                open=10.0,
                high=9.5,
                low=9.0,
                close=9.8,
                volume=1,
                provenance=provenance(),
            )

    def test_a_crossed_book_is_refused(self) -> None:
        with self.assertRaises(MarketDataError):
            BookSnapshot(
                symbol="BTCUSD",
                taken_at=BASE,
                bids=(BookLevel(100.0, 1.0),),
                asks=(BookLevel(99.0, 1.0),),
            )

    def test_book_metrics_are_computed(self) -> None:
        book = BookSnapshot(
            symbol="BTCUSD",
            taken_at=BASE,
            bids=(BookLevel(100.0, 3.0),),
            asks=(BookLevel(100.5, 1.0),),
        )
        self.assertAlmostEqual(book.spread, 0.5)
        self.assertAlmostEqual(book.imbalance, 0.5)


class ValidationTests(unittest.TestCase):
    def test_a_clean_series_passes(self) -> None:
        report = validate_bars(make_bars())
        self.assertTrue(report.passed, report.as_dict())
        self.assertEqual(report.rows, 60)

    def test_a_gap_is_named(self) -> None:
        report = validate_bars(make_bars(gap_at=30))
        self.assertIn("GAP", report.codes())

    def test_duplicates_are_counted(self) -> None:
        bars = make_bars()
        report = validate_bars(bars + [bars[5]])
        self.assertIn("DUPLICATE", report.codes())

    def test_out_of_order_rows_are_flagged(self) -> None:
        bars = make_bars()
        bars[10], bars[11] = bars[11], bars[10]
        self.assertIn("OUT_OF_ORDER", validate_bars(bars).codes())

    def test_abnormal_volume_is_flagged_not_corrected(self) -> None:
        report = validate_bars(make_bars(volume_spike=True))
        self.assertIn("ABNORMAL_VOLUME", report.codes())
        self.assertAlmostEqual(report.metrics["volume_z_max"] > 8.0, True)

    def test_a_partial_dataset_is_named(self) -> None:
        report = validate_bars(make_bars(40), expected_rows=60)
        self.assertIn("PARTIAL_DATASET", report.codes())

    def test_an_empty_series_is_refused(self) -> None:
        self.assertEqual(validate_bars([]).codes(), ("EMPTY",))

    def test_mixed_symbols_are_refused(self) -> None:
        bars = make_bars(30)
        other = make_bars(30)
        other = [
            Bar(
                symbol="R_75",
                timeframe=bar.timeframe,
                open_time=bar.open_time,
                close_time=bar.close_time,
                open=bar.open,
                high=bar.high,
                low=bar.low,
                close=bar.close,
                volume=bar.volume,
                provenance=bar.provenance,
            )
            for bar in other
        ]
        self.assertIn("MIXED_SERIES", validate_bars(bars + other).codes())


class LookAheadTests(unittest.TestCase):
    def test_a_bar_closing_after_the_decision_is_a_leak(self) -> None:
        bars = make_bars(10)
        leaks = look_ahead_violations(bars, decision_time=bars[4].open_time)
        self.assertEqual(len(leaks), 6)

    def test_nothing_leaks_when_the_decision_is_the_last_close(self) -> None:
        bars = make_bars(10)
        self.assertEqual(look_ahead_violations(bars, decision_time=bars[-1].close_time), [])


class StalenessTests(unittest.TestCase):
    def test_a_series_older_than_two_bars_is_stale(self) -> None:
        bars = make_bars(10)
        now = bars[-1].close_time + timedelta(minutes=3)
        self.assertTrue(stale_bars(bars, now=now))
        self.assertFalse(stale_bars(bars, now=bars[-1].close_time + timedelta(minutes=1)))


class EvaluationGateTests(unittest.TestCase):
    def test_a_verified_series_may_be_evaluated(self) -> None:
        allowed, reasons = usable_for_evaluation(make_bars())
        self.assertTrue(allowed, reasons)

    def test_a_fixture_may_not(self) -> None:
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
                provenance=provenance(SourceKind.FIXTURE, "pytest"),
            )
            for bar in make_bars()
        ]
        allowed, reasons = usable_for_evaluation(bars)
        self.assertFalse(allowed)
        self.assertIn("FIXTURE_SOURCE", reasons)


if __name__ == "__main__":
    unittest.main()
