"""Retention for the append-only tables.

`order_audit` and `tick_samples` grow without bound; ticks are market history and cheap to drop, audit
rows are the record of what the desk did and must live much longer. `purge_expired` is called by a
background task in the app lifespan and can also be called directly (tests, cron, one-off operator work).
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import OrderAudit, TickSample

logger = logging.getLogger("deriv4.retention")


@dataclass
class PurgeResult:
    ticks_deleted: int
    audit_deleted: int


def purge_expired(db: Session) -> PurgeResult:
    now = datetime.now(timezone.utc)
    tick_cutoff = now - timedelta(days=settings.tick_retention_days)
    audit_cutoff = now - timedelta(days=settings.audit_retention_days)

    tick_epoch = int(tick_cutoff.timestamp())
    ticks_deleted = int(
        db.execute(delete(TickSample).where(TickSample.epoch < tick_epoch)).rowcount or 0
    )
    audit_deleted = int(
        db.execute(delete(OrderAudit).where(OrderAudit.created_at < audit_cutoff)).rowcount or 0
    )
    db.commit()
    if ticks_deleted or audit_deleted:
        logger.info(
            "retention purge: %s ticks older than %s days, %s audit rows older than %s days",
            ticks_deleted,
            settings.tick_retention_days,
            audit_deleted,
            settings.audit_retention_days,
        )
    return PurgeResult(ticks_deleted=ticks_deleted, audit_deleted=audit_deleted)


def retention_counts(db: Session) -> dict[str, int]:
    tick_cutoff = int((datetime.now(timezone.utc) - timedelta(days=settings.tick_retention_days)).timestamp())
    audit_cutoff = datetime.now(timezone.utc) - timedelta(days=settings.audit_retention_days)
    return {
        "ticks_total": int(db.scalar(select(func.count(TickSample.id))) or 0),
        "ticks_expired": int(
            db.scalar(select(func.count(TickSample.id)).where(TickSample.epoch < tick_cutoff)) or 0
        ),
        "audit_total": int(db.scalar(select(func.count(OrderAudit.id))) or 0),
        "audit_expired": int(
            db.scalar(select(func.count(OrderAudit.id)).where(OrderAudit.created_at < audit_cutoff))
            or 0
        ),
    }
