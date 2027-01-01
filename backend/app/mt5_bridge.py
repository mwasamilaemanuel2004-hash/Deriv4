"""Authenticated client for the per-account MetaTrader 5 terminal bridge.

The official MetaTrader5 Python package runs only beside a Windows terminal. The API therefore talks to a
small bridge on that host. Credentials are supplied from the selected user's encrypted BrokerConnection on
every request; the bridge must never rely on one process-wide MT5_LOGIN/PASSWORD/SERVER. Remote bridges
must use HTTPS. HMAC authenticates the request but does not encrypt it.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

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
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        raise Mt5BridgeError("MT5 bridge URL must be a valid HTTP(S) URL.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise Mt5BridgeError("MT5 bridge URL must not contain credentials, query parameters or fragments.")
    try:
        parsed.port
    except ValueError as exc:
        raise Mt5BridgeError("MT5 bridge URL has an invalid port.") from exc
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise Mt5BridgeError("A remote MT5 bridge must use HTTPS; HMAC alone does not encrypt credentials.")
    return url.rstrip("/")


def _credentials(credentials: Mapping[str, str] | None) -> dict[str, str]:
    if credentials is None:
        raise Mt5BridgeError("Select an owned MT5 connection; credentials are not configured on the bridge host.")
    login = str(credentials.get("login", "")).strip()
    password = str(credentials.get("password", ""))
    server = str(credentials.get("server", "")).strip()
    if not login.isdigit() or not password or not server:
        raise Mt5BridgeError("MT5 requires the broker login, trading password and exact server name.")
    return {"login": login, "password": password, "server": server}


def money(value: object, field: str) -> Decimal:
    """Parse a bridge value as money. NaN, infinities and junk are rejected, not coerced."""
    if value is None or isinstance(value, bool):
        raise Mt5DataError(f"{field}: no valid numeric value")
    try:
        parsed = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as error:
        raise Mt5DataError(f"{field}: value is not a number") from error
    if not parsed.is_finite():
        raise Mt5DataError(f"{field}: value is not finite")
    return parsed


def volume(value: object) -> Decimal:
    """A tradable volume: finite and positive; never silently rounded up."""
    parsed = money(value, "volume")
    if parsed <= 0:
        raise Mt5DataError("volume must be positive")
    return parsed


def _ticket(value: object, field: str = "ticket") -> str:
    ticket = str(value or "").strip()
    if not ticket.isdigit() or int(ticket) <= 0:
        raise Mt5DataError(f"{field}: bridge did not return a valid positive ticket")
    return ticket


def _post(mode: str, action: str, payload: dict, credentials: Mapping[str, str] | None = None) -> dict:
    if mode not in {"demo", "live"}:
        raise Mt5BridgeError("MT5 environment must be demo or live.")
    secret = _setting("mt5_bridge_secret")
    if len(secret) < 32:
        raise Mt5BridgeError("MT5_BRIDGE_SECRET must contain at least 32 characters.")
    request_payload = {**payload, "credentials": _credentials(credentials), "environment": mode}
    body = json.dumps(request_payload, separators=(",", ":"), sort_keys=True)
    timestamp = str(int(time.time()))
    nonce = secrets.token_urlsafe(24)
    signed = f"{timestamp}.{nonce}.".encode() + body.encode()
    signature = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    try:
        response = request_json(
            "POST",
            f"{_url(mode)}/{action}",
            headers={
                "X-Bridge-Timestamp": timestamp,
                "X-Bridge-Nonce": nonce,
                "X-Bridge-Signature": signature,
            },
            body_text=body,
            idempotent=action not in {"order", "pending-order", "cancel-order", "close-position", "modify-position"},
        )
    except VenueHttpError as exc:
        raise Mt5BridgeError(f"bridge {action}: {exc.submission_state.value}: {exc}") from exc
    if not isinstance(response, dict) or not response.get("ok"):
        safe_error = response.get("error", "invalid bridge response") if isinstance(response, dict) else "invalid response"
        raise Mt5BridgeError(f"bridge refused {action}: {safe_error}")
    return response


async def account(credentials: Mapping[str, str], mode: str = "demo") -> dict:
    payload = await asyncio.to_thread(_post, mode, "account", {}, credentials)
    return {
        "venue": "mt5",
        "mode": mode,
        "login": str(payload.get("login", "")),
        "server": str(payload.get("server", "")),
        "balance": money(payload.get("balance"), "balance"),
        "equity": money(payload.get("equity"), "equity"),
        "margin": money(payload.get("margin", "0"), "margin"),
        "free_margin": money(payload.get("free_margin", "0"), "free_margin"),
        "trade_allowed": bool(payload.get("trade_allowed", False)),
        "trade_expert": bool(payload.get("trade_expert", False)),
        "trade_mode": int(payload.get("trade_mode", -1)),
        "currency": payload.get("currency"),
    }


async def quote(symbol: str, credentials: Mapping[str, str], mode: str = "demo") -> dict:
    payload = await asyncio.to_thread(_post, mode, "quote", {"symbol": symbol.upper()}, credentials)
    return {
        "symbol": payload.get("symbol", symbol.upper()),
        "bid": money(payload.get("bid"), "bid"),
        "ask": money(payload.get("ask"), "ask"),
        "contract_size": money(payload.get("contract_size"), "contract_size"),
        "digits": int(payload.get("digits", 0)),
    }


async def symbols(credentials: Mapping[str, str], mode: str = "demo") -> list[dict]:
    payload = await asyncio.to_thread(_post, mode, "symbols", {}, credentials)
    rows = payload.get("symbols")
    if not isinstance(rows, list):
        raise Mt5DataError("symbols: bridge returned no symbol list")
    return [row for row in rows if isinstance(row, dict)]


async def positions(credentials: Mapping[str, str], mode: str = "demo") -> list[dict]:
    payload = await asyncio.to_thread(_post, mode, "positions", {}, credentials)
    rows = payload.get("positions")
    if not isinstance(rows, list):
        raise Mt5DataError("positions: bridge returned no position list")
    return [row for row in rows if isinstance(row, dict)]


async def orders(credentials: Mapping[str, str], mode: str = "demo") -> list[dict]:
    payload = await asyncio.to_thread(_post, mode, "orders", {}, credentials)
    rows = payload.get("orders")
    if not isinstance(rows, list):
        raise Mt5DataError("orders: bridge returned no order list")
    return [row for row in rows if isinstance(row, dict)]


async def notional(symbol: str, size: Decimal, credentials: Mapping[str, str], mode: str = "demo") -> Decimal:
    """Position value in quote currency, from the mid price and the broker's contract size."""
    book = await quote(symbol, credentials, mode)
    mid = (book["bid"] + book["ask"]) / Decimal(2)
    return (abs(volume(size)) * book["contract_size"] * mid).quantize(Decimal("0.01"))


