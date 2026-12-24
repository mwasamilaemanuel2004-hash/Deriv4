"""Provider capability matrix: what each venue can actually deliver from this host.

The matrix is data, not marketing. Each entry names the fields a provider can supply, the
evidence behind the claim, and the state from the project's status vocabulary. A provider
that answers 451 or 403 from here is ``BLOCKED`` even if its documentation promises
everything; a venue with no adapter is ``UNAVAILABLE`` and says so.

Coverage here governs research, not execution. Order submission has its own capability
enumeration in ``app/execution`` and is not implied by any row below.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class ProviderState(StrEnum):
    VERIFIED = "verified"
    TESTED = "tested"
    BLOCKED = "blocked"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class ProviderCapabilities:
    venue: str
    markets: tuple[str, ...]
    ohlcv: bool = False
    ticks: bool = False
    trades: bool = False
    order_book: bool = False
    funding: bool = False
    open_interest: bool = False
    state: ProviderState = ProviderState.UNAVAILABLE
    evidence: str = ""
    notes: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "markets": list(self.markets),
            "ohlcv": self.ohlcv,
            "ticks": self.ticks,
            "trades": self.trades,
            "order_book": self.order_book,
            "funding": self.funding,
            "open_interest": self.open_interest,
            "state": self.state.value,
            "evidence": self.evidence,
            "notes": self.notes,
        }

    def fields_available(self) -> tuple[str, ...]:
        names = ("ohlcv", "ticks", "trades", "order_book", "funding", "open_interest")
        return tuple(name for name in names if getattr(self, name))


PROVIDERS: tuple[ProviderCapabilities, ...] = (
    ProviderCapabilities(
        venue="deriv",
        markets=("synthetic_indices", "forex", "commodities", "indices", "crypto"),
        ohlcv=True,
        ticks=True,
        trades=False,
        state=ProviderState.VERIFIED,
        evidence="public ticks and candle history served to this host; virtual account verified",
        notes="no volume, no order book, no funding: the synthetic feed does not have them",
    ),
    ProviderCapabilities(
        venue="binance",
        markets=("crypto_spot", "crypto_derivatives"),
        ohlcv=True,
        trades=True,
        funding=True,
        open_interest=True,
        state=ProviderState.BLOCKED,
        evidence="REST answers HTTP 451 from this host",
        notes="capabilities described by the vendor, not demonstrated here",
    ),
    ProviderCapabilities(
        venue="bybit",
        markets=("crypto_spot", "crypto_derivatives"),
        ohlcv=True,
        trades=True,
        funding=True,
        open_interest=True,
        state=ProviderState.BLOCKED,
        evidence="REST answers HTTP 403 from this host",
    ),
    ProviderCapabilities(
        venue="okx",
        markets=("crypto_spot", "crypto_derivatives"),
        ohlcv=True,
        trades=True,
        funding=True,
        state=ProviderState.TESTED,
        evidence="request signing verified against a local HTTP server, no live call",
    ),
    ProviderCapabilities(
        venue="coinbase",
        markets=("crypto_spot",),
        ohlcv=True,
        trades=True,
        state=ProviderState.TESTED,
        evidence="request signing verified against a local HTTP server, no live call",
    ),
    ProviderCapabilities(
        venue="kraken",
        markets=("crypto_spot",),
        ohlcv=True,
        trades=True,
        state=ProviderState.TESTED,
        evidence="request signing verified against a local HTTP server, no live call",
    ),
    ProviderCapabilities(
        venue="mexc",
        markets=("crypto_spot",),
        ohlcv=True,
        trades=True,
        state=ProviderState.TESTED,
        evidence="request signing verified against a local HTTP server, no live call",
    ),
    ProviderCapabilities(
        venue="oanda",
        markets=("forex", "metals", "indices"),
        ohlcv=True,
        state=ProviderState.TESTED,
        evidence="request signing verified against a local HTTP server, no live call",
        notes="practice endpoint; no account connected here",
    ),
    ProviderCapabilities(
        venue="exness_mt5",
        markets=("forex", "metals", "indices", "commodities"),
        state=ProviderState.UNAVAILABLE,
        evidence="no adapter in this repository",
        notes="requires the MT5 gateway or the vendor SDK; blocked until a test account exists",
    ),
    ProviderCapabilities(
        venue="dse",
        markets=("equities",),
        state=ProviderState.UNAVAILABLE,
        evidence="no licensed data agreement",
        notes="regional exchange data requires a subscription; not assumed",
    ),
)


def matrix() -> list[dict[str, object]]:
    return [provider.as_dict() for provider in PROVIDERS]


def by_venue(venue: str) -> ProviderCapabilities:
    for provider in PROVIDERS:
        if provider.venue == venue:
            return provider
    raise KeyError(f"unknown venue: {venue}")


def verified_venues() -> tuple[str, ...]:
    return tuple(provider.venue for provider in PROVIDERS if provider.state is ProviderState.VERIFIED)


@dataclass(frozen=True)
class CoverageGap:
    """A field some market needs and no verified provider supplies."""

    field_name: str
    required_for: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, object]:
        return {"field": self.field_name, "required_for": list(self.required_for)}


def coverage_gaps() -> list[CoverageGap]:
    """Fields that remain unavailable from every verified provider."""
    gaps: list[CoverageGap] = []
    verified = [provider for provider in PROVIDERS if provider.state is ProviderState.VERIFIED]
    for name in ("order_book", "funding", "open_interest", "trades"):
        if not any(getattr(provider, name) for provider in verified):
            gaps.append(CoverageGap(name))
    return gaps
