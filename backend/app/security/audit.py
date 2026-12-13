"""Audit trail writer.

Audit records are committed on their own session so that they survive request
failures (for example a rejected login) and are never rolled back with the
business transaction they describe.
"""

import logging

from fastapi import Request
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.enums import AuditOutcome
from app.models import AuditEvent

logger = logging.getLogger(__name__)

REDACTED = "[redacted]"
SENSITIVE_KEYS = {
    "password",
    "token",
    "api_token",
    "access_token",
    "authorization",
    "secret",
    "private_key",
    "encrypted_token",
    "encrypted_credentials",
}


def _sanitize(detail: dict[str, object] | None) -> dict[str, object]:
    if not detail:
        return {}
    return {key: REDACTED if key.lower() in SENSITIVE_KEYS else value for key, value in detail.items()}


def record_audit(
    *,
    action: str,
    actor_user_id: int | None = None,
    resource_type: str = "",
    resource_id: str | int | None = None,
    outcome: AuditOutcome | str = AuditOutcome.SUCCESS,
    request: Request | None = None,
    detail: dict[str, object] | None = None,
    db: Session | None = None,
) -> None:
    """Persist an audit event. Never raises: auditing must not break a request."""

    if not settings.audit_log_enabled:
        return
    event = AuditEvent(
        actor_user_id=actor_user_id,
        action=action,
        resource_type=resource_type,
        resource_id=None if resource_id is None else str(resource_id),
        outcome=str(outcome),
        ip_address=(request.client.host if request and request.client else None),
        user_agent=(request.headers.get("user-agent", "")[:255] if request else None),
        detail=_sanitize(detail),
    )
    if db is None:
        session = SessionLocal()
        owned_session = True
    else:
        session = db
        owned_session = False
    try:
        session.add(event)
        session.commit()
    except Exception:  # pragma: no cover - defensive: audit must not break requests
        logger.exception("Failed to write audit event %s", action)
        session.rollback()
    finally:
        if owned_session:
            session.close()
