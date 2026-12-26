"""Costs come first: these tests pin what every later backtest is allowed to assume."""

from __future__ import annotations

import unittest

import support  # noqa: F401  (must be imported before app modules)

from app.quant.costs import (
    CostError,
    CostLedger,
    FeeSchedule,
    SlippageModel,
    break_even_move_bps,
    cost_of,
    net_pnl,
    round_trip,
)

FEES = FeeSchedule(maker_bps=2.0, taker_bps=10.0, minimum_quote=0.5)
SLIP = SlippageModel(half_spread_bps=3.0, impact_coefficient_bps=20.0, fixed_bps=1.0)


class FeeTests(unittest.TestCase):
    def test_a_taker_pays_the_taker_rate(self) -> None:
        self.assertAlmostEqual(FEES.fee(100_000, liquidity="taker"), 100.0)

    def test_a_maker_pays_the_maker_rate(self) -> None:
        self.assertAlmostEqual(FEES.fee(100_000, liquidity="maker"), 20.0)

    def test_the_minimum_is_charged_on_a_small_ticket(self) -> None:
        self.assertAlmostEqual(FEES.fee(100.0, liquidity="taker"), 0.5)

    def test_a_negative_rate_is_refused(self) -> None:
        with self.assertRaises(CostError):
            FeeSchedule(maker_bps=-1.0, taker_bps=10.0)

    def test_an_unknown_liquidity_is_refused(self) -> None:
        with self.assertRaises(CostError):
            FEES.fee(1_000, liquidity="rebate")


class SlippageTests(unittest.TestCase):
    def test_without_impact_the_cost_is_the_half_spread_plus_the_fixed_part(self) -> None:
        model = SlippageModel(half_spread_bps=3.0)
        self.assertAlmostEqual(model.slippage_bps(), 3.0)

    def test_impact_grows_with_the_square_root_of_participation(self) -> None:
        self.assertAlmostEqual(SLIP.slippage_bps(participation=0.25), 3.0 + 20.0 * 0.5 + 1.0)
        self.assertAlmostEqual(SLIP.slippage_bps(participation=1.0), 3.0 + 20.0 + 1.0)
        self.assertLess(
            SLIP.slippage_bps(participation=0.01) - SLIP.slippage_bps(participation=0.0),
            SLIP.slippage_bps(participation=0.25) - SLIP.slippage_bps(participation=0.01),
            "the first hundredth of volume must cost less than the next quarter",
        )

    def test_a_maker_order_crosses_no_spread(self) -> None:
        self.assertAlmostEqual(SLIP.slippage_bps(participation=0.9, liquidity="maker"), 1.0)

    def test_participation_above_one_is_refused(self) -> None:
        with self.assertRaises(CostError):
            SLIP.slippage_bps(participation=1.2)

    def test_a_negative_half_spread_is_refused(self) -> None:
        with self.assertRaises(CostError):
            SlippageModel(half_spread_bps=-0.1)


class AccountingTests(unittest.TestCase):
    def test_one_side_is_fee_plus_slippage(self) -> None:
        cost = cost_of(notional=10_000, fees=FEES, slippage=SLIP, participation=0.01)
        self.assertAlmostEqual(cost.fee, 10.0)
        self.assertAlmostEqual(cost.slippage, 10_000 * (3.0 + 20.0 * 0.1 + 1.0) / 10_000.0)
        self.assertAlmostEqual(cost.total, cost.fee + cost.slippage)

    def test_a_zero_notional_is_refused(self) -> None:
        with self.assertRaises(CostError):
            cost_of(notional=0, fees=FEES, slippage=SLIP)

    def test_round_trip_charges_both_legs(self) -> None:
        entry, exit_leg = round_trip(notional=10_000, fees=FEES, slippage=SLIP)
        self.assertAlmostEqual(entry.total, exit_leg.total)
        self.assertAlmostEqual(net_pnl(50.0, (entry, exit_leg)), 50.0 - 2 * entry.total)

    def test_break_even_is_the_cost_in_bps(self) -> None:
        entry, exit_leg = round_trip(notional=10_000, fees=FEES, slippage=SLIP)
        break_even = break_even_move_bps(costs=(entry, exit_leg), notional=10_000)
        self.assertAlmostEqual(net_pnl(break_even / 10_000 * 10_000, (entry, exit_leg)), 0.0)

    def test_a_gross_profit_smaller_than_costs_is_a_loss(self) -> None:
        entry, exit_leg = round_trip(notional=10_000, fees=FEES, slippage=SLIP)
        self.assertLess(net_pnl(1.0, (entry, exit_leg)), 0.0)

    def test_the_ledger_reports_cost_per_turnover(self) -> None:
        ledger = CostLedger()
        ledger.add(cost_of(notional=10_000, fees=FEES, slippage=SLIP))
        ledger.add(cost_of(notional=10_000, fees=FEES, slippage=SLIP, liquidity="maker"))
        summary = ledger.as_dict()
        self.assertEqual(summary["trades"], 2)
        self.assertAlmostEqual(summary["notional"], 20_000.0)
        self.assertGreater(summary["mean_bps"], 0.0)
        self.assertAlmostEqual(summary["cost_bps_of_turnover"], ledger.total / 20_000.0 * 10_000.0, places=4)

    def test_an_empty_ledger_reports_zero_without_dividing_by_zero(self) -> None:
        self.assertEqual(CostLedger().as_dict()["cost_bps_of_turnover"], 0.0)


if __name__ == "__main__":
    unittest.main()
