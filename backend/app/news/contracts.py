"""Contracts for news and event intelligence.

Every event carries what the source said, when it said it, who said it, how
sure we are, and what it could mean. Nothing here decides a trade: the output is
structured evidence for Mother Brain, which can hold a decision but never
authorise one on the strength of a headline.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


class EventCategory(StrEnum):
    MONETARY_POLICY = "monetary_policy"
    INFLATION = "inflation"
    EMPLOYMENT = "employment"
    GROWTH = "growth"
    EARNINGS = "earnings"
    MERGER_ACQUISITION = "merger_acquisition"
    DIVIDEND_CORPORATE_ACTION = "dividend_corporate_action"
    REGULATION = "regulation"
    GEOPOLITICS = "geopolitics"
    CONFLICT_SANCTIONS = "conflict_sanctions"
    TRADE_RESTRICTION = "trade_restriction"
    SUPPLY_DISRUPTION = "supply_disruption"
    ENERGY_INVENTORY = "energy_inventory"
    EXCHANGE_OUTAGE = "exchange_outage"
    CYBER_INCIDENT = "cyber_incident"
    TOKEN_UNLOCK = "token_unlock"
    PROTOCOL_UPGRADE = "protocol_upgrade"
    LIQUIDATION_EVENT = "liquidation_event"
    OTHER = "other"


class SourceTier(StrEnum):
    """Who is speaking. Tier drives credibility, never the direction."""

    OFFICIAL = "official"
    PRIMARY_NEWS = "primary_news"
    SECONDARY = "secondary"
    SOCIAL = "social"
    UNVERIFIED = "unverified"


class ConfirmationStatus(StrEnum):
    RUMOUR = "rumour"
    REPORTED = "reported"
    CONFIRMED = "confirmed"
    OFFICIAL = "official"
    RETRACTED = "retracted"


class Direction(StrEnum):
    BULLISH = "bullish"
    BEARISH = "bearish"
    NEUTRAL = "neutral"
    UNCERTAIN = "uncertain"


class SourceState(StrEnum):
    """Availability of a news source, stated rather than assumed."""

    UNAVAILABLE = "unavailable"
    CREDENTIALS_MISSING = "credentials_missing"
    CONNECTED = "connected"


@dataclass(frozen=True)
class RawItem:
    """What an adapter hands over, before any interpretation."""

    source: str
    headline: str
    body: str = ""
    url: str | None = None
    published_at: datetime | None = None
    event_at: datetime | None = None
    retrieved_at: datetime | None = None
    tier: SourceTier = SourceTier.UNVERIFIED
    confirmation: ConfirmationStatus = ConfirmationStatus.REPORTED
    symbols: tuple[str, ...] = ()
    divisions: tuple[str, ...] = ()
    consensus: str | None = None
    actual: str | None = None
    correction_of: str | None = None


@dataclass(frozen=True)
class ImpactScenario:
    """One plausible outcome. Always at least two, so no single story is destiny."""

    direction: Direction
    divisions: tuple[str, ...]
    confidence: float
    horizon: str
    rationale: str


@dataclass(frozen=True)
class EventRecord:
    event_id: str
    fingerprint: str
    source: str
    tier: SourceTier
    confirmation: ConfirmationStatus
    category: EventCategory
    headline: str
    url: str | None
    published_at: datetime | None
    event_at: datetime | None
    retrieved_at: datetime
    entities: tuple[str, ...]
    symbols: tuple[str, ...]
    divisions: tuple[str, ...]
    materiality: float
    surprise: float | None
    scenarios: tuple[ImpactScenario, ...]
    notes: tuple[str, ...] = ()
    duplicate_of: str | None = None
    correction_of: str | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {
            "event_id": self.event_id,
            "fingerprint": self.fingerprint,
            "source": self.source,
            "tier": self.tier.value,
            "confirmation": self.confirmation.value,
            "category": self.category.value,
            "headline": self.headline,
            "url": self.url,
            "published_at": _iso(self.published_at),
            "event_at": _iso(self.event_at),
            "retrieved_at": self.retrieved_at.isoformat(),
            "entities": list(self.entities),
            "symbols": list(self.symbols),
            "divisions": list(self.divisions),
            "materiality": round(self.materiality, 4),
            "surprise": None if self.surprise is None else round(self.surprise, 4),
            "scenarios": [
                {
                    "direction": scenario.direction.value,
                    "divisions": list(scenario.divisions),
                    "confidence": round(scenario.confidence, 4),
                    "horizon": scenario.horizon,
                    "rationale": scenario.rationale,
                }
                for scenario in self.scenarios
            ],
            "notes": list(self.notes),
            "duplicate_of": self.duplicate_of,
            "correction_of": self.correction_of,
            "tags": list(self.tags),
        }


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


_WHITESPACE = re.compile(r"\s+")


def normalise_headline(headline: str) -> str:
    """Lowercase, strip punctuation noise, collapse whitespace.

    Used for fingerprinting only; the original headline is always kept.
    """

    cleaned = _WHITESPACE.sub(" ", headline.strip().lower())
    return re.sub(r"[^\w\s%.-]", "", cleaned)


def fingerprint(item: RawItem, category: EventCategory) -> str:
    """A stable identity for "the same story", so syndicated copies collapse.

    The bucket is the event day when one is known, otherwise the publication
    day, so the same release republished later is still the same event.
    """

    when = item.event_at or item.published_at
    bucket = when.astimezone(UTC).strftime("%Y-%m-%d") if when is not None else "undated"
    material = "|".join(
        [
            category.value,
            normalise_headline(item.headline),
            bucket,
            ",".join(sorted(item.symbols)),
        ]
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def event_id_for(fp: str, source: str) -> str:
    return hashlib.sha256(f"{fp}|{source}".encode()).hexdigest()[:24]
