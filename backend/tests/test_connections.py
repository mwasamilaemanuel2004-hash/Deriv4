"""User-owned connections: encryption at rest, isolation, permission rules, revoke and order gating."""

import uuid

import pytest
from sqlalchemy import select

from app.connections import decrypt_credentials
from app.database import SessionLocal
from app.models import ConnectionEvent, VenueConnection
from app.config import settings
from tests.fake_venue import BINANCE_KEY, BINANCE_SECRET, FakeVenue


@pytest.fixture()
def conn_settings():
    saved = settings.model_copy(deep=True)
    yield settings
    for field, value in saved.model_dump().items():
        setattr(settings, field, value)


@pytest.fixture()
def user(client):
    from tests.test_api import register

    return register(client)


def body(**overrides):
    payload = {
        "provider_id": "binance",
        "account_name": f"acc-{uuid.uuid4().hex[:8]}",
        "environment": "demo",
        "permission_mode": "READ_ONLY",
        "credentials": {"binance_api_key": BINANCE_KEY, "binance_api_secret": BINANCE_SECRET},
    }
    payload.update(overrides)
    return payload


def connect(client, user, **overrides):
    return client.post("/api/connections", headers=user["headers"], json=body(**overrides))


def test_connection_is_encrypted_at_rest_and_never_returned(client, user, conn_settings):
    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        response = connect(client, user)
        assert response.status_code == 201, response.text
        created = response.json()
        assert created["connection_status"] == "connected"
        assert created["validation_status"] == "valid"
        assert created["last_balance"]["can_trade"] is True

        dumped = response.text + client.get("/api/connections", headers=user["headers"]).text
        assert BINANCE_SECRET not in dumped
        assert BINANCE_KEY not in dumped

        with SessionLocal() as db:
            row = db.scalar(select(VenueConnection).where(VenueConnection.id == created["id"]))
            assert BINANCE_SECRET not in row.encrypted_credentials
            assert row.encrypted_credentials != ""
            assert decrypt_credentials(row.encrypted_credentials) == {
                "binance_api_key": BINANCE_KEY,
                "binance_api_secret": BINANCE_SECRET,
            }
            event = db.scalar(
                select(ConnectionEvent).where(ConnectionEvent.connection_id == created["id"])
            )
            assert event.action == "created"


def test_bad_credentials_mark_the_connection_invalid_without_leaking(client, user, conn_settings):
    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        response = connect(
            client,
            user,
            credentials={"binance_api_key": BINANCE_KEY, "binance_api_secret": "wrong-secret"},
        )
        assert response.status_code == 201
        created = response.json()
        assert created["connection_status"] == "error"
        assert created["validation_status"] == "invalid"
        assert created["last_error"]
        assert "wrong-secret" not in response.text


def test_provider_without_adapter_cannot_be_connected(client, user):
    response = connect(
        client, user, provider_id="fxcm", credentials={"fxcm_username": "u", "fxcm_password": "p"}
    )
    assert response.status_code == 409
    assert "ACCOUNT_READ" in response.text


def test_live_trading_needs_explicit_confirmation(client, user, conn_settings):
    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        response = connect(client, user, permission_mode="LIVE_TRADING")
        assert response.status_code == 400
        assert "confirm_live" in response.text

        accepted = connect(client, user, permission_mode="LIVE_TRADING", confirm_live=True)
        assert accepted.status_code == 201
        # A demo account cannot trade live even when the permission says LIVE_TRADING.
        assert accepted.json()["orders_allowed"] is False


def test_missing_credentials_and_duplicates_are_refused(client, user, conn_settings):
    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        partial = connect(client, user, credentials={"binance_api_key": BINANCE_KEY})
        assert partial.status_code == 422
        assert "binance_api_secret" in partial.text

        name = f"dup-{uuid.uuid4().hex[:6]}"
        assert connect(client, user, account_name=name).status_code == 201
        duplicate = connect(client, user, account_name=name)
        assert duplicate.status_code == 409


def test_one_user_cannot_touch_another_users_connection(client, conn_settings):
    from tests.test_api import register

    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        owner = register(client)
        created = connect(client, owner)
        assert created.status_code == 201
        connection_id = created.json()["id"]

        other = register(client)
        assert client.get("/api/connections", headers=other["headers"]).json() == []
        assert (
            client.post(
                f"/api/connections/{connection_id}/validate", headers=other["headers"]
            ).status_code
            == 404
        )
        assert (
            client.patch(
                f"/api/connections/{connection_id}",
                headers=other["headers"],
                json={"permission_mode": "READ_TRADE"},
            ).status_code
            == 404
        )
        assert (
            client.post(f"/api/connections/{connection_id}/revoke", headers=other["headers"]).status_code
            == 404
        )
        assert client.delete(f"/api/connections/{connection_id}", headers=other["headers"]).status_code == 404

        still_there = client.get("/api/connections", headers=owner["headers"]).json()
        assert [row["id"] for row in still_there] == [connection_id]


