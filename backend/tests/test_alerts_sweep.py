"""Sources, sweep and the two job handlers.

Every test asserts that an alert cites a record that exists. Nothing here
constructs an alert out of nothing, because the sweep must not either.
"""

from __future__ import annotations

import unittest
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)
from sqlalchemy import select

from app.alerts import sources, sweep
from app.alerts.channels import LocalSink, WebhookChannel
from app.alerts.contracts import (
    Alert,
    AlertKind,
    AlertSeverity,
    ChannelReceipt,
    ChannelState,
)
from app.alerts.policy import AlertPolicy
from app.database import SessionLocal
from app.enums import AuditOutcome, IncidentSeverity
from app.governance.incidents import raise_incident
from app.models import AlertDelivery, AuditEvent, AutomationJob, Incident, MarketEvent
from app.news.contracts import (
    ConfirmationStatus,
    RawItem,
    SourceTier,
)
from app.news.pipeline import EventPipeline
from app.news.store import record_event
from app.workers.handlers import AlertSweepHandler, NewsRetentionHandler

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
LOCAL_ONLY = AlertPolicy(webhook_enabled=False)


@dataclass
class FakeAudit:
    action: str
    outcome: str = "success"


class SourceTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def test_healthy_components_produce_nothing(self) -> None:
        alerts = sources.from_health([sources.HealthComponent(name="database", status="ok", detail="fine")])
        self.assertEqual(alerts, [])

    def test_a_degraded_integration_is_a_stale_data_alert(self) -> None:
        alerts = sources.from_health(
            [sources.HealthComponent(name="integration:deriv", status="stale", detail="last tick 900s ago")]
        )
        self.assertEqual(len(alerts), 1)
        self.assertIs(alerts[0].kind, AlertKind.STALE_DATA)
        self.assertIs(alerts[0].severity, AlertSeverity.WARNING)
        self.assertEqual(alerts[0].dedupe_key, "health:integration:deriv")
        self.assertEqual(alerts[0].detail["explanation"], "last tick 900s ago")

    def test_a_down_component_is_critical(self) -> None:
        alerts = sources.from_health(
            [sources.HealthComponent(name="database", status="down", detail="no connection")]
        )
        self.assertIs(alerts[0].severity, AlertSeverity.CRITICAL)
        self.assertIs(alerts[0].kind, AlertKind.SYSTEM)

    def test_an_incident_keeps_its_key(self) -> None:
        incident = raise_incident(
            _session(),
            key="provider:deriv:unreachable",
            source="ops.provider_check",
            title="Deriv unreachable",
            severity=IncidentSeverity.CRITICAL,
            now=NOW,
        )
        alerts = sources.from_incidents([incident])
        self.assertEqual(alerts[0].dedupe_key, "incident:provider:deriv:unreachable")
        self.assertIs(alerts[0].severity, AlertSeverity.CRITICAL)
        self.assertEqual(alerts[0].detail["incident_key"], "provider:deriv:unreachable")

    def test_one_denied_login_is_not_an_alert(self) -> None:
        alerts = sources.from_security([FakeAudit("auth.login", "denied"), FakeAudit("auth.login")], now=NOW)
        self.assertEqual(alerts, [])

    def test_repeated_denied_logins_are_one_alert(self) -> None:
        events = [FakeAudit("auth.login", "denied") for _ in range(5)]
        alerts = sources.from_security(events, now=NOW)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].dedupe_key, "security:denied-login")
        self.assertEqual(alerts[0].detail["count"], 5)

    def test_a_rumour_is_never_a_material_event_alert(self) -> None:
        record = _event("Central bank raises rates", confirmation=ConfirmationStatus.RUMOUR)
        self.assertEqual(sources.from_events([record], now=NOW), [])

    def test_a_confirmed_material_event_becomes_an_alert(self) -> None:
        record = _event("Central bank raises rates", confirmation=ConfirmationStatus.OFFICIAL)
        alerts = sources.from_events([record], now=NOW)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].dedupe_key, f"event:{record.event_id}")
        self.assertEqual(alerts[0].detail["materiality"], round(record.materiality, 4))


class SweepTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def test_an_incident_is_delivered_once_per_cooldown(self) -> None:
        with SessionLocal() as db:
            raise_incident(
                db,
                key="data:gap",
                source="data.validate",
                title="Gap in EURUSD history",
                severity=IncidentSeverity.WARNING,
                now=NOW,
            )
            db.commit()
            first = sweep.run(db, now=NOW, channels=[LocalSink()], policy=LOCAL_ONLY, components=[])
            second = sweep.run(
                db,
                now=NOW + timedelta(minutes=1),
                channels=[LocalSink()],
                policy=LOCAL_ONLY,
                components=[],
            )
            rows = list(db.scalars(select(AlertDelivery)))

        self.assertEqual(first.counts(), {"delivered": 1})
        self.assertEqual(second.counts(), {"suppressed": 1})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].dedupe_key, "incident:data:gap")

    def test_a_critical_alert_that_no_channel_accepts_becomes_an_incident(self) -> None:
        class Refusing:
            name = "local"

            def state(self) -> ChannelState:
                return ChannelState.AVAILABLE

            def deliver(self, item: Alert) -> ChannelReceipt:
                return ChannelReceipt("local", ChannelState.AVAILABLE, False, error="sink is closed")

        down = [sources.HealthComponent(name="database", status="down", detail="no connection")]
        with SessionLocal() as db:
            first = sweep.run(db, now=NOW, channels=[Refusing()], policy=LOCAL_ONLY, components=down)
            self.assertEqual(first.counts(), {"pending": 1})
            self.assertEqual(first.escalated, [])

            last = first
            for minutes in (11, 22, 33):
                last = sweep.run(
                    db,
                    now=NOW + timedelta(minutes=minutes),
                    channels=[Refusing()],
                    policy=LOCAL_ONLY,
                    components=down,
                )
            escalated = db.scalar(select(Incident).where(Incident.key == "alert:health:database"))

        # The escalation incident is itself an open incident, so the same sweep
        # also tries to notify about it — as an incident notification, which is
        # never escalated again. The loop is bounded at one level.
        self.assertEqual(last.counts(), {"failed": 1, "pending": 1})
        self.assertEqual(last.escalated, ["alert:health:database"])
        self.assertIn(
            "incident:alert:health:database",
            [result.alert.dedupe_key for result in last.results],
        )
        self.assertIsNotNone(escalated)
        self.assertEqual(escalated.severity, "critical")

    def test_an_unconfigured_channel_escalates_a_critical_alert_at_once(self) -> None:
        down = [sources.HealthComponent(name="database", status="down", detail="no connection")]
        with SessionLocal() as db:
            outcome = sweep.run(
                db,
                now=NOW,
                channels=[LocalSink(), WebhookChannel(None)],
                policy=AlertPolicy(),
                components=down,
            )
            escalated = db.scalar(select(Incident).where(Incident.key == "alert:health:database"))

        self.assertEqual(outcome.counts(), {"delivered": 1, "unavailable": 1})
        self.assertEqual(outcome.escalated, ["alert:health:database"])
        self.assertIsNotNone(escalated)

    def test_an_incident_notification_is_never_escalated_into_another_incident(self) -> None:
        with SessionLocal() as db:
            raise_incident(
                db,
                key="provider:deriv:unreachable",
                source="ops.provider_check",
                title="Deriv unreachable",
                severity=IncidentSeverity.CRITICAL,
                now=NOW,
            )
            db.commit()
            outcome = sweep.run(
                db,
                now=NOW,
                channels=[LocalSink(), WebhookChannel(None)],
                policy=AlertPolicy(),
                components=[],
            )
            keys = [row.key for row in db.scalars(select(Incident))]

        self.assertEqual(outcome.counts(), {"delivered": 1, "unavailable": 1})
        self.assertEqual(outcome.escalated, [])
        self.assertEqual(keys, ["provider:deriv:unreachable"])

    def test_stored_material_events_are_delivered(self) -> None:
        with SessionLocal() as db:
            record = _event(
                "Federal Reserve announces emergency rate cut",
                confirmation=ConfirmationStatus.OFFICIAL,
                divisions=("forex",),
            )
            record_event(db, record)
            db.commit()
            outcome = sweep.run(db, now=NOW, channels=[LocalSink()], policy=LOCAL_ONLY, components=[])
            row = db.scalar(select(AlertDelivery))

        self.assertEqual(outcome.counts(), {"delivered": 1})
        self.assertEqual(row.dedupe_key, f"event:{record.event_id}")
        self.assertEqual(row.kind, "material_event")


class HandlerTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def job(self, name: str, kind: str, payload: dict[str, object] | None = None) -> AutomationJob:
        return AutomationJob(name=name, kind=kind, payload=payload or {}, status="running")

    def test_the_sweep_handler_reports_what_it_delivered(self) -> None:
        import asyncio

        with SessionLocal() as db:
            raise_incident(
                db,
                key="worker:stalled",
                source="ops.health",
                title="Worker heartbeat is old",
                severity=IncidentSeverity.WARNING,
                now=NOW,
            )
            db.commit()
            result = asyncio.run(AlertSweepHandler().run(db, self.job("alerts-sweep", "alerts.sweep"), {}))
            rows = list(db.scalars(select(AlertDelivery)))

        self.assertEqual(result.status, "succeeded")
        self.assertGreaterEqual(result.detail["deliveries"]["delivered"], 1)
        self.assertIn("by_kind", result.detail)
        self.assertTrue(rows)

    def test_retention_deletes_old_events_and_audits_the_purge(self) -> None:
        import asyncio

        old = _event("Old story", retrieved_at=NOW - timedelta(days=120))
        fresh = _event("Fresh story about a different instrument")
        with SessionLocal() as db:
            record_event(db, old)
            record_event(db, fresh)
            db.commit()
            result = asyncio.run(
                NewsRetentionHandler().run(
                    db,
                    self.job("news-retention", "news.retention", {"retention_days": 90}),
                    {"retention_days": 90},
                )
            )
            remaining = list(db.scalars(select(MarketEvent)))
            audit = db.scalar(select(AuditEvent).where(AuditEvent.action == "news.retention.purge"))

        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.detail["removed"], 1)
        self.assertEqual(result.detail["retention_days"], 90)
        self.assertEqual([row.event_id for row in remaining], [fresh.event_id])
        self.assertIsNotNone(audit)
        self.assertEqual(audit.detail["removed"], 1)

    def test_retention_keeps_everything_when_nothing_is_old(self) -> None:
        import asyncio

        with SessionLocal() as db:
            record_event(db, _event("Recent story"))
            db.commit()
            result = asyncio.run(
                NewsRetentionHandler().run(db, self.job("news-retention", "news.retention"), {})
            )
            remaining = list(db.scalars(select(MarketEvent)))

        self.assertEqual(result.detail["removed"], 0)
        self.assertEqual(len(remaining), 1)


def _session():  # type: ignore[no-untyped-def]
    """A session for source tests that do not need the database afterwards."""

    return SessionLocal()


def _event(
    headline: str,
    *,
    confirmation: ConfirmationStatus = ConfirmationStatus.OFFICIAL,
    divisions: tuple[str, ...] = (),
    retrieved_at: datetime | None = None,
):
    item = RawItem(
        source="test.wire",
        headline=headline,
        tier=SourceTier.OFFICIAL,
        confirmation=confirmation,
        divisions=divisions,
        retrieved_at=retrieved_at or NOW,
    )
    return EventPipeline().ingest(item, now=NOW).record


class AuditOutcomeIsUsedTests(unittest.TestCase):
    def test_denied_is_the_outcome_the_source_expects(self) -> None:
        self.assertEqual(AuditOutcome.DENIED.value, "denied")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
