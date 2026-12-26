"""Tests for the per-user execution lock and the walk-forward backtest harness."""

import asyncio

from decimal import Decimal

import pytest

from fake_deriv import DEMO_TOKEN

from app.backtest import run_walk_forward
from app.locks import user_execution_lock


def test_same_user_lock_serialises_work():
    events: list[str] = []

    async def worker(name: str) -> None:
        async with user_execution_lock(7):
            events.append(f"start-{name}")
            await asyncio.sleep(0.05)
            events.append(f"end-{name}")

    async def scenario() -> None:
        await asyncio.gather(worker("a"), worker("b"))

    asyncio.run(scenario())
    assert events in (
        ["start-a", "end-a", "start-b", "end-b"],
        ["start-b", "end-b", "start-a", "end-a"],
    )


def test_different_users_do_not_block_each_other():
    events: list[str] = []

    async def worker(name: str, user_id: int) -> None:
        async with user_execution_lock(user_id):
            events.append(f"start-{name}")
            await asyncio.sleep(0.05)
            events.append(f"end-{name}")

    async def scenario() -> None:
        await asyncio.gather(worker("a", 11), worker("b", 12))

    asyncio.run(scenario())
    assert events[:2] == ["start-a", "start-b"]


def _trending_ticks(count: int = 1200) -> list[tuple[int, float]]:
    return [(1_700_000_000 + index, 100.0 + index * 0.01) for index in range(count)]


def test_walk_forward_is_profitable_on_a_monotonic_uptrend():
    result = run_walk_forward(_trending_ticks(), "CALL", 5, "t", folds=4)

    assert result["out_of_sample_trades"] > 0
    assert result["out_of_sample_win_rate"] == Decimal("1.0000")
    assert result["out_of_sample_roi"] == Decimal("0.2500")
    assert result["max_drawdown"] == Decimal("0.0000")
    assert len(result["fold_reports"]) == 3
    assert all(fold["out_of_sample_trades"] > 0 for fold in result["fold_reports"])


def test_walk_forward_never_trades_more_than_the_horizons_available():
    ticks = _trending_ticks(900)
    result = run_walk_forward(ticks, "CALL", 5, "t", folds=3)

    fold_trades = sum(fold["out_of_sample_trades"] for fold in result["fold_reports"])
    assert fold_trades == result["out_of_sample_trades"]
    assert result["out_of_sample_trades"] <= len(ticks) // 5


def test_walk_forward_rejects_tiny_samples():
    with pytest.raises(ValueError, match="Not enough ticks"):
        run_walk_forward(_trending_ticks(120), "CALL", 5, "t", folds=4)


def test_walk_forward_stays_out_of_a_trade_it_cannot_justify():
    # A pure uptrend gives PUT a probability far below the threshold, so the harness must sit out
    # instead of forcing trades.
    result = run_walk_forward(_trending_ticks(), "PUT", 5, "t", folds=3)
    assert result["out_of_sample_trades"] == 0
    assert result["out_of_sample_roi"] == Decimal("0")
    assert result["max_drawdown"] == Decimal("0.0000")


def _registered_account(client):
    import uuid

    response = client.post(
        "/api/auth/register",
        json={"email": f"quant-{uuid.uuid4().hex[:12]}@example.com", "password": "Sup3rSecret!pass"},
    )
    assert response.status_code == 201
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    connected = client.post(
        "/api/account",
        json={"token": "demo-token-1234567890", "account_type": "demo"},
        headers=headers,
    )
    assert connected.status_code == 200
    return headers


def _scan_body(symbol: str = "R_100") -> dict:
    return {
        "symbol": symbol,
        "contract_type": "CALL",
        "stake": "1.00",
        "duration": 5,
        "duration_unit": "t",
    }


