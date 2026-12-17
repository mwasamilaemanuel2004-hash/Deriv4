"""The parquet reader must reject what would corrupt a backtest.

Fixtures are written here with pyarrow, so the tests need no network and no
downloaded data. Each case is a defect a real provider file has been seen to
carry: duplicated stamps, holes inside a session, an all-zero volume column
presented as traded volume, and a naive timestamp.
"""

import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from app.data.parquet_source import ColumnMap, ParquetRejected, VolumeKind, load_candles
from app.data.sources import SourceNotPermitted, Usage
from app.enums import MarketDivision

try:
    import pyarrow as pa
    import pyarrow.parquet as pq

    HAVE_PYARROW = True
except ImportError:  # pragma: no cover - the dependency is pinned in requirements
    HAVE_PYARROW = False

COLUMNS = ColumnMap(time="Time", open="Open", high="High", low="Low", close="Close", volume="Volume")
START = datetime(2024, 1, 1, tzinfo=UTC)


def write_bars(
    path: Path,
    rows: list[tuple[datetime, float, float, float, float, float]],
    *,
    naive: bool = False,
) -> Path:
    table = pa.table(
        {
            "Time": [row[0].replace(tzinfo=None) if naive else row[0] for row in rows],
            "Open": [row[1] for row in rows],
            "High": [row[2] for row in rows],
            "Low": [row[3] for row in rows],
            "Close": [row[4] for row in rows],
            "Volume": [int(row[5]) for row in rows],
        }
    )
    pq.write_table(table, path)
    return path


def bars(count: int, *, start: datetime = START, step_minutes: int = 60) -> list:
    rows = []
    for index in range(count):
        price = 1.10 + index * 0.001
        rows.append(
            (
                start + timedelta(minutes=step_minutes * index),
                price,
                price + 0.002,
                price - 0.002,
                price + 0.001,
                100 + index,
            )
        )
    return rows


