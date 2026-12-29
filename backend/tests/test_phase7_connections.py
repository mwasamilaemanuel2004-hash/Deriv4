"""Phase 7.2 and 7.4: connection health, credential rotation, per-account and scheduled reconciliation.

The fake venue is the real HTTP path (OKX signing included), so a broken adapter fails here instead of
passing silently. Nothing in these tests fabricates a fill: the venue's answer is the only input.
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.database import SessionLocal
from app.models import OrderAudit, ReconciliationEvent, User, VenueConnection
from tests.fake_venue import OKX_KEY, OKX_PASSPHRASE, OKX_SECRET, FakeVenue
from tests.test_api import register


def okx_creds(key: str = OKX_KEY) -> dict:
    return {
        "okx_demo_api_key": key,
        "okx_demo_api_secret": OKX_SECRET,
        "okx_demo_passphrase": OKX_PASSPHRASE,
    }


def user_id_for(email: str) -> int:
    with SessionLocal() as db:
        return db.query(User).filter(User.email == email).one().id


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


def seed_order(user_id: int, connection_id: int, *, venue_order_id: str, age_minutes: int = 5) -> int:
    with SessionLocal() as db:
        row = OrderAudit(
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
            venue_order_id=venue_order_id,
            created_at=datetime.now(timezone.utc) - timedelta(minutes=age_minutes),
        )
        db.add(row)
        db.commit()
        return row.id


def outcome_of(audit_id: int) -> str:
    with SessionLocal() as db:
        return db.query(OrderAudit).filter(OrderAudit.id == audit_id).one().outcome


def health_of(client, account, connection_id: int) -> dict:
    response = client.get("/api/connections/health", headers=account["headers"])
    assert response.status_code == 200, response.text
    return next(item for item in response.json()["connections"] if item["id"] == connection_id)


# ---- 7.2 health ------------------------------------------------------------------------------------


def test_health_is_unverified_before_validation_then_healthy(client, account, venue_settings):
    connection_id = make_connection(client, account)
    # Creating a connection validates it, so put it back in the stored-but-unchecked state on purpose.
    with SessionLocal() as db:
        row = db.get(VenueConnection, connection_id)
        row.connection_status = "pending"
        row.validation_status = "unvalidated"
        row.last_error = None
        db.commit()
    assert health_of(client, account, connection_id)["health"] == "unverified"

    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        validated = client.post(
            f"/api/connections/{connection_id}/validate", headers=account["headers"]
        )
        assert validated.status_code == 200, validated.text
        assert validated.json()["connection_status"] == "connected"

    health = health_of(client, account, connection_id)
    assert health["health"] == "healthy"
    assert health["last_sync_age_seconds"] is not None


def test_health_reports_stale_when_the_last_call_is_old(client, account, venue_settings):
    connection_id = make_connection(client, account)
    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        client.post(f"/api/connections/{connection_id}/validate", headers=account["headers"])

    with SessionLocal() as db:
        row = db.get(VenueConnection, connection_id)
        row.last_sync_at = datetime.now(timezone.utc) - timedelta(hours=3)
        db.commit()

    health = health_of(client, account, connection_id)
    assert health["health"] == "stale"
    assert "stale after" in health["detail"]


def test_health_names_an_expired_key_instead_of_a_generic_error(client, account):
    connection_id = make_connection(client, account)
    with SessionLocal() as db:
        row = db.get(VenueConnection, connection_id)
        row.connection_status = "error"
        row.last_error = "HTTP 401: invalid signature"
        db.commit()

    assert health_of(client, account, connection_id)["health"] == "auth_expired"


def test_health_of_a_revoked_connection_is_revoked(client, account):
    connection_id = make_connection(client, account)
    client.post(f"/api/connections/{connection_id}/revoke", headers=account["headers"])
    health = health_of(client, account, connection_id)
    assert health["health"] == "revoked"
    assert health["orders_allowed"] is False


def test_health_summary_counts_each_state(client, account, venue_settings):
    first = make_connection(client, account)
    second = make_connection(client, account)
    with SessionLocal() as db:
        for connection_id in (first, second):
            row = db.get(VenueConnection, connection_id)
            row.connection_status = "pending"
            row.validation_status = "unvalidated"
            row.last_error = None
        db.commit()
    response = client.get("/api/connections/health", headers=account["headers"])
    body = response.json()
    assert body["total"] == 2
    assert body["summary"] == {"unverified": 2}


def test_health_is_user_scoped(client):
    first = register(client)
    second = register(client)
    make_connection(client, first)
    assert client.get("/api/connections/health", headers=first["headers"]).json()["total"] == 1
    assert client.get("/api/connections/health", headers=second["headers"]).json()["total"] == 0


# ---- 7.2 credential rotation -----------------------------------------------------------------------


def test_rotation_replaces_secrets_without_touching_permissions(client, account):
    connection_id = make_connection(client, account, permission_mode="READ_ONLY")
    with SessionLocal() as db:
        before = db.get(VenueConnection, connection_id).encrypted_credentials

    response = client.post(
        f"/api/connections/{connection_id}/credentials",
        headers=account["headers"],
        json={"credentials": okx_creds("rotated-key")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["connection_status"] == "pending"
    assert body["permission_mode"] == "READ_ONLY"
    assert "rotated-key" not in response.text
    assert "encrypted_credentials" not in body

    with SessionLocal() as db:
        row = db.get(VenueConnection, connection_id)
        assert row.encrypted_credentials != before
        from app.connections import decrypt_credentials

        assert decrypt_credentials(row.encrypted_credentials)["okx_demo_api_key"] == "rotated-key"


def test_rotation_of_a_revoked_connection_is_refused(client, account):
    connection_id = make_connection(client, account)
    client.post(f"/api/connections/{connection_id}/revoke", headers=account["headers"])
    response = client.post(
        f"/api/connections/{connection_id}/credentials",
        headers=account["headers"],
        json={"credentials": okx_creds()},
    )
    assert response.status_code == 409
    assert "revoked" in response.json()["detail"].lower()


def test_rotation_requires_every_field_the_provider_needs(client, account):
    connection_id = make_connection(client, account)
    response = client.post(
        f"/api/connections/{connection_id}/credentials",
        headers=account["headers"],
        json={"credentials": {"okx_demo_api_key": "only-the-key"}},
    )
    assert response.status_code == 422
    assert "okx_demo_api_secret" in response.json()["detail"]


def test_rotation_records_an_event_without_values(client, account):
    connection_id = make_connection(client, account)
    client.post(
        f"/api/connections/{connection_id}/credentials",
        headers=account["headers"],
        json={"credentials": okx_creds("rotated-key-2")},
    )
    with SessionLocal() as db:
        from app.models import ConnectionEvent

        events = (
            db.query(ConnectionEvent)
            .filter(ConnectionEvent.connection_id == connection_id)
            .all()
        )
    assert any(event.action == "credentials-rotated" for event in events)
    assert all("rotated-key-2" not in (event.detail or "") for event in events)


def test_rotation_cannot_touch_another_users_connection(client):
    owner = register(client)
    other = register(client)
    connection_id = make_connection(client, owner)
    response = client.post(
        f"/api/connections/{connection_id}/credentials",
        headers=other["headers"],
        json={"credentials": okx_creds()},
    )
    assert response.status_code == 404


# ---- 7.4 per-account reconciliation ----------------------------------------------------------------


def test_per_account_reconciliation_leaves_the_other_account_alone(client, account, venue_settings):
    user_id = user_id_for(account["email"])
    first = make_connection(client, account, permission_mode="READ_TRADE")
    second = make_connection(client, account, permission_mode="READ_TRADE")
    first_order = seed_order(user_id, first, venue_order_id="okx-order-1")
    second_order = seed_order(user_id, second, venue_order_id="okx-order-1")

    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        response = client.post(
            f"/api/connections/{first}/reconcile", headers=account["headers"]
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["connection_id"] == first
    assert body["checked"] == 1
    assert body["updated"] == 1

    assert outcome_of(first_order) == "filled"
    assert outcome_of(second_order) == "submitted", "the other account must not be reconciled"


def test_reconciling_a_revoked_connection_is_refused(client, account):
    connection_id = make_connection(client, account)
    client.post(f"/api/connections/{connection_id}/revoke", headers=account["headers"])
    response = client.post(f"/api/connections/{connection_id}/reconcile", headers=account["headers"])
    assert response.status_code == 409


# ---- 7.4 scheduler ---------------------------------------------------------------------------------


def test_due_selection_waits_for_orders_to_settle(client, account, venue_settings):
    user_id = user_id_for(account["email"])
    connection_id = make_connection(client, account)
    fresh = seed_order(user_id, connection_id, venue_order_id="okx-order-1", age_minutes=0)

    from app import reconcile_scheduler

    with SessionLocal() as db:
        assert fresh not in reconcile_scheduler.due_audit_ids(
            db, min_age_seconds=120, recheck_seconds=0
        )
        assert fresh in reconcile_scheduler.due_audit_ids(
            db, min_age_seconds=0, recheck_seconds=0
        )


def test_a_recently_checked_order_is_not_asked_again(client, account, venue_settings):
    user_id = user_id_for(account["email"])
    connection_id = make_connection(client, account)
    audit_id = seed_order(user_id, connection_id, venue_order_id="okx-order-1", age_minutes=10)

    with SessionLocal() as db:
        db.add(
            ReconciliationEvent(
                user_id=user_id,
                provider_id="okx",
                kind="stale_order",
                severity="warning",
                order_audit_id=audit_id,
                detail="checked a moment ago",
                evidence={},
            )
        )
        db.commit()

    from app import reconcile_scheduler

    with SessionLocal() as db:
        assert audit_id not in reconcile_scheduler.due_audit_ids(
            db, min_age_seconds=0, recheck_seconds=300
        )
        assert audit_id in reconcile_scheduler.due_audit_ids(
            db, min_age_seconds=0, recheck_seconds=0
        )


def test_a_scheduler_cycle_reconciles_due_orders_and_stops_asking(client, account, venue_settings):
    user_id = user_id_for(account["email"])
    connection_id = make_connection(client, account, permission_mode="READ_TRADE")
    audit_id = seed_order(user_id, connection_id, venue_order_id="okx-order-1", age_minutes=5)

    from app import reconcile_scheduler

    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        with SessionLocal() as db:
            summary = asyncio.run(reconcile_scheduler.reconcile_due(db, user_id=user_id))

    assert summary["due"] == 1
    assert summary["users"] == 1
    assert summary["updated"] == 1
    assert outcome_of(audit_id) == "filled"

    with SessionLocal() as db:
        assert audit_id not in reconcile_scheduler.due_audit_ids(db, min_age_seconds=0)


def test_scheduler_cycle_with_nothing_due_touches_no_provider(client, account, venue_settings):
    from app import reconcile_scheduler

    user_id = user_id_for(account["email"])
    with SessionLocal() as db:
        summary = asyncio.run(reconcile_scheduler.reconcile_due(db, user_id=user_id))
    assert summary["due"] == 0
    assert summary["checked"] == 0


def test_scheduler_status_is_scoped_to_the_caller(client, venue_settings):
    venue_settings.reconcile_min_age_seconds = 0
    first = register(client)
    second = register(client)
    first_id = user_id_for(first["email"])
    second_id = user_id_for(second["email"])
    first_connection = make_connection(client, first)
    seed_order(first_id, first_connection, venue_order_id="okx-order-1", age_minutes=10)
    seed_order(second_id, first_connection, venue_order_id="okx-order-1", age_minutes=10)

    mine = client.get("/api/connections/reconcile/scheduler", headers=first["headers"]).json()
    theirs = client.get("/api/connections/reconcile/scheduler", headers=second["headers"]).json()

    assert mine["due_now"] == 1
    assert theirs["due_now"] == 1
    assert mine["enabled"] is False, "the scheduler must stay opt-in"
    assert "interval_seconds" in mine


def test_scheduler_is_off_by_default():
    from app.config import Settings

    assert Settings.model_fields["reconcile_scheduler_enabled"].default is False


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("HTTP 401: unauthorized", "auth_expired"),
        ("HTTP 403: permission denied", "auth_expired"),
        ("HTTP 429: too many requests", "rate_limited"),
        ("unreachable: timed out", "unreachable"),
        ("HTTP 400: rejected", "rejected"),
    ],
)
def test_error_classification(message, expected):
    from app.connections import classify_error

    assert classify_error(message) == expected
