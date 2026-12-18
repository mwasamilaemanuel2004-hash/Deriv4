"""Objective lifecycle: plan, record, approve, cancel.

States are authorisation states, not execution states. There is no autonomous
executor in this release: a task is a record of agreed work with its evidence
criteria, and a human or a future worker starts it. The API says so in
``executor`` rather than implying that something ran.

Transition rules:

* ``planned`` / ``awaiting_approval`` may be approved (by a human with
  ``governance.operate``) or cancelled by the owner;
* ``approved`` may only be cancelled;
* ``cancelled`` is terminal.

Approval is recorded with the approver, so an objective can never claim an
authorisation nobody gave.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from sqlalchemy.orm import Session

from app.models import SuperAgentObjective
from app.super_agent.feasibility import Assumptions, Edge, FeasibilityReport, assess
from app.super_agent.planning import ObjectiveKind, Plan, build_plan, classify

EXECUTOR = "none"
EXECUTOR_NOTE = (
    "No autonomous executor runs these tasks in this release. An objective records what was agreed, "
    "who owns each task and what would prove it finished."
)


class ObjectiveStatus(StrEnum):
    PLANNED = "planned"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    CANCELLED = "cancelled"


class ObjectiveError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class FinancialTarget:
    capital: Decimal
    target: Decimal
    months: int
    monthly_cost_bps: Decimal = Decimal("0")
    drawdown_tolerance_pct: Decimal | None = None

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> FinancialTarget:
        try:
            capital = Decimal(str(data.get("capital", "0")))
            target = Decimal(str(data.get("target", "0")))
            months = int(str(data.get("months", "0")))
            cost = Decimal(str(data.get("monthly_cost_bps", "0")))
            tolerance_raw = data.get("drawdown_tolerance_pct")
            tolerance = None if tolerance_raw in (None, "") else Decimal(str(tolerance_raw))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ObjectiveError("invalid_target", "The financial target is not numeric.") from exc
        return cls(
            capital=capital,
            target=target,
            months=months,
            monthly_cost_bps=cost,
            drawdown_tolerance_pct=tolerance,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "capital": str(self.capital),
            "target": str(self.target),
            "months": self.months,
            "monthly_cost_bps": str(self.monthly_cost_bps),
            "drawdown_tolerance_pct": (
                None if self.drawdown_tolerance_pct is None else str(self.drawdown_tolerance_pct)
            ),
        }


def _now() -> datetime:
    return datetime.now(UTC)


def plan_for(goal: str, *, target: FinancialTarget | None) -> tuple[ObjectiveKind, Plan]:
    kind = ObjectiveKind.CAPITAL_GROWTH if target is not None else classify(goal)
    return kind, build_plan(kind, financial_target=target is not None)


def feasibility_for(target: FinancialTarget | None, edge: Edge | None = None) -> FeasibilityReport | None:
    if target is None:
        return None
    return assess(
        capital=target.capital,
        target=target.target,
        months=target.months,
        assumptions=Assumptions(
            monthly_cost_bps=target.monthly_cost_bps,
            drawdown_tolerance_pct=target.drawdown_tolerance_pct,
        ),
        edge=edge,
    )


def create_objective(
    session: Session,
    *,
    user_id: int,
    mode: str,
    goal: str,
    target: dict[str, object] | None = None,
    now: datetime | None = None,
) -> SuperAgentObjective:
    goal = goal.strip()
    if not goal:
        raise ObjectiveError("empty_goal", "An objective needs a goal.")
    if len(goal) > 2000:
        raise ObjectiveError("goal_too_long", "An objective must be 2000 characters or fewer.")

    financial: FinancialTarget | None = None
    if target:
        financial = FinancialTarget.from_dict(target)
        if financial.capital <= 0 or financial.target <= 0 or financial.months <= 0:
            raise ObjectiveError("invalid_target", "Capital, target and horizon must all be positive.")

    kind, plan = plan_for(goal, target=financial)
    feasibility = feasibility_for(financial)

    status = (
        ObjectiveStatus.AWAITING_APPROVAL.value if plan.approvals_required else ObjectiveStatus.PLANNED.value
    )
    objective = SuperAgentObjective(
        user_id=user_id,
        mode=mode,
        kind=kind.value,
        goal=goal,
        status=status,
        financial_target={} if financial is None else financial.as_dict(),
        plan=plan.as_dict(),
        feasibility={} if feasibility is None else feasibility.as_dict(),
        evidence={"executor": EXECUTOR, "executor_note": EXECUTOR_NOTE},
        approval_required=bool(plan.approvals_required),
        created_at=now or _now(),
        updated_at=now or _now(),
    )
    session.add(objective)
    session.flush()
    return objective


def approve_objective(
    session: Session,
    objective: SuperAgentObjective,
    *,
    approver_id: int,
    now: datetime | None = None,
) -> SuperAgentObjective:
    if objective.status == ObjectiveStatus.CANCELLED.value:
        raise ObjectiveError("cancelled", "A cancelled objective cannot be approved.")
    if objective.status == ObjectiveStatus.APPROVED.value:
        raise ObjectiveError("already_approved", "The objective is already approved.")
    if objective.user_id == approver_id:
        raise ObjectiveError(
            "self_approval",
            "The owner of an objective cannot approve it; approval needs a second person.",
        )
    objective.status = ObjectiveStatus.APPROVED.value
    objective.approved_by = approver_id
    objective.approved_at = now or _now()
    objective.updated_at = now or _now()
    session.flush()
    return objective


def cancel_objective(
    session: Session,
    objective: SuperAgentObjective,
    *,
    actor_id: int,
    now: datetime | None = None,
) -> SuperAgentObjective:
    if objective.status == ObjectiveStatus.CANCELLED.value:
        raise ObjectiveError("already_cancelled", "The objective is already cancelled.")
    objective.status = ObjectiveStatus.CANCELLED.value
    objective.cancelled_at = now or _now()
    objective.updated_at = now or _now()
    session.flush()
    return objective


def as_dict(objective: SuperAgentObjective) -> dict[str, object]:
    return {
        "id": objective.id,
        "user_id": objective.user_id,
        "mode": objective.mode,
        "kind": objective.kind,
        "goal": objective.goal,
        "status": objective.status,
        "financial_target": objective.financial_target,
        "plan": objective.plan,
        "feasibility": objective.feasibility,
        "evidence": objective.evidence,
        "approval_required": objective.approval_required,
        "approved_by": objective.approved_by,
        "approved_at": None if objective.approved_at is None else objective.approved_at.isoformat(),
        "cancelled_at": None if objective.cancelled_at is None else objective.cancelled_at.isoformat(),
        "created_at": objective.created_at.isoformat(),
    }
