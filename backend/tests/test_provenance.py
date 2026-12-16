"""Provenance: the contract, the freshness policy, the refusals, the store."""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401 - must precede app imports

from app.database import SessionLocal
from app.provenance import capabilities, freshness, quality, readiness
from app.provenance.contracts import (
    DataCategory,
    FreshnessStatus,
    Observation,
    QualityStatus,
    SourceType,
    VerificationStatus,
)
from app.provenance.store import record

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def observation(**overrides: object) -> Observation:
    base: dict[str, object] = {
        "source_id": "test",
        "provider": "deriv",
        "source_type": SourceType.BROKER,
        "data_category": DataCategory.MACRO,
        "value": Decimal("3.4"),
        "unit": "percent",
        "event_time": NOW - timedelta(minutes=5),
        "retrieved_at": NOW,
        "instrument": "US_CPI_YOY",
    }
    base.update(overrides)
    return Observation(**base)  # type: ignore[arg-type]


class ContractTests(unittest.TestCase):
    def test_a_source_is_mandatory(self) -> None:
        with self.assertRaises(ValueError):
            observation(source_id="   ")

    def test_a_missing_value_stays_missing(self) -> None:
        row = observation(value=None)
        self.assertTrue(row.is_missing)
        self.assertIsNone(row.as_dict()["value"])

    def test_every_requested_field_is_published(self) -> None:
        payload = observation().as_dict()
        for field in (
            "data_id",
            "source_id",
            "provider",
            "source_type",
            "instrument",
            "market",
            "data_category",
            "value",
            "unit",
            "currency",
            "event_time",
            "published_at",
            "retrieved_at",
            "provider_timestamp",
            "freshness_status",
            "quality_status",
            "verification_status",
            "transformation_version",
            "dataset_version",
            "raw_reference",
            "error_reason",
        ):
            self.assertIn(field, payload)


class FreshnessTests(unittest.TestCase):
    def test_a_quote_older_than_thirty_seconds_is_stale(self) -> None:
        row = observation(
            data_category=DataCategory.QUOTE,
            unit="price",
            value=Decimal("100"),
            instrument="R_100",
            event_time=NOW - timedelta(seconds=5),
        )
        stale = observation(
            data_category=DataCategory.QUOTE,
            unit="price",
            value=Decimal("100"),
            instrument="R_100",
            provider_timestamp=NOW - timedelta(minutes=2),
        )
        self.assertIs(freshness.evaluate(row, now=NOW)[0], FreshnessStatus.FRESH)
        self.assertIs(freshness.evaluate(stale, now=NOW)[0], FreshnessStatus.STALE)

    def test_a_macro_print_survives_the_day(self) -> None:
        row = observation(provider_timestamp=NOW - timedelta(hours=20))
        self.assertIs(freshness.evaluate(row, now=NOW)[0], FreshnessStatus.DELAYED)

    def test_a_disconnected_provider_is_named(self) -> None:
        status, age, issues = freshness.evaluate(observation(), now=NOW, disconnected=True)
        self.assertIs(status, FreshnessStatus.DISCONNECTED)
        self.assertIsNone(age)
        self.assertIn("not connected", issues[0])

    def test_a_future_dated_observation_is_not_fresh(self) -> None:
        row = observation(provider_timestamp=NOW + timedelta(hours=1))
        self.assertIs(freshness.evaluate(row, now=NOW)[0], FreshnessStatus.UNDATED)


class QualityTests(unittest.TestCase):
    def test_a_clean_observation_is_verified(self) -> None:
        self.assertIs(quality.validate(observation(), now=NOW).quality_status, QualityStatus.VERIFIED)

    def test_a_missing_value_is_missing_not_zero(self) -> None:
        result = quality.validate(observation(value=None), now=NOW)
        self.assertIs(result.quality_status, QualityStatus.MISSING)
        self.assertIn("value_missing", result.issues)

    def test_a_wrong_unit_is_invalid(self) -> None:
        result = quality.validate(observation(unit="furlongs"), now=NOW)
        self.assertIn("unit_not_allowed:furlongs", result.issues)

    def test_earnings_need_a_currency(self) -> None:
        row = observation(data_category=DataCategory.EARNINGS, unit="currency", value=Decimal("1.2"))
        self.assertIn("currency_required", quality.validate(row, now=NOW).issues)

    def test_a_non_positive_price_is_invalid(self) -> None:
        row = observation(data_category=DataCategory.QUOTE, unit="price", value=Decimal("0"))
        self.assertIn("price_not_positive", quality.validate(row, now=NOW).issues)

    def test_an_out_of_order_observation_is_flagged(self) -> None:
        previous = observation(event_time=NOW - timedelta(minutes=1))
        row = observation(event_time=NOW - timedelta(minutes=30))
        self.assertIn("out_of_order", quality.validate(row, now=NOW, previous=previous).issues)

    def test_a_jump_is_flagged_and_not_corrected(self) -> None:
        previous = observation(
            data_category=DataCategory.QUOTE, unit="price", value=Decimal("100"), instrument="R_100"
        )
        row = observation(
            data_category=DataCategory.QUOTE,
            unit="price",
            value=Decimal("300"),
            instrument="R_100",
            event_time=NOW - timedelta(minutes=1),
        )
        result = quality.validate(row, now=NOW, previous=previous)
        self.assertIn("unexpected_price_jump", result.issues)
        self.assertEqual(result.detail["relative_jump"], 2.0)

    def test_a_revision_needs_a_reference(self) -> None:
        result = quality.validate(observation(revision=2), now=NOW)
        self.assertIn("revision_without_a_reference", result.issues)

    def test_stale_data_cannot_pass_as_fresh(self) -> None:
        result = quality.validate(observation(), now=NOW, freshness=FreshnessStatus.STALE)
        self.assertIn("stale", result.issues)
        self.assertIs(result.quality_status, QualityStatus.INVALID)


