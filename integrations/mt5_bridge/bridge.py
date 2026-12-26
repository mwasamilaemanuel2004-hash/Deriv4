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


ROUTES = {"quote": lambda b: quote(b["symbol"]), "account": lambda b: account()}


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
