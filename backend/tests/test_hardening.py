"""Hardening tests: operator halt, order audit trail, rate limiting, market filters."""

import time
import uuid

import pytest

from fake_deriv import LIVE_TOKEN


def register(client) -> dict:
    response = client.post(
        "/api/auth/register",
        json={"email": f"hard-{uuid.uuid4().hex[:12]}@example.com", "password": "Sup3rSecret!pass"},
    )
    assert response.status_code == 201
    return {"headers": {"Authorization": f"Bearer {response.json()['access_token']}"}}


def connect(client, account, token="demo-token-1234567890", kind="demo"):
    response = client.post(
        "/api/account", json={"token": token, "account_type": kind}, headers=account["headers"]
    )
    assert response.status_code == 200
    return response


def body(**overrides) -> dict:
    payload = {
        "symbol": "R_100",
        "contract_type": "CALL",
        "stake": "1.00",
        "duration": 5,
        "duration_unit": "t",
    }
    payload.update(overrides)
    return payload


def test_operator_halt_blocks_trades_and_cycles(client, monkeypatch):
    from app.config import settings

    account = register(client)
    connect(client, account)

    monkeypatch.setattr(settings, "execution_halted", True)
    assert client.get("/api/system/status").json()["execution_halted"] is True
    halted = client.post("/api/trades", json=body(), headers=account["headers"])
    assert halted.status_code == 503
    assert "halted by the operator" in halted.json()["detail"]
    assert client.post(
        "/api/agents/demo-cycle", json=body(), headers=account["headers"]
    ).status_code == 503

    monkeypatch.setattr(settings, "execution_halted", False)
    assert client.get("/api/system/status").json()["execution_halted"] is False
    assert client.post("/api/trades", json=body(), headers=account["headers"]).status_code == 201


def test_every_order_attempt_is_audited(client):
    account = register(client)
    connect(client, account)

    assert client.post("/api/trades", json=body(), headers=account["headers"]).status_code == 201
    assert client.post(
        "/api/trades", json=body(stake="0.10"), headers=account["headers"]
    ).status_code == 422
    assert client.post(
        "/api/agents/demo-cycle", json=body(), headers=account["headers"]
    ).status_code == 201

    audit = client.get("/api/audit/orders", headers=account["headers"]).json()
    outcomes = {(entry["source"], entry["outcome"]) for entry in audit}
    assert ("manual", "submitted") in outcomes
    assert ("manual", "rejected") in outcomes
    assert ("demo-cycle", "blocked") in outcomes
    rejected = next(
        entry for entry in audit if entry["outcome"] == "rejected" and entry["source"] == "manual"
    )
    assert "Minimum stake" in rejected["reason"]
    assert rejected["symbol"] == "R_100"
    assert rejected["trade_id"] is None


def test_audit_trail_is_per_user(client):
    owner = register(client)
    connect(client, owner)
    assert client.post("/api/trades", json=body(), headers=owner["headers"]).status_code == 201

    stranger = register(client)
    assert client.get("/api/audit/orders", headers=stranger["headers"]).json() == []


def test_rate_limit_returns_429_with_retry_after(client, monkeypatch):
    from app.config import settings

    account = register(client)
    connect(client, account)
    monkeypatch.setattr(settings, "rate_limit_per_minute", 2)
    from app.store import store

    store.reset()  # registration and connect already used part of this user's window

    first = client.get("/api/trades", headers=account["headers"])
    second = client.get("/api/trades", headers=account["headers"])
    third = client.get("/api/trades", headers=account["headers"])

    assert (first.status_code, second.status_code) == (200, 200)
    assert third.status_code == 429
    assert int(third.headers["retry-after"]) >= 1
    assert client.get("/api/healthz").status_code == 200


def test_markets_can_be_filtered(client):
    without_closed = client.get("/api/markets?open_only=true").json()
    open_symbols = {market["symbol"] for market in without_closed}
    assert {"R_100", "cryBTCUSD", "frxEURUSD", "cryETHUSD"} <= open_symbols
    assert "stpRNG" not in open_symbols

    crypto = client.get("/api/markets?market=cryptocurrency").json()
    assert {market["symbol"] for market in crypto} == {"cryBTCUSD", "cryETHUSD"}

    unknown = client.get("/api/markets?market=nothing").json()
    assert unknown == []


