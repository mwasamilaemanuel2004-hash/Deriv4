"""MFA readiness.

Phase 1 defines the storage and policy surface only. Verification is
deliberately not implemented, and every response says so instead of pretending
multi-factor authentication is available.
"""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import MfaCredential

VERIFICATION_IMPLEMENTED = False
SUPPORTED_METHODS = ("totp",)


@dataclass(frozen=True)
class MfaStatus:
    enrolled: bool
    verified: bool
    verification_available: bool
    supported_methods: tuple[str, ...]


def get_mfa_status(db: Session, user_id: int) -> MfaStatus:
    credential = db.scalar(select(MfaCredential).where(MfaCredential.user_id == user_id))
    return MfaStatus(
        enrolled=credential is not None,
        verified=bool(credential and credential.confirmed_at),
        verification_available=VERIFICATION_IMPLEMENTED,
        supported_methods=SUPPORTED_METHODS,
    )
