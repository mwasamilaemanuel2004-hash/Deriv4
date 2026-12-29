"""Binance Spot client: signed requests for one environment, and nothing else.

Testnet and production are different hosts with different keys. The client refuses to mix them, and
every failure is classified by what it proves: an API answer with a code means the venue refused the
request, a transport failure means we do not know.
"""

from __future__ import annotations

import hashlib
import hmac
import time
import urllib.parse
from decimal import Decimal
from typing import Any

from app.config import settings
from app.venue_http import SubmissionState, VenueHttpError, request_json


class BinanceError(RuntimeError):
    """The venue answered with an error code."""

    def __init__(self, message: str, *, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code


class BinanceTransportError(RuntimeError):
    """The request may or may not have reached the venue."""

    def __init__(self, message: str, *, submission_state: SubmissionState) -> None:
        super().__init__(message)
        self.submission_state = submission_state


def _setting(name: str) -> str:
    return str(getattr(settings, name, "") or "")


def base_url(mode: str) -> str:
    if mode == "demo":
        return (_setting("binance_testnet_url") or "https://testnet.binance.vision").rstrip("/")
    if mode == "live":
        return (_setting("binance_url") or "https://api.binance.com").rstrip("/")
    raise ValueError(f"mode must be demo or live, not {mode!r}")


def _keys(mode: str) -> tuple[str, str]:
    if mode == "demo":
        return _setting("binance_testnet_api_key"), _setting("binance_testnet_api_secret")
    return _setting("binance_api_key"), _setting("binance_api_secret")


def _signed(mode: str, method: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
    key, secret = _keys(mode)
    if not key or not secret:
        names = (
            "BINANCE_TESTNET_API_KEY/BINANCE_TESTNET_API_SECRET"
            if mode == "demo"
            else "BINANCE_API_KEY/BINANCE_API_SECRET"
        )
        raise BinanceError(f"Set {names} for Binance {mode} first.")
    query = urllib.parse.urlencode({**params, "timestamp": int(time.time() * 1000), "recvWindow": 5000})
    signature = hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()
    url = f"{base_url(mode)}{path}?{query}&signature={signature}"
    try:
        response = request_json(method, url, headers={"X-MBX-APIKEY": key})
    except VenueHttpError as exc:
        payload = exc.payload if isinstance(exc.payload, dict) else {}
        if exc.status is not None and 400 <= int(exc.status) < 500 and payload.get("code") is not None:
            raise BinanceError(f"{path}: {payload.get('msg')!r}", code=int(payload["code"])) from exc
        raise BinanceTransportError(
            f"{path} {exc.submission_state.value}: {exc}", submission_state=exc.submission_state
        ) from exc
    if isinstance(response, dict) and response.get("code") is not None:
        raise BinanceError(f"{path}: {response.get('msg')!r}", code=int(response["code"]))
    if not isinstance(response, dict):
        raise BinanceError(f"{path}: response was not an object")
    return response


def place_order(
    symbol: str,
    side: str,
    quantity: str | Decimal,
    mode: str = "demo",
    client_order_id: str | None = None,
    order_type: str = "MARKET",
) -> dict[str, Any]:
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise BinanceError("side must be BUY or SELL.")
    params: dict[str, Any] = {
        "symbol": symbol.upper(),
        "side": side,
        "type": order_type,
        "quantity": str(quantity),
    }
    if client_order_id:
        params["newClientOrderId"] = client_order_id
    result = _signed(mode, "POST", "/api/v3/order", params)
    if not result.get("orderId"):
        raise BinanceError("order/create: result carried no orderId")
    return {
        "venue": "binance",
        "mode": mode,
        "symbol": symbol.upper(),
        "side": side,
        "order_id": str(result["orderId"]),
        "client_order_id": result.get("clientOrderId"),
        "status": result.get("status"),
        "executed_quantity": result.get("executedQty"),
        "submission_state": SubmissionState.SUBMITTED.value,
    }


def order_by_client_id(symbol: str, client_order_id: str, mode: str = "demo") -> dict[str, Any] | None:
    """Look the order up by our id. ``None`` means Binance has no such order, nothing more."""
    try:
        result = _signed(
            mode,
            "GET",
            "/api/v3/order",
            {"symbol": symbol.upper(), "origClientOrderId": client_order_id},
        )
    except BinanceError as exc:
        if exc.code == -2013:  # "Order does not exist."
            return None
        raise
    return {
        "order_id": str(result.get("orderId") or ""),
        "client_order_id": result.get("clientOrderId"),
        "symbol": result.get("symbol"),
        "status": result.get("status"),
        "quantity": result.get("origQty"),
        "filled_quantity": result.get("executedQty"),
        "average_price": result.get("price"),
        "cumulative_quote": result.get("cummulativeQuoteQty"),
        "updated_time": result.get("updateTime"),
    }


__all__ = [
    "BinanceError",
    "BinanceTransportError",
    "base_url",
    "order_by_client_id",
    "place_order",
]
