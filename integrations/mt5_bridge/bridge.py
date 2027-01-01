"""Reference MT5 bridge: run this on the Windows box that has the MetaTrader 5 terminal.

It exposes account-scoped terminal operations to the API. Every request carries a timestamp, one-time nonce and
HMAC-SHA256 signature over those values plus the raw body. The bridge rejects stale/replayed requests before any
MetaTrader5 call; consumed nonces are persisted in SQLite across service restarts. None of the terminal calls run
until authentication, freshness and replay checks pass.

    pip install -r requirements.txt
    set BRIDGE_SECRET=...  (must equal MT5_BRIDGE_SECRET on the API side)
    python bridge.py
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
try:  # the bridge runs where MT5 exists; the module must stay importable elsewhere for tests
    import MetaTrader5 as mt5
except ImportError:  # pragma: no cover - exercised implicitly on non-Windows hosts
    mt5 = None  # type: ignore[assignment]

SECRET = os.environ.get("BRIDGE_SECRET", "")
PORT = int(os.environ.get("BRIDGE_PORT", "8787"))
MAX_BODY_BYTES = 1_048_576
NONCE_DB = os.environ.get("BRIDGE_NONCE_DB", os.path.join(os.path.dirname(__file__), "bridge_nonces.sqlite3"))


def signature_matches(expected_hex: str, header: str | None) -> bool:
    """Constant-time comparison that cannot raise on malformed input."""
    if not header:
        return False
    try:
        received = header.encode("ascii")
        expected = expected_hex.encode("ascii")
    except (UnicodeEncodeError, AttributeError):
        return False
    if not received:
        return False
    return hmac.compare_digest(expected, received)


def expected_signature(raw: bytes, timestamp: str, nonce: str) -> str:
    signed = f"{timestamp}.{nonce}.".encode() + raw
    return hmac.new(SECRET.encode(), signed, hashlib.sha256).hexdigest()


_NONCE_LOCK = threading.Lock()


def verify_request_signature(
    raw: bytes, timestamp: str | None, nonce: str | None, signature: str | None, *, now: float | None = None
) -> bool:
    """Verify HMAC, timestamp freshness and a durable single-use nonce before touching MT5."""
    if not timestamp or len(timestamp) > 12 or not timestamp.isdigit() or not nonce or len(nonce) < 16 or len(nonce) > 128:
        return False
    moment = time.time() if now is None else now
    if abs(moment - int(timestamp)) > 60:
        return False
    expected = expected_signature(raw, timestamp, nonce)
    if not signature_matches(expected, signature):
        return False
    # Persist consumed nonces so restarting the Windows bridge cannot reopen the replay window.
    with _NONCE_LOCK:
        try:
            with sqlite3.connect(NONCE_DB, timeout=5) as database:
                database.execute(
                    "CREATE TABLE IF NOT EXISTS consumed_bridge_nonces (nonce TEXT PRIMARY KEY, seen_at REAL NOT NULL)"
                )
                database.execute("DELETE FROM consumed_bridge_nonces WHERE seen_at < ?", (moment - 120,))
                database.execute(
                    "INSERT INTO consumed_bridge_nonces (nonce, seen_at) VALUES (?, ?)", (nonce, moment)
                )
        except sqlite3.IntegrityError:
            return False
        except sqlite3.Error:
            return False
    return True


def _require_terminal() -> Any:
    if mt5 is None:
        raise RuntimeError("MetaTrader5 is not installed on this host")
    return mt5


def _require_trade_permission(terminal: Any) -> None:
    info = terminal.account_info()
    if info is None:
        raise RuntimeError("MT5 account_info is unavailable; refusing a trade operation")
    if not bool(getattr(info, "trade_allowed", False)) or not bool(getattr(info, "trade_expert", False)):
        raise PermissionError("MT5 account or terminal does not permit automated trading")


def _market_filling_mode(terminal: Any, symbol_info: Any) -> int:
    """Choose a filling policy the broker advertises for this symbol and execution mode."""
    allowed = int(getattr(symbol_info, "filling_mode", 0))
    ioc_flag = getattr(terminal, "SYMBOL_FILLING_IOC", None)
    fok_flag = getattr(terminal, "SYMBOL_FILLING_FOK", None)
    if ioc_flag is not None and allowed & int(ioc_flag):
        return int(terminal.ORDER_FILLING_IOC)
    if fok_flag is not None and allowed & int(fok_flag):
        return int(terminal.ORDER_FILLING_FOK)
    market_execution = getattr(terminal, "SYMBOL_TRADE_EXECUTION_MARKET", None)
    if market_execution is None or int(getattr(symbol_info, "trade_exemode", -1)) != int(market_execution):
        return int(terminal.ORDER_FILLING_RETURN)
    raise RuntimeError("symbol advertises no supported filling policy for market execution")


def connect(credentials: dict, environment: str) -> dict:
    """Authenticate one exact account and reject demo/live environment mismatches."""
    terminal = _require_terminal()
    login_text = str(credentials.get("login", "")).strip()
    password = str(credentials.get("password", ""))
    server = str(credentials.get("server", "")).strip()
    if not login_text.isdigit() or not password or not server:
        raise ValueError("login, password and exact broker server are required")
    if environment not in {"demo", "live"}:
        raise ValueError("environment must be demo or live")
    login = int(login_text)
    terminal.shutdown()
    kwargs: dict[str, object] = {"login": login, "password": password, "server": server}
    path = os.environ.get("MT5_TERMINAL_PATH", "").strip()
    if path:
        kwargs["path"] = path
    if not terminal.initialize(**kwargs):
        raise RuntimeError(f"mt5.initialize failed: {terminal.last_error()}")
    info = terminal.account_info()
    if info is None or int(info.login) != login or str(info.server) != server:
        terminal.shutdown()
        raise RuntimeError("MT5 session does not match requested login/server")
    trade_mode = int(info.trade_mode)
    real_mode = int(terminal.ACCOUNT_TRADE_MODE_REAL)
    demo_modes = {int(terminal.ACCOUNT_TRADE_MODE_DEMO)}
    if hasattr(terminal, "ACCOUNT_TRADE_MODE_CONTEST"):
        demo_modes.add(int(terminal.ACCOUNT_TRADE_MODE_CONTEST))
    if (environment == "live" and trade_mode != real_mode) or (
        environment == "demo" and trade_mode not in demo_modes
    ):
        terminal.shutdown()
        raise RuntimeError("MT5 account trade mode does not match the selected demo/live environment")
    return {"login": int(info.login), "server": str(info.server), "trade_mode": trade_mode}


def quote(symbol: str) -> dict:
    terminal = _require_terminal()
    info, tick = terminal.symbol_info(symbol), terminal.symbol_info_tick(symbol)
    if info is None or tick is None:
        return {"ok": False, "error": f"symbol {symbol} unavailable"}
    return {
        "ok": True,
        "symbol": symbol,
        "bid": tick.bid,
        "ask": tick.ask,
        "contract_size": info.trade_contract_size,
        "digits": info.digits,
        "trade_tick_size": str(info.trade_tick_size),
    }


def account() -> dict:
    terminal = _require_terminal()
    info = terminal.account_info()
    if info is None:
        return {"ok": False, "error": "account_info unavailable"}
    return {
        "ok": True,
        "login": info.login,
        "server": info.server,
        "balance": info.balance,
        "equity": info.equity,
        "currency": info.currency,
        "margin": info.margin,
        "free_margin": info.margin_free,
        "trade_allowed": bool(info.trade_allowed),
        "trade_expert": bool(info.trade_expert),
        "trade_mode": int(info.trade_mode),
    }


def symbols() -> dict:
    terminal = _require_terminal()
    rows = terminal.symbols_get()
    if rows is None:
        return {"ok": False, "error": f"symbols_get failed: {terminal.last_error()}"}
    return {"ok": True, "symbols": [{
        "symbol": str(row.name),
        "visible": bool(row.visible),
        "trade_mode": int(row.trade_mode),
        "digits": int(row.digits),
        "point": str(row.point),
        "trade_tick_size": str(row.trade_tick_size),
        "contract_size": str(row.trade_contract_size),
        "volume_min": str(row.volume_min),
        "volume_max": str(row.volume_max),
        "volume_step": str(row.volume_step),
        "currency_base": str(row.currency_base),
        "currency_profit": str(row.currency_profit),
        "currency_margin": str(row.currency_margin),
        "trade_stops_level": int(row.trade_stops_level),
        "trade_freeze_level": int(row.trade_freeze_level),
        "order_mode": int(row.order_mode),
        "expiration_mode": int(row.expiration_mode),
        "trade_exemode": int(row.trade_exemode),
        "filling_mode": int(row.filling_mode),
        "swap_mode": int(row.swap_mode),
        "swap_long": str(row.swap_long),
        "swap_short": str(row.swap_short),
    } for row in rows]}


def positions() -> dict:
    terminal = _require_terminal()
    rows = terminal.positions_get()
    if rows is None:
        return {"ok": False, "error": f"positions_get failed: {terminal.last_error()}"}
    positions = []
    for row in rows:
        info = terminal.symbol_info(str(row.symbol))
        positions.append({
            "ticket": str(row.ticket),
            "symbol": str(row.symbol),
            "type": int(row.type),
            "volume": str(row.volume),
            "price_open": str(row.price_open),
            "price_current": str(row.price_current),
            "contract_size": str(info.trade_contract_size) if info is not None else None,
            "currency_profit": str(info.currency_profit) if info is not None else None,
            "sl": str(row.sl),
            "tp": str(row.tp),
            "profit": str(row.profit),
            "swap": str(row.swap),
            "time_msc": int(row.time_msc),
        })
    return {"ok": True, "positions": positions}


def orders() -> dict:
    terminal = _require_terminal()
    rows = terminal.orders_get()
    if rows is None:
        return {"ok": False, "error": f"orders_get failed: {terminal.last_error()}"}
    orders = []
    for row in rows:
        info = terminal.symbol_info(str(row.symbol))
        orders.append({
            "ticket": str(row.ticket),
            "symbol": str(row.symbol),
            "type": int(row.type),
            "volume_initial": str(row.volume_initial),
            "volume_current": str(row.volume_current),
            "price_open": str(row.price_open),
            "contract_size": str(info.trade_contract_size) if info is not None else None,
            "currency_profit": str(info.currency_profit) if info is not None else None,
            "sl": str(row.sl),
            "tp": str(row.tp),
            "state": int(row.state),
            "time_setup_msc": int(row.time_setup_msc),
        })
    return {"ok": True, "orders": orders}



def _client_order_identity(client_order_id: str) -> tuple[int, str]:
    value = str(client_order_id).strip()
    if not value or len(value) > 128:
        raise ValueError("a bounded client_order_id is required for MT5 idempotency")
    digest = hashlib.sha256(value.encode()).digest()
    magic = int.from_bytes(digest[:8], "big") & ((1 << 63) - 1)
    return magic or 1, f"mwasa:{value[:20]}"


def _existing_order(
    terminal: Any,
    magic: int,
    comment: str,
    *,
    symbol: str,
    order_type: int,
    volume: Decimal,
    price: Decimal | None = None,
) -> dict | None:
    """Find a prior submission and refuse reuse of its idempotency key with changed parameters."""
    now = datetime.now(UTC)
    start = now - timedelta(days=365)
    current = terminal.orders_get()
    historical = terminal.history_orders_get(start, now)
    if current is None or historical is None:
        error = terminal.last_error()
        code = int(error[0]) if isinstance(error, tuple) and error else -1
        if code not in {0, 1}:
            raise RuntimeError(f"cannot prove MT5 idempotency state: {error}")
    for row in tuple(current or ()) + tuple(historical or ()):
        if int(getattr(row, "magic", 0)) != magic or str(getattr(row, "comment", "")) != comment:
            continue
        old_symbol = str(getattr(row, "symbol", ""))
        old_type = int(getattr(row, "type", -1))
        old_volume = Decimal(str(getattr(row, "volume_initial", getattr(row, "volume_current", "0"))))
        old_price = Decimal(str(getattr(row, "price_open", "0")))
        if (
            old_symbol != symbol
            or old_type != order_type
            or old_volume != volume
            or (price is not None and old_price != price)
        ):
            raise RuntimeError("client_order_id was already used with different MT5 order parameters")
        return {
            "ok": True,
            "ticket": str(row.ticket),
            "price": str(getattr(row, "price_open", "0")),
            "volume": str(old_volume),
            "duplicate": True,
        }
    return None


def order(symbol: str, side: str, volume: str, client_order_id: str) -> dict:
    """Idempotently pre-check and submit one market order without rounding lots."""
    terminal = _require_terminal()
    _require_trade_permission(terminal)
    side = side.upper()
    if side not in {"BUY", "SELL"}:
        return {"ok": False, "error": "side must be BUY or SELL"}
    try:
        lots = Decimal(str(volume))
    except (InvalidOperation, TypeError, ValueError):
        return {"ok": False, "error": "volume must be a finite positive decimal"}
    if not lots.is_finite() or lots <= 0:
        return {"ok": False, "error": "volume must be a finite positive decimal"}
    info = terminal.symbol_info(symbol)
    tick = terminal.symbol_info_tick(symbol)
    if info is None or tick is None:
        return {"ok": False, "error": f"symbol {symbol} unavailable"}
    minimum = Decimal(str(info.volume_min))
    maximum = Decimal(str(info.volume_max))
    step = Decimal(str(info.volume_step))
    if lots < minimum or lots > maximum or step <= 0 or (lots - minimum) % step != 0:
        return {
            "ok": False,
            "error": f"volume violates broker constraints min={minimum} max={maximum} step={step}",
        }
    order_type = terminal.ORDER_TYPE_BUY if side == "BUY" else terminal.ORDER_TYPE_SELL
    magic, comment = _client_order_identity(client_order_id)
    existing = _existing_order(terminal, magic, comment, symbol=symbol, order_type=order_type, volume=lots)
    if existing is not None:
        return existing
    price = tick.ask if side == "BUY" else tick.bid
    request = {
        "action": terminal.TRADE_ACTION_DEAL,
        "magic": magic,
        "comment": comment,
        "symbol": symbol,
        "volume": float(lots),
        "type": order_type,
        "price": price,
        "deviation": 20,
        "type_time": terminal.ORDER_TIME_GTC,
        "type_filling": _market_filling_mode(terminal, info),
    }
    check = terminal.order_check(request)
    if check is None or int(check.retcode) not in {0, int(terminal.TRADE_RETCODE_DONE)}:
        return {"ok": False, "error": f"order_check refused: {getattr(check, 'retcode', None)}"}
    result = terminal.order_send(request)
    if result is None or result.retcode not in {
        terminal.TRADE_RETCODE_DONE,
        getattr(terminal, "TRADE_RETCODE_DONE_PARTIAL", terminal.TRADE_RETCODE_DONE),
    }:
        return {"ok": False, "error": f"order_send failed: {getattr(result, 'retcode', None)}"}
    return {
        "ok": True,
        "ticket": result.order,
        "deal": result.deal,
        "price": result.price,
        "volume": str(lots),
        "comment": result.comment,
        "retcode": int(result.retcode),
    }


def pending_order(
    symbol: str, side: str, order_kind: str, volume: str, price: str, client_order_id: str
) -> dict:
    """Place one supported pending order after broker volume and order pre-checks."""
    terminal = _require_terminal()
    _require_trade_permission(terminal)
    side, order_kind = side.upper(), order_kind.upper()
    order_types = {
        "BUY_LIMIT": terminal.ORDER_TYPE_BUY_LIMIT,
        "SELL_LIMIT": terminal.ORDER_TYPE_SELL_LIMIT,
        "BUY_STOP": terminal.ORDER_TYPE_BUY_STOP,
        "SELL_STOP": terminal.ORDER_TYPE_SELL_STOP,
    }
    expected_side = "BUY" if order_kind.startswith("BUY_") else "SELL"
    if order_kind not in order_types or side != expected_side:
        return {"ok": False, "error": "unsupported pending order type or side mismatch"}
    try:
        lots, limit_price = Decimal(str(volume)), Decimal(str(price))
    except (InvalidOperation, TypeError, ValueError):
        return {"ok": False, "error": "volume and price must be finite decimals"}
    if not lots.is_finite() or lots <= 0 or not limit_price.is_finite() or limit_price <= 0:
        return {"ok": False, "error": "volume and price must be positive finite decimals"}
    info = terminal.symbol_info(symbol)
    if info is None:
        return {"ok": False, "error": f"symbol {symbol} unavailable"}
    minimum, maximum, step = Decimal(str(info.volume_min)), Decimal(str(info.volume_max)), Decimal(str(info.volume_step))
    tick_size = Decimal(str(info.trade_tick_size))
    if lots < minimum or lots > maximum or step <= 0 or (lots - minimum) % step != 0:
        return {"ok": False, "error": f"volume violates broker constraints min={minimum} max={maximum} step={step}"}
    if tick_size <= 0 or limit_price % tick_size != 0:
        return {"ok": False, "error": f"price violates broker tick size {tick_size}"}
    magic, comment = _client_order_identity(client_order_id)
    existing = _existing_order(
        terminal,
        magic,
        comment,
        symbol=symbol,
        order_type=order_types[order_kind],
        volume=lots,
        price=limit_price,
    )
    if existing is not None:
        return existing
    request = {
        "action": terminal.TRADE_ACTION_PENDING,
        "magic": magic,
        "comment": comment,
        "symbol": symbol,
        "volume": float(lots),
        "type": order_types[order_kind],
        "price": float(limit_price),
        "type_time": terminal.ORDER_TIME_GTC,
        "type_filling": terminal.ORDER_FILLING_RETURN,
    }
    check = terminal.order_check(request)
    if check is None or int(check.retcode) not in {0, int(terminal.TRADE_RETCODE_DONE)}:
        return {"ok": False, "error": f"order_check refused: {getattr(check, 'retcode', None)}"}
    result = terminal.order_send(request)
    accepted = {terminal.TRADE_RETCODE_DONE, getattr(terminal, "TRADE_RETCODE_PLACED", terminal.TRADE_RETCODE_DONE)}
    if result is None or int(result.retcode) not in accepted:
        return {"ok": False, "error": f"pending order failed: {getattr(result, 'retcode', None)}"}
    return {"ok": True, "ticket": str(result.order), "volume": str(lots), "price": str(limit_price), "retcode": int(result.retcode)}


def cancel_order(ticket: str) -> dict:
    """Cancel one pending order by its exact MT5 ticket."""
    terminal = _require_terminal()
    if not str(ticket).isdigit() or int(ticket) <= 0:
        return {"ok": False, "error": "ticket must be a positive integer"}
    _require_trade_permission(terminal)
    rows = terminal.orders_get()
    if rows is None:
        return {"ok": False, "error": f"orders_get failed: {terminal.last_error()}"}
    order_row = next((row for row in rows if int(row.ticket) == int(ticket)), None)
    if order_row is None:
        return {"ok": False, "error": "pending order not found"}
    result = terminal.order_send({"action": terminal.TRADE_ACTION_REMOVE, "order": int(ticket)})
    if result is None or result.retcode != terminal.TRADE_RETCODE_DONE:
        return {"ok": False, "error": f"cancel failed: {getattr(result, 'retcode', None)}"}
    return {"ok": True, "ticket": str(ticket), "retcode": int(result.retcode)}


def close_position(ticket: str) -> dict:
    """Close one exact position at the current opposite-side quote."""
    terminal = _require_terminal()
    if not str(ticket).isdigit() or int(ticket) <= 0:
        return {"ok": False, "error": "ticket must be a positive integer"}
    _require_trade_permission(terminal)
    rows = terminal.positions_get()
    if rows is None:
        return {"ok": False, "error": f"positions_get failed: {terminal.last_error()}"}
    position = next((row for row in rows if int(row.ticket) == int(ticket)), None)
    if position is None:
        return {"ok": False, "error": "position not found"}
    symbol = str(position.symbol)
    info = terminal.symbol_info(symbol)
    tick = terminal.symbol_info_tick(symbol)
    if info is None or tick is None:
        return {"ok": False, "error": f"symbol {symbol} unavailable"}
    is_buy = int(position.type) == int(terminal.POSITION_TYPE_BUY)
    request = {
        "action": terminal.TRADE_ACTION_DEAL,
        "position": int(ticket),
        "symbol": symbol,
        "volume": float(position.volume),
        "type": terminal.ORDER_TYPE_SELL if is_buy else terminal.ORDER_TYPE_BUY,
        "price": tick.bid if is_buy else tick.ask,
        "deviation": 20,
        "type_time": terminal.ORDER_TIME_GTC,
        "type_filling": _market_filling_mode(terminal, info),
    }
    check = terminal.order_check(request)
    if check is None or int(check.retcode) not in {0, int(terminal.TRADE_RETCODE_DONE)}:
        return {"ok": False, "error": f"close order_check refused: {getattr(check, 'retcode', None)}"}
    result = terminal.order_send(request)
    if result is None or result.retcode not in {
        terminal.TRADE_RETCODE_DONE,
        getattr(terminal, "TRADE_RETCODE_DONE_PARTIAL", terminal.TRADE_RETCODE_DONE),
    }:
        return {"ok": False, "error": f"position close failed: {getattr(result, 'retcode', None)}"}
    return {"ok": True, "position_ticket": str(ticket), "order_ticket": str(result.order), "deal_ticket": str(result.deal)}


def modify_position(ticket: str, stop_loss: str, take_profit: str) -> dict:
    """Modify protective SL/TP on one exact open position after broker price-step validation."""
    terminal = _require_terminal()
    if not str(ticket).isdigit() or int(ticket) <= 0:
        return {"ok": False, "error": "position ticket must be a positive integer"}
    _require_trade_permission(terminal)
    rows = terminal.positions_get()
    if rows is None:
        return {"ok": False, "error": f"positions_get failed: {terminal.last_error()}"}
    position = next((row for row in rows if int(row.ticket) == int(ticket)), None)
    if position is None:
        return {"ok": False, "error": "position not found"}
    info = terminal.symbol_info(str(position.symbol))
    if info is None:
        return {"ok": False, "error": "symbol metadata unavailable"}
    try:
        sl = Decimal(str(stop_loss))
        tp = Decimal(str(take_profit))
        tick = Decimal(str(info.trade_tick_size))
    except (InvalidOperation, TypeError, ValueError):
        return {"ok": False, "error": "SL/TP and symbol tick size must be valid decimals"}
    if not sl.is_finite() or not tp.is_finite() or sl < 0 or tp < 0 or tick <= 0:
        return {"ok": False, "error": "SL/TP must be finite and non-negative"}
    if (sl and sl % tick != 0) or (tp and tp % tick != 0):
        return {"ok": False, "error": f"SL/TP must align to broker tick size {tick}"}
    request = {
        "action": terminal.TRADE_ACTION_SLTP,
        "position": int(ticket),
        "symbol": str(position.symbol),
        "sl": float(sl),
        "tp": float(tp),
    }
    check = terminal.order_check(request)
    if check is None or int(check.retcode) not in {0, int(terminal.TRADE_RETCODE_DONE)}:
        return {"ok": False, "error": f"SL/TP order_check refused: {getattr(check, 'retcode', None)}"}
    result = terminal.order_send(request)
    if result is None or result.retcode != terminal.TRADE_RETCODE_DONE:
        return {"ok": False, "error": f"SL/TP modification failed: {getattr(result, 'retcode', None)}"}
    return {"ok": True, "ticket": str(ticket), "sl": str(sl), "tp": str(tp), "retcode": int(result.retcode)}


def history(date_from: int, date_to: int) -> dict:
    """Return historical orders and deals for reconciliation within a bounded time window."""
    terminal = _require_terminal()
    if date_from <= 0 or date_to <= date_from:
        return {"ok": False, "error": "history requires a positive start before end"}
    start = datetime.fromtimestamp(date_from, UTC)
    end = datetime.fromtimestamp(date_to, UTC)
    order_rows = terminal.history_orders_get(start, end)
    deal_rows = terminal.history_deals_get(start, end)
    if order_rows is None or deal_rows is None:
        return {"ok": False, "error": f"history request failed: {terminal.last_error()}"}
    return {
        "ok": True,
        "orders": [{
            "ticket": str(row.ticket),
            "symbol": str(row.symbol),
            "type": int(row.type),
            "state": int(row.state),
            "volume_initial": str(row.volume_initial),
            "volume_current": str(row.volume_current),
            "price_open": str(row.price_open),
            "time_done_msc": int(row.time_done_msc),
        } for row in order_rows],
        "deals": [{
            "ticket": str(row.ticket),
            "order": str(row.order),
            "position_id": str(row.position_id),
            "symbol": str(row.symbol),
            "type": int(row.type),
            "volume": str(row.volume),
            "price": str(row.price),
            "commission": str(row.commission),
            "swap": str(row.swap),
            "profit": str(row.profit),
            "time_msc": int(row.time_msc),
        } for row in deal_rows],
    }


HANDLERS: dict[str, Callable[..., dict]] = {
    "quote": quote,
    "account": account,
    "order": order,
    "symbols": symbols,
    "positions": positions,
    "orders": orders,
    "pending-order": pending_order,
    "cancel-order": cancel_order,
    "close-position": close_position,
    "modify-position": modify_position,
    "history": history,
}


_TERMINAL_LOCK = threading.RLock()


def dispatch(action: str, payload: dict) -> dict:
    """Authenticate the selected account before any MT5 read or trade; serialize terminal access."""
    handler = HANDLERS.get(action)
    if handler is None:
        return {"ok": False, "error": f"unknown action {action!r}"}
    credentials = payload.get("credentials")
    if not isinstance(credentials, dict):
        return {"ok": False, "error": "per-account credentials are required"}
    try:
        with _TERMINAL_LOCK:
            identity = connect(credentials, str(payload.get("environment", "")))
            if action == "quote":
                result = handler(str(payload.get("symbol", "")))
            elif action == "order":
                result = handler(
                    str(payload.get("symbol", "")),
                    str(payload.get("side", "")),
                    str(payload.get("volume", "")),
                    str(payload.get("client_order_id", "")),
                )
            elif action == "pending-order":
                result = handler(
                    str(payload.get("symbol", "")),
                    str(payload.get("side", "")),
                    str(payload.get("order_kind", "")),
                    str(payload.get("volume", "")),
                    str(payload.get("price", "")),
                    str(payload.get("client_order_id", "")),
                )
            elif action in {"cancel-order", "close-position"}:
                result = handler(str(payload.get("ticket", "")))
            elif action == "modify-position":
                result = handler(
                    str(payload.get("ticket", "")),
                    str(payload.get("stop_loss", "0")),
                    str(payload.get("take_profit", "0")),
                )
            elif action == "history":
                result = handler(int(payload.get("date_from", 0)), int(payload.get("date_to", 0)))
            else:
                result = handler()
            if result.get("ok"):
                result["account_login"] = identity["login"]
                result["account_server"] = identity["server"]
            return result
    except Exception as exc:  # noqa: BLE001 - typed refusal, never a fabricated success
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


class Handler(BaseHTTPRequestHandler):
    server_version = "mwasa-mt5-bridge"

    def _reply(self, status: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._reply(400, {"ok": False, "error": "bad content length"})
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            self._reply(413 if length > MAX_BODY_BYTES else 400, {"ok": False, "error": "invalid request body size"})
            return
        raw = self.rfile.read(length)
        if not SECRET:
            self._reply(503, {"ok": False, "error": "bridge secret is not configured"})
            return
        if not verify_request_signature(
            raw,
            self.headers.get("X-Bridge-Timestamp"),
            self.headers.get("X-Bridge-Nonce"),
            self.headers.get("X-Bridge-Signature"),
        ):
            self._reply(401, {"ok": False, "error": "signature, timestamp or nonce"})
            return
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            self._reply(400, {"ok": False, "error": "body was not JSON"})
            return
        if not isinstance(payload, dict):
            self._reply(400, {"ok": False, "error": "body was not an object"})
            return
        self._reply(200, dispatch(self.path.strip("/"), payload))

    def log_message(self, fmt: str, *args: object) -> None:
        # Never log the signature or the body: both can carry account material.
        print(f"bridge: {self.command} {self.path} {args[1] if len(args) > 1 else ''}")


def serve(port: int = PORT) -> None:
    if len(SECRET) < 32:
        raise RuntimeError("BRIDGE_SECRET must contain at least 32 characters before the MT5 bridge starts")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    serve()
