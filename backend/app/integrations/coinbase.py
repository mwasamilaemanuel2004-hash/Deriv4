"""Coinbase public market-data adapter.

Public endpoints only. There is no API key, no account access and no order path
in this module: the descriptor reports ``order_execution`` and
``private_account`` as ``UNAVAILABLE`` so a working feed can never be mistaken
for a trading connection.

Endpoints used (all documented at https://docs.cdp.coinbase.com/exchange/):

* ``GET /time`` — provider clock, used to normalise timestamps and to clamp the
  request window so a skewed local clock cannot ask for bars in the future.
* ``GET /products`` — product discovery.
* ``GET /products/{id}`` — one product.
* ``GET /products/{id}/candles`` — historical candles, at most 300 per request.
* ``GET /products/{id}/ticker`` — last trade, bid and ask.
* ``GET /products/{id}/trades`` — recent public trades (ticks).
* ``wss://ws-feed.exchange.coinbase.com`` — public ticker/heartbeat stream.
"""

from __future__ import annotations

import asyncio
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

import websockets
from websockets.exceptions import ConnectionClosed

from app.enums import CapabilityState, ConnectionState, MarketDivision
from app.health import AdapterHealth
from app.integrations.contracts import PROBE_CONTRACT_VERSION, AdapterDescriptor, IntegrationAdapter

DEFAULT_REST_URL = "https://api.exchange.coinbase.com"
DEFAULT_WS_URL = "wss://ws-feed.exchange.coinbase.com"

# Coinbase publishes these granularities for the candles endpoint, in seconds.
GRANULARITIES: dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "6h": 21600,
    "1d": 86400,
}
MAX_CANDLES_PER_REQUEST = 300
MAX_TRADES_PER_REQUEST = 1000
RATE_LIMIT = (
    "Public endpoints allow about 10 requests/second per IP; a 429 carries Retry-After "
    "when the edge sets it, otherwise the client backs off exponentially."
)
RETRY_POLICY = "up to 3 attempts on 429, 5xx and network errors, exponential backoff from 0.5 s"
USER_AGENT = "MWASA-Deriv4/1.0 (research; public market data)"


class CoinbaseAPIError(RuntimeError):
    """A request failed. ``retryable`` says whether a retry could plausibly help."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        endpoint: str = "",
        retryable: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.endpoint = endpoint
        self.retryable = retryable
        self.retry_after = retry_after


class CoinbaseDataError(ValueError):
    """The provider answered, but the payload cannot be trusted."""


class CoinbaseStreamError(RuntimeError):
    """The public stream could not be established or kept alive."""


def normalise_product_id(symbol: str) -> str:
    """Map any accepted spelling onto Coinbase's ``BASE-QUOTE`` form.

    ``btc/usd``, ``BTCUSD`` and ``btc-usd`` all become ``BTC-USD``. An
    unrecognisable symbol is returned upper-cased rather than guessed at, so the
    provider rejects it instead of the platform inventing a product.
    """

    cleaned = symbol.strip().upper().replace("/", "-").replace("_", "-")
    if "-" in cleaned:
        base, _, quote = cleaned.partition("-")
        return f"{base}-{quote}"
    for quote in ("USDT", "USDC", "USD", "EUR", "GBP", "BTC", "ETH"):
        if cleaned.endswith(quote) and len(cleaned) > len(quote):
            return f"{cleaned[: -len(quote)]}-{quote}"
    return cleaned


def normalise_timestamp(value: object) -> float:
    """Return UTC epoch seconds for a provider timestamp.

    Coinbase returns epoch seconds in candles and ISO-8601 in trades and on the
    stream. Both are accepted, and anything else raises rather than defaulting to
    "now", which would silently invent an observation time.
    """

    if isinstance(value, bool):
        raise CoinbaseDataError(f"timestamp {value!r} is not a number")
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return float(text)
        except ValueError:
            pass
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as error:
            raise CoinbaseDataError(f"unrecognised timestamp {value!r}") from error
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.timestamp()
    raise CoinbaseDataError(f"unrecognised timestamp {value!r}")


@dataclass(frozen=True)
class CoinbaseCandle:
    """One candle, with the provider's own timestamp kept next to ours."""

    product_id: str
    start: float
    open: float
    high: float
    low: float
    close: float
    volume: float
    provider_timestamp: object

    def as_row(self) -> list[float]:
        return [self.start, self.open, self.high, self.low, self.close, self.volume]

    def as_dict(self) -> dict[str, object]:
        return {
            "product_id": self.product_id,
            "start": self.start,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "provider_timestamp": self.provider_timestamp,
        }


