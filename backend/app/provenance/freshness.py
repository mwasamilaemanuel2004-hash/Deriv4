"""How old is too old, per category.

A macro print is current for hours; a quote is current for seconds. One global
threshold would either accept a stale tick or discard today's CPI. The numbers
here are policy, and each one says what it is protecting.
"""

from __future__ import annotations

from datetime import datetime

from app.provenance.contracts import DataCategory, FreshnessStatus, Observation, utc

#: Seconds after which an observation of each category is no longer current.
MAX_AGE_SECONDS: dict[DataCategory, float] = {
    DataCategory.QUOTE: 30.0,
    DataCategory.OHLCV: 60.0 * 60.0,
    DataCategory.MACRO: 60.0 * 60.0 * 24.0 * 35.0,
    DataCategory.CENTRAL_BANK: 60.0 * 60.0 * 24.0 * 35.0,
    DataCategory.ECONOMIC_CALENDAR: 60.0 * 60.0 * 24.0 * 7.0,
    DataCategory.OPTIONS_CHAIN: 60.0 * 5.0,
    DataCategory.OPTIONS_GREEKS: 60.0 * 5.0,
    DataCategory.VOLATILITY: 60.0 * 60.0,
    DataCategory.ORDER_BOOK: 5.0,
    DataCategory.TRADE_PRINTS: 5.0,
    DataCategory.EARNINGS: 60.0 * 60.0 * 24.0 * 120.0,
    DataCategory.COMMODITIES: 60.0 * 60.0,
    DataCategory.NEWS: 60.0 * 60.0 * 6.0,
    DataCategory.SESSION_CALENDAR: 60.0 * 60.0 * 24.0 * 30.0,
}

#: Feed delay the provider itself declares. A delayed feed is never fresh.
DELAYED_AFTER_SECONDS = 60.0


def max_age(category: DataCategory) -> float:
    return MAX_AGE_SECONDS[category]


def evaluate(
    observation: Observation,
    *,
    now: datetime,
    max_age_seconds: float | None = None,
    disconnected: bool = False,
) -> tuple[FreshnessStatus, float | None, tuple[str, ...]]:
    """Return the freshness, the age, and the issues that produced it."""

    if disconnected:
        return FreshnessStatus.DISCONNECTED, None, ("the provider is not connected",)

    reference = observation.provider_timestamp or observation.event_time
    if reference is None:
        return FreshnessStatus.UNDATED, None, ("no provider timestamp or event time",)

    age = (utc(now) - utc(reference)).total_seconds()
    limit = max_age_seconds if max_age_seconds is not None else max_age(observation.data_category)

    if age < -60:
        return FreshnessStatus.UNDATED, age, ("the observation is dated in the future",)
    if age > limit:
        return (
            FreshnessStatus.STALE,
            age,
            (f"older than the {limit:.0f}s limit for {observation.data_category.value}",),
        )
    if age > DELAYED_AFTER_SECONDS:
        return (
            FreshnessStatus.DELAYED,
            age,
            (f"older than {DELAYED_AFTER_SECONDS:.0f}s but inside the limit",),
        )
    return FreshnessStatus.FRESH, age, ()
