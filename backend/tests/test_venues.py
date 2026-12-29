"""Venue registry, egress probe, and demo/live order paths for Binance and OANDA."""

import asyncio
from decimal import Decimal

import pytest

from app import binance, binance_spot, bybit, mt5_bridge, oanda
from app.config import settings
from app.venue_http import VenueHttpError
from app.venues import VenueSpec, classify, credentials_present, orders_allowed, probe_all, probe_env, venue_by_id
from tests.fake_venue import (
    BINANCE_KEY,
    BINANCE_SECRET,
    BRIDGE_SECRET,
    BYBIT_KEY,
    BYBIT_SECRET,
    OANDA_ACCOUNT,
    OANDA_TOKEN,
    FakeBridge,
    FakeVenue,
)


@pytest.fixture()
def venue_settings():
    """Point both venues at local fakes and restore the real settings afterwards."""
    saved = settings.model_copy(deep=True)
    yield settings
    for field, value in saved.model_dump().items():
        setattr(settings, field, value)


def test_classify_maps_venue_answers_to_readable_states():
    assert classify(200, None) == "reachable"
    assert classify(451, None) == "region_blocked"
    assert classify(530, None) == "edge_blocked"
    assert classify(401, None) == "auth_required"
    assert classify(405, None) == "auth_required"
    assert classify(403, None) == "denied"
    assert classify(500, None) == "unreachable"
    assert classify(None, "name or service not known") == "unreachable"


def test_every_venue_has_a_demo_and_a_live_environment():
    expected = {"deriv", "binance", "bybit", "oanda", "fxcm", "ibkr", "ctrader", "mt5_exness"}
    assert {venue.id for venue in [venue_by_id(v) for v in expected]} == expected
    for venue_id in expected:
        venue = venue_by_id(venue_id)
        modes = [env.mode for env in venue.environments()]
        assert modes == ["demo", "live"]
        for env in venue.environments():
            assert env.host and env.probe_url and env.credentials and env.notes

    assert venue_by_id("deriv").demo.order_ready and venue_by_id("deriv").live.order_ready
    assert venue_by_id("binance").demo.order_ready and venue_by_id("binance").live.order_ready
    assert venue_by_id("oanda").demo.order_ready and venue_by_id("oanda").live.order_ready
    assert venue_by_id("bybit").demo.order_ready
    assert venue_by_id("binance").demo.host == "testnet.binance.vision"
    assert venue_by_id("binance").live.host == "api.binance.com"
    assert venue_by_id("oanda").demo.host == "api-fxpractice.oanda.com"
    assert venue_by_id("oanda").live.host == "api-fxtrade.oanda.com"
    assert venue_by_id("mt5_exness").demo.credentials != venue_by_id("mt5_exness").live.credentials


def test_orders_need_the_master_switch_and_live_needs_the_allowlist(venue_settings):
    venue_settings.venue_orders_enabled = False
    assert orders_allowed("binance", "demo") is False
    venue_settings.venue_orders_enabled = True
    venue_settings.venue_live_enabled = ""
    assert orders_allowed("binance", "demo") is True
    assert orders_allowed("binance", "live") is False
    venue_settings.venue_live_enabled = "binance, oanda"
    assert orders_allowed("binance", "live") is True
    assert orders_allowed("oanda", "live") is True
    assert orders_allowed("bybit", "live") is False


def test_credentials_presence_is_per_environment(venue_settings):
    venue_settings.binance_api_key = BINANCE_KEY
    venue_settings.binance_api_secret = BINANCE_SECRET
    venue_settings.binance_live_api_key = ""
    venue_settings.binance_live_api_secret = ""
    assert credentials_present("binance", "demo") is True
    assert credentials_present("binance", "live") is False


