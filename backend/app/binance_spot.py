"""Binance Spot client for both environments.

Demo is the Spot testnet (real order semantics, fake money); live is api.binance.com with separate keys.
Which one a call uses is always explicit, so nothing falls through to live by accident.
"""

import asyncio
import hashlib
from dataclasses import dataclass
from decimal import Decimal
import hmac
import time
import urllib.parse

from app.config import settings
from app.creds import Creds
from app.venue_http import VenueHttpError, request_json

Mode = str


class BinanceSpotError(RuntimeError):
    pass


def _base(mode: Mode) -> str:
    url = settings.binance_demo_url if mode == "demo" else settings.binance_live_url
    return url.rstrip("/")


def _keys(mode: Mode, creds: Creds | None = None) -> tuple[str, str]:
    if creds is not None:
        if mode == "demo":
            return creds.get("binance_api_key"), creds.get("binance_api_secret")
        return creds.get("binance_live_api_key"), creds.get("binance_live_api_secret")
    if mode == "demo":
        return settings.binance_api_key, settings.binance_api_secret
    return settings.binance_live_api_key, settings.binance_live_api_secret


def _sign(params: dict[str, str], secret: str) -> str:
    data = dict(params)
    data.setdefault("recvWindow", "5000")
    data["timestamp"] = str(int(time.time() * 1000))
    encoded = urllib.parse.urlencode(data)
    signature = hmac.new(secret.encode(), encoded.encode(), hashlib.sha256).hexdigest()
    return f"{encoded}&signature={signature}"


def _call(
    mode: Mode,
    method: str,
    path: str,
    params: dict[str, str] | None = None,
    creds: Creds | None = None,
) -> dict:
    key, secret = _keys(mode, creds)
    if not key or not secret:
        names = (
            "BINANCE_API_KEY/BINANCE_API_SECRET"
            if mode == "demo"
            else "BINANCE_LIVE_API_KEY/BINANCE_LIVE_API_SECRET"
        )
        raise BinanceSpotError(f"Set {names} for Binance {mode} first.")
    url = f"{_base(mode)}{path}?{_sign(params or {}, secret)}"
    return request_json(method, url, headers={"X-MBX-APIKEY": key})


@dataclass(frozen=True)
class SymbolRules:
    """The exchange filters that decide whether an order will be accepted, as Decimals."""

    symbol: str
    status: str
    tick_size: Decimal | None
    step_size: Decimal | None
    min_qty: Decimal | None
    min_notional: Decimal | None

    @property
    def tradable(self) -> bool:
        return self.status == "TRADING"


def parse_symbol_rules(payload: dict) -> dict[str, SymbolRules]:
    rules: dict[str, SymbolRules] = {}
    for row in payload.get("symbols", []):
        filters = {item.get("filterType"): item for item in row.get("filters", [])}
        price = filters.get("PRICE_FILTER", {})
        lot = filters.get("LOT_SIZE", {})
        notional = filters.get("NOTIONAL") or filters.get("MIN_NOTIONAL") or {}

        def number(source: dict, key: str) -> Decimal | None:
            value = source.get(key)
            return Decimal(str(value)) if value is not None else None

        rules[row["symbol"]] = SymbolRules(
            symbol=row["symbol"],
            status=row.get("status", ""),
            tick_size=number(price, "tickSize"),
            step_size=number(lot, "stepSize"),
            min_qty=number(lot, "minQty"),
            min_notional=number(notional, "minNotional"),
        )
    return rules


def check_order(rules: SymbolRules, quantity: Decimal, price: Decimal) -> list[str]:
    """Every reason the exchange would reject this order, in plain words. Empty list means it passes."""
    problems: list[str] = []
    if not rules.tradable:
        problems.append(f"{rules.symbol} is {rules.status or 'unknown'}, not TRADING")
        return problems
    if rules.step_size and quantity % rules.step_size != 0:
        problems.append(f"quantity {quantity} is not a multiple of step size {rules.step_size}")
    if rules.min_qty is not None and quantity < rules.min_qty:
        problems.append(f"quantity {quantity} is below the minimum {rules.min_qty}")
    if rules.tick_size and price % rules.tick_size != 0:
        problems.append(f"price {price} is not a multiple of tick size {rules.tick_size}")
    if rules.min_notional is not None and quantity * price < rules.min_notional:
        problems.append(
            f"notional {quantity * price} is below the minimum {rules.min_notional}"
        )
    return problems


