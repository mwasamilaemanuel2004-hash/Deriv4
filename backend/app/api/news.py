"""News and event intelligence API.

Read endpoints report what the engine knows and what it cannot reach. The
analysis endpoint is deterministic: the same item always produces the same
category, materiality and scenarios, and an unclassified item says so.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.enums import MarketDivision
from app.models import User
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
    )


@router.get("/sources")
def list_sources(_: Reader) -> dict[str, object]:
    sources = news_sources.describe()
    sec_configured = bool(settings.sec_user_agent.strip() and settings.sec_company_cik.strip())
    for source in sources:
        if source["key"] == "company_disclosures" and sec_configured:
            source["state"] = "unavailable"
            source["notes"] = (
                "SEC EDGAR is configured for operator-triggered collection; no successful deployment fetch has been verified."
            )
    return {
        "sources": sources,
        "summary": {
            "total": len(sources),
            "connected": sum(1 for source in sources if source["connected"]),
            "note": (
                "No source is verified connected. SEC EDGAR has an operator-triggered collector, but it remains unverified until configured and successfully fetched. Events can be "
                "analysed when supplied, but nothing is fetched automatically."
            ),
        },
    }


@router.post("/collect/sec")
def collect_sec_edgar(db: Annotated[Session, Depends(get_db)], _: Operator) -> dict[str, object]:
    """Collect recent filings for the one operator-configured SEC CIK.

    This is an explicit, admin/operator-triggered read-only collection. It does
    not accept URLs or CIKs from the request and never grants execution authority.
    """
    if not settings.sec_user_agent.strip() or not settings.sec_company_cik.strip():
        raise HTTPException(status_code=503, detail="SEC_EDGAR_NOT_CONFIGURED")
    try:
        items = fetch_company_submissions(
            cik=settings.sec_company_cik,
            user_agent=settings.sec_user_agent,
            timeout_seconds=settings.sec_timeout_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="SEC_EDGAR_CONFIGURATION_INVALID") from exc
    except SecEdgarError as exc:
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
    return {
        "source": "sec_edgar",
        "fetch_status": "success",
        "items_received": len(items),
        "events_created": created,
        "duplicates": duplicates,
        "note": "Official filings are evidence, not trading instructions.",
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

    now = datetime.now(UTC)
    result = EventPipeline().ingest(_item(body), now=now)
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
