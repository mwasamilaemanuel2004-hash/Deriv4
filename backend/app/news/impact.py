"""Materiality, surprise and scenario generation.

Three numbers come out of this module:

* **materiality** — how much attention the event deserves (0…1), from the
  category's typical reach, the source tier and how confirmed it is;
* **surprise** — released value versus consensus, only when both are numeric;
* **scenarios** — at least two directions with their own confidence, because a
  headline is not a forecast.

No function here returns a single direction, and none of them can raise a
strategy's confidence or touch the risk gate.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from app.news.contracts import (
    ConfirmationStatus,
    Direction,
    EventCategory,
    ImpactScenario,
    SourceTier,
)

#: How far a category typically reaches. Deliberately conservative: an "other"
#: story is not allowed to matter much.
_CATEGORY_WEIGHT: dict[EventCategory, float] = {
    EventCategory.MONETARY_POLICY: 0.95,
    EventCategory.CONFLICT_SANCTIONS: 0.9,
    EventCategory.SUPPLY_DISRUPTION: 0.85,
    EventCategory.TRADE_RESTRICTION: 0.8,
    EventCategory.INFLATION: 0.8,
    EventCategory.EMPLOYMENT: 0.75,
    EventCategory.LIQUIDATION_EVENT: 0.75,
    EventCategory.EXCHANGE_OUTAGE: 0.7,
    EventCategory.CYBER_INCIDENT: 0.7,
    EventCategory.GROWTH: 0.7,
    EventCategory.ENERGY_INVENTORY: 0.65,
    EventCategory.GEOPOLITICS: 0.65,
    EventCategory.EARNINGS: 0.6,
    EventCategory.REGULATION: 0.6,
    EventCategory.MERGER_ACQUISITION: 0.55,
    EventCategory.PROTOCOL_UPGRADE: 0.5,
    EventCategory.TOKEN_UNLOCK: 0.45,
    EventCategory.DIVIDEND_CORPORATE_ACTION: 0.4,
    EventCategory.OTHER: 0.2,
}

_TIER_WEIGHT: dict[SourceTier, float] = {
    SourceTier.OFFICIAL: 1.0,
    SourceTier.PRIMARY_NEWS: 0.85,
    SourceTier.SECONDARY: 0.6,
    SourceTier.SOCIAL: 0.35,
    SourceTier.UNVERIFIED: 0.2,
}

_CONFIRMATION_WEIGHT: dict[ConfirmationStatus, float] = {
    ConfirmationStatus.OFFICIAL: 1.0,
    ConfirmationStatus.CONFIRMED: 0.9,
    ConfirmationStatus.REPORTED: 0.6,
    ConfirmationStatus.RUMOUR: 0.3,
    ConfirmationStatus.RETRACTED: 0.0,
}

#: Categories whose effect on risk assets is directional enough to name one.
_RISK_ON: tuple[EventCategory, ...] = (
    EventCategory.MONETARY_POLICY,
    EventCategory.GROWTH,
    EventCategory.EMPLOYMENT,
)
_RISK_OFF: tuple[EventCategory, ...] = (
    EventCategory.CONFLICT_SANCTIONS,
    EventCategory.SUPPLY_DISRUPTION,
    EventCategory.TRADE_RESTRICTION,
    EventCategory.CYBER_INCIDENT,
    EventCategory.EXCHANGE_OUTAGE,
    EventCategory.LIQUIDATION_EVENT,
)

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def materiality(
    category: EventCategory,
    tier: SourceTier,
    confirmation: ConfirmationStatus,
    *,
    has_consensus: bool = False,
    has_actual: bool = False,
) -> float:
    base = _CATEGORY_WEIGHT[category]
    score = base * _TIER_WEIGHT[tier] * _CONFIRMATION_WEIGHT[confirmation]
    # A release with a number and an expectation is more consequential than an
    # opinion piece of the same category.
    if has_consensus and has_actual:
        score *= 1.15
    return round(min(1.0, max(0.0, score)), 4)


def _to_decimal(value: str | None) -> Decimal | None:
    if value is None:
        return None
    match = _NUMBER.search(value.replace(",", ""))
    if match is None:
        return None
    try:
        return Decimal(match.group())
    except InvalidOperation:  # pragma: no cover - regex already restricts the shape
        return None


def surprise(actual: str | None, consensus: str | None) -> float | None:
    """Released versus expected, as a fraction of the expectation.

    ``None`` when either side is not numeric: a verbal surprise cannot be
    measured, and inventing a number would be worse than saying "unknown".
    """

    released = _to_decimal(actual)
    expected = _to_decimal(consensus)
    if released is None or expected is None or expected == 0:
        return None
    return float(((released - expected) / abs(expected)).quantize(Decimal("0.0001")))


def scenarios(
    category: EventCategory,
    divisions: tuple[str, ...],
    *,
    materiality_score: float,
    surprise_value: float | None,
    confirmation: ConfirmationStatus,
) -> tuple[ImpactScenario, ...]:
    """Two or three plausible paths, each with its own confidence."""

    if confirmation is ConfirmationStatus.RETRACTED:
        return (
            ImpactScenario(
                Direction.NEUTRAL,
                divisions,
                0.9,
                "immediate",
                "The story was retracted; any prior reaction is unwinding.",
            ),
        )

    base = 0.2 + 0.5 * materiality_score
    if surprise_value is not None:
        base += min(0.2, abs(surprise_value))
    base = min(0.85, base)

    if category in _RISK_ON:
        primary, secondary = Direction.BULLISH, Direction.BEARISH
        primary_reason = (
            "An easier or stronger-than-expected release supports risk assets; "
            "the reaction still depends on positioning and the surprise size."
        )
        secondary_reason = "A hawkish read or a 'sell the news' reaction reverses the initial move."
    elif category in _RISK_OFF:
        primary, secondary = Direction.BEARISH, Direction.BULLISH
        primary_reason = (
            "A disruptive event raises risk premia; safe havens and volatility "
            "usually move before the underlying fundamentals change."
        )
        secondary_reason = "A contained, quickly-priced event fades once liquidity returns."
    else:
        primary, secondary = Direction.UNCERTAIN, Direction.NEUTRAL
        primary_reason = (
            "The category has no reliable directional prior; watch the price "
            "reaction rather than the narrative."
        )
        secondary_reason = "The market absorbs the story without a measurable move."

    return (
        ImpactScenario(primary, divisions, round(base, 4), "intraday to 3 sessions", primary_reason),
        ImpactScenario(
            secondary,
            divisions,
            round(max(0.1, 1.0 - base - 0.1), 4),
            "intraday to 3 sessions",
            secondary_reason,
        ),
        ImpactScenario(
            Direction.NEUTRAL,
            divisions,
            0.1,
            "1 session",
            "No reaction: the event was expected, already priced, or too small to matter.",
        ),
    )
