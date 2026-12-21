"""Public market data across many venues, from one table of verified facts.

Every venue below was probed with a real request before it was written down, and the
row shape in ``VENUES`` was copied from that response rather than from documentation.
That matters because the venues disagree about almost everything: KuCoin returns
``[ts, open, close, high, low, volume]``, Gate.io returns
``[ts, quote_volume, close, high, low, open, base_volume, closed]``, Coinbase returns
``[ts, low, high, open, close, volume]``, and Poloniex puts the timestamp at index 9.
A parser that assumes Binance's order silently inverts two of the four prices on half
the venues, which is worse than no parser at all.

So the shape is data, the parser is shared, and every candle is validated before it is
returned: monotonic timestamps, positive prices, ``high`` above both open and close,
``low`` below both, non-negative volume. A row that fails is counted and dropped; a
response where most rows fail is refused outright.

A venue that this deployment cannot reach is recorded as such. Binance answers 451 and
Bybit answers 403 from here (regional restrictions), and those are reported as
``GEO_RESTRICTED`` with the status code, never as a connection.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from app.enums import CapabilityState, ConnectionState, MarketDivision
from app.health import AdapterHealth
from app.integrations.contracts import (
    PROBE_CONTRACT_VERSION,
    AdapterDescriptor,
    IntegrationAdapter,
)

USER_AGENT = "mwasa-ai-market-data/1.0"
DEFAULT_TIMEOUT = 20.0
MIN_ROWS_TO_JUDGE_SHAPE = 4
MAX_BODY = 8 * 1024 * 1024


class MarketDataError(RuntimeError):
    """A provider answered, but not with usable market data."""


class ProviderErrorClass(StrEnum):
    GEO_RESTRICTED = "geo_restricted"
    RATE_LIMITED = "rate_limited"
    NOT_FOUND = "not_found"
    PROVIDER_ERROR = "provider_error"
    MALFORMED = "malformed"
    TIMEOUT = "timeout"
    UNREACHABLE = "unreachable"


class ProviderError(MarketDataError):
    def __init__(
        self,
        message: str,
        *,
        venue: str,
        error_class: ProviderErrorClass,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.venue = venue
        self.error_class = error_class
        self.status = status
        self.retry_after = retry_after


@dataclass(frozen=True)
class Candle:
    timestamp: int
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class RejectedRow:
    index: int
    reason: str


@dataclass(frozen=True)
class CandleSeries:
    """What a venue returned, after validation, plus what was thrown away."""

    venue: str
    symbol: str
    interval: str
    candles: tuple[Candle, ...]
    rows_seen: int
    rejected: tuple[RejectedRow, ...]
    fetched_at: datetime

    @property
    def rejected_count(self) -> int:
        return len(self.rejected)

    @property
    def first_timestamp(self) -> int | None:
        return self.candles[0].timestamp if self.candles else None

    @property
    def last_timestamp(self) -> int | None:
        return self.candles[-1].timestamp if self.candles else None

    @property
    def age_seconds(self) -> float | None:
        if not self.candles:
            return None
        return max(0.0, self.fetched_at.timestamp() - self.candles[-1].timestamp)

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "symbol": self.symbol,
            "interval": self.interval,
            "candles": len(self.candles),
            "rows_seen": self.rows_seen,
            "rejected": [{"index": r.index, "reason": r.reason} for r in self.rejected[:10]],
            "rejected_count": self.rejected_count,
            "first_timestamp": self.first_timestamp,
            "last_timestamp": self.last_timestamp,
            "age_seconds": None if self.age_seconds is None else round(self.age_seconds, 1),
            "fetched_at": self.fetched_at.isoformat(),
        }


@dataclass(frozen=True)
class RowMap:
    """Where each field lives in one provider row: an index or a key, never both."""

    ts: int | str
    open: int | str
    high: int | str
    low: int | str
    close: int | str
    volume: int | str
    ts_unit: str = "ms"  # "ms" or "s"

    def __post_init__(self) -> None:
        if self.ts_unit not in {"ms", "s"}:
            raise MarketDataError(f"ts_unit must be ms or s, got {self.ts_unit!r}")

    def value(self, row: Any, field_name: str) -> Any:
        key = getattr(self, field_name)
        if isinstance(row, Mapping):
            if not isinstance(key, str):
                raise MarketDataError(f"{field_name} is an index but the row is an object")
            return row.get(key)
        if isinstance(key, str):
            raise MarketDataError(f"{field_name} is a key but the row is an array")
        if key >= len(row):
            raise MarketDataError(f"{field_name} index {key} beyond row of {len(row)}")
        return row[key]


@dataclass(frozen=True)
class VenueSpec:
    """One venue's public candle endpoint, described exactly as it answered."""

    venue_id: str
    display_name: str
    base_url: str
    path: str
    rows: RowMap
    payload: tuple[str, ...] = ()
    rows_key: str | None = None
    symbol_template: str = "{base}{quote}"
    symbol_overrides: Mapping[str, str] = field(default_factory=dict)
    intervals: Mapping[str, str] = field(default_factory=lambda: {"1h": "1h"})
    newest_first: bool = True
    max_limit: int = 500
    limit_param: str | None = "limit"
    symbol_case: str = "upper"
    extra_params: tuple[tuple[str, str], ...] = ()
    docs_url: str = ""
    rate_limit: str = ""
    reachable: bool = True
    blocked_status: int | None = None
    notes: str = ""

    def format_symbol(self, base: str, quote: str) -> str:
        base_key = base.upper()
        mapped_base = self.symbol_overrides.get(base_key, base_key)
        mapped_quote = self.symbol_overrides.get(quote.upper(), quote.upper())
        symbol = self.symbol_template.format(base=mapped_base, quote=mapped_quote)
        if self.symbol_case == "lower":
            return symbol.lower()
        if self.symbol_case == "upper":
            return symbol.upper()
        raise MarketDataError(f"{self.venue_id}: unknown symbol_case {self.symbol_case!r}")

    def format_interval(self, interval: str) -> str:
        try:
            return self.intervals[interval]
        except KeyError:
            supported = ", ".join(sorted(self.intervals))
            raise MarketDataError(
                f"{self.venue_id} does not publish {interval!r}; supported: {supported}"
            ) from None

    def build_url(self, base: str, quote: str, interval: str, limit: int) -> str:
        if limit <= 0:
            raise MarketDataError("limit must be positive")
        capped = min(limit, self.max_limit)
        mapping = {
            "symbol": self.format_symbol(base, quote),
            "interval": self.format_interval(interval),
            "limit": str(capped),
        }
        path = self.path.format(**mapping)
        params = [(name, value.format(**mapping)) for name, value in self.extra_params]
        if self.limit_param is not None:
            params.append((self.limit_param, str(capped)))
        query = urllib.parse.urlencode(params)
        return f"{self.base_url.rstrip('/')}{path}?{query}" if query else f"{self.base_url.rstrip('/')}{path}"


