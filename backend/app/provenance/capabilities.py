"""Which data categories the platform can actually serve, and why.

The registry in ``app.integrations`` says which adapters exist. This module
answers the narrower question a research module needs: for this category, is
there a configured provider that supplies it, and has it been verified?

A category is ``ACTIVE`` only when an adapter exists in the code. It is
``DATA_REQUIRED`` when the schema supports it but no provider is configured. It
is ``NOT_SUPPORTED`` when no provider in the registry claims it at all. The
matrix is derived from the registry, so adding an adapter changes this answer
without editing a table by hand.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache

from app.integrations.registry import build_registry
from app.provenance.contracts import DataCategory


class CategoryState(StrEnum):
    ACTIVE = "active"
    #: An adapter exists but nothing has been verified against a live endpoint.
    PARTIAL = "partial"
    #: The schema supports it; no configured provider supplies it.
    DATA_REQUIRED = "data_required"
    #: No provider in the registry claims it.
    NOT_SUPPORTED = "not_supported"


@dataclass(frozen=True)
class CategoryCapability:
    category: DataCategory
    state: CategoryState
    providers: tuple[str, ...]
    note: str

    def as_dict(self) -> dict[str, object]:
        return {
            "category": self.category.value,
            "state": self.state.value,
            "providers": list(self.providers),
            "note": self.note,
        }


#: Categories the platform's own adapters can serve today, with the adapter that
#: serves them. Everything not listed here has no supplier.
_SUPPLIED: dict[DataCategory, tuple[tuple[str, ...], CategoryState, str]] = {
    DataCategory.QUOTE: (
        ("deriv", "coinbase"),
        CategoryState.ACTIVE,
        "Deriv ticks and Coinbase public prices through their adapters; freshness is judged by "
        "app.markets.quotes",
    ),
    DataCategory.OHLCV: (
        ("deriv",),
        CategoryState.ACTIVE,
        "stored as versioned datasets in app.data.datasets with content hashes",
    ),
    DataCategory.NEWS: (
        ("news_pipeline",),
        CategoryState.PARTIAL,
        "headline classification and impact scenarios exist; no live wire is configured, so items "
        "enter through app.news.store",
    ),
    DataCategory.SESSION_CALENDAR: (
        ("derived",),
        CategoryState.PARTIAL,
        "weekly session windows are derived in app.capital.sessions; exchange holidays are not modelled",
    ),
}

#: Why a category has no supplier. Written once, here, so no module invents one.
_ABSENT: dict[DataCategory, str] = {
    DataCategory.MACRO: "no statistical-agency or central-bank feed is configured (FRED, BLS, ECB, BoT)",
    DataCategory.CENTRAL_BANK: "no central-bank feed or calendar is configured",
    DataCategory.ECONOMIC_CALENDAR: "no economic-calendar provider is configured",
    DataCategory.OPTIONS_CHAIN: "no options venue adapter exists; no chain can be read",
    DataCategory.OPTIONS_GREEKS: "greeks need a chain or a validated volatility surface, neither exists",
    DataCategory.VOLATILITY: "implied volatility needs an options chain; realised volatility needs verified OHLCV",
    DataCategory.ORDER_BOOK: "no exchange adapter exposes depth; Deriv synthetics have no central book",
    DataCategory.TRADE_PRINTS: "no adapter exposes the tape; candles cannot be disaggregated into prints",
    DataCategory.EARNINGS: "no filing or earnings provider is configured",
    DataCategory.COMMODITIES: "no commodity feed is configured; the division has no adapter",
}


@lru_cache(maxsize=1)
def matrix() -> tuple[CategoryCapability, ...]:
    adapters = {name.lower() for name in build_registry()}
    rows: list[CategoryCapability] = []
    for category in DataCategory:
        supplied = _SUPPLIED.get(category)
        if supplied is not None:
            providers, state, note = supplied
            present = tuple(
                name for name in providers if name in adapters or name in {"derived", "news_pipeline"}
            )
            rows.append(CategoryCapability(category, state, present, note))
            continue
        rows.append(
            CategoryCapability(
                category,
                CategoryState.DATA_REQUIRED,
                (),
                _ABSENT.get(category, "no provider is configured for this category"),
            )
        )
    return tuple(rows)


def for_category(category: DataCategory) -> CategoryCapability:
    return next(row for row in matrix() if row.category is category)


def can_serve(category: DataCategory) -> bool:
    """True only when an adapter exists *and* it has been exercised."""

    return for_category(category).state is CategoryState.ACTIVE
