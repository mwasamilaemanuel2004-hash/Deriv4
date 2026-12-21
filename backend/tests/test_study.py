"""The real-data study: provenance, three answers, and the honesty of the capital curve.

The series here is a **fixture**, generated deterministically inside the test. It is not
market data and the tests never present it as such; it exists so the arithmetic can be
checked without a network. The provenance field in every report names the fixture as its
source, which is the same discipline a real run follows.
"""

import math
import random
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa
import pyarrow.parquet as pq

import support  # noqa: F401  (must be imported before app modules)

from app.data.archive import ArchiveFile
from app.data.parquet_source import ColumnMap
from app.enums import MarketDivision
from app.research.backtest import CostModel
from app.research.series import PriceSeries
from app.research.study import (
    Provenance,
    StudyError,
    StudyRequest,
    run_study,
    run_study_on_series,
)
from app.research.strategies import StrategySpec

COLUMNS = ColumnMap(time="Time", open="Open", high="High", low="Low", close="Close", volume="Volume")
TREND = StrategySpec(key="trend-8-24", family="trend", params={"fast": 8, "slow": 24})
REVERSION = StrategySpec(key="meanrev-20", family="mean_reversion", params={"lookback": 20})


def _fixture(kind: str = "trend", bars: int = 3_000, seed: int = 7) -> PriceSeries:
    """A deterministic fixture series. Not market data."""
    rng = random.Random(seed)
    prices = [100.0]
    for index in range(1, bars):
        if kind == "trend":
            step = 0.0008 + rng.gauss(0, 0.003)
        elif kind == "cycle":
            step = 0.0015 * math.cos(2 * math.pi * index / 200) + rng.gauss(0, 0.002)
        else:
            step = rng.gauss(0, 0.005)
        prices.append(max(1.0, prices[-1] * (1 + step)))
    return PriceSeries(
        symbol="FIXTURE",
        division="crypto",
        source="fixture:generated-in-test",
        prices=tuple(prices),
        timestamps=tuple(1_600_000_000.0 + 3_600.0 * index for index in range(bars)),
    )


def _request(**overrides: object) -> StudyRequest:
    values: dict[str, object] = {
        "source_id": "fixture",
        "relative_path": "fixture",
        "symbol": "FIXTURE",
        "division": MarketDivision.CRYPTO,
        "timeframe": "1h",
        "interval_seconds": 3_600.0,
        "columns": COLUMNS,
        "strategies": (TREND, REVERSION),
        "costs": CostModel(),
        "capitals": (100.0, 1_000.0, 10_000.0),
        "min_notional": 500.0,
        "bars_per_year": 8_760.0,
    }
    values.update(overrides)
    return StudyRequest(**values)  # type: ignore[arg-type]


def _provenance() -> Provenance:
    return Provenance(
        kind="live",
        source_id="fixture",
        provider="test fixture",
        licence="test fixture, not market data",
        licence_url="",
        url="",
        fetched_at=datetime(2026, 12, 21, tzinfo=UTC),
    )


class RequestValidationTests(unittest.TestCase):
    def test_a_study_needs_a_strategy(self) -> None:
        with self.assertRaises(StudyError):
            _request(strategies=())

    def test_capitals_must_be_positive(self) -> None:
        with self.assertRaises(StudyError):
            _request(capitals=(0.0, 100.0))


class StudyReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.report = run_study_on_series(_request(), _fixture(), _provenance())

    def test_provenance_is_reported_and_a_live_series_has_no_hash(self) -> None:
        payload = self.report.as_dict()["source"]
        self.assertEqual(payload["kind"], "live")
        self.assertIsNone(payload["sha256"])
        self.assertEqual(payload["licence"], "test fixture, not market data")

    def test_every_strategy_gets_a_real_verdict(self) -> None:
        self.assertEqual(len(self.report.strategies), 2)
        for outcome in self.report.strategies:
            self.assertIn(outcome.status, {"validated", "tested", "rejected"})
            self.assertIn("net_profit", outcome.out_of_sample)
        rejected = [item for item in self.report.strategies if item.status == "rejected"]
        self.assertTrue(rejected, "the reversion rule loses on a trending fixture and must be rejected")

    def test_a_rejection_is_named_in_failures_with_its_reason(self) -> None:
        joined = " ".join(self.report.failures)
        self.assertIn("meanrev-20", joined)
        self.assertTrue(any("not positive" in failure for failure in self.report.failures))

    def test_the_data_track_reports_accuracy_log_loss_and_the_margin(self) -> None:
        track = self.report.data_track
        self.assertEqual(track.status, "trained")
        for key in ("accuracy", "log_loss", "base_rate"):
            self.assertIn(key, track.test)
        self.assertIsInstance(track.informative, bool)
        self.assertIsNotNone(track.log_loss_margin)


class CapitalCurveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.report = run_study_on_series(_request(), _fixture(), _provenance())

    def test_returns_are_identical_at_every_capital(self) -> None:
        returns = {point.net_return_pct for point in self.report.capital_curve}
        self.assertEqual(len(returns), 1, "a proportional cost model must be size invariant")

    def test_executability_follows_the_venue_minimum(self) -> None:
        by_capital = {point.capital: point for point in self.report.capital_curve}
        self.assertFalse(by_capital[100.0].executable)
        self.assertIn("below", by_capital[100.0].reason)
        self.assertTrue(by_capital[1_000.0].executable)
        self.assertIn("clears", by_capital[1_000.0].reason)

    def test_without_a_minimum_executability_is_not_claimed(self) -> None:
        report = run_study_on_series(_request(min_notional=None), _fixture(), _provenance())
        self.assertTrue(all(point.executable is None for point in report.capital_curve))

    def test_market_impact_is_declared_unmodelled(self) -> None:
        payload = self.report.as_dict()["capital_curve"]
        self.assertFalse(payload["market_impact_modelled"])
        self.assertTrue(payload["size_invariant_returns"])
        self.assertIn("no traded volume", payload["note"])


class ArchiveWiringTests(unittest.TestCase):
    def test_run_study_reads_a_real_parquet_and_records_the_file_hash(self) -> None:
        series = _fixture(bars=1_200)
        base = 1_600_000_000
        table = pa.table(
            {
                "Time": pa.array(
                    [datetime.fromtimestamp(base + 3_600 * i, UTC) for i in range(len(series))],
                    type=pa.timestamp("ns", tz="UTC"),
                ),
                "Open": pa.array(series.prices, type=pa.float64()),
                "High": pa.array(series.prices, type=pa.float64()),
                "Low": pa.array(series.prices, type=pa.float64()),
                "Close": pa.array(series.prices, type=pa.float64()),
                "Volume": pa.array([1] * len(series), type=pa.int64()),
            }
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "fixture.parquet"
            pq.write_table(table, path)
            archive = ArchiveFile(
                source_id="hf_yllvar_fx",
                provider="Yllvar (HistData-derived)",
                licence="CC-BY-4.0",
                licence_url="https://creativecommons.org/licenses/by/4.0/",
                url="https://example.invalid/fixture.parquet",
                path=path,
                size_bytes=path.stat().st_size,
                sha256="0" * 64,
                downloaded_at=datetime(2026, 12, 21, tzinfo=UTC),
                cached=True,
            )
            from app.research import study as module

            original = module.fetch
            module.fetch = lambda *args, **kwargs: archive  # type: ignore[assignment]
            try:
                report = run_study(
                    _request(
                        source_id="hf_yllvar_fx",
                        relative_path="EURUSD/EURUSD_H1.parquet",
                        strategies=(TREND,),
                        capitals=(1_000.0,),
                        min_notional=500.0,
                    ),
                    now=datetime(2026, 12, 21, tzinfo=UTC),
                )
            finally:
                module.fetch = original  # type: ignore[assignment]

        payload = report.as_dict()
        self.assertEqual(payload["source"]["kind"], "archive")
        self.assertEqual(payload["source"]["sha256"], "0" * 64)
        self.assertEqual(payload["bars"], 1_200)
        self.assertIsNotNone(payload["load"])
        self.assertTrue(payload["load"]["passed"])


if __name__ == "__main__":
    unittest.main()