def test_probe_reads_a_real_http_answer(client):
    from app.venues import EnvSpec

    base = venue_by_id("binance")

    def spec(venue_id: str, path: str) -> tuple[VenueSpec, EnvSpec]:
        env = EnvSpec(mode="demo", host="fake", probe_url=path, credentials=(), notes="")
        return (
            VenueSpec(
                id=venue_id,
                name="Fake",
                asset_classes=("crypto",),
                market_data="http",
                trading="http",
                auth="none",
                docs="http://example.invalid",
                demo=env,
                live=env,
                notes="",
            ),
            env,
        )

    with FakeVenue() as venue:
        cases = {
            "ok": "reachable",
            "blocked": "region_blocked",
            "auth": "auth_required",
            "denied": "denied",
        }
        for name in cases:
            subject, env = spec(f"fake_{name}", f"{venue.url}/{name}")
            assert asyncio.run(probe_env(subject, env))["reachability"] == cases[name]

        subject, env = spec("fake_dead", "http://127.0.0.1:9/nothing")
        assert asyncio.run(probe_env(subject, env))["reachability"] == "unreachable"

    assert base.demo.probe_url == "https://testnet.binance.vision/api/v3/time"
    assert asyncio.run(probe_all(("not_a_real_venue",))) == []


def test_binance_client_signs_and_parses(client, venue_settings):
    with FakeVenue() as fake:
        venue_settings.binance_demo_url = fake.url
        venue_settings.binance_api_key = BINANCE_KEY
        venue_settings.binance_api_secret = BINANCE_SECRET

        account = asyncio.run(binance_spot.account("demo"))
        assert account["can_trade"] is True
        assert [b["asset"] for b in account["balances"]] == ["BTC", "USDT"]

        order = asyncio.run(binance_spot.place_market_order("btcusdt", "buy", "50", "demo"))
        assert order["order_id"] == 987654
        assert order["status"] == "FILLED"

        venue_settings.binance_api_secret = "wrong-secret"
        with pytest.raises(binance_spot.VenueHttpError):
            asyncio.run(binance_spot.account("demo"))


def test_binance_live_uses_the_live_host(venue_settings):
    with FakeVenue() as demo_fake, FakeVenue() as live_fake:
        venue_settings.binance_demo_url = demo_fake.url
        venue_settings.binance_live_url = live_fake.url
        venue_settings.binance_api_key = BINANCE_KEY
        venue_settings.binance_api_secret = BINANCE_SECRET
        venue_settings.binance_live_api_key = BINANCE_KEY
        venue_settings.binance_live_api_secret = BINANCE_SECRET

        assert asyncio.run(binance_spot.account("demo"))["host"] == demo_fake.url
        assert asyncio.run(binance_spot.account("live"))["host"] == live_fake.url


def test_oanda_client_uses_token_and_prices_the_order(client, venue_settings):
    with FakeVenue() as fake:
        venue_settings.oanda_demo_url = fake.url
        venue_settings.oanda_account_id = OANDA_ACCOUNT
        venue_settings.oanda_api_token = OANDA_TOKEN

        summary = asyncio.run(oanda.account_summary("demo"))
        assert summary["balance"] == "10000.0000"

        assert asyncio.run(oanda.notional("EUR_USD", 1000, "demo")) == Decimal("1100.10")

        fill = asyncio.run(oanda.place_market_order("EUR_USD", -500, "demo"))
        assert fill["order_id"] == "6371"
        assert fill["trade_opened"] == "6372"

        venue_settings.oanda_api_token = "bad"
        with pytest.raises(oanda.VenueHttpError):
            asyncio.run(oanda.account_summary("demo"))