@unittest.skipUnless(HAVE_PYARROW, "pyarrow is not installed")
class ParquetLoadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def load(self, path: Path, **overrides):
        options = {
            "source_id": "hf_yllvar_fx",
            "purpose": Usage.RESEARCH,
            "symbol": "EURUSD",
            "division": MarketDivision.FOREX,
            "timeframe": "H1",
            "interval_seconds": 3600.0,
            "columns": COLUMNS,
            "volume_kind": VolumeKind.TICK_COUNT,
        }
        options.update(overrides)
        return load_candles(path, **options)

    def test_a_clean_file_loads_and_reports_its_shape(self) -> None:
        path = write_bars(self.root / "clean.parquet", bars(40))
        series, report = self.load(path)

        self.assertEqual(len(series), 40)
        self.assertTrue(report.passed)
        self.assertEqual(report.duplicates, 0)
        self.assertEqual(report.gaps, 0)
        self.assertIs(report.volume_kind, VolumeKind.TICK_COUNT)
        self.assertEqual(series.source, "hf_yllvar_fx:clean.parquet")
        self.assertEqual(report.first_timestamp, START.timestamp())

    def test_a_duplicate_timestamp_is_dropped_and_reported(self) -> None:
        rows = bars(40)
        rows.insert(10, rows[9])
        path = write_bars(self.root / "dupe.parquet", rows)
        series, report = self.load(path)

        self.assertEqual(report.duplicates, 1)
        self.assertEqual(len(series), 40)
        self.assertFalse(report.passed)
        self.assertIn("duplicate timestamps", report.issues[0])

    def test_an_out_of_order_row_is_dropped_and_reported(self) -> None:
        rows = bars(40)
        rows[20], rows[25] = rows[25], rows[20]
        path = write_bars(self.root / "order.parquet", rows)
        series, report = self.load(path)

        self.assertGreaterEqual(report.out_of_order, 1)
        self.assertFalse(report.passed)
        self.assertEqual(len(series), 40 - report.out_of_order)

    def test_a_hole_inside_a_session_fails_the_gate(self) -> None:
        rows = bars(40)
        del rows[10:14]
        path = write_bars(self.root / "hole.parquet", rows)
        _, report = self.load(path, session_gap_seconds=3 * 86_400)

        self.assertEqual(report.gaps, 1)
        self.assertEqual(report.session_gaps, 0)
        self.assertFalse(report.passed)

    def test_a_weekend_closure_is_not_a_defect(self) -> None:
        friday = datetime(2024, 1, 5, tzinfo=UTC)
        rows = bars(20, start=friday)
        monday = bars(20, start=rows[-1][0] + timedelta(hours=50))
        path = write_bars(self.root / "weekend.parquet", rows + monday)
        _, report = self.load(path, session_gap_seconds=3 * 86_400)

        self.assertEqual(report.gaps, 0)
        self.assertEqual(report.session_gaps, 1)
        self.assertTrue(report.passed)

    def test_a_declared_holiday_explains_a_gap_on_a_weekday(self) -> None:
        rows = bars(20, start=datetime(2024, 1, 1, tzinfo=UTC))
        after = bars(20, start=rows[-1][0] + timedelta(hours=50))
        path = write_bars(self.root / "holiday.parquet", rows + after)

        _, strict = self.load(path)
        self.assertEqual(strict.gaps, 1)

        _, declared = self.load(path, holidays=frozenset({date(2024, 1, 2)}))
        self.assertEqual(declared.gaps, 0)
        self.assertEqual(declared.session_gaps, 1)

    def test_a_gap_longer_than_the_declared_closure_is_still_a_defect(self) -> None:
        rows = bars(20, start=datetime(2024, 1, 5, tzinfo=UTC))
        late = bars(20, start=rows[-1][0] + timedelta(days=12))
        path = write_bars(self.root / "longgap.parquet", rows + late)

        _, report = self.load(path, session_gap_seconds=3 * 86_400)
        self.assertEqual(report.gaps, 1)

    def test_zero_volume_labelled_as_traded_becomes_unavailable(self) -> None:
        rows = [(row[0], row[1], row[2], row[3], row[4], 0) for row in bars(40)]
        path = write_bars(self.root / "zerovol.parquet", rows)
        _, report = self.load(path, volume_kind=VolumeKind.TRADED)

        self.assertIs(report.volume_kind, VolumeKind.UNAVAILABLE)
        self.assertIn("not as traded volume", report.issues[0])

    def test_zero_volume_labelled_as_tick_count_keeps_its_label(self) -> None:
        rows = [(row[0], row[1], row[2], row[3], row[4], 0) for row in bars(40)]
        path = write_bars(self.root / "zerotick.parquet", rows)
        _, report = self.load(path)

        self.assertIs(report.volume_kind, VolumeKind.TICK_COUNT)

    def test_a_naive_timestamp_needs_an_explicit_timezone(self) -> None:
        path = write_bars(self.root / "naive.parquet", bars(40), naive=True)

        with self.assertRaises(ParquetRejected) as raised:
            self.load(path)
        self.assertIn("assume_timezone", str(raised.exception))

        series, _ = self.load(path, assume_timezone="UTC")
        self.assertEqual(len(series), 40)

    def test_a_missing_column_names_what_is_available(self) -> None:
        path = write_bars(self.root / "narrow.parquet", bars(40))
        columns = ColumnMap(time="Time", open="Open", high="High", low="Low", close="VWAP", volume="Volume")

        with self.assertRaises(ParquetRejected) as raised:
            self.load(path, columns=columns)
        self.assertIn("VWAP", str(raised.exception))
        self.assertIn("Close", str(raised.exception))

    def test_a_bar_that_breaks_its_own_range_is_refused(self) -> None:
        rows = bars(40)
        rows[5] = (rows[5][0], rows[5][1], rows[5][1] - 0.01, rows[5][3], rows[5][4], rows[5][5])
        path = write_bars(self.root / "badohlc.parquet", rows)

        with self.assertRaises(ParquetRejected) as raised:
            self.load(path)
        self.assertIn("candle invariants", str(raised.exception))

    def test_too_many_bars_is_refused_rather_than_truncated(self) -> None:
        path = write_bars(self.root / "long.parquet", bars(40))
        with self.assertRaises(ParquetRejected) as raised:
            self.load(path, max_bars=10)
        self.assertIn("raise max_bars", str(raised.exception))

    def test_a_licence_that_forbids_the_purpose_stops_the_read(self) -> None:
        path = write_bars(self.root / "licensed.parquet", bars(40))
        with self.assertRaises(SourceNotPermitted):
            self.load(path, source_id="hf_garyliuwen_syncster", purpose=Usage.DECISION)

    def test_a_volume_kind_without_a_volume_column_is_refused(self) -> None:
        path = write_bars(self.root / "novol.parquet", bars(40))
        columns = ColumnMap(time="Time", open="Open", high="High", low="Low", close="Close")
        with self.assertRaises(ParquetRejected):
            self.load(path, columns=columns, volume_kind=VolumeKind.TRADED)


