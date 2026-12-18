"""Verified provider facts: contract specifications and fees, with their sources.

This module answers a narrower question than the integration registry. The
registry says which adapters exist in the code. This module says what a provider
has published, what a public endpoint actually returned, and what is still
unknown. Every record carries the source that proves it and the date it was
checked, so a reader can re-run the check instead of trusting the table.

Rules enforced by ``validate``:

* every fact has a source;
* a fact marked verified carries a value;
* one provider cannot be registered twice for the same division;
* fees are fractions of notional, not percentages, and are bounded;
* a provider that refused the probe is recorded as restricted, never as
  unavailable or connected.

Adding a provider here does not add an adapter and does not enable anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

from app.enums import MarketDivision


class FactStatus(StrEnum):
    """How strongly a record is supported, per capability."""

    VERIFIED_CONTRACT_SPEC = "verified_contract_spec"
    VERIFIED_FEE = "verified_fee"
    VERIFIED_PUBLIC_DATA = "verified_public_data"
    CANDIDATE_ONLY = "candidate_only"
    UNVERIFIED = "unverified"
    RESTRICTED = "restricted"
    UNAVAILABLE = "unavailable"


class ProviderStatus(StrEnum):
    """Provider-level access state. Capability states stay on each fact."""

    VERIFIED = "verified"
    PARTIALLY_VERIFIED = "partially_verified"
    UNVERIFIED = "unverified"
    CANDIDATE = "candidate"
    DISCONNECTED = "disconnected"
    STALE = "stale"
    UNAVAILABLE = "unavailable"
    RESTRICTED = "restricted"
    DEPRECATED = "deprecated"
    FAILED = "failed"
    NOT_IMPLEMENTED = "not_implemented"


class SourceKind(StrEnum):
    OFFICIAL_API = "official_api"
    OFFICIAL_DOCS = "official_docs"
    OFFICIAL_FEE_PAGE = "official_fee_page"
    OFFICIAL_EXCHANGE_SITE = "official_exchange_site"
    REGULATOR = "regulator"


@dataclass(frozen=True)
class Source:
    url: str
    kind: SourceKind
    checked_at: date
    note: str = ""

    def __post_init__(self) -> None:
        if not self.url.startswith(("https://", "http://")):
            raise ValueError(f"source must be a URL, got {self.url!r}")


@dataclass(frozen=True)
class InstrumentSpec:
    symbol: str
    status: FactStatus
    source: Source
    tick_size: Decimal | None = None
    min_quantity: Decimal | None = None
    quantity_step: Decimal | None = None
    contract_multiplier: Decimal | None = None
    note: str = ""


@dataclass(frozen=True)
class FeeEntry:
    """A published fee, expressed as a fraction of notional (0.001 = 0.10%)."""

    instrument_class: str
    status: FactStatus
    source: Source
    maker: Decimal | None = None
    taker: Decimal | None = None
    fixed: Decimal | None = None
    fixed_unit: str = ""
    note: str = ""


@dataclass(frozen=True)
class ProviderFacts:
    provider: str
    division: MarketDivision
    display_name: str
    access_status: ProviderStatus = ProviderStatus.UNVERIFIED
    access_source: Source | None = None
    instruments: tuple[InstrumentSpec, ...] = ()
    fees: tuple[FeeEntry, ...] = ()
    access_note: str = ""
    limitations: tuple[str, ...] = field(default_factory=tuple)

    def sources(self) -> tuple[Source, ...]:
        seen: dict[str, Source] = {}
        if self.access_source is not None:
            seen[self.access_source.url] = self.access_source
        for spec in self.instruments:
            seen.setdefault(spec.source.url, spec.source)
        for fee in self.fees:
            seen.setdefault(fee.source.url, fee.source)
        return tuple(seen.values())


class FactError(ValueError):
    """Raised when a fact record is internally inconsistent."""


def validate(facts: tuple[ProviderFacts, ...]) -> None:
    """Reject records that would let an unproven claim through."""

    keys: set[tuple[str, MarketDivision]] = set()
    for entry in facts:
        key = (entry.provider, entry.division)
        if key in keys:
            raise FactError(f"{entry.provider} is registered twice for {entry.division}")
        keys.add(key)
        if not entry.provider.islower():
            raise FactError(f"provider ids are lower-case: {entry.provider!r}")
        if entry.access_status is not ProviderStatus.UNVERIFIED and entry.access_source is None:
            raise FactError(f"{entry.provider}: access_status {entry.access_status} needs a source")
        if entry.access_status in (ProviderStatus.VERIFIED, ProviderStatus.PARTIALLY_VERIFIED) and not (
            entry.instruments or entry.fees
        ):
            raise FactError(f"{entry.provider}: a verified provider needs at least one fact")
        symbols: set[str] = set()
        for spec in entry.instruments:
            if spec.symbol in symbols:
                raise FactError(f"{entry.provider} declares {spec.symbol} twice")
            symbols.add(spec.symbol)
            if spec.status is FactStatus.VERIFIED_CONTRACT_SPEC and not any(
                value is not None
                for value in (spec.tick_size, spec.min_quantity, spec.quantity_step, spec.contract_multiplier)
            ):
                raise FactError(f"{entry.provider} {spec.symbol}: verified spec has no value")
        for fee in entry.fees:
            for name, value in (("maker", fee.maker), ("taker", fee.taker)):
                if value is None:
                    continue
                if not Decimal(0) <= value < Decimal(1):
                    raise FactError(
                        f"{entry.provider} {fee.instrument_class}: {name}={value} is not a fraction "
                        "(0.001 means 0.10%)"
                    )
            if (
                fee.status is FactStatus.VERIFIED_FEE
                and fee.maker is None
                and fee.taker is None
                and fee.fixed is None
            ):
                raise FactError(f"{entry.provider} {fee.instrument_class}: verified fee has no value")


# --- 2026-12-15 observations -------------------------------------------------
# Probe origin: US egress (Google Cloud, Iowa). The location matters: Binance and
# Bybit refused this origin, which says nothing about access from Tanzania.

CHECKED = date(2026, 12, 15)

_COINBASE_PRODUCT = Source(
    url="https://api.exchange.coinbase.com/products/BTC-USD",
    kind=SourceKind.OFFICIAL_API,
    checked_at=CHECKED,
    note="public product metadata, no credentials",
)
_OKX_INSTRUMENTS = Source(
    url="https://www.okx.com/api/v5/public/instruments?instType=SPOT&instId=BTC-USDT",
    kind=SourceKind.OFFICIAL_API,
    checked_at=CHECKED,
    note="public instrument metadata, no credentials",
)
_KRAKEN_PAIRS = Source(
    url="https://api.kraken.com/0/public/AssetPairs?pair=XBTUSD",
    kind=SourceKind.OFFICIAL_API,
    checked_at=CHECKED,
    note="public asset-pair metadata, no credentials",
)
_KRAKEN_FEES = Source(
    url="https://www.kraken.com/features/fee-schedule",
    kind=SourceKind.OFFICIAL_FEE_PAGE,
    checked_at=CHECKED,
    note="rendered page; Kraken Pro volume tiers are published separately",
)
_BINANCE_ELIGIBILITY = Source(
    url="https://www.binance.com/en/terms",
    kind=SourceKind.OFFICIAL_DOCS,
    checked_at=CHECKED,
    note="api.binance.com returned 'Service unavailable from a restricted location'",
)
_BYBIT_INSTRUMENTS = Source(
    url="https://api.bybit.com/v5/market/instruments-info?category=spot&symbol=BTCUSDT",
    kind=SourceKind.OFFICIAL_API,
    checked_at=CHECKED,
    note="CloudFront refused the request: 'blocked access from your country'",
)
_IBKR_COMMISSIONS = Source(
    url="https://www.interactivebrokers.com/en/pricing/commissions-home.php",
    kind=SourceKind.OFFICIAL_FEE_PAGE,
    checked_at=CHECKED,
)
_DERIV_DOCS = Source(
    url="https://developers.deriv.com/docs/",
    kind=SourceKind.OFFICIAL_DOCS,
    checked_at=CHECKED,
    note="lists REST and WebSocket APIs, OAuth 2.0, demo/real/public sockets",
)
_DSE_SITE = Source(
    url="https://dse.co.tz/",
    kind=SourceKind.OFFICIAL_EXCHANGE_SITE,
    checked_at=CHECKED,
    note="official sections: market data services, list of fees, trading participants, CSD",
)


PROVIDER_FACTS: tuple[ProviderFacts, ...] = (
    ProviderFacts(
        provider="coinbase",
        display_name="Coinbase",
        division=MarketDivision.CRYPTO,
        access_status=ProviderStatus.PARTIALLY_VERIFIED,
        access_source=_COINBASE_PRODUCT,
        instruments=(
            InstrumentSpec(
                symbol="BTC-USD",
                status=FactStatus.VERIFIED_CONTRACT_SPEC,
                source=_COINBASE_PRODUCT,
                tick_size=Decimal("0.01"),
                quantity_step=Decimal("0.00000001"),
                note="quote_increment 0.01, base_increment 1e-08, status online",
            ),
        ),
        limitations=(
            "Public market data only: the descriptor marks private_account and order_execution unavailable.",
            "Fees are not published on a machine-readable page; the fee table is UNVERIFIED.",
        ),
    ),
    ProviderFacts(
        provider="okx",
        display_name="OKX",
        division=MarketDivision.CRYPTO,
        access_status=ProviderStatus.PARTIALLY_VERIFIED,
        access_source=_OKX_INSTRUMENTS,
        instruments=(
            InstrumentSpec(
                symbol="BTC-USDT",
                status=FactStatus.VERIFIED_CONTRACT_SPEC,
                source=_OKX_INSTRUMENTS,
                tick_size=Decimal("0.1"),
                quantity_step=Decimal("0.00000001"),
                min_quantity=Decimal("0.00001"),
                note="tickSz 0.1, lotSz 1e-08, minSz 1e-05",
            ),
        ),
        limitations=("No adapter exists; this is a specification, not a connection.",),
    ),
    ProviderFacts(
        provider="kraken",
        display_name="Kraken",
        division=MarketDivision.CRYPTO,
        access_status=ProviderStatus.PARTIALLY_VERIFIED,
        access_source=_KRAKEN_PAIRS,
        instruments=(
            InstrumentSpec(
                symbol="XBTUSD",
                status=FactStatus.VERIFIED_CONTRACT_SPEC,
                source=_KRAKEN_PAIRS,
                tick_size=Decimal("0.1"),
                quantity_step=Decimal("0.00000001"),
                min_quantity=Decimal("0.00006"),
                note="pair_decimals 1, lot_decimals 8, ordermin 0.00006",
            ),
        ),
        fees=(
            FeeEntry(
                instrument_class="instant_buy_sell",
                status=FactStatus.VERIFIED_FEE,
                source=_KRAKEN_FEES,
                taker=Decimal("0.01"),
                note="1% on instant and recurring trades; 1.5% on custom orders",
            ),
            FeeEntry(
                instrument_class="perpetual_futures",
                status=FactStatus.VERIFIED_FEE,
                source=_KRAKEN_FEES,
                maker=Decimal("0.0025"),
                taker=Decimal("0.0025"),
                note="0.25% of notional to open and 0.25% of closed notional to close",
            ),
        ),
        limitations=(
            "Kraken Pro spot fees are volume-tiered and published on a separate page; not captured here.",
            "The instant-trade fee includes a spread that Kraken may retain.",
        ),
    ),
    ProviderFacts(
        provider="binance",
        display_name="Binance",
        division=MarketDivision.CRYPTO,
        access_status=ProviderStatus.RESTRICTED,
        access_source=_BINANCE_ELIGIBILITY,
        access_note=(
            "api.binance.com answered with code 0 and 'Service unavailable from a restricted "
            "location' from a US egress IP on 2026-12-15. Access from Tanzania was not tested. "
            "fapi.binance.com answered HTTP 451 with the same message on 2026-12-17 for "
            "funding-rate and open-interest requests, so the restriction covers the futures "
            "hosts as well as spot."
        ),
        limitations=(
            "Restricted for the probe origin, not necessarily for the owner's jurisdiction.",
            "Fee schedule and instrument filters were therefore not verified.",
            "A 451 is a legal restriction, not a missing credential: retrying or issuing a key "
            "will not change it.",
        ),
    ),
    ProviderFacts(
        provider="bybit",
        display_name="Bybit",
        division=MarketDivision.CRYPTO,
        access_status=ProviderStatus.RESTRICTED,
        access_source=_BYBIT_INSTRUMENTS,
        access_note=(
            "api.bybit.com returned a CloudFront country block from the US egress IP on 2026-12-15."
        ),
        limitations=("Instrument filters and fees were not verified from this environment.",),
    ),
    ProviderFacts(
        provider="interactive_brokers",
        display_name="Interactive Brokers",
        division=MarketDivision.STOCKS,
        access_status=ProviderStatus.UNVERIFIED,
        access_source=_IBKR_COMMISSIONS,
        fees=(
            FeeEntry(
                instrument_class="us_stocks_etf",
                status=FactStatus.VERIFIED_FEE,
                source=_IBKR_COMMISSIONS,
                fixed=Decimal("0.005"),
                fixed_unit="USD per share, minimum USD 1.00",
                note="published tiered schedule; fixed-rate alternative exists",
            ),
        ),
        limitations=(
            "No adapter and no account: this is a published commission, not an execution path.",
            "Market-data subscriptions are billed separately and were not verified.",
        ),
    ),
    ProviderFacts(
        provider="deriv",
        display_name="Deriv",
        division=MarketDivision.DERIV,
        access_status=ProviderStatus.DISCONNECTED,
        access_source=_DERIV_DOCS,
        access_note=(
            "Developer documentation lists REST and WebSocket APIs, OAuth 2.0 and demo/real/public "
            "sockets. Connectivity from this environment still fails (B1, HTTP 520)."
        ),
        limitations=(
            "Contract specifications, durations and payout tables were not captured; the synthetic "
            "index catalogue is documented per product and must be verified product by product.",
        ),
    ),
    ProviderFacts(
        provider="dse",
        display_name="Dar es Salaam Stock Exchange",
        division=MarketDivision.STOCKS,
        access_status=ProviderStatus.UNVERIFIED,
        access_source=_DSE_SITE,
        access_note=(
            "The official site publishes market data services, a fee list, trading participants and "
            "the clearing/settlement depository. No public order-entry API is advertised."
        ),
        limitations=(
            "Portfolio tracking for DSE must start from user-registered holdings; there is no "
            "verified broker execution API.",
            "Fee amounts, trading hours and settlement cycle were not captured from the fee page.",
        ),
    ),
)

validate(PROVIDER_FACTS)


def by_provider(provider: str) -> ProviderFacts:
    for entry in PROVIDER_FACTS:
        if entry.provider == provider:
            return entry
    raise KeyError(provider)


def for_division(division: MarketDivision) -> tuple[ProviderFacts, ...]:
    return tuple(entry for entry in PROVIDER_FACTS if entry.division is division)


def summary() -> dict[str, object]:
    verified_specs = sum(
        1
        for entry in PROVIDER_FACTS
        for spec in entry.instruments
        if spec.status is FactStatus.VERIFIED_CONTRACT_SPEC
    )
    verified_fees = sum(
        1 for entry in PROVIDER_FACTS for fee in entry.fees if fee.status is FactStatus.VERIFIED_FEE
    )
    by_status: dict[str, int] = {}
    for entry in PROVIDER_FACTS:
        by_status[entry.access_status.value] = by_status.get(entry.access_status.value, 0) + 1
    return {
        "providers": len(PROVIDER_FACTS),
        "verified_contract_specs": verified_specs,
        "verified_fees": verified_fees,
        "access_status": by_status,
        "divisions": sorted({entry.division.value for entry in PROVIDER_FACTS}),
    }
