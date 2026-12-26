"""Venue registry and egress probe.

Deriv4 trades through Deriv today. Everything else in this registry is a *capability record*: what the
venue offers, what credentials it needs, which host an operator must allow through their firewall, and
whether this deployment can currently reach it. Adding real order routing for another venue is a reviewed
change (see AGENTS.md); this module deliberately reports "not implemented" rather than pretending.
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

from app.store import store

PROBE_TTL_SECONDS = 300
PROBE_FAILURE_TTL_SECONDS = 60

Reachability = Literal[
    "reachable", "auth_required", "denied", "region_blocked", "edge_blocked", "unreachable"
]

# A handful of TLS handshakes at once is plenty; the container's 6s handshakes time out under load.
PROBE_CONCURRENCY = 4
PROBE_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class VenueSpec:
    id: str
    name: str
    asset_classes: tuple[str, ...]
    market_data: str
    trading: str
    auth: str
    probe_url: str
    docs: str
    credentials: tuple[str, ...]
    notes: str
    read_only_ready: bool = False
    trade_path: str = "not implemented"


VENUES: tuple[VenueSpec, ...] = (
    VenueSpec(
        id="deriv",
        name="Deriv",
        asset_classes=("synthetics", "forex", "indices", "commodities", "crypto", "stocks"),
        market_data="WebSocket JSON (ticks, active_symbols)",
        trading="WebSocket buy/proposal",
        auth="API token per account, encrypted at rest",
        probe_url="https://ws.derivws.com/websockets/v3?app_id=1089",
        docs="https://api.deriv.com",
        credentials=("DERIV_APP_ID", "per-account API token"),
        notes="The only venue with order routing in Deriv4.",
        read_only_ready=True,
        trade_path="implemented",
    ),
    VenueSpec(
        id="binance",
        name="Binance",
        asset_classes=("crypto",),
        market_data="REST public (data-api.binance.vision)",
        trading="REST signed (HMAC) + userData stream",
        auth="API key + secret, IP allowlist recommended",
        probe_url="https://data-api.binance.vision/api/v3/ping",
        docs="https://developers.binance.com/docs/binance-spot-api-docs",
        credentials=("BINANCE_API_KEY", "BINANCE_API_SECRET"),
        notes="api.binance.com answers 451 from this region; the public data mirror does not.",
        read_only_ready=True,
        trade_path="read-only adapter",
    ),
    VenueSpec(
        id="bybit",
        name="Bybit",
        asset_classes=("crypto",),
        market_data="REST public v5 + WebSocket",
        trading="REST v5 signed (HMAC)",
        auth="API key + secret",
        probe_url="https://api.bybit.com/v5/market/time",
        docs="https://bybit-exchange.github.io/docs/v5/intro",
        credentials=("BYBIT_API_KEY", "BYBIT_API_SECRET"),
        notes="Cloudflare answers 403 for this sandbox's datacentre range; verify egress from your host.",
    ),
    VenueSpec(
        id="oanda",
        name="OANDA",
        asset_classes=("forex", "indices", "commodities", "crypto"),
        market_data="REST v20 (practice and live hosts)",
        trading="REST v20 signed (bearer token)",
        auth="Personal access token; separate practice and live hosts",
        probe_url="https://api-fxpractice.oanda.com/v3/instruments",
        docs="https://developer.oanda.com/rest-live-v20/introduction/",
        credentials=("OANDA_ACCOUNT_ID", "OANDA_API_TOKEN"),
        notes="Answers 405 to an unauthenticated GET, which still proves reachability.",
    ),
    VenueSpec(
        id="fxcm",
        name="FXCM",
        asset_classes=("forex", "indices", "commodities"),
        market_data="FIX / Java API (REST endpoint retired)",
        trading="FIX 4.4",
        auth="Account credentials over FIX session",
        probe_url="https://restapi.fxcm.com/webservices/trading/settings",
        docs="https://www.fxcm.com/markets/api/",
        credentials=("FXCM_USERNAME", "FXCM_PASSWORD", "FXCM_FIX_HOST"),
        notes="restapi.fxcm.com no longer resolves; plan a FIX session before considering FXCM.",
    ),
    VenueSpec(
        id="ibkr",
        name="Interactive Brokers",
        asset_classes=("stocks", "options", "futures", "forex", "bonds"),
        market_data="Web API (needs Client Portal Gateway) or TWS API",
        trading="Web API / TWS API",
        auth="OAuth 1.0a or a local gateway session with 2FA",
        probe_url="https://api.ibkr.com/v1/api/iserver/auth/status",
        docs="https://www.interactivebrokers.com/campus/ibkr-api-page/",
        credentials=("IBKR_ACCOUNT_ID", "IBKR_OAUTH_CREDENTIALS"),
        notes="Answers 401 without a session; the gateway must run next to the API container.",
    ),
    VenueSpec(
        id="ctrader",
        name="cTrader (Spotware)",
        asset_classes=("forex", "indices", "commodities", "crypto"),
        market_data="Open API protobuf subscribe (gRPC over TLS)",
        trading="Open API gRPC over TLS (protobuf)",
        auth="OAuth application + account id, per-broker",
        probe_url="https://live.ctraderapi.com:5035",
        docs="https://help.ctrader.com/open-api/",
        credentials=("CTRADER_CLIENT_ID", "CTRADER_CLIENT_SECRET", "CTRADER_ACCOUNT_ID"),
        notes="A 400 from the gRPC port still proves the TCP/TLS path works.",
    ),
    VenueSpec(
        id="mt5_exness",
        name="MetaTrader 5 (Exness and other MT5 brokers)",
        asset_classes=("forex", "metals", "indices", "crypto", "stocks"),
        market_data="MT5 terminal protocol (no public REST)",
        trading="MT5 terminal protocol",
        auth="Broker login + password + server name",
        probe_url="https://api.exness.com",
        docs="https://www.mql5.com/en/docs/python_metatrader5",
        credentials=("MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"),
        notes=(
            "MT5 has no HTTP trading API. Trading needs a Windows terminal with the MetaTrader5 Python "
            "package, or a vetted bridge; neither can run in this Linux API container as-is."
        ),
    ),
)


def venue_by_id(venue_id: str) -> VenueSpec | None:
    return next((venue for venue in VENUES if venue.id == venue_id), None)


def classify(status: int | None, error: str | None) -> Reachability:
    if error is not None:
        return "unreachable"
    if status is None:
        return "unreachable"
    if status == 451:
        return "region_blocked"
    if status in (521, 522, 523, 524, 525, 526, 530):
        return "edge_blocked"
    if status == 403:
        # Cloudflare in front of an exchange answers 403 for refused datacentre ranges as well as for
        # bad credentials; report it as denied rather than guessing which one it is.
        return "denied"
    if status in (400, 401, 404, 405, 426):  # noqa: PLR2004 - venue-specific answers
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
            status = response.status
            error = None
    except urllib.error.HTTPError as exc:
        status, error = exc.code, None
    except (urllib.error.URLError, socket.timeout, ssl.SSLError, OSError) as exc:
        status, error = None, str(exc)
    latency_ms = int((time.perf_counter() - started) * 1000)
    return status, error, latency_ms


def _cache_key(venue_id: str) -> str:
    return f"venue:probe:{venue_id}"


async def cached_probe(venue_id: str) -> dict[str, object] | None:
    cached = await store.get(_cache_key(venue_id))
    if cached is None:
        return None
    return json.loads(cached) if isinstance(cached, str) else dict(cached)


async def probe_venue(spec: VenueSpec, timeout: float = PROBE_TIMEOUT_SECONDS) -> dict[str, object]:
    cached = await cached_probe(spec.id)
    if cached is not None:
        return cached

    status, error, latency_ms = await asyncio.to_thread(_probe_blocking, spec.probe_url, timeout)
    if error is not None and "timed out" in error:
        # The first TLS handshake out of a cold container can time out while the egress path warms up.
        await asyncio.sleep(0.5)
        status, error, latency_ms = await asyncio.to_thread(_probe_blocking, spec.probe_url, timeout)
    result: dict[str, object] = {
        "venue": spec.id,
        "reachability": classify(status, error),
        "http_status": status,
        "latency_ms": latency_ms,
        "detail": error or f"HTTP {status} from {spec.probe_url}",
        "probe_url": spec.probe_url,
    }
    ttl = PROBE_FAILURE_TTL_SECONDS if result["reachability"] == "unreachable" else PROBE_TTL_SECONDS
    await store.set(_cache_key(spec.id), json.dumps(result), ttl)
    return result


async def probe_all(venue_ids: tuple[str, ...] | None = None) -> list[dict[str, object]]:
    selected = [venue for venue in VENUES if venue_ids is None or venue.id in venue_ids]
    limit = asyncio.Semaphore(PROBE_CONCURRENCY)

    async def one(spec: VenueSpec) -> dict[str, object]:
        async with limit:
            return await probe_venue(spec)

    return list(await asyncio.gather(*(one(venue) for venue in selected)))
