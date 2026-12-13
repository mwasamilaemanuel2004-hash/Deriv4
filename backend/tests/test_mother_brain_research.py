import unittest
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)
from app.enums import DecisionCommand, MarketDivision, PipelineStage, ResearchEvidenceStatus
from app.markets.contracts import DataQuality, MarketIntelligence, StrategyIntent
from app.orchestration.mother_brain import (
    MAX_EVIDENCE_BOOST,
    BrainContext,
    ExecutionPolicy,
    MotherBrain,
    ResearchEvidence,
)
from app.orchestration.risk_guardian import RiskContext

DEMO_POLICY = ExecutionPolicy(gateway_enabled=True, live_allowed=False, environment="demo")


def context(
    *,
    confidence: str = "0.8",
    research: ResearchEvidence | None = None,
    risk: RiskContext | None = None,
) -> BrainContext:
    return BrainContext(
        symbol="R_100",
        division=MarketDivision.DERIV,
        data=DataQuality.fresh(freshness_seconds=0.5),
        intelligence=MarketIntelligence(
            symbol="R_100",
            division=MarketDivision.DERIV,
            regime="trending",
            confidence=Decimal("0.8"),
        ),
        intent=StrategyIntent(
            strategy_key="test-strategy",
            division=MarketDivision.DERIV,
            symbol="R_100",
            direction="long",
            size=Decimal("1"),
            rationale="test",
            confidence=Decimal(confidence),
        ),
        risk=risk or RiskContext(equity=Decimal("1000")),
        policy=DEMO_POLICY,
        research=research,
    )


def evidence(
    *,
    status: ResearchEvidenceStatus = ResearchEvidenceStatus.VALIDATED,
    agrees: bool = True,
    confidence: str = "1.0",
) -> ResearchEvidence:
    return ResearchEvidence(
        source="deriv4.statevector",
        status=status,
        agrees_with_intent=agrees,
        confidence=Decimal(confidence),
    )


class MotherBrainResearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.brain = MotherBrain()

    def test_without_evidence_a_low_confidence_intent_is_refused(self) -> None:
        decision = self.brain.decide(context(confidence="0.45"))

        self.assertIs(decision.command, DecisionCommand.WAIT)
        self.assertNotIn(PipelineStage.RESEARCH, [stage.stage for stage in decision.stages])

    def test_validated_agreeing_evidence_can_lift_a_borderline_intent(self) -> None:
        decision = self.brain.decide(context(confidence="0.45", research=evidence()))

        self.assertIs(decision.command, DecisionCommand.TRADE)
        self.assertTrue(decision.execution_permitted)
        self.assertIn(PipelineStage.RESEARCH, [stage.stage for stage in decision.stages])

    def test_experimental_evidence_never_lifts_a_decision(self) -> None:
        decision = self.brain.decide(
            context(confidence="0.45", research=evidence(status=ResearchEvidenceStatus.EXPERIMENTAL))
        )

        self.assertIs(decision.command, DecisionCommand.WAIT)
        research_stage = next(stage for stage in decision.stages if stage.stage is PipelineStage.RESEARCH)
        self.assertIn("boost=0", research_stage.detail)

    def test_validated_contradicting_evidence_blocks_the_trade(self) -> None:
        decision = self.brain.decide(context(confidence="0.9", research=evidence(agrees=False)))

        self.assertIs(decision.command, DecisionCommand.WAIT)
        self.assertFalse(decision.execution_permitted)
        self.assertIn("contradicts", decision.reason)
        research_stage = next(stage for stage in decision.stages if stage.stage is PipelineStage.RESEARCH)
        self.assertFalse(research_stage.passed)

    def test_the_boost_is_bounded(self) -> None:
        self.assertEqual(evidence(confidence="1.0").boost, MAX_EVIDENCE_BOOST)
        self.assertEqual(evidence(confidence="0.0").boost, Decimal("0"))
        self.assertEqual(evidence(status=ResearchEvidenceStatus.EXPERIMENTAL).boost, Decimal("0"))
        self.assertEqual(evidence(agrees=False).boost, Decimal("0"))

    def test_evidence_cannot_override_a_risk_veto(self) -> None:
        breached = RiskContext(equity=Decimal("1000"), drawdown_pct=Decimal("25"))
        decision = self.brain.decide(context(confidence="0.9", research=evidence(), risk=breached))

        self.assertIn(decision.command, {DecisionCommand.PAUSE, DecisionCommand.BLOCK})
        self.assertFalse(decision.execution_permitted)
        self.assertTrue(decision.risk.veto)
        self.assertEqual(decision.approved_size, Decimal("0"))

    def test_evidence_never_permits_execution_without_a_gateway(self) -> None:
        decision = self.brain.decide(
            BrainContext(
                symbol="R_100",
                division=MarketDivision.DERIV,
                data=DataQuality.fresh(freshness_seconds=0.5),
                intelligence=MarketIntelligence(
                    symbol="R_100",
                    division=MarketDivision.DERIV,
                    regime="trending",
                    confidence=Decimal("0.8"),
                ),
                intent=StrategyIntent(
                    strategy_key="test-strategy",
                    division=MarketDivision.DERIV,
                    symbol="R_100",
                    direction="long",
                    size=Decimal("1"),
                    rationale="test",
                    confidence=Decimal("0.9"),
                ),
                risk=RiskContext(equity=Decimal("1000")),
                policy=ExecutionPolicy(gateway_enabled=False, live_allowed=False),
                research=evidence(),
            )
        )

        self.assertIs(decision.command, DecisionCommand.WAIT)
        self.assertFalse(decision.execution_permitted)

    def test_evidence_confidence_must_be_a_probability(self) -> None:
        with self.assertRaises(ValueError):
            ResearchEvidence(
                source="x",
                status=ResearchEvidenceStatus.VALIDATED,
                agrees_with_intent=True,
                confidence=Decimal("1.5"),
            )


if __name__ == "__main__":
    unittest.main()
