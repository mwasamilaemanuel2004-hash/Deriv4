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
        uri = f"wss://ws.derivws.com/websockets/v3?app_id={settings.deriv_app_id}"
        self._socket = await websockets.connect(uri, open_timeout=10, close_timeout=5)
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
