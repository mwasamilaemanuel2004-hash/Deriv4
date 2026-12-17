"""The HMACA registry, and delegation through a supervisor.

The listing runs the probes on every request, so a team's status is the state of
the code at the moment of the call rather than a claim made once. Delegation
takes a plan name, never free text: the plans are fixed in
``app.orchestration.supervisor``, so a caller cannot invent an assignment.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.hmaca import discovery
from app.models import User
from app.orchestration import supervisor as delegation
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/hmaca", tags=["hmaca"])

RegistryReader = Annotated[User, Depends(require_permission("system.read"))]
AgentOperator = Annotated[User, Depends(require_permission("agents.write"))]

PlanName = Literal["market_review", "risk_view", "research_review"]


class TeamEnvelope(BaseModel):
    generated_at: str
    counts: dict[str, int]
    teams: list[dict[str, object]]
    findings: list[dict[str, object]]
    note: str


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


@router.post("/delegate", response_model=DelegateOut)
def delegate(body: DelegateIn, _: AgentOperator) -> DelegateOut:
    plan = _plan(body.plan, body.symbol)
    try:
        run = delegation.Supervisor(plan.supervisor).delegate(plan)
    except delegation.DelegationError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return DelegateOut(**run.as_dict())  # type: ignore[arg-type]