def test_venue_list_reports_both_environments(client):
    from tests.test_api import register

    account = register(client)
    response = client.get("/api/venues?probe=false", headers=account["headers"])
    assert response.status_code == 200
    body = {venue["id"]: venue for venue in response.json()}
    assert set(body) == {
        "deriv", "binance", "bybit", "okx", "kraken", "oanda", "fxcm", "ibkr", "ctrader", "mt5_exness",
    }
    for venue in body.values():
        assert [env["mode"] for env in venue["environments"]] == ["demo", "live"]
    assert body["deriv"]["trade_path"] == "implemented"
    assert body["binance"]["environments"][0]["host"] == "testnet.binance.vision"
    assert body["binance"]["environments"][1]["host"] == "api.binance.com"
    assert body["bybit"]["environments"][0]["order_ready"] is True
    assert body["ibkr"]["environments"][0]["order_ready"] is False
    assert body["okx"]["environments"][0]["order_ready"] is True
    # Kraken publishes no spot sandbox, so its demo environment must not claim to route orders.
    assert body["kraken"]["environments"][0]["order_ready"] is False
    assert body["kraken"]["environments"][1]["order_ready"] is True

    not_wired = client.get("/api/venues/bybit/ticker?symbol=BTCUSDT", headers=account["headers"])
    assert not_wired.status_code == 501
    unknown = client.get("/api/venues/dogecoin/ticker?symbol=X", headers=account["headers"])
    assert unknown.status_code == 404
    client.cookies.clear()
    assert client.get("/api/venues?probe=false").status_code == 401


def test_demo_venue_order_is_gated_audited_and_signed(client, venue_settings):
    from app.models import OrderAudit
    from tests.test_api import register

    account = register(client)
    with FakeVenue() as fake:
        venue_settings.binance_demo_url = fake.url
        venue_settings.binance_api_key = BINANCE_KEY
        venue_settings.binance_api_secret = BINANCE_SECRET
        venue_settings.venue_orders_enabled = False

        off = client.post(
            "/api/venues/binance/demo/orders",
            headers=account["headers"],
            json={"symbol": "BTCUSDT", "side": "BUY", "quote_amount": "50"},
        )
        assert off.status_code == 409

        venue_settings.venue_orders_enabled = True
        too_big = client.post(
            "/api/venues/binance/demo/orders",
            headers=account["headers"],
            json={"symbol": "BTCUSDT", "side": "BUY", "quote_amount": "5000"},
        )
        assert too_big.status_code == 422
        too_small = client.post(
            "/api/venues/binance/demo/orders",
            headers=account["headers"],
            json={"symbol": "BTCUSDT", "side": "BUY", "quote_amount": "1"},
        )
        assert too_small.status_code == 422

        live_blocked = client.post(
            "/api/venues/binance/live/orders",
            headers=account["headers"],
            json={"symbol": "BTCUSDT", "side": "BUY", "quote_amount": "50"},
        )
        assert live_blocked.status_code == 409

        placed = client.post(
            "/api/venues/binance/demo/orders",
            headers=account["headers"],
            json={"symbol": "BTCUSDT", "side": "BUY", "quote_amount": "50"},
        )
        assert placed.status_code == 200, placed.text
        body = placed.json()
        assert body["venue"] == "binance" and body["mode"] == "demo"
        assert body["order"]["order_id"] == 987654
        assert body["stake"] == "50.00"

        audit = client.get("/api/audit/orders", headers=account["headers"]).json()
        venues = [row for row in audit if row["source"] == "binance-demo"]
        assert venues and venues[0]["outcome"] == "submitted"
        assert venues[0]["account_type"] == "demo"

        venue_settings.binance_api_secret = "wrong-secret"
        rejected = client.post(
            "/api/venues/binance/demo/orders",
            headers=account["headers"],
            json={"symbol": "BTCUSDT", "side": "SELL", "quote_amount": "50"},
        )
        assert rejected.status_code == 502
        audit = client.get("/api/audit/orders", headers=account["headers"]).json()
        assert any(row["source"] == "binance-demo" and row["outcome"] == "rejected" for row in audit)
    assert OrderAudit.__tablename__ == "order_audit"