def _to_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or value is None:
        raise MarketDataError(f"{field_name} is not numeric: {value!r}")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise MarketDataError(f"{field_name} is not numeric: {value!r}") from None
    if number != number or number in (float("inf"), float("-inf")):
        raise MarketDataError(f"{field_name} is not finite: {value!r}")
    return number


def _normalise_timestamp(value: Any, unit: str) -> int:
    number = _to_float(value, "timestamp")
    seconds = number / 1000.0 if unit == "ms" else number
    if seconds <= 0:
        raise MarketDataError(f"timestamp is not positive: {value!r}")
    return int(seconds)


def _payload_rows(spec: VenueSpec, payload: Any) -> list[Any]:
    node = payload
    for key in spec.payload:
        if not isinstance(node, Mapping) or key not in node:
            raise ProviderError(
                f"{spec.venue_id}: response has no {'.'.join(spec.payload)!r}",
                venue=spec.venue_id,
                error_class=ProviderErrorClass.MALFORMED,
            )
        node = node[key]
    if spec.rows_key == "__first_list__":
        if not isinstance(node, Mapping):
            raise ProviderError(
                f"{spec.venue_id}: expected an object holding the rows",
                venue=spec.venue_id,
                error_class=ProviderErrorClass.MALFORMED,
            )
        found = next((value for value in node.values() if isinstance(value, list)), None)
        if found is None:
            raise ProviderError(
                f"{spec.venue_id}: no list of rows in the response",
                venue=spec.venue_id,
                error_class=ProviderErrorClass.MALFORMED,
            )
        node = found
    elif spec.rows_key is not None:
        if not isinstance(node, Mapping) or spec.rows_key not in node:
            raise ProviderError(
                f"{spec.venue_id}: response has no {spec.rows_key!r}",
                venue=spec.venue_id,
                error_class=ProviderErrorClass.MALFORMED,
            )
        node = node[spec.rows_key]
    if not isinstance(node, list):
        raise ProviderError(
            f"{spec.venue_id}: expected a list of rows, got {type(node).__name__}",
            venue=spec.venue_id,
            error_class=ProviderErrorClass.MALFORMED,
        )
    return node


