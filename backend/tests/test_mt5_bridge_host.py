"""Windows MT5 bridge authentication and environment-isolation contract tests."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from decimal import Decimal

import support  # noqa: F401


BRIDGE_PATH = Path(__file__).resolve().parents[2] / "integrations" / "mt5_bridge" / "bridge.py"
SPEC = importlib.util.spec_from_file_location("mwasa_mt5_reference_bridge", BRIDGE_PATH)
assert SPEC is not None and SPEC.loader is not None
bridge = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bridge)


class FakeTerminal:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_CONTEST = 1
    ACCOUNT_TRADE_MODE_REAL = 2

    def __init__(self, trade_mode: int = 0) -> None:
        self.trade_mode = trade_mode
        self.initialized: dict[str, object] | None = None
        self.shutdown_count = 0

    def shutdown(self) -> bool:
        self.shutdown_count += 1
        return True

    def initialize(self, **kwargs: object) -> bool:
        self.initialized = kwargs
        return True

    def account_info(self):
        if self.initialized is None:
            return None
        return SimpleNamespace(
            login=int(self.initialized["login"]),
            server=str(self.initialized["server"]),
            trade_mode=self.trade_mode,
            balance=Decimal("100"),
            equity=Decimal("101"),
            currency="USD",
            margin=Decimal("1"),
            margin_free=Decimal("100"),
            trade_allowed=True,
            trade_expert=True,
        )

    def last_error(self):
        return (0, "ok")


class Mt5ReferenceBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.old_secret = bridge.SECRET
        bridge.SECRET = "test-bridge-secret-0123456789-abcdefghijkl"
        self.terminal = FakeTerminal()
        bridge.mt5 = self.terminal

    def tearDown(self) -> None:
        bridge.SECRET = self.old_secret

    def payload(self, environment: str = "demo") -> dict:
        return {
            "environment": environment,
            "credentials": {"login": "123456", "password": "private", "server": "Broker-Demo"},
        }

    def test_demo_request_reauthenticates_the_exact_selected_login(self):
        response = bridge.dispatch("account", self.payload())
        self.assertTrue(response["ok"], response)
        self.assertEqual(response["login"], 123456)
        self.assertEqual(response["account_login"], 123456)
        self.assertEqual(response["account_server"], "Broker-Demo")
        self.assertEqual(self.terminal.initialized["login"], 123456)
        self.assertEqual(self.terminal.initialized["server"], "Broker-Demo")

    def test_demo_live_environment_mismatch_is_refused(self):
        self.terminal.trade_mode = self.terminal.ACCOUNT_TRADE_MODE_REAL
        response = bridge.dispatch("account", self.payload("demo"))
        self.assertFalse(response["ok"])
        self.assertIn("does not match", response["error"])

    def test_live_account_is_refused_for_demo_login(self):
        response = bridge.dispatch("account", self.payload("live"))
        self.assertFalse(response["ok"])
        self.assertIn("does not match", response["error"])

    def test_malformed_or_missing_bridge_signature_never_matches(self):
        expected = bridge.expected_signature(b'{"ok":true}')
        self.assertTrue(bridge.signature_matches(expected, expected))
        self.assertFalse(bridge.signature_matches(expected, None))
        self.assertFalse(bridge.signature_matches(expected, "not-the-signature"))
        self.assertFalse(bridge.signature_matches(expected, "é"))

    def test_unknown_action_does_not_initialize_terminal(self):
        response = bridge.dispatch("not-an-action", self.payload())
        self.assertFalse(response["ok"])
        self.assertEqual(self.terminal.shutdown_count, 0)


if __name__ == "__main__":
    unittest.main()
