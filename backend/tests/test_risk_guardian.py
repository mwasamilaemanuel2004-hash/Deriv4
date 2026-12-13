import unittest
from decimal import Decimal

from app.enums import RiskScope, RiskVerdict
from app.orchestration.risk_guardian import (
    RiskConfigurationError,
    RiskContext,
    RiskGuardian,
    RiskLimits,
)


def context(**overrides: object) -> RiskContext:
    values: dict[str, object] = {
        "equity": Decimal("1000"),
        "proposed_size": Decimal("10"),
        "daily_pnl": Decimal("0"),
        "drawdown_pct": Decimal("0"),
        "gross_exposure": Decimal("0"),
        "correlated_exposure": Decimal("0"),
        "consecutive_losses": 0,
        "open_positions": 0,
        "market_open": True,
        "kill_switch": False,
        "bot_paused": False,
        "strategy_approved": True,
    }
    values.update(overrides)
    return RiskContext(**values)  # type: ignore[arg-type]


class RiskGuardianTests(unittest.TestCase):
    def setUp(self) -> None:
        self.guardian = RiskGuardian(
            RiskLimits(
                max_drawdown_pct=Decimal("10"),
                daily_loss_limit=Decimal("50"),
                max_consecutive_losses=3,
                max_exposure_pct=Decimal("20"),
                max_position_size_pct=Decimal("5"),
                max_correlated_exposure_pct=Decimal("30"),
            )
        )

    def test_clean_context_is_allowed(self) -> None:
        decision = self.guardian.evaluate(context())

        self.assertIs(decision.verdict, RiskVerdict.ALLOW)
        self.assertFalse(decision.veto)
        self.assertEqual(decision.approved_size, Decimal("10"))

    def test_position_size_above_cap_is_reduced(self) -> None:
        decision = self.guardian.evaluate(context(proposed_size=Decimal("80")))

        self.assertIs(decision.verdict, RiskVerdict.REDUCE)
        self.assertEqual(decision.approved_size, Decimal("50.00"))
        self.assertIn("position_size_cap", {breach.code for breach in decision.breaches})

    def test_daily_loss_limit_blocks(self) -> None:
        decision = self.guardian.evaluate(context(daily_pnl=Decimal("-50")))

        self.assertIs(decision.verdict, RiskVerdict.BLOCK)
        self.assertTrue(decision.veto)
        self.assertEqual(decision.approved_size, Decimal("0"))

    def test_drawdown_limit_blocks(self) -> None:
        decision = self.guardian.evaluate(context(drawdown_pct=Decimal("12")))

        self.assertIs(decision.verdict, RiskVerdict.BLOCK)
        self.assertIn("max_drawdown", {breach.code for breach in decision.breaches})

    def test_consecutive_losses_block(self) -> None:
        decision = self.guardian.evaluate(context(consecutive_losses=3))

        self.assertIs(decision.verdict, RiskVerdict.BLOCK)
        self.assertIn("consecutive_losses", {breach.code for breach in decision.breaches})

    def test_exhausted_exposure_blocks(self) -> None:
        decision = self.guardian.evaluate(context(gross_exposure=Decimal("200"), proposed_size=Decimal("1")))

        self.assertIs(decision.verdict, RiskVerdict.BLOCK)
        self.assertIn("max_exposure", {breach.code for breach in decision.breaches})

    def test_correlated_exposure_blocks(self) -> None:
        decision = self.guardian.evaluate(context(correlated_exposure=Decimal("300")))

        self.assertIs(decision.verdict, RiskVerdict.BLOCK)
        self.assertIn("correlated_exposure", {breach.code for breach in decision.breaches})

    def test_kill_switch_is_emergency_stop(self) -> None:
        decision = self.guardian.evaluate(context(kill_switch=True))

        self.assertIs(decision.verdict, RiskVerdict.EMERGENCY_STOP)
        self.assertTrue(decision.veto)
        self.assertEqual(decision.approved_size, Decimal("0"))

    def test_closed_market_blocks(self) -> None:
        decision = self.guardian.evaluate(context(market_open=False))

        self.assertIs(decision.verdict, RiskVerdict.BLOCK)
        self.assertEqual(decision.breaches[0].scope, RiskScope.MARKET)

    def test_paused_bot_blocks(self) -> None:
        decision = self.guardian.evaluate(context(bot_paused=True))

        self.assertIs(decision.verdict, RiskVerdict.BLOCK)
        self.assertEqual(decision.breaches[0].scope, RiskScope.BOT)

    def test_non_positive_equity_blocks(self) -> None:
        decision = self.guardian.evaluate(context(equity=Decimal("0")))

        self.assertIs(decision.verdict, RiskVerdict.BLOCK)
        self.assertIn("non_positive_equity", {breach.code for breach in decision.breaches})

    def test_invalid_limits_are_rejected(self) -> None:
        with self.assertRaises(RiskConfigurationError):
            RiskGuardian(RiskLimits(max_drawdown_pct=Decimal("0")))
        with self.assertRaises(RiskConfigurationError):
            RiskGuardian(RiskLimits(daily_loss_limit=Decimal("-1")))


if __name__ == "__main__":
    unittest.main()