def parse_candles(
    spec: VenueSpec, payload: Any, *, base: str, quote: str, interval: str, now: datetime | None = None
) -> CandleSeries:
    """Validate every row; drop the bad ones and say how many were dropped."""
    rows = _payload_rows(spec, payload)
    accepted: dict[int, Candle] = {}
    rejected: list[RejectedRow] = []
    for index, row in enumerate(rows):
        try:
            candle = Candle(
                timestamp=_normalise_timestamp(spec.rows.value(row, "ts"), spec.rows.ts_unit),
                open=_to_float(spec.rows.value(row, "open"), "open"),
                high=_to_float(spec.rows.value(row, "high"), "high"),
                low=_to_float(spec.rows.value(row, "low"), "low"),
                close=_to_float(spec.rows.value(row, "close"), "close"),
                volume=_to_float(spec.rows.value(row, "volume"), "volume"),
            )
        except MarketDataError as error:
            rejected.append(RejectedRow(index=index, reason=str(error)))
            continue
        if candle.open <= 0 or candle.high <= 0 or candle.low <= 0 or candle.close <= 0:
            rejected.append(RejectedRow(index=index, reason="non-positive price"))
            continue
        if candle.volume < 0:
            rejected.append(RejectedRow(index=index, reason="negative volume"))
            continue
        if candle.high < max(candle.open, candle.close) or candle.low > min(candle.open, candle.close):
            rejected.append(RejectedRow(index=index, reason="high/low do not bracket open/close"))
            continue
        accepted[candle.timestamp] = candle
    # A short payload can legitimately contain a bad row; a long one where most rows
    # fail means the shape is not what this parser expects, and returning three
    # candles out of two hundred would hide that.
    if len(rows) >= MIN_ROWS_TO_JUDGE_SHAPE and len(rejected) * 2 > len(rows):
        raise MarketDataError(
            f"{spec.venue_id}: {len(rejected)} of {len(rows)} rows failed validation; "
            "the response shape is probably not what this parser expects"
        )
    ordered = tuple(accepted[ts] for ts in sorted(accepted))
    return CandleSeries(
        venue=spec.venue_id,
        symbol=f"{base.upper()}/{quote.upper()}",
        interval=interval,
        candles=ordered,
        rows_seen=len(rows),
        rejected=tuple(rejected),
        fetched_at=now or datetime.now(UTC),
    )


@dataclass(frozen=True)
class FetchEvidence:
    venue: str
    url: str
    status: int | None
    latency_ms: float
    rows: int
    error_class: str | None
    detail: str

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "url": self.url,
            "status": self.status,
            "latency_ms": round(self.latency_ms, 1),
            "rows": self.rows,
            "error_class": self.error_class,
            "detail": self.detail,
        }


def _classify(status: int, body: str) -> ProviderErrorClass:
    if status in {451, 403}:
        return ProviderErrorClass.GEO_RESTRICTED
    if status == 429:
        return ProviderErrorClass.RATE_LIMITED
    if status == 404:
        return ProviderErrorClass.NOT_FOUND
    if status >= 500:
        return ProviderErrorClass.PROVIDER_ERROR
    if status >= 400:
        return ProviderErrorClass.PROVIDER_ERROR
    return ProviderErrorClass.MALFORMED if body else ProviderErrorClass.PROVIDER_ERROR


