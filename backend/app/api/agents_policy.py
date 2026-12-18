"""Agent policy API: what each agent may do, and a way to judge a proposal.

This is a read-and-judge surface. There is no route that executes anything, and
a verdict never carries execution permission.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User
from app.orchestration import agent_policy
from app.provenance.contracts import DataCategory
from app.security.tokens import get_current_user

router = APIRouter(prefix="/api/agents", tags=["agents"])

CurrentUser = Annotated[User, Depends(get_current_user)]
Db = Annotated[Session, Depends(get_db)]


class ProposalIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=64)
    tool: agent_policy.Tool
    symbol: str = Field(min_length=1, max_length=32)
    rationale: str = Field(min_length=0, max_length=2000)
    dataset: DataCategory | None = None
    notional: Decimal | None = None


@router.get("/policies")
def list_policies(user: CurrentUser) -> dict[str, object]:
    return {
        "policies": list(agent_policy.catalog()),
        "note": "A policy grants tools and datasets. None of them grants execution; "
        "sizing belongs to Hard Risk and every order proposal needs a human.",
    }


@router.get("/policies/{agent_id}")
def get_policy(agent_id: str, user: CurrentUser) -> dict[str, object]:
    policy = agent_policy.policy_for(agent_id)
    if policy is None:
        raise HTTPException(status_code=404, detail=f"unknown agent: {agent_id}")
    return policy.as_dict()


@router.post("/proposals")
def judge_proposal(payload: ProposalIn, user: CurrentUser, db: Db) -> dict[str, object]:
    policy = agent_policy.policy_for(payload.agent_id)
    if policy is None:
        raise HTTPException(status_code=404, detail=f"unknown agent: {payload.agent_id}")
    proposal = agent_policy.Proposal(
        agent_id=payload.agent_id,
        tool=payload.tool,
        symbol=payload.symbol,
        rationale=payload.rationale,
        dataset=payload.dataset,
        notional=payload.notional,
    )
    verdict = agent_policy.enforce(policy, proposal, db=db, actor_user_id=user.id)
    return {"agent_id": policy.agent_id, **verdict.as_dict()}
