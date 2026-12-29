"""Bybit v5 client for demo and live accounts.

Every response is validated: a non-zero ``retCode``, a missing ``result`` or a ``list`` that is absent are
errors, not empty accounts. Order submission carries a client order id so an uncertain submission can be
reconciled instead of repeated.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import time
import urllib.parse
from decimal import Decimal
from typing import Any

from app.config import settings
from app.venue_http import SubmissionState, VenueHttpError, request_json

MAX_ORDER_PAGES = 20


class BybitError(RuntimeError):
    """The venue answered, but not with success."""


class BybitTransportError(BybitError):
    """The request may or may not have reached the venue. Carries what is known about its fate."""

    def __init__(self, message: str, *, submission_state: SubmissionState) -> None:
        super().__init__(message)
        self.submission_state = submission_state


class BybitResponseError(BybitError):
    """The response shape was not what the API contract promises."""


def _setting(name: str, default: str = "") -> str:
    return str(getattr(settings, name, default) or "")


def _base(mode: str) -> str:
    url = _setting("bybit_demo_url" if mode == "demo" else "bybit_live_url")
    if not url:
        url = "https://api-demo.bybit.com" if mode == "demo" else "https://api.bybit.com"
    return url.rstrip("/")


def _keys(mode: str) -> tuple[str, str]:
    if mode == "demo":
        return _setting("bybit_demo_api_key"), _setting("bybit_demo_api_secret")
    return _setting("bybit_api_key"), _setting("bybit_api_secret")


def _result(response: Any, action: str) -> dict[str, Any]:
    """Validate retCode and result. ``retCode`` missing is treated as malformed, never as success."""
    if not isinstance(response, dict):
        raise BybitResponseError(f"{action}: response was not an object")
    code = response.get("retCode")
    if code is None or str(code) != "0":
        raise BybitError(f"{action}: retCode {code!r}: {response.get('retMsg')!r}")
    result = response.get("result")
    if not isinstance(result, dict):
        raise BybitResponseError(f"{action}: result was {type(result).__name__}, not an object")
    return result


def _signed(mode: str, method: str, path: str, params: dict | None = None) -> dict[str, Any]:
    key, secret = _keys(mode)
    if not key or not secret:
        names = (
            "BYBIT_DEMO_API_KEY/BYBIT_DEMO_API_SECRET" if mode == "demo" else "BYBIT_API_KEY/BYBIT_API_SECRET"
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
    try:
        response = request_json(method, url, headers=headers, body_text=body)
    except VenueHttpError as exc:
        raise BybitTransportError(
            f"{path} {exc.submission_state.value}: {exc}", submission_state=exc.submission_state
        ) from exc
    return _result(response, f"{method} {path}")


async def server_time(mode: str = "demo") -> dict[str, Any]:
    """Public endpoint, but still validated: an API error must not look like a clock reading."""
    response = await asyncio.to_thread(lambda: request_json("GET", f"{_base(mode)}/v5/market/time"))
    result = _result(response, "GET /v5/market/time")
    if not (result.get("timeSecond") or result.get("timeNano")):
        raise BybitResponseError("GET /v5/market/time: result carried no timestamp")
    return {"venue": "bybit", "mode": mode, "host": _base(mode), **result}


async def account(mode: str = "demo") -> dict[str, Any]:
    result = await asyncio.to_thread(
        _signed, mode, "GET", "/v5/account/wallet-balance", {"accountType": "UNIFIED"}
    )
    wallets = result.get("list")
    if not isinstance(wallets, list):
        raise BybitResponseError("wallet-balance: list was not a list")
    coins = []
    if wallets:
        balances = wallets[0].get("coin")
        if not isinstance(balances, list):
            raise BybitResponseError("wallet-balance: coin was not a list")
        coins = [
            {
                "asset": coin.get("coin"),
                "wallet_balance": coin.get("walletBalance"),
                "available": coin.get("availableToWithdraw"),
                "equity": coin.get("equity"),
            }
            for coin in balances
            if str(coin.get("walletBalance") or "0") not in {"0", "0.0"}
        ]
    return {
        "venue": "bybit",
        "mode": mode,
        "host": _base(mode),
        "account_type": wallets[0].get("accountType") if wallets else None,
        "balances": coins,
    }


async def place_market_order(
    symbol: str, side: str, quote_amount: str, mode: str = "demo", order_link_id: str | None = None
) -> dict[str, Any]:
    """Spot market order sized in quote coin. ``orderLinkId`` makes a retry reconcilable."""
    side = side.capitalize()
    if side not in {"Buy", "Sell"}:
        raise BybitError("side must be BUY or SELL.")
    payload: dict[str, Any] = {
        "category": "spot",
        "symbol": symbol.upper(),
        "side": side,
        "orderType": "Market",
        "qty": str(quote_amount),
        "marketUnit": "quoteCoin",
    }
    if order_link_id:
        payload["orderLinkId"] = order_link_id
    result = await asyncio.to_thread(_signed, mode, "POST", "/v5/order/create", payload)
    return {
        "venue": "bybit",
        "mode": mode,
        "symbol": symbol.upper(),
        "side": side,
        "order_id": result.get("orderId"),
        "order_link_id": result.get("orderLinkId"),
        "submission_state": SubmissionState.SUBMITTED.value,
    }


async def open_orders(
    symbol: str | None = None, mode: str = "demo", max_pages: int = MAX_ORDER_PAGES
) -> dict[str, Any]:
    """All open orders, following the official cursor, or an honest partial result."""
    params: dict[str, Any] = {"category": "spot", "limit": "50"}
    if symbol:
        params["symbol"] = symbol.upper()
    orders: list[dict[str, Any]] = []
    seen: set[str] = set()
    cursor = ""
    pages = 0
    complete = False
    error: str | None = None
    while pages < max_pages:
        page_params = dict(params)
        if cursor:
            page_params["cursor"] = cursor
        try:
            result = await asyncio.to_thread(_signed, mode, "GET", "/v5/order/realtime", page_params)
        except BybitError as exc:
            error = str(exc)
            break
        rows = result.get("list")
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            error = "order/realtime: list was not a list"
            break
        for order in rows:
            order_id = order.get("orderId")
            if order_id in seen:
                continue
            seen.add(order_id)
            orders.append(
                {
                    "order_id": order_id,
                    "symbol": order.get("symbol"),
                    "side": order.get("side"),
                    "qty": order.get("qty"),
                    "status": order.get("orderStatus"),
                }
            )
        pages += 1
        next_cursor = str(result.get("nextPageCursor") or "")
        if not next_cursor:
            complete = True
            break
        if next_cursor == cursor:
            error = f"pagination repeated cursor {next_cursor!r}"
            break
        cursor = next_cursor
    else:
        error = f"stopped at max_pages={max_pages}"
    return {
        "venue": "bybit",
        "mode": mode,
        "orders": orders,
        "pages": pages,
        "complete": complete,
        "error": error,
    }


__all__ = [
    "BybitError",
    "BybitResponseError",
    "VenueHttpError",
    "account",
    "open_orders",
    "place_market_order",
    "server_time",
]


async def place_order(
    symbol: str,
    side: str,
    quantity: str | Decimal,
    mode: str = "demo",
    order_link_id: str | None = None,
    order_type: str = "Market",
    category: str = "spot",
    time_in_force: str | None = None,
) -> dict[str, Any]:
    """Base-quantity order. ``orderLinkId`` is what makes an uncertain submission reconcilable."""
    side = side.capitalize()
    if side not in {"Buy", "Sell"}:
        raise BybitError("side must be BUY or SELL.")
    payload: dict[str, Any] = {
        "category": category,
        "symbol": symbol.upper(),
        "side": side,
        "orderType": order_type,
        "qty": str(quantity),
    }
    if time_in_force:
        payload["timeInForce"] = time_in_force
    if order_link_id:
        payload["orderLinkId"] = order_link_id
    result = await asyncio.to_thread(_signed, mode, "POST", "/v5/order/create", payload)
    order_id = result.get("orderId")
    if not order_id:
        raise BybitResponseError("order/create: result carried no orderId")
    return {
        "venue": "bybit",
        "mode": mode,
        "symbol": symbol.upper(),
        "side": side,
        "order_id": order_id,
        "order_link_id": result.get("orderLinkId"),
        "submission_state": SubmissionState.SUBMITTED.value,
    }


def _order_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "order_id": row.get("orderId"),
        "order_link_id": row.get("orderLinkId"),
        "symbol": row.get("symbol"),
        "status": row.get("orderStatus"),
        "quantity": row.get("qty"),
        "filled_quantity": row.get("cumExecQty"),
        "average_price": row.get("avgPrice"),
        "cumulative_fee": row.get("cumFeeDetail"),
        "updated_time": row.get("updatedTime"),
        "reject_reason": row.get("rejectReason"),
    }


async def order_by_link_id(
    order_link_id: str, mode: str = "demo", category: str = "spot", symbol: str | None = None
) -> dict[str, Any] | None:
    """Look an order up by our own id. ``None`` means the venue has no such order, nothing more.

    A transport failure raises: "not found" and "could not ask" are different facts, and only the
    first may be used to conclude that an order was never accepted.
    """
    params: dict[str, Any] = {"category": category, "orderLinkId": order_link_id, "limit": "50"}
    if symbol:
        params["symbol"] = symbol.upper()
    result = await asyncio.to_thread(_signed, mode, "GET", "/v5/order/history", params)
    rows = result.get("list")
    if not isinstance(rows, list):
        raise BybitResponseError("order/history: list was not a list")
    for row in rows:
        if isinstance(row, dict) and row.get("orderLinkId") == order_link_id:
            return _order_row(row)
    return None
