"""End-to-end API tests against a SQLite database and a fake Deriv server."""

import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fake_deriv import DEMO_TOKEN, INVALID_TOKEN, LIVE_TOKEN


def register(client, password: str = "Sup3rSecret!pass") -> dict:
    email = f"user-{uuid.uuid4().hex[:12]}@example.com"
    response = client.post("/api/auth/register", json={"email": email, "password": password})
    assert response.status_code == 201, response.text
    return {
        "email": email,
        "password": password,
        "headers": {"Authorization": f"Bearer {response.json()['access_token']}"},
    }


def connect(client, account, token: str = DEMO_TOKEN, account_type: str = "demo"):
    return client.post(
        "/api/account",
        json={"token": token, "account_type": account_type},
        headers=account["headers"],
    )


def trade_body(**overrides):
    body = {
        "symbol": "R_100",
        "contract_type": "CALL",
        "stake": "1.00",
        "duration": 5,
        "duration_unit": "t",
    }
    body.update(overrides)
    return body


def enable_automation(
    client,
    account,
    target: str = "10.00",
    loss: str = "5.00",
    demo: bool = True,
    live: bool = False,
):
    return client.put(
        "/api/agents/settings",
        json={
            "daily_profit_target": target,
            "daily_loss_limit": loss,
            "demo_automation_enabled": demo,
            "live_execution_enabled": live,
        },
        headers=account["headers"],
    )


