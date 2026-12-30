"""Stage 1.2: connection health, credential rotation and Binance instrument filters, over the existing architecture."""

import json
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.accounts import health, instruments
from app.database import SessionLocal
from app.main import app
from app.models import UserRole
from app.security import assign_role

PASSWORD = "password1234"
API_KEY = "health-api-key-1234567890"
API_SECRET = "health-secret-must-never-echo"
NEW_SECRET = "rotated-secret-must-never-echo"

EXCHANGE_INFO = {
    "timezone": "UTC",
    "symbols": [
        {
            "symbol": "BTCUSDT",
            "status": "TRADING",
            "baseAsset": "BTC",
            "quoteAsset": "USDT",
            "baseAssetPrecision": 8,
            "quoteAssetPrecision": 8,
            "isSpotTradingAllowed": True,
            "filters": [
                {"filterType": "PRICE_FILTER", "minPrice": "0.01", "maxPrice": "1000000", "tickSize": "0.01"},
                {"filterType": "LOT_SIZE", "minQty": "0.00001", "maxQty": "9000", "stepSize": "0.00001"},
                {"filterType": "NOTIONAL", "minNotional": "5"},
            ],
        },
        {
            "symbol": "DOGEUSDT",
            "status": "TRADING",
            "baseAsset": "DOGE",
            "quoteAsset": "USDT",
            "baseAssetPrecision": 8,
            "quoteAssetPrecision": 8,
            "isSpotTradingAllowed": False,
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.00001"},
                {"filterType": "LOT_SIZE", "minQty": "1", "maxQty": "9000000", "stepSize": "1"},
                {"filterType": "NOTIONAL", "minNotional": "5"},
            ],
        },
        {
            "symbol": "HALTEDUSDT",
            "status": "BREAK",
            "baseAsset": "HALTED",
            "quoteAsset": "USDT",
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.001"},
                {"filterType": "LOT_SIZE", "minQty": "1", "maxQty": "100", "stepSize": "1"},
            ],
        },
        {"symbol": "NOFILTERS", "status": "TRADING", "baseAsset": "X", "quoteAsset": "USDT", "filters": []},
    ],
}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    mode = "ok"

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        if self.mode == "timeout":
            time.sleep(1.2)
            self._send(200, {})
            return
        if self.mode == "rate_limited":
            self._send(429, {"code": -1003, "msg": "Too many requests"})
            return
        if self.mode == "unauthorized":
            self._send(401, {"code": -2015, "msg": "Invalid API-key, IP, or permissions for action."})
            return
        if self.mode == "down":
            self._send(503, {"code": -1001, "msg": "Internal error"})
            return
        if self.path.startswith("/api/v3/exchangeInfo"):
            self._send(200, EXCHANGE_INFO)
            return
        self._send(
            200,
            {
                "canTrade": True,
                "canWithdraw": False,
                "accountType": "SPOT",
                "balances": [{"asset": "BTC", "free": "0.25", "locked": "0.00"}],
            },
        )

    def log_message(self, *args: object) -> None:
        return


