"""Venue registry and egress probe.

Every venue is recorded twice: a demo environment and a live one. Deriv4 routes orders itself today only on
Deriv, Binance Spot and OANDA (all three demo-first). The rest are capability records so an operator can
see exactly which endpoint each environment needs, which credentials it takes, and whether this host can
reach it. Adding a real order path is a reviewed change (see AGENTS.md).
"""

import asyncio
import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Literal

from app.config import settings
from app.store import store

PROBE_TTL_SECONDS = 300
PROBE_FAILURE_TTL_SECONDS = 60
# The container's TLS handshakes are slow enough that a wide burst times out; a few at a time is enough.
PROBE_CONCURRENCY = 6
PROBE_TIMEOUT_SECONDS = 10.0

Reachability = Literal[
    "reachable", "auth_required", "denied", "region_blocked", "edge_blocked", "unreachable"
]
Mode = Literal["demo", "live"]


@dataclass(frozen=True)
class EnvSpec:
    mode: Mode
    host: str
    probe_url: str
    credentials: tuple[str, ...]
    notes: str
    order_ready: bool = False


@dataclass(frozen=True)
class VenueSpec:
    id: str
    name: str
    asset_classes: tuple[str, ...]
    market_data: str
    trading: str
    auth: str
    docs: str
    demo: EnvSpec
    live: EnvSpec
    notes: str
    read_only_ready: bool = False
    trade_path: str = "not implemented"
    official_url: str = ""
    oauth: bool = False

    def environments(self) -> tuple[EnvSpec, EnvSpec]:
        return (self.demo, self.live)



