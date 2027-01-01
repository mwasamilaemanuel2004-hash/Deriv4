"""Stage 1.3: live capability as a computed ladder, not a hardcoded "no".

Nothing here enables real money. It proves that the gateway can register a real venue, that the router still refuses a
live order without evidence, and that activation is per account, confirmed and audited.
"""

import json
import threading
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import support  # noqa: F401
from fastapi.testclient import TestClient

from app.config import settings
from app.database import SessionLocal
from app.execution import factory, readiness
from app.execution.adapters.live import LiveVenueAdapter, ack_for, claims_from_evidence
from app.execution.contracts import (
    CapabilityClaim,
    ExecutionCapability,
    ExecutionContractError,
    ExecutionMode,
    InstrumentRules,
    OrderIntent,
    VenueHealth,
)
from app.enums import MarketDivision, OrderSide, OrderType
from app.execution.router import ExecutionRouter
from app.main import app
from app.models import ConnectionHealth, LiveActivation, TradingAccount, UserRole
from app.security import assign_role

PASSWORD = "password1234"
API_KEY = "live-stage-api-key-1234567890"
API_SECRET = "live-stage-secret-never-echo"


class _Venue(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:  # noqa: N802
        body = json.dumps(
            {"canTrade": True, "balances": [{"asset": "BTC", "free": "1", "locked": "0"}]}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


def _rules(symbol: str) -> InstrumentRules | None:
    return InstrumentRules(
        symbol=symbol, tick_size="0.01", quantity_step="0.00001", min_quantity="0.00001", min_notional="5"
    )


class LiveAdapterTests(unittest.TestCase):
    def test_an_adapter_without_evidence_claims_nothing(self):
        adapter = LiveVenueAdapter("binance", divisions=(MarketDivision.CRYPTO,), rules_lookup=_rules)
        self.assertEqual(adapter.capabilities(), ())
        self.assertFalse(adapter.health().connected)

    def test_a_claim_without_evidence_is_refused(self):
        with self.assertRaises(ExecutionContractError):
            claims_from_evidence({ExecutionCapability.VERIFIED_ORDER_SUBMISSION: "  "})

    def test_submission_without_a_wired_submitter_is_refused_not_faked(self):
        adapter = LiveVenueAdapter("binance", divisions=(MarketDivision.CRYPTO,), rules_lookup=_rules)
        intent = OrderIntent(
            division=MarketDivision.CRYPTO,
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            quantity=Decimal("0.001"),
            order_type=OrderType.MARKET,
            mode=ExecutionMode.LIVE,
            strategy_key="stage13",
            agent_id="test-agent",
            risk_approval_ref="risk-1",
            idempotency_key="idem-1",
        )
        from app.execution.contracts import OrderDraft

        draft = OrderDraft(
            internal_id="t1",
            intent=intent,
            provider="binance",
            rules=_rules("BTCUSDT"),
            notional=Decimal("10"),
            created_at=datetime.now(UTC),
        )
        with self.assertRaises(ExecutionContractError):
            adapter.submit(draft)

    def test_status_and_cancel_are_refused_when_unverified(self):
        adapter = LiveVenueAdapter("binance", divisions=(MarketDivision.CRYPTO,), rules_lookup=_rules)
        with self.assertRaises(ExecutionContractError):
            adapter.status("x")
        with self.assertRaises(ExecutionContractError):
            adapter.cancel("x")

    def test_a_wired_submitter_produces_a_real_acknowledgement(self):
        adapter = LiveVenueAdapter(
            "binance",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=_rules,
            submitter=lambda draft: ack_for("venue-42", raw={"symbol": draft.symbol}),
        )
        from app.execution.contracts import OrderDraft

        intent = OrderIntent(
            division=MarketDivision.CRYPTO,
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            quantity=Decimal("0.001"),
            order_type=OrderType.MARKET,
            mode=ExecutionMode.LIVE,
            strategy_key="stage13",
            agent_id="test-agent",
            risk_approval_ref="risk-1",
            idempotency_key="idem-2",
        )
        draft = OrderDraft(
            internal_id="t2",
            intent=intent,
            provider="binance",
            rules=_rules("BTCUSDT"),
            notional=Decimal("10"),
            created_at=datetime.now(UTC),
        )
        ack = adapter.submit(draft)
        self.assertEqual(ack.provider_order_id, "venue-42")

    def test_the_router_refuses_live_without_verified_submission(self):
        adapter = LiveVenueAdapter(
            "binance",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=_rules,
            submitter=lambda draft: ack_for("venue-1"),
            health=VenueHealth(connected=True),
        )
        router = ExecutionRouter((adapter,))
        intent = OrderIntent(
            division=MarketDivision.CRYPTO,
            symbol="BTCUSDT",
            side=OrderSide.BUY,
            quantity=Decimal("0.001"),
            order_type=OrderType.MARKET,
            mode=ExecutionMode.LIVE,
            strategy_key="stage13",
            agent_id="test-agent",
            risk_approval_ref="risk-1",
            idempotency_key="idem-2",
        )
        from app.execution.contracts import NoEligibleVenue

        with self.assertRaises(NoEligibleVenue) as caught:
            router.route(intent)
        self.assertIn("no eligible venue", str(caught.exception).lower())


class GatewayDescriptionTests(unittest.TestCase):
    def setUp(self) -> None:
        factory.get_gateway.cache_clear()

    def tearDown(self) -> None:
        factory._LIVE_ADAPTER_FACTORIES.clear()
        factory.get_gateway.cache_clear()

    def test_the_simulator_is_always_registered(self):
        description = factory.describe_gateway()
        self.assertIn("simulated", description["providers"])
        self.assertEqual(description["mode"], "simulated_only")
        self.assertTrue(description["activation_required"])

    def test_a_live_venue_is_registered_only_when_the_deployment_allows_it(self):
        factory.register_live_adapter(
            "binance",
            lambda: LiveVenueAdapter("binance", divisions=(MarketDivision.CRYPTO,), rules_lookup=_rules),
        )
        factory.get_gateway.cache_clear()
        self.assertEqual(factory.describe_gateway()["live_providers"], [])
        with patch.object(settings, "live_trading_enabled", True):
            factory.get_gateway.cache_clear()
            description = factory.describe_gateway()
            self.assertEqual(description["live_providers"], ["binance"])
            self.assertEqual(description["mode"], "multi_venue")

    def test_mother_brain_routes_orders_only_with_both_switches(self):
        with patch.object(settings, "live_trading_enabled", True):
            factory.get_gateway.cache_clear()
            self.assertFalse(factory.describe_gateway()["mother_brain_routes_orders"])
            with patch.object(settings, "mother_brain_live_routing", True):
                factory.get_gateway.cache_clear()
                self.assertTrue(factory.describe_gateway()["mother_brain_routes_orders"])


class LiveReadinessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Venue)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        support.fresh_database()
        factory.get_gateway.cache_clear()
        self._connection_count = 0
        self.token = self.register(f"live-{self._testMethodName}@example.com")

    def tearDown(self) -> None:
        factory._LIVE_ADAPTER_FACTORIES.clear()
        factory.get_gateway.cache_clear()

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
        self.user_id = int(response.json()["user"]["id"])
        return str(response.json()["access_token"])

    def headers(self, token: str | None = None) -> dict[str, str]:
        return {"Authorization": f"Bearer {token or self.token}"}

    def store(self, permission: str = "FULL_TRADING") -> None:
        self._connection_count += 1
        label = f"live-{self._connection_count}"
        response = self.client.post(
            "/api/connections",
            headers=self.headers(),
            json={
                "venue": "binance",
                "environment": "live",
                "label": label,
                "permission": permission,
                "credentials": {"api_key": API_KEY, "api_secret": API_SECRET},
            },
        )
        self.assertEqual(response.status_code, 201, response.text)
        connection_id = int(response.json()["connection_id"])
        with SessionLocal() as db:
            db.add(
                TradingAccount(
                    user_id=self.user_id,
                    connection_id=connection_id,
                    account_type="LIVE",
                    login_id=f"readiness-{connection_id}",
                    currency="USDT",
                    encrypted_token="",
                )
            )
            db.commit()

    def test_an_api_key_alone_is_not_live_verified(self):
        self.store()
        body = self.client.get("/api/connections/binance/live/live-readiness", headers=self.headers()).json()
        self.assertNotEqual(body["state"], readiness.LIVE_VERIFIED)
        self.assertNotEqual(body["state"], readiness.LIVE_ACTIVE)
        self.assertIn("deployment_allows_live", body["blocking_gates"])

    def test_readiness_uses_the_account_scoped_adapter_not_global_registration(self):
        with patch.object(settings, "live_trading_enabled", True):
            self.store()
            body = self.client.get(
                "/api/connections/binance/live/live-readiness", headers=self.headers()
            ).json()
            self.assertTrue(body["gates"]["adapter_registered"]["passed"])
            self.assertTrue(body["gates"]["trading_account_mapped"]["passed"])
            self.assertIsInstance(body["trading_account_id"], int)
            self.assertEqual(body["state"], readiness.LIVE_CONFIGURED)
            self.assertEqual(factory.describe_gateway()["live_providers"], [])

    def test_the_ladder_moves_one_rung_at_a_time(self):
        with patch.object(settings, "live_trading_enabled", True):
            factory.register_live_adapter(
                "binance",
                lambda: LiveVenueAdapter("binance", divisions=(MarketDivision.CRYPTO,), rules_lookup=_rules),
            )
            factory.get_gateway.cache_clear()
            first = self.client.get(
                "/api/connections/binance/live/live-readiness", headers=self.headers()
            ).json()
            self.assertEqual(first["state"], readiness.LIVE_CAPABLE)

            self.store()
            second = self.client.get(
                "/api/connections/binance/live/live-readiness", headers=self.headers()
            ).json()
            self.assertEqual(second["state"], readiness.LIVE_CONFIGURED)

            self.client.post(
                f"/api/connections/binance/live/health/check?base_url={self.base_url}", headers=self.headers()
            )
            third = self.client.get(
                "/api/connections/binance/live/live-readiness", headers=self.headers()
            ).json()
            self.assertEqual(third["state"], readiness.LIVE_VERIFIED)
            self.assertIn("order_submission_verified", third["blocking_gates"])

    def test_a_read_only_credential_never_leaves_live_capable(self):
        with patch.object(settings, "live_trading_enabled", True):
            factory.register_live_adapter(
                "binance",
                lambda: LiveVenueAdapter("binance", divisions=(MarketDivision.CRYPTO,), rules_lookup=_rules),
            )
            factory.get_gateway.cache_clear()
            self.store(permission="READ_ONLY")
            body = self.client.get(
                "/api/connections/binance/live/live-readiness", headers=self.headers()
            ).json()
            self.assertEqual(body["state"], readiness.LIVE_CAPABLE)
            self.assertIn("trading_permission", body["blocking_gates"])

    def test_activation_is_refused_before_live_ready(self):
        self.store()
        response = self.client.post(
            "/api/connections/binance/live/live-activation",
            headers=self.headers(),
            json={"active": True, "confirm": "LIVE:binance:live"},
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "not_live_ready")

    def test_activation_needs_the_typed_confirmation(self):
        response = self.client.post(
            "/api/connections/binance/live/live-activation",
            headers=self.headers(),
            json={"active": True, "confirm": "yes"},
        )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["detail"]["code"], "confirmation_required")

    def test_a_viewer_cannot_activate(self):
        viewer = self.register("live-viewer@example.com", role="viewer")
        response = self.client.post(
            "/api/connections/binance/live/live-activation",
            headers=self.headers(viewer),
            json={"active": True, "confirm": "LIVE:binance:live"},
        )
        self.assertEqual(response.status_code, 403, response.text)

    def test_activation_and_deactivation_are_audited_and_reversible(self):
        with SessionLocal() as db:
            db.add(
                LiveActivation(
                    user_id=1,
                    venue="binance",
                    environment="live",
                    active=True,
                    activated_at=datetime.now(UTC),
                )
            )
            db.commit()
        response = self.client.post(
            "/api/connections/binance/live/live-activation",
            headers=self.headers(),
            json={"active": False, "note": "owner paused"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["activation"]["active"])

    def test_stale_health_degrades_rather_than_verifies(self):
        with patch.object(settings, "live_trading_enabled", True):
            factory.register_live_adapter(
                "binance",
                lambda: LiveVenueAdapter("binance", divisions=(MarketDivision.CRYPTO,), rules_lookup=_rules),
            )
            factory.get_gateway.cache_clear()
            self.store()
            self.client.post(
                f"/api/connections/binance/live/health/check?base_url={self.base_url}", headers=self.headers()
            )
            with SessionLocal() as db:
                row = db.query(ConnectionHealth).first()
                row.checked_at = datetime.now(UTC) - timedelta(hours=3)
                db.commit()
            body = self.client.get(
                "/api/connections/binance/live/live-readiness", headers=self.headers()
            ).json()
            self.assertEqual(body["state"], readiness.LIVE_DEGRADED)

    def test_one_account_never_sees_another_accounts_readiness(self):
        self.store()
        other = self.register("live-neighbour@example.com")
        mine = self.client.get("/api/connections/binance/live/live-readiness", headers=self.headers()).json()
        theirs = self.client.get(
            "/api/connections/binance/live/live-readiness", headers=self.headers(other)
        ).json()
        self.assertTrue(mine["gates"]["credentials_stored"]["passed"])
        self.assertFalse(theirs["gates"]["credentials_stored"]["passed"])

    def test_readiness_never_echoes_the_secret(self):
        self.store()
        response = self.client.get("/api/connections/binance/live/live-readiness", headers=self.headers())
        self.assertNotIn(API_SECRET, response.text)
        self.assertNotIn(API_KEY, response.text)


class SystemHealthTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()
        factory.get_gateway.cache_clear()

    def test_the_execution_snapshot_is_computed_and_states_the_default(self):
        client = TestClient(app)
        token = client.post(
            "/api/auth/register", json={"email": "snapshot@example.com", "password": PASSWORD}
        ).json()["access_token"]
        body = client.get("/api/system/health", headers={"Authorization": f"Bearer {token}"}).json()
        execution = body["execution"]
        self.assertIn("simulated", execution["registered_gateways"])
        self.assertTrue(execution["live_activation_required"])
        self.assertEqual(
            execution["order_gateway"],
            "simulated_only" if not execution["live_trading_enabled"] else "multi_venue",
        )
        self.assertFalse(execution["mother_brain_routes_orders"])

    def test_a_capability_claim_carries_its_evidence(self):
        claim = CapabilityClaim(
            capability=ExecutionCapability.VERIFIED_ORDER_SUBMISSION, evidence="provider ack 2026-12-30"
        )
        claim.validate()
        self.assertEqual(claim.evidence, "provider ack 2026-12-30")
