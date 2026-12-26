"""Concrete stream adapters: four public crypto venues, Deriv ticks, and honest refusals.

Each adapter is a pure parser for the documented public message shape. It declares its own
endpoint, whether credentials are needed, and which permissions that grants. Nothing here
opens a socket: the supervisor does that, and the live check is a separate, read-only script.

Providers without a public streaming API, or that need an SDK or credentials this deployment
does not hold, are declared UNAVAILABLE with the exact reason. They are not silently omitted,
because an omitted provider looks like one nobody needed.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

from app.marketdata.streams.base import (
    AuthStatus,
    PermissionStatus,
    StreamError,
    Tick,
)

ZERO = Decimal("0")


def _payload(message: str | dict[str, object]) -> dict[str, object]:
    if isinstance(message, dict):
        return message
    try:
        parsed = json.loads(message)
    except json.JSONDecodeError as error:
        raise StreamError(f"not JSON: {error.msg}") from error
    if not isinstance(parsed, dict):
        raise StreamError("a stream message must be a JSON object")
    return parsed


def _ms(value: object) -> datetime:
    try:
        return datetime.fromtimestamp(int(str(value)) / 1000, tz=UTC)
    except (TypeError, ValueError) as error:
        raise StreamError(f"bad timestamp {value!r}") from error


class JsonGetter(Protocol):
    """Read-only HTTP GET. Discovery uses it so no adapter owns a socket."""

    def get(self, url: str) -> tuple[int, str]: ...


_QUOTES = ("USDT", "USDC", "USD", "EUR", "GBP", "JPY", "BTC", "ETH")


def normalise(provider: str, symbol: str) -> str:
    """Turn BTC/USDT, btcusdt or BTC-USDT into the venue's own spelling.

    A symbol this function cannot map is refused, because a subscription to an unknown
    market silently yields nothing and looks exactly like a quiet market.
    """
    raw = symbol.strip().upper()
    if provider == "deriv" and raw.startswith(("R_", "1HZ", "FRX", "OTC_")):
        return symbol.strip()
    separator = "/" if "/" in raw else ("-" if "-" in raw else None)
    base, quote = raw.split(separator, 1) if separator else (None, None)
    if base is None:
        base, quote = raw, ""
        for candidate in _QUOTES:
            if raw.endswith(candidate) and len(raw) > len(candidate):
                base, quote = raw[: -len(candidate)], candidate
                break
    if not base or not quote:
        raise StreamError(f"cannot derive a base/quote pair from {symbol!r}")
    if provider in ("okx", "coinbase"):
        return f"{base}-{quote}"
    if provider == "deriv":
        return base if base.startswith(("R_", "1HZ", "frx")) else raw
    return f"{base}{quote}"


def discover(provider: str, getter: JsonGetter) -> tuple[str, ...]:
    """Read the venue's own instrument list. Never a hard-coded coin list."""
    urls = {
        "binance": "https://api.binance.com/api/v3/exchangeInfo",
        "okx": "https://www.okx.com/api/v5/public/instruments?instType=SPOT",
        "bybit": "https://api.bybit.com/v5/market/instruments-info?category=spot",
        "coinbase": "https://api.exchange.coinbase.com/products",
    }
    url = urls.get(provider)
    if url is None:
        raise StreamError(f"{provider} has no public instrument list")
    status, body = getter.get(url)
    if status != 200:
        raise StreamError(f"{provider} instrument list returned HTTP {status}")
    payload = json.loads(body)
    if provider == "binance":
        rows = payload.get("symbols", [])
        return tuple(
            str(row["symbol"])
            for row in rows
            if row.get("status") == "TRADING" and row.get("quoteAsset") == "USDT"
        )
    if provider == "okx":
        return tuple(
            str(row["instId"])
            for row in payload.get("data", [])
            if row.get("state") == "live" and str(row.get("quoteCcy")) == "USDT"
        )
    if provider == "bybit":
        return tuple(
            str(row["symbol"])
            for row in payload.get("result", {}).get("list", [])
            if row.get("status") == "Trading" and row.get("quoteCoin") == "USDT"
        )
    return tuple(
        str(row["id"])
        for row in payload
        if row.get("quote_currency") == "USD" and not row.get("trading_disabled")
    )


