"""Tiny threaded HTTP server standing in for a public venue API (Binance today)."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

TICKER = {
    "symbol": "BTCUSDT",
    "priceChange": "120.5",
    "priceChangePercent": "2.145",
    "highPrice": "5900.10",
    "lowPrice": "5500.02",
    "quoteVolume": "1234567.89",
    "lastPrice": "5730.42",
}

EXCHANGE_INFO = {
    "symbols": [
        {"symbol": "BTCUSDT", "status": "TRADING"},
        {"symbol": "ETHUSDT", "status": "TRADING"},
        {"symbol": "DELISTEDUSDT", "status": "BREAK"},
    ]
}


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 - http.server API
        if self.path.startswith("/api/v3/ticker/24hr"):
            symbol = parse_qs(urlparse(self.path).query).get("symbol", [""])[0]
            if symbol not in {"BTCUSDT", "ETHUSDT"}:
                self._send(400, {"code": -1121, "msg": "Invalid symbol."})
            else:
                self._send(200, TICKER)
        elif self.path.startswith("/api/v3/exchangeInfo"):
            self._send(200, EXCHANGE_INFO)
        elif self.path == "/ok":
            self._send(200, {"ok": True})
        elif self.path == "/auth":
            self._send(401, {"error": "auth"})
        elif self.path == "/denied":
            self._send(403, {"error": "denied"})
        elif self.path == "/blocked":
            self._send(451, {"error": "region"})
        elif self.path == "/broken":
            self._send(200, {"nothing": "useful"})
        else:
            self._send(404, {"error": "not found"})

    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # keep pytest output clean
        return


class FakeVenue:
    def __init__(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "FakeVenue":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
