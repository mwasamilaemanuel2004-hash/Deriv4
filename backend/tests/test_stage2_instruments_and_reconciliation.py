"""Stage 2: persistent instrument rules, account-state sync and one reconciliation path.

The venue is a local fake that recomputes the HMAC, as in stages 1.4 and 1.5. No provider evidence is implied.
"""

import hashlib
import hmac
import json
import threading
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import support  # noqa: F401
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.accounts import instruments, sync
from app.database import SessionLocal
from app.execution.context import resolve_account_context
from app.execution.providers import binance as binance_client
from app.execution.providers import BinanceAccountAdapter
from app.execution.credentials import CredentialUnavailable
from app.execution.gateway import GatewayError
from app.execution.reconciliation import reconcile_account
from app.main import app
from app.models import ExecutionReconciliation, Incident, Instrument, Order, PortfolioSnapshot, Position
from app.security import withdrawal
from app.workers.handlers import default_handlers

PASSWORD = "password1234"
KEY, SECRET = "stage2-key-0001", "stage2-secret-0001"

EXCHANGE_INFO = {
    "symbols": [
        {
            "symbol": "BTCUSDT",
            "status": "TRADING",
            "baseAsset": "BTC",
            "quoteAsset": "USDT",
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.01000000"},
                {
                    "filterType": "LOT_SIZE",
                    "stepSize": "0.00001000",
                    "minQty": "0.00001000",
                    "maxQty": "9000",
                },
                {"filterType": "MIN_NOTIONAL", "minNotional": "5.00000000"},
                {"filterType": "MARKET_LOT_SIZE", "stepSize": "0.00001000"},
            ],
            "quotePrecision": 8,
            "baseAssetPrecision": 8,
        }
    ]
}


