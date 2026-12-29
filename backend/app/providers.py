"""Provider catalogue: every connector Deriv4 knows about, and what it can honestly claim.

`VENUES` in app/venues.py stays the deep registry (hosts, probes, adapters). This module is the one
catalogue that adds the breadth: official links, connection methods, supported permission modes, and an
honest status per provider. Rows for providers that ship an adapter are derived from `VENUES`, so the same
fact never lives in two places.

Status vocabulary (never combine these into one green badge):
  IMPLEMENTED       adapter code exists
  TESTED            adapter has automated tests
  NOT_IMPLEMENTED   catalogued only; no adapter
  BLOCKED           needs infrastructure/approval we cannot provide here
  DATA_REQUIRED     cannot be checked without owner credentials or region
"""

from dataclasses import dataclass, field

from app.venues import VENUES

PUBLIC_MARKET_DATA = "PUBLIC_MARKET_DATA"
READ_ONLY = "READ_ONLY"
ACCOUNT_READ = "ACCOUNT_READ"
PORTFOLIO_READ = "PORTFOLIO_READ"
HISTORY_READ = "HISTORY_READ"
DEMO_TRADING = "DEMO_TRADING"
LIVE_TRADING = "LIVE_TRADING"
ORDER_MANAGEMENT = "ORDER_MANAGEMENT"
POSITION_MANAGEMENT = "POSITION_MANAGEMENT"
ADVANCED_MARKET_DATA = "ADVANCED_MARKET_DATA"
TERMINAL_CONTROL = "TERMINAL_CONTROL"
MANUAL_ONLY = "MANUAL_ONLY"

PERMISSION_MODES = (
    PUBLIC_MARKET_DATA,
    READ_ONLY,
    ACCOUNT_READ,
    PORTFOLIO_READ,
    HISTORY_READ,
    DEMO_TRADING,
    LIVE_TRADING,
    ORDER_MANAGEMENT,
    POSITION_MANAGEMENT,
    ADVANCED_MARKET_DATA,
    TERMINAL_CONTROL,
    MANUAL_ONLY,
)

# Connection methods, in the wording the directive uses.
OFFICIAL_CONNECT = "official_connect"
OAUTH = "oauth"
API_KEY = "api_key"
TERMINAL_BRIDGE = "terminal_bridge"
FIX = "fix"
READ_ONLY_METHOD = "read_only"

METHODS = (OFFICIAL_CONNECT, OAUTH, API_KEY, TERMINAL_BRIDGE, FIX, READ_ONLY_METHOD)

STATUSES = ("IMPLEMENTED", "TESTED", "NOT_IMPLEMENTED", "BLOCKED", "DATA_REQUIRED")

MARKET_MODES = (PUBLIC_MARKET_DATA, ACCOUNT_READ, HISTORY_READ, POSITION_MANAGEMENT)
TRADING_MODES = (DEMO_TRADING, LIVE_TRADING, ORDER_MANAGEMENT)


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    category: str  # exchange | broker | terminal | market
    official_url: str
    api_docs: str
    methods: tuple[str, ...]
    oauth: bool
    environments: tuple[str, ...]
    permission_modes: tuple[str, ...]
    status: str
    notes: str
    venue_id: str | None = None  # set when app/venues.py owns the adapter
    country: str = ""
    enabled_modes: tuple[str, ...] = ()  # what Deriv4 can actually do today, not what the provider offers
    extra: dict = field(default_factory=dict)

    def can(self, mode: str) -> bool:
        return mode in self.enabled_modes


def _row(
    id: str,
    name: str,
    category: str,
    official_url: str,
    api_docs: str,
    methods: tuple[str, ...],
    permission_modes: tuple[str, ...],
    status: str,
    notes: str,
    *,
    oauth: bool = False,
    environments: tuple[str, ...] = ("demo", "live"),
    country: str = "",
) -> ProviderSpec:
    return ProviderSpec(
        id=id,
        name=name,
        category=category,
        official_url=official_url,
        api_docs=api_docs,
        methods=methods,
        oauth=oauth,
        environments=environments,
        permission_modes=permission_modes,
        status=status,
        notes=notes,
        country=country,
        # Catalogued only: a human can trade it by hand, nothing else until an adapter exists.
        enabled_modes=(MANUAL_ONLY,),
    )


