"""Alert delivery read API.

Reads what the delivery table says. A sweep can be triggered by an operator, and
does the same work as the scheduled job; the response reports what each channel
did, including "unavailable" when no webhook is configured.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.alerts import service, sweep
from app.alerts.channels import default_channels
from app.config import settings
from app.database import get_db
from app.models import User
from app.security.audit import record_audit
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/alerts", tags=["alerts"])

DbSession = Annotated[Session, Depends(get_db)]
Reader = Annotated[User, Depends(require_permission("system.read"))]
Operator = Annotated[User, Depends(require_permission("system.operate"))]


@router.get("")
def list_alerts(
    db: DbSession,
    _: Reader,
    limit: int = Query(default=50, ge=1, le=200),
    status: Literal["pending", "delivered", "failed", "suppressed", "unavailable"] | None = None,
) -> dict[str, object]:
    rows = service.list_deliveries(db, limit=limit, status=status)
    return {
        "deliveries": [
            {
                "dedupe_key": row.dedupe_key,
                "channel": row.channel,
                "kind": row.kind,
                "severity": row.severity,
                "subject": row.subject,
                "source": row.source,
                "status": row.status,
                "attempts": row.attempts,
                "last_error": row.last_error,
                "delivered_at": row.delivered_at.isoformat() if row.delivered_at else None,
                "next_attempt_at": row.next_attempt_at.isoformat() if row.next_attempt_at else None,
                "updated_at": row.updated_at.isoformat(),
            }
            for row in rows
        ],
        "summary": service.summary(db),
    }


@router.get("/channels")
def list_channels(_: Reader) -> dict[str, object]:
    channels = default_channels(
        webhook_url=settings.alert_webhook_url,
        timeout_seconds=settings.alert_webhook_timeout_seconds,
    )
    return {
        "channels": service.channel_states(channels),
        "note": (
            "A channel is available only when it is configured. The local sink records every alert; "
            "the webhook stays unconfigured until ALERT_WEBHOOK_URL is set."
        ),
    }


@router.post("/sweep")
def run_sweep(db: DbSession, user: Operator) -> dict[str, object]:
    """Collect and deliver now. Same code path as the `alerts.sweep` job."""

    outcome = sweep.run(db, now=datetime.now(UTC))
    record_audit(
        action="alerts.sweep",
        actor_user_id=user.id,
        resource_type="alert_delivery",
        detail=outcome.as_dict(),
        db=db,
    )
    return outcome.as_dict()