class BinanceAdapter:
    """Combined stream: {"stream": "...", "data": {"e": "trade", ...}} or a raw trade."""

    provider = "binance"
    divisions = ("crypto",)
    requires_credentials = False
    permissions = PermissionStatus.PUBLIC
    endpoint = "wss://stream.binance.com:9443/stream"

    def subscription(self, symbols: tuple[str, ...]) -> dict[str, object]:
        return {
            "method": "SUBSCRIBE",
            "params": [f"{symbol.lower().replace('-', '')}@trade" for symbol in symbols],
            "id": 1,
        }

    def parse(self, message: str | dict[str, object]) -> tuple[Tick, ...]:
        body = _payload(message)
        data = body.get("data", body)
        if not isinstance(data, dict) or data.get("e") not in ("trade", "aggTrade"):
            return ()
        symbol = str(data.get("s", ""))
        if not symbol:
            raise StreamError("a trade without a symbol")
        return (
            Tick(
                self.provider,
                symbol,
                Decimal(str(data["p"])),
                Decimal(str(data["q"])),
                _ms(data["T"]),
                int(str(data["t"])),
            ),
        )


class OkxAdapter:
    """{"arg": {...}, "data": [{"instId": "BTC-USDT", "px": "...", "sz": "...", ...}]}"""

    provider = "okx"
    divisions = ("crypto",)
    requires_credentials = False
    permissions = PermissionStatus.PUBLIC
    endpoint = "wss://ws.okx.com:8443/ws/v5/public"

    def subscription(self, symbols: tuple[str, ...]) -> dict[str, object]:
        return {"op": "subscribe", "args": [{"channel": "trades", "instId": symbol} for symbol in symbols]}

    def parse(self, message: str | dict[str, object]) -> tuple[Tick, ...]:
        body = _payload(message)
        rows = body.get("data")
        if not isinstance(rows, list):
            return ()
        ticks: list[Tick] = []
        for row in rows:
            if not isinstance(row, dict) or "px" not in row:
                continue
            ticks.append(
                Tick(
                    self.provider,
                    str(row["instId"]),
                    Decimal(str(row["px"])),
                    Decimal(str(row["sz"])),
                    _ms(row["ts"]),
                    int(str(row["tradeId"])),
                )
            )
        return tuple(ticks)


class BybitAdapter:
    """{"topic": "publicTrade.BTCUSDT", "data": [{"p": "...", "v": "...", "T": ...}]}"""

    provider = "bybit"
    divisions = ("crypto",)
    requires_credentials = False
    permissions = PermissionStatus.PUBLIC
    endpoint = "wss://stream.bybit.com/v5/public/spot"

    def subscription(self, symbols: tuple[str, ...]) -> dict[str, object]:
        return {"op": "subscribe", "args": [f"publicTrade.{symbol.replace('-', '')}" for symbol in symbols]}

    def parse(self, message: str | dict[str, object]) -> tuple[Tick, ...]:
        body = _payload(message)
        topic = str(body.get("topic", ""))
        if not topic.startswith("publicTrade."):
            return ()
        symbol = topic.split(".", 1)[1]
        rows = body.get("data")
        if not isinstance(rows, list):
            return ()
        ticks: list[Tick] = []
        for row in rows:
            if not isinstance(row, dict) or "p" not in row:
                continue
            ticks.append(
                Tick(
                    self.provider,
                    symbol,
                    Decimal(str(row["p"])),
                    Decimal(str(row["v"])),
                    _ms(row["T"]),
                    int(str(row["i"])) if row.get("i") else None,
                )
            )
        return tuple(ticks)


class CoinbaseAdapter:
    """{"type": "match", "product_id": "BTC-USD", "price": "...", "size": "...", ...}"""

    provider = "coinbase"
    divisions = ("crypto",)
    requires_credentials = False
    permissions = PermissionStatus.PUBLIC
    endpoint = "wss://ws-feed.exchange.coinbase.com"

    def subscription(self, symbols: tuple[str, ...]) -> dict[str, object]:
        return {"type": "subscribe", "product_ids": list(symbols), "channels": ["matches"]}

    def parse(self, message: str | dict[str, object]) -> tuple[Tick, ...]:
        body = _payload(message)
        if body.get("type") not in ("match", "last_match"):
            return ()
        return (
            Tick(
                self.provider,
                str(body["product_id"]),
                Decimal(str(body["price"])),
                Decimal(str(body["size"])),
                datetime.fromisoformat(str(body["time"]).replace("Z", "+00:00")),
                int(str(body["trade_id"])) if body.get("trade_id") else None,
            ),
        )


