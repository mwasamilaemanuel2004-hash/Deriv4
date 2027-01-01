"""Stage 3.1: server-side live approval enforcement, risk profile API and exposure maths.

Fixtures only. No provider is contacted, and nothing here claims provider-verified enforcement.
"""

import hashlib
import hmac
import json
import threading
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import support  # noqa: F401
from fastapi.testclient import TestClient

from app.accounts import connections as connection_service, instruments
from app.config import settings
from app.database import SessionLocal
from app.enums import ExecutionMode, MarketDivision, OrderSide, OrderType, RiskVerdict
from app.execution import exposure as exposure_module
from app.execution import readiness as live_readiness
from app.execution.contracts import OrderIntent
from app.execution.context import resolve_account_context
from app.execution.gateway import ExecutionGateway, GatewayError
from app.execution.risk_gate import RiskGateError, evaluate_order
from app.main import app
from app.models import BrokerConnection, ConnectionHealth, Execution, LiveActivation, Order, PortfolioSnapshot, TradingAccount
from app.orchestration.risk_profiles import USER

PASSWORD = "password1234"
KEY, SECRET = "stage31-key", "stage31-secret"

EXCHANGE_INFO = {
    "symbols": [
        {
            "symbol": "BTCUSDT",
            "status": "TRADING",
            "baseAsset": "BTC",
            "quoteAsset": "USDT",
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
                {"filterType": "LOT_SIZE", "stepSize": "0.00001", "minQty": "0.00001", "maxQty": "9000"},
                {"filterType": "MIN_NOTIONAL", "minNotional": "5"},
                {"filterType": "MARKET_LOT_SIZE", "stepSize": "0.00001"},
            ],
            "quotePrecision": 8,
            "baseAssetPrecision": 8,
        }
    ]
}


