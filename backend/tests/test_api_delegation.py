"""The delegation preview endpoint: what a grant covers, checked before it is stored."""

from __future__ import annotations

import unittest

import support  # noqa: F401  (must be imported before app modules)

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.security.rbac import assign_role

PASSWORD = "password1234"


class DelegationApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def tearDown(self) -> None:
        support.fresh_database()

    def register(self, email: str, role: str = "trader") -> str:
        response = self.client.post(
            "/api/auth/register", json={"email": email, "password": PASSWORD}
        )
        self.assertEqual(response.status_code, 201, response.text)
        user_id = int(response.json()["user"]["id"])
        with SessionLocal() as db:
            assign_role(db, user_id, role)
            db.commit()
        return str(response.json()["access_token"])

    def headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def body(self, **overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "agent_id": "crypto-intelligence",
            "profile": "SEMI_AUTONOMOUS",
            "operations": ["read_market_data", "propose_order"],
            "venues": ["binance"],
            "markets": ["BTCUSDT"],
            "max_notional": "250",
            "expires_in_hours": 4,
            "reason": "paper trade one pair",
            "check": {
                "agent_id": "crypto-intelligence",
                "operation": "propose_order",
                "venue": "binance",
                "market": "BTCUSDT",
                "notional": "100",
            },
        }
        base.update(overrides)
        return base

    def test_a_covered_request_is_allowed_and_still_waits_for_a_human(self) -> None:
        token = self.register("delegation-allowed@example.com")
        response = self.client.post(
            "/api/governance/delegations/preview", headers=self.headers(token), json=self.body()
        )
        self.assertEqual(response.status_code, 200, response.text)
        decision = response.json()["decision"]
        self.assertTrue(decision["allowed"])
        self.assertTrue(decision["requires_human_approval"])
        self.assertTrue(decision["risk_gate_required"])
        self.assertFalse(decision["execution_permitted"])

    def test_a_withdrawal_grant_is_refused_with_422(self) -> None:
        token = self.register("delegation-withdraw@example.com")
        response = self.client.post(
            "/api/governance/delegations/preview",
            headers=self.headers(token),
            json=self.body(operations=["withdraw"]),
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("never be delegated", response.text)

    def test_an_out_of_scope_venue_reports_the_refusal_code(self) -> None:
        token = self.register("delegation-venue@example.com")
        response = self.client.post(
            "/api/governance/delegations/preview",
            headers=self.headers(token),
            json=self.body(
                check={
                    "agent_id": "crypto-intelligence",
                    "operation": "propose_order",
                    "venue": "okx",
                    "market": "BTCUSDT",
                    "notional": "100",
                }
            ),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["decision"]["code"], "venue_not_granted")

    def test_the_preview_lists_every_profile(self) -> None:
        token = self.register("delegation-profiles@example.com")
        response = self.client.post(
            "/api/governance/delegations/preview",
            headers=self.headers(token),
            json=self.body(),
        )
        profiles = {entry["profile"] for entry in response.json()["profiles"]}
        self.assertEqual(
            profiles,
            {
                "RESEARCH_ONLY",
                "ASSISTED",
                "SEMI_AUTONOMOUS",
                "AUTONOMOUS_WITHIN_APPROVED_SCOPE",
                "TEMPORARY_ELEVATED_AUTHORIZATION",
            },
        )


if __name__ == "__main__":
    unittest.main()
