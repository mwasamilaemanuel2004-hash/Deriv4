"""MT5 bridge request contracts: credentials are per-account and money stays Decimal."""

import hashlib
from dataclasses import replace
import hmac
import json
import unittest
from decimal import Decimal
from unittest.mock import patch

import support  # noqa: F401

from app.accounts.venues import Mt5Client, VenueUnavailable
from app.config import settings
from app.enums import ExecutionMode, MarketDivision, OrderSide, OrderType
from app.execution.contracts import ExecutionCapability, NoEligibleVenue, OrderIntent
from app.execution.orders import OrderBuilder, OrderValidationError
from app.execution.providers import Mt5AccountAdapter
from app.execution.router import ExecutionRouter
from app.mt5_bridge import (
    Mt5BridgeError,
    Mt5DataError,
    _credentials,
    _post,
    cancel_order,
    close_position,
    history,
    money,
    place_pending_order,
    volume,
)


class Mt5BridgeContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.old_demo = settings.mt5_demo_bridge_url
        self.old_live = settings.mt5_live_bridge_url
        self.old_secret = settings.mt5_bridge_secret
        settings.__dict__["mt5_demo_bridge_url"] = "https://mt5.example.test"
        settings.__dict__["mt5_live_bridge_url"] = "https://mt5-live.example.test"
        settings.__dict__["mt5_bridge_secret"] = "bridge-test-secret-0123456789-abcdefgh"

    def tearDown(self) -> None:
        settings.__dict__["mt5_demo_bridge_url"] = self.old_demo
        settings.__dict__["mt5_live_bridge_url"] = self.old_live
        settings.__dict__["mt5_bridge_secret"] = self.old_secret

    def test_credentials_require_login_password_and_exact_server(self):
        with self.assertRaises(Mt5BridgeError):
            _credentials({"login": "123", "password": "secret"})
        self.assertEqual(
            _credentials({"login": "123", "password": "secret", "server": "Broker-Demo"}),
            {"login": "123", "password": "secret", "server": "Broker-Demo"},
        )

    def test_remote_bridge_requires_https(self):
        settings.__dict__["mt5_demo_bridge_url"] = "http://mt5.example.test"
        with self.assertRaisesRegex(Mt5BridgeError, "HTTPS"):
            _post("demo", "account", {}, {"login": "1", "password": "x", "server": "demo"})

    def test_signed_request_contains_the_selected_account_credentials(self):
        captured = {}

        def fake_request(method, url, *, headers, body_text, idempotent):
            captured.update({"method": method, "url": url, "headers": headers, "body": body_text})
            return {"ok": True, "login": 123}

        credentials = {"login": "123", "password": "private-test", "server": "Broker-Demo"}
        with patch("app.mt5_bridge.request_json", side_effect=fake_request):
            result = _post("demo", "account", {}, credentials)

        body = json.loads(captured["body"])
        self.assertEqual(body["environment"], "demo")
        timestamp = captured["headers"]["X-Bridge-Timestamp"]
        nonce = captured["headers"]["X-Bridge-Nonce"]
        self.assertTrue(timestamp.isdigit())
        self.assertGreaterEqual(len(nonce), 16)
        expected = hmac.new(
            b"bridge-test-secret-0123456789-abcdefgh", f"{timestamp}.{nonce}.".encode() + captured["body"].encode(), hashlib.sha256
        ).hexdigest()
        self.assertEqual(result["login"], 123)
        self.assertEqual(body["credentials"], credentials)
        self.assertEqual(captured["headers"]["X-Bridge-Signature"], expected)
        self.assertEqual(captured["method"], "POST")

    def test_missing_credentials_are_never_replaced_by_host_global_credentials(self):
        with self.assertRaisesRegex(Mt5BridgeError, "Select an owned MT5 connection"):
            _post("live", "account", {})

    def test_money_rejects_non_finite_and_boolean_values(self):
        for value in ("NaN", "Infinity", "-Infinity", True, None):
            with self.subTest(value=value), self.assertRaises(Mt5DataError):
                money(value, "balance")

    def test_volume_must_be_positive_and_finite(self):
        self.assertEqual(volume("0.10"), money("0.10", "volume"))
        for value in ("0", "-0.1", "NaN"):
            with self.subTest(value=value), self.assertRaises(Mt5DataError):
                volume(value)

    def test_mutating_bridge_calls_are_not_automatically_retried(self):
        credentials = {"login": "123", "password": "secret", "server": "Broker-Demo"}
        seen = []

        def fake_request(method, url, *, headers, body_text, idempotent):
            seen.append((url.rsplit("/", 1)[-1], idempotent))
            return {"ok": True}

        with patch("app.mt5_bridge.request_json", side_effect=fake_request):
            for action in ("order", "pending-order", "cancel-order", "close-position", "modify-position"):
                _post("demo", action, {}, credentials)

        self.assertEqual(seen, [(action, False) for action in ("order", "pending-order", "cancel-order", "close-position", "modify-position")])

    def test_pending_cancel_close_and_history_client_calls_are_account_scoped(self):
        import asyncio

        credentials = {"login": "123", "password": "secret", "server": "Broker-Demo"}
        calls = []

        def fake_post(mode, action, payload, selected):
            calls.append((mode, action, payload, selected))
            if action == "pending-order":
                return {"ok": True, "ticket": "789", "price": "1.1", "volume": "0.02"}
            if action == "cancel-order":
                return {"ok": True, "ticket": payload["ticket"]}
            if action == "close-position":
                return {"ok": True, "position_ticket": payload["ticket"], "order_ticket": "790", "deal_ticket": "791"}
            return {"ok": True, "orders": [{"ticket": "789"}], "deals": [{"ticket": "791"}]}

        with patch("app.mt5_bridge._post", side_effect=fake_post):
            pending = asyncio.run(
                place_pending_order(
                    "EURUSD", "BUY", "BUY_LIMIT", "0.02", "1.10", credentials, "demo", "pending-client-789", "pending-test-002"
                )
            )
            cancelled = asyncio.run(
                cancel_order("789", credentials, "demo")
            )
            closed = asyncio.run(
                close_position("456", credentials, "demo")
            )
            history_result = asyncio.run(
                history(1, 100, credentials, "demo")
            )

        self.assertEqual(pending["ticket"], "789")
        self.assertEqual(cancelled["ticket"], "789")
        self.assertEqual(closed["position_ticket"], "456")
        self.assertEqual(history_result["deals"][0]["ticket"], "791")
        self.assertTrue(all(call[3] == credentials for call in calls))
        self.assertTrue(all(call[0] == "demo" for call in calls))

    def test_mt5_client_uses_the_selected_demo_bridge_and_returns_real_account_fields(self):
        async def fake_account(credentials, mode):
            self.assertEqual(credentials["login"], "123456")
            self.assertEqual(mode, "demo")
            return {
                "login": "123456",
                "server": "Broker-Demo",
                "balance": "1250.25",
                "equity": "1260.50",
                "margin": "20",
                "free_margin": "1240.50",
                "currency": "USD",
                "trade_allowed": True,
                "trade_expert": True,
            }

        with patch("app.mt5_bridge.account", side_effect=fake_account):
            view = Mt5Client(environment="demo").fetch_account(
                {"login": "123456", "password": "secret", "server": "Broker-Demo"}
            )
        self.assertEqual(view.account_id, "mt5:123456@Broker-Demo")
        self.assertEqual(view.balances[0].free, money("1240.50", "free_margin"))
        self.assertEqual(view.balances[0].locked, money("20", "margin"))
        self.assertEqual(view.balances[0].total, money("1260.50", "equity"))
        self.assertEqual(view.details["balance"], "1250.25")
        self.assertEqual(view.details["equity"], "1260.50")
        self.assertEqual(view.details["free_margin"], "1240.50")
        self.assertTrue(view.can_trade)
        self.assertTrue(view.is_virtual)

    def test_mt5_client_funding_history_returns_only_account_balance_operations(self):
        async def fake_history(start, end, credentials, mode):
            self.assertLess(start, end)
            self.assertEqual(mode, "demo")
            return {
                "deals": [
                    {"ticket": 1, "type": 2, "profit": Decimal("500.00")},
                    {"ticket": 2, "type": 0, "profit": Decimal("12.00")},
                ]
            }

        credentials = {"login": "123456", "password": "secret", "server": "Broker-Demo"}
        with patch("app.mt5_bridge.history", side_effect=fake_history):
            rows = Mt5Client(environment="demo").fetch_funding_history(credentials)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["funding_kind"], "balance")
        self.assertEqual(rows[0]["profit"], Decimal("500.00"))

    def test_mt5_client_quote_uses_symbol_credentials_environment_order(self):
        async def fake_quote(symbol, credentials, mode):
            return {"symbol": symbol, "bid": Decimal("1.1000"), "ask": Decimal("1.1002")}

        credentials = {"login": "123456", "password": "secret", "server": "Broker-Demo"}
        with patch("app.mt5_bridge.quote", side_effect=fake_quote) as quote:
            result = Mt5Client(environment="demo").fetch_quote(credentials, "EURUSD")
        quote.assert_called_once_with("EURUSD", credentials, "demo")
        self.assertEqual(result["symbol"], "EURUSD")

    def test_mt5_client_rejects_a_bridge_response_for_a_different_account(self):
        async def fake_account(credentials, mode):
            return {
                "login": "999999", "server": "Other-Broker", "balance": "1",
                "equity": "1", "margin": "0", "free_margin": "1",
                "currency": "USD", "trade_allowed": True, "trade_expert": True,
            }

        with patch("app.mt5_bridge.account", side_effect=fake_account):  # noqa: SIM117 - preserve explicit context lifetime
            with self.assertRaisesRegex(VenueUnavailable, "does not match the selected connection"):
                Mt5Client(environment="demo").fetch_account(
                    {"login": "123456", "password": "secret", "server": "Broker-Demo"}
                )

    def test_mt5_execution_adapter_uses_terminal_symbol_rules_but_has_no_verified_claims(self):
        async def fake_symbols(credentials, mode):
            self.assertEqual(credentials["server"], "Broker-Demo")
            self.assertEqual(mode, "demo")
            return [{
                "symbol": "EURUSD",
                "digits": 5,
                "volume_min": "0.01",
                "volume_max": "100",
                "volume_step": "0.01",
                "trade_mode": 4,
                "order_mode": 7,
            }]

        with patch("app.execution.providers.mt5_symbols", side_effect=fake_symbols):
            adapter = Mt5AccountAdapter(
                {"login": "123456", "password": "secret", "server": "Broker-Demo"},
                environment="demo",
            )
            rules = adapter.instrument_rules("EURUSD")
        self.assertIsNotNone(rules)
        self.assertEqual(rules.tick_size, money("0.00001", "tick"))
        self.assertEqual(rules.quantity_step, money("0.01", "step"))
        self.assertEqual({item.value for item in rules.order_types}, {"market", "limit", "stop"})
        self.assertEqual({item.value for item in rules.time_in_force}, {"gtc"})
        self.assertEqual({item.value for item in rules.allowed_sides}, {"buy", "sell"})
        self.assertEqual({item.value for item in adapter.divisions}, {"forex", "crypto", "stocks", "commodities", "indices", "metals"})
        self.assertEqual(adapter.capabilities(), ())
        self.assertFalse(adapter.has_capability(ExecutionCapability.VERIFIED_ORDER_SUBMISSION))
        intent = OrderIntent(
            division=MarketDivision.FOREX,
            symbol="EURUSD",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=Decimal("0.02"),
            mode=ExecutionMode.LIVE,
            strategy_key="mt5-unverified",
            agent_id="test",
            risk_approval_ref="none",
            idempotency_key="mt5-unverified-order",
            provider="mt5",
        )
        with self.assertRaises(NoEligibleVenue) as caught:
            ExecutionRouter((adapter,)).route(intent)
        self.assertIn("verified_order_submission", caught.exception.rejected["mt5"])
        self.assertFalse(adapter.health().connected)

        long_only_rules = replace(rules, allowed_sides=frozenset({OrderSide.BUY}))
        sell_intent = replace(intent, side=OrderSide.SELL)
        with self.assertRaises(OrderValidationError) as side_error:
            OrderBuilder().build(sell_intent, long_only_rules, provider="mt5")
        self.assertEqual(side_error.exception.code, "side_unsupported")

    def test_mt5_disabled_and_close_only_symbols_are_not_executable(self):
        for trade_mode in (0, 3, 99):
            async def fake_symbols(credentials, mode, selected_mode=trade_mode):
                return [{
                    "symbol": "EURUSD",
                    "digits": 5,
                    "volume_min": "0.01",
                    "volume_max": "100",
                    "volume_step": "0.01",
                    "trade_mode": selected_mode,
                    "order_mode": 7,
                }]

            with patch("app.execution.providers.mt5_symbols", side_effect=fake_symbols):
                adapter = Mt5AccountAdapter(
                    {"login": "123456", "password": "secret", "server": "Broker-Demo"},
                    environment="demo",
                )
                self.assertIsNone(adapter.instrument_rules("EURUSD"))

        async def market_not_allowed(credentials, mode):
            return [{
                "symbol": "EURUSD",
                "digits": 5,
                "volume_min": "0.01",
                "volume_max": "100",
                "volume_step": "0.01",
                "trade_mode": 4,
                "order_mode": 6,
            }]

        with patch("app.execution.providers.mt5_symbols", side_effect=market_not_allowed):
            adapter = Mt5AccountAdapter(
                {"login": "123456", "password": "secret", "server": "Broker-Demo"},
                environment="demo",
            )
            rules = adapter.instrument_rules("EURUSD")
        self.assertIsNotNone(rules)
        self.assertEqual({item.value for item in rules.order_types}, {"limit", "stop"})

    def test_mt5_active_pending_order_reports_partial_fill_from_remaining_lots(self):
        adapter = Mt5AccountAdapter(
            {"login": "123456", "password": "secret", "server": "Broker-Demo"},
            environment="demo",
        )
        with patch(
            "app.execution.providers.mt5_orders",
            return_value=[{"ticket": "789", "volume_initial": "0.10", "volume_current": "0.04"}],
        ):
            status = adapter._status("789")
        self.assertEqual(status.state.value, "partially_filled")
        self.assertEqual(status.filled_quantity, money("0.06", "filled"))
        self.assertEqual(status.remaining_quantity, money("0.04", "remaining"))

    def test_mt5_cancelled_order_without_deals_is_not_reported_as_filled(self):
        adapter = Mt5AccountAdapter(
            {"login": "123456", "password": "secret", "server": "Broker-Demo"},
            environment="demo",
        )
        with patch("app.execution.providers.mt5_orders", return_value=[]), patch.object(
            adapter,
            "_history",
            return_value={
                "orders": [
                    {
                        "ticket": "789",
                        "state": 2,
                        "volume_initial": "0.10",
                        "volume_current": "0",
                    }
                ],
                "deals": [],
            },
        ):
            status = adapter._status("789")
        self.assertEqual(status.state.value, "cancelled")
        self.assertEqual(status.filled_quantity, money("0", "filled"))
        self.assertEqual(status.remaining_quantity, money("0.10", "remaining"))

    def test_mt5_adapter_exposes_cash_and_margin_summary_without_fabricating_equity(self):
        async def fake_account(credentials, mode):
            self.assertEqual(credentials["login"], "123456")
            self.assertEqual(mode, "demo")
            return {
                "login": "123456",
                "server": "Broker-Demo",
                "balance": "1000",
                "equity": "1025",
                "margin": "25",
                "free_margin": "1000",
                "currency": "USD",
            }

        adapter = Mt5AccountAdapter(
            {"login": "123456", "password": "secret", "server": "Broker-Demo"},
            environment="demo",
        )
        with patch("app.execution.providers.mt5_account", side_effect=fake_account):
            balances = adapter.account_balances()
            summary = adapter.account_summary()
        self.assertEqual(balances["USD"], (money("1000", "balance"), money("0", "locked")))
        self.assertEqual(summary["equity"], "1025")
        self.assertEqual(summary["margin"], "25")

    def test_mt5_adapter_close_and_modify_use_the_selected_account(self):
        async def fake_close(ticket, credentials, mode):
            self.assertEqual(ticket, "7788")
            self.assertEqual(credentials["login"], "123456")
            self.assertEqual(mode, "demo")
            return {"position_ticket": ticket, "order_ticket": "7790", "deal_ticket": "7791"}

        async def fake_modify(ticket, credentials, *, stop_loss, take_profit, mode):
            self.assertEqual(ticket, "7788")
            self.assertEqual(credentials["login"], "123456")
            self.assertEqual(mode, "demo")
            self.assertEqual(str(stop_loss), "1.08000")
            self.assertEqual(str(take_profit), "1.09000")
            return {"ticket": ticket, "stop_loss": stop_loss, "take_profit": take_profit}

        adapter = Mt5AccountAdapter(
            {"login": "123456", "password": "secret", "server": "Broker-Demo"},
            environment="demo",
        )
        with (
            patch("app.execution.providers.mt5_close_position", side_effect=fake_close),
            patch("app.execution.providers.mt5_modify_position", side_effect=fake_modify),
        ):
            closed = adapter.close_position("7788")
            modified = adapter.modify_position("7788", stop_loss="1.08000", take_profit="1.09000")
        self.assertEqual(closed["position_ticket"], "7788")
        self.assertEqual(str(modified["stop_loss"]), "1.08000")

    def test_mt5_client_does_not_claim_trading_when_terminal_disallows_it(self):
        async def fake_account(credentials, mode):
            return {
                "login": "123456", "server": "Broker-Demo", "balance": "1",
                "equity": "1", "margin": "0", "free_margin": "1",
                "currency": "USD", "trade_allowed": False, "trade_expert": True,
            }

        with patch("app.mt5_bridge.account", side_effect=fake_account):
            view = Mt5Client(environment="demo").fetch_account(
                {"login": "123456", "password": "secret", "server": "Broker-Demo"}
            )
        self.assertFalse(view.can_trade)


