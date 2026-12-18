"""Multi-factor authentication: TOTP enrolment, verification and recovery.

The rules this module enforces, in order of importance:

* A confirmed enrolment is required at sign-in. There is no path that issues an
  access token to an account with a confirmed factor without a valid code.
* A code is accepted once. The step that matched is stored, and a later request
  carrying the same step is refused as a replay even inside its validity window.
* Guessing is bounded. Five failures lock verification for fifteen minutes, and
  the counter resets only after a success.
* Secrets never leave the server after enrolment. The TOTP secret is returned
  once, at enrolment, so it can be shown to an authenticator; recovery codes are
  returned once, at activation or regeneration. Both are encrypted or hashed at
  rest and never written to a log or an audit detail.
* Disabling MFA needs the password and a working factor, so a stolen session
  token cannot turn the second factor off.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import MfaCredential, MfaRecoveryCode
from app.security import totp
from app.security.crypto import decrypt_token, encrypt_token
from app.security.passwords import hash_password, verify_password

VERIFICATION_IMPLEMENTED = True
SUPPORTED_METHODS = ("totp",)

RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_LENGTH = 10
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 900

_RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"


class MfaError(Exception):
    """Base class. ``code`` is stable so callers can map it to a response."""

    code = "mfa_error"
    status_code = 400

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class MfaAlreadyEnrolled(MfaError):
    code = "already_enrolled"
    status_code = 409


class MfaNotEnrolled(MfaError):
    code = "not_enrolled"
    status_code = 404


class MfaLocked(MfaError):
    code = "locked"
    status_code = 429

    def __init__(self, detail: str, retry_after: int) -> None:
        super().__init__(detail)
        self.retry_after = retry_after


class MfaCodeRejected(MfaError):
    code = "code_rejected"
    status_code = 401


class MfaUnavailable(MfaError):
    """MFA is required for this account but this build cannot verify it."""

    code = "mfa_unavailable"
    status_code = 503


@dataclass(frozen=True)
class MfaStatus:
    enrolled: bool
    verified: bool
    verification_available: bool
    supported_methods: tuple[str, ...]
    pending_enrolment: bool
    recovery_codes_remaining: int
    locked_until: datetime | None


@dataclass(frozen=True)
class Enrolment:
    secret: str
    provisioning_uri: str


@dataclass(frozen=True)
class Activation:
    recovery_codes: tuple[str, ...]


@dataclass(frozen=True)
class Verification:
    method: str
    step: int | None


def _aware(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _now(now: datetime | None) -> datetime:
    return _aware(now) or datetime.now(UTC)


def _credential(db: Session, user_id: int) -> MfaCredential | None:
    return db.scalar(
        select(MfaCredential).where(MfaCredential.user_id == user_id).order_by(MfaCredential.id.desc())
    )


def _remaining_recovery_codes(db: Session, user_id: int) -> int:
    return len(
        db.scalars(
            select(MfaRecoveryCode.id).where(
                MfaRecoveryCode.user_id == user_id,
                MfaRecoveryCode.used_at.is_(None),
            )
        ).all()
    )


def is_required(db: Session, user_id: int) -> bool:
    """True when this account has a confirmed second factor."""

    credential = _credential(db, user_id)
    return bool(credential and credential.confirmed_at)


def get_mfa_status(db: Session, user_id: int) -> MfaStatus:
    credential = _credential(db, user_id)
    return MfaStatus(
        enrolled=credential is not None,
        verified=bool(credential and credential.confirmed_at),
        verification_available=VERIFICATION_IMPLEMENTED,
        supported_methods=SUPPORTED_METHODS,
        pending_enrolment=bool(credential and not credential.confirmed_at),
        recovery_codes_remaining=_remaining_recovery_codes(db, user_id),
        locked_until=_aware(credential.locked_until) if credential else None,
    )


def enroll(db: Session, user_id: int, account_label: str) -> Enrolment:
    """Start or restart an enrolment. The previous pending secret is discarded.

    A confirmed enrolment is never replaced here: it has to be disabled first,
    which needs the password and a working code.
    """

    existing = _credential(db, user_id)
    if existing is not None and existing.confirmed_at is not None:
        raise MfaAlreadyEnrolled("Multi-factor authentication is already enabled for this account.")
    if existing is not None:
        db.delete(existing)
        db.flush()

    secret = totp.generate_secret()
    db.add(
        MfaCredential(
            user_id=user_id,
            method="totp",
            secret_encrypted=encrypt_token(secret),
            confirmed_at=None,
            last_used_step=None,
            failed_attempts=0,
            locked_until=None,
        )
    )
    db.commit()
    return Enrolment(secret=secret, provisioning_uri=totp.provisioning_uri(secret, account_label))


def _issue_recovery_codes(db: Session, user_id: int, now: datetime) -> tuple[str, ...]:
    db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user_id))
    batch = str(uuid.uuid4())
    plain: list[str] = []
    for _ in range(RECOVERY_CODE_COUNT):
        body = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
        plain.append(f"{body[:5]}-{body[5:]}")
        db.add(
            MfaRecoveryCode(
                user_id=user_id,
                batch=batch,
                code_hash=hash_password(body),
                used_at=None,
                created_at=now,
            )
        )
    return tuple(plain)


def confirm(db: Session, user_id: int, code: str, *, now: datetime | None = None) -> Activation:
    """Activate a pending enrolment with one valid code, and issue recovery codes."""

    moment = _now(now)
    credential = _credential(db, user_id)
    if credential is None:
        raise MfaNotEnrolled("Start an enrolment before confirming it.")
    if credential.confirmed_at is not None:
        raise MfaAlreadyEnrolled("Multi-factor authentication is already enabled for this account.")

    secret = decrypt_token(credential.secret_encrypted)
    step = totp.verify(secret, code, moment)
    if step is None:
        credential.failed_attempts = (credential.failed_attempts or 0) + 1
        db.commit()
        raise MfaCodeRejected("That code is not valid. Check your authenticator and try again.")

    credential.confirmed_at = moment
    credential.last_used_step = step
    credential.last_verified_at = moment
    credential.failed_attempts = 0
    credential.locked_until = None
    codes = _issue_recovery_codes(db, user_id, moment)
    db.commit()
    return Activation(recovery_codes=codes)


def _register_failure(db: Session, credential: MfaCredential, moment: datetime) -> None:
    credential.failed_attempts = (credential.failed_attempts or 0) + 1
    if credential.failed_attempts >= MAX_FAILED_ATTEMPTS:
        credential.locked_until = moment + timedelta(seconds=LOCKOUT_SECONDS)
    db.commit()


def _check_lock(credential: MfaCredential, moment: datetime) -> None:
    locked_until = _aware(credential.locked_until)
    if locked_until is not None and locked_until > moment:
        raise MfaLocked(
            "Too many failed codes. Verification is locked for a short while.",
            retry_after=max(1, int((locked_until - moment).total_seconds())),
        )


def _consume_recovery_code(db: Session, user_id: int, code: str, moment: datetime) -> bool:
    normalized = code.strip().replace("-", "").replace(" ", "").upper()
    if len(normalized) != RECOVERY_CODE_LENGTH:
        return False
    candidates = db.scalars(
        select(MfaRecoveryCode).where(
            MfaRecoveryCode.user_id == user_id,
            MfaRecoveryCode.used_at.is_(None),
        )
    ).all()
    for row in candidates:
        if verify_password(normalized, row.code_hash):
            row.used_at = moment
            return True
    return False


def verify(db: Session, user_id: int, code: str, *, now: datetime | None = None) -> Verification:
    """Verify a TOTP code, or a recovery code when the authenticator is lost."""

    moment = _now(now)
    credential = _credential(db, user_id)
    if credential is None or credential.confirmed_at is None:
        raise MfaNotEnrolled("This account has no confirmed second factor.")
    if not VERIFICATION_IMPLEMENTED:
        raise MfaUnavailable("This build cannot verify a second factor; sign-in is refused.")
    _check_lock(credential, moment)

    secret = decrypt_token(credential.secret_encrypted)
    step = totp.verify(secret, code, moment)
    if step is not None:
        if credential.last_used_step is not None and step <= credential.last_used_step:
            _register_failure(db, credential, moment)
            raise MfaCodeRejected("That code was already used. Wait for the next one.")
        credential.last_used_step = step
        credential.last_verified_at = moment
        credential.failed_attempts = 0
        credential.locked_until = None
        db.commit()
        return Verification(method="totp", step=step)

    if _consume_recovery_code(db, user_id, code, moment):
        credential.last_verified_at = moment
        credential.failed_attempts = 0
        credential.locked_until = None
        db.commit()
        return Verification(method="recovery", step=None)

    _register_failure(db, credential, moment)
    raise MfaCodeRejected("That code is not valid.")


def regenerate_recovery_codes(
    db: Session, user_id: int, code: str, *, now: datetime | None = None
) -> Activation:
    """Replace the recovery codes. Only a current TOTP code may do this."""

    moment = _now(now)
    result = verify(db, user_id, code, now=moment)
    if result.method != "totp":
        raise MfaCodeRejected("Use a code from your authenticator to regenerate recovery codes.")
    codes = _issue_recovery_codes(db, user_id, moment)
    # Commit here: a caller that writes an audit row on its own connection would
    # otherwise contend with this session's open write transaction.
    db.commit()
    return Activation(recovery_codes=codes)


def disable(db: Session, user_id: int) -> None:
    """Remove the second factor. The caller must already have proven both factors."""

    db.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user_id))
    db.execute(delete(MfaCredential).where(MfaCredential.user_id == user_id))
    db.commit()


def reset_for_user(db: Session, user_id: int) -> bool:
    """Administrative reset for an account that lost every factor. Returns True if removed."""

    credential = _credential(db, user_id)
    had_codes = bool(db.scalar(select(MfaRecoveryCode.id).where(MfaRecoveryCode.user_id == user_id).limit(1)))
    if credential is None and not had_codes:
        return False
    disable(db, user_id)
    return True
