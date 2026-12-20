"""Temperament tests.

Two things are being proved. First, that the model behaves: a calm record changes
nothing, a loss streak shrinks and then stops new entries, a winning streak forbids
raising risk. Second, and more important, that the invariant holds — no input produces
a multiplier above 1, so emotion can never enlarge a position — and that the gateway
actually consults it rather than merely defining it.
"""

import random
import unittest
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.enums import OrderState, OrderType
from app.intelligence import temperament
from app.orchestration.risk_guardian import RiskContext

from test_execution_gateway import EQUITY, GatewayTestCase, context, intent


class CalmTests(unittest.TestCase):
    def test_a_clean_record_returns_exactly_one(self) -> None:
        state = temperament.assess(equity=EQUITY)
        self.assertEqual(state.size_multiplier, Decimal("1"))
        self.assertEqual(state.caution, Decimal("0"))
        self.assertEqual(state.prohibitions, ())
        self.assertTrue(state.permits_new_entry())
        self.assertTrue(state.permits_size_increase())

    def test_the_module_offers_a_calm_state(self) -> None:
        self.assertEqual(temperament.calm().size_multiplier, Decimal("1"))


class DrawdownTests(unittest.TestCase):
    def test_a_mild_drawdown_cuts_a_quarter(self) -> None:
        state = temperament.assess(drawdown_pct=Decimal("3"))
        self.assertEqual(state.size_multiplier, Decimal("0.75"))

    def test_a_severe_drawdown_halves(self) -> None:
        self.assertEqual(temperament.assess(drawdown_pct=Decimal("6")).size_multiplier, Decimal("0.5"))

    def test_a_deep_drawdown_cuts_to_a_quarter(self) -> None:
        self.assertEqual(temperament.assess(drawdown_pct=Decimal("12")).size_multiplier, Decimal("0.25"))

    def test_caution_rises_with_the_drawdown(self) -> None:
        levels = [temperament.assess(drawdown_pct=Decimal(p)).caution for p in ("0", "3", "6", "12")]
        self.assertEqual(levels, sorted(levels))
        self.assertEqual(len(set(levels)), len(levels))


class LossStreakTests(unittest.TestCase):
    def test_one_loss_reduces_slightly(self) -> None:
        state = temperament.assess(consecutive_losses=1)
        self.assertEqual(state.size_multiplier, Decimal("0.9"))
        self.assertTrue(state.permits_new_entry())

    def test_two_losses_halve_and_still_permit_entries(self) -> None:
        state = temperament.assess(consecutive_losses=2)
        self.assertEqual(state.size_multiplier, Decimal("0.5"))
        self.assertTrue(state.permits_new_entry())

    def test_three_losses_stop_new_entries(self) -> None:
        state = temperament.assess(consecutive_losses=3)
        self.assertFalse(state.permits_new_entry())
        self.assertIn("no_new_entry", state.prohibitions)
        self.assertTrue(any("consecutive losses" in reason for reason in state.reasons))


class EuphoriaTests(unittest.TestCase):
    def test_a_winning_streak_never_raises_size(self) -> None:
        state = temperament.assess(win_streak=6)
        self.assertEqual(state.size_multiplier, Decimal("1"))
        self.assertFalse(state.permits_size_increase())
        self.assertIn("no_size_increase", state.prohibitions)
        self.assertTrue(state.permits_new_entry())

    def test_a_winning_streak_cannot_offset_a_drawdown(self) -> None:
        state = temperament.assess(win_streak=8, drawdown_pct=Decimal("7"))
        self.assertEqual(state.size_multiplier, Decimal("0.5"))