def test_multiple_accounts_can_be_connected_and_switched(client):
    account = register(client)
    connect(client, account)
    connect(client, account, token=LIVE_TOKEN, kind="live")

    listed = client.get("/api/accounts", headers=account["headers"]).json()
    assert {entry["account_type"] for entry in listed} == {"demo", "live"}
    assert sum(1 for entry in listed if entry["is_active"]) == 1
    live = next(entry for entry in listed if entry["account_type"] == "live")
    demo = next(entry for entry in listed if entry["account_type"] == "demo")
    assert live["is_active"] is True

    switched = client.post(
        f"/api/accounts/{demo['id']}/activate", headers=account["headers"]
    )
    assert switched.status_code == 200
    assert switched.json()["is_active"] is True

    listed = client.get("/api/accounts", headers=account["headers"]).json()
    assert [entry["id"] for entry in listed if entry["is_active"]] == [demo["id"]]

    # Trades recorded while the demo account is active carry the demo account type.
    assert client.post("/api/trades", json=body(), headers=account["headers"]).status_code == 201
    audit = client.get("/api/audit/orders", headers=account["headers"]).json()
    assert audit[0]["account_type"] == "demo"

    other = register(client)
    own = client.get("/api/accounts", headers=other["headers"]).json()
    assert own == []
    assert client.post(
        f"/api/accounts/{demo['id']}/activate", headers=other["headers"]
    ).status_code == 404


def test_deleting_the_active_account_promotes_another(client):
    account = register(client)
    connect(client, account)
    connect(client, account, token=LIVE_TOKEN, kind="live")

    listed = client.get("/api/accounts", headers=account["headers"]).json()
    active = next(entry for entry in listed if entry["is_active"])
    assert client.delete(
        f"/api/accounts/{active['id']}", headers=account["headers"]
    ).status_code == 204

    remaining = client.get("/api/accounts", headers=account["headers"]).json()
    assert len(remaining) == 1
    assert remaining[0]["is_active"] is True
    assert client.get("/api/account", headers=account["headers"]).status_code == 200


def test_markets_cover_every_landing_company(client):
    markets = client.get("/api/markets").json()
    symbols = {market["symbol"]: market for market in markets}

    # Symbols that only exist for other landing companies must still be listed.
    assert "frxEURUSD" in symbols  # iom
    assert "cryETHUSD" in symbols  # malta
    assert symbols["cryETHUSD"]["market"] == "cryptocurrency"
    assert symbols["stpRNG"]["exchange_is_open"] is False

    # A company Deriv rejects (cfd in the fake server) is skipped, not fatal.
    assert client.get("/api/markets").status_code == 200


def test_markets_circuit_breaker_fails_fast_without_hammering_upstream(client, monkeypatch):
    from app import main
    from app.deriv import DerivAPIError
    from app.store import store
    from app.upstream import markets_breaker

    attempts = {"count": 0}

    class ExplodingConnection:
        def __init__(self, *args, **kwargs):
            attempts["count"] += 1

        async def __aenter__(self):
            raise DerivAPIError("Deriv is throttling this client.")

        async def __aexit__(self, *exc):
            return False

    store.reset()
    monkeypatch.setattr(main, "DerivConnection", ExplodingConnection)

    first = client.get("/api/markets")
    second = client.get("/api/markets")

    assert first.status_code == 502
    assert second.status_code == 503
    assert int(second.headers["retry-after"]) >= 1
    assert "cooling down" in second.json()["detail"]
    assert attempts["count"] == 1
    store.reset()


def test_hourly_order_cap_blocks_orders_and_agent_entries(client, monkeypatch):
    from app.config import settings

    account = register(client)
    connect(client, account)
    monkeypatch.setattr(settings, "max_orders_per_hour", 1)

    assert client.post("/api/trades", json=body(), headers=account["headers"]).status_code == 201

    second = client.post("/api/trades", json=body(), headers=account["headers"])
    assert second.status_code == 422
    assert "Hourly order cap" in second.json()["detail"]

    scan = client.post("/api/agents/scan", json=body(), headers=account["headers"])
    assert scan.status_code == 201
    risk = next(report for report in scan.json()["agents"] if report["name"] == "Risk Officer")
    assert risk["status"] == "block"
    assert "hourly order cap reached (1 of 1" in risk["summary"]
    assert scan.json()["decision"] == "wait"


def test_tick_coverage_is_not_capped_at_fifty(client):
    from app.database import SessionLocal
    from app.ticks import store_ticks

    account = register(client)
    with SessionLocal() as db:
        for index in range(60):
            store_ticks(db, f"SYN{index}", [(1_700_000_000 + index, 100.0 + index)])

    listed = client.get("/api/quant/symbols", headers=account["headers"]).json()
    assert len(listed) >= 60
    assert len(client.get("/api/quant/symbols?limit=5", headers=account["headers"]).json()) == 5


def test_breaker_extends_cooldown_after_repeated_failures():
    import asyncio

    from app.store import store
    from app.upstream import CircuitBreaker

    async def scenario():
        breaker = CircuitBreaker(name="test", cooldown_seconds=10.0, failure_threshold=2)
        await breaker.record_failure()
        first_failures, first_open = await store.breaker_state("test")
        await breaker.record_failure()
        _, second_open = await store.breaker_state("test")
        with pytest.raises(Exception, match="cooling down"):
            await breaker.check()
        return first_failures, first_open - time.time(), second_open - time.time()

    first_failures, first_window, second_window = asyncio.run(scenario())
    assert first_failures == 1
    assert first_window <= 10.0
    assert second_window > 20.0
