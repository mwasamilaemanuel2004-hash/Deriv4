"""Capital API contract: authenticated, arithmetic only, no order path."""

from __future__ import annotations

import unittest

import support  # noqa: F401  (must be imported before app modules)

from fastapi.testclient import TestClient

from app.main import app


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class CapitalApiTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.client = TestClient(app)

    def token(self, email: str = "capital@example.com") -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": "password1234"})
        self.assertEqual(response.status_code, 201, response.text)
        return str(response.json()["access_token"])

    def test_every_capital_route_requires_authentication(self) -> None:
        self.assertEqual(self.client.get("/api/capital/sessions").status_code, 401)
        self.assertEqual(self.client.get("/api/capital/plan?amount=10").status_code, 401)
        self.assertEqual(self.client.post("/api/capital/suitability", json={}).status_code, 401)
        self.assertEqual(self.client.post("/api/capital/checklist", json={}).status_code, 401)

    def test_sessions_report_every_division(self) -> None:
        response = self.client.get("/api/capital/sessions", headers=auth(self.token()))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(len(body["markets"]), 7)
        self.assertIn("EAT", body["timezone_note"])
        for market in body["markets"]:
            self.assertIn(market["state"], {"open", "preferred", "closed", "always_open", "off_hours"})
            self.assertTrue(market["note"])

    def test_sessions_accept_an_explicit_moment(self) -> None:
        response = self.client.get(
            "/api/capital/sessions",
            params={"at": "2026-12-19T13:00:00+00:00"},
            headers=auth(self.token()),
        )
        self.assertEqual(response.status_code, 200, response.text)
        forex = next(m for m in response.json()["markets"] if m["division"] == "forex")
        self.assertEqual(forex["state"], "closed")

    def test_plan_reports_the_tier_without_a_growth_objective(self) -> None:
        response = self.client.get("/api/capital/plan", params={"amount": "5"}, headers=auth(self.token()))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["tier"], "tier_a_micro")
        self.assertEqual(body["growth"]["verdict"], "not_requested")

    def test_plan_refuses_an_unrealistic_objective(self) -> None:
        response = self.client.get(
            "/api/capital/plan",
            params={"amount": "10", "target": "20", "days": 30},
            headers=auth(self.token()),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["growth"]["verdict"], "not_feasible")

    def test_suitability_flags_a_stake_above_the_budget(self) -> None:
        response = self.client.post(
            "/api/capital/suitability",
            json={"equity": "5", "symbol": "R_100", "min_stake": "0.35"},
            headers=auth(self.token()),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["suitable"])

    def test_checklist_blocks_a_bad_reward_ratio(self) -> None:
        response = self.client.post(
            "/api/capital/checklist",
            json={
                "division": "forex",
                "equity": "100",
                "risk_amount": "1",
                "reward_amount": "1",
                "daily_loss_limit": "2",
            },
            headers=auth(self.token()),
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["ready"])
        self.assertIn("reward_to_risk", response.json()["blocking"])

    def test_checklist_validates_input(self) -> None:
        response = self.client.post(
            "/api/capital/checklist",
            json={"division": "forex", "equity": "0", "risk_amount": "1", "reward_amount": "2"},
            headers=auth(self.token()),
        )
        self.assertEqual(response.status_code, 422)

    def test_the_router_exposes_no_order_path(self) -> None:
        from app.api.capital import router as capital_router

        capital_paths = {route.path for route in capital_router.routes}
        self.assertEqual(
            capital_paths,
            {
                "/api/capital/sessions",
                "/api/capital/plan",
                "/api/capital/suitability",
                "/api/capital/checklist",
            },
        )


if __name__ == "__main__":
    unittest.main()
