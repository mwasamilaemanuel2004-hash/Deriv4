"""Risk profile management and risk visibility.

Profiles are append-only: an update is a new version, never a rewrite. Every write is audited, every read is scoped to
the authenticated user, and no request can loosen a global hard limit because the merge only ever takes the stricter
value. Nothing here can place an order; submission is the gateway's job.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.execution import exposure as exposure_module
from app.execution.risk_gate import ACCOUNT_STATE_TTL, RiskGateError, account_state, instrument_state
from app.models import PortfolioSnapshot, RiskDecisionRecord, RiskProfile, TradingAccount, User
from app.orchestration.risk_guardian import RiskLimits
from app.orchestration.risk_profiles import (
    ACCOUNT,
    ACCOUNT_STRATEGY,
    STRATEGY,
    USER,
    EffectiveProfile,
    RiskProfileError,
    effective_profile,
    history,
    limits_from,
    owner_key,
    write_profile,
)
from app.security.audit import record_audit
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/risk", tags=["risk"])

Reader = Annotated[User, Depends(require_permission("trade.read"))]
Writer = Annotated[User, Depends(require_permission("trade.write"))]
AccountWriter = Annotated[User, Depends(require_permission("account.write"))]
DbSession = Annotated[Session, Depends(get_db)]

OWNER_SCOPES = (USER, ACCOUNT, STRATEGY, ACCOUNT_STRATEGY)


class ProfileCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: str
    parameters: dict[str, Any]
    reason: str = Field(default="", max_length=256)
    account_id: int | None = None
    strategy_key: str | None = Field(default=None, max_length=48)
    venue: str | None = Field(default=None, max_length=32)
    environment: str = Field(default="live", pattern="^(live|demo|sandbox|paper)$")
    enabled: bool = True
    approval_state: str = Field(default="approved", pattern="^(approved|pending)$")
    effective_from: datetime | None = None
    effective_until: datetime | None = None


def _owned_account(db: Session, user_id: int, account_id: int) -> TradingAccount:
    account = db.get(TradingAccount, account_id)
    if account is None or account.user_id != user_id:
        raise HTTPException(
            status_code=404, detail={"code": "account_not_found", "message": "no such account"}
        )
    return account


def _owned_profile(db: Session, user_id: int, profile_id: int) -> RiskProfile:
    row = db.get(RiskProfile, profile_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(
            status_code=404, detail={"code": "profile_not_found", "message": "no such risk profile"}
        )
    return row


def _profile_payload(row: RiskProfile) -> dict[str, object]:
    return {
        "id": row.id,
        "scope": row.scope,
        "owner_key": row.owner_key,
        "version": row.version,
        "enabled": row.enabled,
        "approval_state": row.approval_state,
        "parameters": dict(row.parameters or {}),
        "account_id": row.account_id,
        "strategy_key": row.strategy_key,
        "venue": row.venue,
        "environment": row.environment,
        "effective_from": None if row.effective_from is None else row.effective_from.isoformat(),
        "effective_until": None if row.effective_until is None else row.effective_until.isoformat(),
        "change_reason": row.change_reason,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat(),
    }


def _limits_payload(limits: RiskLimits) -> dict[str, object]:
    return {
        name: (None if value is None else str(value))
        for name, value in (
            ("max_drawdown_pct", limits.max_drawdown_pct),
            ("daily_loss_limit", limits.daily_loss_limit),
            ("weekly_loss_limit", limits.weekly_loss_limit),
            ("max_consecutive_losses", limits.max_consecutive_losses),
            ("max_exposure_pct", limits.max_exposure_pct),
            ("max_position_size_pct", limits.max_position_size_pct),
            ("max_correlated_exposure_pct", limits.max_correlated_exposure_pct),
            ("max_var_pct", limits.max_var_pct),
            ("max_concentration_hhi", limits.max_concentration_hhi),
            ("max_execution_failure_rate", limits.max_execution_failure_rate),
            ("max_notional", limits.max_notional),
            ("max_open_positions", limits.max_open_positions),
            ("max_daily_trades", limits.max_daily_trades),
            ("allow_new_positions", limits.allow_new_positions),
        )
    }


def _effective_payload(profile: EffectiveProfile, hard: RiskLimits) -> dict[str, object]:
    return {
        "parameters": dict(profile.parameters),
        "versions": dict(profile.versions),
        "sources": list(profile.sources),
        "limits": _limits_payload(limits_from(profile, hard)),
        "precedence": [
            "GLOBAL hard limits",
            "USER default",
            "ACCOUNT",
            "STRATEGY",
            "ACCOUNT+STRATEGY",
        ],
        "explanation": (
            "Each layer can only tighten: numeric limits take the smaller value, flags are ANDed, counts take the "
            "smaller value. A profile with no value for a field never loosens a stricter layer."
        ),
    }


def _scope_guard(body: ProfileCreate, user: User) -> None:
    if body.scope not in OWNER_SCOPES:
        raise HTTPException(
            status_code=422,
            detail={"code": "invalid_scope", "message": f"scope must be one of {OWNER_SCOPES}"},
        )
    if body.scope in (ACCOUNT, ACCOUNT_STRATEGY) and body.account_id is None:
        raise HTTPException(
            status_code=422, detail={"code": "account_required", "message": "that scope needs account_id"}
        )
    if body.scope in (STRATEGY, ACCOUNT_STRATEGY) and not body.strategy_key:
        raise HTTPException(
            status_code=422, detail={"code": "strategy_required", "message": "that scope needs strategy_key"}
        )


def _would_weaken(profile: EffectiveProfile, hard: RiskLimits, parameters: dict[str, object]) -> list[str]:
    """Defence in depth: the merge cannot loosen a limit, so this only fires if that invariant is ever broken."""
    merged = limits_from(profile, hard)
    candidate = limits_from(
        EffectiveProfile(parameters={**profile.parameters, **parameters}, versions={}), hard
    )
    weakened: list[str] = []
    for name in (
        "max_drawdown_pct",
        "daily_loss_limit",
        "weekly_loss_limit",
        "max_exposure_pct",
        "max_position_size_pct",
        "max_correlated_exposure_pct",
        "max_var_pct",
        "max_concentration_hhi",
        "max_execution_failure_rate",
        "max_notional",
    ):
        current, proposed = getattr(merged, name), getattr(candidate, name)
        if current is not None and proposed is not None and proposed > current:
            weakened.append(name)
    for name in ("max_consecutive_losses", "max_open_positions", "max_daily_trades"):
        current, proposed = getattr(merged, name), getattr(candidate, name)
        if current is not None and proposed is not None and proposed > current:
            weakened.append(name)
    if merged.allow_new_positions is False and candidate.allow_new_positions is True:
        weakened.append("allow_new_positions")
    return weakened


@router.get("/limits")
def global_limits(user: Reader) -> dict[str, object]:
    """The hard limits every profile is folded into. Read-only for everyone; not editable through this API."""
    hard = RiskLimits()
    return {"hard_limits": _limits_payload(hard), "editable": False}


@router.get("/profiles")
def list_profiles(
    user: Reader,
    db: DbSession,
    scope: str | None = None,
    account_id: int | None = None,
    strategy_key: str | None = None,
    environment: str | None = None,
) -> dict[str, object]:
    query = select(RiskProfile).where(RiskProfile.user_id == user.id)
    if scope:
        query = query.where(RiskProfile.scope == scope)
    if account_id is not None:
        _owned_account(db, user.id, account_id)
        query = query.where(RiskProfile.account_id == account_id)
    if strategy_key:
        query = query.where(RiskProfile.strategy_key == strategy_key)
    if environment:
        query = query.where(RiskProfile.environment == environment)
    rows = list(db.execute(query.order_by(RiskProfile.owner_key, RiskProfile.version.desc())).scalars())
    latest: dict[str, RiskProfile] = {}
    for row in rows:
        latest.setdefault(row.owner_key, row)
    return {
        "profiles": [_profile_payload(row) for row in latest.values()],
        "versions": sum(1 for _ in rows),
    }


@router.get("/effective")
def read_effective(
    user: Reader,
    db: DbSession,
    account_id: int,
    strategy_key: str,
    venue: str,
    environment: str = Query(default="live", pattern="^(live|demo|sandbox|paper)$"),
) -> dict[str, object]:
    _owned_account(db, user.id, account_id)
    profile = effective_profile(
        db,
        user_id=user.id,
        account_id=account_id,
        strategy_key=strategy_key,
        venue=venue,
        environment=environment,
    )
    return {
        "account_id": account_id,
        "strategy_key": strategy_key,
        "venue": venue,
        "environment": environment,
        **_effective_payload(profile, RiskLimits()),
    }


@router.post("/profiles", status_code=201)
def create_profile(
    body: ProfileCreate, user: AccountWriter, db: DbSession, request: Request
) -> dict[str, object]:
    _scope_guard(body, user)
    if body.account_id is not None:
        _owned_account(db, user.id, body.account_id)
    profile = effective_profile(
        db,
        user_id=user.id,
        account_id=body.account_id,
        strategy_key=body.strategy_key or "",
        venue=body.venue or "",
        environment=body.environment,
    )
    try:
        weakened = _would_weaken(profile, RiskLimits(), body.parameters)
        row = write_profile(
            db,
            scope=body.scope,
            parameters=body.parameters,
            actor=f"user:{user.id}",
            reason=body.reason,
            user_id=user.id,
            account_id=body.account_id,
            strategy_key=body.strategy_key,
            venue=body.venue,
            environment=body.environment,
            enabled=body.enabled,
            approval_state=body.approval_state,
            effective_from=body.effective_from,
            effective_until=body.effective_until,
        )
    except RiskProfileError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_profile", "message": str(exc)}) from exc
    if weakened:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "hard_limit_relaxation",
                "message": f"these limits would be relaxed: {', '.join(weakened)}",
            },
        )
    record_audit(
        action="risk.profile.create",
        actor_user_id=user.id,
        resource_type="risk_profile",
        resource_id=row.id,
        request=request,
        detail={"scope": row.scope, "version": row.version, "reason": row.change_reason},
    )
    return _profile_payload(row)


@router.get("/profiles/history")
def read_history(
    user: Reader,
    db: DbSession,
    scope: str,
    environment: str = "live",
    account_id: int | None = None,
    strategy_key: str | None = None,
    venue: str | None = None,
) -> dict[str, object]:
    if account_id is not None:
        _owned_account(db, user.id, account_id)
    key = owner_key(
        scope,
        user_id=user.id,
        account_id=account_id,
        strategy_key=strategy_key,
        venue=venue,
        environment=environment,
    )
    rows = history(db, key)
    return {"owner_key": key, "versions": [_profile_payload(row) for row in rows]}


@router.get("/profiles/compare")
def compare_versions(user: Reader, db: DbSession, left: int, right: int) -> dict[str, object]:
    a = _owned_profile(db, user.id, left)
    b = _owned_profile(db, user.id, right)
    if a.owner_key != b.owner_key:
        raise HTTPException(
            status_code=422,
            detail={"code": "different_owners", "message": "only versions of the same owner can be compared"},
        )
    keys = set(a.parameters or {}) | set(b.parameters or {})
    changes = []
    for key in sorted(keys):
        before, after = (a.parameters or {}).get(key), (b.parameters or {}).get(key)
        if before != after:
            changes.append({"parameter": key, "from": before, "to": after})
    return {
        "owner_key": a.owner_key,
        "left": _profile_payload(a),
        "right": _profile_payload(b),
        "changes": changes,
    }


@router.post("/profiles/{profile_id}/activate")
def activate_profile(
    profile_id: int, user: AccountWriter, db: DbSession, request: Request
) -> dict[str, object]:
    return _toggle(db, user, request, profile_id, enabled=True)


@router.post("/profiles/{profile_id}/deactivate")
def deactivate_profile(
    profile_id: int, user: AccountWriter, db: DbSession, request: Request
) -> dict[str, object]:
    return _toggle(db, user, request, profile_id, enabled=False)


def _toggle(
    db: Session, user: User, request: Request, profile_id: int, *, enabled: bool
) -> dict[str, object]:
    source = _owned_profile(db, user.id, profile_id)
    try:
        row = write_profile(
            db,
            scope=source.scope,
            parameters=dict(source.parameters or {}),
            actor=f"user:{user.id}",
            reason=f"{'activate' if enabled else 'deactivate'} of v{source.version}",
            user_id=user.id,
            account_id=source.account_id,
            connection_id=source.connection_id,
            strategy_key=source.strategy_key,
            venue=source.venue,
            environment=source.environment,
            enabled=enabled,
            approval_state=source.approval_state,
        )
    except RiskProfileError as exc:
        raise HTTPException(status_code=422, detail={"code": "invalid_profile", "message": str(exc)}) from exc
    record_audit(
        action="risk.profile.activate" if enabled else "risk.profile.deactivate",
        actor_user_id=user.id,
        resource_type="risk_profile",
        resource_id=row.id,
        request=request,
        detail={"version": row.version, "source_version": source.version},
    )
    return _profile_payload(row)


@router.get("/decisions")
def list_decisions(
    user: Reader,
    db: DbSession,
    account_id: int | None = None,
    strategy_key: str | None = None,
    verdict: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, object]:
    query = select(RiskDecisionRecord).where(RiskDecisionRecord.user_id == user.id)
    if account_id is not None:
        _owned_account(db, user.id, account_id)
        query = query.where(RiskDecisionRecord.account_id == account_id)
    if strategy_key:
        query = query.where(RiskDecisionRecord.strategy_key == strategy_key)
    if verdict:
        query = query.where(RiskDecisionRecord.verdict == verdict)
    rows = list(db.execute(query.order_by(RiskDecisionRecord.id.desc()).limit(limit)).scalars())
    return {
        "decisions": [
            {
                "id": row.id,
                "verdict": row.verdict,
                "reason_codes": list(row.reason_codes or []),
                "profile_versions": dict(row.profile_versions or {}),
                "account_id": row.account_id,
                "strategy_key": row.strategy_key,
                "symbol": row.symbol,
                "approved_quantity": str(row.approved_quantity),
                "consumed": row.consumed_at is not None,
                "consumed_order_id": row.consumed_order_id,
                "decided_at": row.decided_at.isoformat(),
                "detail": dict(row.detail or {}),
            }
            for row in rows
        ]
    }


@router.get("/exposure")
def read_exposure(user: Reader, db: DbSession, account_id: int, venue: str) -> dict[str, object]:
    _owned_account(db, user.id, account_id)
    return exposure_module.compute(db, account_id=account_id, venue=venue).as_dict()


@router.get("/status")
def risk_status(user: Reader, db: DbSession, account_id: int, venue: str) -> dict[str, object]:
    """One explicit state per account. Never reports simulated state as verified."""
    _owned_account(db, user.id, account_id)
    snapshot = (
        db.execute(
            select(PortfolioSnapshot)
            .where(PortfolioSnapshot.account_id == account_id)
            .order_by(PortfolioSnapshot.taken_at.desc())
        )
        .scalars()
        .first()
    )
    states: list[str] = []
    reasons: list[str] = []
    if snapshot is None:
        return {
            "account_id": account_id,
            "venue": venue,
            "state": "DATA_REQUIRED",
            "reasons": ["no portfolio snapshot for this account"],
            "exposure": exposure_module.compute(db, account_id=account_id, venue=venue).as_dict(),
        }
    provenance = str(snapshot.provenance)
    if not provenance.startswith("provider:"):
        states.append("UNVERIFIED")
        reasons.append(f"snapshot provenance {provenance} is not a provider")
    try:
        state = account_state(db, account_id=account_id, venue=venue)
    except RiskGateError as error:
        states.append("BLOCKED")
        reasons.append(f"{error.code}: {error.detail}")
        state = None
    if state is not None and state.exposure is not None and not state.exposure.complete:
        states.append("DEGRADED")
        reasons.extend(state.exposure.reasons)
    if not states:
        states.append("ACTIVE")
    taken = snapshot.taken_at if snapshot.taken_at.tzinfo else snapshot.taken_at.replace(tzinfo=UTC)
    return {
        "account_id": account_id,
        "venue": venue,
        "state": states[0] if len(states) == 1 else "DEGRADED",
        "states": states,
        "reasons": reasons,
        "snapshot_age_seconds": int((datetime.now(UTC) - taken).total_seconds()),
        "snapshot_ttl_seconds": int(ACCOUNT_STATE_TTL.total_seconds()),
        "exposure": None if state is None else (state.exposure.as_dict() if state.exposure else None),
        "instrument_rules": {
            "missing": instrument_state(db, venue=venue, symbol="")["missing"],
        },
    }