class PublicMarketClient:
    """Fetch candles from any registered venue, with the failure named exactly."""

    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        attempts: int = 2,
        backoff_seconds: float = 0.5,
    ) -> None:
        if attempts < 1:
            raise MarketDataError("attempts must be at least 1")
        self._timeout = timeout
        self._attempts = attempts
        self._backoff = backoff_seconds
        self.evidence: list[FetchEvidence] = []

    def _get(self, url: str, venue: str) -> tuple[int, str]:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            # noqa: S310 / nosec B310 - the url is built from a registered VenueSpec
            with urllib.request.urlopen(request, timeout=self._timeout) as response:  # nosec B310
                body = response.read(MAX_BODY).decode("utf-8", "replace")
                return response.status, body
        except urllib.error.HTTPError as error:
            retry_after = error.headers.get("Retry-After") if error.headers else None
            body = ""
            with contextlib.suppress(Exception):
                body = error.read(512).decode("utf-8", "replace")
            raise ProviderError(
                f"{venue}: HTTP {error.code}: {body[:200]}",
                venue=venue,
                error_class=_classify(error.code, body),
                status=error.code,
                retry_after=float(retry_after) if retry_after else None,
            ) from None
        except TimeoutError:
            raise ProviderError(
                f"{venue}: no answer within {self._timeout}s",
                venue=venue,
                error_class=ProviderErrorClass.TIMEOUT,
            ) from None
        except urllib.error.URLError as error:
            raise ProviderError(
                f"{venue}: {error.reason}",
                venue=venue,
                error_class=ProviderErrorClass.UNREACHABLE,
            ) from None

    def fetch_candles(
        self,
        spec: VenueSpec,
        *,
        base: str,
        quote: str,
        interval: str = "1h",
        limit: int = 200,
        now: datetime | None = None,
    ) -> CandleSeries:
        url = spec.build_url(base, quote, interval, limit)
        started = time.perf_counter()
        last_error: ProviderError | None = None
        for attempt in range(self._attempts):
            try:
                status, body = self._get(url, spec.venue_id)
                payload = json.loads(body)
                series = parse_candles(spec, payload, base=base, quote=quote, interval=interval, now=now)
                self.evidence.append(
                    FetchEvidence(
                        venue=spec.venue_id,
                        url=url,
                        status=status,
                        latency_ms=(time.perf_counter() - started) * 1000,
                        rows=len(series.candles),
                        error_class=None,
                        detail=f"{series.rejected_count} row(s) rejected",
                    )
                )
                return series
            except ProviderError as error:
                last_error = error
                self.evidence.append(
                    FetchEvidence(
                        venue=spec.venue_id,
                        url=url,
                        status=error.status,
                        latency_ms=(time.perf_counter() - started) * 1000,
                        rows=0,
                        error_class=error.error_class.value,
                        detail=str(error)[:200],
                    )
                )
                retryable = error.error_class in {
                    ProviderErrorClass.RATE_LIMITED,
                    ProviderErrorClass.PROVIDER_ERROR,
                    ProviderErrorClass.TIMEOUT,
                    ProviderErrorClass.UNREACHABLE,
                }
                if not retryable or attempt + 1 >= self._attempts:
                    raise
                time.sleep(error.retry_after or self._backoff * (attempt + 1))
            except json.JSONDecodeError as error:
                raise ProviderError(
                    f"{spec.venue_id}: body is not JSON: {error}",
                    venue=spec.venue_id,
                    error_class=ProviderErrorClass.MALFORMED,
                ) from None
        raise last_error or ProviderError(
            f"{spec.venue_id}: fetch failed",
            venue=spec.venue_id,
            error_class=ProviderErrorClass.PROVIDER_ERROR,
        )


def _kraken_rows() -> RowMap:
    return RowMap(ts=0, open=1, high=2, low=3, close=4, volume=6, ts_unit="s")


