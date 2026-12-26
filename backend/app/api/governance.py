"""Governance endpoints: incidents, flags, execution modes and authorizations.

Nothing here enables live trading. A live mode change is refused unless the
configuration flag, an unexpired authorization and a clear emergency stop all
agree, and the refusal itself is recorded.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.enums import AuditOutcome, ExecutionMode, IncidentSeverity
from app.execution import modes as execution_modes
from app.governance.incidents import (
    IncidentError,
    acknowledge_incident,
    emergency_stop_active,
    incident_summary,
    raise_incident,
    resolve_incident,
    set_emergency_stop,
)
from app.models import ExecutionAuthorization, ExecutionModeEvent, Incident, User
from app.orchestration import delegation as delegations
from app.security.audit import record_audit
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/governance", tags=["governance"])

Reader = Annotated[User, Depends(require_permission("governance.read"))]
Operator = Annotated[User, Depends(require_permission("governance.operate"))]
Admin = Annotated[User, Depends(require_permission("admin.users"))]
DbSession = Annotated[Session, Depends(get_db)]


class IncidentRequest(BaseModel):
    key: str = Field(min_length=1, max_length=160)
    title: str = Field(min_length=1, max_length=200)
    severity: str = Field(default="warning", pattern="^(info|warning|critical)$")
    detail: dict[str, object] = Field(default_factory=dict)


class ResolveRequest(BaseModel):
    note: str = Field(default="", max_length=500)


class EmergencyRequest(BaseModel):
    active: bool
    reason: str = Field(min_length=1, max_length=256)


class ModeRequest(BaseModel):
    mode: str = Field(pattern="^(research|backtest|paper|sandbox|live)$")
    reason: str = Field(default="", max_length=256)


class DelegationBody(BaseModel):
    delegation_id: str = Field(default="preview", max_length=64)
    agent_id: str = Field(min_length=1, max_length=64)
    profile: str
    operations: list[str]
    venues: list[str]
    markets: list[str]
    max_notional: str = "0"
    expires_in_hours: float | None = Field(default=None, gt=0, le=720)
    waive_human_approval: bool = False
    reason: str = Field(default="", max_length=256)
    check: "DelegationCheck | None" = None


class DelegationCheck(BaseModel):
    agent_id: str
    operation: str
    venue: str
    market: str
    notional: str = "0"


class AuthorizationRequest(BaseModel):
    mode: str = Field(pattern="^(paper|sandbox|live)$")
    hours: float = Field(gt=0, le=168)
    scope: str = Field(default="global", max_length=96)
    reason: str = Field(default="", max_length=256)


@router.post("/delegations/preview")
def preview_delegation(user: Reader, body: DelegationBody) -> dict[str, object]:
    """Evaluate a grant against one request, without storing either.

    This is the endpoint an interface calls while the user is still choosing scope: it
    answers "would this be allowed, and what would still be required" before anything is
    written. A grant can never carry withdrawal or transfer, and every decision still
    reports that the risk gate applies.
    """
    engine = delegations
    try:
        operations = frozenset(engine.Operation(value) for value in body.operations)
        profile = engine.AutonomyProfile(body.profile)
        notional = Decimal(body.max_notional)
    except (ValueError, InvalidOperation) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    issued = _now()
    try:
        grant = engine.Delegation(
            delegation_id=body.delegation_id,
            user_id=user.id,
            agent_id=body.agent_id,
            profile=profile,
            operations=operations,
            venues=frozenset(body.venues),
            markets=frozenset(body.markets),
            max_notional=notional,
            issued_at=issued,
            expires_at=None
            if body.expires_in_hours is None
            else issued + timedelta(hours=body.expires_in_hours),
            reason=body.reason or "preview",
            waive_human_approval=body.waive_human_approval,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    payload: dict[str, object] = {
        "grant": grant.as_dict(),
        "profiles": list(engine.profile_catalogue()),
        "decision": None,
    }
    if body.check is not None:
        try:
            request = engine.Request(
                agent_id=body.check.agent_id,
                operation=engine.Operation(body.check.operation),
                venue=body.check.venue,
                market=body.check.market,
                notional=Decimal(body.check.notional),
            )
        except (ValueError, InvalidOperation) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        payload["decision"] = engine.authorize(grant, request).as_dict()
    return payload


def _now() -> datetime:
    return datetime.now(UTC)


def _incident_row(row: Incident) -> dict[str, object]:
    return {
        "id": row.id,
        "key": row.key,
        "source": row.source,
        "severity": row.severity,
        "status": row.status,
        "title": row.title,
        "detail": row.detail,
        "opened_at": row.opened_at.isoformat(),
        "acknowledged_at": row.acknowledged_at.isoformat() if row.acknowledged_at else None,
        "resolved_at": row.resolved_at.isoformat() if row.resolved_at else None,
        "resolved_by": row.resolved_by,
    }


def _authorization_row(row: ExecutionAuthorization) -> dict[str, object]:
    return {
        "id": row.id,
        "mode": row.mode,
        "scope": row.scope,
        "granted_by": row.granted_by,
        "reason": row.reason,
        "created_at": row.created_at.isoformat(),
        "expires_at": row.expires_at.isoformat(),
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
    }


@router.get("/incidents")
def list_incidents(session: DbSession, user: Reader, include_resolved: bool = False) -> dict[str, object]:
    query = select(Incident).order_by(Incident.opened_at.desc()).limit(200)
    if not include_resolved:
        query = query.where(Incident.status != "resolved")
    rows = session.scalars(query).all()
    return {"incidents": [_incident_row(row) for row in rows], "summary": incident_summary(session)}


@router.post("/incidents")
def create_incident(session: DbSession, user: Operator, body: IncidentRequest) -> dict[str, object]:
    row = raise_incident(
        session,
        key=body.key,
        source="operator",
        title=body.title,
        severity=IncidentSeverity(body.severity),
        detail=body.detail,
        now=_now(),
    )
    record_audit(
        db=session,
        actor_user_id=user.id,
        action="governance.incident.create",
        outcome=AuditOutcome.SUCCESS,
        detail={"key": body.key, "severity": body.severity},
    )
    return _incident_row(row)


@router.post("/incidents/{incident_id}/acknowledge")
def acknowledge(session: DbSession, user: Operator, incident_id: int) -> dict[str, object]:
    try:
        row = acknowledge_incident(session, incident_id, actor=user.email, now=_now())
    except IncidentError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return _incident_row(row)


@router.post("/incidents/{incident_id}/resolve")
def resolve(session: DbSession, user: Operator, incident_id: int, body: ResolveRequest) -> dict[str, object]:
    try:
        row = resolve_incident(session, incident_id, actor=user.email, note=body.note, now=_now())
    except IncidentError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    record_audit(
        db=session,
        actor_user_id=user.id,
        action="governance.incident.resolve",
        outcome=AuditOutcome.SUCCESS,
        detail={"incident": incident_id, "note": body.note},
    )
    return _incident_row(row)


@router.get("/state")
def governance_state(session: DbSession, user: Reader) -> dict[str, object]:
    mode = execution_modes.current_mode(session)
    events = session.scalars(
        select(ExecutionModeEvent).order_by(ExecutionModeEvent.id.desc()).limit(20)
    ).all()
    return {
        "as_of": _now().isoformat(),
        "execution_mode": mode.value,
        "live_trading_enabled": settings.live_trading_enabled,
        "emergency_stop": emergency_stop_active(session),
        "incidents": incident_summary(session),
        "mode_events": [
            {
                "id": event.id,
                "mode": event.mode,
                "previous_mode": event.previous_mode,
                "actor": event.actor,
                "allowed": event.allowed,
                "reason": event.reason,
                "created_at": event.created_at.isoformat(),
            }
            for event in events
        ],
        "note": "a mode change is not an execution authorization; every order still passes the gate",
    }


@router.post("/emergency-stop")
def emergency_stop(session: DbSession, user: Operator, body: EmergencyRequest) -> dict[str, object]:
    set_emergency_stop(session, active=body.active, actor=user.email, reason=body.reason, now=_now())
    record_audit(
        db=session,
        actor_user_id=user.id,
        action="governance.emergency_stop",
        outcome=AuditOutcome.SUCCESS,
        detail={"active": body.active, "reason": body.reason},
    )
    return {"emergency_stop": emergency_stop_active(session), "reason": body.reason}


@router.post("/mode")
def change_mode(session: DbSession, user: Operator, body: ModeRequest) -> dict[str, object]:
    decision = execution_modes.set_mode(
        session,
        ExecutionMode(body.mode),
        actor=user.email,
        reason=body.reason,
        live_enabled=settings.live_trading_enabled,
        now=_now(),
    )
    record_audit(
        db=session,
        actor_user_id=user.id,
        action="governance.mode",
        outcome=AuditOutcome.SUCCESS if decision.allowed else AuditOutcome.FAILURE,
        detail={"mode": body.mode, "allowed": decision.allowed, "reason": decision.reason},
    )
    if not decision.allowed:
        raise HTTPException(status_code=409, detail=decision.as_dict())
    return decision.as_dict()


@router.get("/authorizations")
def list_authorizations(session: DbSession, user: Reader) -> dict[str, object]:
    rows = session.scalars(
        select(ExecutionAuthorization).order_by(ExecutionAuthorization.id.desc()).limit(50)
    ).all()
    return {"authorizations": [_authorization_row(row) for row in rows]}


@router.post("/authorizations")
def grant(session: DbSession, user: Admin, body: AuthorizationRequest) -> dict[str, object]:
    try:
        row = execution_modes.grant_authorization(
            session,
            mode=ExecutionMode(body.mode),
            granted_by=user.email,
            hours=body.hours,
            scope=body.scope,
            reason=body.reason,
            now=_now(),
        )
    except execution_modes.ExecutionError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    record_audit(
        db=session,
        actor_user_id=user.id,
        action="governance.authorization.grant",
        outcome=AuditOutcome.SUCCESS,
        detail={"mode": body.mode, "scope": body.scope, "hours": body.hours},
    )
    return {
        **_authorization_row(row),
        "note": "an authorization is one of four requirements for live execution; it does not enable it alone",
    }


@router.delete("/authorizations/{authorization_id}")
def revoke(session: DbSession, user: Admin, authorization_id: int) -> dict[str, object]:
    try:
        row = execution_modes.revoke_authorization(session, authorization_id, actor=user.email, now=_now())
    except execution_modes.ExecutionError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    record_audit(
        db=session,
        actor_user_id=user.id,
        action="governance.authorization.revoke",
        outcome=AuditOutcome.SUCCESS,
        detail={"authorization": authorization_id},
    )
    return _authorization_row(row)
