"""Holdings ledger and portfolio valuation: tracking that works without an execution API.

A holding is not a number somebody typed. It is the sum of dated transactions, so a purchase, a
partial sale, a split, a rights issue, a dividend and a fee each leave a trace and the cost
basis is reproducible. Currency is explicit, conversion needs a dated rate, and a price is
labelled live, delayed, stale or absent before it is used to value anything.
"""

from __future__ import annotations

import csv
import io
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum

ZERO = Decimal("0")


class LedgerError(ValueError):
    """The transaction, price or rate cannot support the claim being made."""


class TxKind(StrEnum):
    BUY = "buy"
    SELL = "sell"
    DIVIDEND = "dividend"
    SPLIT = "split"
    RIGHTS = "rights"
    FEE = "fee"
    TAX = "tax"


@dataclass(frozen=True)
class Transaction:
    exchange: str
    symbol: str
    kind: TxKind
    quantity: Decimal
    price: Decimal
    currency: str
    at: datetime
    fees: Decimal = ZERO
    taxes: Decimal = ZERO
    source: str = "manual"
    note: str = ""

    def __post_init__(self) -> None:
        if not self.exchange.strip() or not self.symbol.strip():
            raise LedgerError("a transaction needs an exchange and a symbol")
        if self.at.tzinfo is None:
            raise LedgerError("a transaction needs a timezone-aware date")
        if len(self.currency) != 3:
            raise LedgerError(f"currency {self.currency!r} must be an ISO code")
        if self.kind is TxKind.SPLIT:
            if self.quantity <= ZERO:
                raise LedgerError("a split needs a positive ratio")
        elif self.kind not in (TxKind.FEE, TxKind.TAX) and self.quantity < ZERO:
            raise LedgerError("quantity cannot be negative; use kind=sell")
        for name, value in (("price", self.price), ("fees", self.fees), ("taxes", self.taxes)):
            if value < ZERO:
                raise LedgerError(f"{name} cannot be negative")
        if self.kind in (TxKind.BUY, TxKind.RIGHTS) and self.price <= ZERO:
            raise LedgerError("a purchase needs a positive price")

    @property
    def key(self) -> tuple[str, str]:
        return self.exchange.upper(), self.symbol.upper()


@dataclass(frozen=True)
class Quote:
    price: Decimal
    currency: str
    as_of: datetime
    source: str
    delay_minutes: int = 0

    def __post_init__(self) -> None:
        if self.price <= ZERO:
            raise LedgerError("a quote must have a positive price")
        if self.as_of.tzinfo is None:
            raise LedgerError("a quote needs a timezone-aware timestamp")

    def status(self, *, now: datetime, max_age_minutes: int = 15) -> str:
        age = (now - self.as_of).total_seconds() / 60
        if age > max(max_age_minutes, self.delay_minutes * 2):
            return "stale"
        return "delayed" if self.delay_minutes > 0 else "live"


class FxTable:
    """Dated rates. A rate older than the tolerance is refused, never extrapolated."""

    def __init__(self, max_age_hours: int = 48) -> None:
        if max_age_hours <= 0:
            raise LedgerError("max_age_hours must be positive")
        self.max_age_hours = max_age_hours
        self._rates: dict[tuple[str, str], list[tuple[datetime, Decimal]]] = {}

    def add(self, base: str, quote: str, rate: Decimal, at: datetime) -> None:
        if rate <= ZERO:
            raise LedgerError("an exchange rate must be positive")
        if at.tzinfo is None:
            raise LedgerError("an exchange rate needs a timestamp")
        self._rates.setdefault((base.upper(), quote.upper()), []).append((at, rate))
        self._rates[(base.upper(), quote.upper())].sort(key=lambda row: row[0])

    def rate(self, base: str, quote: str, at: datetime) -> Decimal:
        base, quote = base.upper(), quote.upper()
        if base == quote:
            return Decimal("1")
        rows = self._rates.get((base, quote))
        if rows:
            usable = [row for row in rows if row[0] <= at]
            if usable:
                observed_at, rate = usable[-1]
                if (at - observed_at).total_seconds() / 3600 > self.max_age_hours:
                    raise LedgerError(f"{base}/{quote} rate is stale at {at.isoformat()}")
                return rate
        inverse = self._rates.get((quote, base))
        if inverse:
            usable = [row for row in inverse if row[0] <= at]
            if usable:
                observed_at, rate = usable[-1]
                if (at - observed_at).total_seconds() / 3600 <= self.max_age_hours:
                    return (Decimal("1") / rate).quantize(Decimal("0.00000001"))
        raise LedgerError(f"no {base}/{quote} rate at or before {at.isoformat()}")

    def convert(self, amount: Decimal, base: str, quote: str, at: datetime) -> Decimal:
        return (amount * self.rate(base, quote, at)).quantize(Decimal("0.01"))


