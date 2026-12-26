"""Supervised recovery: it repairs the queue, and refuses everything else."""

import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.enums import JobStatus
from app.models import AuditEvent, AutomationJob, JobRun
from app.workers import recovery, runtime

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def config(**overrides) -> runtime.WorkerConfig:
    defaults = {
        "worker_id": "recovery-test",
        "stale_run_seconds": 600.0,
        "retention_days": 30,
        "heartbeat_stale_seconds": 30.0,
    }
    defaults.update(overrides)
    return runtime.WorkerConfig(**defaults)


def running_job(name: str = "job-a") -> int:
    """A job stuck in RUNNING with a run whose worker died two hours ago."""

    with SessionLocal() as session:
        job = runtime.enqueue(session, name=name, kind="test.ok", now=NOW)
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
        return int(job.id)


class AssessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def test_a_silent_worker_is_reported_as_a_warning(self) -> None:
        with SessionLocal() as session:
            report = recovery.assess(session, config=config(), now=NOW)
        self.assertFalse(report.healthy)
        codes = {finding["code"] for finding in report.findings}
        self.assertIn("worker_not_current", codes)
        self.assertEqual(report.workers["state"], "absent")

    def test_a_stale_run_is_counted_before_it_is_repaired(self) -> None:
        running_job()
        with SessionLocal() as session:
            report = recovery.assess(session, config=config(), now=NOW)
        self.assertEqual(report.pending["reclaim_stale_runs"], 1)
        codes = {finding["code"] for finding in report.findings}
        self.assertIn("stale_runs", codes)

    def test_an_expired_lease_is_counted(self) -> None:
        with SessionLocal() as session:
            job = runtime.enqueue(session, name="leased", kind="test.ok", now=NOW)
            job.status = JobStatus.RUNNING.value
            job.lease_expires_at = NOW - timedelta(minutes=5)
            session.commit()
        with SessionLocal() as session:
            report = recovery.assess(session, config=config(), now=NOW)
        self.assertEqual(report.pending["reclaim_expired_leases"], 1)

    def test_history_past_retention_is_counted(self) -> None:
        with SessionLocal() as session:
            job = runtime.enqueue(session, name="old", kind="test.ok", now=NOW)
            session.add(
                JobRun(
                    job_id=job.id,
                    job_name=job.name,
                    kind=job.kind,
                    attempt=1,
                    status=JobStatus.SUCCEEDED.value,
                    worker_id="recovery-test",
                    started_at=NOW - timedelta(days=40),
                    finished_at=NOW - timedelta(days=40),
                    detail={},
                )
            )
            session.commit()
        with SessionLocal() as session:
            report = recovery.assess(session, config=config(), now=NOW)
        self.assertEqual(report.pending["prune_finished_runs"], 1)

    def test_assess_writes_nothing(self) -> None:
        running_job()
        with SessionLocal() as session:
            before = (
                session.query(JobRun).count(),
                session.query(AutomationJob).count(),
                session.query(AuditEvent).count(),
            )
        with SessionLocal() as session:
            recovery.assess(session, config=config(), now=NOW)
        with SessionLocal() as session:
            after = (
                session.query(JobRun).count(),
                session.query(AutomationJob).count(),
                session.query(AuditEvent).count(),
            )
            statuses = {run.status for run in session.query(JobRun).all()}
        self.assertEqual(before, after)
        self.assertEqual(statuses, {JobStatus.RUNNING.value})


class ApplyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def test_the_estimate_matches_what_apply_repairs(self) -> None:
        running_job()
        with SessionLocal() as session:
            estimate = recovery.assess(session, config=config(), now=NOW).pending
        with SessionLocal() as session:
            report = recovery.apply(session, config=config(), now=NOW)
        counts = {step.action: step.count for step in report.actions}
        self.assertEqual(counts["reclaim_stale_runs"], estimate["reclaim_stale_runs"])
        self.assertEqual(report.repaired, 1)

    def test_a_reclaimed_run_is_failed_and_its_job_rearmed(self) -> None:
        running_job()
        with SessionLocal() as session:
            recovery.apply(session, config=config(), now=NOW)
        with SessionLocal() as session:
            run = session.query(JobRun).one()
            job = session.query(AutomationJob).one()
            self.assertEqual(run.status, JobStatus.FAILED.value)
            self.assertIn("reclaimed", run.error or "")
            self.assertEqual(job.status, JobStatus.FAILED.value)

    def test_an_expired_lease_is_reclaimed(self) -> None:
        with SessionLocal() as session:
            job = runtime.enqueue(session, name="leased", kind="test.ok", now=NOW)
            job.status = JobStatus.RUNNING.value
            job.lease_expires_at = NOW - timedelta(minutes=5)
            job.claimed_by = "gone-worker"
            session.commit()
        with SessionLocal() as session:
            report = recovery.apply(session, actions=("reclaim_expired_leases",), config=config(), now=NOW)
        self.assertEqual(report.repaired, 1)
        with SessionLocal() as session:
            job = session.query(AutomationJob).one()
            self.assertEqual(job.status, JobStatus.FAILED.value)
            self.assertIsNone(job.claimed_by)

    def test_each_action_is_audited(self) -> None:
        running_job()
        with SessionLocal() as session:
            recovery.apply(session, actor_user_id=None, config=config(), now=NOW)
        with SessionLocal() as session:
            actions = {row.action for row in session.query(AuditEvent).all()}
        self.assertIn("worker.recovery.reclaim_stale_runs", actions)
        self.assertIn("worker.recovery.prune_finished_runs", actions)

    def test_an_unknown_action_is_refused_before_anything_runs(self) -> None:
        running_job()
        with SessionLocal() as session, self.assertRaises(recovery.RecoveryRefused):
            recovery.apply(
                session,
                actions=("reclaim_stale_runs", "restart_everything"),
                config=config(),
                now=NOW,
            )
        with SessionLocal() as session:
            self.assertEqual(session.query(JobRun).one().status, JobStatus.RUNNING.value)

    def test_a_money_moving_action_is_refused(self) -> None:
        for name in ("place_order", "close_position", "change_risk_limit", "enable_live_trading"):
            with self.subTest(name=name):
                with SessionLocal() as session, self.assertRaises(recovery.RecoveryRefused):
                    recovery.apply(session, actions=(name,), config=config(), now=NOW)
                with SessionLocal() as session:
                    self.assertEqual(session.query(AuditEvent).count(), 0)

    def test_the_refusal_names_the_allowlist(self) -> None:
        with SessionLocal() as session, self.assertRaises(recovery.RecoveryRefused) as caught:
            recovery.apply(session, actions=("place_order",), config=config(), now=NOW)
        self.assertIn("reclaim_stale_runs", str(caught.exception))
        self.assertIn("place_order", str(caught.exception))

    def test_the_allowlist_is_exactly_the_three_queue_repairs(self) -> None:
        self.assertEqual(
            recovery.ALLOWED,
            {"reclaim_stale_runs", "reclaim_expired_leases", "prune_finished_runs"},
        )
        self.assertEqual(set(recovery._RUNNERS), recovery.ALLOWED)

    def test_forbidden_returns_only_the_named_subset(self) -> None:
        self.assertEqual(recovery.forbidden(("place_order", "reclaim_stale_runs")), ("place_order",))
        self.assertEqual(recovery.forbidden(("reclaim_stale_runs",)), ())

    def test_the_report_states_its_scope(self) -> None:
        with SessionLocal() as session:
            payload = recovery.apply(session, config=config(), now=NOW).as_dict()
        self.assertIn("No order", payload["note"])
        self.assertIn("place_order", payload["forbidden"])
        self.assertEqual(payload["refused"], [])


if __name__ == "__main__":
    unittest.main()
