"""A scalable global exchange registry, with capability stated per market, not per vendor.

Every exchange here is real. None of them has an execution route in this deployment, so every
one of them is TRACKING_ONLY, and the guard refuses an order for any of them. That is not a
gap to hide: it is the correct classification, and it is enforced in code.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.enums import MarketDivision


class ExchangeError(ValueError):
    """The exchange code or capability request is not valid."""


class Capability(StrEnum):
    FULL_EXECUTION_AND_TRACKING = "full_execution_and_tracking"
    TRACKING_ONLY = "tracking_only"
    MARKET_DATA_ONLY = "market_data_only"
    BROKER_CONNECTED = "broker_connected"
    LICENSE_REQUIRED = "license_required"
    DATA_PROVIDER_REQUIRED = "data_provider_required"
    UNAVAILABLE = "unavailable"


class TrackingOnlyError(ExchangeError):
    """Raised when execution is requested for a market that can only be tracked."""


@dataclass(frozen=True)
class Exchange:
    code: str
    name: str
    region: str
    country: str
    timezone: str
    currency: str
    indices: tuple[str, ...] = ()
    capability: Capability = Capability.TRACKING_ONLY
    declared_routes: tuple[str, ...] = ()
    active_routes: tuple[str, ...] = ()
    licence_required: bool = False
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.code.isupper() or len(self.code) > 8:
            raise ExchangeError(f"exchange code {self.code!r} must be uppercase and short")
        if len(self.currency) != 3:
            raise ExchangeError(f"{self.code}: currency must be an ISO code")
        if set(self.active_routes) - set(self.declared_routes):
            raise ExchangeError(f"{self.code}: an active route must be declared first")

    @property
    def execution_capable(self) -> bool:
        """Only a live route makes a market executable. Declared is not active."""
        return bool(self.active_routes) and self.capability in (
            Capability.FULL_EXECUTION_AND_TRACKING,
            Capability.BROKER_CONNECTED,
        )

    @property
    def tracking_capable(self) -> bool:
        return self.capability is not Capability.UNAVAILABLE

    def as_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "name": self.name,
            "region": self.region,
            "country": self.country,
            "timezone": self.timezone,
            "currency": self.currency,
            "indices": list(self.indices),
            "capability": self.capability.value,
            "declared_routes": list(self.declared_routes),
            "active_routes": list(self.active_routes),
            "execution_capable": self.execution_capable,
            "tracking_capable": self.tracking_capable,
            "licence_required": self.licence_required,
            "notes": self.notes,
            "division": MarketDivision.STOCKS.value,
        }


def _ex(
    code: str,
    name: str,
    region: str,
    country: str,
    tz: str,
    ccy: str,
    indices: tuple[str, ...] = (),
    *,
    licence: bool = False,
    notes: str = "",
    routes: tuple[str, ...] = (),
) -> Exchange:
    return Exchange(
        code=code,
        name=name,
        region=region,
        country=country,
        timezone=tz,
        currency=ccy,
        indices=indices,
        capability=Capability.TRACKING_ONLY,
        declared_routes=routes,
        active_routes=(),
        licence_required=licence,
        notes=notes,
    )


EXCHANGES: dict[str, Exchange] = {
    exchange.code: exchange
    for exchange in (
        _ex(
            "DSE",
            "Dar es Salaam Stock Exchange",
            "Africa",
            "Tanzania",
            "Africa/Dar_es_Salaam",
            "TZS",
            ("DSEI",),
            licence=True,
            notes="Data and execution via licensed brokers only.",
        ),
        _ex(
            "NSE",
            "National Stock Exchange of India",
            "Asia",
            "India",
            "Asia/Kolkata",
            "INR",
            ("NIFTY50", "BANKNIFTY"),
            routes=("ibkr",),
        ),
        _ex("BSE", "BSE India", "Asia", "India", "Asia/Kolkata", "INR", ("SENSEX",)),
        _ex(
            "NGX",
            "Nigerian Exchange Group",
            "Africa",
            "Nigeria",
            "Africa/Lagos",
            "NGN",
            ("NGX30",),
            licence=True,
        ),
        _ex(
            "JSE",
            "Johannesburg Stock Exchange",
            "Africa",
            "South Africa",
            "Africa/Johannesburg",
            "ZAR",
            ("JSE40",),
            licence=True,
        ),
        _ex("EGX", "Egyptian Exchange", "Africa", "Egypt", "Africa/Cairo", "EGP", ("EGX30",)),
        _ex(
            "TSE",
            "Tokyo Stock Exchange",
            "Asia",
            "Japan",
            "Asia/Tokyo",
            "JPY",
            ("NIKKEI225",),
            routes=("ibkr",),
        ),
        _ex(
            "HKEX",
            "Hong Kong Exchanges",
            "Asia",
            "Hong Kong",
            "Asia/Hong_Kong",
            "HKD",
            ("HSI",),
            routes=("ibkr",),
        ),
        _ex(
            "SSE",
            "Shanghai Stock Exchange",
            "Asia",
            "China",
            "Asia/Shanghai",
            "CNY",
            ("SSE50",),
            licence=True,
        ),
        _ex(
            "SZSE",
            "Shenzhen Stock Exchange",
            "Asia",
            "China",
            "Asia/Shanghai",
            "CNY",
            ("SZSE100",),
            licence=True,
        ),
        _ex("TWSE", "Taiwan Stock Exchange", "Asia", "Taiwan", "Asia/Taipei", "TWD", ("TAIEX",)),
        _ex("KRX", "Korea Exchange", "Asia", "South Korea", "Asia/Seoul", "KRW", ("KOSPI",)),
        _ex(
            "SGX",
            "Singapore Exchange",
            "Asia",
            "Singapore",
            "Asia/Singapore",
            "SGD",
            ("STI",),
            routes=("ibkr",),
        ),
        _ex("IDX", "Indonesia Stock Exchange", "Asia", "Indonesia", "Asia/Jakarta", "IDR", ("JCI",)),
        _ex("MYX", "Bursa Malaysia", "Asia", "Malaysia", "Asia/Kuala_Lumpur", "MYR", ("KLCI",)),
        _ex("SET", "Stock Exchange of Thailand", "Asia", "Thailand", "Asia/Bangkok", "THB", ("SET50",)),
        _ex(
            "ASX",
            "Australian Securities Exchange",
            "Oceania",
            "Australia",
            "Australia/Sydney",
            "AUD",
            ("ASX200",),
            routes=("ibkr",),
        ),
        _ex("NZX", "New Zealand Exchange", "Oceania", "New Zealand", "Pacific/Auckland", "NZD", ("NZX50",)),
        _ex(
            "LSE",
            "London Stock Exchange",
            "Europe",
            "United Kingdom",
            "Europe/London",
            "GBP",
            ("FTSE100", "FTSE250"),
            routes=("ibkr",),
        ),
        _ex(
            "EURONEXT",
            "Euronext",
            "Europe",
            "European Union",
            "Europe/Paris",
            "EUR",
            ("CAC40", "AEX"),
            routes=("ibkr",),
        ),
        _ex(
            "XETRA",
            "Deutsche Boerse Xetra",
            "Europe",
            "Germany",
            "Europe/Berlin",
            "EUR",
            ("DAX",),
            routes=("ibkr",),
        ),
        _ex(
            "SIX",
            "SIX Swiss Exchange",
            "Europe",
            "Switzerland",
            "Europe/Zurich",
            "CHF",
            ("SMI",),
            routes=("ibkr",),
        ),
        _ex("BIST", "Borsa Istanbul", "Europe", "Turkey", "Europe/Istanbul", "TRY", ("BIST100",)),
        _ex("WSE", "Warsaw Stock Exchange", "Europe", "Poland", "Europe/Warsaw", "PLN", ("WIG20",)),
        _ex(
            "NYSE",
            "New York Stock Exchange",
            "Americas",
            "United States",
            "America/New_York",
            "USD",
            ("DJIA", "SPX"),
            routes=("ibkr",),
        ),
        _ex(
            "NASDAQ",
            "Nasdaq",
            "Americas",
            "United States",
            "America/New_York",
            "USD",
            ("NDX", "COMP"),
            routes=("ibkr",),
        ),
        _ex(
            "TSX",
            "Toronto Stock Exchange",
            "Americas",
            "Canada",
            "America/Toronto",
            "CAD",
            ("TSX60",),
            routes=("ibkr",),
        ),
        _ex("B3", "B3 Brasil Bolsa Balcao", "Americas", "Brazil", "America/Sao_Paulo", "BRL", ("IBOV",)),
        _ex("BMV", "Bolsa Mexicana de Valores", "Americas", "Mexico", "America/Mexico_City", "MXN", ("IPC",)),
        _ex(
            "TADAWUL",
            "Saudi Exchange",
            "Middle East",
            "Saudi Arabia",
            "Asia/Riyadh",
            "SAR",
            ("TASI",),
            licence=True,
        ),
        _ex(
            "ADX",
            "Abu Dhabi Securities Exchange",
            "Middle East",
            "United Arab Emirates",
            "Asia/Dubai",
            "AED",
            ("ADI",),
        ),
        _ex(
            "DFM",
            "Dubai Financial Market",
            "Middle East",
            "United Arab Emirates",
            "Asia/Dubai",
            "AED",
            ("DFMGI",),
        ),
        _ex("QSE", "Qatar Stock Exchange", "Middle East", "Qatar", "Asia/Qatar", "QAR", ("QE",)),
    )
}

REGIONS = tuple(sorted({exchange.region for exchange in EXCHANGES.values()}))


def get(code: str) -> Exchange:
    try:
        return EXCHANGES[code.strip().upper()]
    except KeyError as error:
        raise ExchangeError(f"unknown exchange {code!r}") from error


def assert_executable(code: str) -> Exchange:
    """Refuse execution on a tracking-only market. This is the guard, not a warning."""
    exchange = get(code)
    if not exchange.execution_capable:
        raise TrackingOnlyError(
            f"{exchange.code} is {exchange.capability.value}: tracking and analysis only, "
            "no execution route is active"
        )
    return exchange


def search(
    query: str = "", *, region: str | None = None, capability: Capability | None = None
) -> tuple[Exchange, ...]:
    needle = query.strip().lower()
    rows = [
        exchange
        for exchange in EXCHANGES.values()
        if (not needle or needle in exchange.code.lower() or needle in exchange.name.lower())
        and (region is None or exchange.region == region)
        and (capability is None or exchange.capability is capability)
    ]
    return tuple(sorted(rows, key=lambda exchange: exchange.code))


def coverage() -> dict[str, object]:
    by_region: dict[str, int] = {}
    for exchange in EXCHANGES.values():
        by_region[exchange.region] = by_region.get(exchange.region, 0) + 1
    return {
        "exchanges": len(EXCHANGES),
        "regions": by_region,
        "executable": sum(1 for e in EXCHANGES.values() if e.execution_capable),
        "tracking_capable": sum(1 for e in EXCHANGES.values() if e.tracking_capable),
        "licence_required": sum(1 for e in EXCHANGES.values() if e.licence_required),
    }
