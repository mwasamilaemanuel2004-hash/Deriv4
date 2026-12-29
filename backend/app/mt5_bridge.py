"""MetaTrader 5 through a signed bridge.

MT5 has no HTTP API and the MetaTrader5 package needs a Windows terminal, so the API talks to a small
bridge that runs next to the terminal. Money and volume stay ``Decimal`` on this side and cross the wire as
decimal strings; a float round trip can silently turn 0.30000000000000004 into a larger order.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from decimal import Decimal, InvalidOperation

from app.config import settings
from app.venue_http import VenueHttpError, request_json


class Mt5BridgeError(RuntimeError):
    """The bridge is unconfigured, unreachable, or refused the request."""


class Mt5DataError(Mt5BridgeError):
    """The bridge answered with a value that cannot be used as money or volume."""


def _setting(name: str, default: str = "") -> str:
    return str(getattr(settings, name, default) or "")


def _url(mode: str) -> str:
    url = _setting("mt5_demo_bridge_url" if mode == "demo" else "mt5_live_bridge_url")
    if not url:
        names = "MT5_DEMO_BRIDGE_URL" if mode == "demo" else "MT5_LIVE_BRIDGE_URL"
        raise Mt5BridgeError(f"Set {names} to the bridge you run next to the MT5 terminal.")
    return url.rstrip("/")


def money(value: object, field: str) -> Decimal:
    """Parse a bridge value as money. NaN, infinities and junk are rejected, not coerced."""
    if value is None:
        raise Mt5DataError(f"{field}: no value")
    if isinstance(value, bool):
        raise Mt5DataError(f"{field}: boolean is not money")
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as error:
        raise Mt5DataError(f"{field}: {value!r} is not a number") from error
    if not parsed.is_finite():
        raise Mt5DataError(f"{field}: {value!r} is not finite")
    return parsed


def volume(value: object) -> Decimal:
    """A tradable volume: finite, positive, and never silently rounded up."""
    parsed = money(value, "volume")
    if parsed <= 0:
        raise Mt5DataError("volume must be positive")
    return parsed


def _post(mode: str, action: str, payload: dict) -> dict:
    secret = _setting("mt5_bridge_secret")
    if not secret:
        raise Mt5BridgeError("Set MT5_BRIDGE_SECRET; the bridge must use the same value.")
    body = json.dumps(payload, separators=(",", ":"))
    signature = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    try:
        response = request_json(
            "POST",
            f"{_url(mode)}/{action}",
            headers={"X-Bridge-Signature": signature},
            body_text=body,
            idempotent=action != "order",
        )
    except VenueHttpError as exc:
        raise Mt5BridgeError(f"bridge {action}: {exc.submission_state.value}: {exc}") from exc
    if not isinstance(response, dict) or not response.get("ok"):
        raise Mt5BridgeError(f"bridge refused {action}: {response}")
    return response


async def account(mode: str = "demo") -> dict:
    payload = await asyncio.to_thread(_post, mode, "account", {})
    return {
        "venue": "mt5_exness",
        "mode": mode,
        "login": payload.get("login"),
        "server": payload.get("server"),
        "balance": money(payload.get("balance"), "balance"),
        "equity": money(payload.get("equity"), "equity"),
        "currency": payload.get("currency"),
    }


async def quote(symbol: str, mode: str = "demo") -> dict:
    payload = await asyncio.to_thread(_post, mode, "quote", {"symbol": symbol.upper()})
    return {
        "symbol": payload.get("symbol", symbol.upper()),
        "bid": money(payload.get("bid"), "bid"),
        "ask": money(payload.get("ask"), "ask"),
        "contract_size": money(payload.get("contract_size", 100000), "contract_size"),
        "digits": payload.get("digits"),
    }


async def notional(symbol: str, size: Decimal, mode: str = "demo") -> Decimal:
    """Position value in quote currency, from the mid price and the contract size."""
    book = await quote(symbol, mode)
    mid = (book["bid"] + book["ask"]) / Decimal(2)
    return (abs(volume(size)) * book["contract_size"] * mid).quantize(Decimal("0.01"))


async def place_market_order(symbol: str, side: str, size: Decimal | str, mode: str = "demo") -> dict:
    """Submit a market order. The volume crosses the wire as a decimal string, never a float."""
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise Mt5BridgeError("side must be BUY or SELL.")
    lots = volume(size)
    payload = await asyncio.to_thread(
        _post, mode, "order", {"symbol": symbol.upper(), "side": side, "volume": str(lots)}
    )
    return {
        "venue": "mt5_exness",
        "mode": mode,
        "symbol": symbol.upper(),
        "side": side,
        "ticket": payload.get("ticket"),
        "price": payload.get("price"),
        "volume": money(payload.get("volume", lots), "volume"),
    }


__all__ = [
    "Mt5BridgeError",
    "Mt5DataError",
    "VenueHttpError",
    "account",
    "money",
    "notional",
    "place_market_order",
    "quote",
    "volume",
]
