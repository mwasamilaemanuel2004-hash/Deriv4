"""Stage 1.4: per-account credentials reach the venue, and withdrawal stays impossible.

Every venue response here comes from a local fake Binance that recomputes the HMAC signature. That proves the wiring
and the isolation; it is not provider evidence, so the adapter still claims no capability.
"""

import hashlib
import hmac
import json
import threading
import unittest
from datetime import UTC, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import support  # noqa: F401
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.enums import MarketDivision, OrderSide, OrderType
from app.execution.contracts import (
    ExecutionContractError,
    ExecutionMode,
    InstrumentRules,
    OrderDraft,
    OrderIntent,
)
from app.execution.credentials import CredentialUnavailable, live_credential_provider, trading_credential
from app.execution.providers import binance as binance_client
from app.execution.providers import build_live_adapter
from app.main import app
from app.security import withdrawal

PASSWORD = "password1234"
KEY_A, SECRET_A = "account-a-key-0001", "account-a-secret-0001"
KEY_B, SECRET_B = "account-b-key-0002", "account-b-secret-0002"


class _FakeBinance(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen: list[dict[str, object]] = []
    next_status: dict[str, str] = {}

    def _reply(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle(self, method: str) -> None:  # noqa: D401
        parsed = urlparse(self.path)
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        signature = params.pop("signature", "")
        api_key = self.headers.get("X-MBX-APIKEY", "")
        secret = SECRET_A if api_key == KEY_A else SECRET_B
        canonical = "&".join(f"{k}={params[k]}" for k in sorted(params))
        expected = hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()
        type(self).seen.append(
            {"method": method, "path": parsed.path, "api_key": api_key, "valid": signature == expected}
        )
        if signature != expected:
            self._reply({"code": -1022, "msg": "Signature for this request is not valid."}, 401)
            return
        if parsed.path == "/api/v3/order" and method == "POST":
            self._reply({"orderId": 4242, "status": "NEW", "symbol": params.get("symbol")})
        elif parsed.path == "/api/v3/order" and method == "GET":
            self._reply({"orderId": 4242, "status": "PARTIALLY_FILLED", "executedQty": "0.4", "origQty": "1"})
        elif parsed.path == "/api/v3/order" and method == "DELETE":
            self._reply({"orderId": 4242, "status": "CANCELED", "executedQty": "0.4"})
        elif parsed.path == "/api/v3/myTrades":
            self._reply([{"id": 1, "qty": "0.4", "price": "60000", "commission": "0.0004"}])
        else:
            self._reply({"code": -2010, "msg": "Account has insufficient balance"}, 400)

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def do_GET(self) -> None:  # noqa: N802
        self._handle("GET")

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle("DELETE")

    def log_message(self, *args: object) -> None:
        return


def _rules(symbol: str = "BTCUSDT") -> InstrumentRules:
    return InstrumentRules(
        symbol=symbol,
        tick_size=Decimal("0.01"),
        quantity_step=Decimal("0.00001"),
        min_quantity=Decimal("0.00001"),
        min_notional=Decimal("5"),
    )


def _draft(symbol: str = "BTCUSDT", quantity: str = "0.01", idem: str = "idem-1") -> OrderDraft:
    intent = OrderIntent(
        division=MarketDivision.CRYPTO,
        symbol=symbol,
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal(quantity),
        mode=ExecutionMode.LIVE,
        strategy_key="stage14",
        agent_id="agent-a",
        risk_approval_ref="risk-1",
        idempotency_key=idem,
    )
    return OrderDraft(
        internal_id="d1",
        intent=intent,
        provider="binance",
        rules=_rules(symbol),
        notional=Decimal("10"),
        created_at=datetime.now(UTC),
    )


class CredentialIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeBinance)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self) -> None:
        support.fresh_database()
        _FakeBinance.seen.clear()
        self.user_a = self.account(f"a-{self._testMethodName}@example.com", KEY_A, SECRET_A)
        self.user_b = self.account(f"b-{self._testMethodName}@example.com", KEY_B, SECRET_B)

    def account(self, email: str, key: str, secret: str, permission: str = "FULL_TRADING") -> tuple[int, int]:
        response = self.client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
        self.assertEqual(response.status_code, 201, response.text)
        token = response.json()["access_token"]
        stored = self.client.post(
            "/api/connections",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "venue": "binance",
                "environment": "live",
                "permission": permission,
                "credentials": {"api_key": key, "api_secret": secret},
            },
        )
        self.assertEqual(stored.status_code, 201, stored.text)
        return int(response.json()["user"]["id"]), int(stored.json().get("id") or 0)

    def test_the_provider_returns_only_the_owners_credential(self):
        with SessionLocal() as db:
            mine = live_credential_provider(db, user_id=self.user_a[0], venue="binance", environment="live")
            theirs = live_credential_provider(db, user_id=self.user_b[0], venue="binance", environment="live")
            self.assertEqual(mine.values["api_key"], KEY_A)
            self.assertEqual(theirs.values["api_key"], KEY_B)

    def test_an_account_without_a_connection_is_refused_by_name(self):
        with SessionLocal() as db:
            with self.assertRaises(CredentialUnavailable) as caught:
                live_credential_provider(db, user_id=999_999, venue="binance", environment="live")
            self.assertEqual(caught.exception.code, "credential_missing")

    def test_a_read_only_credential_cannot_trade(self):
        user_id, _ = self.account("readonly@example.com", "k-ro", "s-ro", permission="READ_ONLY")
        with SessionLocal() as db:
            with self.assertRaises(CredentialUnavailable) as caught:
                trading_credential(db, user_id=user_id, venue="binance", environment="live")
            self.assertEqual(caught.exception.code, "credential_read_only")

    def test_two_adapters_carry_two_different_keys(self):
        with SessionLocal() as db:
            adapter_a = build_live_adapter(
                db, user_id=self.user_a[0], venue="binance", environment="live", base_url=self.base_url
            )
        with SessionLocal() as db:
            adapter_b = build_live_adapter(
                db, user_id=self.user_b[0], venue="binance", environment="live", base_url=self.base_url
            )
        adapter_a.submit(_draft(idem="a-1"))
        adapter_b.submit(_draft(idem="b-1"))
        keys = [entry["api_key"] for entry in _FakeBinance.seen if entry["method"] == "POST"]
        self.assertEqual(keys, [KEY_A, KEY_B])
        self.assertTrue(all(entry["valid"] for entry in _FakeBinance.seen))


class BinanceOrderLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeBinance)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base_url = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.client_binance = binance_client.BinanceAccountClient(
            api_key=KEY_A, api_secret=SECRET_A, base_url=cls.base_url
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def test_submission_signs_the_request_the_way_binance_expects(self):
        payload = self.client_binance.submit_order(
            symbol="BTCUSDT", side="BUY", order_type="MARKET", quantity="0.01", timestamp_ms=1700000000000
        )
        self.assertEqual(payload["orderId"], 4242)
        self.assertTrue(_FakeBinance.seen[-1]["valid"])

    def test_a_partial_fill_is_reported_as_partial_not_filled(self):
        status = self.client_binance.order_status(symbol="BTCUSDT", provider_order_id="4242")
        self.assertEqual(status["status"], "PARTIALLY_FILLED")
        self.assertEqual(status["executedQty"], "0.4")

    def test_cancellation_and_fills_reach_the_venue(self):
        canceled = self.client_binance.cancel_order(symbol="BTCUSDT", provider_order_id="4242")
        self.assertEqual(canceled["status"], "CANCELED")
        fills = self.client_binance.order_fills(symbol="BTCUSDT", provider_order_id="4242")
        self.assertEqual(len(fills), 1)

    def test_an_empty_credential_never_reaches_the_network(self):
        client = binance_client.BinanceAccountClient(api_key="", api_secret="", base_url=self.base_url)
        before = len(_FakeBinance.seen)
        with self.assertRaises(binance_client.BinanceRejected) as caught:
            client.submit_order(symbol="BTCUSDT", side="BUY", order_type="MARKET", quantity="1")
        self.assertEqual(caught.exception.kind, "authentication_failed")
        self.assertEqual(len(_FakeBinance.seen), before)

    def test_a_venue_error_is_classified_rather_than_parsed_as_text(self):
        client = binance_client.BinanceAccountClient(
            api_key=KEY_A, api_secret=SECRET_A, base_url=self.base_url
        )
        with self.assertRaises(binance_client.BinanceRejected) as caught:
            client.account()
        self.assertEqual(caught.exception.kind, "insufficient_funds")

    def test_a_missing_order_id_is_an_unknown_outcome_not_a_success(self):
        class _Silent:
            def submit_order(self, **kwargs: object) -> dict[str, object]:
                return {}

        from app.execution.providers import BinanceAccountAdapter

        adapter = BinanceAccountAdapter(_Silent())  # type: ignore[arg-type]
        with self.assertRaises(ExecutionContractError):
            adapter.submit(_draft())


class MultiAccountSelectionTests(unittest.TestCase):
    """A user with two accounts on one exchange must never execute on the wrong one."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def setUp(self) -> None:
        support.fresh_database()
        response = self.client.post(
            "/api/auth/register",
            json={"email": f"multi-{self._testMethodName}@example.com", "password": PASSWORD},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.token = response.json()["access_token"]
        self.user_id = int(response.json()["user"]["id"])
        for label, key in (("main", "key-main-0001"), ("scalp", "key-scalp-0002")):
            stored = self.client.post(
                "/api/connections",
                headers={"Authorization": f"Bearer {self.token}"},
                json={
                    "venue": "binance",
                    "environment": "live",
                    "label": label,
                    "permission": "FULL_TRADING",
                    "credentials": {"api_key": key, "api_secret": "secret-" + label},
                },
            )
            self.assertEqual(stored.status_code, 201, stored.text)

    def test_two_accounts_without_a_selector_is_an_error_not_a_guess(self):
        with SessionLocal() as db:
            with self.assertRaises(CredentialUnavailable) as caught:
                live_credential_provider(db, user_id=self.user_id, venue="binance", environment="live")
            self.assertEqual(caught.exception.code, "ambiguous_account")
            self.assertIn("main", str(caught.exception))
            self.assertIn("scalp", str(caught.exception))

    def test_a_label_selects_the_account_the_user_meant(self):
        with SessionLocal() as db:
            scalp = live_credential_provider(
                db, user_id=self.user_id, venue="binance", environment="live", label="scalp"
            )
            main = live_credential_provider(
                db, user_id=self.user_id, venue="binance", environment="live", label="main"
            )
        self.assertEqual(scalp.values["api_key"], "key-scalp-0002")
        self.assertEqual(main.values["api_key"], "key-main-0001")
        self.assertNotEqual(scalp.connection_id, main.connection_id)

    def test_a_missing_label_is_named_rather_than_silently_falling_back(self):
        with SessionLocal() as db:
            with self.assertRaises(CredentialUnavailable) as caught:
                live_credential_provider(
                    db, user_id=self.user_id, venue="binance", environment="live", label="does-not-exist"
                )
            self.assertEqual(caught.exception.code, "credential_missing")


class ConnectionMethodReportTests(unittest.TestCase):
    def test_every_method_is_labelled_and_only_rest_is_implemented(self):
        from app.accounts import provider_matrix, venues

        methods = provider_matrix.connection_methods(venues.spec_for("binance"))
        self.assertEqual(methods["API"]["status"], provider_matrix.IMPLEMENTED)
        for method in ("BROWSER", "TERMINAL", "MCP", "FIX", "WEBSOCKET", "MANUAL"):
            self.assertEqual(methods[method]["status"], provider_matrix.NOT_IMPLEMENTED, method)
            self.assertTrue(methods[method]["detail"])

    def test_an_unimplemented_provider_says_why_instead_of_claiming_a_method(self):
        from app.accounts import provider_matrix, venues

        spec = next(spec for spec in venues.VENUES.values() if not spec.implemented)
        methods = provider_matrix.connection_methods(spec)
        self.assertEqual(methods["API"]["status"], provider_matrix.NOT_IMPLEMENTED)
        self.assertTrue(methods["API"]["detail"])

    def test_the_matrix_payload_carries_the_methods(self):
        from app.accounts import provider_matrix

        row = next(entry for entry in provider_matrix.all_matrices() if entry["provider_id"] == "binance")
        self.assertIn("connection_methods", row)
        self.assertEqual(row["connection_methods"]["TERMINAL"]["status"], provider_matrix.NOT_IMPLEMENTED)


class WithdrawalProhibitionTests(unittest.TestCase):
    def test_withdrawal_is_recognised_across_names(self):
        for subject in ("withdraw", "POST /api/accounts/withdraw", "payout", "transfer_out", "send_funds"):
            self.assertTrue(withdrawal.is_withdrawal(subject), subject)

    def test_deposit_and_history_are_not_withdrawals(self):
        for subject in ("deposit", "withdrawal_history", "funding_history", "read_balance"):
            self.assertFalse(withdrawal.is_withdrawal(subject), subject)

    def test_the_guard_raises_for_a_tool_and_its_description(self):
        with self.assertRaises(withdrawal.WithdrawalDenied):
            withdrawal.guard_tool("withdraw_funds")
        with self.assertRaises(withdrawal.WithdrawalDenied):
            withdrawal.guard_tool("payment_tool", "Use this to withdraw the balance to your bank")

    def test_the_platform_never_allows_withdrawal(self):
        self.assertFalse(withdrawal.withdrawal_allowed())
        self.assertEqual(withdrawal.WITHDRAWAL_PERMISSION, "account.withdraw")


if __name__ == "__main__":
    unittest.main()
