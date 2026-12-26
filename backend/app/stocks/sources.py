"""Data-source registry with failover, delay disclosure and licence honesty.

A source is a claim. This module keeps the claim, the licence and the observed state apart, and
fails over only to sources marked available. When nothing is available it says so, naming every
source it tried and why that source was not usable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from app.stocks.exchanges import get as get_exchange


class SourceError(ValueError):
    """The source request is invalid."""


class SourceKind(StrEnum):
    OFFICIAL_EXCHANGE = "official_exchange"
    LICENSED_API = "licensed_api"
    BROKER_API = "broker_api"
    HISTORICAL_PROVIDER = "historical_provider"
    NEWS_PROVIDER = "news_provider"
    CORPORATE_ACTIONS = "corporate_actions"
    CURRENCY_FEED = "currency_feed"


class SourceStatus(StrEnum):
    AVAILABLE = "available"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    LICENSE_REQUIRED = "license_required"
    NOT_CONFIGURED = "not_configured"


@dataclass(frozen=True)
class DataSource:
    key: str
    exchange: str
    kind: SourceKind
    provider: str
    update_frequency: str
    delay_minutes: int
    status: SourceStatus
    licence: str = ""
    documentation: str = ""
    covers: tuple[str, ...] = ("quotes",)

    def __post_init__(self) -> None:
        if self.delay_minutes < 0:
            raise SourceError("delay_minutes cannot be negative")
        if self.status is SourceStatus.AVAILABLE and not self.provider.strip():
            raise SourceError(f"{self.key}: an available source must name its provider")

    @property
    def usable(self) -> bool:
        return self.status is SourceStatus.AVAILABLE

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "exchange": self.exchange,
            "kind": self.kind.value,
            "provider": self.provider,
            "update_frequency": self.update_frequency,
            "delay_minutes": self.delay_minutes,
            "status": self.status.value,
            "licence": self.licence,
            "documentation": self.documentation,
            "covers": list(self.covers),
            "usable": self.usable,
            "note": "a declared source is not a connected source",
        }


@dataclass(frozen=True)
class SourceQuote:
    price: Decimal
    currency: str
    as_of: datetime
    delay_minutes: int = 0

    def __post_init__(self) -> None:
        if self.price <= 0:
            raise SourceError("a quote must have a positive price")
        if self.as_of.tzinfo is None:
            raise SourceError("a quote needs a timezone-aware timestamp")


class QuoteFeed(Protocol):
    def quote(self, symbol: str, *, now: datetime) -> SourceQuote: ...


class DataUnavailable(SourceError):
    """No usable source produced data. It names every source it tried."""

    def __init__(self, exchange: str, attempts: list[tuple[str, str]]) -> None:
        detail = "; ".join(f"{key}={reason}" for key, reason in attempts) or "no sources"
        super().__init__(f"no usable market data for {exchange}: {detail}")
        self.attempts = tuple(attempts)


@dataclass
class SourceRegistry:
    sources: dict[str, DataSource] = field(default_factory=dict)

    def add(self, source: DataSource) -> None:
        self.sources[source.key] = source

    def for_exchange(self, code: str, kind: SourceKind | None = None) -> tuple[DataSource, ...]:
        get_exchange(code)
        rows = [
            source
            for source in self.sources.values()
            if source.exchange == code.upper() and (kind is None or source.kind is kind)
        ]
        return tuple(sorted(rows, key=lambda source: (not source.usable, source.delay_minutes, source.key)))

    def fetch(
        self, exchange: str, symbol: str, *, now: datetime, feeds: dict[str, QuoteFeed] | None = None
    ) -> dict[str, object]:
        """Try usable sources in order. Failover is recorded; a missing feed is not skipped."""
        exchange = exchange.upper()
        candidates = tuple(
            dict.fromkeys(
                self.for_exchange(exchange, SourceKind.LICENSED_API)
                + self.for_exchange(exchange, SourceKind.OFFICIAL_EXCHANGE)
                + self.for_exchange(exchange, SourceKind.BROKER_API)
            )
        )
        attempts: list[tuple[str, str]] = []
        for source in candidates:
            if not source.usable:
                attempts.append((source.key, source.status.value))
                continue
            feed = (feeds or {}).get(source.key)
            if feed is None:
                attempts.append((source.key, "no feed configured"))
                continue
            try:
                quote = feed.quote(symbol, now=now)
            except Exception as error:  # noqa: BLE001 - recorded, then failover
                attempts.append((source.key, f"{type(error).__name__}"))
                continue
            if quote.currency != get_exchange(exchange).currency:
                attempts.append((source.key, f"currency {quote.currency} is not the listing"))
                continue
            attempts.append((source.key, "ok"))
            return {
                "symbol": symbol,
                "price": str(quote.price),
                "currency": quote.currency,
                "as_of": quote.as_of.isoformat(),
                "source": source.key,
                "delay_minutes": max(source.delay_minutes, quote.delay_minutes),
                "attempts": attempts,
            }
        raise DataUnavailable(
            exchange,
            attempts or [(source.key, source.status.value) for source in self.for_exchange(exchange)],
        )

    def health(self, *, now: datetime) -> dict[str, object]:
        counts: dict[str, int] = {}
        for source in self.sources.values():
            counts[source.status.value] = counts.get(source.status.value, 0) + 1
        return {
            "checked_at": now.astimezone(UTC).isoformat(),
            "sources": len(self.sources),
            "by_status": counts,
        }


def default_registry() -> SourceRegistry:
    """Declared sources for the exchanges this deployment can describe.

    Nothing is marked AVAILABLE, because no licensed feed has been provisioned. DSE therefore
    returns DataUnavailable with the reason, instead of a price.
    """
    registry = SourceRegistry()
    registry.add(
        DataSource(
            "dse_official",
            "DSE",
            SourceKind.OFFICIAL_EXCHANGE,
            "Dar es Salaam Stock Exchange",
            "end of day",
            1440,
            SourceStatus.LICENSE_REQUIRED,
            licence="DSE market data licence",
            documentation="https://www.dse.co.tz/",
            covers=("quotes", "actions"),
        )
    )
    registry.add(
        DataSource(
            "dse_licensed_broker",
            "DSE",
            SourceKind.LICENSED_API,
            "licensed DSE broker",
            "intraday",
            15,
            SourceStatus.NOT_CONFIGURED,
            licence="broker agreement",
            covers=("quotes", "holdings"),
        )
    )
    registry.add(
        DataSource(
            "fx_reference",
            "DSE",
            SourceKind.CURRENCY_FEED,
            "reference FX rates",
            "daily",
            1440,
            SourceStatus.NOT_CONFIGURED,
            covers=("fx",),
        )
    )
    return registry
