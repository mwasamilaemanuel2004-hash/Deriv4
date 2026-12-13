"""Priority ordering, leases and retention in the worker runtime."""

import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.enums import JobStatus
from app.models import AutomationJob, JobRun
from app.workers import runtime

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class OkHandler:
    kind = "test.ok"

    async def run(self, session, job, payload):
        return runtime.HandlerResult(status="succeeded")


def config(**overrides) -> runtime.WorkerConfig:
    defaults = {
        "worker_id": "test-worker",
        "max_attempts": 3,
        "base_backoff_seconds": 1.0,
        "max_backoff_seconds": 10.0,
        "timeout_seconds": 5.0,
        "stale_run_seconds": 600.0,
        "heartbeat_stale_seconds": 30.0,
        "lease_seconds": 60.0,
        "retention_days": 30,
    }
    defaults.update(overrides)
    return runtime.WorkerConfig(**defaults)


def utc(value):
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class PriorityTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_lower_priority_number_is_claimed_first(self) -> None:
        with SessionLocal() as session:
            runtime.enqueue(session, name="low", kind="test.ok", priority=90, now=NOW)
            runtime.enqueue(session, name="high", kind="test.ok", priority=10, now=NOW)
            runtime.enqueue(session, name="mid", kind="test.ok", priority=50, now=NOW)
            claimed = []
            for _ in range(3):
                job = runtime.claim_next_job(session, NOW, worker_id="w1")
                assert job is not None
                claimed.append(job.name)
                job.status = JobStatus.SUCCEEDED.value
                job.next_run_at = NOW + timedelta(hours=1)
                session.commit()
        self.assertEqual(claimed, ["high", "mid", "low"])

    def test_claim_records_the_worker_and_a_lease(self) -> None:
        with SessionLocal() as session:
            runtime.enqueue(session, name="leased", kind="test.ok", now=NOW)
            job = runtime.claim_next_job(session, NOW, worker_id="w1", lease_seconds=120)
            assert job is not None
            self.assertEqual(job.claimed_by, "w1")
            self.assertEqual(utc(job.lease_expires_at), NOW + timedelta(seconds=120))

    def test_expired_lease_is_failed_and_rearmed(self) -> None:
        with SessionLocal() as session:
            job = runtime.enqueue(session, name="orphan", kind="test.ok", now=NOW)
            job_id = job.id
            claimed = runtime.claim_next_job(session, NOW, worker_id="dead-worker", lease_seconds=30)
            assert claimed is not None
            session.add(
                JobRun(
                    job_id=job_id,
                    job_name="orphan",
                    kind="test.ok",
                    attempt=1,
                    status=JobStatus.RUNNING.value,
                    worker_id="dead-worker",
                    started_at=NOW,
                )
            )
            session.commit()

            later = NOW + timedelta(minutes=10)
            self.assertEqual(runtime.recover_expired_leases(session, later), 1)

            refreshed = session.get(AutomationJob, job_id)
            assert refreshed is not None
            self.assertEqual(refreshed.status, JobStatus.FAILED.value)
            self.assertIsNone(refreshed.claimed_by)
            self.assertIsNone(refreshed.lease_expires_at)
            self.assertEqual(utc(refreshed.next_run_at), later)
            run = session.query(JobRun).filter(JobRun.job_id == job_id).one()
            self.assertEqual(run.status, JobStatus.FAILED.value)
            self.assertIn("lease expired", run.error or "")

    def test_live_lease_is_not_reclaimed(self) -> None:
        with SessionLocal() as session:
            runtime.enqueue(session, name="healthy", kind="test.ok", now=NOW)
            runtime.claim_next_job(session, NOW, worker_id="w1", lease_seconds=600)
            self.assertEqual(runtime.recover_expired_leases(session, NOW + timedelta(seconds=30)), 0)

    def test_prune_history_keeps_recent_runs(self) -> None:
        with SessionLocal() as session:
            job = runtime.enqueue(session, name="history", kind="test.ok", now=NOW - timedelta(days=90))
            session.add(
                JobRun(
                    job_id=job.id,
                    job_name="history",
                    kind="test.ok",
                    attempt=1,
                    status=JobStatus.SUCCEEDED.value,
                    worker_id="w1",
                    started_at=NOW - timedelta(days=90),
                    finished_at=NOW - timedelta(days=90),
                )
            )
            session.add(
                JobRun(
                    job_id=job.id,
                    job_name="history",
                    kind="test.ok",
                    attempt=2,
                    status=JobStatus.SUCCEEDED.value,
                    worker_id="w1",
                    started_at=NOW - timedelta(days=1),
                    finished_at=NOW - timedelta(days=1),
                )
            )
            session.commit()
            self.assertEqual(runtime.prune_history(session, NOW, retention_days=30), 1)
            self.assertEqual(session.query(JobRun).count(), 1)

    def test_prune_history_keeps_running_rows(self) -> None:
        with SessionLocal() as session:
            job = runtime.enqueue(session, name="running", kind="test.ok", now=NOW - timedelta(days=90))
            session.add(
                JobRun(
                    job_id=job.id,
                    job_name="running",
                    kind="test.ok",
                    attempt=1,
                    status=JobStatus.RUNNING.value,
                    worker_id="w1",
                    started_at=NOW - timedelta(days=90),
                )
            )
            session.commit()
            self.assertEqual(runtime.prune_history(session, NOW, retention_days=30), 0)
            self.assertEqual(session.query(JobRun).count(), 1)

    def test_worker_claims_in_priority_order_end_to_end(self) -> None:
        import asyncio

        with SessionLocal() as session:
            runtime.enqueue(session, name="background", kind="test.ok", priority=80, now=NOW)
            runtime.enqueue(session, name="urgent", kind="test.ok", priority=1, now=NOW)
            registry = runtime.HandlerRegistry([OkHandler()])
            runs = asyncio.run(runtime.run_until_idle(session, registry=registry, config=config()))
        self.assertEqual([run.job_name for run in runs], ["urgent", "background"])


if __name__ == "__main__":
    unittest.main()