def test_healthz_reports_ok(client):
    response = client.get("/api/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_register_rejects_duplicate_email(client):
    account = register(client)
    duplicate = client.post(
        "/api/auth/register",
        json={"email": account["email"].upper(), "password": account["password"]},
    )
    assert duplicate.status_code == 409


def test_register_rejects_weak_password_and_bad_email(client):
    weak = client.post(
        "/api/auth/register", json={"email": f"{uuid.uuid4().hex[:8]}@example.com", "password": "short"}
    )
    assert weak.status_code == 422
    bad_email = client.post(
        "/api/auth/register", json={"email": "not-an-email", "password": "Sup3rSecret!pass"}
    )
    assert bad_email.status_code == 422


def test_login_flow(client):
    account = register(client)
    wrong = client.post(
        "/api/auth/login", json={"email": account["email"], "password": "WrongPassword1!"}
    )
    assert wrong.status_code == 401

    unknown = client.post(
        "/api/auth/login", json={"email": f"{uuid.uuid4().hex[:8]}@example.com", "password": "Sup3rSecret!pass"}
    )
    assert unknown.status_code == 401

    ok = client.post(
        "/api/auth/login", json={"email": account["email"], "password": account["password"]}
    )
    assert ok.status_code == 200
    token = ok.json()["access_token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == account["email"]


def test_protected_routes_need_a_valid_token(client):
    for path in ("/api/auth/me", "/api/trades", "/api/agents/settings", "/api/agents/runs"):
        missing = client.get(path)
        assert missing.status_code == 401, path
        assert missing.headers.get("www-authenticate") == "Bearer"
        garbage = client.get(path, headers={"Authorization": "Bearer not-a-jwt"})
        assert garbage.status_code == 401, path


def test_agent_settings_defaults_and_validation(client):
    account = register(client)
    headers = account["headers"]

    defaults = client.get("/api/agents/settings", headers=headers)
    assert defaults.status_code == 200
    assert defaults.json() == {
        "daily_profit_target": None,
        "daily_loss_limit": None,
        "demo_automation_enabled": False,
        "live_execution_enabled": False,
    }

    assert client.put(
        "/api/agents/settings",
        json={"daily_profit_target": "0", "daily_loss_limit": "5.00"},
        headers=headers,
    ).status_code == 422
    assert client.put(
        "/api/agents/settings",
        json={"daily_profit_target": "10.00"},
        headers=headers,
    ).status_code == 422

    saved = enable_automation(client, account)
    assert saved.status_code == 200
    assert saved.json()["daily_profit_target"] == "10.00"
    assert saved.json()["demo_automation_enabled"] is True


def test_markets_listing_includes_closed_and_crypto_symbols(client):
    response = client.get("/api/markets")
    assert response.status_code == 200
    markets = response.json()
    by_symbol = {market["symbol"]: market for market in markets}
    # The catalogue is the union across landing companies, so every pair the fake server exposes is
    # listed. CLOSEDIDX is closed on the default catalogue but open for malta: the open entry wins.
    assert {"R_100", "cryBTCUSD", "CLOSEDIDX"} <= set(by_symbol)
    assert by_symbol["CLOSEDIDX"]["exchange_is_open"] is True
    assert by_symbol["cryBTCUSD"]["market"] == "cryptocurrency"
    names = [(market["market_name"], market["submarket_name"], market["display_name"]) for market in markets]
    assert names == sorted(names)


def test_account_connect_requires_matching_account_type(client):
    account = register(client)

    mismatch = connect(client, account, token=LIVE_TOKEN, account_type="demo")
    assert mismatch.status_code == 400
    assert client.get("/api/account", headers=account["headers"]).status_code == 404

    invalid = connect(client, account, token=INVALID_TOKEN)
    assert invalid.status_code == 502

    connected = connect(client, account)
    assert connected.status_code == 200
    payload = connected.json()
    assert payload["account_type"] == "demo"
    assert payload["login_id"] == "CR-DEMO"
    assert Decimal(payload["balance"]) == Decimal("1000")


def test_account_read_and_disconnect(client):
    account = register(client)
    connect(client, account)

    current = client.get("/api/account", headers=account["headers"])
    assert current.status_code == 200
    assert Decimal(current.json()["balance"]) == Decimal("1000")

    assert client.delete("/api/account", headers=account["headers"]).status_code == 204
    assert client.get("/api/account", headers=account["headers"]).status_code == 404
    assert client.delete("/api/account", headers=account["headers"]).status_code == 204


def test_trading_routes_require_a_connected_account(client):
    account = register(client)
    assert client.get("/api/trades", headers=account["headers"]).status_code == 200
    assert client.post("/api/trades", json=trade_body(), headers=account["headers"]).status_code == 404
    assert client.post("/api/agents/scan", json=trade_body(), headers=account["headers"]).status_code == 404
    assert client.post("/api/trades/analyze", json=trade_body(), headers=account["headers"]).status_code == 404


def test_trade_rejects_stakes_outside_configured_limits(client):
    account = register(client)
    connect(client, account)
    too_small = client.post("/api/trades", json=trade_body(stake="0.10"), headers=account["headers"])
    assert too_small.status_code == 422
    too_large = client.post("/api/trades", json=trade_body(stake="500.00"), headers=account["headers"])
    assert too_large.status_code == 422


def test_trade_rejects_unknown_symbol_and_records_failure(client):
    account = register(client)
    connect(client, account)
    response = client.post("/api/trades", json=trade_body(symbol="NOPE_1"), headers=account["headers"])
    assert response.status_code == 422

    trades = client.get("/api/trades", headers=account["headers"]).json()
    assert [trade["symbol"] for trade in trades] == ["NOPE_1"]
    assert trades[0]["status"] == "failed"


def test_demo_trade_is_placed_and_settled(client):
    account = register(client)
    connect(client, account)

    created = client.post("/api/trades", json=trade_body(), headers=account["headers"])
    assert created.status_code == 201
    trade = created.json()
    assert trade["status"] == "open"
    assert trade["contract_id"] == "424242"
    assert Decimal(trade["payout"]) == Decimal("1.25")

    settled = client.get("/api/trades", headers=account["headers"]).json()
    assert settled[0]["id"] == trade["id"]
    assert settled[0]["status"] == "won"
    assert Decimal(settled[0]["profit"]) == Decimal("0.25")


def test_crypto_symbol_uses_crypto_minimum_stake(client):
    account = register(client)
    connect(client, account)
    below = client.post(
        "/api/trades", json=trade_body(symbol="cryBTCUSD", stake="2.00"), headers=account["headers"]
    )
    assert below.status_code == 422
    assert "Crypto minimum stake" in below.json()["detail"]

    allowed = client.post(
        "/api/trades", json=trade_body(symbol="cryBTCUSD", stake="6.00"), headers=account["headers"]
    )
    assert allowed.status_code == 201


def test_live_trade_requires_explicit_acknowledgement(client):
    account = register(client)
    connect(client, account, token=LIVE_TOKEN, account_type="live")

    blocked = client.post("/api/trades", json=trade_body(), headers=account["headers"])
    assert blocked.status_code == 400
    assert "acknowledgement" in blocked.json()["detail"]

    allowed = client.post(
        "/api/trades",
        json=trade_body(acknowledge_live_risk=True),
        headers=account["headers"],
    )
    assert allowed.status_code == 201


def test_trade_history_pagination(client):
    account = register(client)
    connect(client, account)
    for _ in range(3):
        assert client.post("/api/trades", json=trade_body(), headers=account["headers"]).status_code == 201

    limited = client.get("/api/trades?limit=2", headers=account["headers"])
    assert limited.status_code == 200
    assert len(limited.json()) == 2
    assert client.get("/api/trades?limit=0", headers=account["headers"]).status_code == 422


def test_stale_submissions_are_marked_failed(client):
    from app.database import SessionLocal
    from app.models import Trade

    account = register(client)
    user_id = client.get("/api/auth/me", headers=account["headers"]).json()["id"]
    with SessionLocal() as db:
        trade = Trade(
            user_id=user_id,
            account_id=None,
            symbol="R_100",
            contract_type="CALL",
            stake=Decimal("1.00"),
            currency="USD",
            duration=5,
            duration_unit="t",
            status="submitting",
            created_at=datetime.now(timezone.utc) - timedelta(minutes=30),
        )
        db.add(trade)
        db.commit()
        trade_id = trade.id

    trades = client.get("/api/trades", headers=account["headers"]).json()
    matching = [trade for trade in trades if trade["id"] == trade_id]
    assert matching and matching[0]["status"] == "failed"


def test_agent_team_and_scan_without_goals_waits(client):
    account = register(client)
    connect(client, account)

    team = client.get("/api/agents/team", headers=account["headers"])
    assert team.status_code == 200
    assert [member["name"] for member in team.json()] == [
        "Market Scout",
        "Quant Analyst",
        "Risk Officer",
        "Profit Goal Manager",
        "Execution Supervisor",
    ]

    run = client.post("/api/agents/scan", json=trade_body(), headers=account["headers"])
    assert run.status_code == 201
    payload = run.json()
    assert payload["decision"] == "wait"
    assert payload["executed"] is False
    assert len(payload["agents"]) == 5
    assert payload["agents"][-1]["name"] == "Execution Supervisor"
    assert payload["analysis"]["recommendation"] == "enter"


def test_scan_blocks_on_closed_market(client):
    account = register(client)
    connect(client, account)
    run = client.post(
        "/api/agents/scan", json=trade_body(symbol="CLOSEDIDX"), headers=account["headers"]
    )
    assert run.status_code == 201
    assert run.json()["decision"] == "wait"
    assert run.json()["agents"][0]["status"] == "block"


def test_demo_cycle_executes_when_every_gate_passes(client):
    account = register(client)
    connect(client, account)
    assert enable_automation(client, account).status_code == 200

    run = client.post("/api/agents/demo-cycle", json=trade_body(), headers=account["headers"])
    assert run.status_code == 201
    payload = run.json()
    assert payload["decision"] == "enter"
    assert payload["executed"] is True
    assert payload["trade_id"] is not None

    trades = client.get("/api/trades", headers=account["headers"]).json()
    assert [trade["id"] for trade in trades] == [payload["trade_id"]]

    runs = client.get("/api/agents/runs", headers=account["headers"]).json()
    assert runs[0]["id"] == payload["id"]


def test_demo_cycle_is_rejected_for_live_accounts(client):
    account = register(client)
    connect(client, account, token=LIVE_TOKEN, account_type="live")
    assert enable_automation(client, account).status_code == 200
    response = client.post("/api/agents/demo-cycle", json=trade_body(), headers=account["headers"])
    assert response.status_code == 400


def test_live_cycle_needs_live_execution_enabled(client):
    account = register(client)
    connect(client, account, token=LIVE_TOKEN, account_type="live")
    assert enable_automation(client, account, demo=False, live=False).status_code == 200

    signalled = client.post("/api/agents/live-cycle", json=trade_body(), headers=account["headers"])
    assert signalled.status_code == 201
    assert signalled.json()["decision"] == "signal"
    assert signalled.json()["executed"] is False
    assert client.get("/api/trades", headers=account["headers"]).json() == []


def test_live_cycle_executes_when_enabled_and_every_gate_passes(client):
    account = register(client)
    connect(client, account, token=LIVE_TOKEN, account_type="live")
    saved = enable_automation(client, account, demo=False, live=True)
    assert saved.status_code == 200
    assert saved.json()["live_execution_enabled"] is True

    run = client.post("/api/agents/live-cycle", json=trade_body(), headers=account["headers"])
    assert run.status_code == 201
    payload = run.json()
    assert payload["decision"] == "enter"
    assert payload["executed"] is True
    assert payload["account_type"] == "live"

    trades = client.get("/api/trades", headers=account["headers"]).json()
    assert [trade["id"] for trade in trades] == [payload["trade_id"]]


def test_cycle_endpoints_reject_the_wrong_account_type(client):
    demo_account = register(client)
    connect(client, demo_account)
    assert client.post(
        "/api/agents/live-cycle", json=trade_body(), headers=demo_account["headers"]
    ).status_code == 400

    live_account = register(client)
    connect(client, live_account, token=LIVE_TOKEN, account_type="live")
    assert client.post(
        "/api/agents/demo-cycle", json=trade_body(), headers=live_account["headers"]
    ).status_code == 400


def test_demo_auto_trade_returns_trade_or_holds(client):
    account = register(client)
    connect(client, account)

    held = client.post("/api/trades/demo-auto", json=trade_body(), headers=account["headers"])
    assert held.status_code == 422
    assert "held the demo trade" in held.json()["detail"]

    assert enable_automation(client, account).status_code == 200
    placed = client.post("/api/trades/demo-auto", json=trade_body(), headers=account["headers"])
    assert placed.status_code == 201
    assert placed.json()["contract_id"] == "424242"


def test_users_cannot_read_each_others_data(client):
    owner = register(client)
    connect(client, owner)
    assert enable_automation(client, owner).status_code == 200
    assert client.post("/api/trades", json=trade_body(), headers=owner["headers"]).status_code == 201
    assert client.post("/api/agents/scan", json=trade_body(), headers=owner["headers"]).status_code == 201

    stranger = register(client)
    assert client.get("/api/trades", headers=stranger["headers"]).json() == []
    assert client.get("/api/agents/runs", headers=stranger["headers"]).json() == []
    assert client.get("/api/agents/settings", headers=stranger["headers"]).json() == {
        "daily_profit_target": None,
        "daily_loss_limit": None,
        "demo_automation_enabled": False,
        "live_execution_enabled": False,
    }
