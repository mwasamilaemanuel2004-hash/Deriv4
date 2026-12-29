"""Intelligence endpoints: performance, detectors and incident diagnosis.

Read-only by design. Nothing here places an order, retries one, or changes a permission; it exists so the desk
(and Mother Brain) can act on evidence instead of impressions.
"""

from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import capabilities, detection, diagnosis, performance
from app.database import get_db
from app.models import OrderAudit, ReconciliationEvent, TickSample, Trade, User
from app.security import get_current_user

router = APIRouter(prefix="/api/intelligence", tags=["intelligence"])

DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


@router.get("/capabilities")
def provider_capabilities() -> dict:
    """What each provider can do today, and what every claim rests on."""
    return {"summary": capabilities.summary(), "providers": capabilities.all_matrices()}


@router.get("/capabilities/{provider_id}")
def provider_capability(provider_id: str) -> dict:
    try:
        rows = capabilities.matrix(provider_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="No such provider in the catalogue.") from exc
    return {
        "provider_id": provider_id,
        "capabilities": [row.as_dict() for row in rows],
        "verified": [row.capability for row in rows if row.status == capabilities.VERIFIED],
    }


@router.get("/performance")
def trade_performance(
    user: CurrentUser,
    db: DbSession,
    min_sample: int = Query(default=performance.DEFAULT_MIN_SAMPLE, ge=5, le=1000),
) -> dict:
    """How the settled trades actually performed, with `None` wherever the sample cannot support a number."""
    rows = list(
        db.scalars(
            select(Trade)
            .where(Trade.user_id == user.id, Trade.profit.is_not(None))
            .order_by(Trade.created_at)
        )
    )
    return performance.metrics(performance.from_trades(rows), min_sample=min_sample)


@router.get("/detectors/{symbol}")
def symbol_detectors(
    symbol: str,
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=2000, ge=50, le=20000),
    max_gap_seconds: int = Query(default=120, ge=5, le=3600),
) -> dict:
    """Data quality, volatility, structure and anomaly findings for one symbol's stored ticks."""
    rows = list(
        db.scalars(
            select(TickSample)
            .where(TickSample.symbol == symbol)
            .order_by(TickSample.epoch.desc())
            .limit(limit)
        )
    )
    ticks = sorted(((row.epoch, row.quote) for row in rows), key=lambda item: item[0])
    findings = detection.detect_all(ticks, max_gap_seconds=max_gap_seconds)
    findings.extend(detection.group(detection.anomaly(ticks)))
    grouped = detection.group(
        [
            detection.Finding(
                detector=item["detector"],
                subject=item["subject"],
                severity=item["severity"],
                confidence=item["confidence"],
                evidence=item["evidence"],
                recommendation=item["recommendation"],
            )
            for item in findings
        ]
    )
    return {
        "symbol": symbol,
        "ticks": len(ticks),
        "span_seconds": (ticks[-1][0] - ticks[0][0]) if len(ticks) > 1 else 0,
        "worst_severity": detection.worst_severity(grouped),
        "findings": grouped,
    }


@router.get("/incidents")
def incidents(
    user: CurrentUser,
    db: DbSession,
    hours: int = Query(default=48, ge=1, le=720),
    stale_minutes: int = Query(default=15, ge=0, le=1440),
) -> dict:
    """Why recent orders did not do what they were supposed to, with the evidence behind each cause."""
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    audits = list(
        db.scalars(
            select(OrderAudit)
            .where(OrderAudit.user_id == user.id, OrderAudit.created_at >= since)
            .order_by(OrderAudit.created_at.desc())
            .limit(500)
        )
    )
    audit_ids = [row.id for row in audits]
    reconciliations = (
        list(
            db.scalars(
                select(ReconciliationEvent).where(
                    ReconciliationEvent.user_id == user.id,
                    ReconciliationEvent.order_audit_id.in_(audit_ids),
                )
            )
        )
        if audit_ids
        else []
    )
    found = diagnosis.diagnose(audits=audits, reconciliations=reconciliations, stale_minutes=stale_minutes)
    return {"window_hours": hours, "incidents": found, "summary": diagnosis.summarise(found)}


@router.get("/incidents/{audit_id}")
def incident_detail(audit_id: int, user: CurrentUser, db: DbSession) -> dict:
    row = db.get(OrderAudit, audit_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(status_code=404, detail="No such order audit record.")
    incident = diagnosis.classify_audit(row)
    return {
        "order_audit": {
            "id": row.id,
            "symbol": row.symbol,
            "contract_type": row.contract_type,
            "stake": str(row.stake),
            "outcome": row.outcome,
            "reason": row.reason,
            "venue_order_id": row.venue_order_id,
            "created_at": row.created_at,
        },
        "incident": incident.as_dict() if incident else None,
        "verdict": "no fault found in this record" if incident is None else incident.cause,
    }