def test_scan_stores_ticks_and_reports_regime(client):
    headers = _registered_account(client)

    run = client.post("/api/agents/scan", json=_scan_body(), headers=headers)
    assert run.status_code == 201
    analysis = run.json()["analysis"]
    assert analysis["volatility_regime"] in {"calm", "normal", "volatile"}
    assert "realized_volatility" in analysis

    coverage = client.get("/api/quant/symbols", headers=headers).json()
    stored = next(entry for entry in coverage if entry["symbol"] == "R_100")
    assert stored["ticks"] == 1000

    # A second scan must not duplicate the same ticks.
    assert client.post("/api/agents/scan", json=_scan_body(), headers=headers).status_code == 201
    coverage = client.get("/api/quant/symbols", headers=headers).json()
    stored = next(entry for entry in coverage if entry["symbol"] == "R_100")
    assert stored["ticks"] == 1000


def test_backtest_endpoint_scores_out_of_sample(client):
    headers = _registered_account(client)
    assert client.post("/api/agents/scan", json=_scan_body(), headers=headers).status_code == 201

    response = client.post(
        "/api/quant/backtest",
        json={
            "symbol": "R_100",
            "contract_type": "CALL",
            "duration": 5,
            "duration_unit": "t",
            "folds": 4,
        },
        headers=headers,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ticks"] == 1000
    assert len(payload["folds"]) == 3
    assert payload["out_of_sample_trades"] > 0
    assert Decimal(payload["out_of_sample_win_rate"]) == Decimal("1.0000")
    assert all(fold["threshold"] >= "0.52" for fold in payload["folds"])


def test_backtest_needs_stored_history(client):
    headers = _registered_account(client)
    response = client.post(
        "/api/quant/backtest",
        json={"symbol": "frxEURUSD", "contract_type": "CALL", "duration": 5, "duration_unit": "t"},
        headers=headers,
    )
    assert response.status_code == 422
    assert "stored ticks" in response.json()["detail"]


class _StubConnection:
    def __init__(self, log):
        self._log = log

    def execute(self, statement, params=None):
        self._log.append((str(statement), params))

    def commit(self):
        self._log.append(("commit", None))

    def close(self):
        self._log.append(("close", None))


class _StubEngine:
    """Stands in for the Postgres engine so the advisory-lock branch is covered without a server."""

    class dialect:
        name = "postgresql"

    def __init__(self):
        self.log: list[tuple[str, object]] = []

    def connect(self):
        return _StubConnection(self.log)


def test_postgres_branch_takes_and_releases_the_advisory_lock(monkeypatch):
    from app import locks

    stub = _StubEngine()
    monkeypatch.setattr(locks, "engine", stub)

    async def scenario() -> None:
        async with locks.user_execution_lock(5):
            pass
        with pytest.raises(RuntimeError):
            async with locks.user_execution_lock(5):
                raise RuntimeError("boom")

    asyncio.run(scenario())

    lock_calls = [params for statement, params in stub.log if "pg_advisory_lock" in statement]
    unlock_calls = [params for statement, params in stub.log if "pg_advisory_unlock" in statement]
    assert lock_calls == [{"key": 700_005}, {"key": 700_005}]
    assert unlock_calls == [{"key": 700_005}, {"key": 700_005}]
    assert [statement for statement, _ in stub.log].count("close") == 2


def test_redis_store_shares_rate_windows_between_workers():
    import asyncio

    from fake_redis import FakeRedis

    from app.store import RedisStore

    shared = FakeRedis()
    worker_one = RedisStore.__new__(RedisStore)
    worker_one.client = shared
    worker_two = RedisStore.__new__(RedisStore)
    worker_two.client = shared

    async def scenario():
        results = []
        # Two workers, one limit of 2: the shared counter must reject the third request.
        results.append(await worker_one.hit("user:7", 2, 60))
        results.append(await worker_two.hit("user:7", 2, 60))
        results.append(await worker_one.hit("user:7", 2, 60))
        return results

    once, twice, thrice = asyncio.run(scenario())
    assert (once[0], twice[0], thrice[0]) == (True, True, False)
    assert thrice[1] >= 1


def test_redis_store_caches_market_payload_and_breaker_state():
    import asyncio

    from fake_redis import FakeRedis

    from app.store import RedisStore

    store = RedisStore.__new__(RedisStore)
    store.client = FakeRedis()

    async def scenario():
        await store.set("markets:catalogue", [{"symbol": "R_100"}], 30)
        cached = await store.get("markets:catalogue")
        missing = await store.get("markets:never-written")
        failures, _ = await store.breaker_failure("markets", 10.0, 2)
        again, _ = await store.breaker_failure("markets", 10.0, 2)
        await store.breaker_success("markets")
        cleared = await store.breaker_state("markets")
        return cached, missing, failures, again, cleared

    cached, missing, failures, again, cleared = asyncio.run(scenario())
    assert cached == [{"symbol": "R_100"}]
    assert missing is None
    assert (failures, again) == (1, 2)
    assert cleared == (0, 0.0)


def test_retention_purges_only_expired_rows(client, account, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select

    from app.config import settings
    from app.database import SessionLocal
    from app.models import OrderAudit, TickSample
    from app.retention import purge_expired

    monkeypatch.setattr(settings, "tick_retention_days", 30)
    monkeypatch.setattr(settings, "audit_retention_days", 365)
    old_epoch = int((datetime.now(timezone.utc) - timedelta(days=40)).timestamp())
    fresh_epoch = int(datetime.now(timezone.utc).timestamp())

    with SessionLocal() as db:
        db.add_all(
            [
                TickSample(symbol="R_100", epoch=old_epoch, quote=100.0),
                TickSample(symbol="R_100", epoch=fresh_epoch, quote=101.0),
                OrderAudit(
                    user_id=1,
                    source="manual",
                    outcome="submitted",
                    symbol="R_100",
                    contract_type="CALL",
                    stake=Decimal("1"),
                    currency="USD",
                    account_type="demo",
                    reason=None,
                    created_at=datetime.now(timezone.utc) - timedelta(days=400),
                ),
                OrderAudit(
                    user_id=1,
                    source="manual",
                    outcome="blocked",
                    symbol="R_100",
                    contract_type="CALL",
                    stake=Decimal("1"),
                    currency="USD",
                    account_type="demo",
                    reason="halt",
                    created_at=datetime.now(timezone.utc) - timedelta(days=10),
                ),
            ]
        )
        db.commit()
        result = purge_expired(db)
        remaining_ticks = sorted(row.epoch for row in db.scalars(select(TickSample)).all())
        remaining_audit = [row.outcome for row in db.scalars(select(OrderAudit)).all()]

    # Other tests store ticks dated 2023 through the fake server, so the purge may clear those too.
    assert result.ticks_deleted >= 1
    assert result.audit_deleted == 1
    assert old_epoch not in remaining_ticks
    assert fresh_epoch in remaining_ticks
    assert "blocked" in remaining_audit

    status = client.get("/api/system/retention", headers=account["headers"])
    assert status.status_code == 200
    assert status.json()["tick_retention_days"] == 30
    purge = client.post("/api/system/retention/purge", headers=account["headers"])
    assert purge.status_code == 200
    assert set(purge.json()) == {"ticks_deleted", "audit_deleted"}


def register(client):
    import uuid

    email = f"quant-{uuid.uuid4().hex[:12]}@example.com"
    response = client.post("/api/auth/register", json={"email": email, "password": "Sup3rSecret!pass"})
    assert response.status_code == 201
    return {"email": email, "headers": {"Authorization": f"Bearer {response.json()['access_token']}"}}


def connect(client, account):
    response = client.post(
        "/api/account",
        json={"token": DEMO_TOKEN, "account_type": "demo"},
        headers=account["headers"],
    )
    assert response.status_code in (200, 201)
    return response


def _ticks(prices):
    return [(1_700_000_000 + index, float(price)) for index, price in enumerate(prices)]


def test_horizon_scan_prefers_the_horizon_with_the_best_expected_value():
    from app.agent_team import horizon_scan

    # Uptrend: CALL at 1 tick wins almost always, longer horizons dilute the edge by the payout ratio.
    ticks = _ticks([100 + index for index in range(400)])
    scan = horizon_scan(ticks, "CALL", Decimal("1.2"), candidates=((1, "t"), (5, "t"), (20, "t")))

    assert scan[0]["duration"] == 1
    assert scan[0]["ev"] > 0
    assert all(option["duration"] in {1, 5, 20} for option in scan)
    assert [option["ev"] for option in scan] == sorted(
        (option["ev"] for option in scan), reverse=True
    )


def test_symbol_prior_shifts_probability_away_from_the_flat_prior():
    from app.agent_team import estimate_win_probability

    ticks = _ticks([100 + index for index in range(200)])
    flat, _, _, _ = estimate_win_probability(ticks, "CALL", 1, "t")
    calibrated, _, _, _ = estimate_win_probability(
        ticks, "CALL", 1, "t", prior_wins=40, prior_losses=0
    )
    punished, _, _, _ = estimate_win_probability(
        ticks, "CALL", 1, "t", prior_wins=0, prior_losses=40
    )

    assert flat < calibrated < Decimal("1")
    assert punished < flat


def test_settlement_updates_the_calibration_table(client):
    account = register(client)
    connect(client, account)
    body = {
        "symbol": "R_100",
        "contract_type": "CALL",
        "stake": "1.00",
        "duration": 5,
        "duration_unit": "t",
        "acknowledge_live_risk": True,
    }

    trade = client.post("/api/trades", json=body, headers=account["headers"])
    assert trade.status_code == 201
    settled = client.get("/api/trades", headers=account["headers"])
    assert settled.json()[0]["status"] == "won"

    table = client.get("/api/quant/calibration", headers=account["headers"])
    assert table.status_code == 200
    row = next(entry for entry in table.json() if entry["symbol"] == "R_100")
    assert row["trials"] >= 1
    assert row["wins"] >= 1
    assert row["alpha"] > 10
    assert row["mean"] > 0.5

    backfill = client.post("/api/quant/calibration/backfill", headers=account["headers"])
    assert backfill.status_code == 200
    assert backfill.json()["symbols_updated"] >= 1


def test_auto_horizon_picks_the_scanned_duration(client):
    account = register(client)
    connect(client, account)
    response = client.post(
        "/api/agents/scan",
        json={
            "symbol": "R_100",
            "contract_type": "CALL",
            "stake": "1.00",
            "duration": 5,
            "duration_unit": "t",
            "auto_horizon": True,
        },
        headers=account["headers"],
    )
    assert response.status_code == 201
    analysis = response.json()["analysis"]
    assert analysis["auto_horizon"] is True
    assert analysis["horizon_scan"]
    assert analysis["selected_horizon"]["duration"] in {1, 3, 5, 10}
    assert analysis["duration"] == analysis["selected_horizon"]["duration"]


def test_auto_horizon_cycle_places_the_selected_duration(client):
    from app.database import SessionLocal
    from app.models import Trade
    from sqlalchemy import select

    account = register(client)
    connect(client, account)
    settings_body = {
        "daily_profit_target": "50",
        "daily_loss_limit": "20",
        "demo_automation_enabled": True,
        "live_execution_enabled": False,
    }
    assert (
        client.put("/api/agents/settings", json=settings_body, headers=account["headers"]).status_code
        == 200
    )

    cycle = client.post(
        "/api/agents/demo-cycle",
        json={
            "symbol": "R_100",
            "contract_type": "CALL",
            "stake": "1.00",
            "duration": 5,
            "duration_unit": "t",
            "auto_horizon": True,
        },
        headers=account["headers"],
    )
    assert cycle.status_code == 201
    run = cycle.json()

    assert run["executed"] is True, run["agents"]
    with SessionLocal() as db:
        trade = db.scalar(select(Trade).order_by(Trade.id.desc()))
    assert trade.duration == run["analysis"]["selected_horizon"]["duration"]
    assert trade.duration_unit == run["analysis"]["selected_horizon"]["duration_unit"]