@dataclass
class Position:
    exchange: str
    symbol: str
    currency: str
    lots: deque[tuple[Decimal, Decimal]] = field(default_factory=deque)
    shares: Decimal = ZERO
    realized: Decimal = ZERO
    dividends: Decimal = ZERO
    fees: Decimal = ZERO
    taxes: Decimal = ZERO

    @property
    def cost_basis(self) -> Decimal:
        return sum((qty * unit for qty, unit in self.lots), ZERO)

    @property
    def average_cost(self) -> Decimal:
        return ZERO if self.shares == ZERO else (self.cost_basis / self.shares)

    @property
    def key(self) -> tuple[str, str]:
        return self.exchange, self.symbol


class Portfolio:
    """Transactions in, positions out. One symbol, one currency, no silent mixing."""

    def __init__(self) -> None:
        self._txs: list[Transaction] = []
        self._positions: dict[tuple[str, str], Position] = {}
        self._currency: dict[tuple[str, str], str] = {}

    @property
    def transactions(self) -> tuple[Transaction, ...]:
        return tuple(sorted(self._txs, key=lambda tx: tx.at))

    def add(self, tx: Transaction) -> None:
        if self._txs and tx.at < self._txs[-1].at and self._positions:
            raise LedgerError("transactions must be applied in date order")
        exchange, symbol = tx.key
        known = self._currency.get((exchange, symbol))
        if known is not None and known != tx.currency:
            raise LedgerError(
                f"{exchange}:{symbol} is held in {known}; a {tx.currency} transaction "
                "needs an explicit conversion, not a silent mix"
            )
        position = self._positions.setdefault((exchange, symbol), Position(exchange, symbol, tx.currency))
        self._currency[(exchange, symbol)] = tx.currency
        self._apply(position, tx)
        self._txs.append(tx)

    def _apply(self, position: Position, tx: Transaction) -> None:
        if tx.kind in (TxKind.BUY, TxKind.RIGHTS):
            unit = (tx.quantity * tx.price + tx.fees + tx.taxes) / tx.quantity
            position.lots.append((tx.quantity, unit))
            position.shares += tx.quantity
            position.fees += tx.fees
            position.taxes += tx.taxes
        elif tx.kind is TxKind.SELL:
            if tx.quantity > position.shares:
                raise LedgerError(
                    f"cannot sell {tx.quantity} of {position.symbol}: holding {position.shares}"
                )
            remaining = tx.quantity
            cost = ZERO
            while remaining > ZERO:
                qty, unit = position.lots[0]
                take = min(qty, remaining)
                cost += take * unit
                remaining -= take
                if take == qty:
                    position.lots.popleft()
                else:
                    position.lots[0] = (qty - take, unit)
            proceeds = tx.quantity * tx.price - tx.fees - tx.taxes
            position.realized += proceeds - cost
            position.shares -= tx.quantity
            position.fees += tx.fees
            position.taxes += tx.taxes
        elif tx.kind is TxKind.SPLIT:
            position.shares = position.shares * tx.quantity
            position.lots = deque((qty * tx.quantity, unit / tx.quantity) for qty, unit in position.lots)
        elif tx.kind is TxKind.DIVIDEND:
            position.dividends += tx.quantity * tx.price - tx.taxes
            position.taxes += tx.taxes
        elif tx.kind is TxKind.FEE:
            position.fees += tx.price
        elif tx.kind is TxKind.TAX:
            position.taxes += tx.price

    def positions(self) -> tuple[Position, ...]:
        return tuple(p for p in self._positions.values() if p.shares > ZERO or p.realized)

    def valuation(
        self,
        quotes: dict[tuple[str, str], Quote],
        fx: FxTable,
        *,
        target: str,
        now: datetime,
        max_age_minutes: int = 15,
    ) -> dict[str, object]:
        target = target.upper()
        rows: list[dict[str, object]] = []
        totals = {
            "invested": ZERO,
            "market_value": ZERO,
            "unrealized": ZERO,
            "realized": ZERO,
            "dividends": ZERO,
            "fees": ZERO,
        }
        data_notes: list[str] = []
        market_value_total = ZERO
        for position in self.positions():
            quote = quotes.get(position.key)
            invested = fx.convert(position.cost_basis, position.currency, target, now)
            realized = fx.convert(position.realized, position.currency, target, now)
            dividends = fx.convert(position.dividends, position.currency, target, now)
            fees = fx.convert(position.fees, position.currency, target, now)
            status = "unavailable"
            market_value = None
            unrealized = None
            if quote is not None:
                status = quote.status(now=now, max_age_minutes=max_age_minutes)
                if quote.currency != position.currency:
                    raise LedgerError(
                        f"{position.exchange}:{position.symbol} quoted in {quote.currency} "
                        f"but held in {position.currency}"
                    )
                market_value = fx.convert(quote.price * position.shares, position.currency, target, now)
                unrealized = market_value - invested
                market_value_total += market_value
                totals["market_value"] += market_value
                totals["unrealized"] += unrealized
                if status != "live":
                    data_notes.append(
                        f"{position.exchange}:{position.symbol} price is {status} "
                        f"({quote.source}, {quote.as_of.isoformat()})"
                    )
            else:
                data_notes.append(f"{position.exchange}:{position.symbol} has no quote")
            totals["invested"] += invested
            totals["realized"] += realized
            totals["dividends"] += dividends
            totals["fees"] += fees
            rows.append(
                {
                    "exchange": position.exchange,
                    "symbol": position.symbol,
                    "shares": str(position.shares),
                    "currency": position.currency,
                    "average_cost": str(position.average_cost.quantize(Decimal("0.0001"))),
                    "invested": str(invested),
                    "market_value": None if market_value is None else str(market_value),
                    "unrealized": None if unrealized is None else str(unrealized),
                    "realized": str(realized),
                    "dividends": str(dividends),
                    "fees": str(fees),
                    "price_status": status,
                    "price_source": None if quote is None else quote.source,
                    "price_as_of": None if quote is None else quote.as_of.isoformat(),
                    "allocation_pct": None,
                }
            )
        for row in rows:
            if row["market_value"] is not None and market_value_total > ZERO:
                share = (Decimal(str(row["market_value"])) / market_value_total * Decimal("100")).quantize(
                    Decimal("0.01")
                )
                row["allocation_pct"] = str(share)
        total_return = totals["unrealized"] + totals["realized"] + totals["dividends"]
        return {
            "target_currency": target,
            "as_of": now.isoformat(),
            "rows": rows,
            "totals": {key: str(value) for key, value in totals.items()},
            "total_return": str(total_return),
            "return_pct": (
                None
                if totals["invested"] == ZERO
                else str((total_return / totals["invested"] * 100).quantize(Decimal("0.01")))
            ),
            "data_status": "complete" if not data_notes else "partial",
            "data_notes": data_notes,
        }


