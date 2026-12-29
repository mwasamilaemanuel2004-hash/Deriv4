"""Reconciliation: the venue's own order state decides, and nothing is ever retried automatically."""

import uuid
from datetime import datetime, timedelta, timezone

from app.database import SessionLocal
from app.models import OrderAudit, ReconciliationEvent, User
from tests.fake_venue import OKX_KEY, OKX_PASSPHRASE, OKX_SECRET, FakeVenue
from tests.test_api import register


def okx_creds() -> dict:
    return {
        "okx_demo_api_key": OKX_KEY,
        "okx_demo_api_secret": OKX_SECRET,
        "okx_demo_passphrase": OKX_PASSPHRASE,
    }


def user_id_for(email: str) -> int:
    with SessionLocal() as db:
        return db.query(User).filter(User.email == email).one().id


def make_okx_connection(client, account, fake) -> int:
    created = client.post(
        "/api/connections",
        headers=account["headers"],
        json={
            "provider_id": "okx",
            "account_name": f"okx-{uuid.uuid4().hex[:6]}",
            "environment": "demo",
            "permission_mode": "READ_ONLY",
            "credentials": okx_creds(),
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def seed_audit(user_id: int, *, source: str, venue_order_id: str, symbol: str = "BTC-USDT",
               outcome: str = "submitted", age_minutes: int = 1, reason: str = "manual seed") -> int:
    with SessionLocal() as db:
        row = OrderAudit(
            user_id=user_id,
            trade_id=None,
            source=source,
            account_type="demo",
            symbol=symbol,
            contract_type="BUY",
            stake=25,
            currency="USD",
            outcome=outcome,
            reason=reason,
            venue_order_id=venue_order_id,
            created_at=datetime.now(timezone.utc) - timedelta(minutes=age_minutes),
        )
        db.add(row)
        db.commit()
        return row.id


def audit_row(audit_id: int) -> OrderAudit:
    with SessionLocal() as db:
        return db.query(OrderAudit).filter(OrderAudit.id == audit_id).one()


def events(user_id: int) -> list[ReconciliationEvent]:
    with SessionLocal() as db:
        return (
            db.query(ReconciliationEvent)
            .filter(ReconciliationEvent.user_id == user_id)
            .order_by(ReconciliationEvent.id)
            .all()
        )


def test_a_filled_order_is_reconciled_from_the_venue(client, venue_settings):
    account = register(client)
    user_id = user_id_for(account["email"])
    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        created = client.post(
            "/api/connections",
            headers=account["headers"],
            json={
                "provider_id": "okx",
                "account_name": f"okx-{uuid.uuid4().hex[:6]}",
                "environment": "demo",
                "permission_mode": "READ_TRADE",
                "credentials": okx_creds(),
            },
        )
        assert created.status_code == 201, created.text
        connection_id = created.json()["id"]
        venue_settings.venue_orders_enabled = True
        placed = client.post(
            f"/api/connections/{connection_id}/orders",
            headers=account["headers"],
            json={"symbol": "BTC-USDT", "side": "BUY", "amount": "20"},
        )
        assert placed.status_code == 200, placed.text

        with SessionLocal() as db:
            row = (
                db.query(OrderAudit)
                .filter(OrderAudit.user_id == user_id)
                .order_by(OrderAudit.id.desc())
                .first()
            )
            assert row.venue_order_id == "okx-order-1", "the venue id must be stored at submission"

        response = client.post("/api/connections/reconcile/run", headers=account["headers"])
        assert response.status_code == 200, response.text
        assert response.json()["updated"] == 1

    with SessionLocal() as db:
        row = db.query(OrderAudit).filter(OrderAudit.user_id == user_id).one()
        assert row.outcome == "filled"
        assert row.venue_reported_status == "FILLED"

    kinds = [event.kind for event in events(user_id)]
    assert "state_changed" in kinds


def test_an_order_the_venue_never_saw_is_critical(client, venue_settings):
    account = register(client)
    user_id = user_id_for(account["email"])
    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        connection_id = make_okx_connection(client, account, fake)
        audit_id = seed_audit(
            user_id,
            source="conn:okx:demo",
            venue_order_id="ghost-42",
            reason=f"connection={connection_id} status=ack",
        )
        summary = client.post("/api/connections/reconcile/run", headers=account["headers"]).json()
        assert summary["missing"] == 1
        assert summary["checked"] == 1

    assert audit_row(audit_id).outcome == "unconfirmed"
    [event] = [item for item in events(user_id) if item.kind == "missing_order"]
    assert event.severity == "critical"
    assert "ghost-42" in event.detail


def test_duplicate_venue_order_ids_are_flagged(client):
    account = register(client)
    user_id = user_id_for(account["email"])
    seed_audit(user_id, source="conn:okx:demo", venue_order_id="dup-1")
    seed_audit(user_id, source="conn:okx:demo", venue_order_id="dup-1")

    client.post("/api/connections/reconcile/run", headers=account["headers"])
    [event] = [item for item in events(user_id) if item.kind == "duplicate_order"]
    assert event.severity == "critical"
    assert "2 audit rows" in event.detail


def test_a_stale_open_order_warns_without_claiming_a_fill(client, venue_settings):
    account = register(client)
    user_id = user_id_for(account["email"])
    with FakeVenue() as fake:
        venue_settings.binance_demo_url = fake.url
        venue_settings.binance_api_key = "test-key"
        venue_settings.binance_api_secret = "test-secret"
        audit_id = seed_audit(
            user_id, source="binance-demo", venue_order_id="open-1", symbol="BTCUSDT", age_minutes=45
        )
        summary = client.post("/api/connections/reconcile/run", headers=account["headers"]).json()
        assert summary["stale"] == 1

    with SessionLocal() as db:
        row = db.query(OrderAudit).filter(OrderAudit.id == audit_id).one()
        assert row.outcome == "submitted", "an open order is not a fill"
    [event] = [item for item in events(user_id) if item.kind == "stale_order"]
    assert event.severity == "warning"


def test_a_venue_without_a_status_endpoint_reports_unsupported(client):
    account = register(client)
    user_id = user_id_for(account["email"])
    audit_id = seed_audit(user_id, source="conn:kraken:live", venue_order_id="KRAKEN-1", symbol="XBTUSDT")

    summary = client.post("/api/connections/reconcile/run", headers=account["headers"]).json()
    assert summary["unsupported"] == 1
    assert audit_row(audit_id).outcome == "submitted", "no status endpoint means no claim"
    assert events(user_id) == []


def test_events_are_user_isolated(client):
    first = register(client)
    second = register(client)
    seed_audit(user_id_for(first["email"]), source="conn:okx:demo", venue_order_id="isolated-1")
    seed_audit(user_id_for(first["email"]), source="conn:okx:demo", venue_order_id="isolated-1")
    client.post("/api/connections/reconcile/run", headers=first["headers"])

    mine = client.get("/api/connections/reconcile/events", headers=first["headers"])
    theirs = client.get("/api/connections/reconcile/events", headers=second["headers"])
    assert mine.status_code == 200 and theirs.status_code == 200
    assert len(mine.json()) >= 1
    assert theirs.json() == []
