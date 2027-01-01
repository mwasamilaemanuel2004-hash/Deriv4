"""Execution API tests.

The API is the surface an operator uses, so these tests check the properties that
matter outside the gateway: authentication, role separation, ownership isolation,
refusal codes, and that a rejected order is still recorded rather than lost.
"""

import unittest
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import Order, TradingAccount, User, UserRole
from app.security import assign_role

PASSWORD = "password1234"


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def body(**changes: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "division": "crypto",
        "symbol": "BTC-USD",
        "side": "buy",
        "order_type": "market",
        "quantity": "0.01",
        "strategy_key": "crypto.trend",
        "agent_id": "crypto-x100",
        "risk_approval_ref": "risk-1",
        "idempotency_key": "api-1",
        "mode": "paper",
        "reference_price": "64000.00",
        "equity": "10000",
    }
    payload.update(changes)
    return payload


class ExecutionApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)

    def tearDown(self) -> None:
        support.fresh_database()

    def register(self, email: str, role: str | None = None) -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        token = str(response.json()["access_token"])
        if role:
            with SessionLocal() as db:
                user = db.query(User).filter(User.email == email).one()
                # Registration grants the default trader role; a role test needs
                # exactly the role under test.
                db.query(UserRole).filter(UserRole.user_id == user.id).delete()
                assign_role(db, user.id, role)
                db.commit()
        return token

    def admin_with_authorization(self) -> str:
        token = self.register("admin-exec@example.com", "admin")
        response = self.client.post(
            "/api/governance/authorizations",
            headers=auth(token),
            json={"mode": "paper", "hours": 1, "reason": "execution api test"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return token

    def test_every_endpoint_requires_authentication(self) -> None:
        for method, path in (
            ("get", "/api/execution/venues"),
            ("get", "/api/execution/orders"),
            ("post", "/api/execution/orders"),
            ("get", "/api/execution/orders/1"),
            ("post", "/api/execution/orders/1/refresh"),
            ("post", "/api/execution/orders/1/cancel"),
            ("post", "/api/execution/reconcile"),
            ("get", "/api/execution/costs"),
        ):
            with self.subTest(path=path):
                response = self.client.post(path, json={}) if method == "post" else self.client.get(path)
                self.assertEqual(response.status_code, 401)

    def test_a_viewer_can_read_but_not_submit(self) -> None:
        token = self.register("viewer-exec@example.com", "viewer")
        self.assertEqual(self.client.get("/api/execution/orders", headers=auth(token)).status_code, 200)
        self.assertEqual(self.client.get("/api/execution/venues", headers=auth(token)).status_code, 200)
        response = self.client.post("/api/execution/orders", headers=auth(token), json=body())
        self.assertEqual(response.status_code, 403)

    def test_venues_report_only_the_simulator(self) -> None:
        token = self.register("reader-exec@example.com", "viewer")
        response = self.client.get("/api/execution/venues", headers=auth(token))
        self.assertEqual(response.status_code, 200)
        venues = response.json()["venues"]
        self.assertEqual(len(venues), 1)
        self.assertEqual(venues[0]["provider"], "simulated")
        self.assertEqual(venues[0]["routable_for"], ["paper"])
        self.assertIn("simulation_only", venues[0]["capabilities"])
        self.assertNotIn("verified_order_submission", venues[0]["capabilities"])

    def test_a_paper_order_is_filled_and_labelled_simulated(self) -> None:
        token = self.admin_with_authorization()
        response = self.client.post("/api/execution/orders", headers=auth(token), json=body())
        self.assertEqual(response.status_code, 201, response.text)
        payload = response.json()
        self.assertEqual(payload["state"], "filled")
        self.assertTrue(payload["accepted"])
        self.assertEqual(payload["provider"], "simulated")
        self.assertEqual(payload["venue_capability"], "simulation_only")
        self.assertEqual(payload["risk_inputs"], "caller_supplied")
        self.assertEqual(len(payload["fills"]), 1)
        self.assertEqual(payload["fills"][0]["verification_status"], "simulated")
        self.assertEqual(payload["reconciliation"]["status"], "matched")

    def test_the_same_key_replays_instead_of_resubmitting(self) -> None:
        token = self.admin_with_authorization()
        first = self.client.post("/api/execution/orders", headers=auth(token), json=body())
        second = self.client.post("/api/execution/orders", headers=auth(token), json=body())
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertTrue(second.json()["replayed"])

    def test_live_submission_is_refused(self) -> None:
        token = self.admin_with_authorization()
        response = self.client.post("/api/execution/orders", headers=auth(token), json=body(mode="live"))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "live_disabled")

    def test_sandbox_requires_an_explicit_provider_account_and_connection(self) -> None:
        token = self.admin_with_authorization()
        response = self.client.post(
            "/api/execution/orders", headers=auth(token), json=body(mode="sandbox", provider="binance")
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(response.json()["detail"]["code"], "sandbox_account_scope_required")

    def test_research_mode_is_refused(self) -> None:
        token = self.admin_with_authorization()
        response = self.client.post("/api/execution/orders", headers=auth(token), json=body(mode="research"))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "mode_not_executing")

    def test_the_response_spelling_of_the_mode_is_honoured(self) -> None:
        token = self.admin_with_authorization()
        payload = body()
        payload.pop("mode")
        payload["execution_mode"] = "research"
        response = self.client.post("/api/execution/orders", headers=auth(token), json=payload)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "mode_not_executing")

    def test_an_unknown_field_is_refused_not_ignored(self) -> None:
        token = self.admin_with_authorization()
        response = self.client.post(
            "/api/execution/orders", headers=auth(token), json=body(executionmode="live")
        )
        self.assertEqual(response.status_code, 422, response.text)

    def test_missing_risk_inputs_are_refused_not_guessed(self) -> None:
        token = self.admin_with_authorization()
        response = self.client.post("/api/execution/orders", headers=auth(token), json=body(equity=None))
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "risk_input_unavailable")

    def test_a_risk_refusal_is_recorded_as_an_order(self) -> None:
        token = self.admin_with_authorization()
        response = self.client.post(
            "/api/execution/orders",
            headers=auth(token),
            json=body(equity="1", idempotency_key="too-small"),
        )
        self.assertEqual(response.status_code, 201, response.text)
        payload = response.json()
        self.assertFalse(payload["accepted"])
        self.assertEqual(payload["state"], "rejected")
        self.assertIn("risk_cap_below_minimum", payload["reasons"][0])
        with SessionLocal() as db:
            self.assertEqual(len(list(db.query(Order))), 1)

    def test_orders_are_isolated_between_users(self) -> None:
        owner = self.admin_with_authorization()
        created = self.client.post("/api/execution/orders", headers=auth(owner), json=body())
        order_id = created.json()["id"]
        other = self.register("other-exec@example.com", "trader")
        self.assertEqual(
            self.client.get(f"/api/execution/orders/{order_id}", headers=auth(other)).status_code, 404
        )
        self.assertEqual(
            self.client.post(f"/api/execution/orders/{order_id}/cancel", headers=auth(other)).status_code, 404
        )
        self.assertEqual(self.client.get("/api/execution/orders", headers=auth(other)).json()["orders"], [])

    def test_an_order_for_another_users_account_is_not_found(self) -> None:
        self.admin_with_authorization()
        with SessionLocal() as db:
            user = db.query(User).filter(User.email == "admin-exec@example.com").one()
            account = TradingAccount(
                user_id=user.id,
                account_type="demo",
                login_id="demo",
                currency="USD",
                encrypted_token="x",
            )
            db.add(account)
            db.commit()
            db.refresh(account)
            account_id = account.id
        other = self.register("account-thief@example.com", "trader")
        response = self.client.post(
            "/api/execution/orders", headers=auth(other), json=body(account_id=account_id)
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"]["code"], "account_not_found")

    def test_a_filled_order_cannot_be_cancelled(self) -> None:
        token = self.admin_with_authorization()
        order_id = self.client.post("/api/execution/orders", headers=auth(token), json=body()).json()["id"]
        response = self.client.post(f"/api/execution/orders/{order_id}/cancel", headers=auth(token))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["detail"]["code"], "order_not_cancellable")

    def test_reconciliation_reports_matched(self) -> None:
        token = self.admin_with_authorization()
        self.client.post("/api/execution/orders", headers=auth(token), json=body())
        response = self.client.post("/api/execution/reconcile", headers=auth(token))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "matched")

    def test_costs_report_measured_fills_and_refuse_to_invent_zero(self) -> None:
        token = self.admin_with_authorization()
        empty = self.client.get("/api/execution/costs", headers=auth(token))
        self.assertEqual(empty.json()["status"], "no_fills")
        self.client.post("/api/execution/orders", headers=auth(token), json=body())
        filled = self.client.get("/api/execution/costs", headers=auth(token))
        payload = filled.json()
        self.assertEqual(payload["status"], "simulated")
        self.assertEqual(payload["fills"], 1)
        self.assertGreater(Decimal(payload["fees"]), Decimal("0"))

    def test_the_order_carries_its_event_history(self) -> None:
        token = self.admin_with_authorization()
        payload = self.client.post("/api/execution/orders", headers=auth(token), json=body()).json()
        states = [event["to_state"] for event in payload["events"]]
        self.assertEqual(
            states,
            [
                "validating",
                "risk_approved",
                "routing",
                "ready_to_submit",
                "submitted",
                "acknowledged",
                "filled",
            ],
        )


if __name__ == "__main__":
    unittest.main()
