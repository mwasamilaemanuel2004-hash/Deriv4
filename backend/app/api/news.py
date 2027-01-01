"""News and event intelligence API.

Read endpoints report what the engine knows and what it cannot reach. The
analysis endpoint is deterministic: the same item always produces the same
category, materiality and scenarios, and an unclassified item says so.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.enums import MarketDivision
from app.models import AuditEvent, MarketEvent, User
from app.news import store
from app.news.classify import default_divisions
from app.news.contracts import (
    ConfirmationStatus,
    EventCategory,
    RawItem,
    SourceTier,
)
from app.news.pipeline import (
    HOLD_MATERIALITY,
    MONITOR_WINDOW,
    EventPipeline,
    assess_records,
)
from app.news.ecb_rss import EcbFeedError, fetch_press_releases
from app.news.sec_edgar import SecEdgarError, fetch_company_submissions
from app.news.sources import news_sources
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/news", tags=["news"])

Reader = Annotated[User, Depends(require_permission("system.read"))]
Operator = Annotated[User, Depends(require_permission("system.operate"))]


class AnalyzeIn(BaseModel):
    source: str = Field(min_length=1, max_length=64)
    headline: str = Field(min_length=1, max_length=512)
    body: str = Field(default="", max_length=4000)
    url: str | None = Field(default=None, max_length=1024)
    tier: Literal["official", "primary_news", "secondary", "social", "unverified"] = "unverified"
    confirmation: Literal["rumour", "reported", "confirmed", "official", "retracted"] = "reported"
    symbols: list[str] = Field(default_factory=list, max_length=32)
    divisions: list[str] = Field(default_factory=list, max_length=7)
    published_at: datetime | None = None
    event_at: datetime | None = None
    consensus: str | None = Field(default=None, max_length=64)
    actual: str | None = Field(default=None, max_length=64)
    correction_of: str | None = Field(default=None, min_length=1, max_length=32)


def _item(body: AnalyzeIn) -> RawItem:
    return RawItem(
        source=body.source,
        headline=body.headline,
        body=body.body,
        url=body.url,
        tier=SourceTier(body.tier),
        confirmation=ConfirmationStatus(body.confirmation),
        symbols=tuple(body.symbols),
        divisions=tuple(body.divisions),
        published_at=body.published_at,
        event_at=body.event_at,
        consensus=body.consensus,
        actual=body.actual,
        correction_of=body.correction_of,
    )


def _source_audit_query(source_key: str):
    return select(AuditEvent).where(
        AuditEvent.action == "news_source_collect",
        AuditEvent.resource_type == "news_source",
        AuditEvent.resource_id == source_key,
    )


def _record_source_attempt(
    db: Session,
    *,
    actor_user_id: int,
    source_key: str = "sec_edgar",
    outcome: str,
    detail: dict[str, object],
) -> None:
    db.add(
        AuditEvent(
            actor_user_id=actor_user_id,
            action="news_source_collect",
            resource_type="news_source",
            resource_id=source_key,
            outcome=outcome,
            detail=detail,
        )
    )
    db.commit()


@router.get("/sources")
def list_sources(db: Annotated[Session, Depends(get_db)], _: Reader) -> dict[str, object]:
    sources = news_sources.describe()
    source_keys = {"company_disclosures": "sec_edgar", "macro_official": "ecb_press"}
    now = datetime.now(UTC)
    for source in sources:
        source_key = source_keys.get(str(source["key"]))
        if source_key is None:
            continue
        latest_attempt = db.execute(
            _source_audit_query(source_key)
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        latest_success = db.execute(
            _source_audit_query(source_key)
            .where(AuditEvent.outcome == "success")
            .order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc())
            .limit(1)
        ).scalar_one_or_none()
        configured = (
            bool(settings.sec_user_agent.strip() and settings.sec_company_cik.strip())
            if source_key == "sec_edgar"
            else True
        )
        success_at = latest_success.created_at if latest_success else None
        if success_at is not None:
            success_at = (
                success_at.replace(tzinfo=UTC) if success_at.tzinfo is None else success_at.astimezone(UTC)
            )
        success_fresh = success_at is not None and now - success_at <= timedelta(hours=24)
        if not configured:
            source["state"] = "credentials_missing"
            source["notes"] = "SEC_USER_AGENT and SEC_COMPANY_CIK are required."
        elif success_fresh and latest_attempt is not None and latest_attempt.outcome == "success":
            source["state"] = "connected"
            source["notes"] = "Official source fetch succeeded within the last 24 hours."
        else:
            source["state"] = "unavailable"
            source["notes"] = (
                "Source adapter is implemented but not currently verified; latest successful fetch "
                "is absent, stale, or followed by a failed attempt."
            )
        source["connected"] = source["state"] == "connected"
        source["last_attempt_at"] = latest_attempt.created_at.isoformat() if latest_attempt else None
        source["last_success_at"] = success_at.isoformat() if success_at else None
        source["freshness"] = "unverified" if success_at is None else "fresh" if success_fresh else "stale"
        source["last_error"] = (
            latest_attempt.detail.get("error_code")
            if latest_attempt is not None and latest_attempt.outcome != "success"
            else None
        )
    connected = sum(1 for source in sources if source["connected"])
    return {
        "sources": sources,
        "summary": {
            "total": len(sources),
            "connected": connected,
            "note": (
                "Only a successful, recent provider fetch is marked connected. "
                "A missing or stale feed is never represented as a quiet market."
            ),
        },
    }


@router.post("/collect/sec")
def collect_sec_edgar(db: Annotated[Session, Depends(get_db)], actor: Operator) -> dict[str, object]:
    """Collect recent filings for the one operator-configured SEC CIK.

    This is an explicit, admin/operator-triggered read-only collection. It does
    not accept URLs or CIKs from the request and never grants execution authority.
    """
    if not settings.sec_user_agent.strip() or not settings.sec_company_cik.strip():
        _record_source_attempt(
            db,
            actor_user_id=actor.id,
            outcome="failure",
            detail={"error_code": "SEC_EDGAR_NOT_CONFIGURED"},
        )
        raise HTTPException(status_code=503, detail="SEC_EDGAR_NOT_CONFIGURED")
    try:
        items = fetch_company_submissions(
            cik=settings.sec_company_cik,
            user_agent=settings.sec_user_agent,
            timeout_seconds=settings.sec_timeout_seconds,
        )
    except ValueError as exc:
        _record_source_attempt(
            db,
            actor_user_id=actor.id,
            outcome="failure",
            detail={"error_code": "SEC_EDGAR_CONFIGURATION_INVALID"},
        )
        raise HTTPException(status_code=503, detail="SEC_EDGAR_CONFIGURATION_INVALID") from exc
    except SecEdgarError as exc:
        _record_source_attempt(
            db,
            actor_user_id=actor.id,
            outcome="failure",
            detail={"error_code": str(exc)},
        )
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    created = 0
    duplicates = 0
    now = datetime.now(UTC)
    for item in items:
        result = EventPipeline().ingest(item, now=now)
        _, was_created = store.record_event(db, result.record)
        created += int(was_created)
        duplicates += int(not was_created)
    db.commit()
    _record_source_attempt(
        db,
        actor_user_id=actor.id,
        outcome="success",
        detail={
            "items_received": len(items),
            "events_created": created,
            "duplicates": duplicates,
        },
    )
    return {
        "source": "sec_edgar",
        "fetch_status": "success",
        "items_received": len(items),
        "events_created": created,
        "duplicates": duplicates,
        "note": "Official filings are evidence, not trading instructions.",
    }


@router.post("/collect/ecb")
def collect_ecb_press_releases(
    db: Annotated[Session, Depends(get_db)], actor: Operator
) -> dict[str, object]:
    """Collect the fixed official ECB RSS feed; callers cannot supply a URL."""
    try:
        items = fetch_press_releases()
    except ValueError as exc:
        _record_source_attempt(
            db,
            actor_user_id=actor.id,
            source_key="ecb_press",
            outcome="failure",
            detail={"error_code": "ECB_CONFIGURATION_INVALID"},
        )
        raise HTTPException(status_code=503, detail="ECB_CONFIGURATION_INVALID") from exc
    except EcbFeedError as exc:
        _record_source_attempt(
            db,
            actor_user_id=actor.id,
            source_key="ecb_press",
            outcome="failure",
            detail={"error_code": str(exc)},
        )
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    created = 0
    duplicates = 0
    now = datetime.now(UTC)
    for item in items:
        result = EventPipeline().ingest(item, now=now)
        _, was_created = store.record_event(db, result.record)
        created += int(was_created)
        duplicates += int(not was_created)
    db.commit()
    _record_source_attempt(
        db,
        actor_user_id=actor.id,
        source_key="ecb_press",
        outcome="success",
        detail={"items_received": len(items), "events_created": created, "duplicates": duplicates},
    )
    return {
        "source": "ecb_press",
        "fetch_status": "success",
        "items_received": len(items),
        "events_created": created,
        "duplicates": duplicates,
        "note": "Official ECB releases are macroeconomic evidence, not trading instructions.",
    }


@router.get("/categories")
def list_categories(_: Reader) -> dict[str, object]:
    return {
        "categories": [
            {"category": category.value, "default_divisions": list(default_divisions(category))}
            for category in EventCategory
        ],
        "hold_materiality": HOLD_MATERIALITY,
        "monitor_window_hours": MONITOR_WINDOW.total_seconds() / 3600,
    }


@router.post("/analyze")
def analyze(body: AnalyzeIn, _: Reader) -> dict[str, object]:
    """Classify one item without touching the monitor.

    Useful for reviewing a headline before an adapter exists, and for tests: the
    analysis is pure, so the same input cannot produce a different answer.
    """

    engine = EventPipeline()
    result = engine.ingest(_item(body), now=datetime.now(UTC))
    return {
        "record": result.record.as_dict(),
        "duplicate": result.duplicate,
        "disclaimer": (
            "Scenarios are hypotheses, not forecasts. Materiality ranks attention; "
            "it is not a probability of profit."
        ),
    }


@router.post("/events")
def ingest_event(body: AnalyzeIn, db: Annotated[Session, Depends(get_db)], _: Operator) -> dict[str, object]:
    """Record an event, collapsing syndicated duplicates.

    The engine analyses the item, then the row is written through
    ``app.news.store``. The ``duplicate`` flag reports that the identity already
    existed; the stored interpretation is only replaced by an equal or stronger
    one.
    """

    if body.correction_of is not None:
        original = db.execute(
            select(MarketEvent).where(MarketEvent.event_id == body.correction_of)
        ).scalar_one_or_none()
        if original is None:
            raise HTTPException(status_code=404, detail="NEWS_CORRECTION_TARGET_NOT_FOUND")

    now = datetime.now(UTC)
    result = EventPipeline().ingest(_item(body), now=now)
    if body.correction_of == result.record.event_id:
        raise HTTPException(status_code=409, detail="NEWS_EVENT_CANNOT_CORRECT_ITSELF")
    stored, created = store.record_event(db, result.record)
    db.commit()
    return {
        "record": stored.as_dict(),
        "duplicate": not created,
        "stored": created,
    }


@router.get("/events")
def list_events(
    db: Annotated[Session, Depends(get_db)],
    _: Reader,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, object]:
    return {"events": [event.as_dict() for event in store.list_events(db, limit=limit)]}


@router.get("/assessment")
def assessment(
    db: Annotated[Session, Depends(get_db)],
    _: Reader,
    division: Annotated[list[str], Query()] = [],  # noqa: B006 - FastAPI query default
) -> dict[str, object]:
    """What the stored events would tell Mother Brain about these markets now."""

    if not division:
        raise HTTPException(status_code=422, detail="at least one division is required")
    valid = {member.value for member in MarketDivision}
    unknown = sorted(name for name in division if name not in valid)
    if unknown:
        raise HTTPException(status_code=422, detail=f"unknown division(s): {', '.join(unknown)}")
    now = datetime.now(UTC)
    events = store.recent(db, now=now)
    return assess_records(events, divisions=tuple(division), now=now).as_dict()
