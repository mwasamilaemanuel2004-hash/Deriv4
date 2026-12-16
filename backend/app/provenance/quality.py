"""Validation for one observation, against the one before it.

Every rule is a refusal, not a repair: the module never fills a gap, never
smooths a jump and never rewrites a unit. A failing observation is stored with
``INVALID`` and its issues so the failure is visible instead of invisible.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from app.provenance.contracts import (
    DataCategory,
    FreshnessStatus,
    Observation,
    QualityStatus,
    utc,
)

#: Categories whose value must be a positive price-like number.
PRICE_CATEGORIES = frozenset({DataCategory.QUOTE, DataCategory.OHLCV, DataCategory.COMMODITIES})

#: Units each category may legitimately carry. Anything else is a mismatch.
ALLOWED_UNITS: dict[DataCategory, frozenset[str]] = {
    DataCategory.QUOTE: frozenset({"price"}),
    DataCategory.OHLCV: frozenset({"price"}),
    DataCategory.COMMODITIES: frozenset({"price", "contracts"}),
    DataCategory.MACRO: frozenset({"percent", "index", "currency", "count", "ratio"}),
    DataCategory.CENTRAL_BANK: frozenset({"percent", "currency"}),
    DataCategory.ECONOMIC_CALENDAR: frozenset({"percent", "index", "count", "currency"}),
    DataCategory.OPTIONS_CHAIN: frozenset({"price", "contracts"}),
    DataCategory.OPTIONS_GREEKS: frozenset({"ratio", "price", "per_day", "per_vol_point"}),
    DataCategory.VOLATILITY: frozenset({"percent", "ratio"}),
    DataCategory.ORDER_BOOK: frozenset({"price", "contracts"}),
    DataCategory.TRADE_PRINTS: frozenset({"price", "contracts"}),
    DataCategory.EARNINGS: frozenset({"currency", "ratio", "count"}),
    DataCategory.NEWS: frozenset({"count", "score"}),
    DataCategory.SESSION_CALENDAR: frozenset({"count"}),
}

#: Categories that must name a currency, and those that must not.
MONETARY_CATEGORIES = frozenset({DataCategory.EARNINGS})

#: A move larger than this fraction between consecutive observations of the same
#: instrument is flagged, not corrected. Splits and data errors both look like
#: this, so a human decides.
MAX_RELATIVE_JUMP = 0.5


@dataclass(frozen=True)
class Validation:
    quality_status: QualityStatus
    issues: tuple[str, ...] = ()
    detail: dict[str, object] = field(default_factory=dict)

    @property
    def accepted(self) -> bool:
        return self.quality_status is QualityStatus.VERIFIED

    def as_dict(self) -> dict[str, object]:
        return {
            "quality_status": self.quality_status.value,
            "accepted": self.accepted,
            "issues": list(self.issues),
            **self.detail,
        }


def validate(
    observation: Observation,
    *,
    now: datetime,
    previous: Observation | None = None,
    freshness: FreshnessStatus | None = None,
) -> Validation:
    issues: list[str] = []
    detail: dict[str, object] = {}

    if observation.value is None:
        issues.append("value_missing")
        detail["note"] = "a missing value is stored as null, never as zero"

    if observation.event_time is not None and utc(observation.event_time) > utc(now):
        issues.append("event_time_in_the_future")

    if (
        observation.retrieved_at is not None
        and observation.event_time is not None
        and utc(observation.retrieved_at) < utc(observation.event_time)
    ):
        issues.append("retrieved_before_event")

    allowed = ALLOWED_UNITS.get(observation.data_category)
    if allowed is not None and observation.unit not in allowed:
        issues.append(f"unit_not_allowed:{observation.unit}")

    if observation.data_category in MONETARY_CATEGORIES and not observation.currency:
        issues.append("currency_required")
    if (
        observation.data_category not in MONETARY_CATEGORIES
        and observation.currency
        and observation.value is not None
        and observation.data_category in PRICE_CATEGORIES
        and observation.unit != "price"
    ):
        issues.append("currency_on_a_non_price_unit")

    if (
        observation.value is not None
        and observation.data_category in PRICE_CATEGORIES
        and observation.value <= 0
    ):
        issues.append("price_not_positive")

    if observation.revision > 1 and not (observation.raw_reference or observation.published_at):
        issues.append("revision_without_a_reference")

    if previous is not None:
        if utc(observation.event_time) < utc(previous.event_time):
            issues.append("out_of_order")
        if (
            previous.value is not None
            and observation.value is not None
            and previous.value != 0
            and observation.data_category in PRICE_CATEGORIES
        ):
            jump = abs(Decimal(observation.value) / Decimal(previous.value) - 1)
            detail["relative_jump"] = float(round(jump, 6))
            if jump > MAX_RELATIVE_JUMP:
                issues.append("unexpected_price_jump")

    if freshness is FreshnessStatus.STALE:
        issues.append("stale")
    if freshness is FreshnessStatus.DISCONNECTED:
        issues.append("provider_disconnected")

    if not issues:
        return Validation(QualityStatus.VERIFIED, (), detail)
    if observation.value is None:
        return Validation(QualityStatus.MISSING, tuple(issues), detail)
    return Validation(QualityStatus.INVALID, tuple(issues), detail)
