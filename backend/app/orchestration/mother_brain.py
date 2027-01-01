"""Mother Brain: the single orchestration contract.

Pipeline: DATA -> INTELLIGENCE -> STRATEGY -> HARD RISK -> EXECUTION.

Two invariants are enforced in code, not by convention:

* a risk veto can never produce an executing command (``TRADE``);
* ``execution_permitted`` can only be true for a ``TRADE`` command that the
  Risk Guardian approved.

Phase 1 does not route these decisions into live or demo order submission. The
existing Deriv demo path in ``app.main`` remains the only execution path, and it
is unchanged. :meth:`MotherBrain.decide` is a deterministic decision engine used
for evaluation and tests.
"""

from dataclasses import dataclass
from decimal import Decimal

from app.enums import (
    DecisionCommand,
    MarketDivision,
    PipelineStage,
    ResearchEvidenceStatus,
    RiskVerdict,
)
from app.markets.contracts import DataQuality, MarketIntelligence, StrategyIntent
from app.news.pipeline import NewsAssessment
from app.orchestration.risk_guardian import RiskContext, RiskDecision, RiskGuardian

OPERATOR_COMMANDS = {
    DecisionCommand.PAUSE,
    DecisionCommand.EXIT,
    DecisionCommand.EMERGENCY_MODE,
    DecisionCommand.SWITCH_STRATEGY,
}

PAUSE_CODES = {"daily_loss_limit", "max_drawdown", "consecutive_losses"}


class RiskOverrideError(RuntimeError):
    """Raised if a decision would bypass Risk Guardian."""


@dataclass(frozen=True)
class ExecutionPolicy:
    """Whether the platform is allowed to route an approved intent to a broker."""

    gateway_enabled: bool
    live_allowed: bool
    environment: str = "demo"
    demo_allowed: bool = True

    def permits(self) -> tuple[bool, str]:
        if not self.gateway_enabled:
            return False, "Execution gateway is disabled."
        if self.environment == "live" and not self.live_allowed:
            return False, "Live execution is disabled by platform policy."
        if self.environment == "demo" and not self.demo_allowed:
            return False, "Demo execution is disabled by platform policy."
        return True, "Execution is permitted by policy."


@dataclass(frozen=True)
class ResearchEvidence:
    """Research output offered to the brain.

    Only ``validated`` evidence may move a decision, and the move is bounded:

    * contradicting validated evidence can stop a trade (conservative);
    * agreeing validated evidence adds at most :data:`MAX_EVIDENCE_BOOST` to the
      strategy confidence, and only to satisfy the strategy gate.

    Evidence can never touch the risk gate. The Risk Guardian is evaluated after
    this stage and its veto is final.
    """

    source: str
    status: ResearchEvidenceStatus
    agrees_with_intent: bool
    confidence: Decimal
    detail: str = ""

    def __post_init__(self) -> None:
        if not Decimal("0") <= self.confidence <= Decimal("1"):
            raise ValueError("research evidence confidence must be between 0 and 1")

    @property
    def boost(self) -> Decimal:
        if self.status is not ResearchEvidenceStatus.VALIDATED or not self.agrees_with_intent:
            return Decimal("0")
        return (self.confidence * MAX_EVIDENCE_BOOST).quantize(Decimal("0.0001"))


MAX_EVIDENCE_BOOST = Decimal("0.10")


@dataclass(frozen=True)
class BrainContext:
    symbol: str
    division: MarketDivision
    data: DataQuality
    intelligence: MarketIntelligence | None
    intent: StrategyIntent | None
    risk: RiskContext | None
    policy: ExecutionPolicy
    operator_command: DecisionCommand | None = None
    research: ResearchEvidence | None = None
    news: NewsAssessment | None = None
    #: An already-evaluated account-bound decision from the authoritative Risk Gate.
    #: When present, Mother Brain must reuse it rather than evaluate a second policy.
    authoritative_risk: RiskDecision | None = None
    risk_decision_id: int | None = None


@dataclass(frozen=True)
class StageResult:
    stage: PipelineStage
    passed: bool
    detail: str


