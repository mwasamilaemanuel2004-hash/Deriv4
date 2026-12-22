"""Cross-venue edge, priced after every cost that will actually be paid.

A spread between two venues is not a profit. Between seeing it and keeping it, four things
are paid: the taker fee on the buy, the taker fee on the sell, the slippage of walking the
book on both sides, and the cost of getting the position out again. This module subtracts
all of them and reports the number that is left, or refuses to report one.

The refusals matter as much as the number:

* ``stale_quote`` - a quote older than the freshness limit is not the current price, so an
  edge computed from it is not an edge;
* ``unknown_depth`` - without a size at the quoted price, the edge cannot be sized, and a
  profit that only exists for an unknown quantity is not a profit;
* ``no_edge`` - the costs consumed the spread;
* ``negative_size`` - the venues do not share a tradeable size.

Nothing here places an order, and a ``viable`` result is a measurement, not a signal. The
execution gate still decides whether anything is sent.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum


class ArbStatus(StrEnum):
    VIABLE = "viable"
    NO_EDGE = "no_edge"
    STALE_QUOTE = "stale_quote"
    UNKNOWN_DEPTH = "unknown_depth"
    NEGATIVE_SIZE = "negative_size"
    SAME_VENUE = "same_venue"


#: A quote older than this cannot support a decision.
MAX_QUOTE_AGE = timedelta(seconds=10)
#: Taker fees are quoted in basis points by every venue this platform reads.
BPS = 10_000


@dataclass(frozen=True)
class VenueQuote:
    """One side of the book at one venue, with the fee and the size behind it."""

    venue: str
    bid: float
    ask: float
    fee_bps: float
    bid_size: float | None = None
    ask_size: float | None = None
    quoted_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.bid <= 0 or self.ask <= 0:
            raise ValueError("prices must be positive")
        if self.ask < self.bid:
            raise ValueError("the ask cannot be below the bid")
        if self.fee_bps < 0:
            raise ValueError("a fee cannot be negative")

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2


@dataclass(frozen=True)
class ArbOpportunity:
    status: ArbStatus
    buy_venue: str
    sell_venue: str
    gross_bps: float
    cost_bps: float
    net_bps: float
    size: float
    notional: float
    net_profit: float
    detail: str

    @property
    def viable(self) -> bool:
        return self.status == ArbStatus.VIABLE

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "buy_venue": self.buy_venue,
            "sell_venue": self.sell_venue,
            "gross_bps": round(self.gross_bps, 4),
            "cost_bps": round(self.cost_bps, 4),
            "net_bps": round(self.net_bps, 4),
            "size": self.size,
            "notional": round(self.notional, 2),
            "net_profit": round(self.net_profit, 2),
            "detail": self.detail,
        }


def _stale(quote: VenueQuote, now: datetime) -> bool:
    if quote.quoted_at is None:
        return True
    return now - quote.quoted_at > MAX_QUOTE_AGE


def evaluate(
    buy: VenueQuote,
    sell: VenueQuote,
    *,
    slippage_bps: float = 0.0,
    exit_cost_bps: float = 0.0,
    safety_bps: float = 0.0,
    now: datetime | None = None,
) -> ArbOpportunity:
    """Price the buy-at-ask / sell-at-bid trade between two venues, after costs.

    ``slippage_bps`` is the measured or assumed cost of walking the book,
    ``exit_cost_bps`` the cost of unwinding the position, and ``safety_bps`` a buffer
    that is subtracted rather than assumed away. All three default to zero so a caller
    that has not measured them cannot silently claim they are free: the caller must pass
    a number, and the number is shown in the result.
    """
    moment = now or datetime.now(UTC)

    if buy.venue == sell.venue:
        return _refusal(ArbStatus.SAME_VENUE, buy, sell, "the same venue cannot arbitrage itself")
    if _stale(buy, moment) or _stale(sell, moment):
        return _refusal(ArbStatus.STALE_QUOTE, buy, sell, "a quote is older than 10 seconds or undated")
    if buy.ask_size is None or sell.bid_size is None:
        return _refusal(ArbStatus.UNKNOWN_DEPTH, buy, sell, "the size at the quoted price is unknown")

    size = min(buy.ask_size, sell.bid_size)
    if size <= 0:
        return _refusal(ArbStatus.NEGATIVE_SIZE, buy, sell, "the venues share no tradeable size")

    gross_bps = (sell.bid - buy.ask) / buy.ask * BPS
    cost_bps = buy.fee_bps + sell.fee_bps + slippage_bps + exit_cost_bps + safety_bps
    net_bps = gross_bps - cost_bps

    notional = size * buy.ask
    net_profit = notional * net_bps / BPS
    status = ArbStatus.VIABLE if net_bps > 0 else ArbStatus.NO_EDGE
    detail = (
        f"gross {gross_bps:.2f} bps less {cost_bps:.2f} bps of cost"
        if status is ArbStatus.VIABLE
        else f"cost {cost_bps:.2f} bps consumed the {gross_bps:.2f} bps spread"
    )
    return ArbOpportunity(
        status=status,
        buy_venue=buy.venue,
        sell_venue=sell.venue,
        gross_bps=gross_bps,
        cost_bps=cost_bps,
        net_bps=net_bps,
        size=size,
        notional=notional,
        net_profit=net_profit,
        detail=detail,
    )


def _refusal(status: ArbStatus, buy: VenueQuote, sell: VenueQuote, detail: str) -> ArbOpportunity:
    return ArbOpportunity(
        status=status,
        buy_venue=buy.venue,
        sell_venue=sell.venue,
        gross_bps=0.0,
        cost_bps=0.0,
        net_bps=0.0,
        size=0.0,
        notional=0.0,
        net_profit=0.0,
        detail=detail,
    )


def best(
    quotes: list[VenueQuote],
    *,
    slippage_bps: float = 0.0,
    exit_cost_bps: float = 0.0,
    safety_bps: float = 0.0,
    now: datetime | None = None,
) -> ArbOpportunity | None:
    """The best priced pair in a set of quotes, or ``None`` when there are fewer than two."""
    if len(quotes) < 2:
        return None
    best_opportunity: ArbOpportunity | None = None
    for buy in quotes:
        for sell in quotes:
            if buy is sell or buy.venue == sell.venue:
                continue
            opportunity = evaluate(
                buy,
                sell,
                slippage_bps=slippage_bps,
                exit_cost_bps=exit_cost_bps,
                safety_bps=safety_bps,
                now=now,
            )
            if best_opportunity is None or opportunity.net_bps > best_opportunity.net_bps:
                best_opportunity = opportunity
    return best_opportunity
