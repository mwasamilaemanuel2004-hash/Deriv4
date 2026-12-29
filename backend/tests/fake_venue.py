"""Threaded HTTP servers standing in for the venue APIs.

Binance checks the HMAC signature the client sends, and OANDA checks the bearer token, so a broken signing
path fails the test instead of passing silently.
"""

import base64
import hashlib
import hmac
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

BINANCE_KEY = "test-key"
BYBIT_KEY = "bybit-test-key"
BYBIT_SECRET = "bybit-test-secret"
BRIDGE_SECRET = "bridge-test-secret"
BINANCE_SECRET = "test-secret"
OANDA_TOKEN = "oanda-test-token"
OKX_KEY = "okx-test-key"
OKX_SECRET = "okx-test-secret"
OKX_PASSPHRASE = "okx-test-passphrase"
KRAKEN_KEY = "kraken-test-key"
KRAKEN_PRIVATE = base64.b64encode(b"kraken-test-private-secret-32b").decode()
OANDA_ACCOUNT = "101-001-1234567-001"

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
        {
            "symbol": "BTCUSDT",
            "status": "TRADING",
            "baseAsset": "BTC",
            "quoteAsset": "USDT",
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.01000000", "minPrice": "0.01000000"},
                {
                    "filterType": "LOT_SIZE",
                    "stepSize": "0.00001000",
                    "minQty": "0.00001000",
                    "maxQty": "9000.00000000",
                },
                {"filterType": "NOTIONAL", "minNotional": "5.00000000"},
            ],
        },
        {
            "symbol": "ETHUSDT",
            "status": "TRADING",
            "baseAsset": "ETH",
            "quoteAsset": "USDT",
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.01000000"},
                {"filterType": "LOT_SIZE", "stepSize": "0.00010000", "minQty": "0.00010000"},
                {"filterType": "NOTIONAL", "minNotional": "5.00000000"},
            ],
        },
        {"symbol": "DELISTEDUSDT", "status": "BREAK", "filters": []},
    ]
}

ACCOUNT = {
    "makerCommission": 10,
    "accountType": "SPOT",
    "canTrade": True,
    "balances": [
        {"asset": "BTC", "free": "0.10000000", "locked": "0.00000000"},
        {"asset": "USDT", "free": "1000.00000000", "locked": "0.00000000"},
        {"asset": "ZERO", "free": "0.00000000", "locked": "0.00000000"},
    ],
}

ORDER_FILLED = {
    "symbol": "BTCUSDT",
    "orderId": 987654,
    "status": "FILLED",
    "executedQty": "0.00100000",
    "cummulativeQuoteQty": "50.00000000",
    "fills": [{"price": "50000.00000000", "qty": "0.00100000"}],
}

OANDA_SUMMARY = {
    "account": {
        "id": OANDA_ACCOUNT,
        "currency": "USD",
        "balance": "10000.0000",
        "NAV": "10000.0000",
        "unrealizedPL": "0.0000",
        "openTradeCount": "0",
    }
}

OANDA_PRICING = {
    "prices": [
        {
            "instrument": "EUR_USD",
            "bids": [{"price": "1.10000"}],
            "asks": [{"price": "1.10020"}],
            "closeoutBid": "1.09990",
            "closeoutAsk": "1.10030",
            "time": "2026-12-26T12:00:00.000000000Z",
        }
    ]
}

OANDA_FILLED = {
    "orderFillTransaction": {
        "id": "6371",
        "price": "1.10020",
        "tradeOpened": {"tradeID": "6372"},
    }
}