CSV_HEADERS = ("exchange", "symbol", "kind", "quantity", "price", "currency", "traded_at")


def import_csv(text: str, *, source: str = "csv") -> tuple[Transaction, ...]:
    """Strict import: a bad row fails with its line number, and nothing is half-applied."""
    reader = csv.DictReader(io.StringIO(text.strip()))
    if reader.fieldnames is None or [f.strip().lower() for f in reader.fieldnames] != list(CSV_HEADERS):
        raise LedgerError(f"CSV must have the headers: {','.join(CSV_HEADERS)}")
    rows: list[Transaction] = []
    for number, row in enumerate(reader, start=2):
        try:
            at = datetime.fromisoformat(row["traded_at"].strip().replace("Z", "+00:00"))
            if at.tzinfo is None:
                at = at.replace(tzinfo=UTC)
            rows.append(
                Transaction(
                    exchange=row["exchange"].strip().upper(),
                    symbol=row["symbol"].strip().upper(),
                    kind=TxKind(row["kind"].strip().lower()),
                    quantity=Decimal(row["quantity"]),
                    price=Decimal(row["price"]),
                    currency=row["currency"].strip().upper(),
                    at=at,
                    source=source,
                    fees=Decimal(row.get("fees") or "0"),
                    taxes=Decimal(row.get("taxes") or "0"),
                )
            )
        except (KeyError, InvalidOperation, ValueError) as error:
            raise LedgerError(f"line {number}: {error}") from error
    if not rows:
        raise LedgerError("the file contained no transactions")
    return tuple(rows)


def build(transactions: tuple[Transaction, ...]) -> Portfolio:
    portfolio = Portfolio()
    for tx in sorted(transactions, key=lambda tx: tx.at):
        portfolio.add(tx)
    return portfolio
