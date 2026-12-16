"""Alert API contract: authenticated, honest about channels, audited sweeps."""

from __future__ import annotations

import unittest

import support  # noqa: F401  (must be imported before app modules)

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import SessionLocal
from app.governance.incidents import raise_incident
from app.main import app
from app.models import AuditEvent, User
from app.security import assign_role


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class AlertsApiTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)

    def register(self, email: str = "alerts@example.com") -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": "password1234"})
        self.assertEqual(response.status_code, 201, response.text)
        return str(response.json()["access_token"])

    def operator_token(self, email: str = "alerts-admin@example.com") -> str:
        token = self.register(email)
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == email).one()
            assign_role(db, user.id, "admin")
            db.commit()
        return token

    def test_every_alert_route_requires_authentication(self) -> None:
        for path in ("/api/alerts", "/api/alerts/channels"):
            self.assertEqual(self.client.get(path).status_code, 401, path)
        self.assertEqual(self.client.post("/api/alerts/sweep").status_code, 401)

    def test_channels_report_what_is_actually_configured(self) -> None:
        body = self.client.get("/api/alerts/channels", headers=auth(self.register())).json()
        states = {channel["channel"]: channel for channel in body["channels"]}
        self.assertEqual(states["local"]["state"], "available")
        self.assertTrue(states["local"]["configured"])
        # No ALERT_WEBHOOK_URL in tests, so the webhook must not claim to be ready.
        self.assertEqual(states["webhook"]["state"], "unconfigured")
        self.assertFalse(states["webhook"]["configured"])

    def test_a_trader_cannot_trigger_a_sweep(self) -> None:
        token = self.register()
        response = self.client.post("/api/alerts/sweep", headers=auth(token))
        self.assertEqual(response.status_code, 403)

    def test_a_sweep_delivers_an_open_incident_and_is_audited(self) -> None:
        token = self.operator_token()
        with SessionLocal() as db:
            raise_incident(
                db,
                key="data:gap",
                source="data.validate",
                title="Gap in EURUSD history",
                severity="warning",
            )
            db.commit()

        swept = self.client.post("/api/alerts/sweep", headers=auth(token))
        self.assertEqual(swept.status_code, 200, swept.text)
        body = swept.json()
        self.assertEqual(body["deliveries"]["delivered"], 1)
        self.assertEqual(body["by_kind"]["incident"], 1)

        # The local sink accepts it; the webhook is not configured in tests, so
        # its row must say unavailable with zero attempts rather than "delivered".
        listed = self.client.get("/api/alerts", headers=auth(token)).json()
        by_channel = {row["channel"]: row for row in listed["deliveries"]}
        self.assertEqual(set(by_channel), {"local", "webhook"})
        self.assertEqual(by_channel["local"]["dedupe_key"], "incident:data:gap")
        self.assertEqual(by_channel["local"]["status"], "delivered")
        self.assertIsNotNone(by_channel["local"]["delivered_at"])
        self.assertEqual(by_channel["webhook"]["status"], "unavailable")
        self.assertEqual(by_channel["webhook"]["attempts"], 0)
        self.assertEqual(by_channel["webhook"]["last_error"], "ALERT_WEBHOOK_URL is not set")

        with SessionLocal() as db:
            audit = db.scalar(select(AuditEvent).where(AuditEvent.action == "alerts.sweep"))
        self.assertIsNotNone(audit)

    def test_a_second_sweep_suppresses_the_same_condition(self) -> None:
        token = self.operator_token()
        with SessionLocal() as db:
            raise_incident(
                db,
                key="data:gap",
                source="data.validate",
                title="Gap in EURUSD history",
                severity="warning",
            )
            db.commit()

        self.client.post("/api/alerts/sweep", headers=auth(token))
        second = self.client.post("/api/alerts/sweep", headers=auth(token)).json()
        self.assertEqual(second["deliveries"], {"suppressed": 1, "unavailable": 1})

    def test_the_listing_filters_by_status(self) -> None:
        token = self.operator_token()
        with SessionLocal() as db:
            raise_incident(
                db,
                key="worker:stalled",
                source="ops.health",
                title="Worker heartbeat is old",
                severity="warning",
            )
            db.commit()
        self.client.post("/api/alerts/sweep", headers=auth(token))
        delivered = self.client.get("/api/alerts?status=delivered", headers=auth(token)).json()
        unavailable = self.client.get("/api/alerts?status=unavailable", headers=auth(token)).json()
        failed = self.client.get("/api/alerts?status=failed", headers=auth(token)).json()
        self.assertGreaterEqual(len(delivered["deliveries"]), 1)
        self.assertEqual(len(unavailable["deliveries"]), 1)
        self.assertEqual(failed["deliveries"], [])

    def test_openapi_exposes_the_alert_routes(self) -> None:
        schema = self.client.get("/api/openapi.json").json()
        for path in ("/api/alerts", "/api/alerts/channels", "/api/alerts/sweep"):
            self.assertIn(path, schema["paths"])


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
