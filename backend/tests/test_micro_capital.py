"""Micro-capital arithmetic: the floor, the drag, and the honest "not yet"."""

from __future__ import annotations

import unittest
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.execution.micro import (
    DEFAULT_LADDER,
    MicroCapitalError,
    MicroRules,
    capital_ladder,
    capital_required,
    first_tradeable_capital,
    plan_micro_trade,
)

#: A plausible spot rule set. The numbers are inputs, not claims about a venue: the
#: ``source`` field is what keeps them honest, and a caller reading a real venue's
#: exchange information should replace them.
SPOT = MicroRules(
    venue="example_spot",
    symbol="BTC/USDT",
    min_notional=Decimal("5"),
    min_quantity=Decimal("0.00001"),
    quantity_step=Decimal("0.00001"),
    fee_bps=Decimal("10"),
    spread_bps=Decimal("2"),
    slippage_bps=Decimal("3"),
    source="example fixture: 5 USDT minimum, 0.1% fee per side, 2 bps spread",
)

PRICE = Decimal("50000")


class RuleTests(unittest.TestCase):
    def test_round_trip_cost_adds_both_sides_and_the_spread(self) -> None:
        self.assertEqual(SPOT.round_trip_cost_bps, Decimal("28"))

    def test_a_rule_set_must_name_its_source(self) -> None:
        with self.assertRaises(MicroCapitalError):
            MicroRules(
                venue="x",
                symbol="y",
                min_notional=Decimal("1"),
                min_quantity=Decimal("1"),
                quantity_step=Decimal("1"),
                fee_bps=Decimal("1"),
                spread_bps=Decimal("1"),
                slippage_bps=Decimal("1"),
                source="",
            )

    def test_a_negative_fee_is_refused(self) -> None:
        with self.assertRaises(MicroCapitalError):
            MicroRules(
                venue="x",
                symbol="y",
                min_notional=Decimal("1"),
                min_quantity=Decimal("1"),
                quantity_step=Decimal("1"),
                fee_bps=Decimal("-1"),
                spread_bps=Decimal("1"),
                slippage_bps=Decimal("1"),
                source="s",
            )


class FloorTests(unittest.TestCase):
    def test_one_dollar_cannot_clear_a_five_dollar_minimum(self) -> None:
        plan = plan_micro_trade(capital=Decimal("1"), price=PRICE, rules=SPOT)
        self.assertFalse(plan.executable)
        self.assertLess(plan.notional, SPOT.min_notional)
        self.assertIn("below the venue minimum", plan.reason)

    def test_the_required_capital_covers_the_floor_and_the_costs(self) -> None:
        required = capital_required(SPOT, PRICE)
        # 5 USDT floor / (1 - 0.0028) = 5.014, rounded up so the floor is actually met
        self.assertEqual(required, Decimal("5.02"))
        plan = plan_micro_trade(capital=required, price=PRICE, rules=SPOT)
        self.assertTrue(plan.executable, plan.reason)

    def test_just_below_the_required_capital_is_not_executable(self) -> None:
        plan = plan_micro_trade(capital=Decimal("5.00"), price=PRICE, rules=SPOT)
        self.assertFalse(plan.executable)
        self.assertIn("minimum", plan.reason)

    def test_a_quantity_floor_can_bind_before_the_notional_floor(self) -> None:
        rules = MicroRules(
            venue="lots",
            symbol="XAU/USD",
            min_notional=Decimal("0"),
            min_quantity=Decimal("0.01"),
            quantity_step=Decimal("0.01"),
            fee_bps=Decimal("0"),
            spread_bps=Decimal("0"),
            slippage_bps=Decimal("0"),
            source="fixture",
        )
        # 0.01 lots at 2000 = 20 units of notional
        plan = plan_micro_trade(capital=Decimal("19"), price=Decimal("2000"), rules=rules)
        self.assertFalse(plan.executable)
        self.assertIn("quantity", plan.reason)

    def test_the_first_tradeable_capital_is_the_first_ladder_rung_that_fits(self) -> None:
        self.assertEqual(first_tradeable_capital(rules=SPOT, price=PRICE), Decimal("10"))
        tiny = MicroRules(
            venue="tiny",
            symbol="DOGE/USDT",
            min_notional=Decimal("1"),
            min_quantity=Decimal("1"),
            quantity_step=Decimal("1"),
            fee_bps=Decimal("0"),
            spread_bps=Decimal("0"),
            slippage_bps=Decimal("0"),
            source="fixture",
        )
        self.assertEqual(first_tradeable_capital(rules=tiny, price=Decimal("0.1")), Decimal("1"))