async def place_pending_order(
    symbol: str,
    side: str,
    order_kind: str,
    size: Decimal | str,
    price: Decimal | str,
    credentials: Mapping[str, str],
    mode: str = "demo",
    client_order_id: str = "",
) -> dict:
    """Submit a broker-supported pending order; mutating requests are never transport-retried."""
    side, order_kind = side.upper(), order_kind.upper()
    if side not in {"BUY", "SELL"}:
        raise Mt5BridgeError("side must be BUY or SELL.")
    if not client_order_id or len(client_order_id) > 128:
        raise Mt5BridgeError("a bounded client_order_id is required for MT5 idempotency.")
    lots, limit_price = volume(size), money(price, "price")
    if limit_price <= 0:
        raise Mt5DataError("price must be positive")
    payload = await asyncio.to_thread(
        _post,
        mode,
        "pending-order",
        {
            "symbol": symbol.upper(),
            "side": side,
            "order_kind": order_kind,
            "volume": str(lots),
            "price": str(limit_price),
            "client_order_id": client_order_id,
        },
        credentials,
    )
    return {
        "venue": "mt5",
        "mode": mode,
        "symbol": symbol.upper(),
        "side": side,
        "order_kind": order_kind,
        "ticket": str(payload.get("ticket", "")),
        "price": money(payload.get("price", limit_price), "price"),
        "volume": money(payload.get("volume", lots), "volume"),
    }