class _FakeVenue(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    mode = "ok"

    def _reply(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self, method: str) -> None:
        parsed = urlparse(self.path)
        pairs = [part.split("=", 1) for part in parsed.query.split("&") if part]
        signature = ""
        kept: list[tuple[str, str]] = []
        for key, value in pairs:
            if key == "signature":
                signature = value
            else:
                kept.append((key, value))
        canonical = "&".join(f"{key}={value}" for key, value in sorted(kept))
        expected = hmac.new(SECRET.encode(), canonical.encode(), hashlib.sha256).hexdigest()
        if signature != expected:
            self._reply({"code": -1022, "msg": "bad signature"}, 401)
            return
        if type(self).mode == "error":
            self._reply({"code": -1001, "msg": "internal error"}, 500)
            return
        if parsed.path == "/api/v3/account":
            self._reply({"balances": [{"asset": "USDT", "free": "250.50", "locked": "10.00"}]})
        elif parsed.path == "/api/v3/myTrades":
            self._reply(
                [{"id": 9, "qty": "0.001", "price": "60000", "commission": "0.000001", "time": 1767225600000}]
            )
        else:
            self._reply({})

    def do_GET(self) -> None:  # noqa: N802
        self._handle("GET")

    def log_message(self, *args: object) -> None:
        return


class InstrumentPersistenceTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        instruments.clear_cache()
        self.session = SessionLocal()

    def tearDown(self) -> None:
        self.session.close()
        instruments.clear_cache()

    def refresh(self, venue: str = "binance", now: datetime | None = None) -> instruments.Snapshot:
        return instruments.refresh(
            venue, base_url="http://unused", fetch=lambda _u: EXCHANGE_INFO, now=now, session=self.session
        )

    def test_a_snapshot_survives_clearing_memory(self):
        self.refresh()
        instruments.clear_cache()
        self.assertIsNone(instruments.cached("binance"))
        restored = instruments.cached("binance", self.session)
        self.assertIsNotNone(restored)
        self.assertEqual(restored.rules["BTCUSDT"].tick_size, Decimal("0.01"))

    def test_rules_keep_decimal_precision(self):
        self.refresh()
        row = self.session.execute(select(Instrument).where(Instrument.symbol == "BTCUSDT")).scalar_one()
        self.assertEqual(row.tick_size, Decimal("0.01"))
        self.assertEqual(row.step_size, Decimal("0.00001"))
        self.assertEqual(row.min_notional, Decimal("5"))
        self.assertEqual(row.rules_source, "binance:exchangeInfo")
        self.assertIsNotNone(row.rules_expires_at)

    def test_version_increases_on_each_refresh(self):
        self.refresh(now=datetime(2026, 12, 30, 9, 0, tzinfo=UTC))
        self.refresh(now=datetime(2026, 12, 30, 9, 1, tzinfo=UTC))
        row = self.session.execute(select(Instrument).where(Instrument.symbol == "BTCUSDT")).scalar_one()
        self.assertEqual(row.rules_version, 2)

    def test_an_old_snapshot_is_marked_stale(self):
        snapshot = self.refresh(now=datetime.now(UTC) - timedelta(hours=2))
        self.assertTrue(snapshot.is_stale())

    def test_a_failed_refresh_keeps_the_last_valid_snapshot(self):
        self.refresh()
        with self.assertRaises(ValueError):
            instruments.refresh(
                "binance",
                base_url="http://unused",
                fetch=lambda _u: (_ for _ in ()).throw(ValueError("down")),
                session=self.session,
            )
        instruments.clear_cache()
        restored = instruments.cached("binance", self.session)
        self.assertIsNotNone(restored)
        self.assertIn("BTCUSDT", restored.rules)

    def test_one_provider_never_borrows_anothers_rules(self):
        self.refresh("binance")
        instruments.clear_cache()
        self.assertIsNone(instruments.cached("bybit", self.session))

    def test_incomplete_rows_are_skipped_not_guessed(self):
        self.refresh()
        row = self.session.execute(select(Instrument).where(Instrument.symbol == "BTCUSDT")).scalar_one()
        row.tick_size = None
        self.session.commit()
        instruments.clear_cache()
        self.assertIsNone(instruments.cached("binance", self.session))

    def test_persisted_custom_expiry_survives_cache_restart(self):
        now = datetime.now(UTC)
        snapshot = instruments.refresh(
            "binance",
            base_url="http://unused",
            fetch=lambda _u: EXCHANGE_INFO,
            now=now - timedelta(minutes=10),
            session=self.session,
            ttl=timedelta(minutes=30),
        )
        self.assertFalse(snapshot.is_stale(now, timedelta(hours=1)))
        instruments.clear_cache()
        restored = instruments.cached("binance", self.session, now=now)
        self.assertIsNotNone(restored)
        self.assertEqual(restored.expires_at, snapshot.expires_at)
        self.assertFalse(restored.is_stale(now, timedelta(hours=1)))

    def test_persisted_expiry_refuses_rules_even_when_caller_ttl_is_longer(self):
        now = datetime.now(UTC)
        instruments.refresh(
            "binance",
            base_url="http://unused",
            fetch=lambda _u: EXCHANGE_INFO,
            now=now - timedelta(minutes=10),
            session=self.session,
            ttl=timedelta(minutes=5),
        )
        instruments.clear_cache()
        restored = instruments.cached("binance", self.session, now=now)
        self.assertIsNotNone(restored)
        self.assertTrue(restored.is_stale(now, timedelta(hours=1)))
        self.assertTrue(
            instruments.check_order(
                restored,
                symbol="BTCUSDT",
                quantity=Decimal("0.001"),
                price=Decimal("60000"),
                now=now,
                ttl=timedelta(hours=1),
            )
        )

    def test_reload_uses_only_the_latest_metadata_generation(self):
        old_payload = {
            "symbols": EXCHANGE_INFO["symbols"]
            + [
                {
                    **EXCHANGE_INFO["symbols"][0],
                    "symbol": "OLDUSDT",
                }
            ]
        }
        first = datetime.now(UTC) - timedelta(minutes=1)
        instruments.refresh(
            "binance",
            base_url="http://unused",
            fetch=lambda _u: old_payload,
            now=first,
            session=self.session,
        )
        instruments.refresh(
            "binance",
            base_url="http://unused",
            fetch=lambda _u: EXCHANGE_INFO,
            now=first + timedelta(seconds=1),
            session=self.session,
        )
        instruments.clear_cache()
        restored = instruments.cached("binance", self.session, now=first + timedelta(seconds=2))
        self.assertIsNotNone(restored)
        self.assertEqual(set(restored.rules), {"BTCUSDT"})


class AccountSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeVenue)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        support.fresh_database()
        _FakeVenue.mode = "ok"
        response = self.client.post(
            "/api/auth/register",
            json={"email": f"s2-{self._testMethodName}@example.com", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.user_id = int(response.json()["user"]["id"])
        token = response.json()["access_token"]
        stored = self.client.post(
            "/api/connections",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "venue": "binance",
                "environment": "live",
                "label": "main",
                "permission": "FULL_TRADING",
                "credentials": {"api_key": KEY, "api_secret": SECRET},
            },
        )
        self.assertEqual(stored.status_code, 201, stored.text)

    def adapter(self) -> BinanceAccountAdapter:
        return BinanceAccountAdapter(
            binance_client.BinanceAccountClient(api_key=KEY, api_secret=SECRET, base_url=self.base_url)
        )

    def test_balances_are_stored_with_provenance(self):
        with SessionLocal() as db:
            state = sync.sync_account_state(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                label="main",
                adapter=self.adapter(),
            )
            self.assertEqual(state.balances["USDT"], (Decimal("250.50"), Decimal("10.00")))
            rows = list(db.execute(select(PortfolioSnapshot)).scalars())
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0].provenance.startswith("provider:binance:"))
            self.assertEqual(rows[0].currency, "USDT")

    def test_a_provider_failure_writes_nothing_and_invents_no_position(self):
        _FakeVenue.mode = "error"
        with SessionLocal() as db:
            with self.assertRaises(binance_client.BinanceRejected):
                sync.sync_account_state(
                    db,
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    label="main",
                    adapter=self.adapter(),
                )
            self.assertEqual(len(list(db.execute(select(PortfolioSnapshot)).scalars())), 0)
            self.assertEqual(len(list(db.execute(select(Position)).scalars())), 0)

    def test_sync_never_touches_another_users_account(self):
        with SessionLocal() as db:
            with self.assertRaises((GatewayError, CredentialUnavailable)):
                sync.sync_account_state(
                    db,
                    user_id=self.user_id + 1,
                    venue="binance",
                    environment="live",
                    label="main",
                    adapter=self.adapter(),
                )
            self.assertEqual(len(list(db.execute(select(PortfolioSnapshot)).scalars())), 0)


class ReconciliationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeVenue)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        support.fresh_database()
        _FakeVenue.mode = "ok"
        response = self.client.post(
            "/api/auth/register",
            json={"email": f"r-{self._testMethodName}@example.com", "password": PASSWORD},
        )
        self.user_id = int(response.json()["user"]["id"])
        token = response.json()["access_token"]
        self.client.post(
            "/api/connections",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "venue": "binance",
                "environment": "live",
                "label": "main",
                "permission": "FULL_TRADING",
                "credentials": {"api_key": KEY, "api_secret": SECRET},
            },
        )
        with SessionLocal() as db:
            db.add(
                Order(
                    user_id=self.user_id,
                    provider="binance",
                    symbol="BTCUSDT",
                    side="buy",
                    quantity=Decimal("0.001"),
                    status="filled",
                    idempotency_key=f"s2-{self._testMethodName}",
                    provider_order_id="4242",
                )
            )
            db.commit()

    def scoped(self):
        with SessionLocal() as db:
            return resolve_account_context(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                strategy_key="reconciliation",
                label="main",
                base_url=self.base_url,
            )

    def test_a_clean_run_is_recorded_with_its_context(self):
        with SessionLocal() as db:
            outcome = reconcile_account(db, scoped=self.scoped())
            runs = list(db.execute(select(ExecutionReconciliation)).scalars())
        # No local execution rows exist, so "discrepancies" is the correct answer here; "failed" would not be.
        self.assertIn(outcome.status, {"matched", "discrepancies"})
        self.assertEqual(len(runs), 1, "the gateway and worker must share one canonical run record")
        self.assertEqual(outcome.run_id, runs[0].id)
        self.assertEqual(runs[0].user_id, self.user_id)
        self.assertEqual(runs[0].environment, "live")
        self.assertIsNotNone(runs[0].connection_id)
        self.assertIsNotNone(runs[0].started_at)
        self.assertIsNotNone(runs[0].finished_at)

    def test_a_provider_failure_is_a_failed_run_with_an_incident_not_a_match(self):
        _FakeVenue.mode = "error"
        with SessionLocal() as db:
            outcome = reconcile_account(db, scoped=self.scoped())
            incidents = list(db.execute(select(Incident)).scalars())
        self.assertEqual(outcome.status, "failed")
        self.assertEqual(outcome.error_class, "venue_error")
        self.assertEqual(outcome.discrepancies[0]["kind"], "reconciliation_failed")
        self.assertEqual(len(incidents), 1)
        with SessionLocal() as db:
            runs = list(db.execute(select(ExecutionReconciliation)).scalars())
        self.assertEqual(len(runs), 1, "a failed provider call must create one failed run, not a phantom match")
        self.assertEqual(runs[0].status, "failed")
        self.assertEqual(incidents[0].source, "execution.reconciliation")

    def test_a_repeat_failure_updates_the_incident_instead_of_duplicating_it(self):
        _FakeVenue.mode = "error"
        with SessionLocal() as db:
            reconcile_account(db, scoped=self.scoped())
            reconcile_account(db, scoped=self.scoped())
            incidents = list(db.execute(select(Incident)).scalars())
        self.assertEqual(len(incidents), 1)

    def test_the_sweep_is_registered_on_the_existing_worker_registry(self):
        kinds = [handler.kind for handler in default_handlers()]
        self.assertIn("execution.reconciliation", kinds)


class WithdrawalRegressionTests(unittest.TestCase):
    def test_no_route_can_withdraw(self):
        paths = {getattr(route, "path", "") for route in app.routes}
        for path in paths:
            if "withdraw" in path:
                self.assertFalse(path.startswith("/api"), path)
        self.assertFalse(withdrawal.withdrawal_allowed())


if __name__ == "__main__":
    unittest.main()
