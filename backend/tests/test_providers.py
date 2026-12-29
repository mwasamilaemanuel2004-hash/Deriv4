"""Provider catalogue integrity, and the permission gate that makes the catalogue functional."""

from dataclasses import replace

import pytest

from app import main
from app.providers import (
    DEMO_TRADING,
    LIVE_TRADING,
    METHODS,
    PERMISSION_MODES,
    STATUSES,
    all_providers,
    provider_by_id,
)
from app.venues import VENUES, venue_by_id


def test_catalogue_rows_are_complete_and_consistent():
    rows = all_providers()
    ids = [row.id for row in rows]
    assert len(ids) == len(set(ids)), "duplicate provider ids"
    assert len(rows) >= 30, "the catalogue must cover the agreed providers"

    for row in rows:
        assert row.official_url.startswith("https://"), row.id
        assert row.methods, row.id
        assert set(row.methods) <= set(METHODS), row.id
        assert set(row.permission_modes) <= set(PERMISSION_MODES), row.id
        assert set(row.enabled_modes) <= set(row.permission_modes), row.id
        assert row.status in STATUSES, row.id
        assert row.environments, row.id
        assert row.category in {"exchange", "broker", "terminal", "market"}, row.id
        assert row.notes, row.id

    assert {"binance", "bybit", "oanda", "deriv", "mt5_exness", "fxcm", "ibkr", "ctrader"} <= set(ids)
    categories = {row.category for row in rows}
    assert categories == {"exchange", "broker", "terminal", "market"}


def test_every_venue_has_exactly_one_catalogue_row():
    venue_ids = [venue.id for venue in VENUES]
    rows = [row for row in all_providers() if row.venue_id]
    assert [row.venue_id for row in rows] == venue_ids


def test_only_venues_with_an_adapter_claim_trading_permissions():
    for row in all_providers():
        if row.venue_id is None:
            # The provider may offer trading, but Deriv4 cannot enable what it has no adapter for.
            assert DEMO_TRADING not in row.enabled_modes, row.id
            assert LIVE_TRADING not in row.enabled_modes, row.id
            assert row.status != "TESTED", row.id
        else:
            venue = venue_by_id(row.venue_id)
            trading = venue.demo.order_ready or venue.live.order_ready
            # Per environment: a provider without a sandbox must not enable demo trading.
            assert (DEMO_TRADING in row.enabled_modes) is venue.demo.order_ready, row.id
            assert (LIVE_TRADING in row.enabled_modes) is venue.live.order_ready, row.id
            assert (row.status == "TESTED") is trading, row.id
            if trading:
                assert ("demo" in row.environments) is venue.demo.order_ready, row.id


def test_catalogue_never_claims_verified_or_active():
    allowed = {"IMPLEMENTED", "TESTED", "NOT_IMPLEMENTED", "BLOCKED", "DATA_REQUIRED"}
    assert {row.status for row in all_providers()} <= allowed


def test_providers_endpoint_lists_the_catalogue(client):
    from tests.test_api import register

    account = register(client)
    response = client.get("/api/providers", headers=account["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["providers"]) == len(all_providers())
    assert sum(body["categories"].values()) == len(body["providers"])
    assert sum(body["statuses"].values()) == len(body["providers"])
    by_id = {row["id"]: row for row in body["providers"]}
    assert by_id["binance"]["order_ready"] is True
    assert by_id["binance"]["adapters"] == ["app/binance.py", "app/binance_spot.py"]
    assert by_id["gateio"]["order_ready"] is False
    assert by_id["gateio"]["status"] == "NOT_IMPLEMENTED"
    assert by_id["gateio"]["adapters"] == []
    assert by_id["gateio"]["enabled_modes"] == ["MANUAL_ONLY"]
    assert "DEMO_TRADING" in by_id["gateio"]["permission_modes"]
    # Kraken ships live-only: no sandbox means no demo connection is offered.
    assert by_id["kraken"]["order_ready"] is True
    assert by_id["kraken"]["environments"] == ["live"]
    assert "DEMO_TRADING" not in by_id["kraken"]["enabled_modes"]
    assert by_id["okx"]["environments"] == ["demo", "live"]
    assert "LIVE_TRADING" in by_id["binance"]["enabled_modes"]
    assert "LIVE_TRADING" in body["permission_modes"]

    client.cookies.clear()
    assert client.get("/api/providers").status_code == 401


def test_permission_gate_blocks_a_venue_that_does_not_declare_live_trading(monkeypatch):
    """The capability matrix is enforced, not displayed: drop LIVE_TRADING and live orders are refused."""
    real = provider_by_id("binance")
    monkeypatch.setattr(
        main,
        "provider_by_id",
        lambda provider_id: replace(real, enabled_modes=(DEMO_TRADING,))
        if provider_id == "binance"
        else provider_by_id(provider_id),
    )

    from app.config import settings

    monkeypatch.setattr(settings, "venue_orders_enabled", True)
    monkeypatch.setattr(settings, "venue_live_enabled", "binance")
    monkeypatch.setattr(settings, "execution_halted", False)
    monkeypatch.setattr(settings, "binance_api_key", "k")
    monkeypatch.setattr(settings, "binance_api_secret", "s")
    monkeypatch.setattr(settings, "binance_live_api_key", "k")
    monkeypatch.setattr(settings, "binance_live_api_secret", "s")

    assert main.provider_supports("binance", "demo") is True
    assert main.provider_supports("binance", "live") is False

    with pytest.raises(main.HTTPException) as excinfo:
        main.venue_config_guard("binance", "live")
    assert excinfo.value.status_code == 409
    assert "LIVE_TRADING" in str(excinfo.value.detail)

    main.venue_config_guard("binance", "demo")


def test_unknown_provider_is_not_order_capable():
    assert main.provider_supports("not-a-provider", "demo") is False
    assert provider_by_id("not-a-provider") is None
