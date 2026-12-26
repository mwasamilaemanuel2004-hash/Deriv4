"""The BT endpoints: a status that admits what is missing, and a brief that refuses."""

from __future__ import annotations

import math
import random
import unittest
from datetime import UTC, datetime, timedelta

import support  # noqa: F401  (must be imported before app modules)

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.security.rbac import assign_role

PASSWORD = "password1234"
START = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


def candles(bars: int = 80) -> list[dict[str, float]]:
    rng = random.Random(23)
    price = 250.0
    rows: list[dict[str, float]] = []
    for index in range(bars):
        open_price = price
        close = max(1.0, open_price + math.sin(index / 7.0) * 0.5 + rng.uniform(-0.6, 0.6))
        rows.append(
            {
                "start": (START - timedelta(hours=bars - index)).timestamp(),
                "open": round(open_price, 4),
                "high": round(max(open_price, close) + 0.2, 4),
                "low": round(min(open_price, close) - 0.2, 4),
                "close": round(close, 4),
                "volume": 0.0,
            }
        )
        price = close
    return rows


class BtApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def tearDown(self) -> None:
        support.fresh_database()

    def register(self, email: str) -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        with SessionLocal() as db:
            assign_role(db, int(response.json()["user"]["id"]), "trader")
            db.commit()
        return str(response.json()["access_token"])

    def body(self, **overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "symbol": "R_100",
            "division": "deriv",
            "timeframe": "1h",
            "interval_seconds": 3600,
            "provider": "deriv",
            "retrieved_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
            "candles": candles(),
        }
        base.update(overrides)
        return base

    def test_status_admits_there_is_no_live_feed(self) -> None:
        token = self.register("bt-status@example.com")
        response = self.client.get("/api/bt/status", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertFalse(payload["live_feed"])
        self.assertEqual(payload["state"], "TESTED")
        self.assertIn("order book", payload["inputs"]["not_supplied_today"])

    def test_a_brief_on_supplied_candles_returns_evidence_for_every_finding(self) -> None:
        token = self.register("bt-brief@example.com")
        response = self.client.post(
            "/api/bt/brief",
            headers={"Authorization": f"Bearer {token}"},
            json=self.body(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertTrue(payload["findings"])
        for finding in payload["findings"]:
            self.assertEqual(finding["evidence"]["source"], "deriv:deriv")
            self.assertTrue(finding["evidence"]["retrieved_at"].endswith("+00:00"))
        self.assertTrue(payload["limitations"])

    def test_stale_data_answers_422_with_a_code(self) -> None:
        token = self.register("bt-stale@example.com")
        response = self.client.post(
            "/api/bt/brief",
            headers={"Authorization": f"Bearer {token}"},
            json=self.body(retrieved_at=(datetime.now(UTC) - timedelta(days=3)).isoformat()),
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"]["code"], "stale_data")

    def test_a_series_too_short_answers_422(self) -> None:
        token = self.register("bt-short@example.com")
        response = self.client.post(
            "/api/bt/brief",
            headers={"Authorization": f"Bearer {token}"},
            json=self.body(candles=candles()[:10]),
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("series_invalid", response.text)

    def test_the_endpoint_requires_authentication(self) -> None:
        response = self.client.get("/api/bt/status")
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
