"""L2 supervisors: turn an objective into assignments for the agents that report to them.

A supervisor does not propose anything itself. It decomposes a goal into tasks,
checks that every task it hands out belongs to an agent inside its own chain, and
hands the authorised ones to the existing :class:`AgentRuntime`, which applies the
per-agent policy and writes the audit trail.

The chain check is the point of this module. Without it a supervisor is a label:
any agent could be tasked by anyone and the hierarchy would be decorative.
"""

from dataclasses import dataclass, field

from app.orchestration import agent_policy
from app.orchestration.agent_policy import AgentRole
from app.orchestration.agent_runtime import AgentRuntime, AgentTask, TaskReport, TaskStep
from app.provenance.contracts import DataCategory

#: Mother Brain is not an agent, so it is the only valid supervisor of an L1/L2 team.
MOTHER_BRAIN = "mother_brain"


class DelegationError(ValueError):
    """The plan cannot be executed as written."""


@dataclass(frozen=True)
class Assignment:
    agent_id: str
    steps: tuple[TaskStep, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "agent_id": self.agent_id,
            "steps": [
                {"tool": step.tool.value, "symbol": step.symbol, "rationale": step.rationale}
                for step in self.steps
            ],
        }


@dataclass(frozen=True)
class TeamPlan:
    supervisor: str
    objective: str
    assignments: tuple[Assignment, ...]

    def __post_init__(self) -> None:
        if not self.objective.strip():
            raise DelegationError("a plan needs an objective")
        if not self.assignments:
            raise DelegationError("a plan with no assignments does nothing")

    def as_dict(self) -> dict[str, object]:
        return {
            "supervisor": self.supervisor,
            "objective": self.objective,
            "assignments": [assignment.as_dict() for assignment in self.assignments],
        }


@dataclass(frozen=True)
class Refusal:
    agent_id: str
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {"agent_id": self.agent_id, "reason": self.reason}


@dataclass(frozen=True)
class SupervisorReport:
    supervisor: str
    objective: str
    reports: tuple[TaskReport, ...] = ()
    refusals: tuple[Refusal, ...] = ()
    note: str = field(default="")

    @property
    def executed(self) -> bool:
        """Always false. A delegated task produces proposals, never fills."""

        return False

    def as_dict(self) -> dict[str, object]:
        return {
            "supervisor": self.supervisor,
            "objective": self.objective,
            "tasks": [report.as_dict() for report in self.reports],
            "refusals": [refusal.as_dict() for refusal in self.refusals],
            "note": self.note,
            "executed": self.executed,
        }


def authorize(plan: TeamPlan) -> tuple[Refusal, ...]:
    """Refuse every assignment that is not inside the supervisor's chain.

    Pure: no database, no clock, so the same check guards the runtime and can be
    probed cheaply.
    """

    supervisor = agent_policy.policy_for(plan.supervisor)
    if supervisor is None:
        return (Refusal(plan.supervisor, "the supervisor is not a registered agent"),)
    if supervisor.role is not AgentRole.SUPERVISOR:
        return (Refusal(plan.supervisor, "only a supervisor may delegate"),)

    refusals: list[Refusal] = []
    for assignment in plan.assignments:
        policy = agent_policy.policy_for(assignment.agent_id)
        if policy is None:
            refusals.append(Refusal(assignment.agent_id, "the agent is not registered"))
            continue
        if policy.supervisor != plan.supervisor:
            refusals.append(
                Refusal(
                    assignment.agent_id,
                    f"{assignment.agent_id} reports to {policy.supervisor}, not {plan.supervisor}",
                )
            )
            continue
        if not assignment.steps:
            refusals.append(Refusal(assignment.agent_id, "the assignment has no steps"))
    return tuple(refusals)


