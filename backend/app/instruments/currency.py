"""Quote currency resolution that refuses to guess.

An order audit record that says "USD" for an instrument that settles in USDT, JPY or TZS is a false
statement about money. This resolves the quote currency from an explicit catalogue first and from a
closed set of known quote assets second; anything else returns ``None`` with the reason, and callers
must record "currency unavailable" instead of defaulting.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

# Assets that appear as the quote side of instruments this platform actually handles.
KNOWN_QUOTES: frozenset[str] = frozenset(
    {
        "USD",
        "USDT",
        "USDC",
        "EUR",
        "GBP",
        "JPY",
        "CHF",
        "AUD",
        "CAD",
        "NZD",
        "CNH",
        "INR",
        "TZS",
        "KES",
        "UGX",
        "ZAR",
        "NGN",
        "BRL",
        "MXN",
        "SGD",
        "HKD",
        "BTC",
        "ETH",
        "XAU",
        "XAG",
    }
)


@dataclass(frozen=True)
class ResolvedCurrency:
    symbol: str
    quote: str | None
    source: str
    reason: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "quote_currency": self.quote,
            "source": self.source,
            "resolved": self.quote is not None,
            "reason": self.reason or None,
        }


def _normalise(symbol: str) -> str:
    return "".join(character for character in symbol.upper() if character.isalnum())


def _valid_code(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    code = value.strip().upper()
    if not 3 <= len(code) <= 5 or not code.isalpha():
        return None
    return code


def resolve_quote(symbol: str, catalogue: Mapping[str, str] | None = None) -> ResolvedCurrency:
    """Catalogue first, then the longest known quote suffix. Never a default currency."""
    if not symbol or not symbol.strip():
        return ResolvedCurrency(str(symbol), None, "none", "empty symbol")
    normalised = _normalise(symbol)
    if catalogue:
        declared = _valid_code(catalogue.get(symbol)) or _valid_code(catalogue.get(normalised))
        if declared:
            return ResolvedCurrency(symbol, declared, "catalogue")
    matches = [quote for quote in KNOWN_QUOTES if normalised.endswith(quote) and len(normalised) > len(quote)]
    if not matches:
        return ResolvedCurrency(symbol, None, "none", "no catalogue entry and no known quote suffix")
    longest = max(matches, key=len)
    return ResolvedCurrency(symbol, longest, "suffix")


def audit_quote(symbol: str, catalogue: Mapping[str, str] | None = None) -> dict[str, object]:
    """The value to put on an audit record. ``None`` means unknown, and stays unknown."""
    return resolve_quote(symbol, catalogue).as_dict()
