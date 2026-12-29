"""Reconciliation between what we recorded and what the venue actually holds.

Rules this module refuses to break:
  * An HTTP 200 on submission is not a fill. Only the venue's own order state decides.
  * Nothing here creates, cancels or retries an order. It records evidence and lets a human act.
  * A venue without an order-status endpoint reports `unsupported`, never a guess.
"""

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import binance_spot, bybit, okx
from app.connections import creds_for
from app.models import OrderAudit, ReconciliationEvent, VenueConnection
from app.venue_http import VenueHttpError

# Venue state -> the audit outcome we consider authoritative.
STATE_TO_OUTCOME = {
    "FILLED": "filled",
    "PARTIALLY_FILLED": "partially_filled",
    "CANCELED": "cancelled",
    "CANCELLED": "cancelled",
    "REJECTED": "rejected",
    "EXPIRED": "expired",
}

OPEN_STATES = {"NEW", "PARTIALLY_FILLED", "PARTIALLYFILLED", "PENDING"}


def extract_order_id(provider: str, order: dict | None) -> str | None:
    """Pull the venue's own id out of an order response, per adapter shape."""
    if not order:
        return None
    if provider == "binance":
        return str(order.get("orderId")) if order.get("orderId") is not None else None
    if provider == "bybit":
        result = order.get("result") or order
        return str(result.get("orderId")) if result.get("orderId") else None
    if provider == "okx":
        data = order.get("data") or [order]
        return str(data[0].get("ordId")) if data and data[0].get("ordId") else None
    if provider == "kraken":
        txids = order.get("txid") or []
        return str(txids[0]) if txids else None
    if provider == "oanda":
        fill = order.get("orderFillTransaction") or {}
        return str(fill.get("id")) if fill.get("id") else None
    if provider == "mt5_exness":
        return str(order.get("ticket")) if order.get("ticket") is not None else None
    return None


def split_source(source: str) -> tuple[str, str] | None:
    """`conn:bybit:demo` and `bybit-demo` both mean (bybit, demo)."""
    if source.startswith("conn:"):
        parts = source.split(":")
        if len(parts) == 3:
            return parts[1], parts[2]
        return None
    if "-" in source:
        provider, _, mode = source.rpartition("-")
        if mode in {"demo", "live"} and provider:
            return provider, mode
    return None


async def _binance_state(mode: str, symbol: str, order_id: str, creds) -> dict:
    payload = await binance_spot.order_status(symbol, order_id, mode, creds)
    return {"state": str(payload.get("status", "UNKNOWN")).upper(), "raw": payload}


async def _bybit_state(mode: str, symbol: str, order_id: str, creds) -> dict:
    payload = await bybit.order_status(symbol, order_id, mode, creds)
    return {"state": str(payload.get("orderStatus", "UNKNOWN")).upper(), "raw": payload}


async def _okx_state(mode: str, symbol: str, order_id: str, creds) -> dict:
    payload = await okx.order_status(symbol, order_id, mode, creds)
    return {"state": str(payload.get("state", "UNKNOWN")).upper(), "raw": payload}


STATE_FETCHERS = {
    "binance": _binance_state,
    "bybit": _bybit_state,
    "okx": _okx_state,
}


async def venue_state(provider: str, mode: str, symbol: str, order_id: str, creds) -> dict:
    fetcher = STATE_FETCHERS.get(provider)
    if fetcher is None:
        return {"state": "unsupported", "raw": None}
    try:
        return await fetcher(mode, symbol, order_id, creds)
    except VenueHttpError as exc:
        message = str(exc)
        # "order does not exist" is a real answer: we think we submitted, the venue has never heard of it.
        lowered = message.lower()
        if any(
            phrase in lowered
            for phrase in ("does not exist", "not found", "unknown order", "does not know")
        ):
            return {"state": "MISSING", "raw": None, "detail": message[:200]}
        return {"state": "unreachable", "raw": None, "detail": message[:200]}


def record(
    db: Session,
    *,
    user_id: int,
    provider_id: str,
    kind: str,
    severity: str,
    audit_id: int | None,
    detail: str,
) -> ReconciliationEvent:
    event = ReconciliationEvent(
        user_id=user_id,
        provider_id=provider_id,
        kind=kind,
        severity=severity,
        order_audit_id=audit_id,
        detail=detail[:1024],
        evidence={"source": "app/reconcile.py"},
    )
    db.add(event)
    return event


