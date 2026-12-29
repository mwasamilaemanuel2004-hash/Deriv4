"""Kraken spot client: API-Sign = base64(HMAC-SHA512(secret, path + SHA256(nonce + postdata))).

Kraken publishes no sandbox, so the registry marks its demo environment as not order-ready and a
"demo" connection is refused rather than silently hitting the live book.
"""

import asyncio
import base64
import hashlib
import hmac
import time
from decimal import Decimal, ROUND_DOWN
from urllib.parse import urlencode

from app.config import settings
from app.creds import Creds
from app.venue_http import VenueHttpError, request_json

Mode = str


class KrakenError(VenueHttpError):
    pass


def _base() -> str:
    return settings.kraken_url.rstrip("/")


def _keys(mode: Mode, creds: Creds | None = None) -> tuple[str, str]:
    if creds is not None:
        return creds.get("kraken_api_key"), creds.get("kraken_api_private_key")
    return settings.kraken_api_key, settings.kraken_api_private_key


def _sign(secret: str, path: str, postdata: str) -> str:
    try:
        key = base64.b64decode(secret, validate=True)
    except Exception as exc:  # a malformed key must read as a credential error, not a crash
        raise KrakenError("Kraken private key must be base64.") from exc
    digest = hashlib.sha256(postdata.encode()).digest()
    return base64.b64encode(hmac.new(key, path.encode() + digest, hashlib.sha512).digest()).decode()


def _private(
    mode: Mode, path: str, params: dict | None = None, creds: Creds | None = None
) -> dict:
    key, secret = _keys(mode, creds)
    if not (key and secret):
        raise KrakenError("Missing Kraken credentials.")
    payload = {k: v for k, v in (params or {}).items() if v not in (None, "")}
    payload["nonce"] = str(int(time.time() * 1000))
    postdata = urlencode(payload)
    headers = {
        "API-Key": key,
        "API-Sign": _sign(secret, path, postdata),
        "Content-Type": "application/x-www-form-urlencoded",
    }
    result = request_json("POST", f"{_base()}{path}", headers=headers, body_text=postdata)
    errors = result.get("error") or []
    if errors:
        raise KrakenError(f"Kraken: {'; '.join(errors)}", status=400)
    return result.get("result") or {}


async def ticker(pair: str) -> Decimal:
    result = await asyncio.to_thread(
        request_json, "GET", f"{_base()}/0/public/Ticker?pair={pair}"
    )
    rows = result.get("result") or {}
    if not rows:
        raise KrakenError("Kraken ticker returned no pair.")
    close = next(iter(rows.values())).get("c") or []
    if not close:
        raise KrakenError("Kraken ticker returned no price.")
    return Decimal(str(close[0]))


async def account(mode: str = "live", creds: Creds | None = None) -> dict:
    return await asyncio.to_thread(_private, mode, "/0/private/Balance", None, creds)


async def open_orders(mode: str = "live", creds: Creds | None = None) -> dict:
    return await asyncio.to_thread(_private, mode, "/0/private/OpenOrders", None, creds)


async def place_market_order(
    pair: str, side: str, quote_amount: str, mode: str = "live", creds: Creds | None = None
) -> dict:
    """Kraken only accepts base volume, so the quote amount is converted at the current price."""
    price = await ticker(pair)
    if price <= 0:
        raise KrakenError("Kraken price is zero; refusing to size the order.")
    volume = (Decimal(str(quote_amount)) / price).quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)
    if volume <= 0:
        raise KrakenError("Order size rounds to zero at the current price.")
    result = await asyncio.to_thread(
        _private,
        mode,
        "/0/private/AddOrder",
        {"pair": pair, "type": side.lower(), "ordertype": "market", "volume": str(volume)},
        creds,
    )
    return {**result, "volume": str(volume), "price": str(price)}
