"""Public market-data probes: is this venue answering, from here, right now?

A venue entry in a catalogue is not a connection. This module asks each venue's public
ticker endpoint and records what came back: the HTTP status, the price it printed, the
latency, and the time. Those are facts that can be re-measured, which is what makes them
different from a configured API key.

Only public, unauthenticated endpoints are used. Nothing here reads an account, places an
order, or needs a credential, so a ``VERIFIED_PUBLIC`` result means exactly one thing:
this deployment can reach this venue's public market data. It says nothing about whether
an account is connected or whether trading is allowed.

A venue that answers with a block is reported as blocked, not as down:

* ``RESTRICTED`` — 401/403/451; the provider refused this location or this keyless call.
  Binance answers 451 with ``Service unavailable from a restricted location``, and that
  message is kept, because it explains the block better than the code does;
* ``UNREACHABLE`` — no HTTP answer at all (DNS, timeout, reset);
* ``UNAVAILABLE`` — 5xx; the provider is there and failing.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

Status = Literal[
    "VERIFIED_PUBLIC",
    "RESTRICTED",
    "RATE_LIMITED",
    "SYMBOL_NOT_FOUND",
    "MALFORMED_RESPONSE",
    "UNAVAILABLE",
    "UNREACHABLE",
]

#: A fetcher returns ``(http_status, body_bytes)``. It is injected so the parsers can be
#: tested against recorded payloads without touching the network.
Fetcher = Callable[[str], tuple[int, bytes]]


class ProbeError(ValueError):
    """The probe could not be run as asked."""


def urllib_fetch(url: str) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"User-Agent": "mwasa-venue-probe/1"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310  # nosec B310
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, b""


@dataclass(frozen=True)
class VenueProbe:
    """One venue's public ticker endpoint and how to read a price out of it."""

    venue: str
    symbol: str
    url: str
    extract: Callable[[Any], float | None]


def _dig(payload: Any, *path: str | int) -> Any:
    current = payload
    for key in path:
        if isinstance(current, dict):
            current = current.get(key)
        elif isinstance(current, list) and isinstance(key, int) and len(current) > key:
            current = current[key]
        else:
            return None
    return current


def _price(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return price if price > 0 else None


def _extract_mexc(payload: Any) -> float | None:
    return _price(_dig(payload, "price"))


def _extract_okx(payload: Any) -> float | None:
    return _price(_dig(payload, "data", 0, "last"))


def _extract_kraken(payload: Any) -> float | None:
    result = _dig(payload, "result")
    if not isinstance(result, dict):
        return None
    for entry in result.values():
        price = _price(_dig(entry, "c", 0))
        if price is not None:
            return price
    return None


def _extract_bitget(payload: Any) -> float | None:
    return _price(_dig(payload, "data", 0, "lastPr"))


def _extract_kucoin(payload: Any) -> float | None:
    return _price(_dig(payload, "data", "price"))


def _extract_gateio(payload: Any) -> float | None:
    return _price(_dig(payload, 0, "last"))


def _extract_coinbase(payload: Any) -> float | None:
    return _price(_dig(payload, "price"))


def _extract_cryptocom(payload: Any) -> float | None:
    return _price(_dig(payload, "result", "data", 0, "a"))


def _extract_binance(payload: Any) -> float | None:
    return _price(_dig(payload, "price"))


def _extract_bybit(payload: Any) -> float | None:
    return _price(_dig(payload, "result", "list", 0, "lastPrice"))


def _extract_deribit(payload: Any) -> float | None:
    return _price(_dig(payload, "result", "last_price"))


def probes(symbol: str = "BTCUSDT") -> tuple[VenueProbe, ...]:
    """The public ticker endpoint of each venue, for one reference instrument."""
    return (
        VenueProbe(
            "binance",
            symbol,
            f"https://api.binance.com/api/v3/ticker/price?symbol={symbol}",
            _extract_binance,
        ),
        VenueProbe(
            "mexc", symbol, f"https://api.mexc.com/api/v3/ticker/price?symbol={symbol}", _extract_mexc
        ),
        VenueProbe(
            "bybit",
            symbol,
            f"https://api.bybit.com/v5/market/tickers?category=spot&symbol={symbol}",
            _extract_bybit,
        ),
        VenueProbe(
            "okx", "BTC-USDT", "https://www.okx.com/api/v5/market/ticker?instId=BTC-USDT", _extract_okx
        ),
        VenueProbe("kraken", "XBTUSD", "https://api.kraken.com/0/public/Ticker?pair=XBTUSD", _extract_kraken),
        VenueProbe(
            "bitget",
            symbol,
            f"https://api.bitget.com/api/v2/spot/market/tickers?symbol={symbol}",
            _extract_bitget,
        ),
        VenueProbe(
            "kucoin",
            "BTC-USDT",
            "https://api.kucoin.com/api/v1/market/orderbook/level1?symbol=BTC-USDT",
            _extract_kucoin,
        ),
        VenueProbe(
            "gateio",
            "BTC_USDT",
            "https://api.gateio.ws/api/v4/spot/tickers?currency_pair=BTC_USDT",
            _extract_gateio,
        ),
        VenueProbe(
            "coinbase",
            "BTC-USD",
            "https://api.exchange.coinbase.com/products/BTC-USD/ticker",
            _extract_coinbase,
        ),
        VenueProbe(
            "deribit",
            "BTC-PERPETUAL",
            "https://api.deribit.com/api/v2/public/ticker?instrument_name=BTC-PERPETUAL",
            _extract_deribit,
        ),
        VenueProbe(
            "cryptocom",
            "BTC_USDT",
            "https://api.crypto.com/exchange/v1/public/get-tickers?instrument_name=BTC_USDT",
            _extract_cryptocom,
        ),
    )


@dataclass(frozen=True)
class ProbeResult:
    venue: str
    symbol: str
    status: Status
    http_status: int
    last_price: float | None
    latency_ms: int
    checked_at: datetime
    detail: str

    @property
    def usable(self) -> bool:
        return self.status == "VERIFIED_PUBLIC"

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "symbol": self.symbol,
            "status": self.status,
            "http_status": self.http_status,
            "last_price": self.last_price,
            "latency_ms": self.latency_ms,
            "checked_at": self.checked_at.isoformat(),
            "detail": self.detail,
        }