_API_READ_ONLY = "Catalogued only: no adapter, so the API answers 501. Market data and orders need an adapter."
_API_CRYPTO = (
    PUBLIC_MARKET_DATA, READ_ONLY, ACCOUNT_READ, PORTFOLIO_READ, HISTORY_READ,
    DEMO_TRADING, LIVE_TRADING, ORDER_MANAGEMENT, POSITION_MANAGEMENT, ADVANCED_MARKET_DATA,
    MANUAL_ONLY,
)
_API_BROKER = (
    PUBLIC_MARKET_DATA, READ_ONLY, ACCOUNT_READ, PORTFOLIO_READ, HISTORY_READ,
    DEMO_TRADING, LIVE_TRADING, ORDER_MANAGEMENT, POSITION_MANAGEMENT, MANUAL_ONLY,
)
_TERMINAL_MODES = (
    PUBLIC_MARKET_DATA, ACCOUNT_READ, PORTFOLIO_READ, HISTORY_READ,
    DEMO_TRADING, LIVE_TRADING, ORDER_MANAGEMENT, POSITION_MANAGEMENT, TERMINAL_CONTROL,
    MANUAL_ONLY,
)

CATALOGUE: tuple[ProviderSpec, ...] = (
    # ---- crypto exchanges -------------------------------------------------
    _row(
        "okx", "OKX", "exchange", "https://www.okx.com", "https://www.okx.com/docs-v5/en/",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "coinbase", "Coinbase Advanced Trade", "exchange", "https://www.coinbase.com",
        "https://docs.cdp.coinbase.com/",
        (OFFICIAL_CONNECT, OAUTH, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY, oauth=True,
    ),
    _row(
        "kraken", "Kraken", "exchange", "https://www.kraken.com",
        "https://docs.kraken.com/api/",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "kucoin", "KuCoin", "exchange", "https://www.kucoin.com",
        "https://www.kucoin.com/docs/beginners/introduction",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "gateio", "Gate.io", "exchange", "https://www.gate.io",
        "https://www.gate.io/docs/developers/apiv4/",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "bitget", "Bitget", "exchange", "https://www.bitget.com",
        "https://www.bitget.com/api-doc/common/intro",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "mexc", "MEXC", "exchange", "https://www.mexc.com",
        "https://mexcdevelop.github.io/apidocs/spot_v3_en/",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "htx", "HTX (Huobi)", "exchange", "https://www.htx.com",
        "https://www.htx.com/en-us/opend/newApiPages/",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "cryptocom", "Crypto.com Exchange", "exchange", "https://crypto.com/exchange",
        "https://exchange-docs.crypto.com/exchange/v1/rest-ws/index.html",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "bingx", "BingX", "exchange", "https://bingx.com",
        "https://bingx-api.github.io/docs/",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "deribit", "Deribit", "exchange", "https://www.deribit.com",
        "https://docs.deribit.com/",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "bitfinex", "Bitfinex", "exchange", "https://www.bitfinex.com",
        "https://docs.bitfinex.com/docs",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "whitebit", "WhiteBIT", "exchange", "https://whitebit.com",
        "https://docs.whitebit.com/",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    _row(
        "phemex", "Phemex", "exchange", "https://phemex.com",
        "https://phemex-docs.github.io/",
        (OFFICIAL_CONNECT, API_KEY), _API_CRYPTO, "NOT_IMPLEMENTED", _API_READ_ONLY,
    ),
    # ---- forex / CFD brokers ---------------------------------------------
    _row(
        "pepperstone", "Pepperstone", "broker", "https://pepperstone.com", "",
        (OFFICIAL_CONNECT, TERMINAL_BRIDGE), _TERMINAL_MODES, "BLOCKED",
        "cTrader/MT4/MT5 accounts only: no public REST API. Reach it through the terminal bridge.",
    ),
    _row(
        "icmarkets", "IC Markets", "broker", "https://www.icmarkets.com", "",
        (OFFICIAL_CONNECT, TERMINAL_BRIDGE), _TERMINAL_MODES, "BLOCKED",
        "MT4/MT5/cTrader accounts only: no public REST API.",
    ),
    _row(
        "xm", "XM", "broker", "https://www.xm.com", "",
        (OFFICIAL_CONNECT, TERMINAL_BRIDGE), _TERMINAL_MODES, "BLOCKED",
        "MT4/MT5 accounts only: no public REST API.",
    ),
    _row(
        "fpmarkets", "FP Markets", "broker", "https://www.fpmarkets.com", "",
        (OFFICIAL_CONNECT, TERMINAL_BRIDGE), _TERMINAL_MODES, "BLOCKED",
        "MT4/MT5/cTrader accounts only: no public REST API.",
    ),
    _row(
        "tickmill", "Tickmill", "broker", "https://www.tickmill.com", "",
        (OFFICIAL_CONNECT, TERMINAL_BRIDGE), _TERMINAL_MODES, "BLOCKED",
        "MT4/MT5 accounts only: no public REST API.",
    ),
    _row(
        "admirals", "Admirals", "broker", "https://www.admiralmarkets.com", "",
        (OFFICIAL_CONNECT, TERMINAL_BRIDGE), _TERMINAL_MODES, "BLOCKED",
        "MT4/MT5 accounts only: no public REST API.",
    ),
    _row(
        "hfm", "HFM", "broker", "https://www.hfm.com", "",
        (OFFICIAL_CONNECT, TERMINAL_BRIDGE), _TERMINAL_MODES, "BLOCKED",
        "MT4/MT5 accounts only: no public REST API.",
    ),
    _row(
        "avatrade", "AvaTrade", "broker", "https://www.avatrade.com", "",
        (OFFICIAL_CONNECT, TERMINAL_BRIDGE), _TERMINAL_MODES, "BLOCKED",
        "MT4/MT5 accounts only: no public REST API.",
    ),
    _row(
        "roboforex", "RoboForex", "broker", "https://roboforex.com", "",
        (OFFICIAL_CONNECT, TERMINAL_BRIDGE), _TERMINAL_MODES, "BLOCKED",
        "MT4/MT5 accounts only: no public REST API.",
    ),
    _row(
        "exness", "Exness", "broker", "https://www.exness.com", "",
        (OFFICIAL_CONNECT, TERMINAL_BRIDGE), _TERMINAL_MODES, "BLOCKED",
        "Listed separately from the MT5 bridge row: Exness itself publishes no trading REST API.",
    ),
    # ---- terminals and marketplaces --------------------------------------
    _row(
        "mt4", "MetaTrader 4", "terminal", "https://www.metatrader4.com", "",
        (TERMINAL_BRIDGE,), _TERMINAL_MODES, "NOT_IMPLEMENTED",
        "Needs its own Windows bridge: the MetaTrader5 package speaks MT5 only.",
    ),
    _row(
        "tradingview", "TradingView", "terminal", "https://www.tradingview.com", "",
        (OFFICIAL_CONNECT, READ_ONLY_METHOD),
        (PUBLIC_MARKET_DATA, READ_ONLY, ADVANCED_MARKET_DATA, MANUAL_ONLY),
        "BLOCKED", "No official trading API for third parties; alerts and manual trading only.",
    ),
    # ---- other markets ----------------------------------------------------
    _row(
        "dse", "Dar es Salaam Stock Exchange", "market", "https://www.dse.co.tz", "",
        (OFFICIAL_CONNECT, READ_ONLY_METHOD),
        (PUBLIC_MARKET_DATA, READ_ONLY, HISTORY_READ, MANUAL_ONLY),
        "DATA_REQUIRED", "No public broker API; needs a licensed broker arrangement before any routing.",
        country="TZ",
    ),
)


def _from_venue(venue) -> ProviderSpec:
    """Derive the catalogue row for a provider whose adapter lives in app/venues.py."""
    trading = venue.demo.order_ready or venue.live.order_ready
    modes = [
        PUBLIC_MARKET_DATA, READ_ONLY, ACCOUNT_READ, PORTFOLIO_READ, HISTORY_READ,
        POSITION_MANAGEMENT, MANUAL_ONLY,
    ]
    if trading:
        modes += [DEMO_TRADING, LIVE_TRADING, ORDER_MANAGEMENT]
    if venue.id == "mt5_exness":
        modes.append(TERMINAL_CONTROL)
    methods = [OFFICIAL_CONNECT, API_KEY if venue.id != "mt5_exness" else TERMINAL_BRIDGE]
    if venue.id == "fxcm":
        methods = [OFFICIAL_CONNECT, FIX]
    if trading:
        enabled = tuple(dict.fromkeys(modes))
    elif venue.read_only_ready:
        enabled = (PUBLIC_MARKET_DATA, READ_ONLY, MANUAL_ONLY)
    else:
        enabled = (MANUAL_ONLY,)
    return ProviderSpec(
        id=venue.id,
        name=venue.name,
        category="terminal" if venue.id == "mt5_exness" else ("broker" if venue.id in {"oanda", "fxcm", "ibkr"} else "exchange"),
        official_url=venue.official_url,
        api_docs=venue.docs,
        methods=tuple(methods),
        oauth=venue.oauth,
        environments=tuple(env.mode for env in venue.environments()),
        permission_modes=tuple(dict.fromkeys(modes)),
        status="TESTED" if trading else "NOT_IMPLEMENTED",
        notes=venue.notes,
        venue_id=venue.id,
        enabled_modes=enabled,
    )


def all_providers() -> list[ProviderSpec]:
    return [_from_venue(venue) for venue in VENUES] + list(CATALOGUE)


def provider_by_id(provider_id: str) -> ProviderSpec | None:
    return next((row for row in all_providers() if row.id == provider_id), None)


def categories() -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in all_providers():
        counts[row.category] = counts.get(row.category, 0) + 1
    return counts
