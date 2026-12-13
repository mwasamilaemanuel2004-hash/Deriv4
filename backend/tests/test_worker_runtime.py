import asyncio
import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.enums import JobStatus
from app.models import AutomationJob, JobRun, WorkerHeartbeat
from app.workers import runtime

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


class OkHandler:
    kind = "test.ok"

    def __init__(self) -> None:
        self.calls = 0

    async def run(self, session, job, payload):
        self.calls += 1
        return runtime.HandlerResult(status="succeeded", detail={"calls": self.calls})


class SkipHandler:
    kind = "test.skip"

    async def run(self, session, job, payload):
        return runtime.HandlerResult(status="skipped", detail={"reason": "no data"})


class FailHandler:
    kind = "test.fail"

    async def run(self, session, job, payload):
        raise RuntimeError("boom")


class SlowHandler:
    kind = "test.slow"

    async def run(self, session, job, payload):
        await asyncio.sleep(5)
        return runtime.HandlerResult(status="succeeded")


def registry(*handlers) -> runtime.HandlerRegistry:
    return runtime.HandlerRegistry(list(handlers))


def config(**overrides) -> runtime.WorkerConfig:
    defaults = {
        "worker_id": "test-worker",
        "max_attempts": 3,
        "base_backoff_seconds": 2.0,
        "max_backoff_seconds": 60.0,
        "timeout_seconds": 5.0,
        "stale_run_seconds": 600.0,
        "heartbeat_stale_seconds": 30.0,
    }
    defaults.update(overrides)
    return runtime.WorkerConfig(**defaults)


def utc(value):
    """SQLite drops tzinfo; normalise before comparing against NOW."""

    return value if value.tzinfo else value.replace(tzinfo=UTC)


def session_count(model) -> int:
    with SessionLocal() as session:
        return session.query(model).count()


class WorkerConfigTests(unittest.TestCase):
    def test_backoff_is_exponential_and_capped(self) -> None:
        cfg = config(base_backoff_seconds=2.0, max_backoff_seconds=10.0)
        self.assertEqual(cfg.backoff_seconds(1), 2.0)
        self.assertEqual(cfg.backoff_seconds(2), 4.0)
        self.assertEqual(cfg.backoff_seconds(3), 8.0)
        self.assertEqual(cfg.backoff_seconds(9), 10.0)

    def test_invalid_configuration_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            config(max_attempts=0)
        with self.assertRaises(ValueError):
            config(base_backoff_seconds=0)
        with self.assertRaises(ValueError):
            config(base_backoff_seconds=5.0, max_backoff_seconds=1.0)

    def test_duplicate_kinds_are_rejected(self) -> None:
        with self.assertRaises(runtime.WorkerError):
            runtime.HandlerRegistry([OkHandler(), OkHandler()])

    def test_unknown_kind_raises(self) -> None:
        with self.assertRaises(runtime.UnknownJobKind):
            registry(OkHandler()).get("test.missing")


class ExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.config = config()

    def enqueue(self, name: str = "job-ok", kind: str = "test.ok", **kwargs) -> int:
        with SessionLocal() as session:
            row = runtime.enqueue(session, name=name, kind=kind, now=NOW, **kwargs)
            return row.id

    def run_one(self, handlers, moment: datetime = NOW):
        with SessionLocal() as session:
            job = runtime.claim_next_job(session, moment)
            self.assertIsNotNone(job)
            return asyncio.run(
                runtime.execute_job(
                    session, job, registry=registry(*handlers), config=self.config, now=moment
                )
            )

    def test_success_records_run_and_advances_schedule(self) -> None:
        self.enqueue(cadence_minutes=15)
        handler = OkHandler()
        run = self.run_one([handler])
        self.assertEqual(run.status, JobStatus.SUCCEEDED.value)
        self.assertEqual(handler.calls, 1)
        with SessionLocal() as session:
            job = session.query(AutomationJob).filter(AutomationJob.name == "job-ok").one()
            self.assertEqual(job.status, JobStatus.SUCCEEDED.value)
            self.assertEqual(utc(job.last_run_at), NOW)
            self.assertEqual(utc(job.next_run_at), NOW + timedelta(minutes=15))
            self.assertEqual(session.query(JobRun).count(), 1)
            self.assertIsNotNone(run.finished_at)
            self.assertIsNotNone(run.duration_ms)

    def test_scheduled_job_runs_again_on_its_next_cadence(self) -> None:
        self.enqueue(cadence_minutes=15)
        handler = OkHandler()
        first = self.run_one([handler])
        self.assertEqual(first.status, JobStatus.SUCCEEDED.value)
        # Not due yet: the cadence has not elapsed.
        with SessionLocal() as session:
            self.assertIsNone(runtime.claim_next_job(session, NOW + timedelta(minutes=14)))
        with SessionLocal() as session:
            job = runtime.claim_next_job(session, NOW + timedelta(minutes=15))
            self.assertIsNotNone(job)
            second = asyncio.run(
                runtime.execute_job(
                    session,
                    job,
                    registry=registry(handler),
                    config=self.config,
                    now=NOW + timedelta(minutes=15),
                )
            )
        self.assertEqual(second.status, JobStatus.SUCCEEDED.value)
        self.assertEqual(handler.calls, 2)
        with SessionLocal() as session:
            self.assertEqual(session.query(JobRun).count(), 2)

    def test_stored_error_is_redacted(self) -> None:
        class LeakyHandler:
            kind = "test.ok"

            async def run(self, session, job, payload):
                raise RuntimeError("provider said token=super-secret-value")

        self.enqueue()
        run = self.run_one([LeakyHandler()])
        self.assertEqual(run.status, JobStatus.FAILED.value)
        self.assertNotIn("super-secret-value", str(run.error))
        with SessionLocal() as session:
            stored = session.query(JobRun).one()
            self.assertNotIn("super-secret-value", str(stored.error))

    def test_skipped_result_is_recorded_without_retry(self) -> None:
        self.enqueue(kind="test.skip")
        run = self.run_one([SkipHandler()])
        self.assertEqual(run.status, JobStatus.SKIPPED.value)
        with SessionLocal() as session:
            job = session.query(AutomationJob).filter(AutomationJob.name == "job-ok").one()
            self.assertEqual(job.status, JobStatus.SKIPPED.value)
            self.assertNotIn("retry_in_seconds", run.detail)

    def test_failure_schedules_a_backoff_retry(self) -> None:
        self.enqueue(kind="test.fail")
        run = self.run_one([FailHandler()])
        self.assertEqual(run.status, JobStatus.FAILED.value)
        self.assertIn("boom", run.error or "")
        with SessionLocal() as session:
            job = session.query(AutomationJob).filter(AutomationJob.name == "job-ok").one()
            self.assertEqual(job.status, JobStatus.FAILED.value)
            self.assertEqual(utc(job.next_run_at), NOW + timedelta(seconds=2.0))
            self.assertEqual(run.detail["retry_in_seconds"], 2.0)
            self.assertEqual(run.attempt, 1)

    def test_repeated_failures_reach_the_dead_letter_queue(self) -> None:
        self.enqueue(kind="test.fail")
        run = None
        for index in range(3):
            run = self.run_one([FailHandler()], moment=NOW + timedelta(minutes=index))
            self.assertEqual(run.status, JobStatus.FAILED.value)
            self.assertEqual(run.attempt, index + 1)
        with SessionLocal() as session:
            job = session.query(AutomationJob).filter(AutomationJob.name == "job-ok").one()
            self.assertEqual(job.status, JobStatus.DEAD_LETTER.value)
            self.assertFalse(job.enabled)
            assert run is not None
            self.assertTrue(run.detail["dead_letter"])
            self.assertIsNone(runtime.claim_next_job(session, NOW + timedelta(hours=1)))

    def test_timeout_is_contained_and_recorded(self) -> None:
        self.enqueue(kind="test.slow")
        cfg = config(timeout_seconds=0.05)
        with SessionLocal() as session:
            job = runtime.claim_next_job(session, NOW)
            run = asyncio.run(
                runtime.execute_job(session, job, registry=registry(SlowHandler()), config=cfg, now=NOW)
            )
        self.assertEqual(run.status, JobStatus.FAILED.value)
        self.assertIn("timed out", run.error or "")

    def test_unknown_kind_fails_the_job(self) -> None:
        self.enqueue(kind="test.orphan")
        with SessionLocal() as session:
            job = runtime.claim_next_job(session, NOW)
            run = asyncio.run(
                runtime.execute_job(session, job, registry=registry(OkHandler()), config=self.config, now=NOW)
            )
        self.assertEqual(run.status, JobStatus.FAILED.value)
        self.assertIn("no handler", run.error or "")

    def test_duplicate_slot_is_skipped(self) -> None:
        self.enqueue()
        handler = OkHandler()
        self.run_one([handler])
        with SessionLocal() as session:
            job = session.query(AutomationJob).filter(AutomationJob.name == "job-ok").one()
            job.status = JobStatus.PENDING.value
            job.next_run_at = NOW
            session.commit()
        run = self.run_one([handler])
        self.assertEqual(run.status, JobStatus.SKIPPED.value)
        self.assertIn("same minute slot", str(run.detail.get("reason")))
        self.assertEqual(handler.calls, 1)


class ClaimAndRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.config = config()

    def test_claim_is_exclusive(self) -> None:
        with SessionLocal() as session:
            runtime.enqueue(session, name="job-a", kind="test.ok", now=NOW)
        with SessionLocal() as session:
            first = runtime.claim_next_job(session, NOW)
            second = runtime.claim_next_job(session, NOW)
        self.assertIsNotNone(first)
        self.assertIsNone(second)

    def test_job_is_not_claimable_before_next_run(self) -> None:
        with SessionLocal() as session:
            runtime.enqueue(session, name="job-a", kind="test.ok", now=NOW + timedelta(minutes=10))
        with SessionLocal() as session:
            self.assertIsNone(runtime.claim_next_job(session, NOW))

    def test_stale_run_is_reclaimed_on_start(self) -> None:
        with SessionLocal() as session:
            job = runtime.enqueue(session, name="job-a", kind="test.ok", now=NOW)
            job.status = JobStatus.RUNNING.value
            session.add(
                JobRun(
                    job_id=job.id,
                    job_name=job.name,
                    kind=job.kind,
                    attempt=1,
                    status=JobStatus.RUNNING.value,
                    worker_id="crashed-worker",
                    started_at=NOW - timedelta(hours=2),
                    detail={},
                )
            )
            session.commit()
        with SessionLocal() as session:
            reclaimed = runtime.recover_stale_runs(session, self.config, NOW)
            self.assertEqual(reclaimed, 1)
            run = session.query(JobRun).one()
            self.assertEqual(run.status, JobStatus.FAILED.value)
            self.assertIn("reclaimed", run.error or "")
            job = session.query(AutomationJob).one()
            self.assertEqual(job.status, JobStatus.FAILED.value)
            self.assertEqual(utc(job.next_run_at), NOW)

    def test_fresh_running_job_is_left_alone(self) -> None:
        with SessionLocal() as session:
            job = runtime.enqueue(session, name="job-a", kind="test.ok", now=NOW)
            job.status = JobStatus.RUNNING.value
            session.add(
                JobRun(
                    job_id=job.id,
                    job_name=job.name,
                    kind=job.kind,
                    attempt=1,
                    status=JobStatus.RUNNING.value,
                    worker_id="live-worker",
                    started_at=NOW - timedelta(seconds=5),
                    detail={},
                )
            )
            session.commit()
        with SessionLocal() as session:
            self.assertEqual(runtime.recover_stale_runs(session, self.config, NOW), 0)

    def test_cancelled_job_is_not_claimed(self) -> None:
        with SessionLocal() as session:
            runtime.enqueue(session, name="job-a", kind="test.ok", now=NOW)
            result = runtime.cancel_job(session, "job-a")
            self.assertEqual(result["status"], JobStatus.DISABLED.value)
        with SessionLocal() as session:
            self.assertIsNone(runtime.claim_next_job(session, NOW))
            job = session.query(AutomationJob).one()
            self.assertTrue(job.payload["cancel_requested"])

    def test_enqueue_is_idempotent_and_rearms_dead_letters(self) -> None:
        with SessionLocal() as session:
            first = runtime.enqueue(session, name="job-a", kind="test.ok", now=NOW)
            first.status = JobStatus.DEAD_LETTER.value
            first.enabled = False
            session.commit()
            second = runtime.enqueue(session, name="job-a", kind="test.ok", now=NOW)
        self.assertEqual(first.id, second.id)
        self.assertEqual(second.status, JobStatus.PENDING.value)
        self.assertTrue(second.enabled)
        self.assertEqual(session_count(AutomationJob), 1)

    def test_enqueue_rejects_a_different_kind(self) -> None:
        with SessionLocal() as session:
            runtime.enqueue(session, name="job-a", kind="test.ok", now=NOW)
            with self.assertRaises(runtime.WorkerError):
                runtime.enqueue(session, name="job-a", kind="test.fail", now=NOW)


class LoopAndHealthTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.config = config()

    def test_run_until_idle_drains_and_heartbeats(self) -> None:
        with SessionLocal() as session:
            runtime.enqueue(session, name="job-a", kind="test.ok", now=NOW)
            runtime.enqueue(session, name="job-b", kind="test.ok", now=NOW)
        with SessionLocal() as session:
            runs = asyncio.run(
                runtime.run_until_idle(session, registry=registry(OkHandler()), config=self.config, now=NOW)
            )
        self.assertEqual([run.status for run in runs], [JobStatus.SUCCEEDED.value] * 2)
        with SessionLocal() as session:
            beat = session.query(WorkerHeartbeat).one()
            self.assertEqual(beat.jobs_completed, 2)
            self.assertEqual(beat.jobs_failed, 0)
            self.assertEqual(beat.status, "idle")

    def test_loop_stops_after_a_failure(self) -> None:
        with SessionLocal() as session:
            runtime.enqueue(session, name="job-a", kind="test.fail", now=NOW)
            runtime.enqueue(session, name="job-b", kind="test.ok", now=NOW)
        with SessionLocal() as session:
            runs = asyncio.run(
                runtime.run_until_idle(
                    session, registry=registry(FailHandler(), OkHandler()), config=self.config, now=NOW
                )
            )
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0].status, JobStatus.FAILED.value)

    def test_worker_health_reports_absent_stale_and_idle(self) -> None:
        with SessionLocal() as session:
            self.assertEqual(runtime.worker_health(session, self.config, NOW)["state"], "absent")
            runtime.heartbeat(
                session, self.config, NOW - timedelta(minutes=5), state=runtime.WorkerState.IDLE
            )
            self.assertEqual(runtime.worker_health(session, self.config, NOW)["state"], "stale")
            runtime.heartbeat(session, self.config, NOW, state=runtime.WorkerState.IDLE)
            health = runtime.worker_health(session, self.config, NOW)
            self.assertEqual(health["state"], "idle")
            self.assertEqual(health["age_seconds"], 0.0)

    def test_queue_snapshot_counts_due_jobs(self) -> None:
        with SessionLocal() as session:
            runtime.enqueue(session, name="job-a", kind="test.ok", now=NOW)
            runtime.enqueue(session, name="job-b", kind="test.ok", now=NOW + timedelta(hours=1))
            snapshot = runtime.queue_snapshot(session, NOW)
        self.assertEqual(snapshot["jobs"], 2)
        self.assertEqual(snapshot["due"], 1)
        self.assertEqual(snapshot["by_status"]["pending"], 2)


if __name__ == "__main__":
    unittest.main()
