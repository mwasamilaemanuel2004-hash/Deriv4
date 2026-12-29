"""Scheduled reconciliation.

`app/reconcile.py` decides what an order's real state is; this module decides *when* to ask. It exists
because reconciliation was manual only: a fill that arrived after the last manual run stayed "submitted"
until a human pressed the button, which made every downstream number (exposure, P/L, the daily stop) wrong.

Rules kept intact:

* Nothing here places, cancels or retries an order. It only asks the venue and records what it says.
* An order younger than `RECONCILE_MIN_AGE_SECONDS` is left alone: the submit path is still settling.
* An order already checked within `RECONCILE_RECHECK_SECONDS` is skipped, so repeated cycles cannot hammer
  a provider or double-write events. That is the idempotency the directive asks for, expressed as
  "do not re-ask the same question at the same instant".
* A venue that is unreachable is retried on the next cycle, never interpreted as a fill or a cancel.
* The loop is off unless `RECONCILE_SCHEDULER_ENABLED=true` (AGENTS.md: provider-facing work is opt-in).
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import OrderAudit, ReconciliationEvent
from app.reconcile import reconcile_user

logger = logging.getLogger("deriv4.reconcile")

_open_outcomes = ("submitted", "partially_filled")
_user_locks: dict[int, asyncio.Lock] = {}
_state: dict = {
    "runs": 0,
    "last_run_at": None,
    "last_summary": None,
    "last_error": None,
}


def reset_state() -> None:
    """Tests and operators: forget the in-process scheduler history."""
    _state.update({"runs": 0, "last_run_at": None, "last_summary": None, "last_error": None})
    _user_locks.clear()


def _lock_for(user_id: int) -> asyncio.Lock:
    lock = _user_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _user_locks[user_id] = lock
    return lock


def due_audit_ids(
    db: Session,
    *,
    min_age_seconds: int | None = None,
    recheck_seconds: int | None = None,
    lookback_hours: int = 48,
    limit: int | None = None,
    user_id: int | None = None,
) -> list[int]:
    """Audit rows that are open, old enough to be stable, and not checked recently."""
    now = datetime.now(timezone.utc)
    min_age = settings.reconcile_min_age_seconds if min_age_seconds is None else min_age_seconds
    recheck = settings.reconcile_recheck_seconds if recheck_seconds is None else recheck_seconds
    limit = settings.reconcile_max_orders_per_cycle if limit is None else limit

    latest = (
        select(
            ReconciliationEvent.order_audit_id.label("audit_id"),
            func.max(ReconciliationEvent.created_at).label("last_at"),
        )
        .where(ReconciliationEvent.order_audit_id.is_not(None))
        .group_by(ReconciliationEvent.order_audit_id)
        .subquery()
    )
    query = (
        select(OrderAudit.id)
        .outerjoin(latest, latest.c.audit_id == OrderAudit.id)
        .where(
            OrderAudit.outcome.in_(_open_outcomes),
            OrderAudit.venue_order_id.is_not(None),
            OrderAudit.created_at <= now - timedelta(seconds=min_age),
            OrderAudit.created_at >= now - timedelta(hours=lookback_hours),
            or_(latest.c.last_at.is_(None), latest.c.last_at <= now - timedelta(seconds=recheck)),
        )
    )
    if user_id is not None:
        query = query.where(OrderAudit.user_id == user_id)
    query = query.order_by(OrderAudit.created_at).limit(limit)
    return [int(row) for row in db.scalars(query)]


async def reconcile_due(
    db: Session, *, limit_orders: int | None = None, user_id: int | None = None
) -> dict:
    """One scheduler cycle: reconcile every user with a due order, under that user's lock.

    `user_id` narrows the cycle to one user, for an operator re-run or a test.
    """
    audit_ids = due_audit_ids(db, limit=limit_orders, user_id=user_id)
    summary = {
        "due": len(audit_ids),
        "users": 0,
        "checked": 0,
        "updated": 0,
        "duplicates": 0,
        "stale": 0,
        "missing": 0,
        "unsupported": 0,
    }
    if not audit_ids:
        _finish(summary)
        return summary

    rows = list(db.scalars(select(OrderAudit).where(OrderAudit.id.in_(audit_ids))))
    by_user: dict[int, set[int]] = {}
    for row in rows:
        by_user.setdefault(row.user_id, set()).add(row.id)

    for user_id in list(by_user)[: settings.reconcile_max_users_per_cycle]:
        async with _lock_for(user_id):
            result = await reconcile_user(db, user_id, only_audit_ids=by_user[user_id])
        summary["users"] += 1
        for key in ("checked", "updated", "duplicates", "stale", "missing", "unsupported"):
            summary[key] += int(result.get(key, 0))

    _finish(summary)
    return summary


def _finish(summary: dict) -> None:
    _state["runs"] += 1
    _state["last_run_at"] = datetime.now(timezone.utc).isoformat()
    _state["last_summary"] = summary


def status(db: Session | None = None, *, user_id: int | None = None) -> dict:
    """What the scheduler is doing, and what it would do next. Never a guess about provider state."""
    payload = {
        "enabled": settings.reconcile_scheduler_enabled,
        "interval_seconds": settings.reconcile_interval_seconds,
        "min_age_seconds": settings.reconcile_min_age_seconds,
        "recheck_seconds": settings.reconcile_recheck_seconds,
        "max_users_per_cycle": settings.reconcile_max_users_per_cycle,
        "max_orders_per_cycle": settings.reconcile_max_orders_per_cycle,
        **{key: _state[key] for key in ("runs", "last_run_at", "last_summary", "last_error")},
    }
    if db is not None:
        payload["due_now"] = len(due_audit_ids(db, user_id=user_id))
    return payload


async def scheduler_loop() -> None:
    interval = max(30.0, float(settings.reconcile_interval_seconds))
    logger.info("reconciliation scheduler started (every %.0fs)", interval)
    while True:
        try:
            from app.database import SessionLocal

            with SessionLocal() as db:
                summary = await reconcile_due(db)
            if summary["due"]:
                logger.info(
                    "reconciliation cycle: %s due, %s checked, %s updated, %s missing, %s duplicates",
                    summary["due"],
                    summary["checked"],
                    summary["updated"],
                    summary["missing"],
                    summary["duplicates"],
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the loop must survive one bad cycle
            _state["last_error"] = f"{type(exc).__name__}: {exc}"[:300]
            logger.exception("reconciliation cycle failed")
        await asyncio.sleep(interval)
