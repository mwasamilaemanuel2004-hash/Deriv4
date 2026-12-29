"""MetaTrader 5 through a bridge.

MT5 has no HTTP API and the MetaTrader5 Python package needs a running Windows terminal, so Deriv4 talks to
a small bridge you run next to the terminal (see integrations/mt5_bridge). The bridge contract is three
signed JSON endpoints, which keeps the Windows side tiny and lets this side be tested.

Bridge contract (POST, JSON body, header X-Bridge-Signature = HMAC-SHA256(secret, raw_body)):
  /quote   {"symbol": "EURUSD"}                        -> {"ok": true, "bid": 1.1, "ask": 1.1002,
                                                           "contract_size": 100000, "digits": 5}
  /account {}                                          -> {"ok": true, "login": 1234, "server": "...",
                                                           "balance": 1000.0, "equity": 1000.0,
                                                           "currency": "USD"}
  /order   {"symbol": "EURUSD", "side": "BUY", "volume": 0.01}
                                                       -> {"ok": true, "ticket": 987, "price": 1.1002,
                                                           "volume": 0.01, "comment": "..."}
"""

import asyncio
import hashlib
import hmac
import json
from decimal import Decimal

from app.config import settings
from app.creds import Creds
from app.venue_http import VenueHttpError, request_json


class Mt5BridgeError(RuntimeError):
    pass


def _url(mode: str, creds: Creds | None = None) -> str:
    if creds is not None:
        url = creds.get("mt5_demo_bridge_url") if mode == "demo" else creds.get("mt5_live_bridge_url")
    else:
        url = settings.mt5_demo_bridge_url if mode == "demo" else settings.mt5_live_bridge_url
    if not url:
        names = "MT5_DEMO_BRIDGE_URL" if mode == "demo" else "MT5_LIVE_BRIDGE_URL"
        raise Mt5BridgeError(f"Set {names} to the bridge you run next to the MT5 terminal.")
    return url.rstrip("/")


def _post(mode: str, action: str, payload: dict, creds: Creds | None = None) -> dict:
    secret = creds.get("mt5_bridge_secret") if creds is not None else settings.mt5_bridge_secret
    if not secret:
        raise Mt5BridgeError("Set MT5_BRIDGE_SECRET; the bridge must use the same value.")
    body = json.dumps(payload, separators=(",", ":"))
    signature = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    response = request_json(
        "POST",
        f"{_url(mode, creds)}/{action}",
        headers={"X-Bridge-Signature": signature},
        body_text=body,
    )
    if not isinstance(response, dict) or not response.get("ok"):
        raise Mt5BridgeError(f"Bridge refused {action}: {response}")
    return response


async def account(mode: str = "demo", creds: Creds | None = None) -> dict:
    payload = await asyncio.to_thread(_post, mode, "account", {}, creds)
    return {
        "venue": "mt5_exness",
        "mode": mode,
        "login": payload.get("login"),
        "server": payload.get("server"),
        "balance": payload.get("balance"),
        "equity": payload.get("equity"),
        "currency": payload.get("currency"),
    }


async def quote(symbol: str, mode: str = "demo", creds: Creds | None = None) -> dict:
    payload = await asyncio.to_thread(_post, mode, "quote", {"symbol": symbol.upper()}, creds)
    return {
        "symbol": payload.get("symbol", symbol.upper()),
        "bid": payload.get("bid"),
        "ask": payload.get("ask"),
        "contract_size": payload.get("contract_size", 100000),
        "digits": payload.get("digits"),
    }


async def notional(
    symbol: str, volume: Decimal, mode: str = "demo", creds: Creds | None = None
) -> Decimal:
    """Position value in quote currency, using the mid price and the symbol's contract size."""
    book = await quote(symbol, mode, creds)
    bid, ask = Decimal(str(book["bid"])), Decimal(str(book["ask"]))
    mid = (bid + ask) / Decimal(2)
    contract = Decimal(str(book["contract_size"]))
    return (abs(volume) * contract * mid).quantize(Decimal("0.01"))


async def place_market_order(
    symbol: str, side: str, volume: Decimal, mode: str = "demo", creds: Creds | None = None
) -> dict:
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise Mt5BridgeError("side must be BUY or SELL.")
    if volume <= 0:
        raise Mt5BridgeError("volume must be positive (lots).")
    payload = await asyncio.to_thread(
        _post,
        mode,
        "order",
        {"symbol": symbol.upper(), "side": side, "volume": float(volume)},
        creds,
    )
    return {
        "venue": "mt5_exness",
        "mode": mode,
        "symbol": symbol.upper(),
        "side": side,
        "ticket": payload.get("ticket"),
        "price": payload.get("price"),
        "volume": payload.get("volume"),
    }


__all__ = ["Mt5BridgeError", "VenueHttpError", "account", "notional", "place_market_order", "quote"]
