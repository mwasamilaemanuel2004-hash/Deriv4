"""L2 supervisors: turn an objective into assignments for the agents that report to them.

A supervisor does not propose anything itself. It decomposes a goal into tasks,
checks that every task it hands out belongs to an agent inside its own chain, and
hands the authorised ones to the existing :class:`AgentRuntime`, which applies the
per-agent policy and writes the audit trail.

The chain check is the point of this module. Without it a supervisor is a label:
any agent could be tasked by anyone and the hierarchy would be decorative.
"""

import re
from dataclasses import dataclass, field
from uuid import uuid4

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
    correlation_id: str | None = None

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
            "correlation_id": self.correlation_id,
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

    def delegate(
        self,
        plan: TeamPlan,
        *,
        actor_user_id: int | None = None,
    ) -> SupervisorReport:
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
                        task_key=(
                            f"{plan.correlation_id[:12]}-{uuid4().hex}"
                            if plan.correlation_id is not None
                            else uuid4().hex
                        ),
                        actor_user_id=actor_user_id,
                        correlation_id=plan.correlation_id,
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

@dataclass(frozen=True)
class ObjectivePlan:
    """A bounded, deterministic decomposition across the existing supervisor chains."""

    objective: str
    symbol: str
    correlation_id: str
    selected_supervisors: tuple[str, ...]
    plans: tuple[TeamPlan, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "objective": self.objective,
            "symbol": self.symbol,
            "correlation_id": self.correlation_id,
            "selected_supervisors": list(self.selected_supervisors),
            "plans": [plan.as_dict() for plan in self.plans],
            "execution_permitted": False,
        }


@dataclass(frozen=True)
class CoordinatedReport:
    """Combined read/research result from independent supervisor chains."""

    objective: str
    symbol: str
    correlation_id: str
    reports: tuple[SupervisorReport, ...]

    @property
    def executed(self) -> bool:
        return False

    def as_dict(self) -> dict[str, object]:
        tasks = [
            {"supervisor": report.supervisor, **task.as_dict()}
            for report in self.reports
            for task in report.reports
        ]
        refusals = [
            {"supervisor": report.supervisor, **refusal.as_dict()}
            for report in self.reports
            for refusal in report.refusals
        ]
        return {
            "supervisor": MOTHER_BRAIN,
            "objective": self.objective,
            "symbol": self.symbol,
            "correlation_id": self.correlation_id,
            "tasks": tasks,
            "refusals": refusals,
            "selected_supervisors": [report.supervisor for report in self.reports],
            "note": (
                "Objective decomposition selected existing supervisor chains. "
                "Every task remains policy-bounded and produces proposals only; no order was executed."
            ),
            "executed": self.executed,
            "execution_permitted": False,
        }


def _normalise_objective(value: str) -> str:
    """Normalise words and punctuation before matching bounded intent terms."""

    return " ".join(re.findall(r"[a-z0-9]+", value.casefold()))


def _contains_any_term(normalised: str, terms: tuple[str, ...]) -> bool:
    padded = f" {normalised} "
    return any(
        f" {_normalise_objective(term)} " in padded
        for term in terms
    )


def decompose_objective(objective: str, symbol: str) -> ObjectivePlan:
    """Select relevant existing teams from an objective without granting new authority.

    This first adaptive planner is intentionally deterministic and inspectable. It
    chooses among registered chains; it does not invent agents, tools or permissions.
    A trading/market/quant review always includes the independent risk-review chain.
    """

    clean_objective = objective.strip()
    clean_symbol = symbol.strip()
    if len(clean_objective) < 8:
        raise DelegationError("an objective must contain at least 8 characters")
    if not clean_symbol:
        raise DelegationError("an objective needs an instrument symbol")

    text = _normalise_objective(clean_objective)
    market_terms = (
        "market", "soko", "technical", "chart", "price", "bei", "trend", "support",
        "resistance", "volatility", "liquidity", "forex", "crypto", "deriv", "stock",
        "hisa", "dhahabu", "gold", "instrument", "symbol",
    )
    quant_terms = (
        "quant", "statistical", "probability", "model", "backtest", "regime",
        "optimisation", "optimization", "indicator", "portfolio", "correlation",
        "strategy", "forecast", "research", "takwimu", "uwezekano", "mfano",
        "mkakati", "utafiti",
    )
    risk_terms = (
        "risk", "hatari", "capital", "mtaji", "exposure", "drawdown", "margin",
        "loss", "hasara", "leverage", "stop", "safety", "usalama", "trade",
        "biashara", "execution", "order", "position",
    )
    backtest_terms = (
        "backtest", "walk forward", "out of sample", "deflated sharpe", "pbo",
        "validation evidence", "uthibitishaji wa backtest",
    )

    market_requested = _contains_any_term(text, market_terms)
    quant_requested = _contains_any_term(text, quant_terms)
    risk_requested = _contains_any_term(text, risk_terms)
    backtest_requested = _contains_any_term(text, backtest_terms)

    selected: list[str] = []
    if market_requested:
        selected.append("market_supervisor")
    if quant_requested:
        selected.append("quant_supervisor")
    if risk_requested or market_requested or quant_requested or backtest_requested:
        selected.append("risk_supervisor")
    if backtest_requested:
        selected.append("backtesting_supervisor")
    if not selected:
        selected = [
            "market_supervisor",
            "quant_supervisor",
            "risk_supervisor",
            "backtesting_supervisor",
        ]

    builders = {
        "market_supervisor": plan_market_review,
        "quant_supervisor": plan_research_review,
        "risk_supervisor": plan_risk_view,
        "backtesting_supervisor": plan_backtest_review,
    }
    correlation_id = uuid4().hex
    plans: list[TeamPlan] = []
    for supervisor_id in (
        "market_supervisor",
        "quant_supervisor",
        "risk_supervisor",
        "backtesting_supervisor",
    ):
        if supervisor_id not in selected:
            continue
        base = builders[supervisor_id](clean_symbol)
        plans.append(
            TeamPlan(
                supervisor=base.supervisor,
                objective=f"{clean_objective} — {base.objective}",
                assignments=base.assignments,
                correlation_id=correlation_id,
            )
        )
    return ObjectivePlan(
        objective=clean_objective,
        symbol=clean_symbol,
        correlation_id=correlation_id,
        selected_supervisors=tuple(plan.supervisor for plan in plans),
        plans=tuple(plans),
    )


def delegate_objective(
    objective: str,
    symbol: str,
    *,
    actor_user_id: int | None = None,
) -> CoordinatedReport:
    """Run selected chains with one durable parent trace and the requesting actor."""

    plan = decompose_objective(objective, symbol)
    reports = tuple(
        Supervisor(item.supervisor).delegate(item, actor_user_id=actor_user_id)
        for item in plan.plans
    )
    return CoordinatedReport(
        objective=plan.objective,
        symbol=plan.symbol,
        correlation_id=plan.correlation_id,
        reports=reports,
    )

