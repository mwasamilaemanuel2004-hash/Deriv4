"""Role-based access control.

Roles are seeded from :data:`ROLE_PERMISSIONS` on startup. A user with no
explicit role assignment is treated as :data:`DEFAULT_ROLE`, which keeps
accounts created by earlier releases working without a data migration.
"""

from collections.abc import Callable

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Permission, Role, User, UserRole
from app.security.tokens import get_current_user

DEFAULT_ROLE = "trader"

PERMISSION_DESCRIPTIONS: dict[str, str] = {
    "account.read": "Read the connected broker account",
    "account.write": "Connect or disconnect a broker account",
    "trade.read": "Read trades and contract history",
    "trade.write": "Submit demo orders",
    "trade.live": "Submit live (real funds) orders",
    "agents.read": "Read agent configuration and runs",
    "agents.write": "Change agent configuration",
    "strategy.write": "Create and version strategies",
    "bot.write": "Create and control bots",
    "system.read": "Read system health and integration status",
    "system.operate": "Change system-wide operational settings",
    "audit.read": "Read the audit trail",
    "quantum.read": "Read quantum providers, experiments and research results",
    "quantum.operate": "Run quantum experiments, benchmarks and pattern discovery",
    "research.read": "Read behaviour profiles, backtest reports, labs and risk measurements",
    "research.operate": "Run backtests, build behaviour profiles and execute lab cycles",
    "intelligence.read": "Read research tasks, evaluations, champions and drift",
    "intelligence.operate": "Run director surveys and queue strategy evaluations",
    "governance.read": "Read incidents, execution modes and authorizations",
    "governance.operate": "Acknowledge incidents, change modes and trigger the emergency stop",
    "super_agent.read": "Read Super Agent modes, objectives and bot reviews",
    "super_agent.operate": "Create objectives and review bots through Super Agent",
    "admin.users": "Manage users and roles",
}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "admin": set(PERMISSION_DESCRIPTIONS),
    "trader": {
        "account.read",
        "account.write",
        "trade.read",
        "trade.write",
        "agents.read",
        "agents.write",
        "system.read",
        "quantum.read",
        "research.read",
        "intelligence.read",
        "governance.read",
        "super_agent.read",
        "super_agent.operate",
    },
    "viewer": {
        "account.read",
        "trade.read",
        "agents.read",
        "system.read",
        "quantum.read",
        "research.read",
        "intelligence.read",
        "governance.read",
        "super_agent.read",
    },
    "risk_operator": {
        "account.read",
        "trade.read",
        "system.read",
        "audit.read",
        "quantum.read",
        "research.read",
        "intelligence.read",
        "intelligence.operate",
        "governance.read",
        "governance.operate",
    },
    "researcher": {
        "account.read",
        "trade.read",
        "system.read",
        "quantum.read",
        "quantum.operate",
        "research.read",
        "research.operate",
        "intelligence.read",
        "intelligence.operate",
        "governance.read",
        "super_agent.read",
        "super_agent.operate",
    },
}


def ensure_default_roles(db: Session) -> None:
    """Idempotently create the built-in permissions and roles."""

    existing_permissions = {permission.key: permission for permission in db.scalars(select(Permission))}
    for key, description in PERMISSION_DESCRIPTIONS.items():
        if key not in existing_permissions:
            permission = Permission(key=key, description=description)
            db.add(permission)
            existing_permissions[key] = permission
    db.flush()

    existing_roles = {role.name: role for role in db.scalars(select(Role))}
    for name, keys in ROLE_PERMISSIONS.items():
        role = existing_roles.get(name)
        if role is None:
            role = Role(name=name, description=f"Built-in {name} role")
            db.add(role)
            existing_roles[name] = role
        current = {permission.key for permission in role.permissions}
        for key in sorted(keys - current):
            role.permissions.append(existing_permissions[key])
    db.commit()


def assign_role(db: Session, user_id: int, role_name: str, granted_by: int | None = None) -> None:
    role = db.scalar(select(Role).where(Role.name == role_name))
    if role is None:
        raise ValueError(f"Unknown role: {role_name}")
    exists = db.scalar(select(UserRole.id).where(UserRole.user_id == user_id, UserRole.role_id == role.id))
    if exists is None:
        db.add(UserRole(user_id=user_id, role_id=role.id, granted_by=granted_by))


def user_role_names(db: Session, user_id: int) -> set[str]:
    names = set(
        db.scalars(
            select(Role.name).join(UserRole, UserRole.role_id == Role.id).where(UserRole.user_id == user_id)
        )
    )
    return names or {DEFAULT_ROLE}


def user_permissions(db: Session, user_id: int) -> set[str]:
    roles = user_role_names(db, user_id)
    permissions: set[str] = set()
    for name in roles:
        permissions |= ROLE_PERMISSIONS.get(name, set())
    return permissions


def has_permission(db: Session, user: User, permission: str) -> bool:
    return permission in user_permissions(db, user.id)


def require_permission(*required: str) -> Callable[..., User]:
    """Dependency factory. Every listed permission must be present."""

    def dependency(
        user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        granted = user_permissions(db, user.id)
        missing = [permission for permission in required if permission not in granted]
        if missing:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Missing required permission: {', '.join(sorted(missing))}.",
            )
        return user

    return dependency
