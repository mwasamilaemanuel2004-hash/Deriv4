"""Order builder tests.

Every case asserts the refusal code, because the code is what the API returns and
what the audit trail records. A builder that rejects for the wrong reason is as
useful as one that accepts.
"""

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.enums import ExecutionMode, MarketDivision, OrderSide, OrderType, TimeInForce
from app.execution.contracts import ExecutionContractError, InstrumentRules, OrderIntent
from app.execution.orders import OrderBuilder, OrderValidationError

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def rules(**changes: object) -> InstrumentRules:
    base = InstrumentRules(
        symbol="BTC-USD",
        tick_size=Decimal("0.01"),
        quantity_step=Decimal("0.00000001"),
        min_quantity=Decimal("0.00000001"),
        min_notional=Decimal("1"),
        max_quantity=Decimal("10"),
        contract_multiplier=Decimal("1"),
        order_types=frozenset(
            {
                OrderType.MARKET,
                OrderType.LIMIT,
                OrderType.STOP,
                OrderType.STOP_LIMIT,
                OrderType.BRACKET,
                OrderType.CLOSE_POSITION,
                OrderType.PARTIAL_CLOSE,
            }
        ),
        time_in_force=frozenset({TimeInForce.GTC, TimeInForce.DAY, TimeInForce.GTD}),
        supports_reduce_only=True,
        supports_bracket=True,
        source="test fixture",
    )
    return base if not changes else InstrumentRules(**{**base.__dict__, **changes})  # type: ignore[arg-type]


def intent(**changes: object) -> OrderIntent:
    base = OrderIntent(
        division=MarketDivision.CRYPTO,
        symbol="BTC-USD",
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=Decimal("0.01"),
        mode=ExecutionMode.PAPER,
        strategy_key="crypto.trend",
        agent_id="crypto-x100",
        risk_approval_ref="risk-1",
        idempotency_key="idem-1",
        reference_price=Decimal("64000.00"),
    )
    return base if not changes else OrderIntent(**{**base.__dict__, **changes})  # type: ignore[arg-type]


class BuilderTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.builder = OrderBuilder()

    def build(self, order_intent: OrderIntent, spec: InstrumentRules | None = None):
        return self.builder.build(order_intent, spec or rules(), provider="simulated", now=NOW)

    def assert_code(self, expected: str, order_intent: OrderIntent, spec: InstrumentRules | None = None):
        with self.assertRaises(OrderValidationError) as caught:
            self.build(order_intent, spec)
        self.assertEqual(caught.exception.code, expected, str(caught.exception))


class IdentityTests(BuilderTestCase):
    def test_a_draft_carries_the_whole_audit_chain(self) -> None:
        draft = self.build(intent())
        payload = draft.as_dict()
        for field in (
            "internal_id",
            "provider",
            "division",
            "symbol",
            "side",
            "order_type",
            "quantity",
            "time_in_force",
            "mode",
            "strategy_key",
            "agent_id",
            "risk_approval_ref",
            "idempotency_key",
            "notional",
            "created_at",
        ):
            self.assertIn(field, payload)
        self.assertTrue(str(payload["internal_id"]).startswith("ord-"))
        self.assertEqual(Decimal(str(payload["notional"])), Decimal("640"))

    def test_missing_attribution_is_refused(self) -> None:
        for field, code in (
            ("symbol", "symbol_missing"),
            ("strategy_key", "strategy_missing"),
            ("agent_id", "agent_missing"),
            ("risk_approval_ref", "risk_reference_missing"),
            ("idempotency_key", "idempotency_key_missing"),
        ):
            with self.subTest(field=field):
                self.assert_code(code, intent(**{field: "   "}))

    def test_idempotency_key_length_is_bounded(self) -> None:
        self.assert_code("idempotency_key_too_long", intent(idempotency_key="k" * 97))


class QuantityTests(BuilderTestCase):
    def test_non_positive_quantity(self) -> None:
        self.assert_code("quantity_not_positive", intent(quantity=Decimal("0")))

    def test_below_minimum(self) -> None:
        self.assert_code("quantity_below_minimum", intent(quantity=Decimal("0.000000001")))

    def test_above_maximum(self) -> None:
        self.assert_code("quantity_above_maximum", intent(quantity=Decimal("11")))

    def test_unaligned_quantity_is_refused_not_rounded(self) -> None:
        spec = rules(quantity_step=Decimal("0.001"))
        self.assert_code("quantity_not_aligned", intent(quantity=Decimal("0.0105")), spec)
        draft = self.build(intent(quantity=Decimal("0.011")), spec)
        self.assertEqual(draft.quantity, Decimal("0.011"))

    def test_notional_below_the_venue_minimum(self) -> None:
        spec = rules(min_notional=Decimal("1000"))
        self.assert_code("notional_below_minimum", intent(quantity=Decimal("0.01")), spec)

    def test_notional_uses_the_contract_multiplier(self) -> None:
        spec = rules(contract_multiplier=Decimal("10"))
        draft = self.build(intent(), spec)
        self.assertEqual(draft.notional, Decimal("0.01") * Decimal("64000.00") * Decimal("10"))


