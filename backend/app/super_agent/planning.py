"""Objective decomposition.

Super Agent does not invent work. Given an objective it produces a plan whose
tasks name an owner level in the existing hierarchy (L1 executive, L2 supervisor,
L3 expert, L4 worker), their dependencies, a resource budget and the evidence
that would prove each one finished.

Two rules are structural rather than advisory:

* a task that would change a bot, promote a strategy or reach an order carries
  ``requires_approval``; no plan can be built without that flag on those tasks;
* every plan carries stop conditions, because an objective that cannot be
  achieved must be abandoned rather than pursued harder.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class ObjectiveKind(StrEnum):
    RESEARCH = "research"
    STRATEGY_DEVELOPMENT = "strategy_development"
    BOT_IMPROVEMENT = "bot_improvement"
    CAPITAL_GROWTH = "capital_growth"
    RISK_REDUCTION = "risk_reduction"


class TaskOwner(StrEnum):
    L1_EXECUTIVE = "l1_executive"
    L2_SUPERVISOR = "l2_supervisor"
    L3_EXPERT = "l3_expert"
    L4_WORKER = "l4_worker"
    HUMAN = "human"


class PlanError(ValueError):
    pass


@dataclass(frozen=True)
class PlanTask:
    key: str
    title: str
    owner: TaskOwner
    depends_on: tuple[str, ...] = ()
    requires_approval: bool = False
    budget_units: int = 1
    success_criteria: str = ""
    produces: str = "record"

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "title": self.title,
            "owner": self.owner.value,
            "depends_on": list(self.depends_on),
            "requires_approval": self.requires_approval,
            "budget_units": self.budget_units,
            "success_criteria": self.success_criteria,
            "produces": self.produces,
            "state": "planned",
        }


@dataclass(frozen=True)
class Plan:
    kind: ObjectiveKind
    tasks: tuple[PlanTask, ...]
    milestones: tuple[str, ...]
    stop_conditions: tuple[str, ...]
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        keys = [task.key for task in self.tasks]
        if len(keys) != len(set(keys)):
            raise PlanError("task keys must be unique")
        known = set(keys)
        for task in self.tasks:
            missing = [dependency for dependency in task.depends_on if dependency not in known]
            if missing:
                raise PlanError(f"{task.key} depends on unknown task(s): {', '.join(missing)}")
            if task.key in task.depends_on:
                raise PlanError(f"{task.key} cannot depend on itself")
        self._require_acyclic()

    def _require_acyclic(self) -> None:
        remaining = {task.key: set(task.depends_on) for task in self.tasks}
        while remaining:
            ready = [key for key, deps in remaining.items() if not deps]
            if not ready:
                raise PlanError("task graph contains a cycle")
            for key in ready:
                remaining.pop(key)
            for deps in remaining.values():
                deps.difference_update(ready)

    @property
    def approvals_required(self) -> tuple[str, ...]:
        return tuple(task.key for task in self.tasks if task.requires_approval)

    @property
    def total_budget(self) -> int:
        return sum(task.budget_units for task in self.tasks)

    def runnable(self, completed: set[str]) -> tuple[PlanTask, ...]:
        return tuple(
            task for task in self.tasks if task.key not in completed and set(task.depends_on) <= completed
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "tasks": [task.as_dict() for task in self.tasks],
            "milestones": list(self.milestones),
            "stop_conditions": list(self.stop_conditions),
            "approvals_required": list(self.approvals_required),
            "total_budget": self.total_budget,
            "notes": list(self.notes),
        }


_KEYWORDS: tuple[tuple[ObjectiveKind, tuple[str, ...]], ...] = (
    (ObjectiveKind.CAPITAL_GROWTH, ("growth", "target", "profit", "return", "capital", "grow")),
    (ObjectiveKind.BOT_IMPROVEMENT, ("bot", "agent", "configuration", "parameter", "tune")),
    (ObjectiveKind.RISK_REDUCTION, ("risk", "drawdown", "exposure", "hedge", "reduce loss")),
    (ObjectiveKind.STRATEGY_DEVELOPMENT, ("strategy", "backtest", "edge", "signal", "model")),
)

STOP_CONDITIONS: tuple[str, ...] = (
    "Hard Risk returns a block or emergency_stop verdict.",
    "The evidence needed for the next task is missing or stale beyond its limit.",
    "A task exceeds its resource budget without producing its evidence.",
    "An approval gate is refused.",
    "The objective is judged infeasible on the recorded evidence.",
)


def classify(goal: str) -> ObjectiveKind:
    """Pick the objective kind from its wording. Ties fall back to research."""

    text = goal.lower()
    scores: dict[ObjectiveKind, int] = {}
    for kind, words in _KEYWORDS:
        score = sum(len(re.findall(rf"\b{re.escape(word)}", text)) for word in words)
        if score:
            scores[kind] = score
    if not scores:
        return ObjectiveKind.RESEARCH
    return max(scores.items(), key=lambda item: (item[1], item[0].value))[0]


def build_plan(kind: ObjectiveKind, *, financial_target: bool = False) -> Plan:
    if kind is ObjectiveKind.CAPITAL_GROWTH or financial_target:
        return _capital_plan(financial_target=financial_target)
    if kind is ObjectiveKind.BOT_IMPROVEMENT:
        return _bot_plan()
    if kind is ObjectiveKind.RISK_REDUCTION:
        return _risk_plan()
    if kind is ObjectiveKind.STRATEGY_DEVELOPMENT:
        return _strategy_plan()
    return _research_plan()


def _research_plan() -> Plan:
    return Plan(
        kind=ObjectiveKind.RESEARCH,
        tasks=(
            PlanTask(
                "define_question",
                "State the question, its scope and what would count as an answer",
                TaskOwner.L1_EXECUTIVE,
                success_criteria="A question with explicit scope and acceptance criteria.",
                produces="question record",
            ),
            PlanTask(
                "inventory_evidence",
                "List the datasets, providers and prior results that already exist",
                TaskOwner.L3_EXPERT,
                depends_on=("define_question",),
                success_criteria="Each source is named with its freshness and licence.",
                produces="evidence inventory",
            ),
            PlanTask(
                "run_analysis",
                "Run the analysis against recorded data only",
                TaskOwner.L4_WORKER,
                depends_on=("inventory_evidence",),
                budget_units=3,
                success_criteria="A reproducible result with its inputs and method.",
                produces="analysis record",
            ),
            PlanTask(
                "validate",
                "Check the result out of sample and against a classical baseline",
                TaskOwner.L3_EXPERT,
                depends_on=("run_analysis",),
                budget_units=2,
                success_criteria="Out-of-sample result recorded, or an explicit statement that it could not be measured.",
                produces="validation record",
            ),
            PlanTask(
                "report",
                "Report the finding with its limitations",
                TaskOwner.L2_SUPERVISOR,
                depends_on=("validate",),
                success_criteria="A report that separates measured facts from interpretation.",
                produces="report",
            ),
        ),
        milestones=("Question agreed", "Evidence inventoried", "Result validated", "Report issued"),
        stop_conditions=STOP_CONDITIONS,
    )


def _strategy_plan() -> Plan:
    return Plan(
        kind=ObjectiveKind.STRATEGY_DEVELOPMENT,
        tasks=(
            PlanTask(
                "define_hypothesis",
                "State the edge the strategy claims and how it would be falsified",
                TaskOwner.L3_EXPERT,
                success_criteria="A falsifiable hypothesis with its data requirements.",
            ),
            PlanTask(
                "assemble_dataset",
                "Assemble a dataset with provenance and a recorded hash",
                TaskOwner.L4_WORKER,
                depends_on=("define_hypothesis",),
                budget_units=2,
                success_criteria="A dataset version with provenance and hash.",
                produces="dataset version",
            ),
            PlanTask(
                "backtest",
                "Run the candidate through the existing backtest path",
                TaskOwner.L4_WORKER,
                depends_on=("assemble_dataset",),
                budget_units=3,
                success_criteria="Cost-aware results, including drawdown.",
                produces="backtest record",
            ),
            PlanTask(
                "proof_gate",
                "Submit the candidate to the proof gate against the champion",
                TaskOwner.L3_EXPERT,
                depends_on=("backtest",),
                success_criteria="A gate decision with its failed gates listed.",
                produces="evaluation record",
            ),
            PlanTask(
                "champion_decision",
                "Decide whether the candidate may be promoted",
                TaskOwner.HUMAN,
                depends_on=("proof_gate",),
                requires_approval=True,
                success_criteria="Promotion only on statistical and operational proof.",
                produces="champion event or refusal",
            ),
        ),
        milestones=("Hypothesis stated", "Dataset assembled", "Backtest complete", "Gate decided"),
        stop_conditions=STOP_CONDITIONS,
        notes=("A challenger never replaces a champion because of a small backtest improvement.",),
    )


def _bot_plan() -> Plan:
    return Plan(
        kind=ObjectiveKind.BOT_IMPROVEMENT,
        tasks=(
            PlanTask(
                "read_bot",
                "Read the bot's configuration, strategy version and status",
                TaskOwner.L4_WORKER,
                success_criteria="The current configuration and its provenance.",
            ),
            PlanTask(
                "measure_history",
                "Measure the bot's recorded performance and data sufficiency",
                TaskOwner.L3_EXPERT,
                depends_on=("read_bot",),
                success_criteria="Metrics with sample sizes, or an explicit insufficient-history finding.",
                produces="measurement record",
            ),
            PlanTask(
                "propose_changes",
                "Propose configuration changes with the evidence behind each",
                TaskOwner.L3_EXPERT,
                depends_on=("measure_history",),
                success_criteria="Each proposal cites the measurement that motivates it.",
                produces="proposal set",
            ),
            PlanTask(
                "compare_candidate",
                "Compare the proposal against the current champion out of sample",
                TaskOwner.L4_WORKER,
                depends_on=("propose_changes",),
                budget_units=2,
                success_criteria="A candidate-versus-champion record.",
                produces="comparison record",
            ),
            PlanTask(
                "apply_change",
                "Apply the change to the bot",
                TaskOwner.HUMAN,
                depends_on=("compare_candidate",),
                requires_approval=True,
                success_criteria="An operator applies the change; Super Agent never does.",
                produces="configuration change",
            ),
        ),
        milestones=("Bot read", "History measured", "Proposal compared", "Change authorised"),
        stop_conditions=STOP_CONDITIONS,
        notes=("Super Agent prepares improvements; deployment always needs an operator.",),
    )


def _risk_plan() -> Plan:
    return Plan(
        kind=ObjectiveKind.RISK_REDUCTION,
        tasks=(
            PlanTask(
                "measure_exposure",
                "Measure current exposure, correlation and drawdown",
                TaskOwner.L3_EXPERT,
                success_criteria="Measured figures with their snapshot source.",
                produces="risk measurement",
            ),
            PlanTask(
                "identify_breaches",
                "Identify which limits are close to breach and why",
                TaskOwner.L3_EXPERT,
                depends_on=("measure_exposure",),
                success_criteria="Each limit with its observed and permitted value.",
                produces="breach analysis",
            ),
            PlanTask(
                "propose_reduction",
                "Propose reductions that keep the strategy's intent",
                TaskOwner.L3_EXPERT,
                depends_on=("identify_breaches",),
                success_criteria="Proposals sized against the measured exposure.",
                produces="proposal set",
            ),
            PlanTask(
                "apply_reduction",
                "Apply the reduction",
                TaskOwner.HUMAN,
                depends_on=("propose_reduction",),
                requires_approval=True,
                success_criteria="Applied by an operator through the existing controls.",
                produces="position change",
            ),
        ),
        milestones=("Exposure measured", "Breaches identified", "Reduction applied"),
        stop_conditions=STOP_CONDITIONS,
        notes=("Risk Guardian remains the authority; this plan only proposes.",),
    )


def _capital_plan(*, financial_target: bool) -> Plan:
    return Plan(
        kind=ObjectiveKind.CAPITAL_GROWTH,
        tasks=(
            PlanTask(
                "define_objective",
                "Record capital, target, horizon and drawdown tolerance",
                TaskOwner.L1_EXECUTIVE,
                success_criteria="Every input stated; nothing assumed silently.",
            ),
            PlanTask(
                "feasibility",
                "Compute the return the target requires and test it against evidence",
                TaskOwner.L3_EXPERT,
                depends_on=("define_objective",),
                success_criteria="A required-return figure with its assumptions and a verdict.",
                produces="feasibility report",
            ),
            PlanTask(
                "research_opportunities",
                "Survey markets that could carry that return at that risk",
                TaskOwner.L3_EXPERT,
                depends_on=("feasibility",),
                budget_units=3,
                success_criteria="Candidates named with the data that supports them.",
                produces="opportunity list",
            ),
            PlanTask(
                "strategy_candidates",
                "Develop or select strategies for the shortlisted markets",
                TaskOwner.L3_EXPERT,
                depends_on=("research_opportunities",),
                budget_units=3,
                success_criteria="Each candidate has a proof-gate result.",
                produces="candidate set",
            ),
            PlanTask(
                "risk_budget",
                "Set the per-trade and portfolio risk budget",
                TaskOwner.L2_SUPERVISOR,
                depends_on=("strategy_candidates",),
                requires_approval=True,
                success_criteria="Budgets approved by a human risk operator.",
                produces="risk budget",
            ),
            PlanTask(
                "paper_validation",
                "Validate on paper against the execution gateway",
                TaskOwner.L4_WORKER,
                depends_on=("risk_budget",),
                budget_units=5,
                success_criteria="Paper results recorded with their evidence.",
                produces="paper record",
            ),
            PlanTask(
                "review",
                "Review progress against milestones and stop if the evidence fails",
                TaskOwner.HUMAN,
                depends_on=("paper_validation",),
                requires_approval=True,
                success_criteria="A go/no-go decision recorded with reasons.",
                produces="review decision",
            ),
        ),
        milestones=(
            "Objective recorded",
            "Feasibility assessed",
            "Candidates proven or rejected",
            "Paper validation complete",
            "Go/no-go decided",
        ),
        stop_conditions=STOP_CONDITIONS
        + ("The required return exceeds what any evidence-backed strategy in the platform has achieved.",),
        notes=(
            "A financial target is an objective, not a promise. Feasibility is reported before any work starts."
            if financial_target
            else "No financial target was supplied, so no return is implied.",
        ),
    )