VENUES: dict[str, VenueSpec] = {
    "okx": VenueSpec(
        venue_id="okx",
        display_name="OKX",
        base_url="https://www.okx.com",
        path="/api/v5/market/candles",
        rows=RowMap(ts=0, open=1, high=2, low=3, close=4, volume=5),
        payload=("data",),
        symbol_template="{base}-{quote}",
        intervals={"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1H", "4h": "4H", "1d": "1D"},
        max_limit=300,
        extra_params=(("instId", "{symbol}"), ("bar", "{interval}")),
        limit_param="limit",
        docs_url="https://www.okx.com/docs-v5/en/",
        rate_limit="20 requests / 2 s per IP on the market data endpoints",
        notes="Rows are newest-first: [ts, open, high, low, close, volume, ...].",
    ),
    "kraken": VenueSpec(
        venue_id="kraken",
        display_name="Kraken",
        base_url="https://api.kraken.com",
        path="/0/public/OHLC",
        rows=_kraken_rows(),
        payload=("result",),
        rows_key="__first_list__",
        symbol_overrides={"BTC": "XBT"},
        intervals={"1m": "1", "5m": "5", "15m": "15", "1h": "60", "4h": "240", "1d": "1440"},
        max_limit=720,
        limit_param=None,
        extra_params=(("pair", "{symbol}"), ("interval", "{interval}")),
        docs_url="https://docs.kraken.com/api/docs/rest-api/get-ohlc-data",
        rate_limit="OHLC is tiered by call count; 1 call / 2 s is safe",
        notes="The rows live under result.<PAIR>; the timestamp is seconds.",
    ),
    "kucoin": VenueSpec(
        venue_id="kucoin",
        display_name="KuCoin",
        base_url="https://api.kucoin.com",
        path="/api/v1/market/candles",
        rows=RowMap(ts=0, open=1, high=3, low=4, close=2, volume=5, ts_unit="s"),
        payload=("data",),
        symbol_template="{base}-{quote}",
        intervals={"1m": "1min", "5m": "5min", "15m": "15min", "1h": "1hour", "4h": "4hour", "1d": "1day"},
        max_limit=1500,
        limit_param=None,
        extra_params=(("type", "{interval}"), ("symbol", "{symbol}")),
        docs_url="https://www.kucoin.com/docs/rest/spot-trading/market-data/get-klines",
        rate_limit="Public endpoints: 30 requests / 3 s per IP",
        notes="Order is [ts, open, close, high, low, volume] - close comes before high.",
    ),
    "bitget": VenueSpec(
        venue_id="bitget",
        display_name="Bitget",
        base_url="https://api.bitget.com",
        path="/api/v2/spot/market/candles",
        rows=RowMap(ts=0, open=1, high=2, low=3, close=4, volume=5),
        payload=("data",),
        intervals={"1m": "1min", "5m": "5min", "15m": "15min", "1h": "1h", "4h": "4h", "1d": "1day"},
        max_limit=1000,
        extra_params=(("symbol", "{symbol}"), ("granularity", "{interval}")),
        docs_url="https://www.bitget.com/api-doc/spot/market/Get-Candle-Data",
        rate_limit="20 requests / s per IP",
        notes="Rows are newest-first: [ts, open, high, low, close, baseVolume, quoteVolume, ...].",
    ),
    "gateio": VenueSpec(
        venue_id="gateio",
        display_name="Gate.io",
        base_url="https://api.gateio.ws",
        path="/api/v4/spot/candlesticks",
        rows=RowMap(ts=0, open=5, high=3, low=4, close=2, volume=6, ts_unit="s"),
        symbol_template="{base}_{quote}",
        intervals={"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"},
        max_limit=1000,
        extra_params=(("currency_pair", "{symbol}"), ("interval", "{interval}")),
        docs_url="https://www.gate.io/docs/developers/apiv4/",
        rate_limit="200 requests / 10 s per IP on public endpoints",
        notes="Order is [ts, quoteVolume, close, high, low, open, baseVolume, closed].",
    ),
    "mexc": VenueSpec(
        venue_id="mexc",
        display_name="MEXC",
        base_url="https://api.mexc.com",
        path="/api/v3/klines",
        rows=RowMap(ts=0, open=1, high=2, low=3, close=4, volume=5),
        intervals={"1m": "1m", "5m": "5m", "15m": "15m", "1h": "60m", "4h": "4h", "1d": "1d"},
        max_limit=1000,
        extra_params=(("symbol", "{symbol}"), ("interval", "{interval}")),
        docs_url="https://mexcdevelop.github.io/apidocs/spot_v3_en/",
        rate_limit="Binance-compatible weights; 1200 weight / minute per IP",
        notes="Binance-shaped rows: [ts, open, high, low, close, volume, closeTime, quoteVolume].",
    ),
    "htx": VenueSpec(
        venue_id="htx",
        display_name="HTX (Huobi)",
        base_url="https://api.huobi.pro",
        path="/market/history/kline",
        rows=RowMap(
            ts="id", open="open", high="high", low="low", close="close", volume="amount", ts_unit="s"
        ),
        payload=("data",),
        symbol_case="lower",
        intervals={"1m": "1min", "5m": "5min", "15m": "15min", "1h": "60min", "4h": "4hour", "1d": "1day"},
        max_limit=2000,
        limit_param="size",
        extra_params=(("symbol", "{symbol}"), ("period", "{interval}")),
        docs_url="https://huobiapi.github.io/docs/spot/v1/en/",
        rate_limit="100 requests / 10 s per IP on market data",
        notes="Rows are objects keyed by name; 'amount' is base volume.",
    ),
    "coinbase": VenueSpec(
        venue_id="coinbase",
        display_name="Coinbase Exchange",
        base_url="https://api.exchange.coinbase.com",
        path="/products/{symbol}/candles",
        rows=RowMap(ts=0, open=3, high=2, low=1, close=4, volume=5, ts_unit="s"),
        symbol_template="{base}-{quote}",
        intervals={"1m": "60", "5m": "300", "15m": "900", "1h": "3600", "6h": "21600", "1d": "86400"},
        max_limit=300,
        limit_param=None,
        docs_url="https://docs.cdp.coinbase.com/exchange/reference/exchangerestapi_getproductcandles",
        rate_limit="10 requests / s per IP",
        notes="Order is [ts, low, high, open, close, volume]; the limit parameter is the granularity.",
    ),
    "cryptocom": VenueSpec(
        venue_id="cryptocom",
        display_name="Crypto.com Exchange",
        base_url="https://api.crypto.com",
        path="/exchange/v1/public/get-candlestick",
        rows=RowMap(ts="t", open="o", high="h", low="l", close="c", volume="v"),
        payload=("result",),
        rows_key="data",
        symbol_template="{base}_{quote}",
        intervals={"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1D"},
        max_limit=300,
        limit_param="count",
        extra_params=(("instrument_name", "{symbol}"), ("timeframe", "{interval}")),
        docs_url="https://exchange-docs.crypto.com/exchange/v1/rest-ws/index.html",
        rate_limit="100 requests / s per IP",
        notes="result.data rows are objects: {o, h, l, c, v, t}.",
    ),
    "bitfinex": VenueSpec(
        venue_id="bitfinex",
        display_name="Bitfinex",
        base_url="https://api-pub.bitfinex.com",
        path="/v2/candles/trade:{interval}:t{symbol}/hist",
        rows=RowMap(ts=0, open=1, high=3, low=4, close=2, volume=5),
        intervals={"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1D"},
        max_limit=10000,
        extra_params=(),
        docs_url="https://docs.bitfinex.com/reference/rest-public-candles",
        rate_limit="30 requests / minute per IP on the public candle endpoint",
        notes="Order is [ts, open, close, high, low, volume].",
    ),
    "binance_vision": VenueSpec(
        venue_id="binance_vision",
        display_name="Binance (public data mirror)",
        base_url="https://data-api.binance.vision",
        path="/api/v3/klines",
        rows=RowMap(ts=0, open=1, high=2, low=3, close=4, volume=5),
        intervals={"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"},
        max_limit=1000,
        extra_params=(("symbol", "{symbol}"), ("interval", "{interval}")),
        docs_url="https://developers.binance.com/docs/binance-spot-api-docs",
        rate_limit="1200 request weight / minute per IP",
        notes=(
            "api.binance.com answers 451 from this deployment (regional restriction); the "
            "official public data mirror answers normally, so data can be read while the "
            "trading host stays outside the restricted region."
        ),
    ),
    "binance_us": VenueSpec(
        venue_id="binance_us",
        display_name="Binance.US",
        base_url="https://api.binance.us",
        path="/api/v3/klines",
        rows=RowMap(ts=0, open=1, high=2, low=3, close=4, volume=5),
        intervals={"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"},
        max_limit=1000,
        extra_params=(("symbol", "{symbol}"), ("interval", "{interval}")),
        docs_url="https://github.com/binance-us/binance-official-api-docs",
        rate_limit="1200 request weight / minute per IP",
        notes="A separate venue with its own account model and its own market list.",
    ),
    "bitstamp": VenueSpec(
        venue_id="bitstamp",
        display_name="Bitstamp",
        base_url="https://www.bitstamp.net",
        path="/api/v2/ohlc/{symbol}/",
        rows=RowMap(
            ts="timestamp", open="open", high="high", low="low", close="close", volume="volume", ts_unit="s"
        ),
        payload=("data",),
        rows_key="ohlc",
        intervals={"1m": "60", "5m": "300", "15m": "900", "1h": "3600", "4h": "14400", "1d": "86400"},
        max_limit=1000,
        limit_param="limit",
        symbol_case="lower",
        extra_params=(("step", "{interval}"),),
        docs_url="https://www.bitstamp.net/api/",
        rate_limit="8000 requests / 10 minutes per IP",
        notes="data.ohlc rows are objects with string prices.",
    ),
    "gemini": VenueSpec(
        venue_id="gemini",
        display_name="Gemini",
        base_url="https://api.gemini.com",
        path="/v2/candles/{symbol}/{interval}",
        rows=RowMap(ts=0, open=1, high=2, low=3, close=4, volume=5),
        intervals={"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1hr", "6h": "6hr", "1d": "1day"},
        max_limit=500,
        limit_param=None,
        symbol_case="lower",
        extra_params=(),
        docs_url="https://docs.gemini.com/rest/candles",
        rate_limit="Public endpoints: 600 requests / minute per IP",
        notes="Returns up to 500 candles regardless of the limit parameter.",
    ),
    "bitvavo": VenueSpec(
        venue_id="bitvavo",
        display_name="Bitvavo",
        base_url="https://api.bitvavo.com",
        path="/v2/{symbol}/candles",
        rows=RowMap(ts=0, open=1, high=2, low=3, close=4, volume=5),
        symbol_template="{base}-{quote}",
        intervals={"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"},
        max_limit=1440,
        extra_params=(("interval", "{interval}"),),
        docs_url="https://docs.bitvavo.com/docs/rest-api/candles",
        rate_limit="1000 requests / minute per IP",
        notes="Quotes are EUR by default; a USDT market also exists.",
    ),
    "poloniex": VenueSpec(
        venue_id="poloniex",
        display_name="Poloniex",
        base_url="https://api.poloniex.com",
        path="/markets/{symbol}/candles",
        rows=RowMap(ts=9, open=2, high=1, low=0, close=3, volume=5),
        symbol_template="{base}_{quote}",
        intervals={
            "1m": "MINUTE_1",
            "5m": "MINUTE_5",
            "15m": "MINUTE_15",
            "1h": "HOUR_1",
            "4h": "HOUR_4",
            "1d": "DAY_1",
        },
        max_limit=500,
        extra_params=(("interval", "{interval}"),),
        docs_url="https://api-docs.poloniex.com/spot/api/public/market-data",
        rate_limit="200 requests / 2 s per IP",
        notes="Order is [low, high, open, close, volume, quoteVolume, ..., ts at index 9].",
    ),
    "lbank": VenueSpec(
        venue_id="lbank",
        display_name="LBank",
        base_url="https://api.lbkex.com",
        path="/v2/kline.do",
        rows=RowMap(ts=0, open=1, high=3, low=4, close=2, volume=5),
        payload=("result",),
        symbol_template="{base}_{quote}",
        intervals={
            "1m": "minute1",
            "5m": "minute5",
            "15m": "minute15",
            "1h": "hour1",
            "4h": "hour4",
            "1d": "day1",
        },
        max_limit=2000,
        limit_param="size",
        symbol_case="lower",
        extra_params=(("symbol", "{symbol}"), ("type", "{interval}")),
        docs_url="https://www.lbank.com/en-US/docs/index.html",
        rate_limit="Not published; 1 request / s is used here",
        reachable=False,
        blocked_status=None,
        notes=(
            "kline.do answers 10003 'Illegal parameter' for every documented type while "
            "ticker.do and depth.do succeed: the venue is up, its candle endpoint is not "
            "usable as documented. Order, when it answers, is [ts, open, close, high, low, volume]."
        ),
    ),
    "bingx": VenueSpec(
        venue_id="bingx",
        display_name="BingX",
        base_url="https://open-api.bingx.com",
        path="/openApi/spot/v1/market/kline",
        rows=RowMap(ts=0, open=1, high=2, low=3, close=4, volume=5),
        payload=("data",),
        symbol_template="{base}-{quote}",
        intervals={"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"},
        max_limit=1000,
        extra_params=(("symbol", "{symbol}"), ("interval", "{interval}")),
        docs_url="https://bingx-api.github.io/docs/",
        rate_limit="Spot market data: 100 requests / 10 s per IP",
        notes="Binance-shaped rows under data.",
    ),
    # Recorded as unreachable from this deployment, with the status that proved it.
    "binance": VenueSpec(
        venue_id="binance",
        display_name="Binance",
        base_url="https://api.binance.com",
        path="/api/v3/klines",
        rows=RowMap(ts=0, open=1, high=2, low=3, close=4, volume=5),
        intervals={"1h": "1h"},
        extra_params=(("symbol", "{symbol}"), ("interval", "{interval}")),
        reachable=False,
        blocked_status=451,
        docs_url="https://developers.binance.com/docs/binance-spot-api-docs",
        rate_limit="1200 request weight / minute per IP",
        notes=(
            "HTTP 451 'Service unavailable from a restricted location' from this host. "
            "The data mirror (binance_vision) works; the trading API requires a host in a "
            "supported jurisdiction and an account there."
        ),
    ),
    "bybit": VenueSpec(
        venue_id="bybit",
        display_name="Bybit",
        base_url="https://api.bybit.com",
        path="/v5/market/kline",
        rows=RowMap(ts=0, open=1, high=2, low=3, close=4, volume=5),
        payload=("result",),
        rows_key="list",
        intervals={"1h": "60"},
        extra_params=(("category", "spot"), ("symbol", "{symbol}"), ("interval", "{interval}")),
        reachable=False,
        blocked_status=403,
        docs_url="https://bybit-exchange.github.io/docs/v5/intro",
        rate_limit="600 requests / 5 s per IP",
        notes=(
            "HTTP 403 from CloudFront: 'blocked access from your country'. The adapter is "
            "written and its parser is tested against a captured row; the venue itself is "
            "not reachable from this deployment."
        ),
    ),
}