@unittest.skipUnless(HAVE_PYARROW, "pyarrow is not installed")
class RealDataShapeTests(unittest.TestCase):
    """The reader feeds the existing engine, including its annualisation."""

    def test_a_loaded_file_can_be_evaluated_with_intraday_annualisation(self) -> None:
        from app.research.backtest import CostModel, ValidationPolicy, evaluate
        from app.research.strategies import build_spec

        with tempfile.TemporaryDirectory() as directory:
            path = write_bars(Path(directory) / "h1.parquet", bars(600, step_minutes=60))
            series, _ = load_candles(
                path,
                source_id="hf_yllvar_fx",
                purpose=Usage.RESEARCH,
                symbol="EURUSD",
                division=MarketDivision.FOREX,
                timeframe="H1",
                interval_seconds=3600.0,
                columns=COLUMNS,
                volume_kind=VolumeKind.TICK_COUNT,
            )

        proof = evaluate(
            series.as_price_series(),
            build_spec("trend.sma_cross"),
            costs=CostModel(spread_bps=2.5, slippage_bps=1.0),
            policy=ValidationPolicy(),
            bars_per_year=6048.0,
        )
        self.assertEqual(proof.bars_per_year, 6048.0)
        self.assertEqual(proof.as_dict()["bars_per_year"], 6048.0)
        self.assertEqual(proof.sample_size, 600)


class IngestionPayloadTests(unittest.TestCase):
    """A datetime provider stamp must survive the JSON payload column.

    The HF forex files carry timezone-aware datetimes in their time column, so the
    first real ingestion hit ``Object of type datetime is not JSON serializable``.
    The value is kept for audit as ISO-8601 rather than dropped.
    """

    def setUp(self) -> None:
        from app.data import datasets

        self.datasets = datasets

    def test_a_datetime_provider_stamp_is_serialised_not_dropped(self) -> None:
        stamp = datetime(2024, 1, 1, tzinfo=UTC)
        self.assertEqual(self.datasets._jsonable(stamp), "2024-01-01T00:00:00+00:00")
        self.assertEqual(self.datasets._jsonable(date(2024, 1, 1)), "2024-01-01")

    def test_a_numeric_stamp_is_untouched(self) -> None:
        self.assertEqual(self.datasets._jsonable(1_700_000_000.0), 1_700_000_000.0)

    def test_the_payload_holds_iso_strings_for_datetime_stamps(self) -> None:
        from app.research.series import Candle, CandleSeries

        candles = tuple(
            Candle(
                start=1_700_000_000.0 + index * 86_400,
                open=1.1,
                high=1.2,
                low=1.0,
                close=1.15,
                volume=10.0,
                provider_timestamp=datetime(2024, 1, 1, tzinfo=UTC) + timedelta(days=index),
            )
            for index in range(40)
        )
        series = CandleSeries(
            symbol="EURUSD",
            division="forex",
            source="hf_yllvar_fx",
            timeframe="D1",
            interval_seconds=86_400.0,
            candles=candles,
        )
        payload = self.datasets._payload(series.as_price_series(), series)
        self.assertEqual(payload["provider_timestamps"][0], "2024-01-01T00:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
