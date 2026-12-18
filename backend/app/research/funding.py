"""Observed funding rates for perpetual swaps, kept apart from assumptions.

A constant rate is an assumption. A funding series is evidence. The two are never
merged into one number: the series carries its provider, instrument, settlement
currency, dataset version and coverage, and it refuses to be built from data that
cannot be reconciled.

Nothing here fetches anything. The adapter that would retrieve observations is not
implemented because the source has not passed legal review; see
``docs/integrations/OKX_FUNDING_SOURCE_REVIEW.md``. What exists is the contract a
retrieved series has to satisfy before a backtest may charge it.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class FundingError(ValueError):
    """A funding series or observation cannot be trusted as written."""


class FundingStatus(StrEnum):
    """Coverage states of a funding series over the window it is asked to explain."""

    OBSERVED_FUNDING = "OBSERVED_FUNDING"
    CONSTANT_RATE_ASSUMPTION = "CONSTANT_RATE_ASSUMPTION"
    FUNDING_DATA_MISSING = "FUNDING_DATA_MISSING"
    FUNDING_DATA_INCOMPLETE = "FUNDING_DATA_INCOMPLETE"
    FUNDING_VALIDATED = "FUNDING_VALIDATED"


@dataclass(frozen=True, slots=True)
class FundingObservation:
    """One settlement event exactly as the provider reported it.

    ``rate`` is the fraction charged per interval, not basis points, so a provider
    value of ``0.0001`` is stored as ``0.0001``. ``settlement_time`` is UTC epoch
    seconds, converted from the provider's own field without rounding.
    """

    provider: str
    instrument_id: str
    settlement_time: float
    rate: float
    settlement_currency: str
    retrieved_at: str
    source_ref: str
    dataset_version: str
    status: FundingStatus = FundingStatus.OBSERVED_FUNDING

    def __post_init__(self) -> None:
        for name in ("provider", "instrument_id", "settlement_currency", "source_ref", "dataset_version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise FundingError(f"funding observation needs a {name}")
        if not math.isfinite(self.settlement_time) or self.settlement_time <= 0:
            raise FundingError("settlement_time must be a positive UTC epoch second")
        if not math.isfinite(self.rate):
            raise FundingError("funding rate must be finite")
        # A per-interval rate above 25% is a unit error far more often than a market
        # event; refusing it keeps a bps/fraction mix-up from silently doubling costs.
        if abs(self.rate) > 0.25:
            raise FundingError(f"funding rate {self.rate} looks like a unit error, not a rate")
        try:
            datetime.fromisoformat(self.retrieved_at)
        except ValueError as error:
            raise FundingError("retrieved_at must be an ISO 8601 timestamp") from error

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "instrument_id": self.instrument_id,
            "settlement_time": self.settlement_time,
            "rate": self.rate,
            "settlement_currency": self.settlement_currency,
            "retrieved_at": self.retrieved_at,
            "source_ref": self.source_ref,
            "dataset_version": self.dataset_version,
            "status": str(self.status),
        }


@dataclass(frozen=True, slots=True)
class FundingSeries:
    """Settlement events for one instrument, ordered, deduplicated and hashed.

    ``nominal_interval_hours`` is what the provider documents for the instrument. It
    is used only to decide whether a gap is a gap; the events themselves are always
    taken at their own timestamps, because providers change settlement frequency.
    """

    provider: str
    instrument_id: str
    settlement_currency: str
    dataset_version: str
    observations: tuple[FundingObservation, ...]
    nominal_interval_hours: float = 8.0
    notes: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if self.nominal_interval_hours <= 0:
            raise FundingError("nominal_interval_hours must be positive")
        for observation in self.observations:
            if observation.provider != self.provider:
                raise FundingError(f"observation from {observation.provider} in a {self.provider} series")
            if observation.instrument_id != self.instrument_id:
                raise FundingError(
                    f"observation for {observation.instrument_id} in a {self.instrument_id} series"
                )
            if observation.settlement_currency != self.settlement_currency:
                raise FundingError(
                    f"observation settled in {observation.settlement_currency} in a "
                    f"{self.settlement_currency} series"
                )
        object.__setattr__(self, "observations", _reconcile(self.observations))

    @property
    def source_kind(self) -> FundingStatus:
        return FundingStatus.OBSERVED_FUNDING

    @property
    def count(self) -> int:
        return len(self.observations)

    @property
    def first_time(self) -> float | None:
        return self.observations[0].settlement_time if self.observations else None

    @property
    def last_time(self) -> float | None:
        return self.observations[-1].settlement_time if self.observations else None

    def events_between(self, start: float, end: float) -> tuple[FundingObservation, ...]:
        """Events in the half-open interval ``(start, end]``.

        Half-open on the left keeps an event that coincides with a bar's open from
        being charged twice: it belongs to the interval that ends at that bar.
        """
        return tuple(item for item in self.observations if start < item.settlement_time <= end)

    def status(self, start: float | None = None, end: float | None = None) -> FundingStatus:
        """Coverage over ``[start, end]``, defaulting to the series' own span."""
        if not self.observations:
            return FundingStatus.FUNDING_DATA_MISSING
        begin = self.first_time if start is None else start
        finish = self.last_time if end is None else end
        assert begin is not None and finish is not None
        if finish < begin:
            raise FundingError("window ends before it starts")
        if begin < self.observations[0].settlement_time or finish > self.observations[-1].settlement_time:
            return FundingStatus.FUNDING_DATA_INCOMPLETE
        window = self.events_between(begin, finish) if begin < finish else ()
        if len(window) < 2:
            return FundingStatus.FUNDING_DATA_INCOMPLETE
        expected = _expected_events(begin, finish, self.nominal_interval_hours)
        if len(window) < expected:
            return FundingStatus.FUNDING_DATA_INCOMPLETE
        gap = self.nominal_interval_hours * 3600.0 * 1.5
        times = [item.settlement_time for item in window]
        if any(later - earlier > gap for earlier, later in zip(times, times[1:], strict=False)):
            return FundingStatus.FUNDING_DATA_INCOMPLETE
        return FundingStatus.FUNDING_VALIDATED

    def missing_events(self, start: float, end: float) -> int:
        """How many settlements the documented schedule implies but the data lacks."""
        expected = _expected_events(start, end, self.nominal_interval_hours)
        return max(0, expected - len(self.events_between(start, end)))

    def content_hash(self) -> str:
        """Stable across ordering and retrieval time; changes when a rate changes."""
        payload = [
            [item.instrument_id, item.settlement_time, repr(item.rate), item.settlement_currency]
            for item in self.observations
        ]
        blob = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "instrument_id": self.instrument_id,
            "settlement_currency": self.settlement_currency,
            "dataset_version": self.dataset_version,
            "source_kind": str(self.source_kind),
            "nominal_interval_hours": self.nominal_interval_hours,
            "observations": self.count,
            "first_time": self.first_time,
            "last_time": self.last_time,
            "content_hash": self.content_hash(),
            "notes": list(self.notes),
        }


def _reconcile(observations: tuple[FundingObservation, ...]) -> tuple[FundingObservation, ...]:
    """Order by settlement time and collapse exact duplicates.

    Two different rates at one settlement time cannot both be right, and picking one
    would be fabrication, so that case is refused rather than resolved.
    """
    ordered = sorted(observations, key=lambda item: item.settlement_time)
    reconciled: list[FundingObservation] = []
    for item in ordered:
        if reconciled and item.settlement_time == reconciled[-1].settlement_time:
            previous = reconciled[-1]
            if previous.rate != item.rate:
                raise FundingError(
                    f"conflicting funding rates at {item.settlement_time}: {previous.rate} and {item.rate}"
                )
            continue
        reconciled.append(item)
    return tuple(reconciled)


def _expected_events(start: float, end: float, interval_hours: float) -> int:
    if end <= start:
        return 0
    return max(1, int(round((end - start) / (interval_hours * 3600.0))))