VENUES: tuple[VenueSpec, ...] = (
    VenueSpec(
        id="deriv",
        name="Deriv",
        asset_classes=("synthetics", "forex", "indices", "commodities", "crypto", "stocks"),
        market_data="WebSocket JSON (ticks, active_symbols)",
        trading="WebSocket buy/proposal",
        auth="API token per account, encrypted at rest",
        docs="https://api.deriv.com",
        official_url="https://deriv.com",
        demo=EnvSpec(
            mode="demo",
            host="ws.derivws.com (virtual accounts)",
            probe_url="https://ws.derivws.com/websockets/v3?app_id=1089",
            credentials=("DERIV_APP_ID",),
            notes="Virtual-money accounts live on the same websocket as live ones.",
            order_ready=True,
        ),
        live=EnvSpec(
            mode="live",
            host="ws.derivws.com (real accounts)",
            probe_url="https://ws.derivws.com/websockets/v3?app_id=1089",
            credentials=("DERIV_APP_ID",),
            notes="Same endpoint as demo; the connected account type decides where the order lands.",
            order_ready=True,
        ),
        notes="The original venue; live execution is gated by the per-user toggle and caps.",
        read_only_ready=True,
        trade_path="implemented",
    ),
    VenueSpec(
        id="binance",
        name="Binance Spot",
        asset_classes=("crypto",),
        market_data="REST public (data-api.binance.vision)",
        trading="REST signed (HMAC SHA256)",
        auth="API key + secret per environment",
        docs="https://developers.binance.com/docs/binance-spot-api-docs",
        official_url="https://www.binance.com",
        demo=EnvSpec(
            mode="demo",
            host="testnet.binance.vision",
            probe_url="https://testnet.binance.vision/api/v3/time",
            credentials=("BINANCE_API_KEY", "BINANCE_API_SECRET"),
            notes="Spot testnet: real order semantics, fake balances. Keys come from testnet.binance.vision.",
            order_ready=True,
        ),
        live=EnvSpec(
            mode="live",
            host="api.binance.com",
            probe_url="https://api.binance.com/api/v3/time",
            credentials=("BINANCE_LIVE_API_KEY", "BINANCE_LIVE_API_SECRET"),
            notes="Answers 451 from this sandbox's region; testnet works, live needs a permitted region.",
            order_ready=True,
        ),
        notes="Market data works without keys through the public mirror.",
        read_only_ready=True,
        trade_path="implemented (demo + live)",
    ),
    VenueSpec(
        id="bybit",
        name="Bybit",
        asset_classes=("crypto",),
        market_data="REST v5 + WebSocket",
        trading="REST v5 signed (HMAC)",
        auth="API key + secret per environment",
        docs="https://bybit-exchange.github.io/docs/v5/intro",
        official_url="https://www.bybit.com",
        demo=EnvSpec(
            mode="demo",
            host="api-demo.bybit.com",
            probe_url="https://api-demo.bybit.com/v5/market/time",
            credentials=("BYBIT_DEMO_API_KEY", "BYBIT_DEMO_API_SECRET"),
            notes="Bybit runs a separate demo host for demo-trading accounts.",
            order_ready=True,
        ),
        live=EnvSpec(
            mode="live",
            host="api.bybit.com",
            probe_url="https://api.bybit.com/v5/market/time",
            credentials=("BYBIT_API_KEY", "BYBIT_API_SECRET"),
            notes="Cloudflare answers 403 for this sandbox's datacentre range.",
            order_ready=True,
        ),
        notes="Signed v5 client; egress from this region is refused, so verify from your own host.",
        trade_path="implemented (demo + live)",
    ),
    VenueSpec(
        id="oanda",
        name="OANDA",
        asset_classes=("forex", "indices", "commodities", "crypto"),
        market_data="REST v20",
        trading="REST v20 (bearer token)",
        auth="Personal access token per environment",
        docs="https://developer.oanda.com/rest-live-v20/introduction/",
        official_url="https://www.oanda.com",
        demo=EnvSpec(
            mode="demo",
            host="api-fxpractice.oanda.com",
            probe_url="https://api-fxpractice.oanda.com/v3/instruments",
            credentials=("OANDA_ACCOUNT_ID", "OANDA_API_TOKEN"),
            notes="Practice account: same API, fake money.",
            order_ready=True,
        ),
        live=EnvSpec(
            mode="live",
            host="api-fxtrade.oanda.com",
            probe_url="https://api-fxtrade.oanda.com/v3/instruments",
            credentials=("OANDA_LIVE_ACCOUNT_ID", "OANDA_LIVE_API_TOKEN"),
            notes="Separate token and account id from practice; never share them.",
            order_ready=True,
        ),
        notes="Practice and live are two hosts on the same v20 API.",
        trade_path="implemented (demo + live)",
    ),
    VenueSpec(
        id="fxcm",
        name="FXCM",
        asset_classes=("forex", "indices", "commodities"),
        market_data="FIX 4.4 / Java API",
        trading="FIX 4.4",
        auth="Account credentials over a FIX session",
        docs="https://www.fxcm.com/markets/api/",
        official_url="https://www.fxcm.com",
        demo=EnvSpec(
            mode="demo",
            host="FIX demo session",
            probe_url="https://restapi.fxcm.com/webservices/trading/settings",
            credentials=("FXCM_DEMO_USERNAME", "FXCM_DEMO_PASSWORD", "FXCM_FIX_HOST"),
            notes="Demo and live are separate FIX sessions, not separate HTTP hosts.",
        ),
        live=EnvSpec(
            mode="live",
            host="FIX live session",
            probe_url="https://restapi.fxcm.com/webservices/trading/settings",
            credentials=("FXCM_USERNAME", "FXCM_PASSWORD", "FXCM_FIX_HOST"),
            notes="The old REST host no longer resolves, so a FIX session is the only route.",
        ),
        notes="Not wired: needs a FIX client, which is a separate project.",
    ),
    VenueSpec(
        id="ibkr",
        name="Interactive Brokers",
        asset_classes=("stocks", "options", "futures", "forex", "bonds"),
        market_data="Web API (Client Portal Gateway) or TWS",
        trading="Web API / TWS API",
        auth="OAuth 1.0a or a gateway session with 2FA",
        docs="https://www.interactivebrokers.com/campus/ibkr-api-page/",
        official_url="https://www.interactivebrokers.com",
        oauth=True,
        demo=EnvSpec(
            mode="demo",
            host="api.ibkr.com (paper account)",
            probe_url="https://api.ibkr.com/v1/api/iserver/auth/status",
            credentials=("IBKR_PAPER_ACCOUNT_ID", "IBKR_OAUTH_CREDENTIALS"),
            notes="Paper trading uses the same gateway; the account id selects paper or live.",
        ),
        live=EnvSpec(
            mode="live",
            host="api.ibkr.com (live account)",
            probe_url="https://api.ibkr.com/v1/api/iserver/auth/status",
            credentials=("IBKR_ACCOUNT_ID", "IBKR_OAUTH_CREDENTIALS"),
            notes="The Client Portal Gateway must run next to the API container and stay logged in.",
        ),
        notes="Not wired: needs a gateway container plus OAuth, and 2FA re-auth handling.",
    ),
    VenueSpec(
        id="ctrader",
        name="cTrader (Spotware)",
        asset_classes=("forex", "indices", "commodities", "crypto"),
        market_data="Open API protobuf subscribe (gRPC)",
        trading="Open API gRPC over TLS",
        auth="OAuth application + per-broker account id",
        docs="https://help.ctrader.com/open-api/",
        official_url="https://ctrader.com",
        oauth=True,
        demo=EnvSpec(
            mode="demo",
            host="demo.ctraderapi.com:5035",
            probe_url="https://demo.ctraderapi.com:5035",
            credentials=("CTRADER_CLIENT_ID", "CTRADER_CLIENT_SECRET", "CTRADER_DEMO_ACCOUNT_ID"),
            notes="Demo host, same protobuf schema as live.",
        ),
        live=EnvSpec(
            mode="live",
            host="live.ctraderapi.com:5035",
            probe_url="https://live.ctraderapi.com:5035",
            credentials=("CTRADER_CLIENT_ID", "CTRADER_CLIENT_SECRET", "CTRADER_ACCOUNT_ID"),
            notes="Live host; a 400 from the gRPC port still proves the TLS path works.",
        ),
        notes="Not wired: needs a protobuf client and OAuth token refresh.",
    ),
    VenueSpec(
        id="okx",
        name="OKX",
        asset_classes=("crypto",),
        market_data="REST public (/api/v5/market/*)",
        trading="REST signed (HMAC SHA256, base64)",
        auth="API key + secret + passphrase per environment",
        docs="https://www.okx.com/docs-v5/en/",
        official_url="https://www.okx.com",
        demo=EnvSpec(
            mode="demo",
            host="www.okx.com (x-simulated-trading: 1)",
            probe_url="https://www.okx.com/api/v5/public/time",
            credentials=("OKX_DEMO_API_KEY", "OKX_DEMO_API_SECRET", "OKX_DEMO_PASSPHRASE"),
            notes="Demo trading is the same host plus the simulated-trading header; keys are demo keys.",
            order_ready=True,
        ),
        live=EnvSpec(
            mode="live",
            host="www.okx.com",
            probe_url="https://www.okx.com/api/v5/public/time",
            credentials=("OKX_API_KEY", "OKX_API_SECRET", "OKX_PASSPHRASE"),
            notes="Live keys need Trade permission and an IP allowlist; withdrawal scope stays off.",
            order_ready=True,
        ),
        notes="Spot market orders are quote-sized on buy, base-sized on sell using the last price.",
        trade_path="implemented (demo + live)",
    ),
    VenueSpec(
        id="kraken",
        name="Kraken",
        asset_classes=("crypto",),
        market_data="REST public (/0/public/*)",
        trading="REST signed (API-Sign: HMAC SHA512)",
        auth="API key + private key (base64)",
        docs="https://docs.kraken.com/api/",
        official_url="https://www.kraken.com",
        demo=EnvSpec(
            mode="demo",
            host="api.kraken.com (no sandbox published)",
            probe_url="https://api.kraken.com/0/public/Time",
            credentials=("KRAKEN_API_KEY", "KRAKEN_API_PRIVATE_KEY"),
            notes="Kraken publishes no spot sandbox, so there is no demo book to route to.",
            order_ready=False,
        ),
        live=EnvSpec(
            mode="live",
            host="api.kraken.com",
            probe_url="https://api.kraken.com/0/public/Time",
            credentials=("KRAKEN_API_KEY", "KRAKEN_API_PRIVATE_KEY"),
            notes="Orders are live-only; volumes are converted from quote value at the last price.",
            order_ready=True,
        ),
        notes="Live-only by provider design: a 'demo' connection is refused instead of hitting the real book.",
        trade_path="implemented (live only; no provider sandbox)",
    ),
    VenueSpec(
        id="mt5_exness",
        name="MetaTrader 5 (Exness and other MT5 brokers)",
        asset_classes=("forex", "metals", "indices", "crypto", "stocks"),
        market_data="MT5 terminal protocol",
        trading="MT5 terminal protocol",
        auth="Broker login + password + server name",
        docs="https://www.mql5.com/en/docs/python_metatrader5",
        official_url="https://www.exness.com",
        demo=EnvSpec(
            mode="demo",
            host="broker demo server",
            probe_url="https://api.exness.com",
            credentials=("MT5_DEMO_BRIDGE_URL", "MT5_BRIDGE_SECRET"),
            notes="Demo accounts sit on the broker's demo server; reach them through the bridge.",
            order_ready=True,
        ),
        live=EnvSpec(
            mode="live",
            host="broker live server",
            probe_url="https://api.exness.com",
            credentials=("MT5_LIVE_BRIDGE_URL", "MT5_BRIDGE_SECRET"),
            notes="Live accounts use the live server; reach them through the bridge.",
            order_ready=True,
        ),
        notes=(
            "MT5 has no HTTP API. Deriv4 talks to integrations/mt5_bridge, which you run next to a Windows "
            "terminal: separate demo and live bridge URLs, one shared HMAC secret."
        ),
        trade_path="implemented via bridge (demo + live)",
    ),
)


