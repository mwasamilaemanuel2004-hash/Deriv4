"""The capability registry and its activation gate.

Reading is open to anyone with ``system.read``: a verified skill is meant to be
reusable by Mother Brain, HMACA teams, Buddy and the backtesting department, and
requiring a separate grant per reader would push them to keep private copies.

Writing is not. ``activate`` and ``revoke`` require ``system.operate``, which in
this build only the admin role holds, and the gate refuses an owner approving its
own capability, a market the skill is not declared compatible with, a
``DATA_REQUIRED`` or ``UNAVAILABLE`` skill, and every request for live scope.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.capabilities import activation
from app.capabilities.contracts import ActivationRefused
from app.database import get_db
from app.models import CapabilityActivation, User
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/capabilities", tags=["capabilities"])

RegistryReader = Annotated[User, Depends(require_permission("system.read"))]
SystemOperator = Annotated[User, Depends(require_permission("system.operate"))]
DbSession = Annotated[Session, Depends(get_db)]


class ActivationIn(BaseModel):
    market: str = Field(min_length=1, max_length=16)
    scope: str = Field(default="read", min_length=1, max_length=16)
    note: str = Field(default="", max_length=500)


class RevocationIn(BaseModel):
    market: str = Field(min_length=1, max_length=16)
    scope: str = Field(default="read", min_length=1, max_length=16)


def _row(activation_row: CapabilityActivation) -> dict[str, object]:
    return {
        "id": activation_row.id,
        "skill_id": activation_row.skill_id,
        "skill_version": activation_row.skill_version,
        "market": activation_row.market,
        "scope": activation_row.scope,
        "approver_user_id": activation_row.approver_user_id,
        "note": activation_row.note,
        "approved_at": activation_row.approved_at.isoformat(),
        "revoked_at": activation_row.revoked_at.isoformat() if activation_row.revoked_at else None,
        "revoked_by_user_id": activation_row.revoked_by_user_id,
    }


@router.get("", response_model=dict[str, object])
def capability_report(db: DbSession, _: RegistryReader) -> dict[str, object]:
    return activation.report(db).as_dict()


@router.get("/activations", response_model=list[dict[str, object]])
def activation_history(db: DbSession, _: RegistryReader) -> list[dict[str, object]]:
    rows = db.scalars(select(CapabilityActivation).order_by(CapabilityActivation.approved_at.desc())).all()
    return [_row(row) for row in rows]


@router.get("/{skill_id}", response_model=dict[str, object])
def one_skill(skill_id: str, db: DbSession, _: RegistryReader) -> dict[str, object]:
    for report in activation.report(db).skills:
        if report.skill.skill_id == skill_id:
            return report.as_dict()
    raise HTTPException(status_code=404, detail=f"unknown skill: {skill_id}")


@router.post("/{skill_id}/activate", response_model=dict[str, object])
def activate(skill_id: str, body: ActivationIn, db: DbSession, actor: SystemOperator) -> dict[str, object]:
    try:
        row = activation.approve(
            db,
            skill_id=skill_id,
            market=body.market,
            scope=body.scope,
            approver_user_id=actor.id,
            note=body.note,
        )
    except ActivationRefused as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _row(row)


@router.post("/{skill_id}/revoke", response_model=dict[str, object])
def revoke(skill_id: str, body: RevocationIn, db: DbSession, actor: SystemOperator) -> dict[str, object]:
    try:
        row = activation.revoke(
            db,
            skill_id=skill_id,
            market=body.market,
            scope=body.scope,
            actor_user_id=actor.id,
        )
    except ActivationRefused as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _row(row)
