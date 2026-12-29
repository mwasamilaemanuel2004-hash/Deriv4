"""Live-first capability accounting: the matrix must not lie, and readiness must name every blocker."""

import uuid

from app import capabilities, live_readiness
from app.database import SessionLocal
from app.models import AgentSettings, VenueConnection
from tests.fake_venue import OKX_KEY, OKX_PASSPHRASE, OKX_SECRET, FakeVenue
from tests.test_api import register


def okx_creds(live: bool = False) -> dict:
    prefix = "okx" if live else "okx_demo"
    return {
        f"{prefix}_api_key": OKX_KEY,
        f"{prefix}_api_secret": OKX_SECRET,
        f"{prefix}_passphrase": OKX_PASSPHRASE,
    }


# ---------------------------------------------------------------- capability matrix


def test_the_whole_catalogue_has_no_unbacked_claim():
    capabilities.validate()  # raises if any VERIFIED/ACTIVE row has no evidence


def test_no_provider_is_marked_verified_without_a_probe():
    summary = capabilities.summary()
    assert summary["providers"] == 35
    assert summary["providers_with_verified_capability"] == [], (
        "no provider has been probed against its own sandbox, so nothing can be VERIFIED"
    )
    assert summary["counts"]["TESTED"] > 0, "fake-server coverage must still be visible"


def test_every_provider_reports_every_capability():
    for row in capabilities.all_matrices():
        names = [item["capability"] for item in row["capabilities"]]
        assert names == list(capabilities.CAPABILITIES)


def test_binance_reports_the_filters_it_now_parses_and_what_is_still_missing():
    rows = {row.capability: row for row in capabilities.matrix("binance")}
    assert rows["adapter_code"].status == capabilities.IMPLEMENTED
    assert rows["fake_server_tests"].status == capabilities.TESTED
    assert rows["sandbox_connection"].status == capabilities.DATA_REQUIRED
    assert rows["instruments"].status == capabilities.IMPLEMENTED
    assert "exchangeInfo" in rows["instruments"].evidence
    assert rows["executions"].status == capabilities.NOT_IMPLEMENTED, "fills are still read from order status only"


def test_a_catalogued_only_provider_claims_nothing_but_being_listed():
    rows = {row.capability: row for row in capabilities.matrix("kucoin")}
    assert rows["provider_listed"].status == capabilities.IMPLEMENTED
    assert rows["adapter_code"].status == capabilities.NOT_IMPLEMENTED
    assert rows["submit"].status == capabilities.NOT_IMPLEMENTED


def test_funding_is_unavailable_everywhere_and_says_why():
    rows = {row.capability: row for row in capabilities.matrix("binance")}
    assert rows["funding"].status == capabilities.UNAVAILABLE
    assert "funding.py" in rows["funding"].evidence


def test_the_capability_endpoints_answer(client):
    account = register(client)
    listing = client.get("/api/intelligence/capabilities", headers=account["headers"])
    assert listing.status_code == 200, listing.text
    assert len(listing.json()["providers"]) == 35

    single = client.get("/api/intelligence/capabilities/okx", headers=account["headers"])
    assert single.status_code == 200
    assert single.json()["verified"] == []

    missing = client.get("/api/intelligence/capabilities/not-a-provider", headers=account["headers"])
    assert missing.status_code == 404


# ---------------------------------------------------------------- live readiness


def make_connection(client, account, *, environment: str = "demo", permission_mode: str = "READ_ONLY") -> int:
    payload = {
        "provider_id": "okx",
        "account_name": f"okx-{uuid.uuid4().hex[:6]}",
        "environment": environment,
        "permission_mode": permission_mode,
        "credentials": okx_creds(live=environment == "live"),
    }
    if environment == "live":
        payload["confirm_live"] = True
    created = client.post("/api/connections", headers=account["headers"], json=payload)
    assert created.status_code == 201, created.text
    return created.json()["id"]


def readiness(client, account, connection_id: int) -> dict:
    response = client.get(
        f"/api/connections/{connection_id}/live-readiness", headers=account["headers"]
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_a_demo_read_only_account_is_blocked_with_named_reasons(client, account):
    connection_id = make_connection(client, account)
    body = readiness(client, account, connection_id)
    assert body["ready"] is False
    ids = {check["id"]: check for check in body["checks"]}
    assert ids["environment"]["status"] == live_readiness.BLOCK
    assert ids["live_permission"]["status"] == live_readiness.BLOCK
    assert len(body["checks"]) == 22
    assert any(item.startswith("environment:") for item in body["blockers"])


def test_missing_instrument_metadata_blocks_a_live_account_even_when_permitted(
    client, account, venue_settings
):
    connection_id = make_connection(client, account, environment="live", permission_mode="LIVE_TRADING")
    with SessionLocal() as db:
        row = db.get(VenueConnection, connection_id)
        row.connection_status = "connected"
        row.validation_status = "validated"
        row.last_balance = {"available": "1000"}
        db.commit()
        user_id = row.user_id
        db.add(AgentSettings(user_id=user_id, daily_loss_limit=50, daily_profit_target=100))
        db.commit()

    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        client.post(f"/api/connections/{connection_id}/validate", headers=account["headers"])
        body = readiness(client, account, connection_id)

    ids = {check["id"]: check for check in body["checks"]}
    assert ids["instrument_metadata"]["status"] == live_readiness.BLOCK
    assert "instruments=NOT_IMPLEMENTED" in ids["instrument_metadata"]["detail"]
    assert body["ready"] is False


def test_the_kill_switch_and_the_gateway_are_both_reported(client, account, venue_settings):
    connection_id = make_connection(client, account, environment="live", permission_mode="LIVE_TRADING")
    venue_settings.execution_halted = True
    venue_settings.venue_orders_enabled = False
    body = readiness(client, account, connection_id)
    ids = {check["id"]: check for check in body["checks"]}
    assert ids["kill_switch"]["status"] == live_readiness.BLOCK
    assert ids["execution_gateway"]["status"] == live_readiness.BLOCK
    assert "EXECUTION_HALT is set." in ids["kill_switch"]["detail"]


def test_unmeasured_items_stay_visible_instead_of_becoming_green(client, account):
    connection_id = make_connection(client, account)
    body = readiness(client, account, connection_id)
    assert "market_availability" in body["unmeasured"]
    assert "spread" in body["unmeasured"]
    assert "slippage" in body["warnings"]


def test_readiness_refuses_another_users_connection(client):
    owner = register(client)
    other = register(client)
    connection_id = make_connection(client, owner)
    response = client.get(
        f"/api/connections/{connection_id}/live-readiness", headers=other["headers"]
    )
    assert response.status_code == 404


def test_readiness_changes_nothing(client, account):
    connection_id = make_connection(client, account)
    with SessionLocal() as db:
        before = db.get(VenueConnection, connection_id).updated_at
    readiness(client, account, connection_id)
    with SessionLocal() as db:
        assert db.get(VenueConnection, connection_id).updated_at == before
