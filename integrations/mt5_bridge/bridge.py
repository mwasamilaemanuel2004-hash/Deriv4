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


def connect() -> None:
    terminal = _require_terminal()
    if not terminal.initialize(
        path=os.environ.get("MT5_TERMINAL_PATH"),
        login=int(os.environ["MT5_LOGIN"]),
        password=os.environ["MT5_PASSWORD"],
        server=os.environ["MT5_SERVER"],
    ):
        raise RuntimeError(f"mt5.initialize failed: {terminal.last_error()}")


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
    }


def order(symbol: str, side: str, volume: str) -> dict:
    """Market order by volume in lots, kept as a decimal string on the way in."""
    terminal = _require_terminal()
    tick = terminal.symbol_info_tick(symbol)
    if tick is None:
        return {"ok": False, "error": f"symbol {symbol} unavailable"}
    order_type = terminal.ORDER_TYPE_BUY if side.upper() == "BUY" else terminal.ORDER_TYPE_SELL
    price = tick.ask if side.upper() == "BUY" else tick.bid
    result = terminal.order_send(
        {
            "action": terminal.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": float(volume),
            "type": order_type,
            "price": price,
            "deviation": 20,
            "type_time": terminal.ORDER_TIME_GTC,
            "type_filling": terminal.ORDER_FILLING_IOC,
        }
    )
    if result is None or result.retcode != terminal.TRADE_RETCODE_DONE:
        return {"ok": False, "error": f"order_send failed: {getattr(result, 'retcode', None)}"}
    return {
        "ok": True,
        "ticket": result.order,
        "price": result.price,
        "volume": volume,
        "comment": result.comment,
    }


HANDLERS: dict[str, Callable[..., dict]] = {"quote": quote, "account": account, "order": order}


def dispatch(action: str, payload: dict) -> dict:
    """Route a verified request. Kept separate so tests can assert it is never reached unsigned."""
    handler = HANDLERS.get(action)
    if handler is None:
        return {"ok": False, "error": f"unknown action {action!r}"}
    if action == "quote":
        return handler(str(payload.get("symbol", "")))
    if action == "order":
        return handler(
            str(payload.get("symbol", "")), str(payload.get("side", "")), str(payload.get("volume", ""))
        )
    return handler()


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
    connect()
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    serve()
