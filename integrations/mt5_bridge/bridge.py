"""Reference MT5 bridge: run this on the Windows box that has the MetaTrader 5 terminal.

It exposes the three signed endpoints Deriv4 expects (/quote, /account, /order), so the API container never
needs to talk the MT5 protocol. Every request must carry X-Bridge-Signature = HMAC-SHA256(secret, raw body),
with the same secret as MT5_BRIDGE_SECRET on the API side.

    pip install -r requirements.txt
    set BRIDGE_SECRET=...            (must equal MT5_BRIDGE_SECRET)
    set MT5_LOGIN=... MT5_PASSWORD=... MT5_SERVER=...
    set MT5_TERMINAL_PATH=C:\\Program Files\\MetaTrader 5\\terminal64.exe
    python bridge.py                 (listens on 127.0.0.1:8787)

Expose it to the API container only over a private network or an SSH tunnel; never put it on the open
internet. The bridge refuses every request whose signature does not match.
"""

import hashlib
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import MetaTrader5 as mt5

SECRET = os.environ["BRIDGE_SECRET"]
PORT = int(os.environ.get("BRIDGE_PORT", "8787"))

SIDE_BUY = mt5.ORDER_TYPE_BUY


def connect() -> None:
    if not mt5.initialize(
        path=os.environ.get("MT5_TERMINAL_PATH"),
        login=int(os.environ["MT5_LOGIN"]),
        password=os.environ["MT5_PASSWORD"],
        server=os.environ["MT5_SERVER"],
    ):
        raise RuntimeError(f"mt5.initialize failed: {mt5.last_error()}")


def quote(symbol: str) -> dict:
    info = mt5.symbol_info(symbol)
    tick = mt5.symbol_info_tick(symbol)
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
    info = mt5.account_info()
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


def order(symbol: str, side: str, volume: float) -> dict:
    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        return {"ok": False, "error": f"no tick for {symbol}"}
    buy = side.upper() == "BUY"
    request = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": float(volume),
        "type": SIDE_BUY if buy else mt5.ORDER_TYPE_SELL,
        "price": tick.ask if buy else tick.bid,
        "deviation": 20,
        "magic": 4404,
        "comment": "deriv4",
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }
    result = mt5.order_send(request)
    if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
        return {"ok": False, "error": f"retcode {getattr(result, 'retcode', None)}"}
    return {
        "ok": True,
        "ticket": result.order,
        "price": result.price,
        "volume": result.volume,
    }


def health() -> dict:
    """Heartbeat: is the terminal attached and logged in *right now*, not merely reachable?"""
    info = mt5.account_info()
    terminal = mt5.terminal_info()
    if info is None or terminal is None:
        return {"ok": False, "error": f"terminal not attached: {mt5.last_error()}", "connected": False}
    return {
        "ok": True,
        "connected": bool(terminal.connected),
        "trade_allowed": bool(terminal.trade_allowed),
        "login": info.login,
        "server": info.server,
        "currency": info.currency,
        "balance": info.balance,
        "equity": info.equity,
        "margin_free": info.margin_free,
        "time": info.time,
    }


def positions() -> dict:
    rows = mt5.positions_get()
    if rows is None:
        return {"ok": False, "error": f"positions_get failed: {mt5.last_error()}"}
    return {
        "ok": True,
        "positions": [
            {
                "ticket": row.ticket,
                "symbol": row.symbol,
                "type": "BUY" if row.type == mt5.POSITION_TYPE_BUY else "SELL",
                "volume": row.volume,
                "price_open": row.price_open,
                "price_current": row.price_current,
                "profit": row.profit,
                "magic": row.magic,
            }
            for row in rows
        ],
    }


def history(days: int = 7) -> dict:
    """Closed deals only; the API side reconciles against these, so a missing answer must not look empty."""
    import time

    to_time = int(time.time())
    from_time = to_time - max(1, int(days)) * 86400
    deals = mt5.history_deals_get(from_time, to_time)
    if deals is None:
        return {"ok": False, "error": f"history_deals_get failed: {mt5.last_error()}"}
    return {
        "ok": True,
        "deals": [
            {
                "ticket": deal.ticket,
                "order": deal.order,
                "position_id": deal.position_id,
                "symbol": deal.symbol,
                "type": deal.type,
                "volume": deal.volume,
                "price": deal.price,
                "profit": deal.profit,
                "commission": deal.commission,
                "time": deal.time,
                "comment": deal.comment,
            }
            for deal in deals
        ],
    }


ROUTES = {
    "quote": lambda b: quote(b["symbol"]),
    "account": lambda b: account(),
    "health": lambda b: health(),
    "positions": lambda b: positions(),
    "history": lambda b: history(b.get("days", 7)),
}


def handle(action: str, body: dict) -> dict:
    if action == "order":
        return order(body["symbol"], body["side"], body["volume"])
    route = ROUTES.get(action)
    return route(body) if route else {"ok": False, "error": f"unknown action {action}"}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802 - http.server API
        raw = self.rfile.read(int(self.headers.get("Content-Length", "0")) or 0)
        expected = hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, self.headers.get("X-Bridge-Signature", "")):
            return self._send(401, {"ok": False, "error": "bad signature"})
        action = self.path.strip("/")
        try:
            payload = handle(action, json.loads(raw or b"{}"))
        except (KeyError, ValueError) as exc:
            payload = {"ok": False, "error": f"bad request: {exc}"}
        self._send(200, payload)

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


if __name__ == "__main__":
    connect()
    print(f"MT5 bridge listening on 127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
