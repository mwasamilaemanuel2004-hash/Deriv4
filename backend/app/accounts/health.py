"""Connection health: the difference between a stored credential and a working one.

Phase 4 already answers "did this credential connect?" once, at `connections.verify()`. This module adds the part an
operator needs over time: a status vocabulary, a probe that cannot crash its neighbours, latency, the last failure
reason, and a row per connection that survives a restart.

Rule kept in code: a connection is never ``CONNECTED`` because credentials exist. Only a provider response that
returned an account can set that status.
"""

import time
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts import connections as connection_service
from app.accounts import venues
from app.models import ConnectionHealth
from app.security.audit import record_audit

CONFIGURED = "CONFIGURED"
CONNECTED = "CONNECTED"
DEGRADED = "DEGRADED"
DISCONNECTED = "DISCONNECTED"
AUTH_FAILED = "AUTH_FAILED"
RATE_LIMITED = "RATE_LIMITED"
EXPIRED = "EXPIRED"
UNKNOWN = "UNKNOWN"

STATUSES = (CONFIGURED, CONNECTED, DEGRADED, DISCONNECTED, AUTH_FAILED, RATE_LIMITED, EXPIRED, UNKNOWN)

#: Health older than this is reported as stale rather than trusted.
FRESH_FOR = timedelta(minutes=15)

_RATE_LIMIT_WORDS = ("rate limit", "too many requests", "429", "ratelimit")
_EXPIRY_WORDS = ("expired", "expiry", "expire")
_AUTH_WORDS = ("unauthor", "invalid api", "signature", "authentication", "forbidden", "401", "403")


def classify_reason(reason: str) -> str:
    """Classify a failure the service already turned into a sentence, e.g. a `degraded` verification."""
    lowered = reason.lower()
    if any(word in lowered for word in _RATE_LIMIT_WORDS):
        return RATE_LIMITED
    if any(word in lowered for word in _EXPIRY_WORDS):
        return EXPIRED
    if any(word in lowered for word in _AUTH_WORDS) or "revoked" in lowered:
        return AUTH_FAILED
    if any(word in lowered for word in ("unavailable", "timed out", "timeout", "connection")):
        return DISCONNECTED
    return DEGRADED


def _aware(value: datetime) -> datetime:
    """SQLite hands back naive datetimes; Postgres does not. Treat a naive value as UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def classify(exc: BaseException) -> tuple[str, str]:
    """Map an exception to a status and a safe, credential-free reason."""
    if isinstance(exc, connection_service.ConnectionError):
        return CONFIGURED, exc.message
    if isinstance(exc, venues.VenueAuthError):
        return AUTH_FAILED, exc.message
    if isinstance(exc, venues.VenuePermissionError):
        return DEGRADED, exc.message
    if isinstance(exc, venues.VenueUnavailable):
        return DISCONNECTED, exc.message
    message = f"{type(exc).__name__}: {exc}"
    lowered = message.lower()
    if any(word in lowered for word in _RATE_LIMIT_WORDS):
        return RATE_LIMITED, "the venue is rate limiting this account"
    if any(word in lowered for word in _EXPIRY_WORDS):
        return EXPIRED, "the venue reports the credential has expired"
    if any(word in lowered for word in _AUTH_WORDS):
        return AUTH_FAILED, "the venue refused the credential"
    if isinstance(exc, (TimeoutError, OSError)):
        return DISCONNECTED, "the venue did not answer in time"
    return UNKNOWN, "the probe failed for an unclassified reason"


def _row(session: Session, user_id: int, venue: str, environment: str) -> ConnectionHealth | None:
    return session.execute(
        select(ConnectionHealth).where(
            ConnectionHealth.user_id == user_id,
            ConnectionHealth.venue == venue,
            ConnectionHealth.environment == environment,
        )
    ).scalar_one_or_none()


def probe(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str = "live",
    label: str = "",
    base_url: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Probe one connection and persist the outcome. A failure here never propagates to other connections."""
    moment = now or datetime.now(UTC)
    started = time.perf_counter()
    status: str
    reason = ""
    try:
        view = connection_service.verify(
            session,
            user_id=user_id,
            venue=venue,
            environment=environment,
            label=label,
            base_url=base_url,
            now=moment,
        )
        if view.verified:
            status, reason = CONNECTED, ""
        else:
            reason = str(view.as_dict().get("last_error") or view.as_dict().get("status") or "not verified")
            status = classify_reason(reason)
    except Exception as exc:  # noqa: BLE001 - a probe must classify, never propagate
        status, reason = classify(exc)
    latency_ms = round((time.perf_counter() - started) * 1000, 2)

    row = _row(session, user_id, venue, environment)
    if row is None:
        row = ConnectionHealth(user_id=user_id, venue=venue, environment=environment)
        session.add(row)
    row.status = status
    row.latency_ms = latency_ms
    row.checked_at = moment
    if status == CONNECTED:
        row.last_success_at = moment
        row.failure_reason = ""
    else:
        row.last_failure_at = moment
        row.failure_reason = reason[:200]
    session.commit()
    record_audit(
        action="connection.health_probe",
        actor_user_id=user_id,
        resource_type="connection_health",
        resource_id=f"{venue}:{environment}",
        outcome="success" if status == CONNECTED else "failure",
        detail={"status": status, "latency_ms": latency_ms},
        db=session,
    )
    return view_of(row, now=moment)


def view_of(row: ConnectionHealth, *, now: datetime | None = None) -> dict[str, Any]:
    """A safe health payload: no credentials, no provider payloads."""
    moment = now or datetime.now(UTC)
    checked = _aware(row.checked_at) if row.checked_at else None
    return {
        "venue": row.venue,
        "environment": row.environment,
        "status": row.status,
        "latency_ms": row.latency_ms,
        "checked_at": checked.isoformat() if checked else None,
        "last_success_at": row.last_success_at.isoformat() if row.last_success_at else None,
        "last_failure_at": row.last_failure_at.isoformat() if row.last_failure_at else None,
        "failure_reason": row.failure_reason or "",
        "stale": bool(checked is None or (moment - checked) > FRESH_FOR),
    }


def current(
    session: Session, *, user_id: int, venue: str, environment: str = "live"
) -> dict[str, Any] | None:
    row = _row(session, user_id, venue, environment)
    if row is None:
        return None
    return view_of(row)
