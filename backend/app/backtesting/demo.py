"""What the strategy actually did outside the backtest.

The ladder has two rungs that depend on demo results, and until now the caller
supplied those numbers. A caller can type any number. This module computes them
from the fills the platform recorded, by matching buys against sells per symbol
first-in-first-out, so the demo evidence in a gate decision is a measurement of
stored rows.

Two honest limits:

- Only filled orders count. A rejected or unfilled order is not a trade, and
  nothing here infers a fill from an intent.
- A position still open at the end has no realised result. Its quantity is
  reported as ``open_quantity`` and the measurement says so, rather than closing
  it at the last price and calling that profit.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Execution, Order

#: Modes whose fills are evidence about the strategy but not about the venue.
DEMO_MODES = ("paper", "sandbox")

Status = Literal["SUFFICIENT", "INSUFFICIENT", "NO_FILLS", "OPEN_POSITIONS"]

MIN_DEMO_TRADES = 20


@dataclass(frozen=True)
class Fill:
    symbol: str
    side: str
    quantity: float
    price: float
    fee: float
    at: datetime | None = None


@dataclass(frozen=True)
class DemoTrade:
    symbol: str
    quantity: float
    entry_price: float
    exit_price: float
    pnl: float

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "quantity": round(self.quantity, 8),
            "entry_price": round(self.entry_price, 8),
            "exit_price": round(self.exit_price, 8),
            "pnl": round(self.pnl, 6),
        }


@dataclass(frozen=True)
class Evidence:
    status: Status
    trades: int
    wins: int
    win_rate: float | None
    expectancy: float | None
    realized_pnl: float
    fees: float
    open_quantity: dict[str, float]
    consistency_vs_backtest: float | None
    reasons: tuple[str, ...]
    closed: tuple[DemoTrade, ...] = ()

    @property
    def gate_payload(self) -> dict[str, object]:
        """The two numbers the ladder reads, plus the evidence behind them."""

        return {
            "trades": self.trades,
            "consistency_vs_backtest": self.consistency_vs_backtest,
            "realized_pnl": round(self.realized_pnl, 6),
            "win_rate": None if self.win_rate is None else round(self.win_rate, 6),
            "status": self.status,
        }

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "trades": self.trades,
            "wins": self.wins,
            "win_rate": None if self.win_rate is None else round(self.win_rate, 6),
            "expectancy": None if self.expectancy is None else round(self.expectancy, 6),
            "realized_pnl": round(self.realized_pnl, 6),
            "fees": round(self.fees, 6),
            "open_quantity": {key: round(value, 8) for key, value in self.open_quantity.items()},
            "consistency_vs_backtest": (
                None if self.consistency_vs_backtest is None else round(self.consistency_vs_backtest, 6)
            ),
            "reasons": list(self.reasons),
            "closed": [trade.as_dict() for trade in self.closed],
            "note": (
                "Computed from filled orders in paper or sandbox mode, matched "
                "first-in-first-out per symbol. No fill is inferred from an intent, "
                "and an open position is reported, not valued."
            ),
        }


def match(fills: Iterable[Fill]) -> tuple[tuple[DemoTrade, ...], dict[str, float], float]:
    """FIFO-match sells against buys. Returns closed trades, open quantity, fees.

    A sell with no matching buy is ignored: without an entry there is no trade to
    measure, and inventing a zero-cost entry would inflate the result.
    """

    books: dict[str, deque[list[float]]] = defaultdict(deque)
    closed: list[DemoTrade] = []
    fees = 0.0
    for fill in fills:
        if fill.quantity <= 0:
            continue
        fees += fill.fee
        side = fill.side.lower()
        if side == "buy":
            books[fill.symbol].append([fill.quantity, fill.price])
            continue
        if side != "sell":
            continue
        remaining = fill.quantity
        book = books[fill.symbol]
        while remaining > 1e-12 and book:
            lot = book[0]
            take = min(lot[0], remaining)
            closed.append(
                DemoTrade(
                    symbol=fill.symbol,
                    quantity=take,
                    entry_price=lot[1],
                    exit_price=fill.price,
                    pnl=(fill.price - lot[1]) * take,
                )
            )
            lot[0] -= take
            remaining -= take
            if lot[0] <= 1e-12:
                book.popleft()
    open_quantity = {
        symbol: round(sum(lot[0] for lot in book), 8)
        for symbol, book in books.items()
        if sum(lot[0] for lot in book) > 1e-12
    }
    return tuple(closed), open_quantity, fees


def measure(
    fills: Sequence[Fill],
    *,
    backtest_expectancy: float | None,
    min_trades: int = MIN_DEMO_TRADES,
) -> Evidence:
    closed, open_quantity, fees = match(fills)
    if not fills:
        return Evidence(
            status="NO_FILLS",
            trades=0,
            wins=0,
            win_rate=None,
            expectancy=None,
            realized_pnl=0.0,
            fees=0.0,
            open_quantity={},
            consistency_vs_backtest=None,
            reasons=("no filled demo orders were recorded for this strategy",),
        )

    wins = sum(1 for trade in closed if trade.pnl > 0)
    realized = sum(trade.pnl for trade in closed)
    expectancy = realized / len(closed) if closed else None
    win_rate = wins / len(closed) if closed else None
    consistency = None
    if expectancy is not None and backtest_expectancy is not None and backtest_expectancy != 0.0:
        consistency = expectancy / backtest_expectancy

    reasons: list[str] = []
    if not closed:
        status: Status = "INSUFFICIENT"
        reasons.append("fills were recorded but no round trip has closed, so there is no result yet")
    elif open_quantity:
        status = "OPEN_POSITIONS"
        reasons.append(
            "some quantity is still open and is reported, not valued: the realised "
            "result covers closed trades only"
        )
    elif len(closed) < min_trades:
        status = "INSUFFICIENT"
        reasons.append(f"{len(closed)} closed trades is fewer than the {min_trades} required")
    else:
        status = "SUFFICIENT"

    if consistency is None and backtest_expectancy is None:
        reasons.append("the record carries no backtest expectancy, so no consistency can be computed")
    elif consistency is None and backtest_expectancy == 0.0:
        reasons.append("the backtest expectancy is zero, so a ratio is undefined")

    return Evidence(
        status=status,
        trades=len(closed),
        wins=wins,
        win_rate=win_rate,
        expectancy=expectancy,
        realized_pnl=realized,
        fees=fees,
        open_quantity=open_quantity,
        consistency_vs_backtest=consistency,
        reasons=tuple(reasons),
        closed=closed,
    )


def collect(
    session: Session,
    strategy_key: str,
    *,
    modes: Sequence[str] = DEMO_MODES,
    since: datetime | None = None,
) -> tuple[Fill, ...]:
    """Every recorded fill for a strategy key in a non-live mode."""

    query = (
        select(Order, Execution)
        .join(Execution, Execution.order_id == Order.id)
        .where(Order.strategy_key == strategy_key)
        .where(Order.execution_mode.in_(tuple(modes)))
    )
    if since is not None:
        query = query.where(Execution.executed_at >= since)
    fills: list[Fill] = []
    for order, execution in session.execute(query.order_by(Execution.executed_at)):
        quantity = float(execution.filled_quantity or 0)
        if quantity <= 0 or execution.fill_price is None:
            continue
        fills.append(
            Fill(
                symbol=order.symbol,
                side=order.side,
                quantity=quantity,
                price=float(execution.fill_price),
                fee=float(execution.fee or 0) + float(execution.commission or 0),
                at=execution.executed_at,
            )
        )
    return tuple(fills)


def backtest_expectancy(report: dict[str, Any]) -> float | None:
    """Out-of-sample expectancy per trade, from a stored report."""

    block = report.get("out_of_sample")
    if not isinstance(block, dict):
        return None
    value = block.get("expectancy")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)
