"""Weekly cycle API: authenticated, assessment-only, honest about the gate."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Position, TradingAccount, User
from app.security import assign_role


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class ScheduleApiTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)

    def operator_token(self, email: str = "schedule@example.com") -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": "password1234"})
        self.assertEqual(response.status_code, 201, response.text)
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == email).one()
            assign_role(db, user.id, "admin")
            db.commit()
        return str(response.json()["access_token"])

    def position(self, email: str, horizon: str, provider: str = "binance") -> int:
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == email).one()
            account = TradingAccount(
                user_id=user.id,
                account_type="demo",
                login_id="DZ001",
                currency="USD",
                encrypted_token="x",
            )
            db.add(account)
            db.flush()
            position = Position(
                account_id=account.id,
                provider=provider,
                symbol="BTCUSDT",
                quantity=Decimal("1"),
                horizon=horizon,
            )
            db.add(position)
            db.commit()
            return position.id

    def test_every_schedule_route_requires_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/schedule").status_code, 401)
        self.assertEqual(self.client.get("/api/schedule/shutdown-plan").status_code, 401)
        self.assertEqual(
            self.client.post("/api/schedule/classify", json={"position_id": 1, "horizon": "long_term"}).status_code,
            401,
        )

    def test_the_schedule_reports_the_phase_and_the_policy(self) -> None:
        response = self.client.get(
            "/api/schedule", params={"at": "2026-12-18T15:00:00+00:00"}, headers=auth(self.operator_token())
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["phase"], "rest")  # 18:00 EAT = 15:00 UTC
        self.assertEqual(body["policy"]["timezone"], "Africa/Dar_es_Salaam")
        self.assertEqual(body["policy"]["shutdown"], "Friday 18:00")
        self.assertEqual(body["policy"]["restart"], "Saturday 18:00")
        self.assertFalse(body["short_term_entries_allowed"])
        self.assertEqual(body["next_phase"], "restart")

    def test_the_plan_refuses_a_close_while_live_trading_is_disabled(self) -> None:
        token = self.operator_token()
        self.position("schedule@example.com", "short_term")
        response = self.client.get(
            "/api/schedule/shutdown-plan", params={"at": "2026-12-18T15:00:00+00:00"}, headers=auth(token)
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        row = body["positions"][0]
        self.assertEqual(row["horizon"], "short_term")
        self.assertEqual(row["action"], "not_permitted")
        self.assertIn("live_trading_enabled", row["detail"])
        self.assertIn("authorization", row["detail"])
        self.assertIn("Assessment only", body["note"])

    def test_a_long_term_position_is_preserved_in_the_plan(self) -> None:
        token = self.operator_token()
        self.position("schedule@example.com", "long_term")
        response = self.client.get(
            "/api/schedule/shutdown-plan", params={"at": "2026-12-18T15:00:00+00:00"}, headers=auth(token)
        )
        self.assertEqual(response.json()["positions"][0]["action"], "preserved")

    def test_classification_changes_the_plan_and_nothing_else(self) -> None:
        token = self.operator_token()
        position_id = self.position("schedule@example.com", "unclassified")
        before = self.client.get(
            "/api/schedule/shutdown-plan", params={"at": "2026-12-18T15:00:00+00:00"}, headers=auth(token)
        ).json()
        self.assertEqual(before["positions"][0]["action"], "needs_classification")

        response = self.client.post(
            "/api/schedule/classify",
            json={"position_id": position_id, "horizon": "long_term"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["horizon"], "long_term")

        after = self.client.get(
            "/api/schedule/shutdown-plan", params={"at": "2026-12-18T15:00:00+00:00"}, headers=auth(token)
        ).json()
        self.assertEqual(after["positions"][0]["action"], "preserved")

    def test_classifying_an_unknown_position_is_a_404(self) -> None:
        response = self.client.post(
            "/api/schedule/classify",
            json={"position_id": 4242, "horizon": "long_term"},
            headers=auth(self.operator_token()),
        )
        self.assertEqual(response.status_code, 404)

    def test_an_invalid_horizon_is_rejected(self) -> None:
        token = self.operator_token()
        position_id = self.position("schedule@example.com", "unclassified")
        response = self.client.post(
            "/api/schedule/classify",
            json={"position_id": position_id, "horizon": "whenever"},
            headers=auth(token),
        )
        self.assertEqual(response.status_code, 422)

    def test_no_schedule_route_can_execute(self) -> None:
        from app.api.schedule import router as schedule_router

        self.assertEqual(
            {route.path for route in schedule_router.routes},
            {"/api/schedule", "/api/schedule/shutdown-plan", "/api/schedule/classify"},
        )


if __name__ == "__main__":
    unittest.main()