class DerivAdapter:
    """{"tick": {"symbol": "R_100", "quote": 612.34, "epoch": 1700000000, "id": "..."}}"""

    provider = "deriv"
    divisions = ("deriv",)
    requires_credentials = False  # market data is public; trading is not
    permissions = PermissionStatus.PUBLIC
    endpoint = "wss://ws.derivws.com/websockets/v3"

    def subscription(self, symbols: tuple[str, ...]) -> dict[str, object]:
        return {"ticks": symbols[0], "subscribe": 1}

    def parse(self, message: str | dict[str, object]) -> tuple[Tick, ...]:
        body = _payload(message)
        tick = body.get("tick")
        if not isinstance(tick, dict) or "quote" not in tick:
            return ()
        return (
            Tick(
                self.provider,
                str(tick["symbol"]),
                Decimal(str(tick["quote"])),
                ZERO,
                datetime.fromtimestamp(int(str(tick["epoch"])), tz=UTC),
                None,
            ),
        )


class UnavailableAdapter:
    """A provider this deployment cannot stream. It reports the reason, and never ticks."""

    requires_credentials = True
    permissions = PermissionStatus.UNAVAILABLE
    divisions: tuple[str, ...] = ()

    def __init__(self, provider: str, reason: str, divisions: tuple[str, ...]) -> None:
        self.provider = provider
        self.reason = reason
        self.divisions = divisions

    def subscription(self, symbols: tuple[str, ...]) -> dict[str, object]:
        return {}

    def parse(self, message: str | dict[str, object]) -> tuple[Tick, ...]:
        raise StreamError(f"{self.provider} is UNAVAILABLE: {self.reason}")

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "status": "unavailable",
            "reason": self.reason,
            "divisions": list(self.divisions),
            "auth": AuthStatus.UNAVAILABLE.value,
        }


CRYPTO = ("binance", "okx", "bybit", "coinbase")

ADAPTERS: dict[str, object] = {
    "binance": BinanceAdapter(),
    "okx": OkxAdapter(),
    "bybit": BybitAdapter(),
    "coinbase": CoinbaseAdapter(),
    "deriv": DerivAdapter(),
}

#: Declared, not omitted. Each carries the exact blocker so the UI can show it honestly.
UNAVAILABLE: dict[str, UnavailableAdapter] = {
    "mt5": UnavailableAdapter(
        "mt5",
        "no public streaming API; the MT5 Python package needs a running terminal and broker credentials",
        ("forex",),
    ),
    "oanda": UnavailableAdapter("oanda", "streaming requires an account token and account id", ("forex",)),
    "fxcm": UnavailableAdapter(
        "fxcm", "streaming requires FXCM credentials and their socket API", ("forex",)
    ),
    "exness": UnavailableAdapter("exness", "traded through MT5; the MT5 blocker applies", ("forex",)),
    "ibkr": UnavailableAdapter(
        "ibkr", "requires TWS or IB Gateway plus a client id", ("stocks", "indices", "commodities", "metals")
    ),
    "dse": UnavailableAdapter(
        "dse", "no public streaming endpoint; data is licensed through the exchange", ("stocks",)
    ),
    "binance_futures": UnavailableAdapter(
        "binance_futures", "declared separately from spot; not verified in this deployment", ("crypto",)
    ),
}


def adapter_for(provider: str) -> object:
    """Return a streamable adapter, or an UnavailableAdapter that refuses to pretend."""
    key = provider.strip().lower()
    if key in ADAPTERS:
        return ADAPTERS[key]
    if key in UNAVAILABLE:
        return UNAVAILABLE[key]
    raise StreamError(f"unknown provider {provider!r}")


def registry() -> dict[str, dict[str, object]]:
    rows: dict[str, dict[str, object]] = {}
    for name, adapter in ADAPTERS.items():
        rows[name] = {
            "status": "streamable_public",
            "divisions": list(adapter.divisions),  # type: ignore[attr-defined]
            "credentials_required": adapter.requires_credentials,  # type: ignore[attr-defined]
            "permissions": adapter.permissions.value,  # type: ignore[attr-defined]
            "endpoint": adapter.endpoint,  # type: ignore[attr-defined]
            "verified": False,
        }
    for name, adapter in UNAVAILABLE.items():
        rows[name] = adapter.as_dict()
    return rows
