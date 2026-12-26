"""Minimal stand-in for the Deriv WebSocket API, used by the test suite.

It speaks the same request/response shapes the app relies on (req_id echo,
authorize, active_symbols, balance, ticks_history, proposal, buy,
proposal_open_contract), so tests exercise the real client code without
network access.
"""

import asyncio
import json
import threading
from typing import Any

from websockets.asyncio.server import serve

DEMO_TOKEN = "demo-token-1234567890"
LIVE_TOKEN = "live-token-1234567890"
INVALID_TOKEN = "invalid-token-1234567890"

UNSUPPORTED_COMPANIES = {"cfd"}

LANDING_COMPANY_SYMBOLS: dict[str, list[dict[str, Any]]] = {
    "iom": [
        {
            "symbol": "frxEURUSD",
            "display_name": "EUR/USD",
            "market": "forex",
            "market_display_name": "Forex",
            "submarket": "major_pairs",
            "submarket_display_name": "Major Pairs",
            "exchange_is_open": 1,
        },
        {
            "symbol": "stpRNG",
            "display_name": "Range Break 100",
            "market": "synthetic_index",
            "market_display_name": "Synthetic Indices",
            "submarket": "range_break",
            "submarket_display_name": "Range Break Indices",
            "exchange_is_open": 0,
        },
    ],
    "malta": [
        {
            "symbol": "cryETHUSD",
            "display_name": "ETH/USD",
            "market": "cryptocurrency",
            "market_display_name": "Cryptocurrencies",
            "submarket": "crypto",
            "submarket_display_name": "Crypto",
            "exchange_is_open": 1,
        },
        # Same symbol as the default catalogue but closed there: the open entry must win.
        {
            "symbol": "CLOSEDIDX",
            "display_name": "Closed Index (Malta)",
            "market": "indices",
            "market_display_name": "Stock Indices",
            "submarket": "americas",
            "submarket_display_name": "Americas",
            "exchange_is_open": 1,
        },
    ],
}

SYMBOLS: list[dict[str, Any]] = [
    {
        "symbol": "R_100",
        "display_name": "Volatility 100 Index",
        "market": "synthetic_index",
        "market_display_name": "Synthetic Indices",
        "submarket": "random_index",
        "submarket_display_name": "Continuous Indices",
        "exchange_is_open": 1,
    },
    {
        "symbol": "cryBTCUSD",
        "display_name": "BTC/USD",
        "market": "cryptocurrency",
        "market_display_name": "Cryptocurrencies",
        "submarket": "crypto",
        "submarket_display_name": "Crypto",
        "exchange_is_open": 1,
    },
    {
        "symbol": "CLOSEDIDX",
        "display_name": "Closed Index",
        "market": "synthetic_index",
        "market_display_name": "Synthetic Indices",
        "submarket": "random_index",
        "submarket_display_name": "Continuous Indices",
        "exchange_is_open": 0,
    },
]

TICK_COUNT = 1000


class FakeDerivServer:
    def __init__(self, silent: bool = False) -> None:
        self.silent = silent
        self.port: int | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop: asyncio.Event | None = None

    def start(self) -> str:
        ready = threading.Event()

        def run() -> None:
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._stop = asyncio.Event()

            async def main() -> None:
                async with serve(self._handle, "127.0.0.1", 0) as server:
                    self.port = server.sockets[0].getsockname()[1]
                    ready.set()
                    assert self._stop is not None
                    await self._stop.wait()

            self._loop.run_until_complete(main())
            self._loop.close()

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        if not ready.wait(15):
            raise RuntimeError("Fake Deriv server did not start.")
        return f"ws://127.0.0.1:{self.port}/websockets/v3"

    def stop(self) -> None:
        if self._loop is not None and self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
        if self._thread is not None:
            self._thread.join(timeout=10)

    async def _handle(self, socket: Any) -> None:
        async for message in socket:
            if self.silent:
                continue
            request = json.loads(message)
            response = self.respond(request)
            response["req_id"] = request.get("req_id")
            await socket.send(json.dumps(response))

    def respond(self, request: dict[str, Any]) -> dict[str, Any]:
        if "authorize" in request:
            token = str(request["authorize"])
            if token == DEMO_TOKEN:
                return {"authorize": {"loginid": "CR-DEMO", "is_virtual": 1, "currency": "USD"}}
            if token == LIVE_TOKEN:
                return {"authorize": {"loginid": "CR-LIVE", "is_virtual": 0, "currency": "USD"}}
            return {"error": {"code": "InvalidToken", "message": "Invalid token."}}
        if "active_symbols" in request:
            company = str(request.get("landing_company") or "")
            if company in UNSUPPORTED_COMPANIES:
                return {
                    "error": {
                        "code": "InvalidLandingCompany",
                        "message": f"Landing company {company} is not available.",
                    }
                }
            return {"active_symbols": SYMBOLS + LANDING_COMPANY_SYMBOLS.get(company, [])}
        if "balance" in request:
            return {"balance": {"balance": 1000, "currency": "USD"}}
        if "ticks_history" in request:
            count = int(request.get("count", TICK_COUNT))
            prices = [100.0 + index * 0.01 for index in range(count)]
            times = [1_700_000_000 + index for index in range(count)]
            return {"history": {"prices": prices, "times": times}}
        if "proposal" in request:
            amount = float(request.get("amount", 1))
            return {"proposal": {"id": "proposal-1", "ask_price": amount, "payout": amount * 1.25}}
        if "buy" in request:
            return {"buy": {"contract_id": 424242, "buy_price": request.get("price", 1), "payout": 1.25}}
        if "proposal_open_contract" in request:
            return {
                "proposal_open_contract": {
                    "is_sold": 1,
                    "status": "won",
                    "profit": "0.25",
                }
            }
        return {"error": {"code": "UnrecognisedRequest", "message": "Unsupported request."}}