def test_oanda_demo_order_is_priced_and_recorded(client, venue_settings):
    from tests.test_api import register

    account = register(client)
    with FakeVenue() as fake:
        venue_settings.oanda_demo_url = fake.url
        venue_settings.oanda_account_id = OANDA_ACCOUNT
        venue_settings.oanda_api_token = OANDA_TOKEN
        venue_settings.venue_orders_enabled = True
        venue_settings.venue_live_enabled = ""

        live_blocked = client.post(
            "/api/venues/oanda/live/orders",
            headers=account["headers"],
            json={"instrument": "EUR_USD", "units": 1000},
        )
        assert live_blocked.status_code == 409

        oversized = client.post(
            "/api/venues/oanda/demo/orders",
            headers=account["headers"],
            json={"instrument": "EUR_USD", "units": -1000},
        )
        assert oversized.status_code == 422

        placed = client.post(
            "/api/venues/oanda/demo/orders",
            headers=account["headers"],
            json={"instrument": "EUR_USD", "units": -60},
        )
        assert placed.status_code == 200, placed.text
        body = placed.json()
        assert body["order"]["order_id"] == "6371"
        assert body["stake"] == "66.01"

        audit = client.get("/api/audit/orders", headers=account["headers"]).json()
        assert any(row["source"] == "oanda-demo" and row["contract_type"] == "SELL" for row in audit)


def test_kill_switch_blocks_venue_orders(client, venue_settings):
    from tests.test_api import register

    account = register(client)
    with FakeVenue() as fake:
        venue_settings.binance_demo_url = fake.url
        venue_settings.binance_api_key = BINANCE_KEY
        venue_settings.binance_api_secret = BINANCE_SECRET
        venue_settings.venue_orders_enabled = True
        venue_settings.execution_halted = True

        response = client.post(
            "/api/venues/binance/demo/orders",
            headers=account["headers"],
            json={"symbol": "BTCUSDT", "side": "BUY", "quote_amount": "50"},
        )
        assert response.status_code == 503


def test_every_venue_in_the_table_that_ships_an_adapter_is_order_ready():
    for venue_id in ("deriv", "binance", "bybit", "oanda", "mt5_exness"):
        venue = venue_by_id(venue_id)
        assert venue.demo.order_ready and venue.live.order_ready, venue_id
    for venue_id in ("fxcm", "ibkr", "ctrader"):
        venue = venue_by_id(venue_id)
        assert not venue.demo.order_ready and not venue.live.order_ready, venue_id
        assert venue.trade_path == "not implemented"


def test_bybit_client_signs_headers_and_parses_wallet(client, venue_settings):
    with FakeVenue() as fake:
        venue_settings.bybit_demo_url = fake.url
        venue_settings.bybit_demo_api_key = BYBIT_KEY
        venue_settings.bybit_demo_api_secret = BYBIT_SECRET

        account = asyncio.run(bybit.account("demo"))
        assert account["balances"] == [
            {"asset": "USDT", "wallet_balance": "250.5", "available": None, "equity": "250.5"}
        ]

        order = asyncio.run(bybit.place_market_order("btcusdt", "buy", "50", "demo"))
        assert order["order_id"] == "bybit-order-1"

        venue_settings.bybit_demo_api_secret = "wrong"
        with pytest.raises((bybit.BybitError, VenueHttpError)):
            asyncio.run(bybit.account("demo"))


def test_bybit_live_uses_the_live_host(venue_settings):
    with FakeVenue() as demo_fake, FakeVenue() as live_fake:
        venue_settings.bybit_demo_url = demo_fake.url
        venue_settings.bybit_live_url = live_fake.url
        venue_settings.bybit_demo_api_key = BYBIT_KEY
        venue_settings.bybit_demo_api_secret = BYBIT_SECRET
        venue_settings.bybit_api_key = BYBIT_KEY
        venue_settings.bybit_api_secret = BYBIT_SECRET

        assert asyncio.run(bybit.account("demo"))["host"] == demo_fake.url
        assert asyncio.run(bybit.account("live"))["host"] == live_fake.url


