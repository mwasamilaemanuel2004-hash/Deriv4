"""Persistence for market events.

The engine is pure; this module is the only place an ``EventRecord`` meets the
database. ``event_id`` is the fingerprint-derived identity, so a syndicated copy
updates the existing row instead of adding a second one, and a later copy with
equal or higher materiality replaces the earlier interpretation while keeping
the identity.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import MarketEvent
from app.news.contracts import (
    ConfirmationStatus,
    Direction,
    EventCategory,
    EventRecord,
    ImpactScenario,
    SourceTier,
)
from app.news.pipeline import MONITOR_WINDOW, PRE_EVENT_WINDOW

#: How far back an assessment looks. The monitor only reacts to this range, so
#: reading more would be wasted work.
LOOKBACK = PRE_EVENT_WINDOW + MONITOR_WINDOW


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def to_row(record: EventRecord) -> MarketEvent:
    return MarketEvent(
        event_id=record.event_id,
        fingerprint=record.fingerprint,
        source=record.source,
        tier=record.tier.value,
        confirmation=record.confirmation.value,
        category=record.category.value,
        headline=record.headline,
        url=record.url,
        published_at=record.published_at,
        event_at=record.event_at,
        retrieved_at=record.retrieved_at,
        entities=list(record.entities),
        symbols=list(record.symbols),
        divisions=list(record.divisions),
        tags=list(record.tags),
        notes=list(record.notes),
        scenarios=[
            {
                "direction": scenario.direction.value,
                "divisions": list(scenario.divisions),
                "confidence": scenario.confidence,
                "horizon": scenario.horizon,
                "rationale": scenario.rationale,
            }
            for scenario in record.scenarios
        ],
        materiality=record.materiality,
        surprise=record.surprise,
        duplicate_of=record.duplicate_of,
        correction_of=record.correction_of,
    )


def _scenario(item: dict[str, object]) -> ImpactScenario:
    divisions = item.get("divisions")
    return ImpactScenario(
        direction=Direction(str(item["direction"])),
        divisions=tuple(str(division) for division in divisions) if isinstance(divisions, list) else (),
        confidence=float(str(item["confidence"])),
        horizon=str(item["horizon"]),
        rationale=str(item["rationale"]),
    )


def to_record(row: MarketEvent) -> EventRecord:
    return EventRecord(
        event_id=row.event_id,
        fingerprint=row.fingerprint,
        source=row.source,
        tier=SourceTier(row.tier),
        confirmation=ConfirmationStatus(row.confirmation),
        category=EventCategory(row.category),
        headline=row.headline,
        url=row.url,
        published_at=_as_utc(row.published_at),
        event_at=_as_utc(row.event_at),
        retrieved_at=_as_utc(row.retrieved_at) or datetime.now(UTC),
        entities=tuple(row.entities or ()),
        symbols=tuple(row.symbols or ()),
        divisions=tuple(row.divisions or ()),
        materiality=row.materiality,
        surprise=row.surprise,
        scenarios=tuple(_scenario(item) for item in (row.scenarios or ())),
        notes=tuple(row.notes or ()),
        duplicate_of=row.duplicate_of,
        correction_of=row.correction_of,
        tags=tuple(row.tags or ()),
    )


def _apply(row: MarketEvent, record: EventRecord) -> None:
    replacement = to_row(record)
    for column in MarketEvent.__table__.columns:
        name = column.name
        if name in {"id", "created_at", "updated_at"}:
            continue
        setattr(row, name, getattr(replacement, name))


def record_event(session: Session, record: EventRecord) -> tuple[EventRecord, bool]:
    """Store ``record``, collapsing a duplicate.

    Returns the stored record and whether this call created the row. A duplicate
    only replaces the stored interpretation when its materiality is at least as
    high; a weaker copy of a confirmed story cannot downgrade it.
    """

    existing = session.execute(
        select(MarketEvent).where(MarketEvent.event_id == record.event_id)
    ).scalar_one_or_none()
    if existing is None:
        row = to_row(record)
        session.add(row)
        session.flush()
        return to_record(row), True
    if record.materiality >= existing.materiality:
        _apply(existing, record)
        session.flush()
    return to_record(existing), False


def list_events(session: Session, *, limit: int = 50) -> list[EventRecord]:
    rows = session.execute(
        select(MarketEvent).order_by(MarketEvent.retrieved_at.desc(), MarketEvent.id.desc()).limit(limit)
    ).scalars()
    return [to_record(row) for row in rows]


def recent(session: Session, *, now: datetime, limit: int = 500) -> list[EventRecord]:
    """Events inside the monitor's reach, newest first."""

    since = now - LOOKBACK
    # The monitor dates an event by its event time, then publication, then when
    # we learned of it, so the filter must use the same precedence.
    when = func.coalesce(MarketEvent.event_at, MarketEvent.published_at, MarketEvent.retrieved_at)
    rows = session.execute(
        select(MarketEvent).where(when >= since).order_by(MarketEvent.retrieved_at.desc()).limit(limit)
    ).scalars()
    return [to_record(row) for row in rows]


def purge_before(session: Session, *, cutoff: datetime) -> int:
    """Delete events older than ``cutoff`` and return the count."""

    rows = session.execute(select(MarketEvent).where(MarketEvent.retrieved_at < cutoff)).scalars()
    removed = 0
    for row in rows:
        session.delete(row)
        removed += 1
    session.flush()
    return removed


def retention_cutoff(now: datetime, *, days: int = 90) -> datetime:
    return now - timedelta(days=days)
