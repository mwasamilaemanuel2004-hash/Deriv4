"""Stage 3: persisted, versioned risk profiles and the gate that binds an approval to one order.

The venue is the same local fake used in stages 1.4-2. No provider evidence is implied by these tests.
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
from sqlalchemy import select

from app.accounts import instruments
from app.config import settings
from app.database import SessionLocal
from app.enums import ExecutionMode, MarketDivision, OrderSide, OrderType, RiskVerdict
from app.execution.contracts import OrderIntent
from app.execution.context import resolve_account_context
from app.execution.gateway import ExecutionGateway, GatewayError
from app.execution.risk_gate import RiskGateError, evaluate_order
from app.main import app
from app.models import (
    BrokerConnection,
    ExecutionReconciliation,
    Instrument,
    PortfolioSnapshot,
    RiskDecisionRecord,
    TradingAccount,
)
from app.orchestration.risk_guardian import RiskContext, RiskLimits
from app.orchestration.risk_profiles import (
    ACCOUNT,
    ACCOUNT_STRATEGY,
    STRATEGY,
    USER,
    RiskProfileError,
    effective_profile,
    history,
    limits_from,
    owner_key,
    write_profile,
)

PASSWORD = "password1234"
KEY, SECRET = "stage3-key-0001", "stage3-secret-0001"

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

    def _reply(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        pairs = [part.split("=", 1) for part in self.path.split("?", 1)[-1].split("&") if part]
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
        self._reply({"balances": [{"asset": "USDT", "free": "250.50", "locked": "0"}]})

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


def seed_rules(*, stale: bool = False) -> None:
    with SessionLocal() as db:
        instruments.refresh(
            "binance",
            base_url="http://unused",
            fetch=lambda _u: EXCHANGE_INFO,
            now=datetime.now(UTC) - (timedelta(hours=3) if stale else timedelta(0)),
            session=db,
        )


class ProfilePrecedenceTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        response = TestClient(app).post(
            "/api/auth/register",
            json={"email": f"s3p-{self._testMethodName}@example.com", "password": PASSWORD},
        )
        self.uid = int(response.json()["user"]["id"])
        self.account = seed_account(self.uid)
        self.session = SessionLocal()

    def tearDown(self) -> None:
        self.session.rollback()
        self.session.close()

    def profile(self, account_id: int | None = None, strategy: str = "breakout", environment: str = "live"):
        return effective_profile(
            self.session,
            user_id=self.uid,
            account_id=self.account if account_id is None else account_id,
            strategy_key=strategy,
            venue="binance",
            environment=environment,
        )

    def write(self, scope: str, parameters: dict[str, object], **kwargs):
        return write_profile(
            self.session, scope=scope, parameters=parameters, actor="owner", user_id=self.uid, **kwargs
        )

    def test_user_default_applies_alone(self):
        self.write(USER, {"max_notional": "500"}, environment="live")
        self.assertEqual(self.profile().parameters["max_notional"], "500")

    def test_account_profile_tightens_user_default(self):
        self.write(USER, {"max_notional": "500"}, environment="live")
        self.write(ACCOUNT, {"max_notional": "200"}, account_id=self.account, environment="live")
        self.assertEqual(self.profile().parameters["max_notional"], "200")

    def test_looser_account_profile_cannot_weaken_user_default(self):
        self.write(USER, {"max_notional": "500"}, environment="live")
        self.write(ACCOUNT, {"max_notional": "900"}, account_id=self.account, environment="live")
        self.assertEqual(self.profile().parameters["max_notional"], "500")

    def test_strategy_profile_applies_across_accounts(self):
        self.write(STRATEGY, {"daily_loss_limit": "25"}, strategy_key="breakout", environment="live")
        self.assertEqual(self.profile(account_id=self.account + 50).parameters["daily_loss_limit"], "25")

    def test_account_strategy_profile_is_tightest(self):
        self.write(ACCOUNT, {"max_notional": "400"}, account_id=self.account, environment="live")
        self.write(STRATEGY, {"max_notional": "350"}, strategy_key="breakout", environment="live")
        self.write(
            ACCOUNT_STRATEGY,
            {"max_notional": "120"},
            account_id=self.account,
            strategy_key="breakout",
            environment="live",
        )
        self.assertEqual(self.profile().parameters["max_notional"], "120")
        self.assertEqual(self.profile().versions, {"ACCOUNT": 1, "STRATEGY": 1, "ACCOUNT_STRATEGY": 1})

    def test_disabled_profile_is_not_effective(self):
        row = self.write(USER, {"max_notional": "10"}, environment="live")
        row.enabled = False
        self.session.commit()
        self.assertNotIn("max_notional", self.profile().parameters)

    def test_unapproved_profile_is_not_effective(self):
        self.write(USER, {"max_notional": "10"}, environment="live", approval_state="pending")
        self.assertNotIn("max_notional", self.profile().parameters)

    def test_expired_profile_is_not_effective(self):
        self.write(
            USER,
            {"max_notional": "10"},
            environment="live",
            effective_until=datetime.now(UTC) - timedelta(minutes=1),
        )
        self.assertNotIn("max_notional", self.profile().parameters)

    def test_demo_and_live_profiles_never_mix(self):
        self.write(USER, {"max_notional": "10"}, environment="live")
        self.assertNotIn("max_notional", self.profile(environment="demo").parameters)

    def test_another_users_profile_never_applies(self):
        write_profile(
            self.session,
            scope=USER,
            user_id=self.uid,
            environment="demo",
            parameters={"max_notional": "10"},
            actor="x",
        )
        self.assertEqual(self.profile().parameters, {})

    def test_decimal_precision_is_exact(self):
        self.write(USER, {"max_notional": "0.10"}, environment="live")
        self.write(ACCOUNT, {"max_notional": "0.2"}, account_id=self.account, environment="live")
        limits = limits_from(self.profile(), RiskLimits())
        self.assertEqual(limits.max_notional, Decimal("0.1"))

    def test_unknown_parameters_are_refused(self):
        with self.assertRaises(RiskProfileError):
            self.write(USER, {"max_leverage": "10"}, environment="live")

    def test_profiles_survive_a_new_session(self):
        self.write(USER, {"max_notional": "77"}, environment="live")
        with SessionLocal() as fresh:
            reloaded = effective_profile(
                fresh,
                user_id=self.uid,
                account_id=self.account,
                strategy_key="breakout",
                venue="binance",
                environment="live",
            )
        self.assertEqual(reloaded.parameters["max_notional"], "77")

    def test_update_writes_a_new_version_and_keeps_the_old(self):
        self.write(USER, {"max_notional": "100"}, environment="live", reason="first")
        self.write(USER, {"max_notional": "50"}, environment="live", reason="tighter after drawdown")
        rows = history(self.session, owner_key(USER, user_id=self.uid, environment="live"))
        self.assertEqual([row.version for row in rows], [1, 2])
        self.assertEqual(rows[0].parameters["max_notional"], "100")
        self.assertEqual(rows[1].change_reason, "tighter after drawdown")
        self.assertEqual(rows[1].created_by, "owner")


class RiskGateTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        instruments.clear_cache()
        response = TestClient(app).post(
            "/api/auth/register",
            json={"email": f"s3-{self._testMethodName}@example.com", "password": PASSWORD},
        )
        self.user_id = int(response.json()["user"]["id"])
        self.account_id = seed_account(self.user_id)
        with SessionLocal() as db:
            connection = BrokerConnection(
                user_id=self.user_id,
                provider="binance",
                environment="live",
                label="risk-gate-fixture",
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

    def set_profile(self, parameters: dict[str, object]) -> None:
        with SessionLocal() as db:
            write_profile(
                db,
                scope=USER,
                user_id=self.user_id,
                environment="live",
                parameters=parameters,
                actor="owner",
                reason="test",
            )

    def evaluate(self, *, quantity: str = "0.0005", price: str = "60000", kill_switch: bool = False):
        with SessionLocal() as db:
            return evaluate_order(
                db,
                user_id=self.user_id,
                account_id=self.account_id,
                connection_id=self.connection_id,
                venue="binance",
                environment="live",
                strategy_key="breakout",
                symbol="BTCUSDT",
                side="buy",
                quantity=Decimal(quantity),
                price=Decimal(price),
                kill_switch=kill_switch,
            )

    def intent(self, quantity: str = "0.0005") -> OrderIntent:
        return OrderIntent(
            division=MarketDivision.CRYPTO,
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=Decimal(quantity),
            mode=ExecutionMode.LIVE,
            strategy_key="breakout",
            agent_id="test",
            risk_approval_ref="r",
            idempotency_key="k",
            provider="binance",
        )

    def test_clean_state_is_approved_and_recorded(self):
        approval = self.evaluate()
        self.assertEqual(approval.verdict, RiskVerdict.ALLOW)
        self.assertIn("approved", approval.reason_codes)
        with SessionLocal() as db:
            rows = list(db.execute(select(RiskDecisionRecord)).scalars())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].binding_hash, approval.binding_hash)

    def test_trading_account_cannot_be_approved_against_another_connection(self):
        with SessionLocal() as db:
            other = BrokerConnection(
                user_id=self.user_id,
                provider="binance",
                environment="live",
                label="other-account",
                status="connected",
                encrypted_credentials="other-fixture",
            )
            db.add(other)
            db.flush()
            with self.assertRaises(RiskGateError) as caught:
                evaluate_order(
                    db,
                    user_id=self.user_id,
                    account_id=self.account_id,
                    connection_id=other.id,
                    venue="binance",
                    environment="live",
                    strategy_key="breakout",
                    symbol="BTCUSDT",
                    side="buy",
                    quantity=Decimal("0.001"),
                    price=Decimal("60000"),
                )
        self.assertEqual(caught.exception.code, "account_connection_mismatch")

    def test_missing_account_state_is_a_typed_refusal(self):
        with SessionLocal() as db:
            db.query(PortfolioSnapshot).delete()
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
                    quantity=Decimal("0.001"),
                    price=Decimal("60000"),
                )
        self.assertEqual(caught.exception.code, "account_state_unavailable")

    def test_stale_instrument_rules_block(self):
        with SessionLocal() as db:
            db.query(Instrument).delete()
            db.commit()
        seed_rules(stale=True)
        approval = self.evaluate()
        self.assertEqual(approval.verdict, RiskVerdict.BLOCK)
        self.assertIn("instrument_rules_stale", approval.reason_codes)

    def test_missing_instrument_rules_block(self):
        with SessionLocal() as db:
            db.query(Instrument).delete()
            db.commit()
        approval = self.evaluate()
        self.assertIn("instrument_rules_missing", approval.reason_codes)

    def test_failed_reconciliation_restricts_trading(self):
        with SessionLocal() as db:
            db.add(
                ExecutionReconciliation(
                    provider="binance",
                    account_id=self.account_id,
                    connection_id=self.connection_id,
                    environment="live",
                    status="failed",
                    error_class="venue_error",
                )
            )
            db.commit()
        approval = self.evaluate()
        self.assertEqual(approval.verdict, RiskVerdict.BLOCK)
        self.assertIn("reconciliation_degraded", approval.reason_codes)

    def test_kill_switch_is_final(self):
        approval = self.evaluate(kill_switch=True)
        self.assertEqual(approval.verdict, RiskVerdict.EMERGENCY_STOP)
        self.assertTrue(approval.veto)

    def test_profile_notional_limit_is_enforced(self):
        self.set_profile({"max_notional": "10"})
        approval = self.evaluate()
        self.assertIn(approval.verdict, (RiskVerdict.BLOCK, RiskVerdict.REDUCE))
        self.assertIn("max_notional", approval.reason_codes)

    def test_approval_is_bound_to_the_exact_order(self):
        approval = self.evaluate()
        self.assertTrue(
            approval.matches(
                self.intent(), user_id=self.user_id, connection_id=self.connection_id, now=datetime.now(UTC)
            )
        )
        self.assertFalse(
            approval.matches(
                self.intent("0.002"),
                user_id=self.user_id,
                connection_id=self.connection_id,
                now=datetime.now(UTC),
            )
        )

    def test_approval_for_another_account_does_not_match(self):
        approval = self.evaluate()
        self.assertFalse(
            approval.matches(
                self.intent(), user_id=self.user_id, connection_id=self.connection_id + 1, now=datetime.now(UTC)
            )
        )

    def test_expired_approval_no_longer_matches(self):
        approval = self.evaluate()
        later = approval.expires_at + timedelta(seconds=1)
        self.assertFalse(
            approval.matches(self.intent(), user_id=self.user_id, connection_id=self.connection_id, now=later)
        )


class GatewayApprovalTests(unittest.TestCase):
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
        response = self.client.post(
            "/api/auth/register",
            json={"email": f"s3g-{self._testMethodName}@example.com", "password": PASSWORD},
        )
        self.user_id = int(response.json()["user"]["id"])
        self.trading_account_id = seed_account(self.user_id)
        seed_rules()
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
        self.connection_id = int(stored.json()["connection_id"])
        with SessionLocal() as db:
            account = db.get(TradingAccount, self.trading_account_id)
            assert account is not None
            account.connection_id = self.connection_id
            db.commit()

    def tearDown(self) -> None:
        settings.__dict__["live_trading_enabled"] = self._live_was

    def scoped(self):
        with SessionLocal() as db:
            return resolve_account_context(
                db,
                user_id=self.user_id,
                venue="binance",
                environment="live",
                strategy_key="breakout",
                label="main",
                base_url=self.base_url,
            )

    def intent(self) -> OrderIntent:
        return OrderIntent(
            division=MarketDivision.CRYPTO,
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=Decimal("0.001"),
            mode=ExecutionMode.LIVE,
            strategy_key="breakout",
            agent_id="test",
            risk_approval_ref="r",
            idempotency_key=f"s3-{self._testMethodName}",
            provider="binance",
        )

    def gateway(self, adapter) -> ExecutionGateway:
        return ExecutionGateway((adapter,), require_approval=True)

    def test_live_order_without_approval_is_refused(self):
        scoped = self.scoped()
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            self.gateway(scoped.adapter).submit(
                db,
                user_id=self.user_id,
                intent=self.intent(),
                risk_context=RiskContext(equity=Decimal("1000")),
                account=scoped,
            )
        self.assertEqual(caught.exception.code, "risk_approval_required")

    def test_veto_approval_is_refused_before_any_order_row(self):
        scoped = self.scoped()
        with SessionLocal() as db:
            approval = evaluate_order(
                db,
                user_id=self.user_id,
                account_id=self.trading_account_id,
                connection_id=scoped.context.connection_id,
                venue="binance",
                environment="live",
                strategy_key="breakout",
                symbol="BTCUSDT",
                side="buy",
                quantity=Decimal("0.001"),
                price=Decimal("60000"),
                kill_switch=True,
            )
            with self.assertRaises(GatewayError) as caught:
                self.gateway(scoped.adapter).submit(
                    db,
                    user_id=self.user_id,
                    intent=self.intent(),
                    risk_context=None,
                    account=scoped,
                    approval=approval,
                )
        self.assertEqual(caught.exception.code, "risk_veto")

    def test_approval_for_another_order_is_refused(self):
        scoped = self.scoped()
        with SessionLocal() as db:
            approval = evaluate_order(
                db,
                user_id=self.user_id,
                account_id=self.trading_account_id,
                connection_id=scoped.context.connection_id,
                venue="binance",
                environment="live",
                strategy_key="breakout",
                symbol="BTCUSDT",
                side="buy",
                quantity=Decimal("0.001"),
                price=Decimal("60000"),
            )
            other = self.intent()
            object.__setattr__(other, "quantity", Decimal("0.005"))
            with self.assertRaises(GatewayError) as caught:
                self.gateway(scoped.adapter).submit(
                    db,
                    user_id=self.user_id,
                    intent=other,
                    risk_context=None,
                    account=scoped,
                    approval=approval,
                )
        self.assertEqual(caught.exception.code, "approval_binding_mismatch")


if __name__ == "__main__":
    unittest.main()
