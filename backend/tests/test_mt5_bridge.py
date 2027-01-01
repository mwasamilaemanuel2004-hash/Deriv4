"""MT5 bridge request contracts: credentials are per-account and money stays Decimal."""

import hashlib
import hmac
import json
import unittest
from unittest.mock import patch

import support  # noqa: F401

from app.config import settings
from app.mt5_bridge import Mt5BridgeError, Mt5DataError, _credentials, _post, money, volume
from app.accounts.venues import Mt5Client, VenueUnavailable


class Mt5BridgeContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.old_demo = settings.mt5_demo_bridge_url
        self.old_live = settings.mt5_live_bridge_url
        self.old_secret = settings.mt5_bridge_secret
        settings.__dict__["mt5_demo_bridge_url"] = "https://mt5.example.test"
        settings.__dict__["mt5_live_bridge_url"] = "https://mt5-live.example.test"
        settings.__dict__["mt5_bridge_secret"] = "bridge-test-secret"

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
        expected = hmac.new(
            b"bridge-test-secret", captured["body"].encode(), hashlib.sha256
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
        self.assertEqual(view.balances[0].free, money("1250.25", "balance"))
        self.assertTrue(view.can_trade)
        self.assertTrue(view.is_virtual)

    def test_mt5_client_rejects_a_bridge_response_for_a_different_account(self):
        async def fake_account(credentials, mode):
            return {
                "login": "999999", "server": "Other-Broker", "balance": "1",
                "equity": "1", "margin": "0", "free_margin": "1",
                "currency": "USD", "trade_allowed": True, "trade_expert": True,
            }

        with patch("app.mt5_bridge.account", side_effect=fake_account):
            with self.assertRaisesRegex(VenueUnavailable, "does not match the selected connection"):
                Mt5Client(environment="demo").fetch_account(
                    {"login": "123456", "password": "secret", "server": "Broker-Demo"}
                )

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


if __name__ == "__main__":
    unittest.main()
