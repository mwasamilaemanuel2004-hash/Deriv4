import unittest
from datetime import date
from decimal import Decimal

from app.enums import MarketDivision
from app.integrations.provider_facts import (
    PROVIDER_FACTS,
    FactError,
    FactStatus,
    FeeEntry,
    InstrumentSpec,
    ProviderFacts,
    ProviderStatus,
    Source,
    SourceKind,
    by_provider,
    for_division,
    summary,
    validate,
)


def source(url: str = "https://example.com/spec") -> Source:
    return Source(url=url, kind=SourceKind.OFFICIAL_DOCS, checked_at=date(2026, 12, 15))


class RegistryIntegrityTests(unittest.TestCase):
    def test_the_shipped_registry_is_valid(self) -> None:
        validate(PROVIDER_FACTS)

    def test_every_provider_carries_a_source(self) -> None:
        for entry in PROVIDER_FACTS:
            self.assertTrue(entry.sources(), f"{entry.provider} has no source")

    def test_provider_ids_are_unique_per_division(self) -> None:
        keys = [(entry.provider, entry.division) for entry in PROVIDER_FACTS]
        self.assertEqual(len(keys), len(set(keys)))

    def test_every_numeric_field_is_decimal(self) -> None:
        # A float anywhere here would silently reintroduce binary rounding.
        for entry in PROVIDER_FACTS:
            for spec in entry.instruments:
                for value in (
                    spec.tick_size,
                    spec.min_quantity,
                    spec.quantity_step,
                    spec.contract_multiplier,
                ):
                    self.assertTrue(value is None or isinstance(value, Decimal), spec.symbol)
            for fee in entry.fees:
                for value in (fee.maker, fee.taker, fee.fixed):
                    self.assertTrue(value is None or isinstance(value, Decimal), fee.instrument_class)

    def test_verified_values_match_the_published_specification(self) -> None:
        # Sources: api.exchange.coinbase.com/products/BTC-USD,
        # api.okx.com/api/v5/public/instruments, api.kraken.com/0/public/AssetPairs.
        coinbase = by_provider("coinbase").instruments[0]
        self.assertEqual(coinbase.tick_size, Decimal("0.01"))
        self.assertEqual(coinbase.quantity_step, Decimal("0.00000001"))
        okx = by_provider("okx").instruments[0]
        self.assertEqual(okx.tick_size, Decimal("0.1"))
        self.assertEqual(okx.min_quantity, Decimal("0.00001"))
        kraken = by_provider("kraken").instruments[0]
        self.assertEqual(kraken.min_quantity, Decimal("0.00006"))
        self.assertEqual(kraken.tick_size, Decimal("0.1"))

    def test_published_fees_are_fractions_not_percentages(self) -> None:
        kraken = by_provider("kraken")
        instant = next(fee for fee in kraken.fees if fee.instrument_class == "instant_buy_sell")
        self.assertEqual(instant.taker, Decimal("0.01"))
        perps = next(fee for fee in kraken.fees if fee.instrument_class == "perpetual_futures")
        self.assertEqual(perps.maker, Decimal("0.0025"))
        self.assertEqual(perps.taker, Decimal("0.0025"))

    def test_restricted_providers_are_not_reported_as_available(self) -> None:
        for provider in ("binance", "bybit"):
            entry = by_provider(provider)
            self.assertIs(entry.access_status, ProviderStatus.RESTRICTED)
            self.assertEqual(entry.instruments, (), f"{provider} must not carry unverified specs")
            self.assertEqual(entry.fees, (), f"{provider} must not carry unverified fees")
            self.assertTrue(entry.access_note, f"{provider} must explain the refusal")

    def test_binance_restriction_is_not_extrapolated_to_tanzania(self) -> None:
        note = by_provider("binance").access_note
        self.assertIn("US egress", note)
        self.assertIn("not tested", note)

    def test_deriv_is_disconnected_not_verified(self) -> None:
        entry = by_provider("deriv")
        self.assertIs(entry.access_status, ProviderStatus.DISCONNECTED)
        self.assertEqual(entry.instruments, ())

    def test_division_mapping(self) -> None:
        crypto = {entry.provider for entry in for_division(MarketDivision.CRYPTO)}
        self.assertEqual(crypto, {"coinbase", "okx", "kraken", "binance", "bybit"})
        self.assertEqual({entry.provider for entry in for_division(MarketDivision.DERIV)}, {"deriv"})

    def test_summary_matches_the_records(self) -> None:
        result = summary()
        specs = sum(len(entry.instruments) for entry in PROVIDER_FACTS)
        fees = sum(len(entry.fees) for entry in PROVIDER_FACTS)
        self.assertEqual(result["providers"], len(PROVIDER_FACTS))
        self.assertEqual(result["verified_contract_specs"], specs)
        self.assertEqual(result["verified_fees"], fees)
        statuses = result["access_status"]
        self.assertIsInstance(statuses, dict)


class ValidationRejectsBadRecordsTests(unittest.TestCase):
    def _entry(self, **overrides: object) -> ProviderFacts:
        base = {
            "provider": "example",
            "display_name": "Example",
            "division": MarketDivision.CRYPTO,
        }
        base.update(overrides)
        return ProviderFacts(**base)  # type: ignore[arg-type]

    def test_duplicate_provider_and_division_is_rejected(self) -> None:
        entry = self._entry()
        with self.assertRaises(FactError):
            validate((entry, entry))

    def test_verified_spec_without_a_value_is_rejected(self) -> None:
        entry = self._entry(
            instruments=(
                InstrumentSpec(symbol="BTC-USD", status=FactStatus.VERIFIED_CONTRACT_SPEC, source=source()),
            )
        )
        with self.assertRaises(FactError):
            validate((entry,))

    def test_fee_expressed_as_a_percentage_is_rejected(self) -> None:
        entry = self._entry(
            fees=(
                FeeEntry(
                    instrument_class="spot",
                    status=FactStatus.VERIFIED_FEE,
                    source=source(),
                    taker=Decimal("1.5"),  # a percentage written as 1.5, not the fraction 0.015
                ),
            )
        )
        with self.assertRaises(FactError):
            validate((entry,))

    def test_verified_fee_without_a_value_is_rejected(self) -> None:
        entry = self._entry(
            fees=(FeeEntry(instrument_class="spot", status=FactStatus.VERIFIED_FEE, source=source()),)
        )
        with self.assertRaises(FactError):
            validate((entry,))

    def test_verified_access_without_a_source_is_rejected(self) -> None:
        entry = self._entry(access_status=ProviderStatus.VERIFIED)
        with self.assertRaises(FactError):
            validate((entry,))

    def test_uppercase_provider_id_is_rejected(self) -> None:
        entry = self._entry(provider="Example")
        with self.assertRaises(FactError):
            validate((entry,))

    def test_source_must_be_a_url(self) -> None:
        with self.assertRaises(ValueError):
            Source(url="example.com", kind=SourceKind.OFFICIAL_DOCS, checked_at=date(2026, 12, 15))
