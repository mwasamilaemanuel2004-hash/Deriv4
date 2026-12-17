"""MFA routes: enrol, confirm, sign in, regenerate, disable.

The challenge route is the only one reachable without an access token, and it
requires a challenge token that the login route issued after a correct password.
Every route writes an audit event; none of them puts a secret in a response
except the one-time material an operator has to see (the TOTP secret at
enrolment, the recovery codes at activation or regeneration).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.enums import AuditOutcome
from app.models import User
from app.schemas import UserOut
from app.security import mfa, step_up
from app.security.audit import record_audit
from app.security.passwords import verify_password
from app.security.tokens import (
    create_access_token,
    decode_mfa_challenge_token,
    get_current_user,
)

router = APIRouter(prefix="/api/auth/mfa", tags=["mfa"])

CurrentUser = Annotated[User, Depends(get_current_user)]
Db = Annotated[Session, Depends(get_db)]


class ChallengeIn(BaseModel):
    challenge_token: str = Field(min_length=10, max_length=4096)
    code: str = Field(min_length=6, max_length=20)


class CodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=20)


class DisableIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    code: str = Field(min_length=6, max_length=20)


class ChallengeOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut
    method: str


class EnrolmentOut(BaseModel):
    secret: str
    provisioning_uri: str
    note: str = (
        "Add this to your authenticator now. The secret is shown once and cannot be "
        "retrieved again; confirm with a code to activate it."
    )


class RecoveryCodesOut(BaseModel):
    recovery_codes: list[str]
    note: str = (
        "Store these somewhere offline. Each code works once, and this list is the only time they are shown."
    )


class MfaStatusOut(BaseModel):
    enrolled: bool
    verified: bool
    verification_available: bool
    supported_methods: list[str]
    pending_enrolment: bool
    recovery_codes_remaining: int
    locked_until: datetime | None
    step_up_required: bool = False
    step_up_expires_at: datetime | None = None


class StepUpOut(BaseModel):
    verified_at: datetime
    expires_at: datetime
    method: str
    note: str = "This proof covers sensitive actions until it expires."


def _fail(exc: mfa.MfaError) -> HTTPException:
    headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, mfa.MfaLocked) else None
    return HTTPException(status_code=exc.status_code, detail=exc.detail, headers=headers)


def _run(call: object) -> object:
    """Translate a service refusal into an HTTP response, keeping one shape."""

    try:
        return call()  # type: ignore[operator]
    except mfa.MfaError as exc:
        raise _fail(exc) from exc


@router.get("/status", response_model=MfaStatusOut)
def status_route(user: CurrentUser, db: Db) -> MfaStatusOut:
    result = mfa.get_mfa_status(db, user.id)
    proof = step_up.state(db, user.id)
    return MfaStatusOut(
        enrolled=result.enrolled,
        verified=result.verified,
        verification_available=result.verification_available,
        supported_methods=list(result.supported_methods),
        pending_enrolment=result.pending_enrolment,
        recovery_codes_remaining=result.recovery_codes_remaining,
        locked_until=result.locked_until,
        step_up_required=proof.required and not proof.satisfied,
        step_up_expires_at=proof.expires_at,
    )


@router.post("/enroll", response_model=EnrolmentOut)
def enroll_route(user: CurrentUser, db: Db, request: Request) -> EnrolmentOut:
    enrolment = _run(lambda: mfa.enroll(db, user.id, user.email))
    assert isinstance(enrolment, mfa.Enrolment)
    record_audit(
        action="auth.mfa.enroll",
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
        request=request,
    )
    return EnrolmentOut(secret=enrolment.secret, provisioning_uri=enrolment.provisioning_uri)


@router.post("/confirm", response_model=RecoveryCodesOut)
def confirm_route(body: CodeIn, user: CurrentUser, db: Db, request: Request) -> RecoveryCodesOut:
    try:
        activation = mfa.confirm(db, user.id, body.code)
    except mfa.MfaError as exc:
        record_audit(
            action="auth.mfa.confirm",
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.DENIED,
            detail={"code": exc.code},
            request=request,
        )
        raise _fail(exc) from exc
    record_audit(
        action="auth.mfa.confirm",
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
        detail={"recovery_codes": len(activation.recovery_codes)},
        request=request,
    )
    return RecoveryCodesOut(recovery_codes=list(activation.recovery_codes))


@router.post("/challenge", response_model=ChallengeOut)
def challenge_route(body: ChallengeIn, db: Db, request: Request) -> ChallengeOut:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="That challenge is no longer valid. Sign in again.",
    )
    try:
        user_id = decode_mfa_challenge_token(body.challenge_token)
    except (jwt.InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise unauthorized from exc

    user = db.get(User, user_id)
    if user is None:
        raise unauthorized

    try:
        result = mfa.verify(db, user.id, body.code)
    except mfa.MfaError as exc:
        record_audit(
            action="auth.mfa.challenge",
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.DENIED,
            detail={"code": exc.code},
            request=request,
        )
        raise _fail(exc) from exc

    record_audit(
        action="auth.mfa.challenge",
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
        detail={"method": result.method},
        request=request,
    )
    return ChallengeOut(
        access_token=create_access_token(user.id),
        user=UserOut.model_validate(user),
        method=result.method,
    )


@router.post("/step-up", response_model=StepUpOut)
def step_up_route(body: CodeIn, user: CurrentUser, db: Db, request: Request) -> StepUpOut:
    """Prove the second factor again without ending the session."""

    try:
        result = mfa.verify(db, user.id, body.code)
    except mfa.MfaError as exc:
        record_audit(
            action="auth.step_up",
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.DENIED,
            detail={"code": exc.code},
            request=request,
        )
        raise _fail(exc) from exc

    proof = step_up.state(db, user.id)
    if proof.verified_at is None or proof.expires_at is None:  # pragma: no cover - defensive
        raise HTTPException(status_code=500, detail="The verification was not recorded.")
    record_audit(
        action="auth.step_up",
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
        detail={"method": result.method},
        request=request,
    )
    return StepUpOut(
        verified_at=proof.verified_at,
        expires_at=proof.expires_at,
        method=result.method,
    )


@router.post("/recovery-codes", response_model=RecoveryCodesOut)
def regenerate_route(body: CodeIn, user: CurrentUser, db: Db, request: Request) -> RecoveryCodesOut:
    try:
        activation = mfa.regenerate_recovery_codes(db, user.id, body.code)
    except mfa.MfaError as exc:
        record_audit(
            action="auth.mfa.recovery.regenerate",
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.DENIED,
            detail={"code": exc.code},
            request=request,
        )
        raise _fail(exc) from exc
    record_audit(
        action="auth.mfa.recovery.regenerate",
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
        request=request,
    )
    return RecoveryCodesOut(recovery_codes=list(activation.recovery_codes))


@router.post("/disable", response_model=MfaStatusOut)
def disable_route(body: DisableIn, user: CurrentUser, db: Db, request: Request) -> MfaStatusOut:
    if not verify_password(body.password, user.password_hash):
        record_audit(
            action="auth.mfa.disable",
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.DENIED,
            detail={"reason": "password"},
            request=request,
        )
        raise HTTPException(status_code=401, detail="Incorrect password.")
    try:
        mfa.verify(db, user.id, body.code)
    except mfa.MfaError as exc:
        record_audit(
            action="auth.mfa.disable",
            actor_user_id=user.id,
            resource_type="user",
            resource_id=user.id,
            outcome=AuditOutcome.DENIED,
            detail={"reason": exc.code},
            request=request,
        )
        raise _fail(exc) from exc

    mfa.disable(db, user.id)
    record_audit(
        action="auth.mfa.disable",
        actor_user_id=user.id,
        resource_type="user",
        resource_id=user.id,
        request=request,
    )
    result = mfa.get_mfa_status(db, user.id)
    return MfaStatusOut(
        enrolled=result.enrolled,
        verified=result.verified,
        verification_available=result.verification_available,
        supported_methods=list(result.supported_methods),
        pending_enrolment=result.pending_enrolment,
        recovery_codes_remaining=result.recovery_codes_remaining,
        locked_until=result.locked_until,
    )
