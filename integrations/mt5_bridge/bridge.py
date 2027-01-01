"""Reference MT5 bridge: run this on the Windows box that has the MetaTrader 5 terminal.

It exposes the three signed endpoints the API expects (/quote, /account, /order). Every request must carry
X-Bridge-Signature = HMAC-SHA256(secret, raw body), compared as bytes: ``hmac.compare_digest`` raises
TypeError when given a non-ASCII ``str``, and an authentication check that can raise is not an
authentication check. None of the MT5 calls run until the signature passes.

    pip install -r requirements.txt
    set BRIDGE_SECRET=...  (must equal MT5_BRIDGE_SECRET on the API side)
    python bridge.py
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from decimal import Decimal, InvalidOperation
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

try:  # the bridge runs where MT5 exists; the module must stay importable elsewhere for tests
    import MetaTrader5 as mt5
except ImportError:  # pragma: no cover - exercised implicitly on non-Windows hosts
    mt5 = None  # type: ignore[assignment]

SECRET = os.environ.get("BRIDGE_SECRET", "")
PORT = int(os.environ.get("BRIDGE_PORT", "8787"))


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


def expected_signature(raw: bytes) -> str:
    return hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()


def _require_terminal() -> Any:
    if mt5 is None:
        raise RuntimeError("MetaTrader5 is not installed on this host")
    return mt5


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
        "contract_size": str(row.trade_contract_size),
        "volume_min": str(row.volume_min),
        "volume_max": str(row.volume_max),
        "volume_step": str(row.volume_step),
        "currency_base": str(row.currency_base),
        "currency_profit": str(row.currency_profit),
        "currency_margin": str(row.currency_margin),
        "trade_stops_level": int(row.trade_stops_level),
        "filling_mode": int(row.filling_mode),
    } for row in rows]}


def positions() -> dict:
    terminal = _require_terminal()
    rows = terminal.positions_get()
    if rows is None:
        return {"ok": False, "error": f"positions_get failed: {terminal.last_error()}"}
    return {"ok": True, "positions": [{
        "ticket": str(row.ticket),
        "symbol": str(row.symbol),
        "type": int(row.type),
        "volume": str(row.volume),
        "price_open": str(row.price_open),
        "price_current": str(row.price_current),
        "sl": str(row.sl),
        "tp": str(row.tp),
        "profit": str(row.profit),
        "swap": str(row.swap),
        "time_msc": int(row.time_msc),
    } for row in rows]}


def orders() -> dict:
    terminal = _require_terminal()
    rows = terminal.orders_get()
    if rows is None:
        return {"ok": False, "error": f"orders_get failed: {terminal.last_error()}"}
    return {"ok": True, "orders": [{
        "ticket": str(row.ticket),
        "symbol": str(row.symbol),
        "type": int(row.type),
        "volume_initial": str(row.volume_initial),
        "volume_current": str(row.volume_current),
        "price_open": str(row.price_open),
        "sl": str(row.sl),
        "tp": str(row.tp),
        "state": int(row.state),
        "time_setup_msc": int(row.time_setup_msc),
    } for row in rows]}


def order(symbol: str, side: str, volume: str) -> dict:
    """Pre-check and submit one market order without rounding the requested lots."""
    terminal = _require_terminal()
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
    price = tick.ask if side == "BUY" else tick.bid
    request = {
        "action": terminal.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": float(lots),
        "type": order_type,
        "price": price,
        "deviation": 20,
        "type_time": terminal.ORDER_TIME_GTC,
        "type_filling": terminal.ORDER_FILLING_IOC,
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


HANDLERS: dict[str, Callable[..., dict]] = {
    "quote": quote, "account": account, "order": order,
    "symbols": symbols, "positions": positions, "orders": orders,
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
                    str(payload.get("symbol", "")), str(payload.get("side", "")), str(payload.get("volume", ""))
                )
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
        raw = self.rfile.read(length) if length else b""
        if not SECRET:
            self._reply(503, {"ok": False, "error": "bridge secret is not configured"})
            return
        if not signature_matches(expected_signature(raw), self.headers.get("X-Bridge-Signature")):
            self._reply(401, {"ok": False, "error": "signature"})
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
    if not SECRET:
        raise RuntimeError("BRIDGE_SECRET must be set before the MT5 bridge starts")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    serve()
