"""7.10 readiness: connection facts reach the one readiness answer the desk (and Mother Brain) reads."""

import uuid
from datetime import datetime, timezone

from app.database import SessionLocal
from app.models import OrderAudit, User, VenueConnection
from tests.fake_venue import OKX_KEY, OKX_PASSPHRASE, OKX_SECRET, FakeVenue
from tests.test_api import register


def okx_creds() -> dict:
    return {
        "okx_demo_api_key": OKX_KEY,
        "okx_demo_api_secret": OKX_SECRET,
        "okx_demo_passphrase": OKX_PASSPHRASE,
    }


def readiness(client, account) -> dict:
    response = client.get("/api/system/live-readiness", headers=account["headers"])
    assert response.status_code == 200, response.text
    return response.json()


def check(body: dict, check_id: str) -> dict | None:
    return next((item for item in body["checks"] if item["id"] == check_id), None)


def make_connection(client, account, *, permission_mode: str = "READ_ONLY") -> int:
    created = client.post(
        "/api/connections",
        headers=account["headers"],
        json={
            "provider_id": "okx",
            "account_name": f"okx-{uuid.uuid4().hex[:6]}",
            "environment": "demo",
            "permission_mode": permission_mode,
            "credentials": okx_creds(),
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def test_no_connection_is_a_warning_not_a_claim(client, account):
    body = readiness(client, account)
    item = check(body, "connections")
    assert item is not None
    assert item["status"] == "warn"
    assert "Deriv" in item["detail"]


def test_a_verified_connection_reports_pass(client, account, venue_settings):
    connection_id = make_connection(client, account, permission_mode="READ_TRADE")
    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        assert (
            client.post(
                f"/api/connections/{connection_id}/validate", headers=account["headers"]
            ).status_code
            == 200
        )
    body = readiness(client, account)
    assert check(body, "connections")["status"] == "pass"
    assert check(body, "connection-health")["status"] == "pass"


def test_a_rejected_key_blocks_readiness(client, account):
    connection_id = make_connection(client, account)
    with SessionLocal() as db:
        row = db.get(VenueConnection, connection_id)
        row.connection_status = "error"
        row.last_error = "HTTP 401: invalid signature"
        db.commit()

    body = readiness(client, account)
    health = check(body, "connection-health")
    assert health["status"] == "block"
    assert "auth_expired" in health["detail"]
    assert body["ready"] is False, "a key the provider rejects must not read as ready"


def test_an_order_awaiting_reconciliation_is_reported(client, account, venue_settings):
    venue_settings.reconcile_min_age_seconds = 0
    connection_id = make_connection(client, account)
    with SessionLocal() as db:
        user_id = db.query(User).filter(User.email == account["email"]).one().id
        db.add(
            OrderAudit(
                user_id=user_id,
                trade_id=None,
                source="conn:okx:demo",
                account_type="demo",
                symbol="BTC-USDT",
                contract_type="BUY",
                stake=20,
                currency="USD",
                outcome="submitted",
                reason=f"manual connection={connection_id}",
                venue_order_id="okx-order-1",
                created_at=datetime.now(timezone.utc),
            )
        )
        db.commit()

    body = readiness(client, account)
    item = check(body, "reconciliation")
    assert item is not None
    assert item["status"] == "warn"
    assert "reconciliation" in item["detail"]
