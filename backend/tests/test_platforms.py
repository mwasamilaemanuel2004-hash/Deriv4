"""Platform selection, crypto instrument identity and Weltrade's honest emptiness."""

import unittest
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.capabilities.contracts import OperationalState
from app.database import SessionLocal
from app.enums import MarketDivision
from app.platforms import crypto, selection, weltrade
from app.platforms.contracts import (
    InstrumentKind,
    InstrumentSpec,
    MarginMode,
    validate_spec,
)


def spot(**overrides: object) -> InstrumentSpec:
    defaults: dict[str, object] = {
        "symbol": "TEST/USDT",
        "display_name": "test",
        "venue": "test",
        "division": MarketDivision.CRYPTO,
        "kind": InstrumentKind.SPOT,
        "quote_currency": "USDT",
        "volume_semantics": "spot base volume",
    }
    defaults.update(overrides)
    return InstrumentSpec(**defaults)  # type: ignore[arg-type]


class InstrumentIdentityTests(unittest.TestCase):
    def test_spot_cannot_pay_funding(self) -> None:
        findings = validate_spec(spot(funding_interval_hours=8))
        self.assertTrue(any("funding" in finding for finding in findings))

    def test_spot_cannot_be_liquidated(self) -> None:
        findings = validate_spec(spot(maintenance_margin_rate=Decimal("0.005")))
        self.assertTrue(any("liquidation" in finding for finding in findings))

    def test_spot_cannot_have_a_margin_mode(self) -> None:
        findings = validate_spec(spot(margin_mode=MarginMode.CROSS))
        self.assertTrue(any("margin mode" in finding for finding in findings))

    def test_a_perpetual_needs_funding_and_no_expiry(self) -> None:
        findings = validate_spec(
            spot(
                kind=InstrumentKind.PERPETUAL,
                volume_semantics="contracts",
                margin_mode=MarginMode.CROSS,
                expiry="2027-01-01",
            )
        )
        self.assertTrue(any("funding interval" in finding for finding in findings))
        self.assertTrue(any("no expiry" in finding for finding in findings))

    def test_leverage_without_maintenance_margin_is_refused(self) -> None:
        findings = validate_spec(
            spot(
                kind=InstrumentKind.PERPETUAL,
                volume_semantics="contracts",
                funding_interval_hours=8,
                max_leverage=Decimal("20"),
            )
        )
        self.assertTrue(any("maintenance margin" in finding for finding in findings))

    def test_a_dated_future_needs_an_expiry(self) -> None:
        findings = validate_spec(spot(kind=InstrumentKind.DATED_FUTURE, volume_semantics="contracts"))
        self.assertTrue(any("expiry" in finding for finding in findings))

    def test_an_unasserted_option_is_a_class_not_a_contract(self) -> None:
        self.assertEqual(validate_spec(spot(kind=InstrumentKind.OPTION, expiry="per listing")), ())

    def test_an_asserted_option_needs_a_strike(self) -> None:
        findings = validate_spec(
            spot(
                kind=InstrumentKind.OPTION,
                expiry="2027-01-01",
                contract_size=Decimal("1"),
                source="exchange",
                option_type="call",
            )
        )
        self.assertTrue(any("strike" in finding for finding in findings))

    def test_a_cfd_must_name_its_underlying(self) -> None:
        findings = validate_spec(spot(kind=InstrumentKind.CFD, division=MarketDivision.INDICES))
        self.assertTrue(any("underlying" in finding for finding in findings))

    def test_the_quote_currency_must_be_known(self) -> None:
        findings = validate_spec(spot(quote_currency=""))
        self.assertTrue(any("quote currency" in finding for finding in findings))

    def test_an_unset_spec_is_not_asserted(self) -> None:
        self.assertFalse(spot().asserted)
        self.assertTrue(spot(contract_size=Decimal("1"), source="exchange").asserted)


