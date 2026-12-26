import itertools
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import websockets
from websockets.asyncio.client import ClientConnection
from websockets.exceptions import InvalidStatus

from app.config import settings
from app.deriv_requests import ticks_history_candles, ticks_history_ticks
from app.research.series import Candle, CandleSeries


class DerivAPIError(Exception):
    pass


def _handshake_failure(exc: InvalidStatus) -> str:
    """Name the edge response instead of guessing at network or credentials.

    A 5xx from the WebSocket host is a provider-side failure: the TCP and TLS
    layers succeeded, so telling the operator to check their network or app id
    would send them in the wrong direction.
    """

    response = exc.response
    ray = response.headers.get("cf-ray", "absent")
    return (
        f"Deriv rejected the WebSocket handshake with HTTP {response.status_code} "
        f"(cloudflare cf-ray {ray}). The TCP and TLS layers succeeded, so this is a "
        "provider or edge failure, not a network or app id problem."
    )


class DerivConnection:
    def __init__(self) -> None:
        self._request_ids = itertools.count(1)
        self._socket: ClientConnection | None = None

    async def __aenter__(self) -> "DerivConnection":
        uri = f"{settings.deriv_ws_url}?app_id={settings.deriv_app_id}"
        try:
            self._socket = await websockets.connect(uri, open_timeout=10, close_timeout=5)
        except InvalidStatus as exc:
            raise DerivAPIError(_handshake_failure(exc)) from exc
        except (OSError, TimeoutError, websockets.WebSocketException) as exc:
            raise DerivAPIError(
                f"Could not reach {settings.deriv_ws_url}: {type(exc).__name__}: {exc}. "
                "This is a network or DNS failure before the provider answered."
            ) from exc
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._socket is not None:
            await self._socket.close()

    async def call(self, request: dict[str, Any]) -> dict[str, Any]:
        if self._socket is None:
            raise RuntimeError("Deriv WebSocket connection is not open.")
        req_id = next(self._request_ids)
        await self._socket.send(json.dumps({**request, "req_id": req_id}))
        while True:
            response = json.loads(await self._socket.recv())
            if response.get("req_id") == req_id:
                break
        if error := response.get("error"):
            raise DerivAPIError(error.get("message", "Deriv API request failed."))
        return response

    async def authorize(self, token: str) -> dict[str, Any]:
        response = await self.call({"authorize": token})
        return response["authorize"]

    async def active_symbols(self, landing_company: str = "svg") -> list[dict[str, Any]]:
        response = await self.call({"active_symbols": "brief", "landing_company": landing_company})
        return response.get("active_symbols", [])

    async def ticks_history(
        self,
        symbol: str,
        count: int = 500,
    ) -> list[tuple[int, float]]:
        response = await self.call(ticks_history_ticks(symbol, count=count))
        history = response.get("history", {})
        prices = history.get("prices", [])
        times = history.get("times", [])
        return [(int(timestamp), float(price)) for timestamp, price in zip(times, prices, strict=False)]

    async def candles(
        self,
        symbol: str,
        *,
        granularity: int = 60,
        count: int = 500,
        division: str = "synthetic",
    ) -> CandleSeries:
        """OHLC candles, validated by the same ``CandleSeries`` the studies use.

        Deriv returns ``candles`` as ``[epoch, open, high, low, close]`` with no volume,
        so volume is recorded as ``0.0`` rather than invented.
        """
        response = await self.call(ticks_history_candles(symbol, granularity=granularity, count=count))
        rows = response.get("candles") or []
        if not rows:
            raise DerivAPIError(f"Deriv returned no candles for {symbol} at {granularity}s")
        candles = tuple(
            Candle(
                start=float(row[0]),
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=0.0,
            )
            for row in rows
        )
        return CandleSeries(
            symbol=symbol,
            division=division,
            source="deriv.ticks_history.candles",
            timeframe=f"{granularity}s",
            interval_seconds=float(granularity),
            candles=candles,
        )


@asynccontextmanager
async def authorized_connection(token: str) -> AsyncIterator[tuple[DerivConnection, dict[str, Any]]]:
    try:
        async with DerivConnection() as connection:
            authorize = await connection.authorize(token)
            yield connection, authorize
    except DerivAPIError:
        raise
    except (OSError, TimeoutError, websockets.WebSocketException, json.JSONDecodeError) as exc:
        raise DerivAPIError(
            f"Deriv session failed: {type(exc).__name__}: {exc}. "
            "The handshake succeeded earlier, so check the account token and the app id."
        ) from exc
