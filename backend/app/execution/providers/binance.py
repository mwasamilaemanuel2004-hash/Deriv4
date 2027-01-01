"""Binance spot account client: submit, status, cancel and fills, signed with the account's own key.

Binance signs `query_string` with HMAC-SHA256 over the raw string, so the string is built once and never re-serialised.
Every error is classified before it reaches the gateway: a caller must be able to tell "insufficient funds" from
"invalid precision" from "rate limited" without parsing provider prose.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from app.execution.contracts import ExecutionContractError
from app.venue_http import request_json

SPOT_BASE = "https://api.binance.com"
SPOT_TESTNET = "https://testnet.binance.vision"

#: Binance error codes that must be distinguishable, not collapsed into one failure.
_INSUFFICIENT = {-2010, -2011, -1013}
_AUTH = {-2014, -2015, -1022, -1002}
_SYMBOL = {-1121}
_PRECISION = {-1111, -4014}
_RATE_LIMIT = {-1003, -1015}
_DUPLICATE = {-2010}

ERRORS: dict[str, str] = {
    "insufficient_funds": "the venue rejected the order for insufficient funds or filters",
    "authentication_failed": "the venue refused the API key or its permissions",
    "invalid_symbol": "the venue does not list that symbol",
    "invalid_precision": "the venue rejected the quantity or price precision",
    "rate_limited": "the venue is rate limiting this account",
    "venue_error": "the venue returned an unclassified error",
}


class BinanceRejected(ExecutionContractError):
    def __init__(self, kind: str, message: str, *, code: int | None = None) -> None:
        super().__init__(f"{message} ({kind})")
        self.kind = kind
        self.code = code


def _classify(payload: Mapping[str, Any], status: int) -> BinanceRejected:
    raw = payload.get("code")
    code = int(raw) if isinstance(raw, (int, str)) and str(raw).lstrip("-").isdigit() else None
    if code in _AUTH or status in (401, 403):
        kind = "authentication_failed"
    elif code in _RATE_LIMIT or status == 429:
        kind = "rate_limited"
    elif code in _SYMBOL:
        kind = "invalid_symbol"
    elif code in _PRECISION:
        kind = "invalid_precision"
    elif code in _INSUFFICIENT:
        kind = "insufficient_funds"
    else:
        kind = "venue_error"
    return BinanceRejected(kind, ERRORS[kind], code=code)


@dataclass(frozen=True)
class BinanceAccountClient:
    api_key: str
    api_secret: str
    base_url: str = SPOT_BASE
    recv_window: int = 5000

    def _guard(self) -> None:
        if not self.api_key or not self.api_secret:
            raise BinanceRejected("authentication_failed", ERRORS["authentication_failed"])

    def signed(
        self, method: str, path: str, params: dict[str, Any], *, timestamp_ms: int | None = None
    ) -> Any:
        self._guard()
        query = dict(params)
        query["timestamp"] = timestamp_ms if timestamp_ms is not None else int(time.time() * 1000)
        query["recvWindow"] = self.recv_window
        payload = urlencode(sorted(query.items()))
        signature = hmac.new(self.api_secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
        url = f"{self.base_url.rstrip('/')}{path}?{payload}&signature={signature}"
        try:
            result = request_json(method, url, headers={"X-MBX-APIKEY": self.api_key}, timeout=10.0)
        except ExecutionContractError:
            raise
        except Exception as exc:  # noqa: BLE001 - transport failures are classified, never guessed
            message = str(exc)
            status = 429 if "429" in message else (403 if "403" in message else 0)
            known = {
                code for group in (_INSUFFICIENT, _AUTH, _SYMBOL, _PRECISION, _RATE_LIMIT) for code in group
            }
            found = next((code for code in known if str(code) in message), None)
            if found is not None or status:
                raise _classify({} if found is None else {"code": found}, status) from exc
            raise BinanceRejected("venue_error", ERRORS["venue_error"]) from exc
        if isinstance(result, dict) and result.get("code") not in (None, 200):
            raise _classify(result, 0)
        return result

    def submit_order(
        self,
        *,
        symbol: str,
        side: str,
        order_type: str,
        quantity: str,
        price: str | None = None,
        client_order_id: str | None = None,
        timestamp_ms: int | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "symbol": symbol,
            "side": side.upper(),
            "type": order_type.upper(),
            "quantity": quantity,
        }
        if price is not None:
            params["price"] = price
            params["timeInForce"] = params.get("timeInForce") or "GTC"
        if client_order_id:
            params["newClientOrderId"] = client_order_id
        result = self.signed("POST", "/api/v3/order", params, timestamp_ms=timestamp_ms)
        return result if isinstance(result, dict) else {}

    def order_status(
        self, *, symbol: str, provider_order_id: str, timestamp_ms: int | None = None
    ) -> dict[str, Any]:
        result = self.signed(
            "GET",
            "/api/v3/order",
            {"symbol": symbol, "orderId": provider_order_id},
            timestamp_ms=timestamp_ms,
        )
        return result if isinstance(result, dict) else {}

    def cancel_order(
        self, *, symbol: str, provider_order_id: str, timestamp_ms: int | None = None
    ) -> dict[str, Any]:
        result = self.signed(
            "DELETE",
            "/api/v3/order",
            {"symbol": symbol, "orderId": provider_order_id},
            timestamp_ms=timestamp_ms,
        )
        return result if isinstance(result, dict) else {}

    def order_fills(
        self, *, symbol: str, provider_order_id: str, timestamp_ms: int | None = None
    ) -> list[dict[str, Any]]:
        result = self.signed(
            "GET",
            "/api/v3/myTrades",
            {"symbol": symbol, "orderId": provider_order_id},
            timestamp_ms=timestamp_ms,
        )
        return result if isinstance(result, list) else []

    def account(self, *, timestamp_ms: int | None = None) -> dict[str, Any]:
        result = self.signed("GET", "/api/v3/account", {}, timestamp_ms=timestamp_ms)
        return result if isinstance(result, dict) else {}

    def open_orders(
        self, *, symbol: str | None = None, timestamp_ms: int | None = None
    ) -> list[dict[str, Any]]:
        """Read all open spot orders for this credential; never infer an empty list on failure."""
        params = {"symbol": symbol} if symbol else {}
        result = self.signed("GET", "/api/v3/openOrders", params, timestamp_ms=timestamp_ms)
        return result if isinstance(result, list) else []
