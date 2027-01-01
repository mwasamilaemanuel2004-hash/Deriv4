"""The connection endpoints, over HTTP.

These tests check the contract a client sees: a user can store and verify their own
credential, another user cannot see it, a viewer cannot write, and no response ever
carries the secret back.
"""

import json
import threading
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import UserRole
from app.security import assign_role

PASSWORD = "password1234"
API_KEY = "endpoint-api-key-9876"
API_SECRET = "endpoint-secret-that-must-not-echo"


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        body = json.dumps(
            {
                "canTrade": True,
                "canWithdraw": False,
                "accountType": "SPOT",
                "balances": [{"asset": "BTC", "free": "0.25", "locked": "0.00"}],
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


class ConnectionApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()
        cls.client = TestClient(app)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def tearDown(self) -> None:
        support.fresh_database()

    def register(self, email: str, role: str = "trader") -> tuple[str, int]:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        token = str(response.json()["access_token"])
        with SessionLocal() as db:
            user = db.query(UserRole).filter(UserRole.user_id == response.json()["user"]["id"]).first()
            if role != "trader":
                for granted in db.query(UserRole).all():
                    if granted.user_id == response.json()["user"]["id"]:
                        db.delete(granted)
                db.flush()
                assign_role(db, response.json()["user"]["id"], role)
                db.commit()
            self.assertIsNotNone(user)
        return token, int(response.json()["user"]["id"])

    def headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def test_the_catalogue_lists_what_each_venue_needs(self) -> None:
        token, _ = self.register("cat@example.com")
        response = self.client.get("/api/connections/catalogue", headers=self.headers(token))
        self.assertEqual(response.status_code, 200, response.text)
        venues = {entry["venue"] for entry in response.json()}
        self.assertIn("binance", venues)
        self.assertIn("deriv", venues)

    def test_a_user_stores_and_verifies_their_own_key(self) -> None:
        token, _ = self.register("own@example.com")
        stored = self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={
                "venue": "binance",
                "environment": "live",
                "credentials": {"api_key": API_KEY, "api_secret": API_SECRET},
            },
        )
        self.assertEqual(stored.status_code, 201, stored.text)
        self.assertEqual(stored.json()["status"], "configured_unverified")
        self.assertNotIn(API_SECRET, stored.text)

        verified = self.client.post(
            f"/api/connections/binance/live/verify?base_url={self.base_url}",
            headers=self.headers(token),
        )
        self.assertEqual(verified.status_code, 200, verified.text)
        body = verified.json()
        self.assertEqual(body["status"], "connected")
        self.assertEqual(body["balances"][0]["asset"], "BTC")
        self.assertFalse(body["can_withdraw"])
        self.assertNotIn(API_SECRET, verified.text)

    def test_catalogue_exposes_provider_specific_connection_method_evidence(self) -> None:
        token, _ = self.register("method-catalogue@example.com")
        response = self.client.get("/api/connections/catalogue", headers=self.headers(token))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("mt4", {row["venue"] for row in response.json()})
        mt5 = next(row for row in response.json() if row["venue"] == "mt5")
        self.assertEqual(mt5["connection_methods"]["TERMINAL"]["status"], "IMPLEMENTED")
        self.assertEqual(mt5["connection_methods"]["NO_API"]["status"], "IMPLEMENTED")
        self.assertEqual(mt5["connection_methods"]["API"]["status"], "UNAVAILABLE")
        self.assertEqual(mt5["connection_methods"]["MCP"]["status"], "NOT_IMPLEMENTED")
        binance = next(row for row in response.json() if row["venue"] == "binance")
        self.assertEqual(binance["connection_methods"]["NO_API"]["status"], "UNAVAILABLE")

    def test_mt5_credentials_are_encrypted_and_verified_through_the_demo_bridge(self) -> None:
        token, _ = self.register("mt5-demo@example.com")
        stored = self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={
                "venue": "mt5",
                "environment": "demo",
                "permission": "READ_ONLY",
                "label": "demo-terminal",
                "credentials": {
                    "login": "123456",
                    "password": "mt5-private-password",
                    "server": "Broker-Demo",
                },
            },
        )
        self.assertEqual(stored.status_code, 201, stored.text)
        self.assertEqual(stored.json()["status"], "configured_unverified")
        self.assertNotIn("mt5-private-password", stored.text)

        async def fake_account(credentials, mode):
            self.assertEqual(credentials["login"], "123456")
            self.assertEqual(mode, "demo")
            return {
                "login": "123456",
                "server": "Broker-Demo",
                "balance": "500.25",
                "equity": "510.50",
                "margin": "10",
                "free_margin": "500.50",
                "currency": "USD",
                "trade_allowed": True,
                "trade_expert": True,
                "trade_mode": 0,
            }

        with patch("app.mt5_bridge.account", side_effect=fake_account):
            verified = self.client.post(
                "/api/connections/mt5/demo/verify?label=demo-terminal",
                headers=self.headers(token),
            )
        self.assertEqual(verified.status_code, 200, verified.text)
        body = verified.json()
        self.assertEqual(body["status"], "connected")
        self.assertEqual(body["account_id"], "mt5:123456@Broker-Demo")
        self.assertIsInstance(body["trading_account_id"], int)
        self.assertEqual(body["balances"][0]["free"], "500.25")
        self.assertEqual(body["account_details"]["equity"], "510.50")
        self.assertEqual(body["account_details"]["free_margin"], "500.50")
        self.assertTrue(body["is_virtual"])
        self.assertNotIn("mt5-private-password", verified.text)

    def test_binance_open_orders_are_read_from_the_selected_connection(self) -> None:
        token, _ = self.register("binance-open-orders@example.com")
        stored = self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={
                "venue": "binance",
                "environment": "live",
                "label": "open-orders",
                "permission": "READ_ONLY",
                "credentials": {"api_key": "binance-key-1234", "api_secret": "binance-secret"},
            },
        )
        self.assertEqual(stored.status_code, 201, stored.text)
        connection_id = int(stored.json()["connection_id"])
        account_payload = {
            "accountType": "SPOT",
            "canTrade": True,
            "canWithdraw": False,
            "balances": [{"asset": "USDT", "free": "1000", "locked": "0"}],
        }
        pending = [{"symbol": "BTCUSDT", "orderId": 987, "status": "NEW", "origQty": "0.01"}]
        with patch("app.accounts.venues._request", side_effect=[(200, account_payload), (200, pending)]):
            verified = self.client.post(
                "/api/connections/binance/live/verify",
                headers=self.headers(token),
                params={"label": "open-orders"},
            )
            self.assertEqual(verified.status_code, 200, verified.text)
            response = self.client.get(
                "/api/connections/binance/live/pending-orders",
                headers=self.headers(token),
                params={"connection_id": connection_id},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["pending_orders"][0]["orderId"], 987)

    def test_mt5_positions_and_pending_orders_are_read_from_the_selected_connection(self) -> None:
        token, _ = self.register("mt5-reads@example.com")
        stored = self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={
                "venue": "mt5",
                "environment": "demo",
                "permission": "READ_ONLY",
                "label": "read-terminal",
                "credentials": {
                    "login": "123456",
                    "password": "mt5-private-password",
                    "server": "Broker-Demo",
                },
            },
        )
        self.assertEqual(stored.status_code, 201, stored.text)
        connection_id = int(stored.json()["connection_id"])

        async def fake_account(credentials, mode):
            return {
                "login": "123456", "server": "Broker-Demo", "balance": "500",
                "equity": "500", "margin": "0", "free_margin": "500",
                "currency": "USD", "trade_allowed": False, "trade_expert": False,
                "trade_mode": 0,
            }

        async def fake_positions(credentials, mode):
            return [{"ticket": "123", "symbol": "EURUSD", "volume": "0.10"}]

        async def fake_orders(credentials, mode):
            return [{"ticket": "456", "symbol": "EURUSD", "volume_current": "0.10"}]

        with (
            patch("app.mt5_bridge.account", side_effect=fake_account),
            patch("app.mt5_bridge.positions", side_effect=fake_positions),
            patch("app.mt5_bridge.orders", side_effect=fake_orders),
        ):
            verified = self.client.post(
                "/api/connections/mt5/demo/verify",
                headers=self.headers(token),
                params={"label": "read-terminal"},
            )
            self.assertEqual(verified.status_code, 200, verified.text)
            positions = self.client.get(
                "/api/connections/mt5/demo/positions",
                headers=self.headers(token),
                params={"connection_id": connection_id},
            )
            orders = self.client.get(
                "/api/connections/mt5/demo/pending-orders",
                headers=self.headers(token),
                params={"connection_id": connection_id},
            )
        self.assertEqual(positions.status_code, 200, positions.text)
        self.assertEqual(positions.json()["positions"][0]["ticket"], "123")
        self.assertEqual(orders.status_code, 200, orders.text)
        self.assertEqual(orders.json()["pending_orders"][0]["ticket"], "456")

    def test_the_list_never_returns_the_secret(self) -> None:
        token, _ = self.register("list@example.com")
        self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={
                "venue": "binance",
                "environment": "live",
                "credentials": {"api_key": API_KEY, "api_secret": API_SECRET},
            },
        )
        listed = self.client.get("/api/connections", headers=self.headers(token))
        self.assertEqual(listed.status_code, 200)
        self.assertNotIn(API_SECRET, listed.text)
        self.assertEqual(listed.json()[0]["credential_hint"], "…9876")

    def test_another_user_does_not_see_it(self) -> None:
        first, _ = self.register("a@example.com")
        second, _ = self.register("b@example.com")
        self.client.post(
            "/api/connections",
            headers=self.headers(first),
            json={
                "venue": "binance",
                "environment": "live",
                "credentials": {"api_key": API_KEY, "api_secret": API_SECRET},
            },
        )
        listed = self.client.get("/api/connections", headers=self.headers(second))
        self.assertEqual(listed.json(), [])
        denied = self.client.delete("/api/connections/binance/live", headers=self.headers(second))
        self.assertEqual(denied.status_code, 404)

    def test_a_viewer_cannot_store_a_key(self) -> None:
        token, _ = self.register("viewer@example.com", role="viewer")
        response = self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={
                "venue": "binance",
                "environment": "live",
                "credentials": {"api_key": API_KEY, "api_secret": API_SECRET},
            },
        )
        self.assertEqual(response.status_code, 403)

    def test_an_unknown_venue_is_a_404(self) -> None:
        token, _ = self.register("unknown@example.com")
        response = self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={"venue": "not_a_venue", "environment": "live", "credentials": {}},
        )
        self.assertEqual(response.status_code, 404)

    def test_a_missing_field_is_a_422_with_a_code(self) -> None:
        token, _ = self.register("missing@example.com")
        response = self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={"venue": "binance", "environment": "live", "credentials": {"api_key": API_KEY}},
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "credential_incomplete")

    def test_funded_capital_reports_what_was_verified(self) -> None:
        token, _ = self.register("funded@example.com")
        empty = self.client.get("/api/connections/funded-capital", headers=self.headers(token))
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.json()["totals"], [])

        self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={
                "venue": "binance",
                "environment": "live",
                "credentials": {"api_key": API_KEY, "api_secret": API_SECRET},
            },
        )
        self.client.post(
            f"/api/connections/binance/live/verify?base_url={self.base_url}",
            headers=self.headers(token),
        )
        funded = self.client.get("/api/connections/funded-capital", headers=self.headers(token))
        body = funded.json()
        self.assertEqual(body["verified_connections"], 1)
        self.assertEqual(body["totals"][0]["asset"], "BTC")
        self.assertEqual(body["totals"][0]["amount"], "0.25")

    def test_deleting_removes_it_from_the_list(self) -> None:
        token, _ = self.register("delete@example.com")
        self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={
                "venue": "binance",
                "environment": "live",
                "credentials": {"api_key": API_KEY, "api_secret": API_SECRET},
            },
        )
        removed = self.client.delete("/api/connections/binance/live", headers=self.headers(token))
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(removed.json()["status"], "disconnected")


if __name__ == "__main__":
    unittest.main()