class SizingTests(unittest.TestCase):
    def test_quantity_is_aligned_down_to_the_step(self) -> None:
        plan = plan_micro_trade(capital=Decimal("100"), price=Decimal("3"), rules=SPOT)
        self.assertIsNotNone(plan.quantity)
        remainder = plan.quantity % SPOT.quantity_step
        self.assertEqual(remainder, Decimal("0"))

    def test_the_notional_never_exceeds_the_capital(self) -> None:
        for capital in DEFAULT_LADDER:
            plan = plan_micro_trade(capital=capital, price=Decimal("17.3"), rules=SPOT)
            if plan.notional is not None:
                self.assertLessEqual(plan.notional, capital)

    def test_cost_fraction_of_the_account_never_exceeds_the_round_trip_cost(self) -> None:
        # It approaches the round-trip cost from below as quantity-step waste shrinks;
        # it can never exceed it, because the notional never exceeds the capital.
        for capital in DEFAULT_LADDER:
            plan = plan_micro_trade(capital=capital, price=PRICE, rules=SPOT)
            if plan.cost_fraction_of_capital is not None:
                self.assertLessEqual(plan.cost_fraction_of_capital, SPOT.round_trip_cost_fraction)

    def test_the_breakeven_move_is_the_round_trip_cost(self) -> None:
        plan = plan_micro_trade(capital=Decimal("100"), price=PRICE, rules=SPOT)
        self.assertEqual(plan.breakeven_move_pct, Decimal("0.28"))


class RiskArithmeticTests(unittest.TestCase):
    def test_a_one_percent_stop_needs_far_more_losses_than_a_ten_percent_stop(self) -> None:
        tight = plan_micro_trade(capital=Decimal("100"), price=PRICE, rules=SPOT, stop_pct=Decimal("1"))
        wide = plan_micro_trade(capital=Decimal("100"), price=PRICE, rules=SPOT, stop_pct=Decimal("10"))
        self.assertGreater(tight.losses_to_halve_with_stop, wide.losses_to_halve_with_stop)

    def test_an_adverse_move_to_halve_is_fifty_percent_less_the_costs(self) -> None:
        plan = plan_micro_trade(capital=Decimal("100"), price=PRICE, rules=SPOT)
        self.assertEqual(plan.adverse_move_to_halve_pct, Decimal("49.72"))

    def test_a_stop_outside_the_range_is_refused(self) -> None:
        with self.assertRaises(MicroCapitalError):
            plan_micro_trade(capital=Decimal("100"), price=PRICE, rules=SPOT, stop_pct=Decimal("0"))


class LadderTests(unittest.TestCase):
    def test_the_ladder_is_sorted_and_complete(self) -> None:
        plans = capital_ladder(rules=SPOT, price=PRICE)
        self.assertEqual(len(plans), len(DEFAULT_LADDER))
        capitals = [plan.capital for plan in plans]
        self.assertEqual(capitals, sorted(capitals))

    def test_executability_is_monotonic_in_capital(self) -> None:
        plans = capital_ladder(rules=SPOT, price=PRICE)
        flags = [plan.executable for plan in plans]
        first_true = flags.index(True) if True in flags else len(flags)
        self.assertTrue(all(flags[first_true:]), "a larger account must not lose the ability")

    def test_every_plan_serialises(self) -> None:
        for plan in capital_ladder(rules=SPOT, price=PRICE):
            payload = plan.as_dict()
            self.assertIn("executable", payload)
            self.assertIn("capital_required", payload)


if __name__ == "__main__":
    unittest.main()