async def cancel_order(ticket: str, credentials: Mapping[str, str], mode: str = "demo") -> dict:
    """Cancel one exact pending-order ticket on the selected MT5 account."""
    if not str(ticket).isdigit() or int(ticket) <= 0:
        raise Mt5BridgeError("ticket must be a positive integer")
    payload = await asyncio.to_thread(_post, mode, "cancel-order", {"ticket": str(ticket)}, credentials)
    return {"venue": "mt5", "mode": mode, "ticket": str(payload.get("ticket", ticket))}


async def close_position(ticket: str, credentials: Mapping[str, str], mode: str = "demo") -> dict:
    """Close one exact position ticket on the selected MT5 account."""
    if not str(ticket).isdigit() or int(ticket) <= 0:
        raise Mt5BridgeError("ticket must be a positive integer")
    payload = await asyncio.to_thread(_post, mode, "close-position", {"ticket": str(ticket)}, credentials)
    return {
        "venue": "mt5",
        "mode": mode,
        "position_ticket": str(payload.get("position_ticket", ticket)),
        "order_ticket": str(payload.get("order_ticket", "")),
        "deal_ticket": str(payload.get("deal_ticket", "")),
    }


async def history(date_from: int, date_to: int, credentials: Mapping[str, str], mode: str = "demo") -> dict:
    """Fetch provider order/deal history for a bounded reconciliation window."""
    if date_from <= 0 or date_to <= date_from:
        raise Mt5BridgeError("history requires a positive start before end")
    payload = await asyncio.to_thread(
        _post, mode, "history", {"date_from": date_from, "date_to": date_to}, credentials
    )
    if not isinstance(payload.get("orders"), list) or not isinstance(payload.get("deals"), list):
        raise Mt5DataError("history: bridge returned incomplete order/deal data")
    return {"venue": "mt5", "mode": mode, "orders": payload["orders"], "deals": payload["deals"]}


async def place_market_order(
    symbol: str,
    side: str,
    size: Decimal | str,
    credentials: Mapping[str, str],
    mode: str = "demo",
    client_order_id: str = "",
) -> dict:
    """Submit a market order. The volume crosses the wire as a decimal string, never a float."""
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        raise Mt5BridgeError("side must be BUY or SELL.")
    if not client_order_id or len(client_order_id) > 128:
        raise Mt5BridgeError("a bounded client_order_id is required for MT5 idempotency.")
    lots = volume(size)
    payload = await asyncio.to_thread(
        _post,
        mode,
        "order",
        {
            "symbol": symbol.upper(),
            "side": side,
            "volume": str(lots),
            "client_order_id": client_order_id,
        },
        credentials,
    )
    return {
        "venue": "mt5",
        "mode": mode,
        "symbol": symbol.upper(),
        "side": side,
        "ticket": _ticket(payload.get("ticket")),
        "deal": _ticket(payload.get("deal"), "deal") if payload.get("deal") else "",
        "price": money(payload.get("price"), "price"),
        "volume": money(payload.get("volume", lots), "volume"),
    }


