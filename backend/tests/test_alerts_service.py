"""Alert delivery: dedupe, cooldown, retry budget, honest channel states."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from app.alerts import service
from app.alerts.channels import LocalSink, WebhookChannel
from app.alerts.contracts import (
    Alert,
    AlertKind,
    AlertSeverity,
    ChannelReceipt,
    ChannelState,
    DeliveryStatus,
)
from app.alerts.policy import AlertPolicy
from app.database import SessionLocal

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

#: Routes to the local slot only, so a test can watch one channel.
LOCAL_ONLY = AlertPolicy(webhook_enabled=False)


def alert(severity: AlertSeverity = AlertSeverity.WARNING, key: str = "health:database") -> Alert:
    return Alert(
        kind=AlertKind.SYSTEM,
        severity=severity,
        subject="database is degraded",
        body="The database answered slowly.",
        dedupe_key=key,
        source="ops.health",
        detail={"component": "database"},
    )


class FlakyChannel:
    """A channel that fails a fixed number of times before succeeding."""

    name = "local"

    def __init__(self, failures: int) -> None:
        self.failures = failures
        self.calls = 0

    def state(self) -> ChannelState:
        return ChannelState.AVAILABLE

    def deliver(self, item: Alert) -> ChannelReceipt:
        self.calls += 1
        if self.calls <= self.failures:
            return ChannelReceipt(self.name, ChannelState.AVAILABLE, False, error="connection refused")
        return ChannelReceipt(self.name, ChannelState.AVAILABLE, True)


class BrokenChannel:
    name = "local"

    def state(self) -> ChannelState:
        return ChannelState.AVAILABLE

    def deliver(self, item: Alert) -> ChannelReceipt:
        return ChannelReceipt(self.name, ChannelState.AVAILABLE, False, error="endpoint returned 500")


class AlertServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def test_a_delivery_is_recorded_with_its_evidence(self) -> None:
        with SessionLocal() as db:
            results = service.deliver(db, [alert()], channels=[LocalSink()], now=NOW, policy=LOCAL_ONLY)
            db.commit()
            rows = service.list_deliveries(db)

        self.assertEqual(len(results), 1)
        self.assertIs(results[0].status, DeliveryStatus.DELIVERED)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].status, "delivered")
        self.assertEqual(rows[0].attempts, 1)
        self.assertEqual(rows[0].subject, "database is degraded")
        self.assertEqual(rows[0].detail, {"component": "database"})
        self.assertEqual(rows[0].delivered_at.replace(tzinfo=UTC), NOW)

    def test_the_same_condition_is_suppressed_inside_the_cooldown(self) -> None:
        with SessionLocal() as db:
            service.deliver(db, [alert()], channels=[LocalSink()], now=NOW, policy=LOCAL_ONLY)
            db.commit()
            again = service.deliver(
                db,
                [alert()],
                channels=[LocalSink()],
                now=NOW + timedelta(minutes=5),
                policy=LOCAL_ONLY,
            )
            db.commit()
            rows = service.list_deliveries(db)

        self.assertIs(again[0].status, DeliveryStatus.SUPPRESSED)
        self.assertEqual(again[0].attempts, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].attempts, 1)

    def test_it_notifies_again_after_the_cooldown(self) -> None:
        with SessionLocal() as db:
            service.deliver(db, [alert()], channels=[LocalSink()], now=NOW, policy=LOCAL_ONLY)
            db.commit()
            later = service.deliver(
                db,
                [alert()],
                channels=[LocalSink()],
                now=NOW + timedelta(minutes=31),
                policy=LOCAL_ONLY,
            )
            db.commit()
            rows = service.list_deliveries(db)

        self.assertIs(later[0].status, DeliveryStatus.DELIVERED)
        self.assertEqual(rows[0].attempts, 2)

    def test_a_failure_retries_after_the_delay_then_succeeds(self) -> None:
        channel = FlakyChannel(failures=1)
        with SessionLocal() as db:
            first = service.deliver(db, [alert()], channels=[channel], now=NOW, policy=LOCAL_ONLY)
            db.commit()
            too_soon = service.deliver(
                db, [alert()], channels=[channel], now=NOW + timedelta(minutes=1), policy=LOCAL_ONLY
            )
            db.commit()
            retry = service.deliver(
                db, [alert()], channels=[channel], now=NOW + timedelta(minutes=11), policy=LOCAL_ONLY
            )
            db.commit()
            rows = service.list_deliveries(db)

        self.assertIs(first[0].status, DeliveryStatus.PENDING)
        self.assertEqual(first[0].error, "connection refused")
        self.assertIs(too_soon[0].status, DeliveryStatus.SUPPRESSED)
        self.assertIs(retry[0].status, DeliveryStatus.DELIVERED)
        self.assertEqual(rows[0].attempts, 2)
        self.assertIsNone(rows[0].last_error)

    def test_the_retry_budget_is_finite(self) -> None:
        channel = BrokenChannel()
        with SessionLocal() as db:
            service.deliver(db, [alert()], channels=[channel], now=NOW, policy=LOCAL_ONLY)
            service.deliver(
                db, [alert()], channels=[channel], now=NOW + timedelta(minutes=11), policy=LOCAL_ONLY
            )
            third = service.deliver(
                db, [alert()], channels=[channel], now=NOW + timedelta(minutes=22), policy=LOCAL_ONLY
            )
            db.commit()
            fourth = service.deliver(
                db, [alert()], channels=[channel], now=NOW + timedelta(minutes=33), policy=LOCAL_ONLY
            )
            rows = service.list_deliveries(db)

        self.assertIs(third[0].status, DeliveryStatus.FAILED)
        self.assertIs(fourth[0].status, DeliveryStatus.FAILED)
        self.assertEqual(rows[0].attempts, 3)
        self.assertEqual(rows[0].status, "failed")

    def test_an_unconfigured_webhook_is_recorded_as_unavailable(self) -> None:
        with SessionLocal() as db:
            results = service.deliver(
                db,
                [alert(AlertSeverity.CRITICAL)],
                channels=[LocalSink(), WebhookChannel(None)],
                now=NOW,
            )
            db.commit()
            rows = service.list_deliveries(db)

        by_channel = {result.channel: result for result in results}
        self.assertIs(by_channel["local"].status, DeliveryStatus.DELIVERED)
        self.assertIs(by_channel["webhook"].status, DeliveryStatus.UNAVAILABLE)
        self.assertEqual(by_channel["webhook"].error, "ALERT_WEBHOOK_URL is not set")

        webhook_row = next(row for row in rows if row.channel == "webhook")
        self.assertEqual(webhook_row.status, "unavailable")
        self.assertEqual(webhook_row.attempts, 0)
        self.assertIsNone(webhook_row.delivered_at)

    def test_the_policy_routes_by_severity(self) -> None:
        policy = AlertPolicy()
        self.assertEqual(policy.channels_for(alert(AlertSeverity.INFO)), ("local",))
        self.assertEqual(policy.channels_for(alert(AlertSeverity.WARNING)), ("local", "webhook"))
        self.assertEqual(policy.channels_for(alert(AlertSeverity.CRITICAL)), ("local", "webhook"))

    def test_an_alert_needs_a_subject_and_a_key(self) -> None:
        with self.assertRaises(ValueError):
            Alert(AlertKind.SYSTEM, AlertSeverity.INFO, " ", "body", "key", "test")
        with self.assertRaises(ValueError):
            Alert(AlertKind.SYSTEM, AlertSeverity.INFO, "subject", "body", " ", "test")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
