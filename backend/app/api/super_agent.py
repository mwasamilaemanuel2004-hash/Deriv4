"""Super Agent endpoints.

Three things these routes deliberately cannot do:

* they cannot submit, amend or cancel an order — execution stays in
  ``app/api/execution.py`` behind the B4 gateway and Hard Risk;
* they cannot grant a financial permission — an entitlement carries intelligence
  rights only;
* they cannot approve an objective the approver owns, so a single account cannot
  authorise its own work.

Every denial is a stable ``code`` in the response body, so a client can explain
it without parsing prose.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.enums import AuditOutcome
from app.intelligence.generalist import plan
from app.models import Bot, QuantumBenchmark, QuantumRun, SuperAgentEntitlement, SuperAgentObjective, User
from app.security.audit import record_audit
from app.security.crypto_inventory import inventory, summary
from app.security.rbac import require_permission
from app.super_agent import catalog
from app.super_agent.bots import review_bot
from app.super_agent.buddy import route_request
from app.super_agent.entitlements import (
    MAX_TOKEN_LEVEL,
    Access,
    SuperAgentDenied,
    access_for,
    enforce_objective_budget,
    enforce_review_budget,
    require_access,
    require_bot,
    require_mode,
)
from app.super_agent.objectives import (
    ObjectiveError,
    approve_objective,
    as_dict,
    cancel_objective,
    create_objective,
)
from app.super_agent.quantum_claims import (
    BenchmarkRecord,
    ClaimKind,
    RunRecord,
    classify_run,
    validate_claim,
)

router = APIRouter(prefix="/api/super-agent", tags=["super-agent"])
security_router = APIRouter(prefix="/api/security", tags=["security"])

Reader = Annotated[User, Depends(require_permission("super_agent.read"))]
Operator = Annotated[User, Depends(require_permission("super_agent.operate"))]
Approver = Annotated[User, Depends(require_permission("governance.operate"))]
Admin = Annotated[User, Depends(require_permission("admin.users"))]
SystemReader = Annotated[User, Depends(require_permission("system.read"))]
DbSession = Annotated[Session, Depends(get_db)]


def _denied(exc: SuperAgentDenied) -> HTTPException:
    code = status.HTTP_404_NOT_FOUND if exc.code == "bot_not_found" else status.HTTP_403_FORBIDDEN
    return HTTPException(status_code=code, detail={"code": exc.code, "message": exc.message})


def _objective_error(exc: ObjectiveError) -> HTTPException:
    # Separation of duties is an authorization rule, not a state conflict.
    code = status.HTTP_403_FORBIDDEN if exc.code == "self_approval" else status.HTTP_409_CONFLICT
    return HTTPException(status_code=code, detail={"code": exc.code, "message": exc.message})


class EntitlementGrant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: int
    token_level: int = Field(ge=1, le=MAX_TOKEN_LEVEL)
    opt_in_modes: list[str] = Field(default_factory=list)
    bot_ids: list[int] = Field(default_factory=list)
    max_objectives_per_day: int = Field(default=5, ge=1, le=100)
    max_bot_reviews_per_hour: int = Field(default=20, ge=1, le=500)
    expires_in_days: int = Field(default=30, ge=1, le=365)
    reason: str = Field(default="", max_length=500)


class TargetBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capital: float = Field(gt=0)
    target: float = Field(gt=0)
    months: int = Field(gt=0, le=600)
    monthly_cost_bps: float = Field(default=0, ge=0, le=2000)
    drawdown_tolerance_pct: float | None = Field(default=None, gt=0, le=100)


class ObjectiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: str
    goal: str = Field(min_length=1, max_length=2000)
    target: TargetBody | None = None


def _catalog_payload(access: Access | None) -> dict[str, object]:
    granted: set[catalog.Capability] = set()
    if access is not None:
        for mode in access.modes:
            granted |= catalog.capabilities_for(mode)
    modes = []
    for mode in catalog.AgentMode:
        entitled = access is not None and access.permits(mode)
        modes.append(
            {
                "mode": mode.value,
                "label": catalog.MODE_LABELS[mode],
                "description": catalog.MODE_DESCRIPTIONS[mode],
                "state": catalog.mode_state(mode, entitled=entitled, granted=granted).value,
                "entitled": entitled,
                "opt_in_required": mode in catalog.OPT_IN_MODES,
                "capabilities": [
                    item.as_dict() for item in catalog.report(mode, granted=granted if entitled else ())
                ],
            }
        )
    return {
        "token_level": None if access is None else access.token_level,
        "entitlement": None
        if access is None
        else {
            "id": access.entitlement.id,
            "token_level": access.entitlement.token_level,
            "modes": sorted(mode.value for mode in access.modes),
            "limits": {
                "objectives_per_day": access.limits.objectives_per_day,
                "bot_reviews_per_hour": access.limits.bot_reviews_per_hour,
            },
            "expires_at": None
            if access.entitlement.expires_at is None
            else access.entitlement.expires_at.isoformat(),
        },
        "skills": catalog.domain_skill_catalog(),
        "financial_permissions": sorted(catalog.FINANCIAL_PERMISSIONS),
        "financial_note": (
            "Super Agent never grants trade.write or trade.live. Execution authorization is a separate "
            "domain enforced by the execution gateway."
        ),
        "modes": modes,
    }


@router.get("/catalog")
def get_catalog(user: Reader, session: DbSession) -> dict[str, object]:
    return _catalog_payload(access_for(session, user.id))


@router.post("/entitlements", status_code=status.HTTP_201_CREATED)
def grant_entitlement(payload: EntitlementGrant, admin: Admin, session: DbSession) -> dict[str, object]:
    target = session.get(User, payload.user_id)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "user_not_found", "message": "No such user."},
        )
    unknown = [
        mode for mode in payload.opt_in_modes if mode not in {item.value for item in catalog.AgentMode}
    ]
    if unknown:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "unknown_mode", "message": f"Unknown mode(s): {', '.join(unknown)}"},
        )
    now = datetime.now(UTC)
    row = SuperAgentEntitlement(
        user_id=payload.user_id,
        token_level=payload.token_level,
        opt_in_modes=list(payload.opt_in_modes),
        bot_ids=list(payload.bot_ids),
        max_objectives_per_day=payload.max_objectives_per_day,
        max_bot_reviews_per_hour=payload.max_bot_reviews_per_hour,
        reason=payload.reason,
        granted_by=admin.id,
        created_at=now,
        expires_at=now + timedelta(days=payload.expires_in_days),
    )
    session.add(row)
    session.commit()
    record_audit(
        action="super_agent.entitlement_granted",
        actor_user_id=admin.id,
        resource_type="super_agent_entitlement",
        resource_id=row.id,
        detail={
            "user_id": payload.user_id,
            "token_level": payload.token_level,
            "opt_in_modes": payload.opt_in_modes,
        },
    )
    return {
        "id": row.id,
        "user_id": row.user_id,
        "token_level": row.token_level,
        "expires_at": None if row.expires_at is None else row.expires_at.isoformat(),
    }


@router.post("/entitlements/{entitlement_id}/revoke")
def revoke_entitlement(
    entitlement_id: int, admin: Admin, session: DbSession, reason: str = Query(default="", max_length=500)
) -> dict[str, object]:
    row = session.get(SuperAgentEntitlement, entitlement_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "entitlement_not_found", "message": "No such entitlement."},
        )
    row.revoked_at = datetime.now(UTC)
    row.revoked_reason = reason
    session.commit()
    record_audit(
        action="super_agent.entitlement_revoked",
        actor_user_id=admin.id,
        resource_type="super_agent_entitlement",
        resource_id=row.id,
        detail={"user_id": row.user_id, "reason": reason},
    )
    return {"id": row.id, "revoked_at": row.revoked_at.isoformat()}


@router.get("/objectives")
def list_objectives(user: Reader, session: DbSession) -> dict[str, object]:
    rows = session.scalars(
        select(SuperAgentObjective)
        .where(SuperAgentObjective.user_id == user.id)
        .order_by(SuperAgentObjective.id.desc())
        .limit(50)
    )
    return {"objectives": [as_dict(row) for row in rows]}


@router.post("/objectives", status_code=status.HTTP_201_CREATED)
def post_objective(payload: ObjectiveRequest, user: Operator, session: DbSession) -> dict[str, object]:
    try:
        access = require_access(session, user.id)
    except SuperAgentDenied as exc:
        raise _denied(exc) from exc
    try:
        mode = catalog.AgentMode(payload.mode)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "unknown_mode", "message": f"Unknown mode: {payload.mode}"},
        ) from exc
    try:
        require_mode(access, mode)
        enforce_objective_budget(session, access)
    except SuperAgentDenied as exc:
        record_audit(
            action="super_agent.objective_denied",
            actor_user_id=user.id,
            resource_type="super_agent_objective",
            outcome=AuditOutcome.DENIED,
            detail={"code": exc.code, "mode": mode.value},
        )
        raise _denied(exc) from exc

    if catalog.Capability.OBJECTIVE_PLANNING not in catalog.capabilities_for(mode):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "capability_not_in_mode",
                "message": f"The {mode.value} mode does not plan objectives.",
            },
        )

    try:
        objective = create_objective(
            session,
            user_id=user.id,
            mode=mode.value,
            goal=payload.goal,
            target=None if payload.target is None else payload.target.model_dump(),
        )
    except ObjectiveError as exc:
        raise _objective_error(exc) from exc
    session.commit()
    record_audit(
        action="super_agent.objective_created",
        actor_user_id=user.id,
        resource_type="super_agent_objective",
        resource_id=objective.id,
        detail={"mode": mode.value, "kind": objective.kind, "status": objective.status},
    )
    return as_dict(objective)


@router.post("/objectives/{objective_id}/approve")
def post_approve(objective_id: int, approver: Approver, session: DbSession) -> dict[str, object]:
    objective = session.get(SuperAgentObjective, objective_id)
    if objective is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "objective_not_found", "message": "No such objective."},
        )
    try:
        approve_objective(session, objective, approver_id=approver.id)
    except ObjectiveError as exc:
        raise _objective_error(exc) from exc
    session.commit()
    record_audit(
        action="super_agent.objective_approved",
        actor_user_id=approver.id,
        resource_type="super_agent_objective",
        resource_id=objective.id,
        detail={"owner_id": objective.user_id},
    )
    return as_dict(objective)


@router.post("/objectives/{objective_id}/cancel")
def post_cancel(objective_id: int, user: Reader, session: DbSession) -> dict[str, object]:
    objective = session.get(SuperAgentObjective, objective_id)
    if objective is None or objective.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "objective_not_found", "message": "No such objective."},
        )
    try:
        cancel_objective(session, objective, actor_id=user.id)
    except ObjectiveError as exc:
        raise _objective_error(exc) from exc
    session.commit()
    record_audit(
        action="super_agent.objective_cancelled",
        actor_user_id=user.id,
        resource_type="super_agent_objective",
        resource_id=objective.id,
    )
    return as_dict(objective)


@router.get("/bots")
def list_bots(user: Reader, session: DbSession) -> dict[str, object]:
    access = access_for(session, user.id)
    rows = session.scalars(select(Bot).where(Bot.user_id == user.id).order_by(Bot.id))
    return {
        "supervision": access is not None and catalog.AgentMode.MARKET_X100 in access.modes,
        "bots": [
            {
                "id": bot.id,
                "name": bot.name,
                "division": bot.division,
                "status": bot.status,
                "live_enabled": bot.live_enabled,
                "delegated": access is not None and access.owns(bot),
            }
            for bot in rows
        ],
    }


@router.post("/bots/{bot_id}/review")
def post_bot_review(bot_id: int, user: Operator, session: DbSession) -> dict[str, object]:
    try:
        access = require_access(session, user.id)
        require_mode(access, catalog.AgentMode.MARKET_X100)
        enforce_review_budget(session, access)
        bot = require_bot(access, session, bot_id)
    except SuperAgentDenied as exc:
        record_audit(
            action="super_agent.bot_review",
            actor_user_id=user.id,
            resource_type="bot",
            resource_id=bot_id,
            outcome=AuditOutcome.DENIED,
            detail={"code": exc.code},
        )
        raise _denied(exc) from exc

    review = review_bot(session, bot)
    record_audit(
        action="super_agent.bot_review",
        actor_user_id=user.id,
        resource_type="bot",
        resource_id=bot.id,
        detail={"verdict": review.verdict, "findings": len(review.findings)},
    )
    return {"review": review.as_dict()}


@router.get("/buddy/route")
def get_buddy_route(
    user: Reader, session: DbSession, q: str = Query(min_length=1, max_length=500)
) -> dict[str, object]:
    route = route_request(q)
    access = access_for(session, user.id)
    permitted = access is not None and access.permits(route.mode)
    return {
        "route": route.as_dict(),
        "permitted": permitted,
        "capabilities": [step.as_dict() for step in plan(q)],
        "entitlement_note": (
            "The caller's entitlement covers this route."
            if permitted
            else f"This route needs the {route.mode.value} mode, which the caller's entitlement does not include."
        ),
    }


@router.get("/quantum/claims")
def get_quantum_claims(user: Reader, session: DbSession) -> dict[str, object]:
    rows = list(
        session.scalars(select(QuantumBenchmark).order_by(QuantumBenchmark.created_at.desc()).limit(500))
    )
    runs = list(session.scalars(select(QuantumRun).order_by(QuantumRun.id.desc()).limit(200)))
    run_records = [
        RunRecord(
            provider=run.provider,
            provider_kind=run.provider_kind,
            is_hardware=run.is_hardware,
            status=run.status,
            simulator_status=run.simulator_status,
            hardware_status=run.hardware_status,
        )
        for run in runs
    ]

    groups: dict[str, list[QuantumBenchmark]] = {}
    for row in rows:
        groups.setdefault(row.spec_hash, []).append(row)

    claims = []
    for spec_hash, group in groups.items():
        records = [
            BenchmarkRecord(
                problem=row.problem,
                size=row.size,
                classical_objective=row.classical_objective,
                quantum_objective=row.quantum_objective,
                classical_seconds=row.classical_seconds,
                quantum_seconds=row.quantum_seconds,
                is_hardware=row.is_hardware,
                spec_hash=row.spec_hash,
            )
            for row in group
        ]
        claims.append(
            {
                "spec_hash": spec_hash,
                "problem": group[0].problem,
                "size": group[0].size,
                "records": len(group),
                "hardware": any(row.is_hardware for row in group),
                "decisions": [
                    validate_claim(claim=kind, benchmarks=records, runs=run_records).as_dict()
                    for kind in (
                        ClaimKind.ADVANTAGE,
                        ClaimKind.SPEEDUP,
                        ClaimKind.ACCURACY,
                        ClaimKind.HARDWARE_EXECUTION,
                    )
                ],
            }
        )

    classes: dict[str, int] = {}
    for record in run_records:
        key = classify_run(record).value
        classes[key] = classes.get(key, 0) + 1

    return {
        "benchmark_groups": claims,
        "runs": {"total": len(run_records), "by_evidence_class": classes},
        "note": (
            "No quantum advantage may be claimed without repeated, reproducible benchmarks on one "
            "specification, and no hardware claim without hardware runs."
        ),
    }


@security_router.get("/crypto-inventory")
def get_crypto_inventory(user: SystemReader) -> dict[str, object]:
    entries = inventory()
    return {
        "entries": [entry.as_dict() for entry in entries],
        "summary": summary(entries).as_dict(),
        "standard_note": (
            "Post-quantum targets are the NIST standards ML-KEM (FIPS 203), ML-DSA (FIPS 204) and "
            "SLH-DSA (FIPS 205). None of them is deployed in this application."
        ),
    }
