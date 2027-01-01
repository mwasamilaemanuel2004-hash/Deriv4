"""Scopes are granted individually from the catalogue, and trading never implies funding."""

from __future__ import annotations

import support  # noqa: F401  (must be imported before app modules)


from app.accounts.scopes import (
    FUNDING_SCOPES,
    READ_SCOPES,
    TRADING_SCOPES,
    ConnectionMethod,
    Scope,
    capabilities_for,
    grant,
)
from app.accounts.venues import VENUES
from app.execution.context import AccountContext


def capabilities(venue: str):
    return capabilities_for(VENUES[venue])


class TestCatalogueDerivation:
    def test_every_catalogue_row_produces_capabilities(self) -> None:
        for venue in VENUES:
            assert capabilities(venue).venue == venue

    def test_a_terminal_is_reached_as_a_terminal_not_as_an_api(self) -> None:
        terminals = [v for v in ("mt4", "mt5") if v in VENUES]
        assert terminals
        for venue in terminals:
            facts = capabilities(venue)
            assert ConnectionMethod.API not in facts.methods
            if venue == "mt5":
                assert facts.methods == (ConnectionMethod.TERMINAL, ConnectionMethod.NO_API)
            else:
                assert facts.methods == (ConnectionMethod.MANUAL,)

    def test_unimplemented_provider_methods_are_catalogued_but_not_granted(self) -> None:
        unimplemented = [v for v in VENUES if not VENUES[v].implemented]
        assert unimplemented
        for venue in unimplemented:
            facts = capabilities(venue)
            assert facts.methods
            assert facts.supported == frozenset()
            assert facts.blocked_reason

    def test_no_provider_claims_funding(self) -> None:
        for venue in VENUES:
            assert not (capabilities(venue).supported & FUNDING_SCOPES), venue

    def test_orders_scopes_follow_the_order_capability(self) -> None:
        for venue, spec in VENUES.items():
            facts = capabilities(venue)
            has_trade = Scope.TRADE in facts.supported
            assert has_trade is spec.execution_adapter, venue

    def test_every_implemented_provider_can_read_its_account(self) -> None:
        for venue, spec in VENUES.items():
            if spec.implemented:
                assert Scope.READ_ACCOUNT in capabilities(venue).supported, venue


    def test_position_close_scope_requires_explicit_provider_support(self) -> None:
        for venue, spec in VENUES.items():
            supported = Scope.CLOSE_POSITIONS in capabilities(venue).supported
            assert supported is spec.supports_position_close, venue


class TestGrant:
    def test_trading_does_not_imply_withdrawal(self) -> None:
        supported = frozenset({Scope.READ_ACCOUNT, Scope.TRADE})
        result = grant({Scope.TRADE, Scope.WITHDRAW, Scope.DEPOSIT}, supported)
        assert result.granted == frozenset({Scope.TRADE})
        assert set(result.refused) == {Scope.WITHDRAW, Scope.DEPOSIT}
        assert not result.ok

    def test_an_unknown_scope_is_refused_by_default(self) -> None:
        result = grant({Scope.ACCOUNT_MANAGEMENT}, frozenset({Scope.READ_ACCOUNT}))
        assert result.granted == frozenset()
        assert Scope.ACCOUNT_MANAGEMENT in result.refused

    def test_requesting_everything_grants_only_the_supported_part(self) -> None:
        supported = frozenset({Scope.READ_ACCOUNT, Scope.READ_BALANCE})
        result = grant(set(Scope), supported)
        assert result.granted == supported
        assert len(result.refused) == len(set(Scope)) - len(supported)

    def test_granting_a_subset_is_clean(self) -> None:
        supported = frozenset(READ_SCOPES | TRADING_SCOPES)
        result = grant({Scope.READ_BALANCE, Scope.CANCEL_ORDERS}, supported)
        assert result.ok
        assert result.as_dict()["granted"] == ["CANCEL_ORDERS", "READ_BALANCE"]

    def test_scopes_are_grouped_for_the_ui(self) -> None:
        assert {scope.group for scope in READ_SCOPES} == {"read"}
        assert {scope.group for scope in TRADING_SCOPES} == {"trading"}
        assert {scope.group for scope in FUNDING_SCOPES} == {"funding"}



def test_provider_order_support_is_not_confused_with_a_shipped_adapter():
    deriv = capabilities("deriv")
    assert VENUES["deriv"].supports_orders is True
    assert VENUES["deriv"].execution_adapter is False
    assert Scope.TRADE not in deriv.supported
    assert Scope.TRADE in capabilities("binance").supported


def test_position_close_scope_requires_a_provider_specific_capability():
    mt5 = capabilities("mt5")
    assert VENUES["mt5"].execution_adapter is True
    assert VENUES["mt5"].supports_position_close is False
    assert Scope.TRADE in mt5.supported
    assert Scope.CANCEL_ORDERS in mt5.supported
    assert Scope.CLOSE_POSITIONS not in mt5.supported


def test_catalogued_rest_and_oauth_methods_are_not_hidden_as_manual_import():
    assert ConnectionMethod.API in capabilities("kucoin").methods
    assert capabilities("ctrader").methods == (ConnectionMethod.OAUTH2,)



def test_broker_catalogue_preserves_multiple_official_connection_routes():
    fp = set(capabilities("fp_markets").methods)
    assert fp == {ConnectionMethod.OAUTH2, ConnectionMethod.TERMINAL, ConnectionMethod.NO_API}
    ava = set(capabilities("avatrade").methods)
    assert ava == {ConnectionMethod.API, ConnectionMethod.TERMINAL, ConnectionMethod.NO_API}
    fxcm = set(capabilities("fxcm").methods)
    assert fxcm == {ConnectionMethod.API, ConnectionMethod.FIX}


def test_account_context_persists_the_provider_specific_connection_method():
    def context(venue: str) -> AccountContext:
        return AccountContext(
            user_id=1,
            venue=venue,
            environment="demo",
            connection_id=1,
            connection_label="test",
            permission="READ_ONLY",
            strategy_key="test",
        )

    assert context("binance").method == "API"
    assert context("deriv").method == "WEBSOCKET"
    assert context("mt5").method == "TERMINAL"
    assert context("ctrader").method == "OAUTH2"



def test_crypto_exchange_methods_distinguish_rest_from_unimplemented_websocket_streams():
    for venue in ("binance", "okx", "bybit", "coinbase", "mexc", "kraken"):
        methods = set(capabilities(venue).methods)
        assert methods == {ConnectionMethod.API, ConnectionMethod.WEBSOCKET}, venue
    oanda_methods = set(capabilities("oanda").methods)
    assert oanda_methods == {ConnectionMethod.API, ConnectionMethod.STREAM}
