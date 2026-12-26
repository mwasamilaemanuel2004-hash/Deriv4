"""Capital classification and micro-capital eligibility.

Boundaries are tested at every edge the directive names, because an off-by-one here silently
changes a user's risk budget. Eligibility is tested for the decisions that matter: trade, wait,
not feasible, blocked.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.capital.classes import (
    BANDS,
    LEVELS,
    CapitalClass,
    CapitalError,
    FxRate,
    classify,
    convert,
)
from app.capital.eligibility import (
    Proposal,
    ProposalError,
    Verdict,
    assess,
)
from app.execution.micro import MicroRules

NOW = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)


def rules(
    *,
    min_notional: str = "1",
    min_quantity: str = "1",
    quantity_step: str = "1",
    fee_bps: str = "5",
    spread_bps: str = "2",
    slippage_bps: str = "1",
) -> MicroRules:
    return MicroRules(
        venue="deriv",
        symbol="R_100",
        min_notional=Decimal(min_notional),
        min_quantity=Decimal(min_quantity),
        quantity_step=Decimal(quantity_step),
        fee_bps=Decimal(fee_bps),
        spread_bps=Decimal(spread_bps),
        slippage_bps=Decimal(slippage_bps),
        source="test",
    )


def proposal(
    equity: str = "1000", *, price: str = "100", stop: str = "0.01", edge: str = "60", open_positions: int = 0
) -> Proposal:
    return Proposal(
        equity=Decimal(equity),
        price=Decimal(price),
        stop_pct=Decimal(stop),
        expected_edge_bps=Decimal(edge),
        rules=rules(),
        open_positions=open_positions,
    )


class ClassificationTests(unittest.TestCase):
    def test_every_named_boundary_lands_in_exactly_one_class(self) -> None:
        expected = {
            "1": ("class_a", "A1"),
            "20": ("class_a", "A1"),
            "21": ("class_a", "A2"),
            "30": ("class_a", "A2"),
            "31": ("class_a", "A3"),
            "50": ("class_a", "A3"),
            "51": ("class_b", "B1"),
            "89": ("class_b", "B1"),
            "90": ("class_b", "B2"),
            "120": ("class_b", "B2"),
            "121": ("class_c", None),
            "500": ("class_c", None),
            "501": ("class_d", None),
            "1000": ("class_d", None),
            "1001": ("class_e", None),
            "10000": ("class_e", None),
            "10001": ("class_f", None),
            "50000": ("class_f", None),
            "50001": ("class_g", None),
            "250000": ("class_g", None),
            "250001": ("class_h", None),
            "1000000": ("class_h", None),
            "1000001": ("class_i", None),
        }
        for amount, (letter, level) in expected.items():
            position = classify(Decimal(amount))
            with self.subTest(amount=amount):
                self.assertEqual(position.band.letter.value, letter)
                self.assertEqual(position.level, level)

    def test_no_amount_belongs_to_two_bands(self) -> None:
        for amount in [Decimal(index) for index in range(1, 1_200)] + [
            Decimal("1234.56"),
            Decimal("50000.01"),
            Decimal("999999.99"),
            Decimal("2000000"),
        ]:
            matches = [band for band in BANDS if band.contains(amount)]
            self.assertEqual(len(matches), 1, f"{amount} matched {len(matches)} bands")

    def test_bands_are_contiguous(self) -> None:
        for previous, current in zip(BANDS, BANDS[1:], strict=False):
            self.assertEqual(current.lower, previous.upper)

    def test_capital_below_one_and_zero_are_refused(self) -> None:
        for amount in (Decimal("0"), Decimal("-5"), Decimal("0.99")):
            with self.subTest(amount=amount), self.assertRaises(CapitalError):
                classify(amount)

    def test_a_float_is_refused(self) -> None:
        with self.assertRaises(CapitalError):
            classify(1000.0)  # type: ignore[arg-type]

    def test_risk_per_trade_does_not_grow_with_capital(self) -> None:
        risk = [band.risk_per_trade_pct for band in BANDS]
        self.assertLessEqual(max(risk), Decimal("1.0"))
        self.assertEqual(risk[0], Decimal("0.5"))

    def test_concurrency_grows_with_capital(self) -> None:
        counts = [band.max_concurrent_positions for band in BANDS]
        self.assertEqual(counts, sorted(counts))

    def test_micro_capital_is_single_position(self) -> None:
        self.assertEqual(classify(Decimal("5")).band.max_concurrent_positions, 1)

    def test_levels_cover_their_class_without_overlap(self) -> None:
        band_a = next(band for band in BANDS if band.letter is CapitalClass.A)
        levels = LEVELS[CapitalClass.A]
        self.assertEqual(levels[0].lower, band_a.lower)
        self.assertEqual(levels[-1].upper, band_a.upper)
        for previous, current in zip(levels, levels[1:], strict=False):
            self.assertEqual(current.lower, previous.upper)

    def test_risk_budget_is_a_fraction_of_equity(self) -> None:
        self.assertEqual(classify(Decimal("1000")).risk_budget, Decimal("10.00"))
        self.assertEqual(classify(Decimal("50")).risk_budget, Decimal("0.250"))


class FxTests(unittest.TestCase):
    def test_a_fresh_rate_converts(self) -> None:
        rate = FxRate("USD", "TZS", Decimal("2600"), NOW)
        self.assertEqual(convert(Decimal("2"), rate, now=NOW + timedelta(seconds=30)), Decimal("5200"))

    def test_a_stale_rate_is_refused(self) -> None:
        rate = FxRate("USD", "TZS", Decimal("2600"), NOW)
        with self.assertRaises(CapitalError):
            convert(Decimal("2"), rate, now=NOW + timedelta(seconds=301))

    def test_a_naive_timestamp_is_refused(self) -> None:
        with self.assertRaises(CapitalError):
            FxRate("USD", "TZS", Decimal("2600"), datetime(2026, 4, 1))

    def test_the_same_currency_pair_is_refused(self) -> None:
        with self.assertRaises(CapitalError):
            FxRate("USD", "USD", Decimal("1"), NOW)

    def test_a_non_positive_rate_is_refused(self) -> None:
        with self.assertRaises(CapitalError):
            FxRate("USD", "TZS", Decimal("0"), NOW)


class EligibilityTests(unittest.TestCase):
    def test_a_viable_trade_is_sized_by_the_risk_budget_not_by_capital(self) -> None:
        result = assess(proposal())
        self.assertEqual(result.verdict, Verdict.TRADE, result.reasons)
        self.assertTrue(result.actionable)
        # Class D risk budget is 10, but the capital constraint binds first: spendable
        # capital after the round trip only covers 9 units at 100.
        self.assertEqual(result.quantity, Decimal("9"))
        self.assertEqual(result.notional, Decimal("900"))
        self.assertLessEqual(result.risk_amount or Decimal(0), result.risk_budget)

    def test_an_edge_that_does_not_clear_costs_waits(self) -> None:
        result = assess(proposal(edge="10"))
        self.assertEqual(result.verdict, Verdict.WAIT)
        self.assertIn("EDGE_BELOW_COST", result.reasons[0])
        self.assertFalse(result.actionable)

    def test_an_account_below_the_venue_floor_is_not_feasible(self) -> None:
        result = assess(
            Proposal(
                equity=Decimal("1"),
                price=Decimal("100000"),
                stop_pct=Decimal("0.01"),
                expected_edge_bps=Decimal("60"),
                rules=rules(min_notional="1000", min_quantity="1"),
            )
        )
        self.assertEqual(result.verdict, Verdict.NOT_FEASIBLE)
        self.assertIn("VENUE_FLOOR", result.reasons[0])

    def test_a_risk_budget_too_small_for_one_lot_is_not_feasible(self) -> None:
        result = assess(
            Proposal(
                equity=Decimal("1000"),
                price=Decimal("100"),
                stop_pct=Decimal("0.2"),
                expected_edge_bps=Decimal("60"),
                rules=rules(min_quantity="0.6", quantity_step="0.1"),
            )
        )
        self.assertEqual(result.verdict, Verdict.NOT_FEASIBLE)
        self.assertIn("RISK_SIZING_BELOW_LOT", result.reasons[0])

    def test_the_position_cap_blocks_a_second_micro_position(self) -> None:
        result = assess(proposal(equity="25", price="10", stop="0.01", open_positions=1))
        self.assertEqual(result.verdict, Verdict.BLOCKED)
        self.assertIn("POSITION_CAP", result.reasons[0])

    def test_a_micro_account_can_trade_one_small_position(self) -> None:
        result = assess(
            Proposal(
                equity=Decimal("25"),
                price=Decimal("10"),
                stop_pct=Decimal("0.01"),
                expected_edge_bps=Decimal("100"),
                rules=rules(min_notional="1", min_quantity="1"),
            )
        )
        self.assertEqual(result.verdict, Verdict.TRADE, result.reasons)
        self.assertEqual(result.position.band.letter.value, "class_a")
        self.assertLessEqual(result.notional or Decimal(0), Decimal("25"))

    def test_quantity_never_exceeds_what_capital_can_pay_for(self) -> None:
        result = assess(proposal(equity="60", price="10", stop="0.01", edge="200"))
        plan_quantity = result.plan.quantity
        self.assertIsNotNone(plan_quantity)
        self.assertLessEqual(result.quantity or Decimal(0), plan_quantity or Decimal(0))

    def test_a_malformed_proposal_is_refused(self) -> None:
        for bad in (
            {"price": Decimal("0")},
            {"stop_pct": Decimal("0")},
            {"stop_pct": Decimal("1")},
            {"expected_edge_bps": Decimal("-1")},
            {"open_positions": -1},
        ):
            arguments: dict[str, object] = {
                "equity": Decimal("1000"),
                "price": Decimal("100"),
                "stop_pct": Decimal("0.01"),
                "expected_edge_bps": Decimal("10"),
                "rules": rules(),
                "open_positions": 0,
            }
            arguments.update(bad)
            with self.subTest(bad=bad), self.assertRaises(ProposalError):
                Proposal(**arguments)  # type: ignore[arg-type]

    def test_a_trade_verdict_never_carries_reasons(self) -> None:
        for equity in ("5", "30", "60", "200", "1000", "20000"):
            result = assess(proposal(equity=equity, price="10", stop="0.01", edge="500"))
            if result.verdict is Verdict.TRADE:
                self.assertEqual(result.reasons, ())

    def test_every_verdict_states_why(self) -> None:
        for result in (
            assess(proposal()),
            assess(proposal(edge="1")),
            assess(proposal(open_positions=9)),
        ):
            if result.verdict is not Verdict.TRADE:
                self.assertTrue(result.reasons, result.verdict)


if __name__ == "__main__":
    unittest.main()