def venue(venue_id: str) -> VenueSpec:
    try:
        return VENUES[venue_id]
    except KeyError:
        raise MarketDataError(f"unknown venue {venue_id!r}") from None


def reachable_venues() -> tuple[VenueSpec, ...]:
    return tuple(spec for spec in VENUES.values() if spec.reachable)


def venue_matrix() -> list[dict[str, object]]:
    """What each venue can be asked for, and whether it answered from here."""
    return [
        {
            "venue": spec.venue_id,
            "display_name": spec.display_name,
            "reachable": spec.reachable,
            "blocked_status": spec.blocked_status,
            "intervals": sorted(spec.intervals),
            "max_limit": spec.max_limit,
            "docs_url": spec.docs_url,
            "rate_limit": spec.rate_limit,
            "notes": spec.notes,
        }
        for spec in sorted(VENUES.values(), key=lambda item: item.venue_id)
    ]


class PublicMarketAdapter(IntegrationAdapter):
    """Registry-facing adapter for one venue. Data only; no order path."""

    kind = "market_data"

    def __init__(self, spec: VenueSpec, client: PublicMarketClient | None = None) -> None:
        self.spec = spec
        self.provider = spec.venue_id
        self._client = client or PublicMarketClient()

    def descriptor(self) -> AdapterDescriptor:
        state = CapabilityState.TESTED if self.spec.reachable else CapabilityState.UNVERIFIED
        return AdapterDescriptor(
            provider=self.provider,
            display_name=self.spec.display_name,
            kind=self.kind,
            divisions=(MarketDivision.CRYPTO,),
            docs_url=self.spec.docs_url,
            credential_requirements=(),
            capabilities={
                "connection": state,
                "public_market_data": CapabilityState.IMPLEMENTED,
                "rest_candles": CapabilityState.IMPLEMENTED,
                "market_discovery": CapabilityState.UNAVAILABLE,
                "private_account": CapabilityState.UNAVAILABLE,
                "order_execution": CapabilityState.UNAVAILABLE,
            },
            probe_supported=True,
            reachable=self.spec.reachable,
            notes=(
                f"{self.spec.notes} Public data only: no order path, no credential and "
                "no account access exist in this adapter."
            ).strip(),
        )

    async def health(self) -> AdapterHealth:
        return await asyncio.to_thread(self._health)

    def _health(self) -> AdapterHealth:
        checked_at = datetime.now(UTC)
        started = time.perf_counter()
        if not self.spec.reachable:
            return AdapterHealth(
                provider=self.provider,
                state=ConnectionState.UNAVAILABLE,
                authenticated=False,
                permissions=(),
                data_freshness_seconds=None,
                last_error=f"HTTP {self.spec.blocked_status} from this deployment",
                rate_limit=self.spec.rate_limit,
                retry_policy="no retry: the block is regional, not transient",
                checked_at=checked_at,
                detail={
                    "endpoint": self.spec.base_url,
                    "probe_version": PROBE_CONTRACT_VERSION,
                    "blocked_status": self.spec.blocked_status,
                },
            )
        try:
            series = self._client.fetch_candles(self.spec, base="BTC", quote="USDT", interval="1h", limit=2)
        except ProviderError as error:
            return AdapterHealth(
                provider=self.provider,
                state=ConnectionState.DISCONNECTED,
                authenticated=False,
                permissions=(),
                data_freshness_seconds=None,
                last_error=str(error)[:300],
                rate_limit=self.spec.rate_limit,
                retry_policy="2 attempts with linear backoff",
                checked_at=checked_at,
                detail={
                    "endpoint": self.spec.base_url,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                    "probe_version": PROBE_CONTRACT_VERSION,
                    "error_class": error.error_class.value,
                    "status": error.status,
                },
            )
        return AdapterHealth(
            provider=self.provider,
            state=ConnectionState.CONNECTED,
            authenticated=False,
            permissions=("public_market_data",),
            data_freshness_seconds=round(series.age_seconds or 0.0, 1),
            last_error=None,
            rate_limit=self.spec.rate_limit,
            retry_policy="2 attempts with linear backoff",
            checked_at=checked_at,
            detail={
                "endpoint": self.spec.base_url,
                "candles": len(series.candles),
                "rejected_rows": series.rejected_count,
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                "probe_version": PROBE_CONTRACT_VERSION,
                "authenticated": False,
            },
        )
