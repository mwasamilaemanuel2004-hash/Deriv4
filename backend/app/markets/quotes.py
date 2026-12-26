"""Quote timestamp integrity for the order path.

A price without a trustworthy timestamp cannot be told apart from a price that
is hours old, and a client-supplied timestamp cannot be told apart from one the
venue actually attached. This module is the single place that decides what
"fresh" means, why a quote failed, and whether a provider's stream arrived in
order. It has no database or FastAPI dependency so the gateway, the validation
suite and future feed adapters can all use the same rules.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from threading import Lock

#: A quote older than this is not evidence of the current price.
MAX_QUOTE_AGE_SECONDS = 60
#: Our clock and a provider clock never agree exactly; a small negative age is
#: ordinary jitter, a large one means the timestamp is fabricated or mis-zoned.
MAX_FUTURE_SKEW_SECONDS = 5
#: How far a provider stamp may differ from the arrival time before we stop
#: treating the stamp as provenance at all.
MAX_TRUSTED_CLOCK_OFFSET_SECONDS = 30


class QuoteProvenance(StrEnum):
    """Where the timestamp came from. Only a provider stamp is evidence."""

    PROVIDER = "provider"
    CLIENT = "client"
    UNKNOWN = "unknown"


class QuoteStatus(StrEnum):
    FRESH = "fresh"
    STALE = "stale"
    UNDATED = "undated"
    FUTURE_DATED = "future_dated"
    OUT_OF_ORDER = "out_of_order"
    SOURCE_MISMATCH = "source_mismatch"
    INSTRUMENT_MISMATCH = "instrument_mismatch"
    UNTRUSTED_CLOCK = "untrusted_clock"


@dataclass(frozen=True)
class QuoteStamp:
    """One observation, as much as the source told us about it."""

    symbol: str
    source: str | None = None
    provider_time: datetime | None = None
    received_at: datetime | None = None
    sequence: int | None = None
    provenance: QuoteProvenance = QuoteProvenance.UNKNOWN
    #: True when the provider itself declares the feed delayed (a 15-minute
    #: consolidated tape, for example). A delayed feed is never fresh.
    delayed: bool = False


@dataclass(frozen=True)
class QuoteAssessment:
    status: QuoteStatus
    age_seconds: float | None
    fresh: bool
    issues: tuple[str, ...] = ()
    detail: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "age_seconds": self.age_seconds,
            "fresh": self.fresh,
            "issues": list(self.issues),
            "max_age_seconds": MAX_QUOTE_AGE_SECONDS,
            **self.detail,
        }


def _utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def assess(
    stamp: QuoteStamp,
    *,
    symbol: str,
    expected_source: str | None = None,
    now: datetime,
    max_age_seconds: float = MAX_QUOTE_AGE_SECONDS,
    max_future_skew_seconds: float = MAX_FUTURE_SKEW_SECONDS,
    ordering_issues: tuple[str, ...] = (),
) -> QuoteAssessment:
    """Judge one stamp against the instrument and venue the order names.

    ``ordering_issues`` come from :class:`QuoteLedger`; they are passed in
    rather than read here so this function stays pure.
    """

    issues: list[str] = list(ordering_issues)
    detail: dict[str, object] = {
        "source": stamp.source,
        "provenance": stamp.provenance.value,
        "sequence": stamp.sequence,
        "delayed": stamp.delayed,
    }

    if stamp.symbol != symbol:
        issues.append("instrument_mismatch")
        detail["stamp_symbol"] = stamp.symbol
        return QuoteAssessment(QuoteStatus.INSTRUMENT_MISMATCH, None, False, tuple(issues), detail)

    if expected_source is not None and stamp.source is not None and stamp.source != expected_source:
        issues.append("source_mismatch")
        detail["expected_source"] = expected_source
        return QuoteAssessment(QuoteStatus.SOURCE_MISMATCH, None, False, tuple(issues), detail)

    if stamp.provider_time is None:
        issues.append("missing_timestamp")
        return QuoteAssessment(QuoteStatus.UNDATED, None, False, tuple(issues), detail)

    if stamp.provider_time.tzinfo is None:
        # Kept compatible with callers that pass naive UTC, but a naive stamp is
        # not provenance: it says nothing about the zone it was written in.
        issues.append("naive_timestamp")

    observed = _utc(stamp.provider_time)
    moment = _utc(now)
    age = (moment - observed).total_seconds()
    detail["provider_time"] = observed.isoformat()

    if age < -max_future_skew_seconds:
        issues.append("future_timestamp")
        return QuoteAssessment(QuoteStatus.FUTURE_DATED, age, False, tuple(issues), detail)

    if stamp.received_at is not None:
        offset = (_utc(stamp.received_at) - observed).total_seconds()
        detail["clock_offset_seconds"] = offset
        if offset > MAX_TRUSTED_CLOCK_OFFSET_SECONDS:
            issues.append("provider_clock_ahead_of_arrival")
            return QuoteAssessment(QuoteStatus.UNTRUSTED_CLOCK, age, False, tuple(issues), detail)

    if stamp.delayed:
        issues.append("delayed_feed")
        return QuoteAssessment(QuoteStatus.STALE, age, False, tuple(issues), detail)

    if age > max_age_seconds:
        issues.append("older_than_max_age")
        return QuoteAssessment(QuoteStatus.STALE, age, False, tuple(issues), detail)

    if ordering_issues:
        return QuoteAssessment(QuoteStatus.OUT_OF_ORDER, age, False, tuple(issues), detail)

    if stamp.provenance is not QuoteProvenance.PROVIDER:
        # Fresh, but nobody the venue would recognise attested to the timestamp.
        # Paper records it; strict modes refuse it (see Evidence.data_fresh).
        issues.append(f"{stamp.provenance.value}_timestamp")

    return QuoteAssessment(QuoteStatus.FRESH, age, True, tuple(issues), detail)


class QuoteLedger:
    """Per-(symbol, source) history, enough to spot a reordered provider feed.

    Deliberately in-memory and bounded: it protects a running process from
    acting on a replayed or reordered tick. Durability belongs in the tick
    store (technical debt item 20), not here.
    """

    def __init__(self, *, max_entries: int = 4096) -> None:
        self._max_entries = max_entries
        self._last: dict[tuple[str, str], tuple[datetime | None, int | None]] = {}
        self._lock = Lock()

    def observe(self, stamp: QuoteStamp) -> tuple[str, ...]:
        key = (stamp.symbol, stamp.source or "unknown")
        observed = _utc(stamp.provider_time) if stamp.provider_time is not None else None
        with self._lock:
            previous = self._last.get(key)
            issues: list[str] = []
            if previous is not None:
                last_time, last_sequence = previous
                if observed is not None and last_time is not None and observed < last_time:
                    issues.append("provider_time_regressed")
                if (
                    stamp.sequence is not None
                    and last_sequence is not None
                    and stamp.sequence <= last_sequence
                ):
                    issues.append("provider_sequence_regressed")
            if len(self._last) >= self._max_entries and key not in self._last:
                self._last.pop(next(iter(self._last)))
            self._last[key] = (observed or (previous[0] if previous else None), stamp.sequence)
        return tuple(issues)

    def last_seen(self, symbol: str, source: str | None = None) -> tuple[datetime | None, int | None]:
        with self._lock:
            return self._last.get((symbol, source or "unknown"), (None, None))

    def clear(self) -> None:
        with self._lock:
            self._last.clear()
