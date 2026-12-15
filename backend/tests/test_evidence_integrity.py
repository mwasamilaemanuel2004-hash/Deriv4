"""Evidence integrity: recorded connectivity, honest failures and champion history."""

import asyncio
import json
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import support  # noqa: F401  (must be imported before app modules)
from websockets.asyncio.server import serve

from app.config import settings
from app.database import SessionLocal
from app.enums import JobStatus
from app.governance.incidents import resolve_incident
from app.integrations import connectivity
from app.intelligence import champion, director
from app.models import (
    AuditEvent,
    AutomationJob,
    Incident,
    JobRun,
    ResearchTask,
    StrategyChampion,
    StrategyChampionEvent,
    StrategyEvaluation,
    SystemHealthSnapshot,
)
from app.workers import handlers, runtime

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
UNREACHABLE = "ws://127.0.0.1:1/websockets/v3"


def evaluation_row(session, *, strategy_key: str = "trend.sma_cross", return_value: float = 0.08):
    row = StrategyEvaluation(
        strategy_key=strategy_key,
        fingerprint=f"fp-{strategy_key}",
        division="deriv",
        symbol="R_100",
        dataset_version=1,
        dataset_hash="abc",
        sample_size=400,
        status="validated",
        in_sample_return=return_value + 0.02,
        out_of_sample_return=return_value,
        walk_forward_positive=0.8,
        trades=20,
        gates={},
        reasons={},
        evidence={},
        created_at=NOW,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def degrading_observation(session, *, when: datetime, strategy_key: str = "trend.sma_cross"):
    from app.models import DriftObservation

    row = DriftObservation(
        division="deriv",
        symbol="R_100",
        strategy_key=strategy_key,
        metric="return",
        baseline=0.2,
        observed=-0.05,
        delta=-0.25,
        threshold=0.5,
        verdict="degrading",
        detail={},
        created_at=when,
    )
    session.add(row)
    session.commit()
    return row


class ConnectivityGateTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_connected_or_unrecorded_provider_keeps_backfills(self) -> None:
        with SessionLocal() as session:
            intents = director.ResearchDirector().survey(session, NOW)
            kinds = {intent.kind for intent in intents}
            self.assertEqual(kinds, {"data.gap"})

    def test_recorded_disconnection_replaces_backfill_intents(self) -> None:
        with SessionLocal() as session:
            connectivity.record(session, "deriv", "disconnected", error="HTTP 520 from the edge", now=NOW)
            intents = director.ResearchDirector().survey(session, NOW)

        self.assertEqual([intent.kind for intent in intents], ["provider.connectivity"])
        self.assertEqual(intents[0].job_kind, "ops.provider_check")
        self.assertEqual(intents[0].priority, 1)
        self.assertIn("HTTP 520", intents[0].reason)
        self.assertEqual(intents[0].payload["provider"], "deriv")

    def test_dispatch_enqueues_a_provider_check_not_a_backfill(self) -> None:
        with SessionLocal() as session:
            connectivity.record(session, "deriv", "disconnected", error="provider down", now=NOW)
            director.ResearchDirector().dispatch(session, NOW)
            jobs = session.query(AutomationJob).all()
            kinds = {job.kind for job in jobs}

        self.assertEqual(kinds, {"ops.provider_check"})
        self.assertEqual(len(jobs), 1)

    def test_latest_observation_is_the_newest_row(self) -> None:
        with SessionLocal() as session:
            connectivity.record(session, "deriv", "disconnected", error="first", now=NOW)
            connectivity.record(session, "deriv", "connected", now=NOW + timedelta(minutes=5))
            latest = connectivity.latest(session, "deriv")

        assert latest is not None
        self.assertEqual(latest.state, "connected")
        self.assertTrue(latest.as_dict()["retry_allowed"])

    def test_unverified_provider_is_not_described_as_connected(self) -> None:
        with SessionLocal() as session:
            self.assertIsNone(connectivity.latest(session, "deriv"))


class BackfillTruthTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def _run(self, session, job, payload):
        return asyncio.run(handlers.DataBackfillHandler().run(session, job, payload))

    def test_unavailable_provider_records_the_error_and_blocks_the_task(self) -> None:
        # Forex has no adapter: the division is the one being tested, not the venue.
        with patch.dict(connectivity.DIVISION_PROVIDERS, {"forex": "oanda"}), SessionLocal() as session:
            job = runtime.enqueue(
                session,
                name="data.backfill:forex:EURUSD",
                kind="data.backfill",
                payload={"division": "forex", "symbol": "EURUSD", "count": 500},
                now=NOW,
            )
            session.add(
                ResearchTask(
                    key=job.name,
                    kind="data.gap",
                    division="forex",
                    symbol="EURUSD",
                    status="queued",
                    priority=10,
                    payload={},
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
            session.commit()
            result = self._run(session, job, dict(job.payload))

            self.assertEqual(result.status, "skipped")
            self.assertIn("no market data adapter", str(result.detail["reason"]))

            observed = connectivity.latest(session, "oanda")
            assert observed is not None
            self.assertEqual(observed.state, "disconnected")
            self.assertIn("no market data adapter", observed.error or "")
            self.assertFalse(observed.as_dict()["retry_allowed"])

            incident = session.query(Incident).filter(Incident.key == "provider:oanda:unreachable").one()
            self.assertEqual(incident.severity, "critical")
            self.assertIn("no market data adapter", incident.detail["error"])

            task = session.query(ResearchTask).filter(ResearchTask.key == job.name).one()
            self.assertEqual(task.status, "blocked")

    def test_a_division_without_a_provider_is_not_blamed_on_one(self) -> None:
        with SessionLocal() as session:
            job = runtime.enqueue(
                session,
                name="data.backfill:stocks:AAPL",
                kind="data.backfill",
                payload={"division": "stocks", "symbol": "AAPL"},
                now=NOW,
            )
            result = self._run(session, job, dict(job.payload))

            self.assertEqual(result.status, "skipped")
            self.assertIsNone(connectivity.latest(session, "binance"))
            self.assertEqual(session.query(Incident).count(), 0)


class ProviderCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def _job(self, session):
        return runtime.enqueue(
            session,
            name="provider.check:deriv",
            kind="ops.provider_check",
            payload={"provider": "deriv"},
            now=NOW,
        )

    def test_unreachable_provider_is_recorded_and_the_incident_stays_open(self) -> None:
        with patch.object(settings, "deriv_ws_url", UNREACHABLE), SessionLocal() as session:
            job = self._job(session)
            result = asyncio.run(handlers.ProviderCheckHandler().run(session, job, dict(job.payload)))

            self.assertEqual(result.status, "succeeded")
            self.assertFalse(result.detail["retry_allowed"])
            observed = connectivity.latest(session, "deriv")
            assert observed is not None
            self.assertEqual(observed.state, "disconnected")
            self.assertIn("Could not reach", observed.error or "")
            incident = session.query(Incident).filter(Incident.key == "provider:deriv:unreachable").one()
            self.assertEqual(incident.status, "open")

    def test_recovered_provider_closes_the_incident(self) -> None:
        async def scenario():
            async def echo(websocket):
                async for message in websocket:
                    request = json.loads(message)
                    await websocket.send(
                        json.dumps({"req_id": request.get("req_id"), "active_symbols": [{"symbol": "R_100"}]})
                    )

            async with serve(echo, "127.0.0.1", 0) as server:
                port = server.sockets[0].getsockname()[1]
                endpoint = f"ws://127.0.0.1:{port}/websockets/v3"
                with patch.object(settings, "deriv_ws_url", endpoint), SessionLocal() as session:
                    connectivity.record_unreachable(
                        session, "deriv", "HTTP 520 from the edge", source="test", now=NOW
                    )
                    job = self._job(session)
                    result = await handlers.ProviderCheckHandler().run(session, job, dict(job.payload))
                    observed = connectivity.latest(session, "deriv")
                    incident = (
                        session.query(Incident).filter(Incident.key == "provider:deriv:unreachable").one()
                    )
                    return result, observed, incident

        result, observed, incident = asyncio.run(scenario())
        self.assertTrue(result.detail["retry_allowed"])
        assert observed is not None
        self.assertEqual(observed.state, "connected")
        self.assertIsNone(observed.error)
        self.assertEqual(incident.status, "resolved")
        self.assertEqual(incident.resolved_by, "ops.provider_check")

    def test_unknown_provider_is_skipped_without_a_record(self) -> None:
        with SessionLocal() as session:
            job = runtime.enqueue(
                session,
                name="provider.check:nope",
                kind="ops.provider_check",
                payload={"provider": "nope"},
                now=NOW,
            )
            result = asyncio.run(handlers.ProviderCheckHandler().run(session, job, dict(job.payload)))

            self.assertEqual(result.status, "skipped")
            self.assertEqual(session.query(SystemHealthSnapshot).count(), 0)


class ChampionDecisionTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def _promote(self, session, *, strategy_key="trend.sma_cross", return_value=0.08):
        row = evaluation_row(session, strategy_key=strategy_key, return_value=return_value)
        return champion.promote_if_eligible(session, row, now=NOW)

    def test_promotion_records_an_event_with_its_evidence(self) -> None:
        with SessionLocal() as session:
            outcome = self._promote(session)
            events = champion.champion_history(session, "deriv", "R_100")

        self.assertEqual(outcome["action"], "promoted")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].action, "promoted")
        self.assertEqual(events[0].actor, "intelligence.champion")
        self.assertEqual(events[0].evidence["dataset_hash"], "abc")
        self.assertFalse(outcome["live_eligible"])

    def test_replacement_is_recorded_as_a_replacement(self) -> None:
        with SessionLocal() as session:
            self._promote(session, return_value=0.05)
            outcome = self._promote(session, strategy_key="trend.breakout", return_value=0.20)
            events = champion.champion_history(session, "deriv", "R_100")

        self.assertEqual(outcome["action"], "replaced")
        self.assertEqual([event.action for event in events], ["replaced", "promoted"])
        self.assertEqual(events[0].strategy_key, "trend.breakout")

    def test_demotion_without_evidence_is_refused(self) -> None:
        with SessionLocal() as session:
            self._promote(session)
            with self.assertRaises(champion.DemotionRefused):
                champion.demote_champion(
                    session, "deriv", "R_100", actor="ops@example.com", reason="looks bad to me", now=NOW
                )
            stored = champion.current_champion(session, "deriv", "R_100")
            self.assertIsNotNone(stored)

    def test_a_short_reason_is_refused(self) -> None:
        with SessionLocal() as session:
            self._promote(session)
            with self.assertRaises(champion.DemotionRefused):
                champion.demote_champion(
                    session, "deriv", "R_100", actor="ops@example.com", reason="bad", now=NOW
                )

    def test_two_degrading_observations_support_a_demotion(self) -> None:
        with SessionLocal() as session:
            self._promote(session)
            degrading_observation(session, when=NOW - timedelta(days=2))
            degrading_observation(session, when=NOW - timedelta(days=1))
            outcome = champion.demote_champion(
                session,
                "deriv",
                "R_100",
                actor="ops@example.com",
                reason="two degrading windows in the last fortnight",
                now=NOW,
            )
            stored = champion.scope_row(session, "deriv", "R_100")
            assert stored is not None
            events = champion.champion_history(session, "deriv", "R_100")
            evaluations = session.query(StrategyEvaluation).count()

        self.assertTrue(outcome["demoted"])
        self.assertEqual(outcome["degrading_observations"], 2)
        self.assertEqual(stored.status, "demoted")
        self.assertIsNotNone(stored.superseded_at)

        self.assertEqual(events[0].action, "demoted")
        self.assertEqual(events[0].evidence["forced"], False)
        self.assertEqual(events[0].evidence["degrading_observations"], 2)
        self.assertEqual(len(events[0].evidence["observations"]), 2)
        self.assertEqual(evaluations, 1)

    def test_stale_observations_outside_the_window_do_not_count(self) -> None:
        with SessionLocal() as session:
            self._promote(session)
            degrading_observation(session, when=NOW - timedelta(days=40))
            degrading_observation(session, when=NOW - timedelta(days=30))
            with self.assertRaises(champion.DemotionRefused):
                champion.demote_champion(
                    session, "deriv", "R_100", actor="ops@example.com", reason="old windows only", now=NOW
                )

    def test_forced_demotion_records_the_exception(self) -> None:
        with SessionLocal() as session:
            self._promote(session)
            outcome = champion.demote_champion(
                session,
                "deriv",
                "R_100",
                actor="admin@example.com",
                reason="operator noticed a data problem in the feed",
                force=True,
                now=NOW,
            )
            events = champion.champion_history(session, "deriv", "R_100")

        self.assertTrue(outcome["forced"])
        self.assertTrue(events[0].evidence["forced"])

    def test_repromotion_reuses_the_scope_row(self) -> None:
        with SessionLocal() as session:
            self._promote(session)
            champion.demote_champion(
                session,
                "deriv",
                "R_100",
                actor="ops@example.com",
                reason="paused while the feed was repaired",
                force=True,
                now=NOW,
            )
            outcome = self._promote(session, strategy_key="trend.breakout", return_value=0.30)
            rows = session.query(StrategyChampion).all()
            events = champion.champion_history(session, "deriv", "R_100")

        self.assertEqual(outcome["action"], "reinstated")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].status, "champion")
        self.assertIsNone(rows[0].superseded_at)
        self.assertEqual([event.action for event in events], ["reinstated", "demoted", "promoted"])

    def test_history_is_scoped_to_one_market(self) -> None:
        with SessionLocal() as session:
            self._promote(session)
            self.assertEqual(champion.champion_history(session, "deriv", "R_50"), [])
            self.assertEqual(session.query(StrategyChampionEvent).count(), 1)


class RetentionTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def _run(self, session, *, status: str, error: str | None, started_at: datetime):
        job = runtime.enqueue(
            session,
            name=f"retention:{status}:{started_at.date()}",
            kind="ops.health",
            payload={},
            now=NOW,
        )
        session.add(
            JobRun(
                job_id=job.id,
                job_name=job.name,
                kind=job.kind,
                status=status,
                worker_id="worker-1",
                started_at=started_at,
                finished_at=started_at,
                error=error,
                detail={},
            )
        )
        session.commit()

    def test_failures_survive_retention(self) -> None:
        old = NOW - timedelta(days=90)
        with SessionLocal() as session:
            self._run(session, status=JobStatus.SUCCEEDED.value, error=None, started_at=old)
            self._run(session, status=JobStatus.FAILED.value, error="provider down", started_at=old)
            self._run(session, status=JobStatus.DEAD_LETTER.value, error="gave up", started_at=old)
            pruned = runtime.prune_history(session, NOW, retention_days=30)
            remaining = {run.status for run in session.query(JobRun).all()}

        self.assertEqual(pruned, 1)
        self.assertEqual(remaining, {JobStatus.FAILED.value, JobStatus.DEAD_LETTER.value})

    def test_pruning_is_audited(self) -> None:
        with SessionLocal() as session:
            self._run(
                session, status=JobStatus.SUCCEEDED.value, error=None, started_at=NOW - timedelta(days=60)
            )
            runtime.prune_history(session, NOW, retention_days=30)
            audit = session.query(AuditEvent).filter(AuditEvent.action == "worker.retention.prune").one()

        self.assertEqual(audit.detail["deleted"], 1)
        self.assertEqual(audit.detail["retention_days"], 30)

    def test_a_quiet_prune_writes_no_audit(self) -> None:
        with SessionLocal() as session:
            self._run(session, status=JobStatus.SUCCEEDED.value, error=None, started_at=NOW)
            runtime.prune_history(session, NOW, retention_days=30)
            self.assertEqual(
                session.query(AuditEvent).filter(AuditEvent.action == "worker.retention.prune").count(), 0
            )


class IncidentHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_repeated_failures_keep_one_open_incident(self) -> None:
        with SessionLocal() as session:
            connectivity.record_unreachable(session, "deriv", "HTTP 520", source="test", now=NOW)
            connectivity.record_unreachable(session, "deriv", "HTTP 520", source="test", now=NOW)
            incidents = session.query(Incident).all()
            snapshots = session.query(SystemHealthSnapshot).count()

        self.assertEqual(len(incidents), 1)
        self.assertEqual(snapshots, 2)

    def test_resolving_without_an_incident_is_a_no_op(self) -> None:
        with SessionLocal() as session:
            self.assertIsNone(connectivity.resolve_unreachable(session, "deriv", note="nothing open"))

    def test_resolved_incident_can_reopen_after_a_new_failure(self) -> None:
        with SessionLocal() as session:
            first = connectivity.record_unreachable(session, "deriv", "HTTP 520", source="test", now=NOW)
            resolve_incident(session, first.id, actor="test", note="recovered", now=NOW)
            connectivity.record_unreachable(session, "deriv", "HTTP 521", source="test", now=NOW)
            open_rows = session.query(Incident).filter(Incident.status == "open").all()

        self.assertEqual(len(open_rows), 1)
        self.assertIn("HTTP 521", open_rows[0].detail["error"])


if __name__ == "__main__":
    unittest.main()
