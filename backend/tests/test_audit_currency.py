"""Audit currency comes from metadata or stays unknown. It is never defaulted to USD."""

from __future__ import annotations

import support  # noqa: F401  (must be imported before app modules)

import pytest

from app.instruments.currency import KNOWN_QUOTES, audit_quote, resolve_quote


class TestResolveQuote:
    @pytest.mark.parametrize(
        "symbol,expected",
        [
            ("BTCUSDT", "USDT"),
            ("ETHUSDC", "USDC"),
            ("EURUSD", "USD"),
            ("GBPJPY", "JPY"),
            ("XAUUSD", "USD"),
            ("USDJPY", "JPY"),
            ("BTCETH", "ETH"),
            ("EURTZS", "TZS"),
        ],
    )
    def test_a_known_quote_suffix_is_resolved(self, symbol: str, expected: str) -> None:
        result = resolve_quote(symbol)
        assert result.quote == expected
        assert result.source == "suffix"

    @pytest.mark.parametrize("symbol", ["US500", "GER40", "AAPL", "DSE:NMB", "???", "USD"])
    def test_an_unknown_instrument_stays_unknown(self, symbol: str) -> None:
        result = resolve_quote(symbol)
        assert result.quote is None
        assert result.reason

    def test_an_empty_symbol_is_not_guessed(self) -> None:
        assert resolve_quote("   ").quote is None

    def test_the_catalogue_wins_over_the_suffix(self) -> None:
        result = resolve_quote("BTCUSDT", {"BTCUSDT": "USDT"})
        assert result.source == "catalogue"

    def test_a_catalogue_entry_may_describe_a_broker_suffix_symbol(self) -> None:
        result = resolve_quote("EURUSD.x", {"EURUSD.x": "USD"})
        assert (result.quote, result.source) == ("USD", "catalogue")

    @pytest.mark.parametrize("bad", ["", "US", "TOOLONG", "12", "U$D"])
    def test_an_invalid_catalogue_entry_is_ignored(self, bad: str) -> None:
        result = resolve_quote("EURUSD", {"EURUSD": bad})
        assert result.source == "suffix"
        assert result.quote == "USD"

    def test_the_longest_suffix_wins(self) -> None:
        assert resolve_quote("TOKENUSDT").quote == "USDT"
        assert "USDT" in KNOWN_QUOTES


class TestAuditQuote:
    def test_a_resolved_symbol_reports_its_currency(self) -> None:
        record = audit_quote("BTCUSDT")
        assert record["quote_currency"] == "USDT"
        assert record["resolved"] is True

    def test_an_unresolved_symbol_reports_none_not_usd(self) -> None:
        record = audit_quote("US500")
        assert record["quote_currency"] is None
        assert record["resolved"] is False
        assert record["quote_currency"] != "USD"