class Supervisor:
    """One L2 supervisor, bound to its own agent id."""

    def __init__(self, agent_id: str, runtime: AgentRuntime | None = None) -> None:
        policy = agent_policy.policy_for(agent_id)
        if policy is None or policy.role is not AgentRole.SUPERVISOR:
            raise DelegationError(f"{agent_id} is not a registered supervisor")
        self.agent_id = agent_id
        self._runtime = runtime or AgentRuntime()

    def delegate(self, plan: TeamPlan) -> SupervisorReport:
        if plan.supervisor != self.agent_id:
            raise DelegationError(
                f"this supervisor is {self.agent_id} and cannot run a plan for {plan.supervisor}"
            )
        refusals = list(authorize(plan))
        reports: list[TaskReport] = []
        for assignment in plan.assignments:
            if any(refusal.agent_id == assignment.agent_id for refusal in refusals):
                continue
            reports.append(
                self._runtime.run(
                    AgentTask(
                        agent_id=assignment.agent_id,
                        objective=f"{plan.objective} [{assignment.agent_id}]",
                        steps=assignment.steps,
                    )
                )
            )
        return SupervisorReport(
            supervisor=self.agent_id,
            objective=plan.objective,
            reports=tuple(reports),
            refusals=tuple(refusals),
            note="Every task ran under its agent's own policy; nothing here submits an order.",
        )


def plan_market_review(symbol: str, dataset: DataCategory = DataCategory.OHLCV) -> TeamPlan:
    """The one plan this release ships: review a symbol and propose an intent."""

    return TeamPlan(
        supervisor="market_supervisor",
        objective=f"Review {symbol} and propose a strategy intent",
        assignments=(
            Assignment(
                agent_id="market_expert",
                steps=(
                    TaskStep(
                        tool=agent_policy.Tool.READ_MARKET_DATA,
                        symbol=symbol,
                        rationale="Read the instrument before judging it.",
                        dataset=dataset,
                    ),
                    TaskStep(
                        tool=agent_policy.Tool.PROPOSE_STRATEGY,
                        symbol=symbol,
                        rationale="Propose an intent for Hard Risk to judge.",
                        dataset=dataset,
                    ),
                ),
            ),
        ),
    )


def plan_risk_view(symbol: str) -> TeamPlan:
    """Ask the risk analyst for its independent view of the same symbol.

    It reports to ``risk_supervisor``, not to ``market_supervisor``, so the two
    views are produced by different chains and can be compared.
    """

    return TeamPlan(
        supervisor="risk_supervisor",
        objective=f"State the risk view for {symbol}",
        assignments=(
            Assignment(
                agent_id="risk_analyst",
                steps=(
                    TaskStep(
                        tool=agent_policy.Tool.READ_RESEARCH,
                        symbol=symbol,
                        rationale="Check the evidence already on record.",
                    ),
                    TaskStep(
                        tool=agent_policy.Tool.PROPOSE_STRATEGY,
                        symbol=symbol,
                        rationale="State the risk view as a proposal, not an order.",
                    ),
                ),
            ),
        ),
    )


def plan_research_review(symbol: str) -> TeamPlan:
    """Ask the quant expert for a validation view on one symbol."""

    return TeamPlan(
        supervisor="quant_supervisor",
        objective=f"Validate the evidence for {symbol}",
        assignments=(
            Assignment(
                agent_id="quant_expert",
                steps=(
                    TaskStep(
                        tool=agent_policy.Tool.READ_RESEARCH,
                        symbol=symbol,
                        rationale="Read what has already been tested.",
                    ),
                    TaskStep(
                        tool=agent_policy.Tool.PROPOSE_STRATEGY,
                        symbol=symbol,
                        rationale="Propose only what the evidence supports.",
                    ),
                ),
            ),
        ),
    )


def plan_backtest_review(symbol: str) -> TeamPlan:
    """Ask the backtest analyst what the stored evidence for one symbol supports."""

    return TeamPlan(
        supervisor="backtesting_supervisor",
        objective=f"Review the validation evidence for {symbol}",
        assignments=(
            Assignment(
                agent_id="backtest_analyst",
                steps=(
                    TaskStep(
                        tool=agent_policy.Tool.READ_RESEARCH,
                        symbol=symbol,
                        rationale="Read the stored reports before judging the strategy.",
                    ),
                    TaskStep(
                        tool=agent_policy.Tool.PROPOSE_STRATEGY,
                        symbol=symbol,
                        rationale="Propose a candidate only where the evidence supports one.",
                    ),
                ),
            ),
        ),
    )