def _provider_message(body: bytes) -> str:
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        return body[:120].decode("utf-8", "replace").strip()
    if isinstance(payload, dict):
        for key in ("msg", "message", "ret_msg", "detail"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value[:160]
    return ""


def classify(
    venue: str, http_status: int, body: bytes, extract: Callable[[Any], float | None]
) -> tuple[Status, float | None, str]:
    """Map one provider answer to a status, a price and a sentence."""
    if http_status == 0:
        return "UNREACHABLE", None, "no HTTP answer (DNS failure, timeout or reset)"
    if http_status in (401, 403, 451):
        message = _provider_message(body)
        return (
            "RESTRICTED",
            None,
            f"{message} ({http_status})" if message else f"provider refused the call with {http_status}",
        )
    if http_status == 429:
        return "RATE_LIMITED", None, "the provider asked this caller to slow down"
    if http_status in (400, 404):
        message = _provider_message(body)
        return "SYMBOL_NOT_FOUND", None, message or f"the provider does not know this symbol ({http_status})"
    if http_status >= 500:
        return "UNAVAILABLE", None, f"the provider answered {http_status}"
    if http_status != 200:
        return "UNAVAILABLE", None, f"unexpected status {http_status}"
    try:
        payload = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return "MALFORMED_RESPONSE", None, "the answer was not JSON"
    price = extract(payload)
    if price is None or price <= 0:
        return "MALFORMED_RESPONSE", None, "the answer carried no positive price"
    return "VERIFIED_PUBLIC", price, "public ticker answered with a price"


def probe(spec: VenueProbe, *, fetch: Fetcher = urllib_fetch) -> ProbeResult:
    started = time.perf_counter()
    http_status, body = fetch(spec.url)
    latency_ms = int((time.perf_counter() - started) * 1000)
    status, price, detail = classify(spec.venue, http_status, body, spec.extract)
    return ProbeResult(
        venue=spec.venue,
        symbol=spec.symbol,
        status=status,
        http_status=http_status,
        last_price=price,
        latency_ms=latency_ms,
        checked_at=datetime.now(UTC),
        detail=detail,
    )


def probe_all(*, symbol: str = "BTCUSDT", fetch: Fetcher = urllib_fetch) -> list[ProbeResult]:
    return [probe(spec, fetch=fetch) for spec in probes(symbol)]


def summary(results: list[ProbeResult]) -> dict[str, object]:
    verified = [result for result in results if result.usable]
    return {
        "probed": len(results),
        "verified_public": len(verified),
        "median_latency_ms": (
            sorted(result.latency_ms for result in verified)[len(verified) // 2] if verified else None
        ),
        "by_status": {
            status: sum(1 for result in results if result.status == status)
            for status in sorted({result.status for result in results})
        },
        "note": (
            "VERIFIED_PUBLIC means this deployment reached the venue's public ticker. It is "
            "not an account connection and not a trading permission."
        ),
    }
