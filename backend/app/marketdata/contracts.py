"""Market data contracts: one bar, one provenance record, one quality report.

These types exist so that "the data is fine" is a claim a caller can inspect. Every bar
carries where it came from and when it closed. A bar without provenance cannot be
constructed; a bar whose close time disagrees with its timeframe cannot be constructed; a
bar whose high is below its close cannot be constructed.

That is deliberate. Institutional research fails quietly when a frame is silently filled,
so the types refuse rather than repair. Repair is a decision with a record, and it happens
in the validator, where the decision is reported.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum


class MarketDataError(ValueError):
    """The record cannot exist as described."""


class Timeframe(StrEnum):
    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"


TIMEFRAME_SECONDS: dict[str, int] = {
    Timeframe.M1: 60,
    Timeframe.M5: 300,
    Timeframe.M15: 900,
    Timeframe.M30: 1_800,
    Timeframe.H1: 3_600,
    Timeframe.H4: 14_400,
    Timeframe.D1: 86_400,
}


class SourceKind(StrEnum):
    """Where a record came from. ``FIXTURE`` may not reach a strategy evaluation."""

    PUBLIC_API = "public_api"
    STREAM = "stream"
    EXCHANGE_ARCHIVE = "exchange_archive"
    FIXTURE = "fixture"


def _utc(value: datetime, name: str) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise MarketDataError(f"{name} must carry a timezone; naive timestamps are ambiguous")
    return value.astimezone(UTC)


@dataclass(frozen=True)
class Provenance:
    provider: str
    retrieved_at: datetime
    source_kind: SourceKind = SourceKind.PUBLIC_API
    collection_id: str = ""

    def __post_init__(self) -> None:
        if not self.provider.strip():
            raise MarketDataError("a record needs a named provider")
        object.__setattr__(self, "retrieved_at", _utc(self.retrieved_at, "retrieved_at"))

    def as_dict(self) -> dict[str, str]:
        return {
            "provider": self.provider,
            "retrieved_at": self.retrieved_at.isoformat(),
            "source_kind": self.source_kind.value,
            "collection_id": self.collection_id,
        }


@dataclass(frozen=True)
class Bar:
    """One OHLCV bar. ``close_time`` is exclusive: the bar is complete at that instant."""

    symbol: str
    timeframe: str
    open_time: datetime
    close_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    provenance: Provenance
    trades: int | None = None

    def __post_init__(self) -> None:
        if not self.symbol.strip():
            raise MarketDataError("a bar needs a symbol")
        if self.timeframe not in TIMEFRAME_SECONDS:
            raise MarketDataError(f"unknown timeframe {self.timeframe!r}")
        opened = _utc(self.open_time, "open_time")
        closed = _utc(self.close_time, "close_time")
        object.__setattr__(self, "open_time", opened)
        object.__setattr__(self, "close_time", closed)
        expected = timedelta(seconds=TIMEFRAME_SECONDS[self.timeframe])
        if closed - opened != expected:
            raise MarketDataError(
                f"close_time must be exactly {expected} after open_time for {self.timeframe}"
            )
        for name, value in (
            ("open", self.open),
            ("high", self.high),
            ("low", self.low),
            ("close", self.close),
        ):
            if not value > 0 or value != value:
                raise MarketDataError(f"{name} must be a positive finite price")
        if self.high < max(self.open, self.close, self.low):
            raise MarketDataError("high is below another price in the bar")
        if self.low > min(self.open, self.close, self.high):
            raise MarketDataError("low is above another price in the bar")
        if self.volume < 0 or self.volume != self.volume:
            raise MarketDataError("volume cannot be negative or NaN")
        if self.trades is not None and self.trades < 0:
            raise MarketDataError("trade count cannot be negative")

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.symbol, self.timeframe, self.open_time.isoformat())

    def fingerprint(self) -> str:
        payload = "|".join(
            [
                self.symbol,
                self.timeframe,
                self.open_time.isoformat(),
                f"{self.open:.10f}",
                f"{self.high:.10f}",
                f"{self.low:.10f}",
                f"{self.close:.10f}",
                f"{self.volume:.10f}",
                self.provenance.provider,
            ]
        )
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "open_time": self.open_time.isoformat(),
            "close_time": self.close_time.isoformat(),
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "trades": self.trades,
            **self.provenance.as_dict(),
        }


@dataclass(frozen=True)
class Trade:
    """A print, with its aggressor side when the venue supplies one."""

    symbol: str
    price: float
    size: float
    traded_at: datetime
    side: str | None = None

    def __post_init__(self) -> None:
        if self.price <= 0 or self.size <= 0:
            raise MarketDataError("a trade needs a positive price and size")
        if self.side not in (None, "buy", "sell"):
            raise MarketDataError("side must be buy, sell or unknown")
        object.__setattr__(self, "traded_at", _utc(self.traded_at, "traded_at"))


@dataclass(frozen=True)
class BookLevel:
    price: float
    size: float


@dataclass(frozen=True)
class BookSnapshot:
    """Level-2 depth. Absent from every venue this repository can reach today."""

    symbol: str
    taken_at: datetime
    bids: tuple[BookLevel, ...]
    asks: tuple[BookLevel, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "taken_at", _utc(self.taken_at, "taken_at"))
        if not self.bids or not self.asks:
            raise MarketDataError("a book snapshot needs both sides")
        if max(level.price for level in self.bids) >= min(level.price for level in self.asks):
            raise MarketDataError("the book is crossed; that is an artefact, not a market")
        if any(level.size <= 0 for level in self.bids + self.asks):
            raise MarketDataError("book sizes must be positive")

    @property
    def spread(self) -> float:
        return min(level.price for level in self.asks) - max(level.price for level in self.bids)

    @property
    def imbalance(self) -> float:
        bid_volume = sum(level.size for level in self.bids)
        ask_volume = sum(level.size for level in self.asks)
        total = bid_volume + ask_volume
        return 0.0 if total == 0 else (bid_volume - ask_volume) / total


@dataclass(frozen=True)
class Issue:
    code: str
    detail: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail}


@dataclass(frozen=True)
class QualityReport:
    symbol: str
    timeframe: str
    rows: int
    first_open: datetime | None
    last_close: datetime | None
    issues: tuple[Issue, ...] = ()
    metrics: dict[str, float] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not self.issues

    def codes(self) -> tuple[str, ...]:
        return tuple(issue.code for issue in self.issues)

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "rows": self.rows,
            "first_open": self.first_open.isoformat() if self.first_open else None,
            "last_close": self.last_close.isoformat() if self.last_close else None,
            "passed": self.passed,
            "issues": [issue.as_dict() for issue in self.issues],
            "metrics": {key: round(value, 6) for key, value in self.metrics.items()},
        }


class FeedState(StrEnum):
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DEGRADED = "degraded"
    STALE = "stale"
    DISCONNECTED = "disconnected"
    FAILED = "failed"
