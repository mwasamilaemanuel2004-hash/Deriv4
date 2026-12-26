"""Tests for the Deriv WebSocket client: timeouts, errors and parsing."""

import asyncio

import pytest

from app.config import settings
from app.deriv import DerivAPIError, DerivConnection, authorized_connection
from fake_deriv import DEMO_TOKEN, FakeDerivServer, INVALID_TOKEN


def test_connection_failure_is_reported_as_deriv_error(monkeypatch):
    monkeypatch.setattr(settings, "deriv_ws_url", "ws://127.0.0.1:1/websockets/v3")

    async def scenario() -> None:
        with pytest.raises(DerivAPIError):
            async with DerivConnection():
                pass

    asyncio.run(scenario())


def test_silent_server_raises_timeout_error(monkeypatch):
    server = FakeDerivServer(silent=True)
    url = server.start()
    monkeypatch.setattr(settings, "deriv_ws_url", url)
    monkeypatch.setattr(settings, "deriv_request_timeout", 0.3)

    async def scenario() -> None:
        with pytest.raises(DerivAPIError, match="did not answer in time"):
            async with authorized_connection(DEMO_TOKEN):
                pass

    try:
        asyncio.run(scenario())
    finally:
        server.stop()


def test_invalid_token_raises_deriv_error():
    async def scenario() -> None:
        with pytest.raises(DerivAPIError, match="Invalid token"):
            async with authorized_connection(INVALID_TOKEN):
                pass

    asyncio.run(scenario())


def test_ticks_history_returns_timestamped_prices():
    async def scenario() -> list[tuple[int, float]]:
        async with authorized_connection(DEMO_TOKEN) as (connection, authorize):
            assert authorize["loginid"] == "CR-DEMO"
            return await connection.ticks_history("R_100", 25)

    ticks = asyncio.run(scenario())
    assert len(ticks) == 25
    assert all(isinstance(timestamp, int) and isinstance(price, float) for timestamp, price in ticks)
    assert ticks == sorted(ticks)


def test_active_symbols_and_balance_round_trip():
    async def scenario() -> tuple[list[dict], float]:
        async with authorized_connection(DEMO_TOKEN) as (connection, _):
            symbols = await connection.active_symbols()
            balance = await connection.call({"balance": 1})
            return symbols, balance["balance"]["balance"]

    symbols, balance = asyncio.run(scenario())
    assert {symbol["symbol"] for symbol in symbols} == {"R_100", "cryBTCUSD", "CLOSEDIDX"}
    assert balance == 1000


def test_deriv_error_is_wrapped_for_unknown_requests():
    async def scenario() -> None:
        async with authorized_connection(DEMO_TOKEN) as (connection, _):
            with pytest.raises(DerivAPIError, match="Unsupported request"):
                await connection.call({"unknown_endpoint": 1})

    asyncio.run(scenario())