async def reconcile_user(
    db: Session,
    user_id: int,
    *,
    stale_minutes: int = 15,
    lookback_hours: int = 48,
    connection_id: int | None = None,
    only_audit_ids: set[int] | None = None,
) -> dict:
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback_hours)
    query = select(OrderAudit).where(
        OrderAudit.user_id == user_id,
        OrderAudit.outcome.in_(("submitted", "partially_filled")),
        OrderAudit.created_at >= cutoff,
    )
    # Per-account reconciliation: the audit row records which connection placed it.
    if connection_id is not None:
        query = query.where(OrderAudit.reason.like(f"%connection={connection_id}%"))
    if only_audit_ids is not None:
        if not only_audit_ids:
            return {"checked": 0, "updated": 0, "duplicates": 0, "stale": 0, "missing": 0, "unsupported": 0}
        query = query.where(OrderAudit.id.in_(only_audit_ids))
    rows = list(db.scalars(query))

    summary = {"checked": 0, "updated": 0, "duplicates": 0, "stale": 0, "missing": 0, "unsupported": 0}
    seen: dict[str, list[OrderAudit]] = {}
    for row in rows:
        if row.venue_order_id:
            seen.setdefault(row.venue_order_id, []).append(row)

    for order_id, group in seen.items():
        if len(group) > 1:
            summary["duplicates"] += 1
            record(
                db,
                user_id=user_id,
                provider_id=split_source(group[0].source)[0] if split_source(group[0].source) else "unknown",
                kind="duplicate_order",
                severity="critical",
                audit_id=group[0].id,
                detail=(
                    f"venue order {order_id} appears in {len(group)} audit rows "
                    f"(ids {[item.id for item in group]}). Investigate before any retry."
                ),
            )

    connections = {
        connection.id: connection
        for connection in db.scalars(
            select(VenueConnection).where(VenueConnection.user_id == user_id)
        )
    }

    for row in rows:
        parsed = split_source(row.source)
        if parsed is None or not row.venue_order_id:
            continue
        provider, mode = parsed
        creds = None
        if row.reason and "connection=" in row.reason:
            try:
                connection_id = int(row.reason.split("connection=")[1].split()[0])
            except (IndexError, ValueError):
                connection_id = None
            connection = connections.get(connection_id) if connection_id else None
            if connection is not None and connection.encrypted_credentials:
                creds = creds_for(connection)

        state = await venue_state(provider, mode, row.symbol, row.venue_order_id, creds)
        summary["checked"] += 1
        status = state["state"]
        row.venue_reported_status = status[:24]

        if status == "unsupported":
            summary["unsupported"] += 1
            continue
        if status == "MISSING":
            summary["missing"] += 1
            row.outcome = "unconfirmed"
            record(
                db,
                user_id=user_id,
                provider_id=provider,
                kind="missing_order",
                severity="critical",
                audit_id=row.id,
                detail=(
                    f"audit row {row.id} recorded {row.venue_order_id} as submitted, but {provider} "
                    f"does not know that id. The order may never have reached the book."
                ),
            )
            summary["updated"] += 1
            continue
        if status == "unreachable":
            continue

        if status in OPEN_STATES:
            age = datetime.now(timezone.utc) - row.created_at.replace(tzinfo=timezone.utc)
            if age > timedelta(minutes=stale_minutes):
                summary["stale"] += 1
                record(
                    db,
                    user_id=user_id,
                    provider_id=provider,
                    kind="stale_order",
                    severity="warning",
                    audit_id=row.id,
                    detail=(
                        f"order {row.venue_order_id} is still {status} after {age.total_seconds() / 60:.0f} "
                        "minutes; it was never confirmed as filled."
                    ),
                )
            continue

        outcome = STATE_TO_OUTCOME.get(status)
        if outcome and outcome != row.outcome:
            previous = row.outcome
            row.outcome = outcome
            summary["updated"] += 1
            record(
                db,
                user_id=user_id,
                provider_id=provider,
                kind="state_changed" if outcome in {"filled", "cancelled", "rejected"} else "fill_mismatch",
                severity="info" if outcome in {"filled", "cancelled"} else "warning",
                audit_id=row.id,
                detail=f"venue reports {status}: {previous} -> {outcome} for order {row.venue_order_id}",
            )

    db.commit()
    return summary
