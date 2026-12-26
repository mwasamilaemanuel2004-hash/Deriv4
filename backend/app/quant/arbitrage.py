"""Net edge, not a price difference.

A cross-venue spread is a headline. What matters is what is left after fees on both legs, the
spread you must cross, slippage against visible depth, transfer cost and the age of the quotes.
This module refuses an opportunity whenever one of those inputs is unknown or violated, and it
labels any simulated fill as paper.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

ZERO = Decimal("0")


class ArbitrageError(ValueError):
    """The quotes or the size cannot support a comparison."""


class Reject(StrEnum):
    STALE_QUOTE = "stale_quote"
    INSUFFICIENT_DEPTH = "insufficient_depth"
    BELOW_MIN_SIZE = "below_min_size"
    LOT_MISMATCH = "lot_mismatch"
    NEGATIVE_NET = "negative_net"
    CROSSED_BOOK = "crossed_book"
    SAME_VENUE = "same_venue"


@dataclass(frozen=True)
class Book:
    venue: str
    symbol: str
    bid: Decimal
    ask: Decimal
    fee_bps: Decimal
    depth_base: Decimal
    age_seconds: Decimal
    min_size: Decimal = Decimal("0")
    lot_size: Decimal = Decimal("0")
    latency_ms: Decimal = ZERO

    def __post_init__(self) -> None:
        if self.bid <= ZERO or self.ask <= ZERO:
            raise ArbitrageError("prices must be positive")
        if self.ask < self.bid:
            raise ArbitrageError(f"{self.venue}: ask below bid")
        if self.fee_bps < ZERO or self.depth_base <= ZERO or self.age_seconds < ZERO:
            raise ArbitrageError(f"{self.venue}: invalid fee, depth or age")
        if self.symbol != self.symbol.upper():
            raise ArbitrageError("symbol must be uppercase")


def evaluate(
    buy: Book,
    sell: Book,
    size: Decimal,
    *,
    max_age_seconds: Decimal = Decimal("5"),
    slippage_bps_max: Decimal = Decimal("50"),
    transfer_cost: Decimal = ZERO,
    funding_cost: Decimal = ZERO,
) -> dict[str, object]:
    """Compute the executable net edge for buying at ``buy`` and selling at ``sell``."""
    if buy.symbol != sell.symbol:
        raise ArbitrageError("the two books must be the same instrument")
    if size <= ZERO:
        raise ArbitrageError("size must be positive")
    rejections: list[str] = []
    if buy.venue == sell.venue:
        rejections.append(Reject.SAME_VENUE.value)
    for book in (buy, sell):
        if book.age_seconds > max_age_seconds:
            rejections.append(f"{Reject.STALE_QUOTE.value}:{book.venue}")
        if book.depth_base < size:
            rejections.append(f"{Reject.INSUFFICIENT_DEPTH.value}:{book.venue}")
        if size < book.min_size:
            rejections.append(f"{Reject.BELOW_MIN_SIZE.value}:{book.venue}")
        if book.lot_size > ZERO and (size % book.lot_size) != ZERO:
            rejections.append(f"{Reject.LOT_MISMATCH.value}:{book.venue}")

    notional_buy = size * buy.ask
    notional_sell = size * sell.bid
    fees = (notional_buy * buy.fee_bps + notional_sell * sell.fee_bps) / Decimal("10000")
    depth_ratio = max(size / buy.depth_base, size / sell.depth_base)
    slippage_bps = min(slippage_bps_max, depth_ratio * slippage_bps_max)
    slippage = (notional_buy + notional_sell) / Decimal("2") * slippage_bps / Decimal("10000")
    gross = notional_sell - notional_buy
    net = gross - fees - slippage - transfer_cost - funding_cost
    if net <= ZERO:
        rejections.append(Reject.NEGATIVE_NET.value)
    return {
        "symbol": buy.symbol,
        "buy_venue": buy.venue,
        "sell_venue": sell.venue,
        "size": str(size),
        "gross": str(gross.quantize(Decimal("0.00000001"))),
        "fees": str(fees.quantize(Decimal("0.00000001"))),
        "slippage_bps": str(slippage_bps.quantize(Decimal("0.01"))),
        "slippage": str(slippage.quantize(Decimal("0.00000001"))),
        "transfer_cost": str(transfer_cost),
        "funding_cost": str(funding_cost),
        "net": str(net.quantize(Decimal("0.00000001"))),
        "net_bps": str(
            (net / notional_buy * Decimal("10000")).quantize(Decimal("0.01")),
        )
        if notional_buy
        else "0",
        "executable": not rejections,
        "rejections": rejections,
        "paper": True,
        "note": "no order is submitted; an executable label means the arithmetic survives",
    }


def paper_fill(buy: Book, sell: Book, size: Decimal, *, slippage_bps: Decimal) -> dict[str, object]:
    """Model the fill at the quoted price less slippage. Explicitly a simulation."""
    if size <= ZERO:
        raise ArbitrageError("size must be positive")
    haircut = Decimal("1") - slippage_bps / Decimal("10000")
    bought = (buy.ask * haircut).quantize(Decimal("0.00000001"))
    sold = (sell.bid * haircut).quantize(Decimal("0.00000001"))
    fees = (size * bought * buy.fee_bps + size * sold * sell.fee_bps) / Decimal("10000")
    return {
        "status": "paper_filled",
        "buy_price": str(bought),
        "sell_price": str(sold),
        "fees": str(fees.quantize(Decimal("0.00000001"))),
        "net": str((size * (sold - bought) - fees).quantize(Decimal("0.00000001"))),
        "paper": True,
        "live": False,
        "note": "simulation only; nothing was sent to a venue",
    }


def triangular(
    legs: tuple[tuple[str, str, Decimal, Decimal], ...], *, fee_bps: Decimal = Decimal("10")
) -> dict[str, object]:
    """Cycle through ``(from, to, bid, ask)`` legs; the product must exceed fees to survive."""
    if len(legs) < 2:
        raise ArbitrageError("a cycle needs at least two legs")
    rate = Decimal("1")
    path = []
    for source, target, bid, ask in legs:
        if bid <= ZERO or ask <= ZERO:
            raise ArbitrageError(f"{source}/{target}: prices must be positive")
        rate *= bid
        path.append(f"{source}->{target}")
    fee_factor = (Decimal("1") - fee_bps / Decimal("10000")) ** len(legs)
    net_rate = rate * fee_factor
    return {
        "path": path,
        "gross_rate": str(rate.quantize(Decimal("0.00000001"))),
        "net_rate": str(net_rate.quantize(Decimal("0.00000001"))),
        "profitable": net_rate > Decimal("1"),
        "fee_bps_per_leg": str(fee_bps),
        "paper": True,
        "note": "a cycle rate above one is arithmetic, not a promise of a fill",
    }
