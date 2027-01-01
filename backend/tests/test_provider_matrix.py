"""The provider capability matrix: every claim must be backed, and nothing may be VERIFIED without a probe.

Phase 7/8 shipped this as a flat 16 x 35 table. Here it is derived from Phase 4's authoritative ``VENUES`` registry
plus the test suite, so the two lines cannot drift apart or disagree about a provider.
"""

import support  # noqa: F401  (must be imported before app modules)
from fastapi.testclient import TestClient

from app.accounts import provider_matrix
from app.accounts.venues import VENUES
from app.database import SessionLocal
from app.main import app
from app.models import UserRole
from app.security import assign_role

PASSWORD = "password1234"


def headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def register(client: TestClient, email: str, role: str = "trader") -> str:
    response = client.post("/api/auth/register", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    token = str(response.json()["access_token"])
    if role != "trader":
        with SessionLocal() as db:
            for granted in db.query(UserRole).filter(UserRole.user_id == response.json()["user"]["id"]):
                db.delete(granted)
            db.flush()
            assign_role(db, response.json()["user"]["id"], role)
            db.commit()
    return token


def test_no_claim_in_the_matrix_is_unbacked():
    provider_matrix.validate()  # raises if any VERIFIED/ACTIVE row has no evidence


def test_nothing_is_verified_because_nothing_was_probed():
    summary = provider_matrix.summary()
    assert summary["providers_with_verified_capability"] == []
    assert summary["counts"][provider_matrix.DATA_REQUIRED] > 0


def test_every_venue_in_the_registry_appears_exactly_once():
    ids = provider_matrix.provider_ids()
    assert len(ids) == len(set(ids)), "a provider must not be listed twice"
    for venue in VENUES.values():
        assert venue.venue in ids


def test_catalogue_order_support_never_fabricates_execution_gateway_capability():
    from app.execution.factory import describe_gateway

    gateway = describe_gateway()
    for venue in VENUES.values():
        rows = {row.capability: row for row in provider_matrix.matrix(venue.venue)}
        claims = set(gateway.get("capabilities", {}).get(venue.venue, []))
        if "verified_order_submission" in claims:
            assert rows["submit"].status == provider_matrix.VERIFIED, venue.venue
        elif venue.execution_adapter:
            assert rows["submit"].status == provider_matrix.IMPLEMENTED, venue.venue
        else:
            assert rows["submit"].status == provider_matrix.NOT_IMPLEMENTED, venue.venue
        expected_adapter = (
            provider_matrix.IMPLEMENTED if venue.implemented else provider_matrix.NOT_IMPLEMENTED
        )
        assert rows["adapter_code"].status == expected_adapter, venue.venue

def test_a_provider_without_an_adapter_says_so_instead_of_pretending():
    rows = {row.capability: row for row in provider_matrix.matrix("kucoin")}
    assert rows["provider_listed"].status == provider_matrix.IMPLEMENTED
    assert rows["adapter_code"].status == provider_matrix.NOT_IMPLEMENTED
    assert rows["submit"].status == provider_matrix.NOT_IMPLEMENTED
    assert rows["sandbox_connection"].status == provider_matrix.DATA_REQUIRED
    assert rows["funding"].status == provider_matrix.NOT_IMPLEMENTED
    catalogue_row = next(row for row in provider_matrix.all_matrices() if row["provider_id"] == "kucoin")
    assert "connection_methods" in catalogue_row
    kucoin_rows = {row.capability: row for row in provider_matrix.matrix("kucoin")}
    assert kucoin_rows["sandbox_connection"].status == provider_matrix.NOT_IMPLEMENTED
    assert kucoin_rows["live_authentication"].status == provider_matrix.NOT_IMPLEMENTED
    assert kucoin_rows["instruments"].status == provider_matrix.NOT_IMPLEMENTED
    assert kucoin_rows["balance"].status == provider_matrix.NOT_IMPLEMENTED
    assert catalogue_row["connection_methods"]["NO_API"]["status"] == provider_matrix.UNAVAILABLE


def test_an_unknown_provider_is_a_key_error_not_an_empty_answer():
    try:
        provider_matrix.matrix("not-a-venue")
    except KeyError:
        return
    raise AssertionError("an unknown provider must raise KeyError")


def test_the_endpoint_serves_the_matrix_to_a_reader():
    support.fresh_database()
    client = TestClient(app)
    token = register(client, "matrix-reader@example.com")
    response = client.get("/api/connections/provider-matrix", headers=headers(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"]["providers"] == len(provider_matrix.provider_ids())
    assert len(body["providers"]) == body["summary"]["providers"]
    first = body["providers"][0]
    assert {"provider_id", "title", "category", "capabilities"} <= set(first)


def test_a_viewer_reads_the_matrix_but_cannot_attach_a_credential():
    """Reading the matrix needs ``account.read``, which a viewer holds; writing a credential it must not."""
    support.fresh_database()
    client = TestClient(app)
    token = register(client, "matrix-viewer@example.com", role="viewer")
    read = client.get("/api/connections/provider-matrix", headers=headers(token))
    assert read.status_code == 200, read.text

    write = client.post(
        "/api/connections",
        headers=headers(token),
        json={"venue": "binance", "credentials": {"api_key": "k", "api_secret": "s"}},
    )
    assert write.status_code == 403, write.text


def test_mt5_catalogue_declares_its_terminal_credentials_and_separates_execution_evidence():
    mt5 = VENUES["mt5"]
    spec = mt5.as_dict()
    assert mt5.implemented is True
    assert mt5.supports_orders is True
    assert mt5.execution_adapter is True
    assert mt5.supports_position_close is False
    assert spec["credential_mode"] == "mt5_login_password_server"
    assert set(spec["divisions"]) == {"forex", "crypto", "stocks", "commodities", "indices", "metals"}
    assert {field["name"] for field in spec["credential_fields"]} == {"login", "password", "server"}
    assert "Windows" in mt5.required_method
    assert "MetaTrader5 Python package" in mt5.required_method


def test_mt5_execution_adapter_is_wired_but_never_claims_unverified_live_submission():
    mt5 = {row.capability: row for row in provider_matrix.matrix("mt5")}
    assert mt5["adapter_code"].status == provider_matrix.IMPLEMENTED
    assert mt5["instruments"].status == provider_matrix.IMPLEMENTED
    assert mt5["submit"].status == provider_matrix.IMPLEMENTED
    assert mt5["order_lookup"].status == provider_matrix.IMPLEMENTED
    assert mt5["cancel"].status == provider_matrix.IMPLEMENTED
    assert mt5["market_data"].status == provider_matrix.IMPLEMENTED
    assert "Mt5Client.fetch_quote" in mt5["market_data"].evidence
    assert mt5["positions"].status == provider_matrix.IMPLEMENTED
    assert "Mt5Client.fetch_positions" in mt5["positions"].evidence
    assert mt5["pending_orders"].status == provider_matrix.IMPLEMENTED
    assert "Mt5Client.fetch_orders" in mt5["pending_orders"].evidence
    assert mt5["funding_costs"].status == provider_matrix.IMPLEMENTED
    assert mt5["account_funding_history"].status == provider_matrix.IMPLEMENTED
    assert mt5["funding"].status == provider_matrix.NOT_IMPLEMENTED
    assert "Mt5AccountAdapter" in mt5["submit"].evidence
    assert "claims are empty" in mt5["submit"].evidence
    assert "verified_order_submission" not in mt5["submit"].evidence
    mt5_catalogue = next(row for row in provider_matrix.all_matrices() if row["provider_id"] == "mt5")
    assert mt5_catalogue["execution_adapter"] is True
    assert mt5_catalogue["supports_position_close"] is False


def test_mt4_is_explicitly_out_of_scope():
    mt4 = VENUES["mt4"]
    assert mt4.implemented is False
    assert "OUT_OF_SCOPE" in mt4.required_method


def test_broker_connection_methods_are_provider_specific_and_not_guessed():
    fxcm = provider_matrix.connection_methods(VENUES["fxcm"])
    assert fxcm["API"]["status"] == provider_matrix.NOT_IMPLEMENTED
    assert fxcm["SDK"]["status"] == provider_matrix.NOT_IMPLEMENTED
    assert fxcm["FIX"]["status"] == provider_matrix.NOT_IMPLEMENTED
    assert fxcm["NO_API"]["status"] == provider_matrix.UNAVAILABLE

    for venue in ("xm", "fp_markets", "tickmill", "hfm", "roboforex"):
        methods = provider_matrix.connection_methods(VENUES[venue])
        assert methods["NO_API"]["status"] == provider_matrix.NOT_IMPLEMENTED, venue

    for venue in ("admirals", "avatrade"):
        methods = provider_matrix.connection_methods(VENUES[venue])
        assert methods["NO_API"]["status"] == provider_matrix.UNAVAILABLE, venue


def test_no_api_is_only_advertised_as_a_terminal_path_where_catalogued():
    mt5_methods = provider_matrix.connection_methods(VENUES["mt5"])
    binance_methods = provider_matrix.connection_methods(VENUES["binance"])
    assert mt5_methods["NO_API"]["status"] == provider_matrix.IMPLEMENTED
    assert "account verification" in mt5_methods["NO_API"]["detail"]
    assert "not broker-demo verified" in mt5_methods["NO_API"]["detail"]
    assert binance_methods["NO_API"]["status"] == provider_matrix.UNAVAILABLE
    assert "no provider-approved no-API" in binance_methods["NO_API"]["detail"]
    ctrader_methods = provider_matrix.connection_methods(VENUES["ctrader"])
    assert ctrader_methods["OAUTH2"]["status"] == provider_matrix.NOT_IMPLEMENTED
    assert "OAuth2" in ctrader_methods["OAUTH2"]["detail"]
    assert ctrader_methods["NO_API"]["status"] == provider_matrix.UNAVAILABLE
    assert ctrader_methods["TERMINAL"]["status"] == provider_matrix.UNAVAILABLE
    xm_methods = provider_matrix.connection_methods(VENUES["xm"])
    assert xm_methods["NO_API"]["status"] == provider_matrix.NOT_IMPLEMENTED
    assert xm_methods["TERMINAL"]["status"] == provider_matrix.NOT_IMPLEMENTED



def test_theoretical_order_support_does_not_claim_an_unwired_execution_adapter():
    deriv = {row.capability: row for row in provider_matrix.matrix("deriv")}
    assert VENUES["deriv"].supports_orders is True
    assert deriv["submit"].status == provider_matrix.NOT_IMPLEMENTED
    assert deriv["order_lookup"].status == provider_matrix.NOT_IMPLEMENTED
    assert deriv["cancel"].status == provider_matrix.NOT_IMPLEMENTED
    binance = {row.capability: row for row in provider_matrix.matrix("binance")}
    assert binance["submit"].status == provider_matrix.IMPLEMENTED
    assert binance["executions"].status == provider_matrix.IMPLEMENTED
    assert binance["fees"].status == provider_matrix.IMPLEMENTED
    assert binance["pending_orders"].status == provider_matrix.IMPLEMENTED
    assert "BinanceClient.fetch_orders" in binance["pending_orders"].evidence


def test_funding_is_not_reported_unavailable_when_the_platform_simply_has_no_adapter():
    for provider_id in provider_matrix.provider_ids():
        rows = {row.capability: row for row in provider_matrix.matrix(provider_id)}
        assert rows["funding"].status == provider_matrix.NOT_IMPLEMENTED, provider_id
        assert rows["funding_rates"].status == provider_matrix.NOT_IMPLEMENTED, provider_id


def test_deriv_websocket_is_not_misreported_as_rest():
    methods = provider_matrix.connection_methods(VENUES["deriv"])
    assert methods["API"]["status"] == provider_matrix.UNAVAILABLE
    assert methods["WEBSOCKET"]["status"] == provider_matrix.IMPLEMENTED


def test_funding_is_not_claimed_unavailable_at_provider_level():
    for provider in provider_matrix.provider_ids():
        row = next(item for item in provider_matrix.matrix(provider) if item.capability == "funding")
        assert row.status == provider_matrix.NOT_IMPLEMENTED
        assert "withdrawals remain disabled" in row.evidence



def test_all_catalogued_brokers_and_exchanges_live_in_the_single_venue_registry():
    expected = {
        "kucoin", "gate", "bitget", "htx", "crypto_com", "bingx", "deribit",
        "bitfinex", "whitebit", "phemex", "fxcm", "xm", "fp_markets",
        "tickmill", "admirals", "hfm", "avatrade", "roboforex",
    }
    assert expected <= set(VENUES)
    assert len(VENUES) >= 35
    assert set(provider_matrix.provider_ids()) == set(VENUES)
    for provider_id in expected:
        spec = VENUES[provider_id]
        assert spec.supports_orders is True, provider_id
        assert spec.execution_adapter is False, provider_id
    assert len(provider_matrix.provider_ids()) == len(VENUES)
    for provider_id in expected:
        spec = VENUES[provider_id]
        rows = {row.capability: row for row in provider_matrix.matrix(provider_id)}
        assert spec.implemented is False
        assert rows["provider_listed"].status == provider_matrix.IMPLEMENTED
        assert rows["adapter_code"].status == provider_matrix.NOT_IMPLEMENTED
        assert rows["submit"].status == provider_matrix.NOT_IMPLEMENTED



def test_provider_matrix_has_no_secondary_catalogue():
    summary = provider_matrix.summary()
    assert summary["providers"] == len(VENUES)
    assert summary["from_venue_registry"] == len(VENUES)
    assert summary["catalogued_only"] == 0



def test_fake_server_test_status_requires_a_provider_specific_fixture():
    binance = {row.capability: row for row in provider_matrix.matrix("binance")}
    assert binance["fake_server_tests"].status == provider_matrix.TESTED
    assert binance["fake_server_tests"].evidence == "tests/test_stage3_1_risk_enforcement.py"
    for provider_id in ("mt5", "deriv", "kucoin", "xm", "fxcm"):
        rows = {row.capability: row for row in provider_matrix.matrix(provider_id)}
        assert rows["fake_server_tests"].status == provider_matrix.NOT_IMPLEMENTED, provider_id



def test_declared_streaming_methods_are_not_claimed_until_stream_clients_exist():
    for venue in ("binance", "okx", "bybit", "coinbase", "mexc", "kraken"):
        methods = provider_matrix.connection_methods(VENUES[venue])
        assert methods["API"]["status"] == provider_matrix.IMPLEMENTED, venue
        assert methods["WEBSOCKET"]["status"] == provider_matrix.NOT_IMPLEMENTED, venue
    oanda = provider_matrix.connection_methods(VENUES["oanda"])
    assert oanda["API"]["status"] == provider_matrix.IMPLEMENTED
    assert oanda["STREAM"]["status"] == provider_matrix.NOT_IMPLEMENTED



def test_matrix_covers_every_registered_provider_and_capability():
    assert len(provider_matrix.CAPABILITIES) >= 18
    expected = set(provider_matrix.CAPABILITIES)
    for provider_id in provider_matrix.provider_ids():
        rows = provider_matrix.matrix(provider_id)
        assert {row.capability for row in rows} == expected, provider_id
