"""Bybit v5 client for demo and live.

Demo trading accounts live on api-demo.bybit.com, production on api.bybit.com; the signature scheme is the
same, only the host and the keys differ.
"""

import asyncio
import hashlib
import hmac
import json
import time
import urllib.parse

from app.config import settings
from app.creds import Creds
from app.venue_http import VenueHttpError, request_json


class BybitError(RuntimeError):
    pass


def _base(mode: str) -> str:
    url = settings.bybit_demo_url if mode == "demo" else settings.bybit_live_url
    return url.rstrip("/")


def _keys(mode: str, creds: Creds | None = None) -> tuple[str, str]:
    if creds is not None:
        if mode == "demo":
            return creds.get("bybit_demo_api_key"), creds.get("bybit_demo_api_secret")
        return creds.get("bybit_api_key"), creds.get("bybit_api_secret")
    if mode == "demo":
        return settings.bybit_demo_api_key, settings.bybit_demo_api_secret
    return settings.bybit_api_key, settings.bybit_api_secret


def _signed(
    mode: str, method: str, path: str, params: dict | None = None, creds: Creds | None = None
) -> dict:
    key, secret = _keys(mode, creds)
    if not key or not secret:
        names = (
            "BYBIT_DEMO_API_KEY/BYBIT_DEMO_API_SECRET"
            if mode == "demo"
            else "BYBIT_API_KEY/BYBIT_API_SECRET"
        )
        raise BybitError(f"Set {names} for Bybit {mode} first.")

    timestamp = str(int(time.time() * 1000))
    recv_window = "5000"
    if method == "GET":
        query = urllib.parse.urlencode(sorted((params or {}).items()))
        signing_payload = query
        url = f"{_base(mode)}{path}" + (f"?{query}" if query else "")
        body = None
    else:
        signing_payload = json.dumps(params or {}, separators=(",", ":"))
        url = f"{_base(mode)}{path}"
        body = signing_payload

    signature = hmac.new(
        secret.encode(), f"{timestamp}{key}{recv_window}{signing_payload}".encode(), hashlib.sha256
    ).hexdigest()
    headers = {
        "X-BAPI-API-KEY": key,
        "X-BAPI-TIMESTAMP": timestamp,
        "X-BAPI-RECV-WINDOW": recv_window,
        "X-BAPI-SIGN": signature,
    }
    response = request_json(method, url, headers=headers, body_text=body)
    if str(response.get("retCode")) != "0":
        raise BybitError(f"Bybit retCode {response.get('retCode')}: {response.get('retMsg')}")
    return response.get("result") or {}


async def server_time(mode: str = "demo") -> dict:
    payload = await asyncio.to_thread(
        lambda: request_json("GET", f"{_base(mode)}/v5/market/time")
    )
    return {"venue": "bybit", "mode": mode, "host": _base(mode), **payload.get("result", {})}


async def account(mode: str = "demo", creds: Creds | None = None) -> dict:
    result = await asyncio.to_thread(
        _signed, mode, "GET", "/v5/account/wallet-balance", {"accountType": "UNIFIED"}, creds
    )
    wallets = result.get("list") or []
    coins = []
    if wallets:
        coins = [
            {
                "asset": coin.get("coin"),
                "wallet_balance": coin.get("walletBalance"),
                "available": coin.get("availableToWithdraw"),
                "equity": coin.get("equity"),
            }
            for coin in wallets[0].get("coin", [])
            if float(coin.get("walletBalance", 0) or 0) > 0
        ]
    return {
        "venue": "bybit",
        "mode": mode,
        "host": _base(mode),
        "account_type": wallets[0].get("accountType") if wallets else None,
        "balances": coins,
    }


async def place_market_order(
    symbol: str, side: str, quote_amount: str, mode: str = "demo", creds: Creds | None = None
) -> dict:
    """Spot market order sized in quote coin, so quote_amount maps onto qty with marketUnit=quoteCoin."""
    side = side.capitalize()
    if side not in {"Buy", "Sell"}:
        raise BybitError("side must be BUY or SELL.")
    result = await asyncio.to_thread(
        _signed,
        mode,
        "POST",
        "/v5/order/create",
        {
            "category": "spot",
            "symbol": symbol.upper(),
            "side": side,
            "orderType": "Market",
            "qty": str(quote_amount),
            "marketUnit": "quoteCoin",
        },
        creds,
    )
    return {
        "venue": "bybit",
        "mode": mode,
        "symbol": symbol.upper(),
        "side": side,
        "order_id": result.get("orderId"),
        "order_link_id": result.get("orderLinkId"),
    }


async def order_status(
    symbol: str, order_id: str, mode: str = "demo", creds: Creds | None = None
) -> dict:
    """Bybit keeps a closed order in history; realtime only shows open ones, so ask history."""
    result = await asyncio.to_thread(
        _signed,
        mode,
        "GET",
        "/v5/order/history",
        {"category": "spot", "symbol": symbol.upper(), "orderId": order_id},
        creds,
    )
    orders = result.get("list") or []
    if not orders:
        raise BybitError(f"bybit order {order_id} not found")
    return orders[0]


async def open_orders(
    symbol: str | None = None, mode: str = "demo", creds: Creds | None = None
) -> list[dict]:
    params = {"category": "spot"}
    if symbol:
        params["symbol"] = symbol.upper()
    result = await asyncio.to_thread(_signed, mode, "GET", "/v5/order/realtime", params, creds)
    return [
        {
            "order_id": order.get("orderId"),
            "symbol": order.get("symbol"),
            "side": order.get("side"),
            "qty": order.get("qty"),
            "status": order.get("orderStatus"),
        }
        for order in result.get("list", [])
    ]


__all__ = [
    "BybitError",
    "VenueHttpError",
    "account",
    "open_orders",
    "place_market_order",
    "server_time",
]
