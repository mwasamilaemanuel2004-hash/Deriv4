"""Exposure from persisted order and fill state, with the uncertainty stated rather than smoothed away.

Pending exposure counts only what is still working (requested minus filled, and zero for cancelled or rejected), so a
fill is never counted twice: fills come from ``Execution`` rows and pending comes from the order's remaining quantity.
When a provider's state is unknown the order is counted at its full requested quantity, because over-stating exposure
restricts trading while under-stating it invites it. Unpriced orders are reported as unpriced; no price is invented.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Execution, Order

ZERO = Decimal("0")
WORKING_STATES = {"pending", "submitted", "acknowledged", "partially_filled", "open"}
CLOSED_STATES = {"filled", "cancelled", "rejected", "expired"}
UNCERTAIN_STATES = {"unknown", "uncertain", "stale", "unconfirmed"}


@dataclass
class SymbolExposure:
    symbol: str
    pending_quantity: Decimal = ZERO
    filled_quantity: Decimal = ZERO
    remaining_quantity: Decimal = ZERO
    cancelled_quantity: Decimal = ZERO
    pending_notional: Decimal | None = None
    filled_notional: Decimal | None = None
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "pending_quantity": str(self.pending_quantity),
            "filled_quantity": str(self.filled_quantity),
            "remaining_quantity": str(self.remaining_quantity),
            "cancelled_quantity": str(self.cancelled_quantity),
            "pending_notional": None if self.pending_notional is None else str(self.pending_notional),
            "filled_notional": None if self.filled_notional is None else str(self.filled_notional),
            "reasons": list(self.reasons),
        }


@dataclass
class AccountExposure:
    account_id: int
    venue: str
    symbols: dict[str, SymbolExposure] = field(default_factory=dict)
    strategies: dict[str, Decimal] = field(default_factory=dict)
    pending_notional: Decimal = ZERO
    filled_notional: Decimal = ZERO
    unpriced_symbols: tuple[str, ...] = ()
    uncertain_orders: int = 0
    working_orders: int = 0
    orders: int = 0
    reasons: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        """False when part of the exposure is unknown; callers must treat that as conservative, not zero."""
        return not self.unpriced_symbols and not self.uncertain_orders

    def as_dict(self) -> dict[str, object]:
        return {
            "account_id": self.account_id,
            "venue": self.venue,
            "orders": self.orders,
            "working_orders": self.working_orders,
            "pending_notional": str(self.pending_notional),
            "filled_notional": str(self.filled_notional),
            "unpriced_symbols": list(self.unpriced_symbols),
            "uncertain_orders": self.uncertain_orders,
            "complete": self.complete,
            "reasons": list(self.reasons),
            "strategies": {key: str(value) for key, value in self.strategies.items()},
            "symbols": {key: value.as_dict() for key, value in self.symbols.items()},
        }


def _fills(session: Session, order_id: int) -> tuple[Decimal, Decimal | None, bool]:
    """Filled quantity and filled notional from persisted executions. The flag says a fill had no price."""
    quantity = ZERO
    notional = ZERO
    unpriced = False
    for row in session.execute(select(Execution).where(Execution.order_id == order_id)).scalars():
        filled = Decimal(row.filled_quantity or ZERO)
        quantity += filled
        if row.fill_price is None:
            if filled > ZERO:
                unpriced = True
            continue
        notional += filled * Decimal(row.fill_price)
    return quantity, (None if unpriced else notional), unpriced


def _order_price(order: Order) -> Decimal | None:
    """The price the order itself recorded. Never a market lookup and never an average."""
    for candidate in (order.limit_price, order.reference_price):
        if candidate is not None:
            return Decimal(candidate)
    if order.notional is not None and order.quantity:
        return Decimal(order.notional) / Decimal(order.quantity)
    return None


def compute(session: Session, *, account_id: int, venue: str) -> AccountExposure:
    orders = list(
        session.execute(
            select(Order).where(Order.account_id == account_id, Order.provider == venue)
        ).scalars()
    )
    exposure = AccountExposure(account_id=account_id, venue=venue, orders=len(orders))
    reasons: set[str] = set()

    for order in orders:
        symbol = exposure.symbols.setdefault(order.symbol, SymbolExposure(symbol=order.symbol))
        quantity = Decimal(order.quantity)
        filled, filled_notional, fill_unpriced = _fills(session, order.id)
        status = str(order.status)

        if status in UNCERTAIN_STATES:
            remaining = quantity
            exposure.uncertain_orders += 1
            reasons.add("uncertain_order_state")
            symbol.reasons.append(f"order {order.id} state {status!r} treated as fully working")
        elif status in CLOSED_STATES:
            remaining = ZERO
        else:
            remaining = max(quantity - filled, ZERO)
            if status == "partially_filled":
                reasons.add("partial_fill_pending_remainder")
        if remaining > ZERO:
            exposure.working_orders += 1

        symbol.filled_quantity += filled
        symbol.pending_quantity += remaining
        symbol.remaining_quantity += remaining
        if status in {"cancelled", "rejected", "expired"}:
            symbol.cancelled_quantity += max(quantity - filled, ZERO)

        price = _order_price(order)
        if price is None:
            if remaining > ZERO:
                exposure.unpriced_symbols = tuple(sorted({*exposure.unpriced_symbols, symbol.symbol}))
                symbol.reasons.append("no recorded price on the order; notional not fabricated")
                reasons.add("unpriced_pending_order")
            continue

        pending_notional = remaining * price
        symbol.pending_notional = (symbol.pending_notional or ZERO) + pending_notional
        exposure.pending_notional += pending_notional
        if filled_notional is not None:
            symbol.filled_notional = (symbol.filled_notional or ZERO) + filled_notional
            exposure.filled_notional += filled_notional
        elif fill_unpriced:
            exposure.unpriced_symbols = tuple(sorted({*exposure.unpriced_symbols, symbol.symbol}))
            symbol.reasons.append("a fill has no price; filled notional not fabricated")
            reasons.add("unpriced_fill")
        if remaining > ZERO and order.strategy_key:
            exposure.strategies[order.strategy_key] = (
                exposure.strategies.get(order.strategy_key, ZERO) + pending_notional
            )

    exposure.reasons = tuple(sorted(reasons))
    return exposure