@dataclass(frozen=True)
class CandleGap:
    previous: float
    following: float
    missing: int

    def as_dict(self) -> dict[str, object]:
        return {"previous": self.previous, "following": self.following, "missing": self.missing}


@dataclass(frozen=True)
class CandlePage:
    """A parsed candles response plus the defects found while parsing it."""

    product_id: str
    granularity: int
    candles: tuple[CoinbaseCandle, ...]
    duplicates: int = 0
    rejected: tuple[str, ...] = ()

    def gaps(self) -> tuple[CandleGap, ...]:
        """Windows with no candle. A gap is reported, never filled."""

        if self.granularity <= 0 or len(self.candles) < 2:
            return ()
        gaps: list[CandleGap] = []
        for previous, following in zip(self.candles, self.candles[1:], strict=False):
            delta = following.start - previous.start
            if delta > self.granularity:
                missing = int(round(delta / self.granularity)) - 1
                if missing > 0:
                    gaps.append(
                        CandleGap(previous=previous.start, following=following.start, missing=missing)
                    )
        return tuple(gaps)

    def quality(self) -> dict[str, object]:
        gaps = self.gaps()
        return {
            "bars": len(self.candles),
            "duplicates": self.duplicates,
            "rejected_rows": len(self.rejected),
            "gaps": len(gaps),
            "missing_bars": sum(gap.missing for gap in gaps),
            "first_timestamp": self.candles[0].start if self.candles else None,
            "last_timestamp": self.candles[-1].start if self.candles else None,
            "passed": not (self.duplicates or self.rejected or gaps),
        }


def parse_candles(product_id: str, rows: Iterable[object], granularity: int) -> CandlePage:
    """Parse ``[[time, low, high, open, close, volume], ...]``.

    Rows are returned newest first by Coinbase. Contradictory duplicates (same
    start, different values) are rejected rather than silently resolved; exact
    duplicates are counted and collapsed.
    """

    by_start: dict[float, CoinbaseCandle] = {}
    duplicates = 0
    rejected: list[str] = []
    for index, row in enumerate(rows):
        if not isinstance(row, list | tuple) or len(row) != 6:
            rejected.append(f"row {index}: expected 6 fields")
            continue
        try:
            start = normalise_timestamp(row[0])
            low, high, open_, close, volume = (float(value) for value in row[1:])
        except (TypeError, ValueError, CoinbaseDataError) as error:
            rejected.append(f"row {index}: {error}")
            continue
        if min(low, high, open_, close) <= 0:
            rejected.append(f"row {index}: non-positive price")
            continue
        if low > high or not (low <= open_ <= high and low <= close <= high):
            rejected.append(f"row {index}: OHLC ordering violated")
            continue
        candle = CoinbaseCandle(
            product_id=product_id,
            start=start,
            open=open_,
            high=high,
            low=low,
            close=close,
            volume=volume,
            provider_timestamp=row[0],
        )
        previous = by_start.get(start)
        if previous is not None:
            duplicates += 1
            if previous.as_row()[1:] != candle.as_row()[1:]:
                rejected.append(f"row {index}: conflicting duplicate for start {start}")
            continue
        by_start[start] = candle
    candles = tuple(by_start[start] for start in sorted(by_start))
    return CandlePage(
        product_id=product_id,
        granularity=granularity,
        candles=candles,
        duplicates=duplicates,
        rejected=tuple(rejected),
    )