class _Handler(BaseHTTPRequestHandler):
    expected_secret = BINANCE_SECRET
    expected_key = BINANCE_KEY
    expected_token = OANDA_TOKEN

    def do_GET(self):  # noqa: N802 - http.server API
        parsed = urlparse(self.path)
        path, query = parsed.path, parse_qs(parsed.query)

        if path == "/v5/market/time":
            return self._send(200, {"retCode": 0, "retMsg": "OK", "result": {"timeSecond": "1730000000"}})
        if path == "/v5/account/wallet-balance":
            if not self._bybit_signed("GET", parsed.query, b""):
                return self._send(401, {"retCode": 10003, "retMsg": "invalid signature"})
            return self._send(
                200,
                {
                    "retCode": 0,
                    "retMsg": "OK",
                    "result": {
                        "list": [
                            {
                                "accountType": "UNIFIED",
                                "coin": [
                                    {"coin": "USDT", "walletBalance": "250.5", "equity": "250.5"},
                                    {"coin": "BTC", "walletBalance": "0", "equity": "0"},
                                ],
                            }
                        ]
                    },
                },
            )
        if path == "/api/v3/order":
            if not self._binance_signed(parsed.query):
                return self._send(401, {"code": -1022, "msg": "bad signature"})
            order_id = parse_qs(parsed.query).get("orderId", [""])[0]
            if order_id == "987654":
                return self._send(200, {**ORDER_FILLED, "status": "FILLED"})
            if order_id == "open-1":
                return self._send(200, {**ORDER_FILLED, "status": "NEW", "orderId": 111})
            return self._send(400, {"code": -2013, "msg": "Order does not exist."})
        if path == "/v5/order/history":
            if not self._bybit_signed("GET", parsed.query, b""):
                return self._send(401, {"retCode": 10003, "retMsg": "invalid signature"})
            order_id = parse_qs(parsed.query).get("orderId", [""])[0]
            if order_id != "bybit-order-1":
                return self._send(200, {"retCode": 0, "result": {"list": []}})
            return self._send(
                200,
                {"retCode": 0, "result": {"list": [{"orderId": "bybit-order-1", "orderStatus": "Filled"}]}},
            )
        if path == "/api/v5/trade/order":
            if not self._okx_signed("GET", parsed.path + ("?" + parsed.query if parsed.query else ""), ""):
                return self._send(401, {"code": "50113", "msg": "Invalid OK-ACCESS-SIGN"})
            query_map = parse_qs(parsed.query)
            if query_map.get("ordId", [""])[0] != "okx-order-1":
                return self._send(200, {"code": "0", "msg": "", "data": []})
            return self._send(
                200, {"code": "0", "msg": "", "data": [{"ordId": "okx-order-1", "state": "filled"}]}
            )
        if path == "/v5/order/realtime":
            if not self._bybit_signed("GET", parsed.query, b""):
                return self._send(401, {"retCode": 10003, "retMsg": "invalid signature"})
            return self._send(200, {"retCode": 0, "retMsg": "OK", "result": {"list": []}})
        if path == "/api/v5/market/ticker":
            if query.get("instId", [""])[0] != "BTC-USDT":
                return self._send(200, {"code": "51001", "msg": "Instrument ID does not exist"})
            return self._send(200, {"code": "0", "msg": "", "data": [{"instId": "BTC-USDT",
                                                                     "last": "50000"}]})
        if path == "/api/v5/account/balance":
            if not self._okx_signed("GET", parsed.path + ("?" + parsed.query if parsed.query else ""), ""):
                return self._send(401, {"code": "50113", "msg": "Invalid OK-ACCESS-SIGN"})
            return self._send(
                200,
                {
                    "code": "0",
                    "msg": "",
                    "data": [
                        {
                            "totalEq": "1250.5",
                            "details": [
                                {"ccy": "USDT", "availBal": "1200", "eq": "1250.5"},
                                {"ccy": "BTC", "availBal": "0.001", "eq": "0.001"},
                            ],
                        }
                    ],
                },
            )
        if path == "/api/v5/trade/orders-pending":
            if not self._okx_signed("GET", parsed.path + ("?" + parsed.query if parsed.query else ""), ""):
                return self._send(401, {"code": "50113", "msg": "Invalid OK-ACCESS-SIGN"})
            return self._send(200, {"code": "0", "msg": "", "data": []})

        if path == "/0/public/Ticker":
            if query.get("pair", [""])[0] != "XBTUSDT":
                return self._send(200, {"error": ["EQuery:Unknown asset pair"], "result": {}})
            return self._send(
                200,
                {"error": [], "result": {"XXBTZUSD": {"c": ["50000.0", "0.01"], "a": ["50001.0"]}}},
            )

        if path == "/api/v3/time":
            return self._send(200, {"serverTime": 1730000000000})
        if path == "/api/v3/ping":
            return self._send(200, {})
        if path.startswith("/api/v3/ticker/24hr"):
            symbol = query.get("symbol", [""])[0]
            if symbol not in {"BTCUSDT", "ETHUSDT"}:
                return self._send(400, {"code": -1121, "msg": "Invalid symbol."})
            return self._send(200, TICKER)
        if path == "/api/v3/exchangeInfo":
            return self._send(200, EXCHANGE_INFO)
        if path == "/api/v3/account":
            if not self._binance_signed(parsed.query):
                return self._send(401, {"code": -1022, "msg": "Signature for this request is not valid."})
            return self._send(200, ACCOUNT)
        if path == "/api/v3/openOrders":
            if not self._binance_signed(parsed.query):
                return self._send(401, {"code": -1022, "msg": "bad signature"})
            return self._send(200, [])

        if path.endswith("/summary"):
            if not self._oanda_authed():
                return self._send(401, {"errorMessage": "bad token"})
            return self._send(200, OANDA_SUMMARY)
        if path.endswith("/pricing"):
            if not self._oanda_authed():
                return self._send(401, {"errorMessage": "bad token"})
            return self._send(200, OANDA_PRICING)
        if path.endswith("/openTrades"):
            if not self._oanda_authed():
                return self._send(401, {"errorMessage": "bad token"})
            return self._send(200, {"trades": []})

        if path == "/ok":
            return self._send(200, {"ok": True})
        if path == "/denied":
            return self._send(403, {"error": "denied"})
        if path == "/blocked":
            return self._send(451, {"error": "region"})
        if path == "/auth":
            return self._send(401, {"error": "auth"})
        if path == "/broken":
            return self._send(200, {"nothing": "useful"})
        return self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802 - http.server API
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body: Any = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            body = {}

        if parsed.path == "/api/v3/order":
            if not self._binance_signed(parsed.query):
                return self._send(401, {"code": -1022, "msg": "Signature for this request is not valid."})
            params = parse_qs(parsed.query)
            if params.get("type", [""])[0] != "MARKET":
                return self._send(400, {"code": -1106, "msg": "unsupported order type"})
            if "quoteOrderQty" not in params:
                return self._send(400, {"code": -1106, "msg": "quoteOrderQty required"})
            return self._send(200, ORDER_FILLED)

        if parsed.path == "/v5/order/create":
            if not self._bybit_signed("POST", "", raw):
                return self._send(401, {"retCode": 10003, "retMsg": "invalid signature"})
            if body.get("category") != "spot" or body.get("orderType") != "Market":
                return self._send(
                    200, {"retCode": 10001, "retMsg": "unsupported order", "result": {}}
                )
            return self._send(
                200,
                {
                    "retCode": 0,
                    "retMsg": "OK",
                    "result": {"orderId": "bybit-order-1", "orderLinkId": "deriv4-1"},
                },
            )

        if parsed.path == "/api/v5/trade/order":
            if not self._okx_signed("POST", parsed.path, raw.decode()):
                return self._send(401, {"code": "50113", "msg": "Invalid OK-ACCESS-SIGN"})
            if body.get("ordType") != "market" or body.get("tdMode") != "cash":
                return self._send(200, {"code": "0", "data": [{"sCode": "51000", "sMsg": "bad order"}]})
            self.server.last_order = body  # tests assert on the sizing
            return self._send(
                200, {"code": "0", "msg": "", "data": [{"ordId": "okx-order-1", "sCode": "0", "sMsg": ""}]}
            )

        if parsed.path in {"/0/private/Balance", "/0/private/AddOrder", "/0/private/OpenOrders"}:
            if not self._kraken_signed(parsed.path, raw.decode()):
                return self._send(200, {"error": ["EAPI:Invalid key"], "result": {}})
            if parsed.path == "/0/private/Balance":
                return self._send(200, {"error": [], "result": {"ZUSD": "1000.0000", "XXBT": "0.01000000"}})
            if parsed.path == "/0/private/OpenOrders":
                return self._send(200, {"error": [], "result": {"open": {}}})
            params = parse_qs(raw.decode())
            if params.get("ordertype", [""])[0] != "market":
                return self._send(200, {"error": ["EGeneral:Invalid arguments"], "result": {}})
            self.server.last_order = {key: value[0] for key, value in params.items()}
            return self._send(
                200,
                {"error": [], "result": {"txid": ["KRAKEN-ORDER-1"], "descr": {"order": "buy 0.001 XBTUSDT"}}},
            )

        if parsed.path.endswith("/orders"):
            if not self._oanda_authed():
                return self._send(401, {"errorMessage": "bad token"})
            order = (body or {}).get("order") or {}
            if order.get("units") in (None, "0"):
                return self._send(400, {"errorMessage": "units required"})
            return self._send(201, OANDA_FILLED)

        return self._send(404, {"error": "not found"})

    def _binance_signed(self, raw_query: str) -> bool:
        if self.headers.get("X-MBX-APIKEY") != self.expected_key:
            return False
        if "&signature=" not in raw_query:
            return False
        payload, signature = raw_query.rsplit("&signature=", 1)
        expected = hmac.new(
            self.expected_secret.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature)

    def _bybit_signed(self, method: str, query: str, raw: bytes) -> bool:
        if self.headers.get("X-BAPI-API-KEY") != BYBIT_KEY:
            return False
        timestamp = self.headers.get("X-BAPI-TIMESTAMP", "")
        recv_window = self.headers.get("X-BAPI-RECV-WINDOW", "")
        signature = self.headers.get("X-BAPI-SIGN", "")
        if not timestamp or not recv_window or not signature:
            return False
        payload = query if method == "GET" else raw.decode()
        expected = hmac.new(
            BYBIT_SECRET.encode(),
            f"{timestamp}{BYBIT_KEY}{recv_window}{payload}".encode(),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature)

    def _okx_signed(self, method: str, request_path: str, body: str) -> bool:
        if self.headers.get("OK-ACCESS-KEY") != OKX_KEY:
            return False
        if self.headers.get("OK-ACCESS-PASSPHRASE") != OKX_PASSPHRASE:
            return False
        timestamp = self.headers.get("OK-ACCESS-TIMESTAMP", "")
        signature = self.headers.get("OK-ACCESS-SIGN", "")
        if not timestamp or not signature:
            return False
        expected = base64.b64encode(
            hmac.new(
                OKX_SECRET.encode(), f"{timestamp}{method.upper()}{request_path}{body}".encode(),
                hashlib.sha256,
            ).digest()
        ).decode()
        return hmac.compare_digest(expected, signature)

    def _kraken_signed(self, path: str, postdata: str) -> bool:
        if self.headers.get("API-Key") != KRAKEN_KEY:
            return False
        signature = self.headers.get("API-Sign", "")
        if not signature:
            return False
        expected = base64.b64encode(
            hmac.new(
                base64.b64decode(KRAKEN_PRIVATE),
                path.encode() + hashlib.sha256(postdata.encode()).digest(),
                hashlib.sha512,
            ).digest()
        ).decode()
        return hmac.compare_digest(expected, signature)

    def _oanda_authed(self) -> bool:
        return self.headers.get("Authorization") == f"Bearer {self.expected_token}"

    def _send(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):  # keep pytest output clean
        return