class CryptoInventoryTests(unittest.TestCase):
    def test_every_instrument_passes_its_own_semantics(self) -> None:
        self.assertEqual(crypto.problems(), ())

    def test_spot_and_derivatives_are_separate_instruments(self) -> None:
        kinds = {spec.kind for spec in crypto.CRYPTO_INSTRUMENTS}
        self.assertIn(InstrumentKind.SPOT, kinds)
        self.assertIn(InstrumentKind.PERPETUAL, kinds)
        self.assertIn(InstrumentKind.DATED_FUTURE, kinds)
        self.assertIn(InstrumentKind.OPTION, kinds)

    def test_spot_instruments_carry_spot_volume_semantics(self) -> None:
        for spec in crypto.CRYPTO_INSTRUMENTS:
            if spec.kind is InstrumentKind.SPOT:
                self.assertEqual(spec.volume_semantics, "spot base volume", spec.symbol)
        self.assertTrue(crypto.spot_volume_is_not_futures_volume())

    def test_no_derivative_claims_a_dataset_this_deployment_holds(self) -> None:
        for spec in crypto.CRYPTO_INSTRUMENTS:
            if spec.kind is not InstrumentKind.SPOT:
                self.assertIs(spec.data_state, OperationalState.DATA_REQUIRED, spec.symbol)

    def test_spot_has_a_registered_source(self) -> None:
        for spec in crypto.CRYPTO_INSTRUMENTS:
            if spec.kind is InstrumentKind.SPOT:
                self.assertIs(spec.data_state, OperationalState.APPROVAL_REQUIRED, spec.symbol)

    def test_the_same_economic_instrument_on_two_venues_is_two_entries(self) -> None:
        perps = [
            spec
            for spec in crypto.CRYPTO_INSTRUMENTS
            if spec.kind is InstrumentKind.PERPETUAL and spec.underlying == "BTC"
        ]
        self.assertEqual(len({spec.venue for spec in perps}), 3)
        self.assertEqual(len({(spec.venue, spec.symbol) for spec in perps}), 3)

    def test_no_contract_value_is_invented(self) -> None:
        for spec in crypto.CRYPTO_INSTRUMENTS:
            self.assertFalse(spec.asserted, spec.symbol)
            self.assertIsNone(spec.contract_size, spec.symbol)
            self.assertIsNone(spec.taker_fee_bps, spec.symbol)

    def test_the_catalogue_counts_every_instrument(self) -> None:
        catalogue = crypto.catalogue()
        self.assertEqual(sum(catalogue.states.values()), len(crypto.CRYPTO_INSTRUMENTS))


class WeltradeTests(unittest.TestCase):
    def test_weltrade_asserts_no_symbol_or_specification(self) -> None:
        found = weltrade.discovery()
        self.assertEqual(found.symbols_known, 0)
        self.assertEqual(found.specs_asserted, 0)
        self.assertIs(found.state, OperationalState.CONFIGURATION_REQUIRED)

    def test_every_category_is_configuration_required(self) -> None:
        for category in weltrade.CATEGORIES:
            self.assertIs(category.state, OperationalState.CONFIGURATION_REQUIRED)
            self.assertEqual(category.specs_asserted, 0)
            self.assertEqual(category.symbols_known, 0)

    def test_indices_are_cfds_not_exchange_traded(self) -> None:
        indices = next(item for item in weltrade.CATEGORIES if item.category_id == "weltrade.indices")
        self.assertIs(indices.kind, InstrumentKind.CFD)
        self.assertTrue(indices.is_derivative_of_external_underlying)
        self.assertFalse(weltrade.is_exchange_traded("weltrade.indices"))

    def test_crypto_cfds_are_not_coins(self) -> None:
        cfds = next(item for item in weltrade.CATEGORIES if item.category_id == "weltrade.crypto_cfd")
        self.assertIs(cfds.kind, InstrumentKind.CFD)
        self.assertTrue(cfds.is_derivative_of_external_underlying)

    def test_syntx_is_not_deriv_synthetic_indices(self) -> None:
        syntx = next(item for item in weltrade.CATEGORIES if item.category_id == "weltrade.syntx")
        self.assertIs(syntx.kind, InstrumentKind.SYNTHETIC)
        self.assertFalse(syntx.is_derivative_of_external_underlying)
        self.assertTrue(any("NOT Deriv" in note for note in syntx.notes))
        self.assertFalse(weltrade.deriv_synthetic_strategy_reuse_allowed())

    def test_the_seven_documented_syntx_families_are_listed(self) -> None:
        self.assertEqual(len(weltrade.SYNTX_FAMILIES), 7)
        self.assertIn("FlipX", weltrade.SYNTX_FAMILIES)
        self.assertIn("TrendX", weltrade.SYNTX_FAMILIES)

    def test_both_metatrader_platforms_and_both_environments_are_offered(self) -> None:
        found = weltrade.discovery()
        self.assertEqual(found.trading_platforms, ("mt4", "mt5"))
        self.assertEqual([item.value for item in found.environments], ["demo", "real"])

    def test_the_account_types_are_the_documented_five(self) -> None:
        self.assertEqual(weltrade.ACCOUNT_TYPES, ("micro", "pro", "raw_spread", "cent", "syntx"))

    def test_an_unknown_category_raises(self) -> None:
        with self.assertRaises(KeyError):
            weltrade.is_exchange_traded("weltrade.nope")


class SelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def test_weltrade_is_selectable(self) -> None:
        record = selection.platform("weltrade")
        assert record is not None
        self.assertIs(record.state, OperationalState.CONFIGURATION_REQUIRED)
        self.assertEqual(record.instrument_count, 0)
        self.assertIsNone(record.integration_provider)
        self.assertIn("no Weltrade credentials", record.reason)

    def test_deriv_state_comes_from_the_integration_registry(self) -> None:
        record = selection.platform("deriv")
        assert record is not None
        self.assertIs(record.state, OperationalState.TESTED)
        self.assertIn("tested", record.reason)

    def test_an_unconfigured_exchange_is_unavailable_not_connected(self) -> None:
        for provider in ("binance", "okx", "bybit"):
            record = selection.platform(provider)
            assert record is not None
            self.assertIs(record.state, OperationalState.UNAVAILABLE, provider)
            self.assertIn("unavailable", record.reason)

    def test_every_platform_lists_environments(self) -> None:
        for record in selection.platforms():
            self.assertTrue(record.environments, record.platform_id)

    def test_an_unknown_platform_is_none(self) -> None:
        self.assertIsNone(selection.platform("nope"))

    def test_weltrade_instruments_are_a_category_list_not_a_symbol_list(self) -> None:
        payload = selection.instruments_for("weltrade")
        assert payload is not None
        self.assertEqual(payload["symbols_known"], 0)
        self.assertTrue(payload["categories"])
        for category in payload["categories"]:
            self.assertEqual(category["symbols_known"], 0)

    def test_crypto_instruments_can_be_listed_per_venue(self) -> None:
        payload = selection.instruments_for("binance")
        assert payload is not None
        self.assertTrue(payload["instruments"])
        for instrument in payload["instruments"]:
            self.assertEqual(instrument["venue"], "binance")

    def test_an_unknown_platform_has_no_instrument_inventory(self) -> None:
        self.assertIsNone(selection.instruments_for("nope"))

    def test_eligibility_never_permits_execution(self) -> None:
        with SessionLocal() as session:
            result = selection.eligibility(session, "binance", MarketDivision.CRYPTO, "BTC/USDT")
        self.assertFalse(result.execution_permitted)
        self.assertIs(result.data_state, OperationalState.DATA_VALIDATED)
        self.assertIn("hf_crypto_3ltrashpanda", result.data_sources)
        self.assertEqual(result.evaluated_backtests, 0)
        self.assertTrue(result.eligible_agents)

    def test_eligibility_without_a_dataset_is_data_required(self) -> None:
        with SessionLocal() as session:
            result = selection.eligibility(session, "weltrade", MarketDivision.METALS, "XAUUSD")
        self.assertIs(result.data_state, OperationalState.DATA_REQUIRED)
        self.assertIn("no decision-grade", result.reason)


if __name__ == "__main__":
    unittest.main()
