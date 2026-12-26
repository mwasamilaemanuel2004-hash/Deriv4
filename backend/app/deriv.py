import asyncio
import itertools
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import websockets
from websockets.asyncio.client import ClientConnection

from app.config import settings


class DerivAPIError(Exception):
    pass


class DerivConnection:
    def __init__(self) -> None:
        self._request_ids = itertools.count(1)
        self._socket: ClientConnection | None = None

    async def __aenter__(self) -> "DerivConnection":
        uri = f"{settings.deriv_ws_url}?app_id={settings.deriv_app_id}"
        try:
            self._socket = await websockets.connect(uri, open_timeout=10, close_timeout=5)
        except (OSError, TimeoutError, websockets.WebSocketException) as exc:
            raise DerivAPIError("Could not connect to Deriv. Check network access and the app ID.") from exc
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
            try:
                raw = await asyncio.wait_for(
                    self._socket.recv(), timeout=settings.deriv_request_timeout
                )
            except TimeoutError as exc:
                raise DerivAPIError("Deriv did not answer in time. Try again.") from exc
            except websockets.ConnectionClosed as exc:
                raise DerivAPIError("The Deriv connection closed before answering.") from exc
            response = json.loads(raw)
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
        response = await self.call(
            {
                "ticks_history": symbol,
                "end": "latest",
                "count": count,
                "style": "ticks",
            }
        )
        history = response.get("history", {})
        prices = history.get("prices", [])
        times = history.get("times", [])
        return [
            (int(timestamp), float(price))
            for timestamp, price in zip(times, prices)
        ]


@asynccontextmanager
async def authorized_connection(token: str) -> AsyncIterator[tuple[DerivConnection, dict[str, Any]]]:
    try:
        async with DerivConnection() as connection:
            authorize = await connection.authorize(token)
            yield connection, authorize
    except DerivAPIError:
        raise
    except (OSError, TimeoutError, websockets.WebSocketException, json.JSONDecodeError) as exc:
        raise DerivAPIError("Could not connect to Deriv. Check the app ID and try again.") from exc