async def exchange_info(mode: Mode = "demo") -> dict[str, SymbolRules]:
    """Public endpoint: no signature, but the same base URL as the environment in use."""
    payload = await asyncio.to_thread(request_json, "GET", f"{_base(mode)}/api/v3/exchangeInfo")
    return parse_symbol_rules(payload)


async def server_time(mode: Mode = "demo") -> dict:
    return await asyncio.to_thread(
        lambda: request_json("GET", f"{_base(mode)}/api/v3/time") | {"mode": mode, "host": _base(mode)}
    )


async def account(mode: Mode = "demo", creds: Creds | None = None) -> dict:
    payload = await asyncio.to_thread(_call, mode, "GET", "/api/v3/account", None, creds)
    balances = [
        {"asset": entry["asset"], "free": entry["free"], "locked": entry["locked"]}
        for entry in payload.get("balances", [])
        if float(entry.get("free", 0) or 0) or float(entry.get("locked", 0) or 0)
    ]
    return {
        "venue": "binance",
        "mode": mode,
        "host": _base(mode),
        "can_trade": payload.get("canTrade"),
        "account_type": payload.get("accountType"),
        "maker_commission": payload.get("makerCommission"),
        "balances": balances,
    }


async def place_market_order(
    symbol: str, side: str, quote_amount: str, mode: Mode = "demo", creds: Creds | None = None
) -> dict:
    """Market order sized in quote currency, so the stake cap maps straight onto quoteOrderQty."""
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise BinanceSpotError("side must be BUY or SELL.")
    payload = await asyncio.to_thread(
        _call,
        mode,
        "POST",
        "/api/v3/order",
        {
            "symbol": symbol.upper(),
            "side": side,
            "type": "MARKET",
            "quoteOrderQty": str(quote_amount),
            "newOrderRespType": "FULL",
        },
        creds,
    )
    return {
        "venue": "binance",
        "mode": mode,
        "symbol": payload.get("symbol", symbol.upper()),
        "side": payload.get("side", side),
        "order_id": payload.get("orderId"),
        "status": payload.get("status"),
        "executed_qty": payload.get("executedQty"),
        "cummulative_quote_qty": payload.get("cummulativeQuoteQty"),
        "fills": payload.get("fills", []),
    }


async def open_orders(
    symbol: str | None = None, mode: Mode = "demo", creds: Creds | None = None
) -> list[dict]:
    params = {"symbol": symbol.upper()} if symbol else {}
    payload = await asyncio.to_thread(_call, mode, "GET", "/api/v3/openOrders", params, creds)
    return [
        {
            "order_id": order.get("orderId"),
            "symbol": order.get("symbol"),
            "side": order.get("side"),
            "type": order.get("type"),
            "orig_qty": order.get("origQty"),
            "price": order.get("price"),
            "status": order.get("status"),
        }
        for order in payload
    ]


async def order_status(
    symbol: str, order_id: str, mode: Mode = "demo", creds: Creds | None = None
) -> dict:
    """The venue's own view of one order. Absence raises, which reconciliation treats as "unknown to venue"."""
    return await asyncio.to_thread(
        _call, mode, "GET", "/api/v3/order", {"symbol": symbol.upper(), "orderId": order_id}, creds
    )


async def cancel_order(
    symbol: str, order_id: str, mode: Mode = "demo", creds: Creds | None = None
) -> dict:
    payload = await asyncio.to_thread(
        _call,
        mode,
        "DELETE",
        "/api/v3/order",
        {"symbol": symbol.upper(), "orderId": str(order_id)},
        creds,
    )
    return {"order_id": payload.get("orderId"), "status": payload.get("status")}


__all__ = [
    "BinanceSpotError",
    "VenueHttpError",
    "account",
    "cancel_order",
    "open_orders",
    "place_market_order",
    "server_time",
]
