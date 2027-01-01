"""The event pipeline: COLLECT → NORMALIZE → DEDUPLICATE → VERIFY → CLASSIFY →
EXTRACT ENTITIES → AFFECTED MARKETS → MATERIALITY → IMPACT → MONITOR.

The pipeline is deterministic and stateless apart from the dedupe memory it is
given. It never fetches anything: an adapter (or an operator) supplies a
``RawItem``, and the pipeline says what it is worth.

Its output can hold a decision. It cannot approve one: ``NewsAssessment.hold``
only ever turns TRADE into WAIT, and the dampener only ever lowers confidence.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.news import impact
from app.news.classify import classify
from app.news.contracts import (
    ConfirmationStatus,
    Direction,
    EventCategory,
    EventRecord,
    RawItem,
    event_id_for,
    fingerprint,
)

#: An event at or above this materiality may hold a decision near its release.
HOLD_MATERIALITY = 0.6
#: Confidence removed from a strategy when a conflicting event is live.
MAX_DAMPENER = 0.5
#: How long an event keeps influencing decisions after its event time.
MONITOR_WINDOW = timedelta(hours=3)
#: An event may be positioned for this far ahead; before that it is noise.
PRE_EVENT_WINDOW = timedelta(hours=24)
#: A decision is only *held* immediately around the release, not for hours after.
HOLD_BEFORE = timedelta(minutes=30)
HOLD_AFTER = timedelta(minutes=15)


@dataclass(frozen=True)
class PipelineResult:
    record: EventRecord
    duplicate: bool

    @property
    def accepted(self) -> bool:
        return not self.duplicate


@dataclass(frozen=True)
class NewsAssessment:
    """What Mother Brain is allowed to know about the news picture."""

    hold: bool
    reason: str
    dampener: float
    events: tuple[EventRecord, ...] = ()

    def __post_init__(self) -> None:
        if not 0.0 <= self.dampener <= 1.0:
            raise ValueError("dampener must be between 0 and 1")

    @property
    def material_events(self) -> tuple[EventRecord, ...]:
        return tuple(event for event in self.events if event.materiality >= HOLD_MATERIALITY)

    def as_dict(self) -> dict[str, object]:
        return {
            "hold": self.hold,
            "reason": self.reason,
            "dampener": round(self.dampener, 4),
            "events": [event.as_dict() for event in self.events],
        }


def neutral_assessment(reason: str = "No event intelligence is attached to this decision.") -> NewsAssessment:
    return NewsAssessment(hold=False, reason=reason, dampener=0.0)


class EventPipeline:
    def __init__(self) -> None:
        self._records: dict[str, EventRecord] = {}
        self._by_fingerprint: dict[str, str] = {}

    # -- ingest -------------------------------------------------------------

    def ingest(self, item: RawItem, *, now: datetime) -> PipelineResult:
        if not item.headline.strip():
            raise ValueError("an item without a headline cannot be classified")

        retrieved = item.retrieved_at or now
        classification = classify(item.headline, item.body, item.divisions)
        fp = fingerprint(item, classification.category)
        existing = self._by_fingerprint.get(fp)

        surprise_value = impact.surprise(item.actual, item.consensus)
        score = impact.materiality(
            classification.category,
            item.tier,
            item.confirmation,
            has_consensus=item.consensus is not None,
            has_actual=item.actual is not None,
        )
        notes: list[str] = []
        if item.published_at is None:
            notes.append("No publication timestamp was supplied; the story cannot be dated.")
        if item.confirmation is ConfirmationStatus.RUMOUR:
            notes.append("Unconfirmed: treated as a rumour and weighted accordingly.")
        if classification.category is EventCategory.OTHER:
            notes.append("No category matched; the item carries no directional prior.")
        if surprise_value is None and (item.actual or item.consensus):
            notes.append("Released or expected value was not numeric; surprise is unknown.")

        record = EventRecord(
            event_id=existing or event_id_for(fp, item.source),
            fingerprint=fp,
            source=item.source,
            tier=item.tier,
            confirmation=item.confirmation,
            category=classification.category,
            headline=item.headline.strip(),
            url=item.url,
            published_at=item.published_at,
            event_at=item.event_at,
            retrieved_at=retrieved,
            entities=classification.entities,
            symbols=tuple(item.symbols),
            divisions=classification.divisions,
            materiality=score,
            surprise=surprise_value,
            scenarios=impact.scenarios(
                classification.category,
                classification.divisions,
                materiality_score=score,
                surprise_value=surprise_value,
                confirmation=item.confirmation,
            ),
            notes=tuple(notes),
            duplicate_of=existing,
            correction_of=item.correction_of,
            tags=classification.matched,
        )

        if existing is None:
            self._records[record.event_id] = record
            self._by_fingerprint[fp] = record.event_id
            return PipelineResult(record=record, duplicate=False)

        # A later, better-confirmed copy of the same story replaces the earlier
        # one, but keeps its identity so reviews and alerts do not duplicate.
        previous = self._records[existing]
        if record.materiality >= previous.materiality:
            self._records[existing] = record
        return PipelineResult(record=self._records[existing], duplicate=True)

    # -- reads --------------------------------------------------------------

    def events(self, *, limit: int = 50) -> list[EventRecord]:
        ordered = sorted(self._records.values(), key=lambda event: event.retrieved_at, reverse=True)
        return ordered[:limit]

    def get(self, event_id: str) -> EventRecord | None:
        return self._records.get(event_id)

    def assess(
        self,
        *,
        divisions: tuple[str, ...],
        now: datetime,
        symbols: tuple[str, ...] = (),
    ) -> NewsAssessment:
        """What the news picture says about a decision right now."""

        return assess_records(self._records.values(), divisions=divisions, now=now, symbols=symbols)

    def conflicts(self, *, divisions: tuple[str, ...], now: datetime) -> list[EventRecord]:
        """Events whose scenarios disagree on direction, for the review queue."""

        return conflicting_records(self._records.values(), divisions=divisions, now=now)


def assess_records(
    records: Iterable[EventRecord],
    *,
    divisions: tuple[str, ...],
    now: datetime,
    symbols: tuple[str, ...] = (),
) -> NewsAssessment:
    """What a set of events says about a decision right now.

    Holding is conservative and only applies to a material, confirmed event that
    is either imminent (event time still ahead) or inside the monitor window.
    Everything else becomes a dampener. Records may come from any store; the
    rule does not depend on where they were kept.
    """

    materialized = tuple(records)
    superseded_ids = {
        event.correction_of for event in materialized if event.correction_of is not None
    }
    relevant = [
        event
        for event in materialized
        if event.event_id not in superseded_ids
        and set(event.divisions) & set(divisions)
        and (not symbols or not event.symbols or set(event.symbols) & set(symbols))
        and event.confirmation is not ConfirmationStatus.RETRACTED
    ]
    if not relevant:
        return NewsAssessment(hold=False, reason="No event intelligence touches this market.", dampener=0.0)

    active: list[EventRecord] = []
    undated: list[EventRecord] = []
    holding: list[EventRecord] = []
    for event in relevant:
        when = event.event_at or event.published_at
        if when is None:
            # An undated story cannot justify a hold; it can still dampen.
            undated.append(event)
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        if when - PRE_EVENT_WINDOW <= now <= when + MONITOR_WINDOW:
            active.append(event)
            if event.materiality >= HOLD_MATERIALITY and when - HOLD_BEFORE <= now <= when + HOLD_AFTER:
                holding.append(event)

    if holding:
        soonest = min(
            holding,
            key=lambda event: abs(((event.event_at or event.published_at or now) - now).total_seconds()),
        )
        return NewsAssessment(
            hold=True,
            reason=(
                f"Material event in its release window: {soonest.category.value} "
                f"from {soonest.source} (materiality {soonest.materiality:.2f})."
            ),
            dampener=0.0,
            events=tuple(active + undated),
        )

    watched = active + undated
    if not watched:
        return NewsAssessment(hold=False, reason="No event is inside its monitoring window.", dampener=0.0)

    highest = max(event.materiality for event in watched)
    dampener = round(min(MAX_DAMPENER, highest * 0.5), 4)
    return NewsAssessment(
        hold=False,
        reason=(
            f"{len(watched)} event(s) touch this market; confidence reduced by "
            f"{dampener:.2f} rather than blocked."
        ),
        dampener=dampener,
        events=tuple(watched),
    )


def conflicting_records(
    records: Iterable[EventRecord], *, divisions: tuple[str, ...], now: datetime
) -> list[EventRecord]:
    """Events whose scenarios disagree on direction, for the review queue."""

    found: list[EventRecord] = []
    for event in records:
        if not set(event.divisions) & set(divisions):
            continue
        directions = {scenario.direction for scenario in event.scenarios}
        if Direction.BULLISH in directions and Direction.BEARISH in directions:
            when = event.event_at or event.published_at or event.retrieved_at
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            if now - when <= MONITOR_WINDOW:
                found.append(event)
    return found


pipeline = EventPipeline()