class CoinbasePublicClient:
    """Blocking HTTP wrapped in ``asyncio.to_thread``; no third-party dependency.

    ``base_url`` is injectable so tests can drive the real request path against a
    local server instead of mocking the client.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_REST_URL,
        *,
        timeout: float = 10.0,
        attempts: int = 3,
        backoff: float = 0.5,
        min_interval: float = 0.1,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        scheme = urllib.parse.urlparse(self.base_url).scheme
        if scheme not in {"http", "https"}:
            raise ValueError(f"base_url must use http or https, not {scheme or 'nothing'!r}")
        self.timeout = timeout
        self.attempts = max(1, attempts)
        self.backoff = backoff
        self.min_interval = min_interval
        self._lock = asyncio.Lock()
        self._last_request = 0.0

    async def _throttle(self) -> None:
        if self.min_interval <= 0:
            return
        async with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last_request)
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_request = time.monotonic()

    def _blocking_get(self, url: str) -> tuple[int, Mapping[str, str], str]:
        request = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
        )
        try:
            # The scheme is restricted to http(s) in __init__, before any request.
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # nosec B310
                return (
                    int(response.status),
                    dict(response.headers),
                    response.read().decode("utf-8", "replace"),
                )
        except urllib.error.HTTPError as error:
            body = error.read().decode("utf-8", "replace") if error.fp else ""
            return int(error.code), dict(error.headers or {}), body

    async def get_json(self, path: str, params: Mapping[str, object] | None = None) -> Any:
        query = ""
        if params:
            query = "?" + urllib.parse.urlencode(
                {key: value for key, value in params.items() if value is not None}
            )
        url = f"{self.base_url}{path}{query}"
        last: CoinbaseAPIError | None = None
        for attempt in range(self.attempts):
            await self._throttle()
            try:
                status, headers, body = await asyncio.to_thread(self._blocking_get, url)
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                last = CoinbaseAPIError(
                    f"could not reach {url}: {type(error).__name__}: {error}",
                    endpoint=path,
                    retryable=True,
                )
            else:
                if 200 <= status < 300:
                    try:
                        return json.loads(body)
                    except json.JSONDecodeError as error:
                        raise CoinbaseAPIError(
                            f"{path} returned a non-JSON body: {error}", status=status, endpoint=path
                        ) from error
                retry_after = headers.get("Retry-After")
                last = CoinbaseAPIError(
                    f"{path} returned HTTP {status}: {body[:200] or 'no body'}",
                    status=status,
                    endpoint=path,
                    retryable=status == 429 or status >= 500,
                    retry_after=float(retry_after) if retry_after and retry_after.isdigit() else None,
                )
            if last is None or not last.retryable or attempt == self.attempts - 1:
                break
            delay = last.retry_after if last.retry_after is not None else self.backoff * (2**attempt)
            await asyncio.sleep(delay)
        assert last is not None
        raise last

    async def server_time(self) -> dict[str, Any]:
        payload = await self.get_json("/time")
        if not isinstance(payload, dict) or "epoch" not in payload:
            raise CoinbaseDataError(f"/time returned an unexpected payload: {payload!r}")
        return payload

    async def products(self) -> list[dict[str, Any]]:
        payload = await self.get_json("/products")
        if not isinstance(payload, list):
            raise CoinbaseDataError("/products did not return a list")
        return [item for item in payload if isinstance(item, dict)]

    async def product(self, product_id: str) -> dict[str, Any]:
        payload = await self.get_json(f"/products/{normalise_product_id(product_id)}")
        if not isinstance(payload, dict):
            raise CoinbaseDataError(f"/products/{product_id} did not return an object")
        return payload

    async def ticker(self, product_id: str) -> dict[str, Any]:
        payload = await self.get_json(f"/products/{normalise_product_id(product_id)}/ticker")
        if not isinstance(payload, dict):
            raise CoinbaseDataError(f"/ticker for {product_id} did not return an object")
        return payload

    async def trades(self, product_id: str, limit: int = 100) -> list[dict[str, Any]]:
        capped = max(1, min(limit, MAX_TRADES_PER_REQUEST))
        payload = await self.get_json(
            f"/products/{normalise_product_id(product_id)}/trades", {"limit": capped}
        )
        if not isinstance(payload, list):
            raise CoinbaseDataError(f"/trades for {product_id} did not return a list")
        return [item for item in payload if isinstance(item, dict)]

    async def candles(
        self,
        product_id: str,
        *,
        granularity: int = 60,
        start: float | None = None,
        end: float | None = None,
    ) -> CandlePage:
        if granularity not in GRANULARITIES.values():
            raise CoinbaseDataError(
                f"granularity {granularity} is not one of {sorted(GRANULARITIES.values())}"
            )
        product = normalise_product_id(product_id)
        params: dict[str, object] = {"granularity": granularity}
        if start is not None:
            params["start"] = datetime.fromtimestamp(start, tz=UTC).isoformat()
        if end is not None:
            params["end"] = datetime.fromtimestamp(end, tz=UTC).isoformat()
        payload = await self.get_json(f"/products/{product}/candles", params)
        if not isinstance(payload, list):
            raise CoinbaseDataError(f"/candles for {product} did not return a list")
        return parse_candles(product, payload, granularity)

    async def candles_window(
        self,
        product_id: str,
        *,
        timeframe: str,
        count: int,
    ) -> CandlePage:
        """Fetch up to ``count`` candles ending at the provider's current time.

        The window is clamped to the provider clock, so a local clock that is
        behind (or ahead) cannot request future bars. Requests are paged because
        Coinbase returns at most 300 candles per call.
        """

        if timeframe not in GRANULARITIES:
            raise CoinbaseDataError(f"timeframe {timeframe!r} is not one of {sorted(GRANULARITIES)}")
        granularity = GRANULARITIES[timeframe]
        clock = await self.server_time()
        provider_now = normalise_timestamp(clock["epoch"])
        wanted = max(1, count)
        collected: dict[float, CoinbaseCandle] = {}
        duplicates = 0
        rejected: list[str] = []
        end = provider_now
        while len(collected) < wanted:
            page_size = min(MAX_CANDLES_PER_REQUEST, wanted - len(collected))
            start = end - page_size * granularity
            page = await self.candles(product_id, granularity=granularity, start=start, end=end)
            duplicates += page.duplicates
            rejected.extend(page.rejected)
            if not page.candles:
                break
            for candle in page.candles:
                collected.setdefault(candle.start, candle)
            earliest = page.candles[0].start
            if earliest >= end:
                break
            end = earliest
            if len(page.candles) < page_size:
                # The provider returned less than asked for: it has no more history.
                break
        ordered = tuple(collected[start] for start in sorted(collected))
        return CandlePage(
            product_id=normalise_product_id(product_id),
            granularity=granularity,
            candles=ordered,
            duplicates=duplicates,
            rejected=tuple(rejected),
        )


@dataclass(frozen=True)
class TickerUpdate:
    """One public stream message, normalised."""

    product_id: str
    price: float
    time: float
    sequence: int | None
    best_bid: float | None
    best_ask: float | None
    kind: str = "ticker"

    def as_dict(self) -> dict[str, object]:
        return {
            "product_id": self.product_id,
            "price": self.price,
            "time": self.time,
            "sequence": self.sequence,
            "best_bid": self.best_bid,
            "best_ask": self.best_ask,
            "kind": self.kind,
        }


@dataclass
class StreamStats:
    messages: int = 0
    tickers: int = 0
    heartbeats: int = 0
    reconnects: int = 0
    stale_reconnects: int = 0
    last_sequence: int | None = None
    last_message_at: float | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "messages": self.messages,
            "tickers": self.tickers,
            "heartbeats": self.heartbeats,
            "reconnects": self.reconnects,
            "stale_reconnects": self.stale_reconnects,
            "last_sequence": self.last_sequence,
            "last_message_at": self.last_message_at,
        }


class CoinbaseTickerStream:
    """Public ticker/heartbeat stream with reconnection and a staleness watchdog.

    Coinbase's public ``sequence`` counter is shared by every product on the
    channel, so a jump in it does not prove that a message for *this* product was
    lost. The stream therefore does not claim gap detection: it reports liveness
    (heartbeats, last message age) and reconnects when the feed goes quiet.
    """

    def __init__(
        self,
        product_ids: Sequence[str],
        *,
        url: str = DEFAULT_WS_URL,
        open_timeout: float = 10.0,
        stale_after: float = 30.0,
        max_reconnects: int = 3,
        backoff: float = 1.0,
    ) -> None:
        if not product_ids:
            raise ValueError("at least one product id is required")
        self.product_ids = tuple(normalise_product_id(product) for product in product_ids)
        self.url = url
        self.open_timeout = open_timeout
        self.stale_after = stale_after
        self.max_reconnects = max_reconnects
        self.backoff = backoff
        self.stats = StreamStats()

    @property
    def subscription(self) -> dict[str, object]:
        return {
            "type": "subscribe",
            "product_ids": list(self.product_ids),
            "channels": ["ticker", "heartbeat"],
        }

    def _parse(self, raw: str) -> TickerUpdate | None:
        message = json.loads(raw)
        if not isinstance(message, dict):
            raise CoinbaseDataError(f"stream message is not an object: {raw[:120]}")
        kind = str(message.get("type") or "")
        if kind == "error":
            raise CoinbaseStreamError(f"provider stream error: {message.get('message') or message}")
        self.stats.messages += 1
        self.stats.last_message_at = time.time()
        if kind == "heartbeat":
            self.stats.heartbeats += 1
            return None
        if kind != "ticker":
            return None
        product = normalise_product_id(str(message.get("product_id") or ""))
        if product not in self.product_ids:
            return None
        price = message.get("price")
        if price is None:
            return None
        sequence = message.get("sequence")
        update = TickerUpdate(
            product_id=product,
            price=float(price),
            time=normalise_timestamp(message.get("time")),
            sequence=int(sequence) if isinstance(sequence, int | str) and str(sequence).isdigit() else None,
            best_bid=float(message["best_bid"]) if message.get("best_bid") else None,
            best_ask=float(message["best_ask"]) if message.get("best_ask") else None,
        )
        self.stats.tickers += 1
        self.stats.last_sequence = update.sequence
        return update

    async def _subscribe(self, socket: Any) -> None:
        await socket.send(json.dumps(self.subscription))
        while True:
            raw = await asyncio.wait_for(socket.recv(), timeout=self.open_timeout)
            message = json.loads(raw)
            if not isinstance(message, dict):
                continue
            if message.get("type") == "subscriptions":
                return
            if message.get("type") == "error":
                raise CoinbaseStreamError(f"subscription refused: {message.get('message') or message}")

    async def stream(self) -> AsyncIterator[TickerUpdate]:
        reconnects = 0
        while True:
            try:
                async with websockets.connect(self.url, open_timeout=self.open_timeout) as socket:
                    await self._subscribe(socket)
                    while True:
                        raw = await asyncio.wait_for(socket.recv(), timeout=self.stale_after)
                        update = self._parse(str(raw))
                        if update is not None:
                            yield update
            except TimeoutError as error:
                self.stats.stale_reconnects += 1
                failure: Exception = CoinbaseStreamError(
                    f"no message within {self.stale_after}s; reconnecting"
                )
                cause: Exception = error
            except (ConnectionClosed, OSError, websockets.WebSocketException) as error:
                failure = CoinbaseStreamError(f"stream closed: {type(error).__name__}: {error}")
                cause = error
            reconnects += 1
            self.stats.reconnects += 1
            if reconnects > self.max_reconnects:
                raise CoinbaseStreamError(
                    f"stream failed {reconnects} times without a usable run; last error: {failure}"
                ) from cause
            await asyncio.sleep(self.backoff * reconnects)


class CoinbaseAdapter(IntegrationAdapter):
    """Registry-facing adapter: descriptors are static truth, health is live truth."""

    provider = "coinbase"

    def __init__(self, client: CoinbasePublicClient | None = None) -> None:
        self._client = client or CoinbasePublicClient()

    def descriptor(self) -> AdapterDescriptor:
        return AdapterDescriptor(
            provider=self.provider,
            display_name="Coinbase Exchange",
            kind="market_data",
            divisions=(MarketDivision.CRYPTO,),
            docs_url="https://docs.cdp.coinbase.com/exchange/",
            credential_requirements=(),
            capabilities={
                "connection": CapabilityState.TESTED,
                "public_market_data": CapabilityState.IMPLEMENTED,
                "market_discovery": CapabilityState.IMPLEMENTED,
                "rest_candles": CapabilityState.IMPLEMENTED,
                "public_trades": CapabilityState.IMPLEMENTED,
                "ticker_stream": CapabilityState.IMPLEMENTED,
                "private_account": CapabilityState.UNAVAILABLE,
                "order_execution": CapabilityState.UNAVAILABLE,
            },
            probe_supported=True,
            notes=(
                "Public market data only. No API key is used and no order path exists; "
                "execution stays UNAVAILABLE by design."
            ),
        )

    async def probe(self) -> AdapterHealth:
        return await self.health()

    async def health(self) -> AdapterHealth:
        checked_at = datetime.now(UTC)
        started = perf_counter()
        try:
            clock = await self._client.server_time()
            products = await self._client.products()
        except (CoinbaseAPIError, CoinbaseDataError) as error:
            return AdapterHealth(
                provider=self.provider,
                state=ConnectionState.DISCONNECTED,
                authenticated=False,
                permissions=(),
                data_freshness_seconds=None,
                last_error=str(error),
                rate_limit=RATE_LIMIT,
                retry_policy=RETRY_POLICY,
                checked_at=checked_at,
                detail={
                    "endpoint": self._client.base_url,
                    "latency_ms": round((perf_counter() - started) * 1000, 2),
                    "probe_version": PROBE_CONTRACT_VERSION,
                    "authenticated": False,
                },
            )
        online = [item for item in products if str(item.get("status")) == "online"]
        provider_epoch = normalise_timestamp(clock.get("epoch"))
        return AdapterHealth(
            provider=self.provider,
            state=ConnectionState.CONNECTED,
            authenticated=False,
            permissions=("public_market_data",),
            data_freshness_seconds=round(perf_counter() - started, 3),
            last_error=None,
            rate_limit=RATE_LIMIT,
            retry_policy=RETRY_POLICY,
            checked_at=checked_at,
            detail={
                "endpoint": self._client.base_url,
                "products": len(products),
                "online_products": len(online),
                "provider_time": clock.get("iso"),
                "clock_offset_seconds": round(provider_epoch - time.time(), 3),
                "latency_ms": round((perf_counter() - started) * 1000, 2),
                "probe_version": PROBE_CONTRACT_VERSION,
                "authenticated": False,
            },
        )
