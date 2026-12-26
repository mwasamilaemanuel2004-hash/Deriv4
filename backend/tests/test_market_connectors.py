"""Connector coverage tests.

The rule under test is the one that matters when a venue goes down: a division is
live-ready only with two independent venues that can each submit an order. Everything
else — one venue, two connectors to one venue, a data-only connector — must report not
ready, with a reason that says why.
"""

import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.enums import CapabilityState, MarketDivision
from app.execution.contracts import ExecutionCapability
from app.markets import connectors


def submitter(connector_id: str, venue: str, division=MarketDivision.CRYPTO) -> connectors.ConnectorSpec:
    return connectors.ConnectorSpec(
        connector_id=connector_id,
        venue=venue,
        division=division,
        capabilities=frozenset({ExecutionCapability.VERIFIED_ORDER_SUBMISSION}),
        state=CapabilityState.VERIFIED,
    )


def data_only(connector_id: str, venue: str, division=MarketDivision.CRYPTO) -> connectors.ConnectorSpec:
    return connectors.ConnectorSpec(
        connector_id=connector_id,
        venue=venue,
        division=division,
        capabilities=frozenset({ExecutionCapability.VERIFIED_PUBLIC_DATA}),
        state=CapabilityState.IMPLEMENTED,
    )


class EmptyDivisionTests(unittest.TestCase):
    def test_no_connector_is_not_ready(self) -> None:
        registry = connectors.ConnectorRegistry()
        coverage = registry.coverage(MarketDivision.FOREX)
        self.assertFalse(coverage.live_ready)
        self.assertEqual(coverage.connector_count, 0)
        self.assertIn("no connector", coverage.reason)


class SinglePathTests(unittest.TestCase):
    def test_one_verified_venue_is_not_ready(self) -> None:
        registry = connectors.ConnectorRegistry((submitter("binance-spot", "binance"),))
        coverage = registry.coverage(MarketDivision.CRYPTO)
        self.assertFalse(coverage.live_ready)
        self.assertEqual(coverage.verified_venues, ("binance",))
        self.assertIn("second independent venue", coverage.reason)

    def test_a_single_path_is_a_single_point_of_failure(self) -> None:
        registry = connectors.ConnectorRegistry((submitter("binance-spot", "binance"),))
        self.assertEqual(
            [coverage.division for coverage in registry.single_points_of_failure()],
            [MarketDivision.CRYPTO],
        )


class RedundancyTests(unittest.TestCase):
    def test_two_distinct_venues_are_ready(self) -> None:
        registry = connectors.ConnectorRegistry(
            (submitter("binance-spot", "binance"), submitter("okx-spot", "okx"))
        )
        coverage = registry.coverage(MarketDivision.CRYPTO)
        self.assertTrue(coverage.live_ready)
        self.assertEqual(coverage.verified_venues, ("binance", "okx"))
        self.assertEqual(registry.live_ready_divisions(), (MarketDivision.CRYPTO,))

    def test_two_connectors_to_one_venue_do_not_count_as_two(self) -> None:
        registry = connectors.ConnectorRegistry(
            (submitter("binance-spot", "binance"), submitter("binance-futures", "binance"))
        )
        coverage = registry.coverage(MarketDivision.CRYPTO)
        self.assertFalse(coverage.live_ready)
        self.assertEqual(len(coverage.connectors), 2)
        self.assertEqual(coverage.verified_venues, ("binance",))

    def test_a_data_only_connector_does_not_count(self) -> None:
        registry = connectors.ConnectorRegistry(
            (submitter("binance-spot", "binance"), data_only("okx-data", "okx"))
        )
        coverage = registry.coverage(MarketDivision.CRYPTO)
        self.assertFalse(coverage.live_ready)
        self.assertEqual(coverage.verified_venues, ("binance",))
        self.assertIn("second independent venue", coverage.reason)

    def test_readiness_is_per_division(self) -> None:
        registry = connectors.ConnectorRegistry(
            (
                submitter("binance-spot", "binance", MarketDivision.CRYPTO),
                submitter("okx-spot", "okx", MarketDivision.CRYPTO),
                submitter("oanda-live", "oanda", MarketDivision.FOREX),
            )
        )
        self.assertTrue(registry.coverage(MarketDivision.CRYPTO).live_ready)
        self.assertFalse(registry.coverage(MarketDivision.FOREX).live_ready)


class RegistrationTests(unittest.TestCase):
    def test_a_duplicate_id_is_refused(self) -> None:
        registry = connectors.ConnectorRegistry((submitter("a", "binance"),))
        with self.assertRaises(connectors.ConnectorError):
            registry.register(submitter("a", "okx"))

    def test_a_connector_needs_a_venue(self) -> None:
        with self.assertRaises(connectors.ConnectorError):
            connectors.ConnectorSpec(connector_id="x", venue="", division=MarketDivision.CRYPTO)


class DefaultRegistryTests(unittest.TestCase):
    def test_no_division_is_live_ready_in_this_repository(self) -> None:
        registry = connectors.default_connector_registry()
        self.assertEqual(registry.live_ready_divisions(), ())
        self.assertTrue(all(not coverage.live_ready for coverage in registry.coverages()))

    def test_deriv_reports_data_but_not_order_submission(self) -> None:
        coverage = connectors.default_connector_registry().coverage(MarketDivision.DERIV)
        self.assertEqual(coverage.connector_count, 1)
        self.assertFalse(coverage.connectors[0].can_submit_orders)

    def test_every_division_is_reported(self) -> None:
        coverages = connectors.default_connector_registry().coverages()
        self.assertEqual(len(coverages), len(MarketDivision))

    def test_the_report_serialises(self) -> None:
        payload = connectors.default_connector_registry().coverage(MarketDivision.CRYPTO).as_dict()
        self.assertIs(payload["live_ready"], False)
        self.assertIsInstance(payload["connectors"], list)
        self.assertEqual(payload["connectors"][0]["division"], "crypto")


if __name__ == "__main__":
    unittest.main()