class Mt5TerminalBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import importlib.util
        from pathlib import Path

        bridge_path = Path(__file__).resolve().parents[2] / "integrations" / "mt5_bridge" / "bridge.py"
        spec = importlib.util.spec_from_file_location("mwasa_mt5_terminal_bridge", bridge_path)
        if spec is None or spec.loader is None:
            raise RuntimeError("could not load MT5 terminal bridge for tests")
        cls.bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.bridge)

    def setUp(self) -> None:
        from pathlib import Path
        from tempfile import TemporaryDirectory

        self.old_mt5 = self.bridge.mt5
        self.old_nonce_db = self.bridge.NONCE_DB
        self.nonce_dir = TemporaryDirectory()
        self.bridge.NONCE_DB = str(Path(self.nonce_dir.name) / "nonces.sqlite3")
        self.bridge.mt5 = self.FakeTerminal()

    def tearDown(self) -> None:
        self.bridge.mt5 = self.old_mt5
        self.bridge.NONCE_DB = self.old_nonce_db
        self.nonce_dir.cleanup()

    class FakeTerminal:
        ACCOUNT_TRADE_MODE_DEMO = 0
        ACCOUNT_TRADE_MODE_CONTEST = 1
        ACCOUNT_TRADE_MODE_REAL = 2
        ORDER_TYPE_BUY = 0
        ORDER_TYPE_SELL = 1
        ORDER_TYPE_BUY_LIMIT = 2
        ORDER_TYPE_SELL_LIMIT = 3
        ORDER_TYPE_BUY_STOP = 4
        ORDER_TYPE_SELL_STOP = 5
        POSITION_TYPE_BUY = 0
        TRADE_ACTION_DEAL = 1
        TRADE_ACTION_PENDING = 5
        TRADE_ACTION_REMOVE = 8
        TRADE_ACTION_SLTP = 6
        ORDER_TIME_GTC = 0
        ORDER_FILLING_IOC = 1
        ORDER_FILLING_RETURN = 2
        ORDER_FILLING_FOK = 0
        SYMBOL_FILLING_FOK = 1
        SYMBOL_FILLING_IOC = 2
        SYMBOL_TRADE_EXECUTION_MARKET = 2
        TRADE_RETCODE_DONE = 10009
        TRADE_RETCODE_DONE_PARTIAL = 10010
        TRADE_RETCODE_PLACED = 10008

        def __init__(self):
            self.shutdown_calls = 0
            self.initialized = []
            self.checked = []
            self.sent = []
            from types import SimpleNamespace

            self.current_orders = [SimpleNamespace(ticket=789)]
            self.current_positions = [
                SimpleNamespace(ticket=456, symbol="EURUSD", type=0, volume=0.02)
            ]
            self.mode = self.ACCOUNT_TRADE_MODE_DEMO

        def shutdown(self):
            self.shutdown_calls += 1

        def initialize(self, **kwargs):
            self.initialized.append(kwargs)
            return True

        def account_info(self):
            from types import SimpleNamespace

            return SimpleNamespace(
                login=12345,
                server="Broker-Demo",
                trade_mode=self.mode,
                trade_allowed=True,
                trade_expert=True,
            )

        def last_error(self):
            return (0, "ok")

        def symbol_info(self, symbol):
            from types import SimpleNamespace

            return SimpleNamespace(
                volume_min=0.01,
                volume_max=100.0,
                volume_step=0.01,
                trade_tick_size=0.01,
                trade_contract_size=100000,
                currency_profit="USD",
                point=0.00001,
                digits=5,
                filling_mode=2,
                trade_exemode=2,
            )

        def symbol_info_tick(self, symbol):
            from types import SimpleNamespace

            return SimpleNamespace(bid=1.1, ask=1.2)

        def order_check(self, request):
            from types import SimpleNamespace

            self.checked.append(request)
            return SimpleNamespace(retcode=0)

        def orders_get(self):
            return self.current_orders

        def positions_get(self):
            return self.current_positions

        def history_orders_get(self, start, end):
            from types import SimpleNamespace

            return [SimpleNamespace(
                ticket=789, symbol="EURUSD", type=0, state=1,
                volume_initial=0.02, volume_current=0.0, price_open=1.2, time_done_msc=1000
            )]

        def history_deals_get(self, start, end):
            from types import SimpleNamespace

            return [SimpleNamespace(
                ticket=790, order=789, position_id=456, symbol="EURUSD", type=0,
                volume=0.02, price=1.2, commission=-0.1, swap=0.0, profit=1.0, time_msc=1000
            )]

        def order_send(self, request):
            from types import SimpleNamespace

            self.sent.append(request)
            return SimpleNamespace(
                retcode=self.TRADE_RETCODE_DONE,
                order=789,
                deal=790,
                price=request.get("price", 1.2),
                comment="done",
            )

    def test_connect_binds_the_exact_login_and_server(self):
        result = self.bridge.connect(
            {"login": "12345", "password": "secret", "server": "Broker-Demo"}, "demo"
        )
        self.assertEqual(result, {"login": 12345, "server": "Broker-Demo", "trade_mode": 0})
        self.assertEqual(self.bridge.mt5.initialized[0]["login"], 12345)

    def test_demo_environment_refuses_a_real_account(self):
        self.bridge.mt5.mode = self.bridge.mt5.ACCOUNT_TRADE_MODE_REAL
        with self.assertRaisesRegex(RuntimeError, "does not match"):
            self.bridge.connect(
                {"login": "12345", "password": "secret", "server": "Broker-Demo"}, "demo"
            )
        self.assertGreater(self.bridge.mt5.shutdown_calls, 0)

    def test_live_environment_refuses_a_demo_account(self):
        with self.assertRaisesRegex(RuntimeError, "does not match"):
            self.bridge.connect(
                {"login": "12345", "password": "secret", "server": "Broker-Demo"}, "live"
            )

    def test_market_order_checks_broker_volume_and_runs_order_check_first(self):
        result = self.bridge.order("EURUSD", "BUY", "0.02", "market-test-001")
        self.assertTrue(result["ok"])
        self.assertEqual(result["ticket"], 789)
        self.assertEqual(len(self.bridge.mt5.checked), 1)
        self.assertEqual(len(self.bridge.mt5.sent), 1)
        self.assertEqual(self.bridge.mt5.sent[0]["type_filling"], self.bridge.mt5.ORDER_FILLING_IOC)

    def test_market_order_reuses_prior_order_for_the_same_client_id(self):
        magic, comment = self.bridge._client_order_identity("same-idempotency-key")
        from types import SimpleNamespace

        self.bridge.mt5.current_orders = [
            SimpleNamespace(
                ticket=654,
                magic=magic,
                comment=comment,
                symbol="EURUSD",
                type=self.bridge.mt5.ORDER_TYPE_BUY,
                price_open=1.2,
                volume_initial=0.02,
            )
        ]
        result = self.bridge.order("EURUSD", "BUY", "0.02", "same-idempotency-key")
        self.assertTrue(result["ok"])
        self.assertTrue(result["duplicate"])
        self.assertEqual(result["ticket"], "654")
        self.assertEqual(self.bridge.mt5.sent, [])

    def test_pending_order_refuses_price_off_broker_tick_size(self):
        result = self.bridge.pending_order(
            "EURUSD", "BUY", "BUY_LIMIT", "0.02", "1.105", "pending-bad-tick"
        )
        self.assertFalse(result["ok"])
        self.assertIn("tick size", result["error"])
        self.assertEqual(self.bridge.mt5.sent, [])

    def test_reusing_client_order_id_with_changed_parameters_is_refused(self):
        magic, comment = self.bridge._client_order_identity("same-idempotency-key")
        from types import SimpleNamespace

        self.bridge.mt5.current_orders = [
            SimpleNamespace(
                ticket=654,
                magic=magic,
                comment=comment,
                symbol="EURUSD",
                type=self.bridge.mt5.ORDER_TYPE_BUY,
                price_open=1.2,
                volume_initial=0.03,
            )
        ]
        with self.assertRaisesRegex(RuntimeError, "different MT5 order parameters"):
            self.bridge.order("EURUSD", "BUY", "0.02", "same-idempotency-key")
        self.assertEqual(self.bridge.mt5.sent, [])

    def test_market_order_reuses_existing_idempotency_key_without_resubmitting(self):
        magic, comment = self.bridge._client_order_identity("stable-market-order")
        from types import SimpleNamespace

        existing = SimpleNamespace(
            ticket=987,
            magic=magic,
            comment=comment,
            symbol="EURUSD",
            type=self.bridge.mt5.ORDER_TYPE_BUY,
            volume_initial=0.02,
            price_open=1.2,
        )
        self.bridge.mt5.orders_get = lambda: [existing]
        self.bridge.mt5.history_orders_get = lambda start, end: []
        result = self.bridge.order("EURUSD", "BUY", "0.02", "stable-market-order")
        self.assertTrue(result["ok"])
        self.assertTrue(result["duplicate"])
        self.assertEqual(result["ticket"], "987")
        self.assertEqual(self.bridge.mt5.sent, [])

    def test_pending_order_idempotency_rejects_reuse_with_a_different_price(self):
        magic, comment = self.bridge._client_order_identity("stable-pending-order")
        from types import SimpleNamespace

        existing = SimpleNamespace(
            ticket=988,
            magic=magic,
            comment=comment,
            symbol="EURUSD",
            type=self.bridge.mt5.ORDER_TYPE_BUY_LIMIT,
            volume_initial=0.02,
            price_open=1.1,
        )
        self.bridge.mt5.orders_get = lambda: [existing]
        self.bridge.mt5.history_orders_get = lambda start, end: []
        with self.assertRaisesRegex(RuntimeError, "different MT5 order parameters"):
            self.bridge.pending_order(
                "EURUSD", "BUY", "BUY_LIMIT", "0.02", "1.2", "stable-pending-order"
            )

    def test_market_order_refuses_when_terminal_disables_automated_trading(self):
        original = self.bridge.mt5.account_info
        self.bridge.mt5.account_info = lambda: type(
            "Account", (), {"trade_allowed": True, "trade_expert": False}
        )()
        try:
            with self.assertRaisesRegex(PermissionError, "does not permit automated trading"):
                self.bridge.order("EURUSD", "BUY", "0.02", "trade-disabled-001")
            self.assertEqual(self.bridge.mt5.sent, [])
        finally:
            self.bridge.mt5.account_info = original

    def test_market_order_refuses_invalid_side_and_off_step_volume(self):
        bad_side = self.bridge.order("EURUSD", "HOLD", "0.02", "bad-side-001")
        bad_step = self.bridge.order("EURUSD", "BUY", "0.015", "bad-volume-001")
        self.assertFalse(bad_side["ok"])
        self.assertFalse(bad_step["ok"])
        self.assertEqual(self.bridge.mt5.sent, [])

    def test_signed_bridge_request_rejects_replay_and_stale_timestamp(self):
        from time import time

        self.bridge.SECRET = "bridge-test-secret-0123456789-abcdefgh"
        raw = b'{"action":"account"}'
        timestamp = str(int(time()))
        nonce = "unique-nonce-value-123456789"
        signature = self.bridge.expected_signature(raw, timestamp, nonce)
        self.assertTrue(self.bridge.verify_request_signature(raw, timestamp, nonce, signature))
        self.assertFalse(self.bridge.verify_request_signature(raw, timestamp, nonce, signature))

        stale_timestamp = str(int(time()) - 61)
        stale_nonce = "another-unique-nonce-123456789"
        stale_signature = self.bridge.expected_signature(raw, stale_timestamp, stale_nonce)
        self.assertFalse(
            self.bridge.verify_request_signature(raw, stale_timestamp, stale_nonce, stale_signature)
        )
    def test_bridge_rejects_unbounded_timestamp_header(self):
        self.bridge.SECRET = "bridge-test-secret-0123456789-abcdefgh"
        raw = b'{"action":"account"}'
        timestamp = "9" * 100
        nonce = "bounded-nonce-value-123456789"
        signature = self.bridge.expected_signature(raw, timestamp, nonce)
        self.assertFalse(self.bridge.verify_request_signature(raw, timestamp, nonce, signature))
    def test_consumed_nonce_survives_process_local_lock_reset(self):
        import threading
        from time import time

        self.bridge.SECRET = "bridge-test-secret-0123456789-abcdefgh"
        raw = b'{"action":"order"}'
        timestamp = str(int(time()))
        nonce = "durable-nonce-value-123456789"
        signature = self.bridge.expected_signature(raw, timestamp, nonce)
        self.assertTrue(self.bridge.verify_request_signature(raw, timestamp, nonce, signature))
        self.bridge._NONCE_LOCK = threading.Lock()
        self.assertFalse(self.bridge.verify_request_signature(raw, timestamp, nonce, signature))
    def test_dispatch_requires_credentials_on_every_request(self):
        result = self.bridge.dispatch("account", {})
        self.assertFalse(result["ok"])
        self.assertIn("per-account credentials", result["error"])


    def test_pending_order_is_prechecked_and_uses_exact_broker_ticket(self):
        result = self.bridge.pending_order("EURUSD", "BUY", "BUY_LIMIT", "0.02", "1.10", "pending-test-001")
        self.assertTrue(result["ok"])
        self.assertEqual(result["ticket"], "789")
        self.assertEqual(self.bridge.mt5.sent[-1]["action"], self.bridge.mt5.TRADE_ACTION_PENDING)

    def test_cancel_and_close_target_only_the_requested_ticket(self):
        cancelled = self.bridge.cancel_order("789")
        closed = self.bridge.close_position("456")
        self.assertTrue(cancelled["ok"])
        self.assertEqual(cancelled["ticket"], "789")
        self.assertTrue(closed["ok"])
        self.assertEqual(closed["position_ticket"], "456")

    def test_history_returns_provider_order_and_deal_records(self):
        result = self.bridge.history(1, 100)
        self.assertTrue(result["ok"])
        self.assertEqual(result["orders"][0]["ticket"], "789")
        self.assertEqual(result["deals"][0]["ticket"], "790")


if __name__ == "__main__":
    unittest.main()