def venue_by_id(venue_id: str) -> VenueSpec | None:
    return next((venue for venue in VENUES if venue.id == venue_id), None)


def env_of(venue: VenueSpec, mode: Mode) -> EnvSpec:
    return venue.demo if mode == "demo" else venue.live


def env_credentials(venue_id: str, mode: Mode) -> tuple[str, ...]:
    venue = venue_by_id(venue_id)
    return env_of(venue, mode).credentials if venue else ()


def credentials_present(venue_id: str, mode: Mode) -> bool:
    """True when every credential name for that environment has a non-empty value in settings."""
    values = settings.model_dump()
    names = env_credentials(venue_id, mode)
    return bool(names) and all(str(values.get(name.lower(), "") or "").strip() for name in names)


def orders_allowed(venue_id: str, mode: Mode) -> bool:
    """Venue order routing is off by default; live also needs an explicit per-venue allowlist entry."""
    if not settings.venue_orders_enabled:
        return False
    if mode == "demo":
        return True
    allowed = {part.strip() for part in settings.venue_live_enabled.split(",") if part.strip()}
    return venue_id in allowed


def classify(status: int | None, error: str | None) -> Reachability:
    if error is not None or status is None:
        return "unreachable"
    if status == 451:
        return "region_blocked"
    if status in (521, 522, 523, 524, 525, 526, 530):
        return "edge_blocked"
    if status == 403:
        # Cloudflare in front of an exchange answers 403 for refused datacentre ranges as well as for bad
        # credentials; report it as denied rather than guessing which one it is.
        return "denied"
    if status in (400, 401, 404, 405, 426):
        return "auth_required"
    if 200 <= status < 400:
        return "reachable"
    return "unreachable"


