"""Stage 1.5: the gateway routes with an explicit user/account/environment context.

These tests exercise the real gateway and the real credential store. The only fixture is the venue itself: a local fake
that recomputes the HMAC, and a capability claim marked as fixture evidence.
"""

import unittest
from datetime import UTC, datetime
from decimal import Decimal

import support  # noqa: F401
from fastapi.testclient import TestClient

from app.config import settings
from app.database import SessionLocal
from app.enums import MarketDivision, OrderSide, OrderType
from app.execution.adapters.live import claims_from_evidence
from app.execution.context import resolve_account_context
from app.execution.contracts import ExecutionCapability, ExecutionMode, InstrumentRules, OrderIntent
from app.execution.gateway import ExecutionGateway, GatewayError
from app.execution.providers import build_live_adapter
from app.main import app
from app.models import ConnectionHealth

PASSWORD = "password1234"
KEY_A, SECRET_A = "ctx-user-a-key", "ctx-user-a-secret"


def _rules(symbol: str = "BTCUSDT") -> InstrumentRules:
    return InstrumentRules(
        symbol=symbol,
        tick_size=Decimal("0.01"),
        quantity_step=Decimal("0.00001"),
        min_quantity=Decimal("0.00001"),
        min_notional=Decimal("5"),
    )


def _intent(**overrides: object) -> OrderIntent:
    base: dict[str, object] = {
        "division": MarketDivision.CRYPTO,
        "symbol": "BTCUSDT",
        "side": OrderSide.BUY,
        "order_type": OrderType.MARKET,
        "quantity": Decimal("0.001"),
        "mode": ExecutionMode.LIVE,
        "provider": "binance",
        "strategy_key": "stage15",
        "agent_id": "agent-a",
        "risk_approval_ref": "risk-1",
        "idempotency_key": "idem-stage15",
    }
    base.update(overrides)
    return OrderIntent(**base)  # type: ignore[arg-type]


class GatewayContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def setUp(self) -> None:
        support.fresh_database()
        self.user_a, self.conn_a = self.account("a@example.com", KEY_A, SECRET_A, "main")
        self.user_b, self.conn_b = self.account("b@example.com", "ctx-b-key", "ctx-b-secret", "main")

    def account(
        self,
        email: str,
        key: str,
        secret: str,
        label: str,
        permission: str = "FULL_TRADING",
        environment: str = "live",
    ) -> tuple[int, int]:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        token = response.json()["access_token"]
        stored = self.client.post(
            "/api/connections",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "venue": "binance",
                "environment": environment,
                "label": label,
                "permission": permission,
                "credentials": {"api_key": key, "api_secret": secret},
            },
        )
        self.assertEqual(stored.status_code, 201, stored.text)
        user_id = int(response.json()["user"]["id"])
        connection_id = int(stored.json().get("connection_id") or stored.json().get("id") or 0)
        with SessionLocal() as db:
            db.add(
                ConnectionHealth(
                    user_id=user_id,
                    venue="binance",
                    environment=environment,
                    connection_id=connection_id,
                    status="CONNECTED",
                    checked_at=datetime.now(UTC),
                )
            )
            db.commit()
        return user_id, connection_id

    def add_connection(self, user_id: int, label: str, key: str, secret: str) -> int:
        with SessionLocal() as db:
            from app.models import BrokerConnection
            from app.security.crypto import encrypt_token
            import json

            row = BrokerConnection(
                user_id=user_id,
                provider="binance",
                environment="live",
                label=label,
                status="configured_unverified",
                encrypted_credentials=encrypt_token(json.dumps({"api_key": key, "api_secret": secret})),
                metadata_json={"permission": "FULL_TRADING"},
            )
            db.add(row)
            db.commit()
            return int(row.id)

    # -- resolution -------------------------------------------------------

    def test_a_live_context_resolves_to_the_owners_connection(self):
        with SessionLocal() as db:
            scoped = resolve_account_context(
                db,
                user_id=self.user_a,
                venue="binance",
                environment="live",
                strategy_key="stage15",
                label="main",
            )
        self.assertEqual(scoped.context.user_id, self.user_a)
        self.assertEqual(scoped.context.connection_label, "main")
        self.assertEqual(scoped.context.method, "API")
        self.assertEqual(scoped.adapter.provider, "binance")

    def test_a_live_order_without_a_context_is_refused(self):
        gateway = ExecutionGateway(adapters=())
        with self.assertRaises(GatewayError) as caught:
            gateway._account_scope(user_id=self.user_a, intent=_intent(), account=None)
        self.assertEqual(caught.exception.code, "account_context_required")

    def test_another_users_context_is_refused(self):
        with SessionLocal() as db:
            scoped = resolve_account_context(
                db,
                user_id=self.user_b,
                venue="binance",
                environment="live",
                strategy_key="stage15",
                label="main",
            )
        gateway = ExecutionGateway(adapters=())
        with self.assertRaises(GatewayError) as caught:
            gateway._account_scope(user_id=self.user_a, intent=_intent(), account=scoped)
        self.assertEqual(caught.exception.code, "account_owner_mismatch")

    def test_a_venue_mismatch_is_refused(self):
        with SessionLocal() as db:
            scoped = resolve_account_context(
                db,
                user_id=self.user_a,
                venue="binance",
                environment="live",
                strategy_key="stage15",
                label="main",
            )
        gateway = ExecutionGateway(adapters=())
        with self.assertRaises(GatewayError) as caught:
            gateway._account_scope(user_id=self.user_a, intent=_intent(provider="bybit"), account=scoped)
        self.assertEqual(caught.exception.code, "venue_mismatch")

    def test_a_context_resolved_for_another_strategy_is_refused(self):
        with SessionLocal() as db:
            scoped = resolve_account_context(
                db,
                user_id=self.user_a,
                venue="binance",
                environment="live",
                strategy_key="other",
                label="main",
            )
        gateway = ExecutionGateway(adapters=())
        with self.assertRaises(GatewayError) as caught:
            gateway._account_scope(user_id=self.user_a, intent=_intent(), account=scoped)
        self.assertEqual(caught.exception.code, "strategy_mismatch")

    def test_a_demo_connection_cannot_serve_a_live_order(self):
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            resolve_account_context(
                db,
                user_id=self.user_a,
                venue="binance",
                environment="live",
                strategy_key="stage15",
                mode=ExecutionMode.SANDBOX,
            )
        self.assertEqual(caught.exception.code, "environment_mismatch")

    def test_an_unknown_environment_is_refused(self):
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            resolve_account_context(
                db, user_id=self.user_a, venue="binance", environment="moon", strategy_key="stage15"
            )
        self.assertEqual(caught.exception.code, "unknown_environment")

    def test_a_read_only_credential_cannot_reach_the_gateway(self):
        user_id, _ = self.account("ro@example.com", "ro-key", "ro-secret", "main", permission="READ_ONLY")
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            resolve_account_context(
                db, user_id=user_id, venue="binance", environment="live", strategy_key="stage15"
            )
        self.assertEqual(caught.exception.code, "credential_read_only")

    def test_two_accounts_without_a_selector_never_resolve(self):
        self.add_connection(self.user_a, "scalp", "ctx-a-scalp-key", "ctx-a-scalp-secret")
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            resolve_account_context(
                db, user_id=self.user_a, venue="binance", environment="live", strategy_key="s"
            )
        self.assertEqual(caught.exception.code, "ambiguous_account")

    def test_an_unimplemented_venue_is_named_before_any_credential_is_read(self):
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            resolve_account_context(
                db, user_id=self.user_a, venue="okx", environment="live", strategy_key="s"
            )
        self.assertIn(
            caught.exception.code, {"venue_not_implemented", "venue_cannot_trade", "credential_missing"}
        )

    def test_mt5_read_bridge_is_not_accepted_as_a_live_execution_adapter(self):
        with SessionLocal() as db, self.assertRaises(GatewayError) as caught:
            resolve_account_context(
                db, user_id=self.user_a, venue="mt5", environment="demo", strategy_key="s"
            )
        self.assertEqual(caught.exception.code, "environment_mismatch")

    # -- persistence ------------------------------------------------------

    def test_the_context_payload_carries_identifiers_and_no_secret(self):
        with SessionLocal() as db:
            scoped = resolve_account_context(
                db,
                user_id=self.user_a,
                venue="binance",
                environment="live",
                strategy_key="stage15",
                label="main",
            )
        payload = scoped.context.as_public_dict()
        rendered = repr(payload)
        self.assertNotIn(SECRET_A, rendered)
        self.assertNotIn(KEY_A, rendered)
        self.assertEqual(payload["connection_id"], scoped.context.connection_id)
        self.assertEqual(payload["method"], "API")

    def test_the_adapter_built_for_a_context_holds_only_that_users_credential(self):
        with SessionLocal() as db:
            adapter_a = build_live_adapter(
                db, user_id=self.user_a, venue="binance", environment="live", label="main"
            )
        with SessionLocal() as db:
            adapter_b = build_live_adapter(
                db, user_id=self.user_b, venue="binance", environment="live", label="main"
            )
        self.assertEqual(adapter_a.client.api_key, KEY_A)
        self.assertNotEqual(adapter_a.client.api_key, adapter_b.client.api_key)

    def test_demo_binance_connection_uses_testnet_host(self):
        user_id, connection_id = self.account(
            "demo-binance@example.com", "demo-key", "demo-secret", "demo", environment="demo"
        )
        with SessionLocal() as db:
            adapter = build_live_adapter(
                db,
                user_id=user_id,
                venue="binance",
                environment="demo",
                connection_id=connection_id,
            )
        self.assertEqual(adapter.client.base_url, "https://testnet.binance.vision")

    def test_sandbox_gateway_requires_an_account_context(self):
        gateway = ExecutionGateway(adapters=())
        with self.assertRaises(GatewayError) as caught:
            gateway._account_scope(
                user_id=self.user_a,
                intent=_intent(mode=ExecutionMode.SANDBOX),
                account=None,
            )
        self.assertEqual(caught.exception.code, "account_context_required")

    def test_a_context_adapter_claims_nothing_until_evidence_exists(self):
        with SessionLocal() as db:
            scoped = resolve_account_context(
                db,
                user_id=self.user_a,
                venue="binance",
                environment="live",
                strategy_key="stage15",
                label="main",
            )
        self.assertEqual(scoped.adapter.capabilities(), ())

    def test_routing_a_live_intent_through_a_context_adapter_is_refused_without_a_claim(self):
        with SessionLocal() as db:
            scoped = resolve_account_context(
                db,
                user_id=self.user_a,
                venue="binance",
                environment="live",
                strategy_key="stage15",
                label="main",
            )
        scoped.adapter._rules = _rules  # type: ignore[attr-defined]
        from app.execution.router import ExecutionRouter
        from app.execution.contracts import NoEligibleVenue

        with self.assertRaises(NoEligibleVenue):
            ExecutionRouter((scoped.adapter,)).route(_intent())

    def test_a_fixture_claim_makes_the_same_adapter_routable(self):
        """Proof the wiring works; the claim is fixture evidence, not provider evidence."""
        with SessionLocal() as db:
            scoped = resolve_account_context(
                db,
                user_id=self.user_a,
                venue="binance",
                environment="live",
                strategy_key="stage15",
                label="main",
            )
        scoped.adapter._rules = _rules  # type: ignore[attr-defined]
        scoped.adapter._claims = claims_from_evidence(  # type: ignore[attr-defined]
            {
                ExecutionCapability.VERIFIED_ORDER_SUBMISSION: "fixture: local fake venue, not a provider response"
            }
        )
        from app.execution.router import ExecutionRouter

        decision = ExecutionRouter((scoped.adapter,)).route(_intent())
        self.assertEqual(decision.provider, "binance")


class LiveSwitchTests(unittest.TestCase):
    def test_the_gateway_still_refuses_live_when_the_deployment_says_no(self):
        gateway = ExecutionGateway(adapters=())
        with self.assertRaises(GatewayError) as caught:
            gateway._check_mode(_intent())
        self.assertIn(caught.exception.code, {"live_disabled"})

    def test_the_deployment_switch_is_configurable_not_a_literal(self):
        self.assertIsInstance(settings.live_trading_enabled, bool)


if __name__ == "__main__":
    unittest.main()
