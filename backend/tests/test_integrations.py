import asyncio
import unittest
from unittest.mock import patch

from app.config import settings
from app.enums import CapabilityState, ConnectionState
from app.integrations.contracts import ProbeNotSupported
from app.integrations.deriv_adapter import DerivAdapter
from app.integrations.registry import IntegrationRegistry, build_registry
from app.integrations.ultron import ALLOWED_JOB_KINDS, UltronMcpAdapter

UNREACHABLE = "ws://127.0.0.1:1/websockets/v3"


class IntegrationRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = IntegrationRegistry(build_registry())

    def test_required_providers_are_registered(self) -> None:
        expected = {
            "deriv",
            "binance",
            "okx",
            "bybit",
            "coinbase",
            "exness_mt5",
            "oanda",
            "fxcm",
            "interactive_brokers",
            "dse",
            "ultron_mcp",
        }

        self.assertTrue(expected.issubset(set(self.registry.providers())))

    def test_unimplemented_providers_report_unavailable(self) -> None:
        from app.integrations.public_market import VENUES

        implemented = {"deriv", "ultron_mcp", "coinbase"} | set(VENUES)
        for descriptor in self.registry.describe():
            if descriptor["provider"] in implemented:
                continue
            self.assertEqual(descriptor["capabilities"]["connection"], CapabilityState.UNAVAILABLE.value)
            self.assertFalse(descriptor["probe_supported"])

    def test_every_venue_adapter_refuses_to_claim_an_order_path(self) -> None:
        from app.integrations.public_market import VENUES

        for provider in VENUES:
            with self.subTest(provider=provider):
                descriptor = self.registry.get(provider).descriptor()  # type: ignore[union-attr]
                self.assertEqual(
                    descriptor.capabilities["order_execution"], CapabilityState.UNAVAILABLE
                )
                self.assertEqual(
                    descriptor.capabilities["private_account"], CapabilityState.UNAVAILABLE
                )
                self.assertEqual(descriptor.credential_requirements, ())

    def test_a_blocked_venue_is_marked_unreachable(self) -> None:
        for provider in ("binance", "bybit", "lbank"):
            with self.subTest(provider=provider):
                descriptor = self.registry.get(provider).descriptor()  # type: ignore[union-attr]
                self.assertIs(descriptor.reachable, False)
                self.assertEqual(
                    descriptor.capabilities["connection"], CapabilityState.UNVERIFIED
                )

    def test_coinbase_declares_public_data_only(self) -> None:
        descriptor = self.registry.get("coinbase").descriptor()  # type: ignore[union-attr]

        self.assertTrue(descriptor.probe_supported)
        self.assertEqual(descriptor.capabilities["rest_candles"], CapabilityState.IMPLEMENTED)
        self.assertEqual(descriptor.capabilities["order_execution"], CapabilityState.UNAVAILABLE)
        self.assertEqual(descriptor.credential_requirements, ())

    def test_unimplemented_adapter_health_is_unavailable(self) -> None:
        health = asyncio.run(self.registry.health("binance"))

        self.assertIs(health.state, ConnectionState.UNAVAILABLE)
        self.assertFalse(health.permissions)

    def test_deriv_declares_implemented_capabilities(self) -> None:
        descriptor = self.registry.get("deriv").descriptor()  # type: ignore[union-attr]

        self.assertTrue(descriptor.probe_supported)
        self.assertEqual(descriptor.capabilities["market_discovery"], CapabilityState.IMPLEMENTED)
        self.assertEqual(descriptor.divisions[0].value, "deriv")

    def test_ultron_is_contract_only(self) -> None:
        descriptor = self.registry.get("ultron_mcp").descriptor()  # type: ignore[union-attr]

        self.assertFalse(descriptor.probe_supported)
        self.assertIn("system_health_check", ALLOWED_JOB_KINDS)

    def test_ultron_health_is_never_connected(self) -> None:
        health = asyncio.run(UltronMcpAdapter().health())

        self.assertIn(health.state, {ConnectionState.UNAVAILABLE, ConnectionState.UNVERIFIED})
        self.assertFalse(health.detail["probe_allowed"])

    def test_ultron_probe_is_refused(self) -> None:
        with self.assertRaises(ProbeNotSupported):
            asyncio.run(UltronMcpAdapter().probe())

    def test_unknown_provider_raises(self) -> None:
        with self.assertRaises(KeyError):
            asyncio.run(self.registry.health("does-not-exist"))


class DerivAdapterTests(unittest.TestCase):
    def test_unreachable_endpoint_reports_disconnected(self) -> None:
        with patch.object(settings, "deriv_ws_url", UNREACHABLE):
            health = asyncio.run(DerivAdapter().health())

        self.assertIs(health.state, ConnectionState.DISCONNECTED)
        self.assertIsNotNone(health.last_error)
        self.assertEqual(health.permissions, ())
        self.assertFalse(health.authenticated)


if __name__ == "__main__":
    unittest.main()