async def place_pending_order(
    symbol: str,
    side: str,
    order_kind: str,
    size: Decimal | str,
    price: Decimal | str,
    credentials: Mapping[str, str],
    mode: str = "demo",
    client_order_id: str = "",
) -> dict:
    """Place a supported pending order through the account-bound terminal bridge."""
    side, order_kind = side.upper(), order_kind.upper()
    if side not in {"BUY", "SELL"}:
        raise Mt5BridgeError("side must be BUY or SELL")
    if not client_order_id or len(client_order_id) > 128:
        raise Mt5BridgeError("a bounded client_order_id is required for MT5 idempotency")
    lots, limit_price = volume(size), money(price, "price")
    if order_kind not in {"BUY_LIMIT", "SELL_LIMIT", "BUY_STOP", "SELL_STOP"}:
        raise Mt5BridgeError("unsupported MT5 pending order kind")
    payload = await asyncio.to_thread(
        _post,
        mode,
        "pending-order",
        {
            "symbol": symbol.upper(),
            "side": side,
            "order_kind": order_kind,
            "volume": str(lots),
            "price": str(limit_price),
            "client_order_id": client_order_id,
        },
        credentials,
    )
    return {
        "venue": "mt5",
        "ticket": _ticket(payload.get("ticket")),
        "volume": money(payload.get("volume", lots), "volume"),
        "price": money(payload.get("price", limit_price), "price"),
        "retcode": int(payload.get("retcode", 0)),
    }


async def cancel_order(ticket: str, credentials: Mapping[str, str], mode: str = "demo") -> dict:
    payload = await asyncio.to_thread(_post, mode, "cancel-order", {"ticket": str(ticket)}, credentials)
    returned_ticket = _ticket(payload.get("ticket", ticket))
    if returned_ticket != str(ticket):
        raise Mt5DataError("cancel_order: bridge returned a different order ticket")
    return {"venue": "mt5", "ticket": returned_ticket, "retcode": int(payload.get("retcode", 0))}


async def close_position(ticket: str, credentials: Mapping[str, str], mode: str = "demo") -> dict:
    payload = await asyncio.to_thread(_post, mode, "close-position", {"ticket": str(ticket)}, credentials)
    position_ticket = _ticket(payload.get("position_ticket", ticket), "position_ticket")
    if position_ticket != str(ticket):
        raise Mt5DataError("close_position: bridge returned a different position ticket")
    return {
        "venue": "mt5",
        "position_ticket": position_ticket,
        "order_ticket": str(payload.get("order_ticket", "")),
        "deal_ticket": str(payload.get("deal_ticket", "")),
    }


async def modify_position(
    ticket: str,
    credentials: Mapping[str, str],
    *,
    stop_loss: Decimal | str = "0",
    take_profit: Decimal | str = "0",
    mode: str = "demo",
) -> dict:
    """Modify protective stop-loss/take-profit for one exact position ticket."""
    payload = await asyncio.to_thread(
        _post,
        mode,
        "modify-position",
        {
            "ticket": str(ticket),
            "stop_loss": str(money(stop_loss, "stop_loss")),
            "take_profit": str(money(take_profit, "take_profit")),
        },
        credentials,
    )
    returned = _ticket(payload.get("ticket"))
    if returned != str(ticket):
        raise Mt5DataError("modify_position: bridge returned a different position ticket")
    return {
        "venue": "mt5",
        "ticket": returned,
        "stop_loss": money(payload.get("sl"), "stop_loss"),
        "take_profit": money(payload.get("tp"), "take_profit"),
        "retcode": int(payload.get("retcode", 0)),
    }


async def history(
    date_from: int, date_to: int, credentials: Mapping[str, str], mode: str = "demo"
) -> dict:
    if date_from <= 0 or date_to <= date_from:
        raise Mt5BridgeError("history requires a positive start before end")
    payload = await asyncio.to_thread(
        _post, mode, "history", {"date_from": date_from, "date_to": date_to}, credentials
    )
    order_rows, deal_rows = payload.get("orders"), payload.get("deals")
    if not isinstance(order_rows, list) or not isinstance(deal_rows, list):
        raise Mt5DataError("history: bridge returned invalid order/deal lists")
    return {
        "orders": [row for row in order_rows if isinstance(row, dict)],
        "deals": [row for row in deal_rows if isinstance(row, dict)],
    }


__all__ = [
    "Mt5BridgeError",
    "Mt5DataError",
    "VenueHttpError",
    "account",
    "cancel_order",
    "close_position",
    "history",
    "money",
    "modify_position",
    "notional",
    "orders",
    "place_market_order",
    "place_pending_order",
    "positions",
    "quote",
    "symbols",
    "volume",
]
