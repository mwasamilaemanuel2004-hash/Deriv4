"""Step-up authentication for actions that outlive a normal session.

A sign-in proves who is at the keyboard once. Some actions deserve a fresher
proof: submitting a live order, changing who holds the administrator role. This
module answers one question — has this account proven its second factor recently
enough for *this* action? — and raises the same refusal everywhere.

The rule is deliberately narrow:

* An account with **no confirmed factor** is not blocked. There is nothing to
  prove with, and pretending otherwise would either lock people out of a
  deployment that has not enrolled anyone or produce a check that always passes
  silently. The gap is that enrolment is voluntary, and it is stated as such.
* An account with a confirmed factor must have proven it inside the window. A
  stale proof is refused with ``step_up_required``, and the caller re-proves it
  through ``POST /api/auth/mfa/step-up`` without ending the session.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import AuditOutcome
from app.models import MfaCredential, User
from app.security.audit import record_audit

#: How long a proof stays good. Long enough to place an order after signing in,
#: short enough that a session left open overnight cannot submit one.
STEP_UP_WINDOW_SECONDS = 300


@dataclass(frozen=True)
class StepUpState:
    required: bool
    satisfied: bool
    verified_at: datetime | None
    expires_at: datetime | None


def _aware(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def state(
    db: Session,
    user_id: int,
    *,
    window_seconds: int = STEP_UP_WINDOW_SECONDS,
    now: datetime | None = None,
) -> StepUpState:
    moment = now or datetime.now(UTC)
    credential = db.scalar(select(MfaCredential).where(MfaCredential.user_id == user_id))
    if credential is None or credential.confirmed_at is None:
        return StepUpState(required=False, satisfied=True, verified_at=None, expires_at=None)

    verified_at = _aware(credential.last_verified_at)
    if verified_at is None:
        return StepUpState(required=True, satisfied=False, verified_at=None, expires_at=None)
    expires_at = verified_at + timedelta(seconds=window_seconds)
    return StepUpState(
        required=True,
        satisfied=moment < expires_at,
        verified_at=verified_at,
        expires_at=expires_at,
    )


def require(
    db: Session,
    user: User,
    *,
    action: str,
    window_seconds: int = STEP_UP_WINDOW_SECONDS,
    now: datetime | None = None,
) -> StepUpState:
    """Refuse the action when a recent proof is required and missing."""

    current = state(db, user.id, window_seconds=window_seconds, now=now)
    if current.satisfied:
        return current
    record_audit(
        action="auth.step_up.denied",
        actor_user_id=user.id,
        resource_type="auth",
        resource_id=str(user.id),
        outcome=AuditOutcome.DENIED,
        detail={"action": action, "window_seconds": window_seconds},
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": "step_up_required",
            "message": (
                f"{action} needs a second factor proven in the last "
                f"{window_seconds // 60} minutes. Confirm a code and try again."
            ),
            "action": action,
            "window_seconds": window_seconds,
        },
    )