@dataclass(frozen=True)
class BrainDecision:
    command: DecisionCommand
    reason: str
    stages: tuple[StageResult, ...]
    risk: RiskDecision
    approved_size: Decimal
    execution_permitted: bool
    risk_decision_id: int | None = None

    def __post_init__(self) -> None:
        if not self.stages:
            raise ValueError("A decision must record its pipeline stages")
        if self.execution_permitted and self.risk.veto:
            raise RiskOverrideError("Execution cannot be permitted while risk veto is active")
        if self.execution_permitted and self.command is not DecisionCommand.TRADE:
            raise RiskOverrideError("Only a TRADE command may permit execution")
        if self.risk.veto and self.command is DecisionCommand.TRADE:
            raise RiskOverrideError("A risk veto cannot produce a TRADE command")
        if self.approved_size < 0:
            raise ValueError("approved_size cannot be negative")

    def as_dict(self) -> dict[str, object]:
        return {
            "command": self.command.value,
            "reason": self.reason,
            "execution_permitted": self.execution_permitted,
            "approved_size": str(self.approved_size),
            "risk_verdict": self.risk.verdict.value,
            "risk_decision_id": self.risk_decision_id,
            "stages": [
                {"stage": stage.stage.value, "passed": stage.passed, "detail": stage.detail}
                for stage in self.stages
            ],
            "breaches": [
                {
                    "scope": breach.scope.value,
                    "code": breach.code,
                    "message": breach.message,
                    "observed": breach.observed,
                    "limit": breach.limit,
                }
                for breach in self.risk.breaches
            ],
        }


@dataclass(frozen=True)
class MotherBrainConfig:
    min_intelligence_confidence: Decimal = Decimal("0.5")
    min_strategy_confidence: Decimal = Decimal("0.5")