class CapabilityTests(unittest.TestCase):
    def test_every_category_has_an_answer(self) -> None:
        rows = capabilities.matrix()
        self.assertEqual({row.category for row in rows}, set(DataCategory))
        self.assertEqual(len(rows), 14)

    def test_quotes_and_history_have_adapters(self) -> None:
        self.assertIs(capabilities.for_category(DataCategory.QUOTE).state, capabilities.CategoryState.ACTIVE)
        self.assertIs(capabilities.for_category(DataCategory.OHLCV).state, capabilities.CategoryState.ACTIVE)

    def test_macro_options_and_order_flow_are_data_required(self) -> None:
        for category in (
            DataCategory.MACRO,
            DataCategory.OPTIONS_CHAIN,
            DataCategory.OPTIONS_GREEKS,
            DataCategory.ORDER_BOOK,
            DataCategory.TRADE_PRINTS,
            DataCategory.EARNINGS,
        ):
            row = capabilities.for_category(category)
            self.assertIs(row.state, capabilities.CategoryState.DATA_REQUIRED, category)
            self.assertTrue(row.note)
            self.assertFalse(capabilities.can_serve(category))


class ReadinessTests(unittest.TestCase):
    def test_the_three_modules_refuse_to_produce_numbers(self) -> None:
        for module in readiness.all_modules():
            self.assertIs(module.status, VerificationStatus.DATA_REQUIRED, module.module)
            self.assertTrue(module.missing, module.module)
            self.assertIn("DATA_REQUIRED", str(module.as_dict()["status"]).upper())

    def test_macro_names_the_missing_inputs(self) -> None:
        macro = readiness.macro()
        joined = " ".join(macro.missing)
        self.assertIn("consensus", macro.note)
        self.assertIn("calendar", joined)

    def test_order_flow_says_candles_are_not_enough(self) -> None:
        self.assertIn("candles cannot be disaggregated", readiness.order_flow().note)


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_a_clean_observation_is_stored_and_verified(self) -> None:
        with SessionLocal() as session:
            result = record(session, observation(), now=NOW)
        self.assertTrue(result.stored)
        self.assertFalse(result.duplicate)
        self.assertIs(result.validation.quality_status, QualityStatus.VERIFIED)

    def test_a_missing_value_is_stored_as_null(self) -> None:
        with SessionLocal() as session:
            result = record(session, observation(value=None), now=NOW)
        self.assertTrue(result.stored)
        self.assertIs(result.observation.value, None)
        self.assertIs(result.validation.quality_status, QualityStatus.MISSING)

    def test_the_same_data_id_is_not_stored_twice(self) -> None:
        row = observation()
        with SessionLocal() as session:
            self.assertTrue(record(session, row, now=NOW).stored)
            again = record(session, row, now=NOW)
        self.assertFalse(again.stored)
        self.assertTrue(again.duplicate)
        self.assertIn("duplicate_data_id", again.validation.issues)

    def test_an_invalid_observation_is_stored_with_its_issues(self) -> None:
        bad = observation(
            data_category=DataCategory.QUOTE, unit="price", value=Decimal("-5"), instrument="R_100"
        )
        with SessionLocal() as session:
            result = record(session, bad, now=NOW)
        self.assertTrue(result.stored)
        self.assertIs(result.validation.quality_status, QualityStatus.INVALID)
        self.assertIn("price_not_positive", result.validation.issues)

    def test_a_jump_against_stored_history_is_caught(self) -> None:
        first = observation(
            data_category=DataCategory.QUOTE, unit="price", value=Decimal("100"), instrument="R_100"
        )
        second = observation(
            data_category=DataCategory.QUOTE,
            unit="price",
            value=Decimal("400"),
            instrument="R_100",
            event_time=NOW - timedelta(minutes=1),
        )
        with SessionLocal() as session:
            record(session, first, now=NOW)
            result = record(session, second, now=NOW)
        self.assertIn("unexpected_price_jump", result.validation.issues)


if __name__ == "__main__":
    unittest.main()