class _FakeVenue(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _reply(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        pairs = [part.split("=", 1) for part in self.path.split("?", 1)[-1].split("&") if part]
        signature, kept = "", []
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
        self._reply({"balances": [{"asset": "USDT", "free": "250.50", "locked": "0"}], "canTrade": True})

    def log_message(self, *args: object) -> None:
        return


def seed_account(user_id: int, *, equity: str = "1000") -> int:
    with SessionLocal() as db:
        account = TradingAccount(
            user_id=user_id,
            account_type="LIVE",
            login_id=f"binance:{user_id}",
            currency="USD",
            encrypted_token="",
        )
        db.add(account)
        db.commit()
        db.add(
            PortfolioSnapshot(
                account_id=account.id,
                equity=Decimal(equity),
                cash=Decimal(equity),
                gross_exposure=Decimal("0"),
                provenance=f"provider:binance:{account.id}",
                taken_at=datetime.now(UTC),
            )
        )
        db.commit()
        return account.id


def seed_rules() -> None:
    with SessionLocal() as db:
        instruments.refresh(
            "binance",
            base_url="http://unused",
            fetch=lambda _u: EXCHANGE_INFO,
            now=datetime.now(UTC),
            session=db,
        )


def register(client: TestClient, email: str) -> tuple[int, str]:
    response = client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    body = response.json()
    return int(body["user"]["id"]), body["access_token"]


class LiveApprovalTests(unittest.TestCase):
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
        instruments.clear_cache()
        self._live_was = settings.live_trading_enabled
        settings.__dict__["live_trading_enabled"] = True
        self.user_id, token = register(self.client, f"s31-{self._testMethodName}@example.com")
        self.account_id = seed_account(self.user_id)
        with SessionLocal() as db:
            db.add(
                BrokerConnection(
                    user_id=self.user_id,
                    provider="oanda",
                    environment="live",
                    label="separate-id-fixture",
                    status="configured_unverified",
                    encrypted_credentials="fixture-only",
                    metadata_json={"permission": "READ_ONLY"},
                )
            )
            db.commit()
        seed_rules()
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
        self.connection_id = int(stored.json()["connection_id"])
        legacy_account_id = self.account_id
        with SessionLocal() as db:
            verified = connection_service.verify(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                label="main",
                base_url=self.base_url,
            )
            self.assertEqual(verified.status, connection_service.STATUS_CONNECTED)
        with SessionLocal() as db:
            mapped = db.query(TradingAccount).filter_by(
                user_id=self.user_id, connection_id=self.connection_id
            ).one()
            self.account_id = mapped.id
            snapshots = db.query(PortfolioSnapshot).filter_by(account_id=legacy_account_id).all()
            for snapshot in snapshots:
                snapshot.account_id = self.account_id
                snapshot.provenance = f"provider:binance:{self.connection_id}"
            legacy = db.get(TradingAccount, legacy_account_id)
            if legacy is not None:
                db.delete(legacy)
            db.commit()
        with SessionLocal() as db:
            db.add(
                ConnectionHealth(
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    connection_id=self.connection_id,
                    status="CONNECTED",
                    checked_at=datetime.now(UTC),
                )
            )
            db.commit()
        self.token = token

    def tearDown(self) -> None:
        settings.__dict__["live_trading_enabled"] = self._live_was

    def scoped(self, strategy: str = "breakout"):
        with SessionLocal() as db:
            return resolve_account_context(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                strategy_key=strategy,
                label="main",
                base_url=self.base_url,
            )

    def intent(
        self, *, quantity: str = "0.0005", strategy: str = "breakout", symbol: str = "BTCUSDT"
    ) -> OrderIntent:
        return OrderIntent(
            division=MarketDivision.CRYPTO,
            symbol=symbol,
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=Decimal(quantity),
            mode=ExecutionMode.LIVE,
            strategy_key=strategy,
            agent_id="test",
            risk_approval_ref="r",
            idempotency_key=f"s31-{self._testMethodName}-{quantity}-{symbol}",
            provider="binance",
        )

    def approval(self, **overrides):
        params = {
            "quantity": "0.0005",
            "price": "60000",
            "strategy": "breakout",
            "symbol": "BTCUSDT",
            "kill_switch": False,
        }
        params.update(overrides)
        with SessionLocal() as db:
            return evaluate_order(
                db,
                user_id=self.user_id,
                account_id=self.account_id,
                connection_id=self.connection_id,
                venue="binance",
                environment="live",
                strategy_key=params["strategy"],
                symbol=params["symbol"],
                side="buy",
                quantity=Decimal(params["quantity"]),
                price=Decimal(params["price"]),
                kill_switch=params["kill_switch"],
            )

    def gateway(self):
        return ExecutionGateway((self.scoped().adapter,), require_approval=True)

    def test_a_live_order_without_an_approval_is_rejected(self):
        scoped = self.scoped()
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            self.gateway().submit(
                db, user_id=self.user_id, intent=self.intent(), risk_context=None, account=scoped
            )
        self.assertEqual(caught.exception.code, "risk_approval_required")

    def test_live_order_requires_owner_activation_after_risk_approval(self):
        scoped = self.scoped()
        approval = self.approval()
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            self.gateway().submit(
                db,
                user_id=self.user_id,
                intent=self.intent(),
                risk_context=None,
                account=scoped,
                approval=approval,
            )
        self.assertEqual(caught.exception.code, "live_not_activated")
        with SessionLocal() as db:
            self.assertEqual(db.query(Order).count(), 0)

    def test_multiple_same_provider_connections_keep_activation_isolated(self):
        scoped = self.scoped()
        approval = self.approval()
        with SessionLocal() as db:
            other = BrokerConnection(
                user_id=self.user_id,
                provider="binance",
                environment="live",
                label="secondary",
                status="configured_unverified",
                encrypted_credentials="fixture-only",
                metadata_json={"permission": "FULL_TRADING"},
            )
            db.add(other)
            db.flush()
            db.add(
                LiveActivation(
                    user_id=self.user_id,
                    venue="binance",
                    environment="live",
                    connection_id=other.id,
                    active=True,
                    activated_at=datetime.now(UTC),
                )
            )
            db.commit()
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            self.gateway().submit(
                db,
                user_id=self.user_id,
                intent=self.intent(),
                risk_context=None,
                account=scoped,
                approval=approval,
            )
        self.assertEqual(caught.exception.code, "live_not_activated")
        with SessionLocal() as db:
            self.assertEqual(db.query(Order).count(), 0)
        readiness = self.client.get(
            "/api/connections/binance/live/live-readiness",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(readiness.status_code, 200, readiness.text)
        self.assertEqual(readiness.json()["state"], "LIVE_BLOCKED")
        self.assertIn("connection_selection_unambiguous", readiness.json()["blocking_gates"])
        self.assertEqual(readiness.json()["matching_connections"], 2)
        selected = self.client.get(
            "/api/connections/binance/live/live-readiness",
            headers={"Authorization": f"Bearer {self.token}"},
            params={"connection_id": self.connection_id},
        )
        self.assertEqual(selected.status_code, 200, selected.text)
        self.assertTrue(selected.json()["gates"]["connection_selection_unambiguous"]["passed"])
        self.assertFalse(selected.json()["activation"]["active"])

    def test_readiness_requires_provider_reported_trade_permission(self):
        with SessionLocal() as db:
            connection = db.get(BrokerConnection, self.connection_id)
            self.assertIsNotNone(connection)
            connection.metadata_json = {**(connection.metadata_json or {}), "permission": "FULL_TRADING", "can_trade": False}
            db.commit()
            result = live_readiness.evaluate(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                connection_id=self.connection_id,
            )
        self.assertFalse(result["gates"]["trading_permission"]["passed"])
        self.assertIn("provider reports can_trade=False", result["gates"]["trading_permission"]["detail"])
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            resolve_account_context(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                strategy_key="breakout",
                connection_id=self.connection_id,
            )
        self.assertEqual(caught.exception.code, "provider_trading_disabled")
    def test_live_context_rejects_stale_provider_verification(self):
        with SessionLocal() as db:
            connection = db.get(BrokerConnection, self.connection_id)
            self.assertIsNotNone(connection)
            connection.last_verified_at = datetime.now(UTC) - timedelta(minutes=30)
            db.commit()
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            resolve_account_context(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                strategy_key="breakout",
                connection_id=self.connection_id,
            )
        self.assertEqual(caught.exception.code, "connection_stale")
    def test_mt5_readiness_requires_secure_bridge_and_strong_hmac_secret(self):
        old_url, old_secret = settings.mt5_demo_bridge_url, settings.mt5_bridge_secret
        cases = (
            ("", ""),
            ("http://remote.example:8787", "bridge-secret-that-is-long-enough-012345"),
            ("https://mt5.example.test", "too-short"),
            ("https://user:pass@mt5.example.test", "bridge-secret-that-is-long-enough-012345"),
            ("https://mt5.example.test:bad", "bridge-secret-that-is-long-enough-012345"),
            ("https://mt5.example.test?token=secret", "bridge-secret-that-is-long-enough-012345"),
        )
        try:
            for url, secret in cases:
                settings.__dict__["mt5_demo_bridge_url"] = url
                settings.__dict__["mt5_bridge_secret"] = secret
                with SessionLocal() as db:
                    result = live_readiness.evaluate(
                        db, user_id=self.user_id, venue="mt5", environment="demo"
                    )
                self.assertFalse(result["gates"]["terminal_bridge_configured"]["passed"])
                self.assertIn("terminal_bridge_configured", result["blocking_gates"])
                self.assertEqual(result["state"], live_readiness.LIVE_BLOCKED)
        finally:
            settings.__dict__["mt5_demo_bridge_url"] = old_url
            settings.__dict__["mt5_bridge_secret"] = old_secret

    def test_loopback_mt5_bridge_is_configured_but_does_not_prove_order_submission(self):
        old_url, old_secret = settings.mt5_demo_bridge_url, settings.mt5_bridge_secret
        settings.__dict__["mt5_demo_bridge_url"] = "http://127.0.0.1:8787"
        settings.__dict__["mt5_bridge_secret"] = "0123456789abcdef0123456789abcdef"
        try:
            with SessionLocal() as db:
                result = live_readiness.evaluate(
                    db, user_id=self.user_id, venue="mt5", environment="demo"
                )
            self.assertTrue(result["gates"]["terminal_bridge_configured"]["passed"])
            self.assertFalse(result["gates"]["order_submission_verified"]["passed"])
            self.assertNotEqual(result["state"], live_readiness.LIVE_READY)
        finally:
            settings.__dict__["mt5_demo_bridge_url"] = old_url
            settings.__dict__["mt5_bridge_secret"] = old_secret

    def test_an_expired_approval_is_rejected(self):
        approval = self.approval()
        later = approval.expires_at + timedelta(seconds=1)
        with SessionLocal() as db:
            self.assertFalse(
                approval.matches(
                    self.intent(), user_id=self.user_id, connection_id=self.connection_id, now=later
                )
            )
            with self.assertRaises(RiskGateError) as caught:
                approval.revalidate(
                    db, connection_id=self.connection_id, venue="binance", symbol="BTCUSDT", now=later
                )
        self.assertEqual(caught.exception.code, "approval_expired")

    def test_approval_records_distinct_trading_and_broker_account_ids(self):
        approval = self.approval()
        self.assertEqual(approval.detail["account_id"], self.account_id)
        self.assertEqual(approval.detail["connection_id"], self.connection_id)
        self.assertNotEqual(self.account_id, self.connection_id)

    def test_revalidation_refuses_a_different_broker_connection(self):
        approval = self.approval()
        with SessionLocal() as db, self.assertRaises(RiskGateError) as caught:
            approval.revalidate(db, connection_id=self.connection_id + 1, venue="binance", symbol="BTCUSDT")
        self.assertEqual(caught.exception.code, "approval_binding_mismatch")

    def test_an_approval_for_another_account_is_rejected(self):
        approval = self.approval()
        self.assertFalse(
            approval.matches(
                self.intent(),
                user_id=self.user_id,
                connection_id=self.connection_id + 1,
                now=datetime.now(UTC),
            )
        )

    def test_an_approval_for_another_strategy_is_rejected(self):
        approval = self.approval()
        self.assertFalse(
            approval.matches(
                self.intent(strategy="mean_reversion"),
                user_id=self.user_id,
                connection_id=self.connection_id,
                now=datetime.now(UTC),
            )
        )

    def test_an_approval_for_another_symbol_is_rejected(self):
        approval = self.approval()
        self.assertFalse(
            approval.matches(
                self.intent(symbol="ETHUSDT"),
                user_id=self.user_id,
                connection_id=self.connection_id,
                now=datetime.now(UTC),
            )
        )

    def test_an_approval_for_another_quantity_is_rejected(self):
        approval = self.approval()
        self.assertFalse(
            approval.matches(
                self.intent(quantity="0.0007"),
                user_id=self.user_id,
                connection_id=self.connection_id,
                now=datetime.now(UTC),
            )
        )

    def test_an_approval_cannot_be_reused_for_a_second_order(self):
        approval = self.approval()
        with SessionLocal() as db:
            self.assertTrue(approval.consume(db, order_id=1))
            self.assertFalse(approval.consume(db, order_id=2))
        consumed = self.approval()
        with SessionLocal() as db:
            self.assertTrue(consumed.consume(db, order_id=3))
            with self.assertRaises(RiskGateError) as caught:
                consumed.revalidate(db, connection_id=self.connection_id, venue="binance", symbol="BTCUSDT")
        self.assertEqual(caught.exception.code, "approval_consumed")

    def test_concurrent_claims_allow_exactly_one_winner(self):
        approval = self.approval()
        results: list[bool] = []
        lock = threading.Lock()

        def claim(order_id: int) -> None:
            with SessionLocal() as db:
                won = approval.consume(db, order_id=order_id)
            with lock:
                results.append(won)

        threads = [threading.Thread(target=claim, args=(index,)) for index in range(1, 6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(1 for won in results if won), 1, results)

    def test_a_veto_approval_never_reaches_the_venue(self):
        scoped = self.scoped()
        approval = self.approval(kill_switch=True)
        self.assertEqual(approval.verdict, RiskVerdict.EMERGENCY_STOP)
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            self.gateway().submit(
                db,
                user_id=self.user_id,
                intent=self.intent(),
                risk_context=None,
                account=scoped,
                approval=approval,
            )
        self.assertEqual(caught.exception.code, "risk_veto")

    def test_a_stale_snapshot_blocks_a_live_approval(self):
        with SessionLocal() as db:
            db.query(PortfolioSnapshot).delete()
            db.add(
                PortfolioSnapshot(
                    account_id=self.account_id,
                    equity=Decimal("1000"),
                    cash=Decimal("1000"),
                    gross_exposure=Decimal("0"),
                    provenance=f"provider:binance:{self.account_id}",
                    taken_at=datetime.now(UTC) - timedelta(hours=1),
                )
            )
            db.commit()
            with self.assertRaises(RiskGateError) as caught:
                evaluate_order(
                    db,
                    user_id=self.user_id,
                    account_id=self.account_id,
                    connection_id=self.connection_id,
                    venue="binance",
                    environment="live",
                    strategy_key="breakout",
                    symbol="BTCUSDT",
                    side="buy",
                    quantity=Decimal("0.0005"),
                    price=Decimal("60000"),
                )
        self.assertEqual(caught.exception.code, "account_state_stale")


class ExposureTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        self.user_id, _ = register(TestClient(app), f"s31e-{self._testMethodName}@example.com")
        self.account_id = seed_account(self.user_id)

    def add_order(self, *, quantity: str, status: str, price: str | None, filled: str = "0") -> int:
        with SessionLocal() as db:
            order = Order(
                user_id=self.user_id,
                account_id=self.account_id,
                provider="binance",
                symbol="BTCUSDT",
                side="buy",
                order_type="limit",
                quantity=Decimal(quantity),
                limit_price=None if price is None else Decimal(price),
                status=status,
                idempotency_key=f"k-{quantity}-{status}-{price}-{filled}-{datetime.now(UTC).timestamp()}",
                strategy_key="breakout",
            )
            db.add(order)
            db.commit()
            if Decimal(filled) > 0:
                db.add(
                    Execution(
                        order_id=order.id,
                        provider="binance",
                        filled_quantity=Decimal(filled),
                        fill_price=None if price is None else Decimal(price),
                        status="filled",
                    )
                )
                db.commit()
            return order.id

    def compute(self):
        with SessionLocal() as db:
            return exposure_module.compute(db, account_id=self.account_id, venue="binance")

    def test_a_partial_fill_is_counted_once(self):
        self.add_order(quantity="2", status="partially_filled", price="100", filled="1")
        exposure = self.compute()
        symbol = exposure.symbols["BTCUSDT"]
        self.assertEqual(symbol.pending_quantity, Decimal("1"))
        self.assertEqual(symbol.filled_quantity, Decimal("1"))
        self.assertEqual(exposure.pending_notional, Decimal("100"))
        self.assertEqual(exposure.filled_notional, Decimal("100"))
        self.assertIn("partial_fill_pending_remainder", exposure.reasons)

    def test_a_cancelled_order_adds_no_pending_exposure(self):
        self.add_order(quantity="3", status="cancelled", price="100")
        exposure = self.compute()
        self.assertEqual(exposure.pending_notional, Decimal("0"))
        self.assertEqual(exposure.symbols["BTCUSDT"].cancelled_quantity, Decimal("3"))

    def test_an_uncertain_order_is_counted_conservatively_and_explained(self):
        self.add_order(quantity="2", status="unknown", price="100")
        exposure = self.compute()
        self.assertEqual(exposure.pending_notional, Decimal("200"))
        self.assertFalse(exposure.complete)
        self.assertIn("uncertain_order_state", exposure.reasons)

    def test_an_unpriced_order_is_reported_not_invented(self):
        self.add_order(quantity="2", status="submitted", price=None)
        exposure = self.compute()
        self.assertIn("BTCUSDT", exposure.unpriced_symbols)
        self.assertIn("unpriced_pending_order", exposure.reasons)
        self.assertEqual(exposure.pending_notional, Decimal("0"))

    def test_strategy_exposure_is_attributed(self):
        self.add_order(quantity="2", status="submitted", price="100")
        exposure = self.compute()
        self.assertEqual(exposure.strategies["breakout"], Decimal("200"))


class RiskProfileApiTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        instruments.clear_cache()
        self.client = TestClient(app)
        self.user_id, self.token = register(self.client, f"s31api-{self._testMethodName}@example.com")
        self.account_id = seed_account(self.user_id)
        with SessionLocal() as db:
            connection = BrokerConnection(
                user_id=self.user_id,
                provider="binance",
                environment="live",
                label="risk-profile-fixture",
                status="connected",
                encrypted_credentials="fixture-only",
            )
            db.add(connection)
            db.flush()
            account = db.get(TradingAccount, self.account_id)
            assert account is not None
            account.connection_id = connection.id
            self.connection_id = connection.id
            db.commit()
        seed_rules()
        self.auth = {"Authorization": f"Bearer {self.token}"}

    def post_profile(self, **body):
        payload = {
            "scope": USER,
            "parameters": {"max_notional": "500"},
            "reason": "test",
            "environment": "live",
        }
        payload.update(body)
        return self.client.post("/api/risk/profiles", headers=self.auth, json=payload)

    def test_profiles_require_authentication(self):
        self.assertEqual(self.client.get("/api/risk/profiles").status_code, 401)

    def test_another_users_profile_is_not_visible(self):
        other_id, other_token = register(self.client, f"s31other-{self._testMethodName}@example.com")
        created = self.client.post(
            "/api/risk/profiles",
            headers={"Authorization": f"Bearer {other_token}"},
            json={
                "scope": USER,
                "parameters": {"max_notional": "10"},
                "reason": "theirs",
                "environment": "live",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        profile_id = created.json()["id"]
        mine = self.client.get("/api/risk/profiles", headers=self.auth).json()
        self.assertEqual(mine["profiles"], [])
        self.assertEqual(
            self.client.get(
                f"/api/risk/profiles/compare?left={profile_id}&right={profile_id}", headers=self.auth
            ).status_code,
            404,
        )
        self.assertNotEqual(other_id, self.user_id)

    def test_creating_a_profile_appends_a_version_and_keeps_history(self):
        first = self.post_profile(parameters={"max_notional": "500"})
        second = self.post_profile(parameters={"max_notional": "250"}, reason="tighter")
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(second.status_code, 201, second.text)
        self.assertEqual(second.json()["version"], 2)
        history_response = self.client.get(
            "/api/risk/profiles/history", headers=self.auth, params={"scope": USER, "environment": "live"}
        ).json()
        self.assertEqual([row["version"] for row in history_response["versions"]], [1, 2])
        self.assertEqual(history_response["versions"][0]["parameters"]["max_notional"], "500")
        compare = self.client.get(
            f"/api/risk/profiles/compare?left={first.json()['id']}&right={second.json()['id']}",
            headers=self.auth,
        ).json()
        self.assertEqual(compare["changes"], [{"parameter": "max_notional", "from": "500", "to": "250"}])

    def test_deactivating_appends_a_disabled_version(self):
        created = self.post_profile()
        toggled = self.client.post(f"/api/risk/profiles/{created.json()['id']}/deactivate", headers=self.auth)
        self.assertEqual(toggled.status_code, 200, toggled.text)
        self.assertFalse(toggled.json()["enabled"])
        effective = self.client.get(
            "/api/risk/effective",
            headers=self.auth,
            params={
                "account_id": self.account_id,
                "strategy_key": "breakout",
                "venue": "binance",
                "environment": "live",
            },
        ).json()
        self.assertNotIn("max_notional", effective["parameters"])

    def test_a_profile_cannot_weaken_a_global_hard_limit(self):
        hard = self.client.get("/api/risk/limits", headers=self.auth).json()["hard_limits"]
        self.assertEqual(hard["max_position_size_pct"], "5")
        created = self.post_profile(parameters={"max_position_size_pct": "50"})
        self.assertEqual(created.status_code, 201, created.text)
        effective = self.client.get(
            "/api/risk/effective",
            headers=self.auth,
            params={
                "account_id": self.account_id,
                "strategy_key": "breakout",
                "venue": "binance",
                "environment": "live",
            },
        ).json()
        self.assertEqual(effective["limits"]["max_position_size_pct"], "5")

    def test_unknown_parameters_are_refused(self):
        response = self.post_profile(parameters={"max_leverage": "10"})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"]["code"], "invalid_profile")

    def test_an_account_scope_profile_needs_an_owned_account(self):
        missing = self.post_profile(scope="ACCOUNT", parameters={"max_notional": "10"})
        self.assertEqual(missing.status_code, 422)
        other_id, other_token = register(self.client, f"s31acct-{self._testMethodName}@example.com")
        foreign = self.client.post(
            "/api/risk/profiles",
            headers={"Authorization": f"Bearer {other_token}"},
            json={
                "scope": "ACCOUNT",
                "account_id": self.account_id,
                "parameters": {"max_notional": "10"},
                "reason": "not mine",
                "environment": "live",
            },
        )
        self.assertEqual(foreign.status_code, 404)
        self.assertNotEqual(other_id, self.user_id)

    def test_effective_profile_names_the_versions_it_came_from(self):
        self.post_profile(parameters={"max_notional": "500"})
        self.post_profile(scope="STRATEGY", strategy_key="breakout", parameters={"max_notional": "100"})
        effective = self.client.get(
            "/api/risk/effective",
            headers=self.auth,
            params={
                "account_id": self.account_id,
                "strategy_key": "breakout",
                "venue": "binance",
                "environment": "live",
            },
        ).json()
        self.assertEqual(effective["versions"], {"USER": 1, "STRATEGY": 1})
        self.assertEqual(effective["parameters"]["max_notional"], "100")
        self.assertIn("USER default", effective["precedence"])

    def test_status_and_exposure_are_reported_with_explicit_states(self):
        status = self.client.get(
            "/api/risk/status",
            headers=self.auth,
            params={"account_id": self.account_id, "venue": "binance"},
        ).json()
        self.assertEqual(status["state"], "ACTIVE")
        self.assertIn(status["state"], {"ACTIVE", "BLOCKED", "DEGRADED", "DATA_REQUIRED", "UNVERIFIED"})
        exposure = self.client.get(
            "/api/risk/exposure",
            headers=self.auth,
            params={"account_id": self.account_id, "venue": "binance"},
        ).json()
        self.assertEqual(exposure["pending_notional"], "0")

    def test_decisions_are_scoped_to_the_user(self):
        with SessionLocal() as db:
            evaluate_order(
                db,
                user_id=self.user_id,
                account_id=self.account_id,
                connection_id=self.connection_id,
                venue="binance",
                environment="live",
                strategy_key="breakout",
                symbol="BTCUSDT",
                side="buy",
                quantity=Decimal("0.0005"),
                price=Decimal("60000"),
            )
        listed = self.client.get("/api/risk/decisions", headers=self.auth).json()
        self.assertEqual(len(listed["decisions"]), 1)
        self.assertEqual(listed["decisions"][0]["verdict"], "allow")
        _, other_token = register(self.client, f"s31dec-{self._testMethodName}@example.com")
        self.assertEqual(
            self.client.get("/api/risk/decisions", headers={"Authorization": f"Bearer {other_token}"}).json()[
                "decisions"
            ],
            [],
        )


if __name__ == "__main__":
    unittest.main()