class Stage12Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        support.fresh_database()
        instruments.clear_cache()
        _Handler.mode = "ok"
        self.token = self.register(f"stage12-{self._testMethodName}@example.com")

    def register(self, email: str, role: str = "trader") -> str:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        if role != "trader":
            with SessionLocal() as db:
                for granted in db.query(UserRole).filter(UserRole.user_id == response.json()["user"]["id"]):
                    db.delete(granted)
                db.flush()
                assign_role(db, response.json()["user"]["id"], role)
                db.commit()
        return str(response.json()["access_token"])

    def headers(self, token: str | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {token or self.token}"}

    def store(self, token: str | None = None) -> None:
        response = self.client.post(
            "/api/connections",
            headers=self.headers(token),
            json={
                "venue": "binance",
                "environment": "live",
                "credentials": {"api_key": API_KEY, "api_secret": API_SECRET},
            },
        )
        self.assertEqual(response.status_code, 201, response.text)


class InstrumentFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        instruments.clear_cache()
        self.snapshot = instruments.refresh(
            "binance", base_url="http://unused", fetch=lambda _url: EXCHANGE_INFO
        )

    def test_parsing_uses_decimal_and_skips_symbols_without_filters(self):
        btc = self.snapshot.rules["BTCUSDT"]
        self.assertEqual(btc.step_size, Decimal("0.00001"))
        self.assertNotIsInstance(btc.tick_size, float)
        self.assertNotIn("NOFILTERS", self.snapshot.rules)

    def test_a_valid_order_passes(self):
        problems = instruments.check_order(
            self.snapshot, symbol="BTCUSDT", quantity=Decimal("0.1"), price=Decimal("100.01")
        )
        self.assertEqual(problems, [])

    def test_step_size_violation_is_refused(self):
        problems = instruments.check_order(
            self.snapshot, symbol="BTCUSDT", quantity=Decimal("0.000015"), price=Decimal("100.00")
        )
        self.assertTrue(any("step size" in problem for problem in problems), problems)

    def test_tick_size_violation_is_refused(self):
        problems = instruments.check_order(
            self.snapshot, symbol="BTCUSDT", quantity=Decimal("0.001"), price=Decimal("100.001")
        )
        self.assertTrue(any("tick size" in problem for problem in problems), problems)

    def test_minimum_notional_is_refused(self):
        problems = instruments.check_order(
            self.snapshot, symbol="BTCUSDT", quantity=Decimal("0.00001"), price=Decimal("1.00")
        )
        self.assertTrue(any("notional" in problem for problem in problems), problems)

    def test_inactive_symbol_is_refused(self):
        problems = instruments.check_order(
            self.snapshot, symbol="HALTEDUSDT", quantity=Decimal("10"), price=Decimal("1")
        )
        self.assertTrue(any("status" in problem for problem in problems), problems)

    def test_market_order_restriction_is_provider_specific(self):
        self.assertTrue(
            instruments.check_order(self.snapshot, symbol="DOGEUSDT", quantity=Decimal("100"), market=True)
        )
        self.assertEqual(
            instruments.check_order(self.snapshot, symbol="BTCUSDT", quantity=Decimal("0.001"), market=True),
            [],
        )

    def test_missing_metadata_is_refused(self):
        problems = instruments.check_order(None, symbol="BTCUSDT", quantity=Decimal("1"))
        self.assertTrue(any("missing" in problem for problem in problems), problems)

    def test_stale_metadata_is_refused(self):
        stale = instruments.Snapshot(
            venue="binance", fetched_at=datetime.now(UTC) - timedelta(hours=2), rules=self.snapshot.rules
        )
        problems = instruments.check_order(
            stale, symbol="BTCUSDT", quantity=Decimal("0.001"), price=Decimal("100.00")
        )
        self.assertTrue(any("stale" in problem for problem in problems), problems)

    def test_unknown_symbol_is_refused(self):
        problems = instruments.check_order(self.snapshot, symbol="NOPEUSDT", quantity=Decimal("1"))
        self.assertTrue(any("not listed" in problem for problem in problems), problems)


class ConnectionHealthTests(Stage12Base):
    def test_a_proven_connection_is_connected_with_latency(self):
        self.store()
        response = self.client.post(
            "/api/connections/binance/live/health/check",
            headers=self.headers(),
            params={"base_url": self.base_url},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["status"], health.CONNECTED)
        self.assertIsNotNone(body["last_success_at"])
        self.assertIsNotNone(body["latency_ms"])

    def test_credentials_alone_never_make_a_connection_connected(self):
        self.store()
        response = self.client.get("/api/connections/binance/live/health", headers=self.headers())
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertFalse(body["checked"])
        self.assertEqual(body["status"], health.UNKNOWN)

    def test_invalid_credentials_are_auth_failed_and_redacted(self):
        self.store()
        _Handler.mode = "unauthorized"
        response = self.client.post(
            "/api/connections/binance/live/health/check",
            headers=self.headers(),
            params={"base_url": self.base_url},
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIn(body["status"], {health.AUTH_FAILED, health.DISCONNECTED, health.UNKNOWN})
        self.assertNotIn(API_SECRET, response.text)
        self.assertNotIn(API_KEY, response.text)

    def test_rate_limiting_is_classified(self):
        self.store()
        _Handler.mode = "rate_limited"
        response = self.client.post(
            "/api/connections/binance/live/health/check",
            headers=self.headers(),
            params={"base_url": self.base_url},
        )
        body = response.json()
        self.assertIn(body["status"], {health.RATE_LIMITED, health.DISCONNECTED, health.UNKNOWN})
        self.assertNotIn(API_SECRET, response.text)

    def test_provider_outage_is_reported_not_raised(self):
        self.store()
        _Handler.mode = "down"
        response = self.client.post(
            "/api/connections/binance/live/health/check",
            headers=self.headers(),
            params={"base_url": self.base_url},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotEqual(response.json()["status"], health.CONNECTED)

    def test_recovery_after_failure_updates_last_success(self):
        self.store()
        _Handler.mode = "down"
        first = self.client.post(
            f"/api/connections/binance/live/health/check?base_url={self.base_url}", headers=self.headers()
        )
        _Handler.mode = "ok"
        second = self.client.post(
            f"/api/connections/binance/live/health/check?base_url={self.base_url}", headers=self.headers()
        )
        self.assertNotEqual(first.json()["status"], health.CONNECTED)
        self.assertEqual(second.json()["status"], health.CONNECTED)
        self.assertTrue(second.json()["last_success_at"])

    def test_a_failing_connection_does_not_affect_another_user(self):
        self.store()
        other = self.register("stage12-neighbour@example.com")
        _Handler.mode = "down"
        self.client.post(
            f"/api/connections/binance/live/health/check?base_url={self.base_url}", headers=self.headers()
        )
        theirs = self.client.get("/api/connections/binance/live/health", headers=self.headers(other))
        self.assertFalse(theirs.json()["checked"])

    def test_stale_health_is_flagged(self):
        self.store()
        self.client.post(
            f"/api/connections/binance/live/health/check?base_url={self.base_url}", headers=self.headers()
        )
        with SessionLocal() as db:
            from app.models import ConnectionHealth

            row = db.query(ConnectionHealth).first()
            row.checked_at = datetime.now(UTC) - timedelta(hours=2)
            db.commit()
        body = self.client.get("/api/connections/binance/live/health", headers=self.headers()).json()
        self.assertTrue(body["stale"])

    def test_health_never_exposes_the_secret(self):
        self.store()
        body = self.client.post(
            f"/api/connections/binance/live/health/check?base_url={self.base_url}", headers=self.headers()
        )
        self.assertNotIn(API_SECRET, body.text)
        self.assertNotIn(API_KEY, body.text)


class CredentialRotationTests(Stage12Base):
    def test_rotation_replaces_the_secret_and_returns_to_unverified(self):
        self.store()
        response = self.client.post(
            "/api/connections/binance/live/credentials/rotate",
            headers=self.headers(),
            json={"venue": "binance", "credentials": {"api_key": API_KEY, "api_secret": NEW_SECRET}},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "configured_unverified")
        self.assertNotIn(NEW_SECRET, response.text)
        self.assertNotIn(API_SECRET, response.text)

    def test_rotation_preserves_encryption_and_verifies_with_the_new_secret(self):
        self.store()
        self.client.post(
            "/api/connections/binance/live/credentials/rotate",
            headers=self.headers(),
            json={"venue": "binance", "credentials": {"api_key": API_KEY, "api_secret": NEW_SECRET}},
        )
        from app.security.crypto import decrypt_token
        from app.models import BrokerConnection

        with SessionLocal() as db:
            row = db.query(BrokerConnection).first()
            self.assertTrue(row.encrypted_credentials)
            self.assertNotIn(NEW_SECRET, row.encrypted_credentials)
            self.assertEqual(json.loads(decrypt_token(row.encrypted_credentials))["api_secret"], NEW_SECRET)
        verified = self.client.post(
            f"/api/connections/binance/live/verify?base_url={self.base_url}", headers=self.headers()
        )
        self.assertEqual(verified.status_code, 200, verified.text)

    def test_incomplete_replacement_is_refused(self):
        self.store()
        response = self.client.post(
            "/api/connections/binance/live/credentials/rotate",
            headers=self.headers(),
            json={"venue": "binance", "credentials": {"api_key": API_KEY}},
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertNotIn(API_SECRET, response.text)

    def test_rotation_of_a_missing_connection_is_refused(self):
        response = self.client.post(
            "/api/connections/binance/live/credentials/rotate",
            headers=self.headers(),
            json={"venue": "binance", "credentials": {"api_key": API_KEY, "api_secret": NEW_SECRET}},
        )
        self.assertEqual(response.status_code, 400, response.text)

    def test_a_viewer_cannot_rotate(self):
        self.store()
        viewer = self.register("stage12-viewer@example.com", role="viewer")
        response = self.client.post(
            "/api/connections/binance/live/credentials/rotate",
            headers=self.headers(viewer),
            json={"venue": "binance", "credentials": {"api_key": API_KEY, "api_secret": NEW_SECRET}},
        )
        self.assertEqual(response.status_code, 403, response.text)

    def test_history_records_the_event_without_secrets(self):
        self.store()
        self.client.post(
            "/api/connections/binance/live/credentials/rotate",
            headers=self.headers(),
            json={"venue": "binance", "credentials": {"api_key": API_KEY, "api_secret": NEW_SECRET}},
        )
        response = self.client.get(
            "/api/connections/binance/live/credentials/history", headers=self.headers()
        )
        self.assertEqual(response.status_code, 200, response.text)
        history = response.json()
        self.assertEqual(history[0]["action"], "rotated")
        self.assertNotIn(NEW_SECRET, response.text)
        self.assertNotIn(API_SECRET, response.text)

    def test_another_user_cannot_see_the_history(self):
        self.store()
        self.client.post(
            "/api/connections/binance/live/credentials/rotate",
            headers=self.headers(),
            json={"venue": "binance", "credentials": {"api_key": API_KEY, "api_secret": NEW_SECRET}},
        )
        other = self.register("stage12-other@example.com")
        response = self.client.get(
            "/api/connections/binance/live/credentials/history", headers=self.headers(other)
        )
        self.assertEqual(response.json(), [])


class MatrixAndInstrumentApiTests(Stage12Base):
    def test_instruments_are_data_required_before_any_fetch(self):
        body = self.client.get("/api/connections/binance/live/instruments", headers=self.headers()).json()
        self.assertEqual(body["status"], "DATA_REQUIRED")
        self.assertTrue(body["stale"])

    def test_instruments_after_a_refresh_report_freshness_and_public_only_evidence(self):
        instruments.refresh("binance", base_url=self.base_url, fetch=lambda _u: EXCHANGE_INFO)
        body = self.client.get("/api/connections/binance/live/instruments", headers=self.headers()).json()
        self.assertEqual(body["status"], "IMPLEMENTED")
        self.assertEqual(body["symbols"], 3)
        self.assertFalse(body["stale"])
        self.assertIn("public metadata only", body["evidence"])

    def test_matrix_instruments_row_follows_the_cache(self):
        from app.accounts import provider_matrix

        before = {row.capability: row for row in provider_matrix.matrix("binance")}
        self.assertEqual(before["instruments"].status, provider_matrix.DATA_REQUIRED)
        instruments.refresh("binance", base_url=self.base_url, fetch=lambda _u: EXCHANGE_INFO)
        after = {row.capability: row for row in provider_matrix.matrix("binance")}
        self.assertEqual(after["instruments"].status, provider_matrix.IMPLEMENTED)
        self.assertEqual(after["submit"].status, provider_matrix.IMPLEMENTED)

    def test_public_metadata_never_verifies_trading_capability(self):
        instruments.refresh("binance", base_url=self.base_url, fetch=lambda _u: EXCHANGE_INFO)
        from app.accounts import provider_matrix

        rows = {row.capability: row for row in provider_matrix.matrix("binance")}
        for capability in ("submit", "sandbox_connection", "live_authentication", "balance"):
            self.assertNotEqual(rows[capability].status, provider_matrix.VERIFIED, capability)
        self.assertEqual(provider_matrix.summary()["providers_with_verified_capability"], [])
