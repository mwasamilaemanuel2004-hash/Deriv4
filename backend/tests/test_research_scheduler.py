import asyncio
import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.models import AutomationJob, MarketBehaviourProfile, PatternDiscovery
from app.research.datafeed import DataUnavailable, SeriesRequest
from app.research.scheduler import (
    LabJob,
    default_jobs,
    due_jobs,
    is_due,
    next_run_at,
    run_lab_cycle,
)
from app.research.series import PriceSeries


def prices(count: int = 200) -> list[float]:
    return [1000.0 + 3.0 * ((index * 29) % 13) / 13.0 + index * 0.2 for index in range(count)]


class FakeSource:
    """Test double for an external market feed; no network in unit tests."""

    name = "test.fake"

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def fetch(self, request: SeriesRequest) -> PriceSeries:
        self.calls += 1
        if self.fail:
            raise DataUnavailable("feed unavailable in this test")
        values = prices(max(request.count, 200))
        return PriceSeries(
            symbol=request.symbol,
            division=request.division,
            source=self.name,
            prices=tuple(values),
        )


class ScheduleTests(unittest.TestCase):
    def test_due_logic(self) -> None:
        job = LabJob(name="lab", division="deriv", symbol="R_100", cadence_minutes=60)
        now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        self.assertTrue(is_due(job, None, now))
        self.assertFalse(is_due(job, now - timedelta(minutes=30), now))
        self.assertTrue(is_due(job, now - timedelta(minutes=61), now))

    def test_next_run_never_goes_backwards(self) -> None:
        job = LabJob(name="lab", division="deriv", symbol="R_100", cadence_minutes=60)
        now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        self.assertEqual(next_run_at(job, None, now), now)
        self.assertEqual(next_run_at(job, now, now), now + timedelta(minutes=60))

    def test_due_jobs_filters_by_cadence(self) -> None:
        jobs = (
            LabJob(name="a", division="deriv", symbol="R_100"),
            LabJob(name="b", division="deriv", symbol="R_50"),
        )
        now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        last_runs = {"a": now - timedelta(minutes=5), "b": None}
        self.assertEqual([job.name for job in due_jobs(jobs, last_runs, now)], ["b"])

    def test_default_jobs_are_deriv_only(self) -> None:
        self.assertTrue(default_jobs())
        self.assertEqual({job.division for job in default_jobs()}, {"deriv"})

    def test_invalid_job_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            LabJob(name="bad", division="nope", symbol="X")
        with self.assertRaises(ValueError):
            LabJob(name="bad", division="deriv", symbol="X", cadence_minutes=0)


class LabCycleTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def run_cycle(self, job: LabJob, source: FakeSource):
        with SessionLocal() as db:
            return asyncio.run(run_lab_cycle(db, job, source=source))

    def test_completed_cycle_records_profile_patterns_and_job_state(self) -> None:
        job = default_jobs()[0]
        outcome = self.run_cycle(job, FakeSource())
        self.assertEqual(outcome.status, "completed")
        self.assertGreaterEqual(outcome.series_bars, 200)
        self.assertEqual(outcome.detail["source"], "test.fake")
        with SessionLocal() as db:
            profiles = db.query(MarketBehaviourProfile).all()
            discoveries = db.query(PatternDiscovery).all()
            row = db.query(AutomationJob).filter(AutomationJob.name == job.name).one()
            self.assertEqual(len(profiles), 1)
            self.assertTrue(discoveries)
            self.assertEqual(row.kind, "research.lab")
            self.assertEqual(row.status, "succeeded")
            self.assertIsNotNone(row.last_run_at)
            self.assertGreater(row.next_run_at, row.last_run_at)
            self.assertEqual(row.payload["last_outcome"]["status"], "completed")

    def test_missing_data_is_skipped_and_writes_nothing(self) -> None:
        job = default_jobs()[0]
        outcome = self.run_cycle(job, FakeSource(fail=True))
        self.assertEqual(outcome.status, "skipped_no_data")
        self.assertIn("feed unavailable", str(outcome.detail["reason"]))
        with SessionLocal() as db:
            self.assertEqual(db.query(MarketBehaviourProfile).count(), 0)
            self.assertEqual(db.query(PatternDiscovery).count(), 0)
            row = db.query(AutomationJob).filter(AutomationJob.name == job.name).one()
            self.assertEqual(row.status, "skipped")
            self.assertEqual(row.payload["last_outcome"]["status"], "skipped_no_data")

    def test_division_without_adapter_is_skipped_with_a_reason(self) -> None:
        job = LabJob(name="forex-lab", division="forex", symbol="EURUSD")
        with SessionLocal() as db:
            outcome = asyncio.run(run_lab_cycle(db, job))
        self.assertEqual(outcome.status, "skipped_no_data")
        self.assertIn("no market data adapter", str(outcome.detail["reason"]))

    def test_cycle_is_idempotent_on_the_job_row(self) -> None:
        job = default_jobs()[0]
        self.run_cycle(job, FakeSource())
        self.run_cycle(job, FakeSource())
        with SessionLocal() as db:
            rows = db.query(AutomationJob).filter(AutomationJob.name == job.name).all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(db.query(MarketBehaviourProfile).count(), 2)


if __name__ == "__main__":
    unittest.main()