def test_permission_changes_are_explicit_and_audited(client, user, conn_settings):
    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        created = connect(client, user).json()

        assert (
            client.patch(
                f"/api/connections/{created['id']}",
                headers=user["headers"],
                json={"permission_mode": "LIVE_TRADING"},
            ).status_code
            == 400
        )
        upgraded = client.patch(
            f"/api/connections/{created['id']}",
            headers=user["headers"],
            json={"permission_mode": "READ_TRADE"},
        )
        assert upgraded.status_code == 200
        assert upgraded.json()["permission_mode"] == "READ_TRADE"

        with SessionLocal() as db:
            actions = {
                event.action
                for event in db.scalars(
                    select(ConnectionEvent).where(ConnectionEvent.connection_id == created["id"])
                )
            }
        assert {"created", "permission-changed"} <= actions


def test_revoke_wipes_secrets_and_blocks_everything(client, user, conn_settings):
    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        created = connect(client, user, permission_mode="READ_TRADE").json()

        revoked = client.post(f"/api/connections/{created['id']}/revoke", headers=user["headers"])
        assert revoked.status_code == 200
        assert revoked.json()["connection_status"] == "revoked"
        assert revoked.json()["orders_allowed"] is False

        with SessionLocal() as db:
            row = db.get(VenueConnection, created["id"])
            assert row.encrypted_credentials == ""
            assert row.credential_fields == []

        assert (
            client.post(
                f"/api/connections/{created['id']}/validate", headers=user["headers"]
            ).status_code
            == 409
        )
        assert (
            client.get(f"/api/connections/{created['id']}/account", headers=user["headers"]).status_code
            == 409
        )


def test_deleting_a_connection_removes_it(client, user, conn_settings):
    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        created = connect(client, user).json()
        assert client.delete(f"/api/connections/{created['id']}", headers=user["headers"]).status_code == 204
        assert client.get("/api/connections", headers=user["headers"]).json() == []
        assert (
            client.post(
                f"/api/connections/{created['id']}/validate", headers=user["headers"]
            ).status_code
            == 404
        )


def test_orders_through_a_connection_follow_the_permission_mode(client, user, conn_settings):
    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        conn_settings.venue_orders_enabled = True
        conn_settings.execution_halted = False
        read_only = connect(client, user).json()

        blocked = client.post(
            f"/api/connections/{read_only['id']}/orders",
            headers=user["headers"],
            json={"symbol": "BTCUSDT", "side": "BUY", "amount": "50"},
        )
        assert blocked.status_code == 409
        assert "READ_ONLY" in blocked.text

        tradeable = connect(client, user, permission_mode="READ_TRADE").json()
        placed = client.post(
            f"/api/connections/{tradeable['id']}/orders",
            headers=user["headers"],
            json={"symbol": "BTCUSDT", "side": "BUY", "amount": "50"},
        )
        assert placed.status_code == 200, placed.text
        result = placed.json()
        assert result["submitted"] is True
        assert result["confirmed"] is True
        assert result["order"]["order_id"] == 987654

        audit = client.get("/api/audit/orders", headers=user["headers"]).json()
        sources = {row["source"] for row in audit}
        assert "conn:binance:demo" in sources


def test_connection_orders_need_the_operator_switch(client, user, conn_settings):
    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        conn_settings.venue_orders_enabled = False
        tradeable = connect(client, user, permission_mode="READ_TRADE").json()
        response = client.post(
            f"/api/connections/{tradeable['id']}/orders",
            headers=user["headers"],
            json={"symbol": "BTCUSDT", "side": "BUY", "amount": "50"},
        )
        assert response.status_code == 409
        assert "VENUE_ORDERS_ENABLED" in response.text


def test_connection_reconnect_after_a_transient_failure(client, user, conn_settings):
    with FakeVenue() as fake:
        conn_settings.binance_demo_url = fake.url
        created = connect(client, user).json()

        conn_settings.binance_demo_url = "http://127.0.0.1:9/nothing"
        failed = client.post(f"/api/connections/{created['id']}/validate", headers=user["headers"])
        assert failed.status_code == 200
        assert failed.json()["connection_status"] == "error"

        conn_settings.binance_demo_url = fake.url
        recovered = client.post(f"/api/connections/{created['id']}/validate", headers=user["headers"])
        assert recovered.status_code == 200
        assert recovered.json()["connection_status"] == "connected"
        assert recovered.json()["last_error"] is None
