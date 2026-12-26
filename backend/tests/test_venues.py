"""Venue registry, egress probe and the read-only Binance adapter."""

import pytest

from app import binance
from app.config import settings
from app.venues import VenueSpec, classify, probe_all, probe_venue, venue_by_id
from tests.fake_venue import FakeVenue


def test_classify_maps_venue_answers_to_readable_states():
    assert classify(200, None) == "reachable"
    assert classify(451, None) == "region_blocked"
    assert classify(401, None) == "auth_required"
    assert classify(403, None) == "denied"
    assert classify(405, None) == "auth_required"
    assert classify(530, None) == "edge_blocked"
    assert classify(500, None) == "unreachable"
    assert classify(None, "name or service not known") == "unreachable"


def test_registry_covers_the_requested_venues():
    ids = {venue.id for venue in [
        venue_by_id("deriv"),
        venue_by_id("binance"),
        venue_by_id("bybit"),
        venue_by_id("mt5_exness"),
        venue_by_id("oanda"),
        venue_by_id("fxcm"),
        venue_by_id("ibkr"),
        venue_by_id("ctrader"),
    ]}
    assert ids == {
        "deriv",
        "binance",
        "bybit",
        "mt5_exness",
        "oanda",
        "fxcm",
        "ibkr",
        "ctrader",
    }
    assert venue_by_id("deriv").trade_path == "implemented"
    assert venue_by_id("bybit").trade_path == "not implemented"
    assert all(venue.credentials for venue in [venue_by_id(v) for v in ("binance", "oanda", "ibkr")])
    assert venue_by_id("mt5_exness").notes.startswith("MT5 has no HTTP trading API")


def test_probe_reads_a_real_http_answer(client):
    with FakeVenue() as venue:
        spec = VenueSpec(
            id="fake_ok",
            name="Fake",
            asset_classes=("crypto",),
            market_data="http",
            trading="http",
            auth="none",
            probe_url=f"{venue.url}/ok",
            docs="http://example.invalid",
            credentials=(),
            notes="",
        )
        result = __import__("asyncio").run(probe_venue(spec))
        assert result["reachability"] == "reachable"
        assert result["http_status"] == 200

        blocked = VenueSpec(**{**spec.__dict__, "id": "fake_blocked", "probe_url": f"{venue.url}/blocked"})
        assert __import__("asyncio").run(probe_venue(blocked))["reachability"] == "region_blocked"

        unauthorised = VenueSpec(
            **{**spec.__dict__, "id": "fake_auth", "probe_url": f"{venue.url}/auth"}
        )
        assert __import__("asyncio").run(probe_venue(unauthorised))["reachability"] == "auth_required"

        denied = VenueSpec(**{**spec.__dict__, "id": "fake_denied", "probe_url": f"{venue.url}/denied"})
        assert __import__("asyncio").run(probe_venue(denied))["reachability"] == "denied"

        dead = VenueSpec(
            **{**spec.__dict__, "id": "fake_dead", "probe_url": "http://127.0.0.1:9/nothing"}
        )
        assert __import__("asyncio").run(probe_venue(dead))["reachability"] == "unreachable"

        cached = __import__("asyncio").run(
            probe_venue(VenueSpec(**{**spec.__dict__, "probe_url": "http://127.0.0.1:9/nothing"}))
        )
        assert cached["reachability"] == "reachable"

    assert __import__("asyncio").run(probe_all(("not_a_real_venue",))) == []


def test_binance_adapter_parses_ticker_and_symbols(client):
    with FakeVenue() as venue:
        original = settings.binance_data_url
        settings.binance_data_url = venue.url
        try:
            ticker = __import__("asyncio").run(binance.ticker_24h("btcusdt"))
            assert ticker["symbol"] == "BTCUSDT"
            assert ticker["last_price"] == "5730.42"
            assert ticker["venue"] == "binance"

            symbols = __import__("asyncio").run(binance.exchange_symbols())
            assert symbols == ["BTCUSDT", "ETHUSDT"]

            with pytest.raises(binance.SymbolNotFound):
                __import__("asyncio").run(binance.ticker_24h("NOTAPAIR"))
        finally:
            settings.binance_data_url = original


def test_venue_endpoints_are_authenticated_and_honest(client):
    from tests.test_api import register

    account = register(client)
    response = client.get("/api/venues?probe=false", headers=account["headers"])
    assert response.status_code == 200
    body = {venue["id"]: venue for venue in response.json()}
    assert set(body) == {"deriv", "binance", "bybit", "oanda", "fxcm", "ibkr", "ctrader", "mt5_exness"}
    assert body["deriv"]["trade_path"] == "implemented"
    assert body["binance"]["read_only_ready"] is True
    assert body["mt5_exness"]["trade_path"] == "not implemented"
    assert body["binance"]["probe"] is None

    not_wired = client.get(
        "/api/venues/bybit/ticker?symbol=BTCUSDT", headers=account["headers"]
    )
    assert not_wired.status_code == 501

    unknown = client.get("/api/venues/dogecoin/ticker?symbol=X", headers=account["headers"])
    assert unknown.status_code == 404

    from tests.fake_venue import FakeVenue

    with FakeVenue() as fake:
        original = settings.binance_data_url
        settings.binance_data_url = fake.url
        try:
            priced = client.get(
                "/api/venues/binance/ticker?symbol=BTCUSDT", headers=account["headers"]
            )
            assert priced.status_code == 200
            assert priced.json()["last_price"] == "5730.42"

            missing = client.get(
                "/api/venues/binance/ticker?symbol=NOPEUSDT", headers=account["headers"]
            )
            assert missing.status_code == 404
        finally:
            settings.binance_data_url = original

    client.cookies.clear()
    anonymous = client.get("/api/venues?probe=false")
    assert anonymous.status_code == 401
