"""One contract for every externally sourced measurement.

Quotes already have their own contract in ``app.markets.quotes`` and price
history in ``app.data.datasets``. This module covers what those two do not:
macro observations, options chains, order-flow measurements, news, calendars and
corporate disclosures. It is deliberately a single shape so a reader does not
have to learn five.

Two rules are structural, not advisory:

* a missing value is ``None`` and carries ``MISSING``; it is never zero;
* an observation without a source and a timestamp is not stored at all.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import uuid4

#: Bumped whenever a stored payload is transformed differently. Stored with the
#: observation so an old row can be read by the code that wrote it.
TRANSFORMATION_VERSION = "1"


class DataCategory(StrEnum):
    QUOTE = "quote"
    OHLCV = "ohlcv"
    MACRO = "macro"
    CENTRAL_BANK = "central_bank"
    ECONOMIC_CALENDAR = "economic_calendar"
    OPTIONS_CHAIN = "options_chain"
    OPTIONS_GREEKS = "options_greeks"
    VOLATILITY = "volatility"
    ORDER_BOOK = "order_book"
    TRADE_PRINTS = "trade_prints"
    EARNINGS = "earnings"
    COMMODITIES = "commodities"
    NEWS = "news"
    SESSION_CALENDAR = "session_calendar"


class SourceType(StrEnum):
    EXCHANGE = "exchange"
    BROKER = "broker"
    AGGREGATOR = "aggregator"
    CENTRAL_BANK = "central_bank"
    STATISTICAL_AGENCY = "statistical_agency"
    NEWS_WIRE = "news_wire"
    DERIVED = "derived"
    MANUAL = "manual"


class FreshnessStatus(StrEnum):
    FRESH = "fresh"
    DELAYED = "delayed"
    STALE = "stale"
    UNDATED = "undated"
    DISCONNECTED = "disconnected"


class QualityStatus(StrEnum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    INVALID = "invalid"
    MISSING = "missing"


class VerificationStatus(StrEnum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    SIMULATED = "simulated"
    DATA_REQUIRED = "data_required"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class Observation:
    """One measurement, with the evidence needed to judge it."""

    source_id: str
    provider: str
    source_type: SourceType
    data_category: DataCategory
    value: Decimal | None
    unit: str
    event_time: datetime
    retrieved_at: datetime
    instrument: str | None = None
    market: str | None = None
    currency: str | None = None
    published_at: datetime | None = None
    provider_timestamp: datetime | None = None
    freshness_status: FreshnessStatus = FreshnessStatus.UNDATED
    quality_status: QualityStatus = QualityStatus.UNVERIFIED
    verification_status: VerificationStatus = VerificationStatus.UNVERIFIED
    transformation_version: str = TRANSFORMATION_VERSION
    dataset_version: str | None = None
    raw_reference: str | None = None
    error_reason: str | None = None
    revision: int = 1
    data_id: str = field(default_factory=lambda: uuid4().hex)

    def __post_init__(self) -> None:
        if not self.source_id.strip():
            raise ValueError("an observation must name its source")
        if self.event_time is None or self.retrieved_at is None:
            raise ValueError("an observation must carry event_time and retrieved_at")

    @property
    def is_missing(self) -> bool:
        return self.value is None

    def as_dict(self) -> dict[str, object]:
        return {
            "data_id": self.data_id,
            "source_id": self.source_id,
            "provider": self.provider,
            "source_type": self.source_type.value,
            "instrument": self.instrument,
            "market": self.market,
            "data_category": self.data_category.value,
            "value": None if self.value is None else str(self.value),
            "unit": self.unit,
            "currency": self.currency,
            "event_time": self.event_time.isoformat(),
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "retrieved_at": self.retrieved_at.isoformat(),
            "provider_timestamp": self.provider_timestamp.isoformat() if self.provider_timestamp else None,
            "freshness_status": self.freshness_status.value,
            "quality_status": self.quality_status.value,
            "verification_status": self.verification_status.value,
            "transformation_version": self.transformation_version,
            "dataset_version": self.dataset_version,
            "raw_reference": self.raw_reference,
            "error_reason": self.error_reason,
            "revision": self.revision,
        }


def utc(moment: datetime) -> datetime:
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
