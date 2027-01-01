import unittest
from unittest.mock import patch
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)
from app.enums import DecisionCommand, MarketDivision, RiskVerdict
from app.markets.contracts import DataQuality, MarketIntelligence, StrategyIntent
from app.orchestration.mother_brain import (
    BrainContext,
    BrainDecision,
    ExecutionPolicy,
    MotherBrain,
    RiskOverrideError,
)
from app.orchestration.risk_guardian import RiskContext, RiskDecision, RiskGuardian, RiskLimits


def usable_data() -> DataQuality:
    return DataQuality.fresh(freshness_seconds=0.5)


def intelligence(regime: str = "trending", confidence: str = "0.8") -> MarketIntelligence:
    return MarketIntelligence(
        symbol="R_100",
        division=MarketDivision.DERIV,
        regime=regime,
        confidence=Decimal(confidence),
    )


def intent(direction: str = "long", size: str = "1", confidence: str = "0.8") -> StrategyIntent:
    return StrategyIntent(
        strategy_key="test-strategy",
        division=MarketDivision.DERIV,
        symbol="R_100",
        direction=direction,
        size=Decimal(size),
        rationale="test",
        confidence=Decimal(confidence),
    )


def context(**overrides: object) -> BrainContext:
    values: dict[str, object] = {
        "symbol": "R_100",
        "division": MarketDivision.DERIV,
        "data": usable_data(),
        "intelligence": intelligence(),
        "intent": intent(),
        "risk": RiskContext(equity=Decimal("1000"), proposed_size=Decimal("1")),
        "policy": ExecutionPolicy(gateway_enabled=True, live_allowed=False, environment="demo"),
        "operator_command": None,
    }
    values.update(overrides)
    return BrainContext(**values)  # type: ignore[arg-type]


class MotherBrainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.brain = MotherBrain(
            guardian=RiskGuardian(
                RiskLimits(
                    max_drawdown_pct=Decimal("10"),
                    daily_loss_limit=Decimal("50"),
                    max_consecutive_losses=3,
                    max_exposure_pct=Decimal("20"),
                    max_position_size_pct=Decimal("5"),
                )
            )
        )

    def test_mother_brain_reuses_the_authoritative_risk_approval_without_a_second_evaluation(self) -> None:
        approved = RiskDecision(
            verdict=RiskVerdict.ALLOW,
            approved_size=Decimal("1"),
            reasons=("account-bound risk gate approved",),
        )
        with patch.object(self.brain.guardian, "evaluate", side_effect=AssertionError("second risk evaluation")):
            decision = self.brain.decide(
                context(authoritative_risk=approved, risk=None, risk_decision_id=42)
            )
        self.assertIs(decision.risk, approved)
        self.assertEqual(decision.risk_decision_id, 42)
        self.assertEqual(decision.as_dict()["risk_decision_id"], 42)
        self.assertIs(decision.command, DecisionCommand.TRADE)
        self.assertTrue(decision.execution_permitted)

    def test_mother_brain_cannot_override_an_injected_authoritative_risk_veto(self) -> None:
        veto = RiskDecision(
            verdict=RiskVerdict.BLOCK,
            approved_size=Decimal("0"),
            reasons=("account-bound risk gate veto",),
        )
        with patch.object(self.brain.guardian, "evaluate", side_effect=AssertionError("second risk evaluation")):
            decision = self.brain.decide(context(authoritative_risk=veto, risk=None))
        self.assertIs(decision.risk, veto)
        self.assertIs(decision.command, DecisionCommand.BLOCK)
        self.assertFalse(decision.execution_permitted)

    def test_mother_brain_refuses_to_decide_without_any_risk_authority(self) -> None:
        with self.assertRaises(RiskOverrideError):
            self.brain.decide(context(risk=None, authoritative_risk=None))

    def test_happy_path_produces_trade(self) -> None:
        decision = self.brain.decide(context())

        self.assertIs(decision.command, DecisionCommand.TRADE)
        self.assertTrue(decision.execution_permitted)
        self.assertEqual(decision.approved_size, Decimal("1"))
        self.assertEqual(
            [stage.stage.value for stage in decision.stages],
            ["data", "intelligence", "strategy", "hard_risk", "execution"],
        )

    def test_operator_emergency_path_reuses_the_authoritative_risk_decision(self) -> None:
        emergency = RiskDecision(
            verdict=RiskVerdict.EMERGENCY_STOP,
            approved_size=Decimal("0"),
            reasons=("shared kill-switch decision",),
        )
        with patch.object(self.brain.guardian, "evaluate", side_effect=AssertionError("second risk evaluation")):
            decision = self.brain.decide(
                context(
                    operator_command=DecisionCommand.PAUSE,
                    authoritative_risk=emergency,
                    risk=None,
                )
            )
        self.assertIs(decision.risk, emergency)
        self.assertIs(decision.command, DecisionCommand.EMERGENCY_MODE)
        self.assertFalse(decision.execution_permitted)

    def test_unusable_data_waits(self) -> None:
        decision = self.brain.decide(context(data=DataQuality.unavailable("provider disconnected")))

        self.assertIs(decision.command, DecisionCommand.WAIT)
        self.assertFalse(decision.execution_permitted)
        self.assertEqual(len(decision.stages), 1)

    def test_unknown_regime_waits(self) -> None:
        decision = self.brain.decide(context(intelligence=intelligence(regime="unknown")))

        self.assertIs(decision.command, DecisionCommand.WAIT)

    def test_missing_intent_waits(self) -> None:
        decision = self.brain.decide(context(intent=intent(direction="none", size="0")))

        self.assertIs(decision.command, DecisionCommand.WAIT)

    def test_live_environment_is_blocked_by_policy(self) -> None:
        decision = self.brain.decide(
            context(policy=ExecutionPolicy(gateway_enabled=True, live_allowed=False, environment="live"))
        )

        self.assertIs(decision.command, DecisionCommand.WAIT)
        self.assertFalse(decision.execution_permitted)
        self.assertIn("Live execution is disabled", decision.reason)

    def test_daily_loss_limit_pauses(self) -> None:
        decision = self.brain.decide(
            context(
                risk=RiskContext(equity=Decimal("1000"), proposed_size=Decimal("1"), daily_pnl=Decimal("-50"))
            )
        )

        self.assertIs(decision.command, DecisionCommand.PAUSE)
        self.assertFalse(decision.execution_permitted)
        self.assertIs(decision.risk.verdict, RiskVerdict.BLOCK)

    def test_market_closed_blocks(self) -> None:
        decision = self.brain.decide(
            context(risk=RiskContext(equity=Decimal("1000"), proposed_size=Decimal("1"), market_open=False))
        )

        self.assertIs(decision.command, DecisionCommand.BLOCK)
        self.assertFalse(decision.execution_permitted)

    def test_kill_switch_enters_emergency_mode(self) -> None:
        decision = self.brain.decide(
            context(risk=RiskContext(equity=Decimal("1000"), proposed_size=Decimal("1"), kill_switch=True))
        )

        self.assertIs(decision.command, DecisionCommand.EMERGENCY_MODE)
        self.assertIs(decision.risk.verdict, RiskVerdict.EMERGENCY_STOP)
        self.assertFalse(decision.execution_permitted)

    def test_oversized_intent_is_reduced_not_traded(self) -> None:
        decision = self.brain.decide(
            context(
                intent=intent(size="500"),
                risk=RiskContext(equity=Decimal("1000"), proposed_size=Decimal("500")),
            )
        )

        self.assertIs(decision.command, DecisionCommand.REDUCE)
        self.assertFalse(decision.execution_permitted)
        self.assertGreater(decision.approved_size, Decimal("0"))

    def test_operator_pause_is_honoured(self) -> None:
        decision = self.brain.decide(context(operator_command=DecisionCommand.PAUSE))

        self.assertIs(decision.command, DecisionCommand.PAUSE)
        self.assertFalse(decision.execution_permitted)

    def test_operator_cannot_request_trade(self) -> None:
        with self.assertRaises(ValueError):
            self.brain.decide(context(operator_command=DecisionCommand.TRADE))

    def test_operator_command_cannot_override_emergency_stop(self) -> None:
        decision = self.brain.decide(
            context(
                operator_command=DecisionCommand.PAUSE,
                risk=RiskContext(equity=Decimal("1000"), proposed_size=Decimal("1"), kill_switch=True),
            )
        )

        self.assertIs(decision.command, DecisionCommand.EMERGENCY_MODE)

    def test_decision_cannot_permit_execution_under_veto(self) -> None:
        veto = RiskDecision(verdict=RiskVerdict.BLOCK, breaches=(), approved_size=Decimal("0"))

        with self.assertRaises(RiskOverrideError):
            BrainDecision(
                command=DecisionCommand.TRADE,
                reason="attempted bypass",
                stages=self.brain.decide(context()).stages,
                risk=veto,
                approved_size=Decimal("1"),
                execution_permitted=True,
            )

    def test_decision_cannot_trade_after_veto(self) -> None:
        veto = RiskDecision(verdict=RiskVerdict.BLOCK, breaches=(), approved_size=Decimal("0"))

        with self.assertRaises(RiskOverrideError):
            BrainDecision(
                command=DecisionCommand.TRADE,
                reason="attempted bypass",
                stages=self.brain.decide(context()).stages,
                risk=veto,
                approved_size=Decimal("0"),
                execution_permitted=False,
            )

    def test_decision_requires_stages(self) -> None:
        with self.assertRaises(ValueError):
            BrainDecision(
                command=DecisionCommand.WAIT,
                reason="no stages",
                stages=(),
                risk=RiskDecision(verdict=RiskVerdict.ALLOW),
                approved_size=Decimal("0"),
                execution_permitted=False,
            )


if __name__ == "__main__":
    unittest.main()