class PriceTests(BuilderTestCase):
    def test_limit_requires_a_price(self) -> None:
        self.assert_code("price_missing", intent(order_type=OrderType.LIMIT))

    def test_price_must_align_to_the_tick(self) -> None:
        self.assert_code(
            "price_not_aligned",
            intent(order_type=OrderType.LIMIT, price=Decimal("64000.005")),
        )

    def test_market_order_needs_a_reference_price_to_be_valued(self) -> None:
        self.assert_code("reference_price_missing", intent(reference_price=None))

    def test_negative_price_is_refused(self) -> None:
        self.assert_code("price_not_positive", intent(order_type=OrderType.LIMIT, price=Decimal("-1")))


class StopAndBracketTests(BuilderTestCase):
    def test_stop_entry_buy_must_sit_above_the_market(self) -> None:
        self.assert_code(
            "stop_wrong_side",
            intent(order_type=OrderType.STOP, stop_price=Decimal("63000.00")),
        )
        draft = self.build(intent(order_type=OrderType.STOP, stop_price=Decimal("65000.00")))
        self.assertEqual(draft.intent.stop_price, Decimal("65000.00"))

    def test_protective_sell_stop_must_sit_above_the_market(self) -> None:
        self.assert_code(
            "stop_wrong_side",
            intent(
                side=OrderSide.SELL,
                order_type=OrderType.MARKET,
                reduce_only=True,
                stop_price=Decimal("63000.00"),
            ),
        )
        draft = self.build(
            intent(
                side=OrderSide.SELL,
                order_type=OrderType.MARKET,
                reduce_only=True,
                stop_price=Decimal("65000.00"),
                reference_price=Decimal("64000.00"),
            )
        )
        self.assertTrue(draft.intent.reduce_only)

    def test_stop_limit_requires_both_prices(self) -> None:
        self.assert_code("stop_missing", intent(order_type=OrderType.STOP_LIMIT, price=Decimal("65000.00")))
        self.assert_code(
            "price_missing",
            intent(order_type=OrderType.STOP_LIMIT, stop_price=Decimal("65000.00")),
        )

    def test_take_profit_must_sit_beyond_the_entry(self) -> None:
        self.assert_code(
            "take_profit_wrong_side",
            intent(take_profit_price=Decimal("63000.00")),
        )

    def test_bracket_needs_both_legs(self) -> None:
        self.assert_code(
            "bracket_incomplete",
            intent(order_type=OrderType.BRACKET, stop_price=Decimal("63000.00")),
        )
        draft = self.build(
            intent(
                order_type=OrderType.BRACKET,
                stop_price=Decimal("63000.00"),
                take_profit_price=Decimal("66000.00"),
            )
        )
        self.assertEqual(draft.intent.order_type, OrderType.BRACKET)

    def test_bracket_is_refused_where_the_venue_does_not_offer_it(self) -> None:
        spec = rules(supports_bracket=False)
        self.assert_code(
            "bracket_unsupported",
            intent(
                order_type=OrderType.BRACKET,
                stop_price=Decimal("63000.00"),
                take_profit_price=Decimal("66000.00"),
            ),
            spec,
        )


class TypeAndTimeTests(BuilderTestCase):
    def test_unsupported_order_type_names_what_is_offered(self) -> None:
        spec = rules(order_types=frozenset({OrderType.MARKET}))
        self.assert_code(
            "order_type_unsupported", intent(order_type=OrderType.LIMIT, price=Decimal("64000.00")), spec
        )

    def test_reduce_only_is_refused_where_unsupported(self) -> None:
        spec = rules(supports_reduce_only=False)
        self.assert_code("reduce_only_unsupported", intent(reduce_only=True), spec)

    def test_gtd_needs_an_expiry_in_the_future(self) -> None:
        self.assert_code("expiry_missing", intent(time_in_force=TimeInForce.GTD))
        self.assert_code(
            "expiry_in_past",
            intent(time_in_force=TimeInForce.GTD, expires_at=NOW - timedelta(minutes=1)),
        )
        draft = self.build(intent(time_in_force=TimeInForce.GTD, expires_at=NOW + timedelta(hours=2)))
        self.assertEqual(draft.intent.time_in_force, TimeInForce.GTD)

    def test_unsupported_time_in_force(self) -> None:
        spec = rules(time_in_force=frozenset({TimeInForce.GTC}))
        self.assert_code("time_in_force_unsupported", intent(time_in_force=TimeInForce.FOK), spec)


class CloseTests(BuilderTestCase):
    def test_a_close_must_be_reduce_only(self) -> None:
        self.assert_code("close_requires_reduce_only", intent(order_type=OrderType.CLOSE_POSITION))
        self.assert_code("partial_close_requires_reduce_only", intent(order_type=OrderType.PARTIAL_CLOSE))

    def test_a_valid_close_is_accepted(self) -> None:
        draft = self.build(intent(order_type=OrderType.CLOSE_POSITION, side=OrderSide.SELL, reduce_only=True))
        self.assertEqual(draft.intent.order_type, OrderType.CLOSE_POSITION)


class RuleValidationTests(BuilderTestCase):
    def test_builder_refuses_an_invalid_rule_set(self) -> None:
        with self.assertRaises(ExecutionContractError):
            self.build(intent(), rules(tick_size=Decimal("0")))


if __name__ == "__main__":
    unittest.main()
