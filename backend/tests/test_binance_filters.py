"""Binance instrument filters: the checks that decide whether an order would be rejected for precision."""

import asyncio
from decimal import Decimal

from app import binance_spot
from tests.fake_venue import EXCHANGE_INFO, FakeVenue


def rules(symbol: str = "BTCUSDT") -> binance_spot.SymbolRules:
    return binance_spot.parse_symbol_rules(EXCHANGE_INFO)[symbol]


def test_filters_are_parsed_into_decimals():
    btc = rules()
    assert btc.tradable is True
    assert btc.tick_size == Decimal("0.01")
    assert btc.step_size == Decimal("0.00001")
    assert btc.min_qty == Decimal("0.00001")
    assert btc.min_notional == Decimal("5")


def test_a_well_formed_order_passes():
    assert binance_spot.check_order(rules(), Decimal("0.001"), Decimal("30000")) == []


def test_a_quantity_off_the_step_size_is_refused_with_the_reason():
    problems = binance_spot.check_order(rules(), Decimal("0.001005"), Decimal("30000"))
    assert len(problems) == 1
    assert "step size" in problems[0]


def test_a_price_off_the_tick_size_is_refused():
    problems = binance_spot.check_order(rules(), Decimal("0.001"), Decimal("30000.005"))
    assert any("tick size" in problem for problem in problems)


def test_an_order_below_the_minimum_notional_is_refused():
    problems = binance_spot.check_order(rules(), Decimal("0.0001"), Decimal("30000"))
    assert any("below the minimum 5" in problem for problem in problems)


def test_a_symbol_that_is_not_trading_is_refused_before_any_arithmetic():
    delisted = rules("DELISTEDUSDT")
    problems = binance_spot.check_order(delisted, Decimal("1"), Decimal("1"))
    assert problems == ["DELISTEDUSDT is BREAK, not TRADING"]


def test_exchange_info_is_read_from_the_configured_environment(venue_settings):
    with FakeVenue() as fake:
        venue_settings.binance_demo_url = fake.url
        parsed = asyncio.run(binance_spot.exchange_info("demo"))
    assert set(parsed) == {"BTCUSDT", "ETHUSDT", "DELISTEDUSDT"}
    assert parsed["ETHUSDT"].step_size == Decimal("0.0001")
