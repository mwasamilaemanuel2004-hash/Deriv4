"""OKX and Kraken adapters: signature verification, sizing, registry truth and connection flow."""

import base64
import uuid

import pytest

from decimal import Decimal

from app import kraken, okx
from app.config import settings
from app.providers import provider_by_id
from app.venue_http import VenueHttpError
from tests.fake_venue import (
    KRAKEN_KEY,
    KRAKEN_PRIVATE,
    OKX_KEY,
    OKX_PASSPHRASE,
    OKX_SECRET,
    FakeVenue,
)


@pytest.fixture()
def venue_settings():
    saved = settings.model_copy(deep=True)
    yield settings
    for field, value in saved.model_dump().items():
        setattr(settings, field, value)


def okx_creds(**overrides):
    values = {
        "okx_demo_api_key": OKX_KEY,
        "okx_demo_api_secret": OKX_SECRET,
        "okx_demo_passphrase": OKX_PASSPHRASE,
    }
    values.update(overrides)
    return values


def test_okx_account_signature_is_accepted_and_rejected(venue_settings):
    import asyncio

    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        venue_settings.okx_demo_api_key = OKX_KEY
        venue_settings.okx_demo_api_secret = OKX_SECRET
        venue_settings.okx_demo_passphrase = OKX_PASSPHRASE
        snapshot = asyncio.run(okx.account("demo"))
        assert snapshot["totalEq"] == "1250.5"
        assert snapshot["details"][0]["ccy"] == "USDT"

        from app.creds import Creds

        good = Creds(okx_creds())
        assert asyncio.run(okx.account("demo", good))["totalEq"] == "1250.5"

        with pytest.raises(VenueHttpError):
            asyncio.run(okx.account("demo", Creds(okx_creds(okx_demo_api_secret="wrong"))))


def test_okx_buy_is_quote_sized_and_sell_uses_the_last_price(venue_settings):
    import asyncio

    from app.creds import Creds

    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        creds = Creds(okx_creds())

        asyncio.run(okx.place_market_order("BTC-USDT", "BUY", "50", "demo", creds))
        buy = fake.server.last_order
        assert buy["sz"] == "50"
        assert buy["tgtCcy"] == "quote_ccy"

        asyncio.run(okx.place_market_order("BTC-USDT", "SELL", "50", "demo", creds))
        sell = fake.server.last_order
        assert sell["sz"] == "0.00100000"
        assert "tgtCcy" not in sell


def test_okx_requires_an_instrument_id(venue_settings):
    import asyncio

    from app.creds import Creds

    with FakeVenue() as fake:
        venue_settings.okx_url = fake.url
        with pytest.raises(okx.OkxError):
            asyncio.run(okx.place_market_order("BTCUSDT", "BUY", "50", "demo", Creds(okx_creds())))


def test_kraken_signature_is_accepted_and_rejected(venue_settings):
    import asyncio

    from app.creds import Creds

    with FakeVenue() as fake:
        venue_settings.kraken_url = fake.url
        venue_settings.kraken_api_key = KRAKEN_KEY
        venue_settings.kraken_api_private_key = KRAKEN_PRIVATE
        balances = asyncio.run(kraken.account("live"))
        assert balances["ZUSD"] == "1000.0000"

        good = Creds({"kraken_api_key": KRAKEN_KEY, "kraken_api_private_key": KRAKEN_PRIVATE})
        assert asyncio.run(kraken.account("live", good))["XXBT"] == "0.01000000"

        with pytest.raises(VenueHttpError):
            asyncio.run(
                kraken.account(
                    "live",
                    Creds(
                        {
                            "kraken_api_key": KRAKEN_KEY,
                            "kraken_api_private_key": base64.b64encode(b"wrong-secret-32-bytes-long!!!").decode(),
                        }
                    ),
                )
            )


def test_kraken_converts_quote_value_to_base_volume(venue_settings):
    import asyncio

    from app.creds import Creds

    with FakeVenue() as fake:
        venue_settings.kraken_url = fake.url
        creds = Creds({"kraken_api_key": KRAKEN_KEY, "kraken_api_private_key": KRAKEN_PRIVATE})
        result = asyncio.run(kraken.place_market_order("XBTUSDT", "BUY", "50", "live", creds))
        assert Decimal(fake.server.last_order["volume"]) == Decimal("0.001")
        assert fake.server.last_order["ordertype"] == "market"
        assert result["volume"] == "0.00100000"
        assert result["txid"] == ["KRAKEN-ORDER-1"]


def test_registry_tells_the_truth_about_okx_and_kraken():
    okx_row = provider_by_id("okx")
    kraken_row = provider_by_id("kraken")
    assert okx_row.status == "TESTED"
    assert set(okx_row.environments) == {"demo", "live"}
    assert "DEMO_TRADING" in okx_row.enabled_modes
    # Kraken has no sandbox: live trading only, and demo must not be offered.
    assert kraken_row.status == "TESTED"
    assert kraken_row.environments == ("live",)
    assert "DEMO_TRADING" not in kraken_row.enabled_modes


def test_okx_connection_validates_and_trades_through_its_own_keys(client, venue_settings):
    from tests.test_api import register

    account = register(client)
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
        body = created.json()
        assert body["connection_status"] == "connected"
        assert body["last_balance"]["totalEq"] == "1250.5"

        venue_settings.venue_orders_enabled = True
        placed = client.post(
            f"/api/connections/{body['id']}/orders",
            headers=account["headers"],
            json={"symbol": "BTC-USDT", "side": "BUY", "amount": "25"},
        )
        assert placed.status_code == 200, placed.text
        assert placed.json()["order"]["ordId"] == "okx-order-1"
        assert fake.server.last_order["sz"] == "25.00"


def test_kraken_demo_connection_is_refused_because_no_sandbox_exists(client):
    from tests.test_api import register

    account = register(client)
    response = client.post(
        "/api/connections",
        headers=account["headers"],
        json={
            "provider_id": "kraken",
            "account_name": "kraken-demo",
            "environment": "demo",
            "permission_mode": "READ_ONLY",
            "credentials": {"kraken_api_key": KRAKEN_KEY, "kraken_api_private_key": KRAKEN_PRIVATE},
        },
    )
    assert response.status_code == 409
    assert "not catalogued for demo" in response.text
