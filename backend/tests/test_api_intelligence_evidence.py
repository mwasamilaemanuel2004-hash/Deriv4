"""Evaluation API must expose the dataset provenance attached by workers."""

from __future__ import annotations

import unittest

import support  # noqa: F401
from datetime import UTC, datetime
from types import SimpleNamespace

from app.api.intelligence import _evaluation_row


class EvaluationEvidenceApiTests(unittest.TestCase):
    def test_returns_dataset_lineage_and_freshness_evidence(self) -> None:
        evidence = {
            "source": "official.provider",
            "dataset_status": "verified",
            "dataset_retrieved_at": "2027-01-01T10:00:00+00:00",
            "dataset_lineage": {"source": "official.provider", "parent_version_id": 4},
            "dataset_quality": {"passed": True, "gaps": 0},
        }
        row = SimpleNamespace(
            id=9,
            strategy_key="trend.sma_cross",
            fingerprint="f" * 32,
            division="forex",
            symbol="EURUSD",
            dataset_version=7,
            dataset_hash="a" * 64,
            sample_size=100,
            status="tested",
            in_sample_return=0.02,
            out_of_sample_return=0.01,
            walk_forward_positive=0.75,
            trades=12,
            gates={"lookahead": {"passed": True}},
            reasons={},
            evidence=evidence,
            created_at=datetime(2027, 1, 1, tzinfo=UTC),
        )
        result = _evaluation_row(row)
        self.assertEqual(result["dataset_version"], 7)
        self.assertEqual(result["dataset_hash"], "a" * 64)
        self.assertEqual(result["evidence"], evidence)


if __name__ == "__main__":
    unittest.main()
