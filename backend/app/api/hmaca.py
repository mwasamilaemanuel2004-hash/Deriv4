"""The HMACA registry, the capability view, delegation and supervised recovery.

The listing runs the probes on every request, so a team's status is the state of
the code at the moment of the call rather than a claim made once. Delegation
takes a plan name, never free text: the plans are fixed in
``app.orchestration.supervisor``, so a caller cannot invent an assignment.

``/capabilities`` is the same inspection seen through the directive's seventeen
fields, each labelled with its source. ``/recovery`` is the only route here that
writes, and it can only run the repairs listed in
:data:`app.workers.recovery.ALLOWED`.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.hmaca import capability, discovery
from app.models import AgentTaskRun, User
from app.orchestration import supervisor as delegation
from app.security.rbac import require_permission
from app.workers import recovery

router = APIRouter(prefix="/api/hmaca", tags=["hmaca"])

RegistryReader = Annotated[User, Depends(require_permission("system.read"))]
AgentOperator = Annotated[User, Depends(require_permission("agents.write"))]
SystemOperator = Annotated[User, Depends(require_permission("system.operate"))]
DbSession = Annotated[Session, Depends(get_db)]

PlanName = Literal["market_review", "risk_view", "research_review"]


class TeamEnvelope(BaseModel):
    generated_at: str
    counts: dict[str, int]
    teams: list[dict[str, object]]
    findings: list[dict[str, object]]
    note: str


class CapabilityEnvelope(BaseModel):
    generated_at: str
    counts: dict[str, int]
    teams: list[dict[str, object]]
    note: str


class RecoveryIn(BaseModel):
    """An explicit action list. Empty means every allowlisted repair."""

    actions: list[str] = []


class DelegateIn(BaseModel):
    plan: PlanName
    symbol: str


class DelegateOut(BaseModel):
    supervisor: str
    objective: str
    tasks: list[dict[str, object]]
    refusals: list[dict[str, object]]
    note: str
    executed: bool


class ObjectiveDelegateIn(BaseModel):
    objective: str = Field(min_length=8, max_length=500)
    symbol: str = Field(min_length=1, max_length=64)


def _plan(name: PlanName, symbol: str) -> delegation.TeamPlan:
    if name == "market_review":
        return delegation.plan_market_review(symbol)
    if name == "risk_view":
        return delegation.plan_risk_view(symbol)
    return delegation.plan_research_review(symbol)


@router.get("/teams", response_model=TeamEnvelope)
def teams(_: RegistryReader) -> TeamEnvelope:
    report = discovery.inspect()
    payload = report.as_dict()
    return TeamEnvelope(**payload)  # type: ignore[arg-type]


@router.get("/teams/{team_id}", response_model=dict[str, object])
def team(team_id: str, _: RegistryReader) -> dict[str, object]:
    report = discovery.team_report(team_id)
    if report is None:
        raise HTTPException(status_code=404, detail=f"unknown team: {team_id}")
    return report.as_dict()


@router.get("/capabilities", response_model=CapabilityEnvelope)
def capabilities(_: RegistryReader) -> CapabilityEnvelope:
    report = capability.build()
    return CapabilityEnvelope(**report.as_dict())  # type: ignore[arg-type]


@router.get("/capabilities/{team_id}", response_model=dict[str, object])
def team_capability(team_id: str, _: RegistryReader) -> dict[str, object]:
    found = capability.team_capability(team_id)
    if found is None:
        raise HTTPException(status_code=404, detail=f"unknown team: {team_id}")
    return found.as_dict()


@router.post("/recovery/assess", response_model=dict[str, object])
def recovery_assessment(db: DbSession, _: RegistryReader) -> dict[str, object]:
    return recovery.assess(db).as_dict()


@router.post("/recovery/apply", response_model=dict[str, object])
def recovery_apply(body: RecoveryIn, db: DbSession, actor: SystemOperator) -> dict[str, object]:
    try:
        report = recovery.apply(
            db,
            actions=tuple(body.actions) or None,
            actor_user_id=actor.id,
        )
    except recovery.RecoveryRefused as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return report.as_dict()


@router.post("/delegate", response_model=DelegateOut)
def delegate(body: DelegateIn, actor: AgentOperator) -> DelegateOut:
    plan = _plan(body.plan, body.symbol)
    try:
        run = delegation.Supervisor(plan.supervisor).delegate(
            plan,
            actor_user_id=actor.id,
        )
    except delegation.DelegationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return DelegateOut(**run.as_dict())  # type: ignore[arg-type]


@router.post("/delegate/objective", response_model=dict[str, object])
def delegate_objective(body: ObjectiveDelegateIn, actor: AgentOperator) -> dict[str, object]:
    """Decompose one objective across the existing bounded supervisor chains."""
    try:
        report = delegation.delegate_objective(
            body.objective,
            body.symbol,
            actor_user_id=actor.id,
        )
    except delegation.DelegationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return report.as_dict()


@router.get("/traces/{correlation_id}", response_model=dict[str, object])
def coordinated_trace(
    correlation_id: str,
    db: DbSession,
    actor: RegistryReader,
) -> dict[str, object]:
    """Return only the requesting user's durable tasks for one parent trace."""
    if len(correlation_id) != 32 or any(
        character not in "0123456789abcdef" for character in correlation_id.lower()
    ):
        raise HTTPException(status_code=422, detail="invalid correlation ID")

    runs = (
        db.query(AgentTaskRun)
        .filter(
            AgentTaskRun.correlation_id == correlation_id.lower(),
            AgentTaskRun.user_id == actor.id,
        )
        .order_by(AgentTaskRun.started_at.asc(), AgentTaskRun.id.asc())
        .limit(101)
        .all()
    )
    if not runs:
        raise HTTPException(status_code=404, detail="trace not found")

    return {
        "correlation_id": correlation_id.lower(),
        "task_count": min(len(runs), 100),
        "truncated": len(runs) > 100,
        "tasks": [
            {
                "task_key": run.task_key,
                "agent_id": run.agent_id,
                "objective": run.objective,
                "status": run.status,
                "step_count": run.step_count,
                "steps": run.steps,
                "error": run.error,
                "started_at": run.started_at.isoformat(),
                "finished_at": run.finished_at.isoformat() if run.finished_at else None,
            }
            for run in runs[:100]
        ],
    }