class FakeVenue:
    """Serves both Binance-style and OANDA-style paths on one port."""

    def __init__(self, secret: str = BINANCE_SECRET) -> None:
        handler = type("BoundHandler", (_Handler,), {"expected_secret": secret})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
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


class _BridgeHandler(BaseHTTPRequestHandler):
    """Stands in for integrations/mt5_bridge: same HMAC-over-body contract."""

    expected_secret = BRIDGE_SECRET

    def do_POST(self):  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        signature = self.headers.get("X-Bridge-Signature", "")
        expected = hmac.new(self.expected_secret.encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return self._send(401, {"ok": False, "error": "bad signature"})

        body = json.loads(raw or b"{}")
        action = urlparse(self.path).path.strip("/")
        if action == "account":
            return self._send(
                200,
                {
                    "ok": True,
                    "login": 51234567,
                    "server": "Exness-Demo",
                    "balance": 10000.0,
                    "equity": 10000.0,
                    "currency": "USD",
                },
            )
        if action == "quote":
            if body.get("symbol") != "EURUSD":
                return self._send(200, {"ok": False, "error": "unknown symbol"})
            return self._send(
                200,
                {"ok": True, "symbol": "EURUSD", "bid": 1.1, "ask": 1.1002, "contract_size": 100000,
                 "digits": 5},
            )
        if action == "order":
            if body.get("side") not in {"BUY", "SELL"} or not body.get("volume"):
                return self._send(200, {"ok": False, "error": "bad order"})
            return self._send(
                200,
                {"ok": True, "ticket": 987654, "price": 1.1002, "volume": body["volume"],
                 "comment": "deriv4"},
            )
        return self._send(404, {"ok": False, "error": "unknown action"})

    def _send(self, status: int, payload: Any) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


class FakeBridge:
    def __init__(self, secret: str = BRIDGE_SECRET) -> None:
        handler = type("BoundBridgeHandler", (_BridgeHandler,), {"expected_secret": secret})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "FakeBridge":
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