def test_mt5_bridge_signs_the_body_and_prices_the_order(client, venue_settings):
    with FakeBridge() as bridge:
        venue_settings.mt5_demo_bridge_url = bridge.url
        venue_settings.mt5_bridge_secret = BRIDGE_SECRET

        account = asyncio.run(mt5_bridge.account("demo"))
        assert account["login"] == 51234567
        assert account["balance"] == 10000.0

        assert asyncio.run(mt5_bridge.notional("EURUSD", Decimal("0.01"), "demo")) == Decimal("1100.10")

        fill = asyncio.run(
            mt5_bridge.place_market_order("EURUSD", "BUY", Decimal("0.01"), "demo")
        )
        assert fill["ticket"] == 987654

        venue_settings.mt5_bridge_secret = "wrong"
        with pytest.raises((mt5_bridge.Mt5BridgeError, VenueHttpError)):
            asyncio.run(mt5_bridge.account("demo"))


def test_bybit_demo_order_is_gated_and_audited(client, venue_settings):
    from tests.test_api import register

    account = register(client)
    with FakeVenue() as fake:
        venue_settings.bybit_demo_url = fake.url
        venue_settings.bybit_demo_api_key = BYBIT_KEY
        venue_settings.bybit_demo_api_secret = BYBIT_SECRET
        venue_settings.venue_orders_enabled = True
        venue_settings.venue_live_enabled = ""

        live_blocked = client.post(
            "/api/venues/bybit/live/orders",
            headers=account["headers"],
            json={"symbol": "BTCUSDT", "side": "BUY", "quote_amount": "50"},
        )
        assert live_blocked.status_code == 409

        placed = client.post(
            "/api/venues/bybit/demo/orders",
            headers=account["headers"],
            json={"symbol": "BTCUSDT", "side": "SELL", "quote_amount": "50"},
        )
        assert placed.status_code == 200, placed.text
        assert placed.json()["order"]["order_id"] == "bybit-order-1"

        audit = client.get("/api/audit/orders", headers=account["headers"]).json()
        assert any(row["source"] == "bybit-demo" and row["outcome"] == "submitted" for row in audit)


def test_mt5_demo_order_is_priced_gated_and_audited(client, venue_settings):
    from tests.test_api import register

    account = register(client)
    with FakeBridge() as bridge:
        venue_settings.mt5_demo_bridge_url = bridge.url
        venue_settings.mt5_bridge_secret = BRIDGE_SECRET
        venue_settings.venue_orders_enabled = True
        venue_settings.venue_live_enabled = ""

        missing_bridge = client.post(
            "/api/venues/mt5_exness/live/orders",
            headers=account["headers"],
            json={"symbol": "EURUSD", "side": "BUY", "volume": "0.01"},
        )
        assert missing_bridge.status_code in (409, 502)

        oversized = client.post(
            "/api/venues/mt5_exness/demo/orders",
            headers=account["headers"],
            json={"symbol": "EURUSD", "side": "BUY", "volume": "1"},
        )
        assert oversized.status_code == 422

        placed = client.post(
            "/api/venues/mt5_exness/demo/orders",
            headers=account["headers"],
            json={"symbol": "EURUSD", "side": "BUY", "volume": "0.0002"},
        )
        assert placed.status_code == 200, placed.text
        body = placed.json()
        assert body["order"]["ticket"] == 987654
        assert Decimal(body["stake"]) == Decimal("22.00")

        audit = client.get("/api/audit/orders", headers=account["headers"]).json()
        assert any(row["source"] == "mt5_exness-demo" for row in audit)


def test_mt5_orders_refuse_when_the_bridge_is_not_configured(client, venue_settings):
    from tests.test_api import register

    account = register(client)
    venue_settings.venue_orders_enabled = True
    venue_settings.mt5_demo_bridge_url = ""
    venue_settings.mt5_bridge_secret = BRIDGE_SECRET

    response = client.post(
        "/api/venues/mt5_exness/demo/orders",
        headers=account["headers"],
        json={"symbol": "EURUSD", "side": "BUY", "volume": "0.01"},
    )
    assert response.status_code == 409
    assert "MT5_DEMO_BRIDGE_URL" in response.text