class DailyLossAndVolatilityTests(unittest.TestCase):
    def test_a_daily_loss_at_the_threshold_halves(self) -> None:
        state = temperament.assess(equity=EQUITY, daily_pnl=Decimal("-250"))
        self.assertEqual(state.size_multiplier, Decimal("0.5"))

    def test_a_small_daily_loss_does_not_move_size(self) -> None:
        self.assertEqual(
            temperament.assess(equity=EQUITY, daily_pnl=Decimal("-10")).size_multiplier, Decimal("1")
        )

    def test_high_volatility_cuts_a_quarter(self) -> None:
        state = temperament.assess(volatility_ratio=Decimal("2"))
        self.assertEqual(state.size_multiplier, Decimal("0.75"))


class InvariantTests(unittest.TestCase):
    def test_no_input_produces_a_multiplier_above_one(self) -> None:
        rng = random.Random(20261220)
        for _ in range(3000):
            state = temperament.assess(
                drawdown_pct=Decimal(str(round(rng.uniform(0, 60), 2))),
                consecutive_losses=rng.randint(0, 9),
                daily_pnl=Decimal(str(round(rng.uniform(-2000, 2000), 2))),
                equity=EQUITY,
                win_streak=rng.randint(0, 12),
                volatility_ratio=Decimal(str(round(rng.uniform(0.2, 4), 2))),
            )
            self.assertGreater(state.size_multiplier, Decimal("0"))
            self.assertLessEqual(state.size_multiplier, Decimal("1"))
            self.assertLessEqual(state.applied_to(Decimal("1000")), Decimal("1000"))

    def test_a_multiplier_above_one_is_rejected_at_construction(self) -> None:
        with self.assertRaises(temperament.TemperamentError):
            temperament.TemperamentState(
                caution=Decimal("0"), size_multiplier=Decimal("1.5"), prohibitions=(), reasons=()
            )

    def test_worse_outcomes_never_loosen_the_limit(self) -> None:
        previous = Decimal("1")
        for losses in range(0, 6):
            multiplier = temperament.assess(consecutive_losses=losses).size_multiplier
            self.assertLessEqual(multiplier, previous)
            previous = multiplier

    def test_a_negative_drawdown_is_a_programming_error(self) -> None:
        with self.assertRaises(temperament.TemperamentError):
            temperament.assess(drawdown_pct=Decimal("-1"))


class GatewayConsultsTemperamentTests(GatewayTestCase):
    """The layer is wired in, not merely defined."""

    def test_a_loss_streak_blocks_a_new_entry_with_a_code(self) -> None:
        outcome = self.submit(risk=context(consecutive_losses=3))
        self.assertEqual(outcome.state, OrderState.REJECTED)
        self.assertTrue(outcome.order.rejection_reason.startswith("temperament_block"))
        self.assertIn("consecutive losses", outcome.order.rejection_reason)

    def test_an_exit_is_never_blocked_by_temperament(self) -> None:
        # A close must always be possible: blocking exits would trap the position.
        self.submit()
        outcome = self.submit(
            order_intent=intent(
                account_id=self.account_id,
                order_type=OrderType.CLOSE_POSITION,
                quantity=Decimal("0.01"),
                idempotency_key="close-1",
            ),
            risk=context(consecutive_losses=5, drawdown_pct=Decimal("20")),
        )
        self.assertFalse(outcome.order.rejection_reason.startswith("temperament_block"))

    def test_the_sizing_record_carries_the_temperament(self) -> None:
        outcome = self.submit(risk=context(drawdown_pct=Decimal("6")))
        self.assertTrue(outcome.accepted)
        notes = outcome.order.sizing_detail["notes"]
        self.assertTrue(any("temperament x0.5" in note for note in notes))


class RiskContextCarriesTheStreakTests(unittest.TestCase):
    def test_the_context_accepts_a_win_streak(self) -> None:
        self.assertEqual(RiskContext(equity=EQUITY, win_streak=4).win_streak, 4)

    def test_the_streak_defaults_to_zero(self) -> None:
        self.assertEqual(RiskContext(equity=EQUITY).win_streak, 0)


if __name__ == "__main__":
    unittest.main()