class MotherBrain:
    """Single central orchestrator. Construct once per process."""

    def __init__(
        self,
        guardian: RiskGuardian | None = None,
        config: MotherBrainConfig | None = None,
    ) -> None:
        self.guardian = guardian or RiskGuardian()
        self.config = config or MotherBrainConfig()

    def decide(self, context: BrainContext) -> BrainDecision:
        stages: list[StageResult] = []

        if context.operator_command is not None:
            if context.operator_command not in OPERATOR_COMMANDS:
                raise ValueError(
                    f"Operator command {context.operator_command.value} is not an operator-overridable command"
                )
            return self._operator_decision(context, stages)

        stages.append(
            StageResult(
                stage=PipelineStage.DATA,
                passed=context.data.usable,
                detail=context.data.reason,
            )
        )
        if not context.data.usable:
            return self._decision(context, DecisionCommand.WAIT, "Market data is not usable.", stages)

        intelligence = context.intelligence
        intelligence_ok = (
            intelligence is not None
            and intelligence.regime != "unknown"
            and intelligence.confidence >= self.config.min_intelligence_confidence
        )
        stages.append(
            StageResult(
                stage=PipelineStage.INTELLIGENCE,
                passed=intelligence_ok,
                detail=(
                    "No intelligence produced."
                    if intelligence is None
                    else f"regime={intelligence.regime}, confidence={intelligence.confidence}"
                ),
            )
        )
        if not intelligence_ok:
            return self._decision(context, DecisionCommand.WAIT, "Intelligence gate not satisfied.", stages)

        news = context.news
        dampener = Decimal("0")
        if news is not None:
            stages.append(
                StageResult(
                    stage=PipelineStage.NEWS,
                    passed=not news.hold,
                    detail=(
                        f"hold={news.hold}, dampener={news.dampener}, "
                        f"events={len(news.events)}; {news.reason}"
                    ),
                )
            )
            if news.hold:
                return self._decision(
                    context,
                    DecisionCommand.WAIT,
                    "Event intelligence holds the decision: " + news.reason,
                    stages,
                )
            dampener = Decimal(str(news.dampener))

        intent = context.intent
        evidence = context.research
        boost = evidence.boost if evidence is not None else Decimal("0")
        # News can only subtract. The research boost is applied to the dampened
        # confidence, so a material event cannot be outvoted by research.
        base_confidence = (
            (intent.confidence * (Decimal("1") - dampener)).quantize(Decimal("0.0001"))
            if intent is not None
            else Decimal("0")
        )
        effective_confidence = min(Decimal("1"), base_confidence + boost)
        intent_ok = (
            intent is not None
            and intent.direction in ("long", "short")
            and intent.size > 0
            and effective_confidence >= self.config.min_strategy_confidence
        )
        stages.append(
            StageResult(
                stage=PipelineStage.STRATEGY,
                passed=intent_ok,
                detail=(
                    "No strategy intent."
                    if intent is None
                    else (
                        f"direction={intent.direction}, size={intent.size}, "
                        f"confidence={intent.confidence}, dampened={effective_confidence}"
                    )
                ),
            )
        )
        if evidence is not None:
            stages.append(
                StageResult(
                    stage=PipelineStage.RESEARCH,
                    passed=(
                        evidence.status is not ResearchEvidenceStatus.VALIDATED or evidence.agrees_with_intent
                    ),
                    detail=(
                        f"source={evidence.source}, status={evidence.status.value}, "
                        f"agrees={evidence.agrees_with_intent}, boost={boost}"
                    ),
                )
            )
        if (
            evidence is not None
            and evidence.status is ResearchEvidenceStatus.VALIDATED
            and not evidence.agrees_with_intent
        ):
            return self._decision(
                context,
                DecisionCommand.WAIT,
                "Validated research evidence contradicts the strategy intent.",
                stages,
            )
        if not intent_ok:
            return self._decision(context, DecisionCommand.WAIT, "Strategy gate not satisfied.", stages)
        assert intent is not None

        risk = self._risk_decision(context)
        risk_ok = not risk.veto and risk.verdict is not RiskVerdict.REDUCE
        stages.append(
            StageResult(
                stage=PipelineStage.HARD_RISK,
                passed=risk_ok,
                detail=f"verdict={risk.verdict.value}",
            )
        )
        if risk.verdict is RiskVerdict.EMERGENCY_STOP:
            return self._decision(
                context,
                DecisionCommand.EMERGENCY_MODE,
                "Risk Guardian emergency stop.",
                stages,
                risk=risk,
            )
        if risk.veto:
            codes = {breach.code for breach in risk.breaches}
            command = DecisionCommand.PAUSE if codes & PAUSE_CODES else DecisionCommand.BLOCK
            return self._decision(
                context,
                command,
                "Risk Guardian veto: " + "; ".join(risk.reasons),
                stages,
                risk=risk,
            )
        if risk.verdict is RiskVerdict.REDUCE:
            return self._decision(
                context,
                DecisionCommand.REDUCE,
                "Risk Guardian requires a reduced size: " + "; ".join(risk.reasons),
                stages,
                risk=risk,
                approved_size=risk.approved_size,
            )

        permitted, policy_reason = context.policy.permits()
        stages.append(StageResult(stage=PipelineStage.EXECUTION, passed=permitted, detail=policy_reason))
        if not permitted:
            return self._decision(context, DecisionCommand.WAIT, policy_reason, stages, risk=risk)

        return self._decision(
            context,
            DecisionCommand.TRADE,
            "All gates passed and execution policy permits routing.",
            stages,
            risk=risk,
            approved_size=min(intent.size, risk.approved_size),
            execution_permitted=True,
        )

    def _operator_decision(self, context: BrainContext, stages: list[StageResult]) -> BrainDecision:
        assert context.operator_command is not None
        if context.authoritative_risk is not None:
            risk = context.authoritative_risk
        elif context.risk is not None:
            risk = self.guardian.evaluate(context.risk)
        else:
            risk = RiskDecision(
                verdict=RiskVerdict.BLOCK,
                reasons=("Operator decision has no authoritative risk context.",),
            )
        stages.append(
            StageResult(
                stage=PipelineStage.HARD_RISK,
                passed=not risk.veto,
                detail=f"verdict={risk.verdict.value}",
            )
        )
        command = context.operator_command
        if command is DecisionCommand.EMERGENCY_MODE:
            return self._decision(context, command, "Operator requested emergency mode.", stages, risk=risk)
        if risk.verdict is RiskVerdict.EMERGENCY_STOP:
            return self._decision(
                context,
                DecisionCommand.EMERGENCY_MODE,
                "Risk Guardian emergency stop overrides the operator command.",
                stages,
                risk=risk,
            )
        return self._decision(
            context,
            command,
            f"Operator requested {command.value}; no execution is routed in Phase 1.",
            stages,
            risk=risk,
        )

    def _risk_decision(self, context: BrainContext) -> RiskDecision:
        if context.authoritative_risk is not None:
            return context.authoritative_risk
        if context.risk is None:
            raise RiskOverrideError("a decision needs the authoritative risk result or a risk context")
        return self.guardian.evaluate(context.risk)

    def _decision(
        self,
        context: BrainContext,
        command: DecisionCommand,
        reason: str,
        stages: list[StageResult],
        *,
        risk: RiskDecision | None = None,
        approved_size: Decimal = Decimal("0"),
        execution_permitted: bool = False,
    ) -> BrainDecision:
        return BrainDecision(
            command=command,
            reason=reason,
            stages=tuple(stages),
            risk=risk or self._risk_decision(context),
            approved_size=approved_size,
            execution_permitted=execution_permitted,
            risk_decision_id=context.risk_decision_id,
        )


def build_default_brain() -> MotherBrain:
    return MotherBrain()
