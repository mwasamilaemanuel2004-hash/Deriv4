"""Binance public market data.

Read-only on purpose: prices, symbol list and 24h stats need no credentials, so this adapter can be
verified against the live host. Signed order routing is not implemented — see AGENTS.md before adding it.
"""

import asyncio
import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from typing import Any

from app.config import settings


class VenueUnavailable(RuntimeError):
    """The venue answered with an error or could not be reached."""


class SymbolNotFound(VenueUnavailable):
    """The venue does not list that symbol (Binance answers 400 for unknown pairs)."""


def _get_json(url: str, timeout: float) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "deriv4-market-data"})
    try:
        with urllib.request.urlopen(
            request, timeout=timeout, context=ssl.create_default_context()
        ) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            raise SymbolNotFound(f"Binance does not list this symbol ({url})") from exc
        raise VenueUnavailable(f"Binance returned HTTP {exc.code} for {url}") from exc
    except (urllib.error.URLError, socket.timeout, ssl.SSLError, OSError) as exc:
        raise VenueUnavailable(f"Binance unreachable: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise VenueUnavailable("Binance returned a body that is not JSON") from exc


def _get_json_with_retry(url: str, timeout: float) -> Any:
    try:
        return _get_json(url, timeout)
    except (SymbolNotFound, VenueUnavailable) as exc:
        if "timed out" not in str(exc):
            raise
        time.sleep(0.5)
        return _get_json(url, timeout)


def _base_url() -> str:
    return settings.binance_data_url.rstrip("/")


async def ticker_24h(symbol: str, timeout: float = 8.0) -> dict[str, Any]:
    payload = await asyncio.to_thread(
        _get_json_with_retry, f"{_base_url()}/api/v3/ticker/24hr?symbol={symbol.upper()}", timeout
    )
    if not isinstance(payload, dict) or "lastPrice" not in payload:
        raise VenueUnavailable(f"Binance did not return a ticker for {symbol.upper()}")
    return {
        "venue": "binance",
        "symbol": payload.get("symbol", symbol.upper()),
        "last_price": payload["lastPrice"],
        "price_change_percent": payload.get("priceChangePercent"),
        "high_price": payload.get("highPrice"),
        "low_price": payload.get("lowPrice"),
        "quote_volume": payload.get("quoteVolume"),
    }


async def exchange_symbols(timeout: float = 10.0) -> list[str]:
    payload = await asyncio.to_thread(
        _get_json_with_retry, f"{_base_url()}/api/v3/exchangeInfo", timeout
    )
    symbols = payload.get("symbols") if isinstance(payload, dict) else None
    if not isinstance(symbols, list):
        raise VenueUnavailable("Binance exchangeInfo did not contain a symbol list")
    return sorted(
        entry["symbol"]
        for entry in symbols
        if isinstance(entry, dict) and entry.get("status") == "TRADING" and "symbol" in entry
    )
