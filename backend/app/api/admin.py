"""Administration: users, roles and a lost-factor reset.

Every route requires ``admin.users``. The ``admin`` role holds every permission
the system defines, so an administrator can reach every other workspace as well;
these routes are the ones only an administrator can reach.

Two guards matter more than the rest:

* An administrator cannot remove their own administrative role. A single
  mis-click would otherwise lock the last administrator out of user management.
* Resetting a second factor is a recovery action, not a bypass: it removes the
  enrolment so the user can enrol again, and it is audited with the actor.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Role, User, UserRole
from app.security import mfa, step_up
from app.security.audit import record_audit
from app.security.rbac import (
    PERMISSION_DESCRIPTIONS,
    require_permission,
    user_permissions,
    user_role_names,
)

router = APIRouter(prefix="/api/admin", tags=["admin"])

AdminUser = Annotated[User, Depends(require_permission("admin.users"))]
Db = Annotated[Session, Depends(get_db)]


class UserAdminOut(BaseModel):
    id: int
    email: str
    roles: list[str]
    permission_count: int
    mfa_verified: bool
    recovery_codes_remaining: int


class RolesIn(BaseModel):
    roles: list[str] = Field(min_length=1, max_length=8)


class RoleOut(BaseModel):
    name: str
    description: str
    permissions: list[str]


class ResetOut(BaseModel):
    user_id: int
    mfa_removed: bool
    note: str


def _describe(db: Session, user: User) -> UserAdminOut:
    status = mfa.get_mfa_status(db, user.id)
    return UserAdminOut(
        id=user.id,
        email=user.email,
        roles=sorted(user_role_names(db, user.id)),
        permission_count=len(user_permissions(db, user.id)),
        mfa_verified=status.verified,
        recovery_codes_remaining=status.recovery_codes_remaining,
    )


@router.get("/users", response_model=list[UserAdminOut])
def list_users(admin: AdminUser, db: Db) -> list[UserAdminOut]:
    users = db.scalars(select(User).order_by(User.id)).all()
    return [_describe(db, user) for user in users]


@router.get("/roles", response_model=list[RoleOut])
def list_roles(admin: AdminUser, db: Db) -> list[RoleOut]:
    roles = db.scalars(select(Role).order_by(Role.name)).all()
    described: list[RoleOut] = []
    for role in roles:
        keys = {permission.key for permission in role.permissions}
        if role.name == "admin":
            # The administrator holds every permission the system defines, even one
            # added after this role row was created.
            keys |= set(PERMISSION_DESCRIPTIONS)
        described.append(RoleOut(name=role.name, description=role.description, permissions=sorted(keys)))
    return described


@router.put("/users/{user_id}/roles", response_model=UserAdminOut)
def set_roles(user_id: int, body: RolesIn, admin: AdminUser, db: Db, request: Request) -> UserAdminOut:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Unknown user.")
    requested = sorted(set(body.roles))
    roles = db.scalars(select(Role).where(Role.name.in_(requested))).all()
    known = {role.name for role in roles}
    unknown = sorted(set(requested) - known)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown role: {', '.join(unknown)}.")

    step_up.require(db, admin, action="changing roles")

    if target.id == admin.id and "admin" not in known:
        raise HTTPException(
            status_code=409,
            detail="You cannot remove your own administrative role.",
        )

    before = sorted(user_role_names(db, target.id))
    db.execute(delete(UserRole).where(UserRole.user_id == target.id))
    for role in roles:
        db.add(UserRole(user_id=target.id, role_id=role.id, granted_by=admin.id))
    db.commit()
    record_audit(
        action="admin.roles.update",
        actor_user_id=admin.id,
        resource_type="user",
        resource_id=target.id,
        detail={"before": before, "after": requested},
        request=request,
    )
    db.refresh(target)
    return _describe(db, target)


@router.post("/users/{user_id}/mfa/reset", response_model=ResetOut)
def reset_mfa(user_id: int, admin: AdminUser, db: Db, request: Request) -> ResetOut:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="Unknown user.")
    removed = mfa.reset_for_user(db, target.id)
    record_audit(
        action="admin.mfa.reset",
        actor_user_id=admin.id,
        resource_type="user",
        resource_id=target.id,
        detail={"removed": removed},
        request=request,
    )
    return ResetOut(
        user_id=target.id,
        mfa_removed=removed,
        note=(
            "The second factor was removed. The user signs in with a password until they "
            "enrol again, so tell them to enrol immediately."
            if removed
            else "That account had no second factor."
        ),
    )