def _probe_blocking(url: str, timeout: float) -> tuple[int | None, str | None, int]:
    started = time.perf_counter()
    request = urllib.request.Request(url, method="GET", headers={"User-Agent": "deriv4-egress-probe"})
    context = ssl.create_default_context()
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
            status, error = response.status, None
    except urllib.error.HTTPError as exc:
        status, error = exc.code, None
    except (urllib.error.URLError, socket.timeout, ssl.SSLError, OSError) as exc:
        status, error = None, str(exc)
    return status, error, int((time.perf_counter() - started) * 1000)


def _cache_key(venue_id: str, mode: Mode) -> str:
    return f"venue:probe:{venue_id}:{mode}"


async def cached_probe(venue_id: str, mode: Mode) -> dict[str, object] | None:
    cached = await store.get(_cache_key(venue_id, mode))
    if cached is None:
        return None
    return json.loads(cached) if isinstance(cached, str) else dict(cached)


async def probe_env(venue: VenueSpec, env: EnvSpec, timeout: float = PROBE_TIMEOUT_SECONDS) -> dict:
    cached = await cached_probe(venue.id, env.mode)
    if cached is not None:
        return cached

    status, error, latency_ms = await asyncio.to_thread(_probe_blocking, env.probe_url, timeout)
    if error is not None and "timed out" in error:
        # The first TLS handshake out of a cold container can time out while egress warms up.
        await asyncio.sleep(0.5)
        status, error, latency_ms = await asyncio.to_thread(_probe_blocking, env.probe_url, timeout)
    result = {
        "venue": venue.id,
        "mode": env.mode,
        "reachability": classify(status, error),
        "http_status": status,
        "latency_ms": latency_ms,
        "detail": error or f"HTTP {status} from {env.probe_url}",
        "probe_url": env.probe_url,
    }
    ttl = PROBE_FAILURE_TTL_SECONDS if result["reachability"] == "unreachable" else PROBE_TTL_SECONDS
    await store.set(_cache_key(venue.id, env.mode), json.dumps(result), ttl)
    return result


async def probe_all(venue_ids: tuple[str, ...] | None = None) -> list[dict]:
    """Probe every environment once, deduplicating identical endpoints (Deriv, IBKR, FXCM, MT5)."""
    selected = [venue for venue in VENUES if venue_ids is None or venue.id in venue_ids]
    targets = [(venue, env) for venue in selected for env in venue.environments()]
    limit = asyncio.Semaphore(PROBE_CONCURRENCY)
    by_url: dict[str, dict] = {}
    locks: dict[str, asyncio.Lock] = {}

    async def one(venue: VenueSpec, env: EnvSpec) -> None:
        if env.probe_url in by_url:
            return
        async with limit:
            lock = locks.setdefault(env.probe_url, asyncio.Lock())
            async with lock:
                if env.probe_url in by_url:
                    return
                by_url[env.probe_url] = await probe_env(venue, env)

    await asyncio.gather(*(one(venue, env) for venue, env in targets))
    return [
        {**by_url[env.probe_url], "venue": venue.id, "mode": env.mode}
        for venue, env in targets
    ]
