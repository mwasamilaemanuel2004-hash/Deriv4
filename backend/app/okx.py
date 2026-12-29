"""OKX v5 spot client: HMAC-SHA256 over timestamp + method + request path + body, base64-encoded.

Demo trading uses the same host as live and the `x-simulated-trading: 1` header, so mode is a header flag
rather than a different URL — that is OKX's own design, not a shortcut.
"""

import asyncio
import base64
import hashlib
import hmac
import json
from datetime import datetime, timezone
from decimal import Decimal, ROUND_DOWN
from urllib.parse import urlencode

from app.config import settings
from app.creds import Creds
from app.venue_http import VenueHttpError, request_json

BASE = "/api/v5"
Mode = str


class OkxError(VenueHttpError):
    pass


def _base() -> str:
    return settings.okx_url.rstrip("/")


def _keys(mode: Mode, creds: Creds | None = None) -> tuple[str, str, str]:
    if creds is not None:
        if mode == "demo":
            return (
                creds.get("okx_demo_api_key"),
                creds.get("okx_demo_api_secret"),
                creds.get("okx_demo_passphrase"),
            )
        return creds.get("okx_api_key"), creds.get("okx_api_secret"), creds.get("okx_passphrase")
    if mode == "demo":
        return settings.okx_demo_api_key, settings.okx_demo_api_secret, settings.okx_demo_passphrase
    return settings.okx_api_key, settings.okx_api_secret, settings.okx_passphrase


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{datetime.now().microsecond // 1000:03d}Z"


def _sign(secret: str, timestamp: str, method: str, path: str, body: str) -> str:
    message = f"{timestamp}{method.upper()}{path}{body}".encode()
    digest = hmac.new(secret.encode(), message, hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


def _signed(
    mode: Mode,
    method: str,
    path: str,
    params: dict | None = None,
    payload: dict | None = None,
    creds: Creds | None = None,
) -> dict:
    key, secret, passphrase = _keys(mode, creds)
    if not (key and secret and passphrase):
        raise OkxError(f"Missing OKX credentials for {mode}.")
    query = f"?{urlencode(params)}" if params else ""
    request_path = f"{BASE}{path}{query}"
    body = json.dumps(payload, separators=(",", ":")) if payload is not None else ""
    timestamp = _timestamp()
    headers = {
        "OK-ACCESS-KEY": key,
        "OK-ACCESS-SIGN": _sign(secret, timestamp, method, request_path, body),
        "OK-ACCESS-TIMESTAMP": timestamp,
        "OK-ACCESS-PASSPHRASE": passphrase,
        "Content-Type": "application/json",
    }
    if mode == "demo":
        headers["x-simulated-trading"] = "1"
    result = request_json(
        method,
        f"{_base()}{request_path}",
        headers=headers,
        body_text=body if payload is not None else None,
    )
    code = str(result.get("code", "0"))
    if code != "0":
        raise OkxError(f"OKX {code}: {result.get('msg', 'rejected')}", status=400)
    return result


def _inst(symbol: str) -> str:
    inst = symbol.upper()
    if "-" not in inst:
        raise OkxError("OKX needs an instrument id such as BTC-USDT, not a Binance symbol.")
    return inst


async def ticker(symbol: str) -> Decimal:
    result = await asyncio.to_thread(
        request_json, "GET", f"{_base()}{BASE}/market/ticker?instId={_inst(symbol)}"
    )
    data = (result.get("data") or [{}])[0]
    last = data.get("last")
    if last in (None, ""):
        raise OkxError("OKX ticker returned no price.")
    return Decimal(str(last))


async def account(mode: Mode = "demo", creds: Creds | None = None) -> dict:
    result = await asyncio.to_thread(_signed, mode, "GET", "/account/balance", None, None, creds)
    return (result.get("data") or [{}])[0]


async def order_status(
    symbol: str, order_id: str, mode: Mode = "demo", creds: Creds | None = None
) -> dict:
    result = await asyncio.to_thread(
        _signed, mode, "GET", "/trade/order", {"instId": _inst(symbol), "ordId": order_id}, None, creds
    )
    data = result.get("data") or []
    if not data:
        raise OkxError(f"OKX does not know order {order_id}")
    return data[0]


async def open_orders(mode: Mode = "demo", creds: Creds | None = None) -> list[dict]:
    result = await asyncio.to_thread(
        _signed, mode, "GET", "/trade/orders-pending", {"instType": "SPOT"}, None, creds
    )
    return result.get("data") or []


async def place_market_order(
    symbol: str, side: str, quote_amount: str, mode: Mode = "demo", creds: Creds | None = None
) -> dict:
    """Market order sized in quote currency.

    OKX spends quote currency directly on a buy (`tgtCcy=quote_ccy`); a sell has to be expressed in base
    units, so the size is derived from the last price instead of being guessed.
    """
    inst = _inst(symbol)
    amount = Decimal(str(quote_amount))
    body: dict[str, str] = {
        "instId": inst,
        "tdMode": "cash",
        "side": side.lower(),
        "ordType": "market",
    }
    if side.upper() == "BUY":
        body["sz"] = str(amount)
        body["tgtCcy"] = "quote_ccy"
    else:
        price = await ticker(inst)
        if price <= 0:
            raise OkxError("OKX price is zero; refusing to size the sell.")
        body["sz"] = str((amount / price).quantize(Decimal("0.00000001"), rounding=ROUND_DOWN))
    result = await asyncio.to_thread(_signed, mode, "POST", "/trade/order", None, body, creds)
    data = (result.get("data") or [{}])[0]
    if data.get("sCode") not in (None, "0"):
        raise OkxError(f"OKX rejected the order: {data.get('sMsg')}", status=400)
    return data
