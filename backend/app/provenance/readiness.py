"""What each research module may claim today.

These three answers exist to stop a research module from producing numbers it
cannot support. Each one names the missing input instead of returning a default.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.provenance.capabilities import CategoryState, for_category
from app.provenance.contracts import DataCategory, VerificationStatus


@dataclass(frozen=True)
class Readiness:
    module: str
    status: VerificationStatus
    available: tuple[str, ...]
    missing: tuple[str, ...]
    note: str

    def as_dict(self) -> dict[str, object]:
        return {
            "module": self.module,
            "status": self.status.value,
            "available": list(self.available),
            "missing": list(self.missing),
            "note": self.note,
        }


def _state(category: DataCategory) -> tuple[CategoryState, str]:
    row = for_category(category)
    return row.state, row.note


def macro() -> Readiness:
    state, note = _state(DataCategory.MACRO)
    calendar_state, calendar_note = _state(DataCategory.ECONOMIC_CALENDAR)
    if state is CategoryState.ACTIVE and calendar_state is CategoryState.ACTIVE:
        return Readiness("macro", VerificationStatus.VERIFIED, ("observations", "calendar"), (), note)
    return Readiness(
        "macro",
        VerificationStatus.DATA_REQUIRED,
        (),
        (
            "actual/forecast/previous macro observations",
            "an economic calendar with publication times",
        ),
        f"{note}; calendar: {calendar_note}. Surprise calculations need all three of actual, "
        "consensus and previous, so they are refused until those exist.",
    )


def options() -> Readiness:
    chain_state, chain_note = _state(DataCategory.OPTIONS_CHAIN)
    greeks_state, greeks_note = _state(DataCategory.OPTIONS_GREEKS)
    if chain_state is CategoryState.ACTIVE:
        return Readiness(
            "options",
            VerificationStatus.VERIFIED
            if greeks_state is CategoryState.ACTIVE
            else VerificationStatus.UNVERIFIED,
            ("chain",) if greeks_state is not CategoryState.ACTIVE else ("chain", "greeks"),
            () if greeks_state is CategoryState.ACTIVE else ("implied volatility or greeks",),
            f"{chain_note}; {greeks_note}",
        )
    return Readiness(
        "options",
        VerificationStatus.DATA_REQUIRED,
        (),
        (
            "an options chain: underlying, expiry, strike, bid, ask, implied volatility",
            "a greeks source or a validated surface",
        ),
        f"{chain_note}. No price, greek or volatility number is produced without a chain, and no "
        "model output is presented as market data.",
    )


def order_flow() -> Readiness:
    book_state, book_note = _state(DataCategory.ORDER_BOOK)
    prints_state, prints_note = _state(DataCategory.TRADE_PRINTS)
    if book_state is CategoryState.ACTIVE and prints_state is CategoryState.ACTIVE:
        return Readiness(
            "order_flow", VerificationStatus.VERIFIED, ("order_book", "trade_prints"), (), book_note
        )
    return Readiness(
        "order_flow",
        VerificationStatus.DATA_REQUIRED,
        (),
        ("exchange order-book depth", "trade prints with aggressor side"),
        f"{book_note}; {prints_note}. Volume delta, CVD, absorption and footprint charts are "
        "refused: candles cannot be disaggregated into order flow.",
    )


def all_modules() -> tuple[Readiness, ...]:
    return (macro(), options(), order_flow())
