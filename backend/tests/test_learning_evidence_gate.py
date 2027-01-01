"""Dataset evidence gate tests for learning and drift workers."""

from __future__ import annotations

import unittest

import support  # noqa: F401
from types import SimpleNamespace

from app.data import datasets
from app.research.series import PriceSeries
from app.workers.handlers import _dataset_evidence_error


class DatasetEvidenceGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.row = SimpleNamespace(
            status="verified",
            content_hash="",
            lineage={"source": "fixture.provider"},
            quality={"passed": True},
            payload={},
        )
        self.series = PriceSeries(
            symbol="BTCUSD",
            division="crypto",
            source="fixture.provider",
            prices=tuple(float(value) for value in range(100, 132)),
            timestamps=tuple(float(value) for value in range(1, 33)),
        )
        self.row.content_hash = datasets.content_hash(self.series)

    def test_accepts_verified_dataset_with_matching_lineage(self) -> None:
        self.assertIsNone(_dataset_evidence_error(self.row, self.series, division="crypto", symbol="BTCUSD"))

    def test_rejects_non_verified_dataset(self) -> None:
        self.row.status = "partial"
        self.assertIn(
            "expected verified",
            _dataset_evidence_error(self.row, self.series, division="crypto", symbol="BTCUSD") or "",
        )

    def test_rejects_verified_label_without_passing_quality_report(self) -> None:
        self.row.quality = {"passed": False}
        self.assertIn(
            "quality report",
            _dataset_evidence_error(self.row, self.series, division="crypto", symbol="BTCUSD") or "",
        )

    def test_rejects_missing_or_malformed_hash(self) -> None:
        self.row.content_hash = "not-a-hash"
        self.assertIn(
            "hash",
            _dataset_evidence_error(self.row, self.series, division="crypto", symbol="BTCUSD") or "",
        )

    def test_rejects_hash_that_does_not_match_stored_observations(self) -> None:
        self.row.content_hash = "b" * 64
        self.assertIn(
            "does not match",
            _dataset_evidence_error(self.row, self.series, division="crypto", symbol="BTCUSD") or "",
        )

    def test_rejects_missing_or_mismatched_source_lineage(self) -> None:
        self.row.lineage = {"source": "other.provider"}
        self.assertIn(
            "lineage",
            _dataset_evidence_error(self.row, self.series, division="crypto", symbol="BTCUSD") or "",
        )

    def test_rejects_cross_symbol_or_division_series(self) -> None:
        self.assertIn(
            "symbol",
            _dataset_evidence_error(self.row, self.series, division="crypto", symbol="ETHUSD") or "",
        )
        self.assertIn(
            "division",
            _dataset_evidence_error(self.row, self.series, division="forex", symbol="BTCUSD") or "",
        )


if __name__ == "__main__":
    unittest.main()
