"""7.9 funding: capability honesty, permission separation, and no fabricated money movement.

The important assertions are negative ones. A trading connection must never gain a funding permission, a
funding request must never answer 200, and a provider without a funding API must say so with its own reason
and its own official page.
"""

import uuid

from app.database import SessionLocal
from app.models import VenueConnection
from tests.fake_venue import OKX_KEY, OKX_PASSPHRASE, OKX_SECRET
from tests.test_api import register


def okx_creds() -> dict:
    return {
        "okx_demo_api_key": OKX_KEY,
        "okx_demo_api_secret": OKX_SECRET,
        "okx_demo_passphrase": OKX_PASSPHRASE,
    }


def make_connection(client, account, *, permission_mode: str = "LIVE_TRADING") -> int:
    created = client.post(
        "/api/connections",
        headers=account["headers"],
        json={
            "provider_id": "okx",
            "account_name": f"okx-{uuid.uuid4().hex[:6]}",
            "environment": "live",
            "permission_mode": permission_mode,
            "credentials": {
                "okx_api_key": OKX_KEY,
                "okx_api_secret": OKX_SECRET,
                "okx_passphrase": OKX_PASSPHRASE,
            },
            "confirm_live": True,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()["id"]


def test_every_provider_has_a_funding_capability_with_an_official_page(client, account):
    response = client.get("/api/funding", headers=account["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["providers"]) >= 30
    assert body["permissions"] == ["ACCOUNT_READ", "TRADING", "DEPOSIT", "WITHDRAWAL", "TRANSFER"]
    for row in body["providers"]:
        assert row["handoff_url"].startswith("https://"), row["provider_id"]
        assert row["reason"], row["provider_id"]
        assert row["api_supported"] is False, (
            f"{row['provider_id']} claims a funding API; none is implemented, so that would be a lie"
        )
        assert row["deposit"] is False and row["withdrawal"] is False and row["transfer"] is False


def test_a_live_trading_connection_has_no_funding_permission(client, account):
    connection_id = make_connection(client, account, permission_mode="LIVE_TRADING")
    body = client.get(
        f"/api/connections/{connection_id}/funding", headers=account["headers"]
    ).json()
    assert body["permission_mode"] == "LIVE_TRADING"
    assert body["funding_permissions"] == [], "trading rights must not imply the right to move money"
    assert body["capability"]["status"] == "NOT_IMPLEMENTED"


def test_granting_a_deposit_permission_is_refused_with_the_provider_reason(client, account):
    connection_id = make_connection(client, account)
    response = client.post(
        f"/api/connections/{connection_id}/funding-permissions",
        headers=account["headers"],
        json={"permissions": ["DEPOSIT"]},
    )
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert "official page" in detail.lower() or "https://" in detail


def test_funding_permissions_cannot_smuggle_trading_rights(client, account):
    connection_id = make_connection(client, account, permission_mode="READ_ONLY")
    response = client.post(
        f"/api/connections/{connection_id}/funding-permissions",
        headers=account["headers"],
        json={"permissions": ["TRADING"]},
    )
    assert response.status_code == 422
    assert "permission_mode" in response.json()["detail"]


def test_a_deposit_request_without_permission_is_403_not_a_fake_success(client, account):
    connection_id = make_connection(client, account)
    response = client.post(
        f"/api/connections/{connection_id}/funding/deposit", headers=account["headers"]
    )
    assert response.status_code == 403
    assert "DEPOSIT" in response.json()["detail"]


def test_a_deposit_request_can_never_answer_200(client, account):
    """Even with the permission forced into the row, the route must answer 501 with the official page."""
    connection_id = make_connection(client, account)
    with SessionLocal() as db:
        row = db.get(VenueConnection, connection_id)
        row.funding_permissions = ["DEPOSIT"]
        db.commit()

    response = client.post(
        f"/api/connections/{connection_id}/funding/deposit", headers=account["headers"]
    )
    assert response.status_code == 501, response.text
    body = response.json()
    assert body["executed"] is False
    assert body["transaction_id"] is None
    assert body["status"] == "NOT_SUPPORTED_THROUGH_API"
    assert body["handoff_url"].startswith("https://")


def test_a_withdrawal_always_needs_explicit_confirmation(client, account):
    connection_id = make_connection(client, account)
    with SessionLocal() as db:
        row = db.get(VenueConnection, connection_id)
        row.funding_permissions = ["WITHDRAWAL"]
        db.commit()
    response = client.post(
        f"/api/connections/{connection_id}/funding/withdraw", headers=account["headers"]
    )
    assert response.status_code == 400
    assert "confirm=true" in response.json()["detail"]


def test_unknown_funding_action_is_404(client, account):
    connection_id = make_connection(client, account)
    response = client.post(
        f"/api/connections/{connection_id}/funding/teleport", headers=account["headers"]
    )
    assert response.status_code == 404


def test_funding_of_another_users_connection_is_invisible(client):
    owner = register(client)
    other = register(client)
    connection_id = make_connection(client, owner)
    assert (
        client.get(f"/api/connections/{connection_id}/funding", headers=other["headers"]).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/connections/{connection_id}/funding/deposit", headers=other["headers"]
        ).status_code
        == 404
    )


def test_a_revoked_connection_cannot_receive_funding_permissions(client, account):
    connection_id = make_connection(client, account)
    client.post(f"/api/connections/{connection_id}/revoke", headers=account["headers"])
    response = client.post(
        f"/api/connections/{connection_id}/funding-permissions",
        headers=account["headers"],
        json={"permissions": ["DEPOSIT"]},
    )
    assert response.status_code == 409


def test_unknown_provider_capability_is_404(client, account):
    assert (
        client.get("/api/funding/not-a-provider", headers=account["headers"]).status_code == 404
    )


def test_funding_capabilities_require_authentication(client):
    assert client.get("/api/funding").status_code == 401
