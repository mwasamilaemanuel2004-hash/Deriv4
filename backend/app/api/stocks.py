"""Stock holdings API: tracking that works with no execution route anywhere in sight.

Reading needs ``account.read``; writing a transaction, price or rate needs ``account.write``.
Every row belongs to the authenticated user. No route executes a trade, and the guard endpoint
states plainly that every listed exchange is tracking-only in this deployment.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import ExchangeRateRecord, StockQuote, StockTransaction, User
from app.security.rbac import require_permission
from app.stocks import exchanges as exchange_registry
from app.stocks import holdings as ledger
from app.stocks.sources import SourceKind, default_registry

router = APIRouter(prefix="/api/stocks", tags=["stocks"])

AccountReader = Annotated[User, Depends(require_permission("account.read"))]
AccountWriter = Annotated[User, Depends(require_permission("account.write"))]
DbSession = Annotated[Session, Depends(get_db)]

REGISTRY = default_registry()


class TransactionIn(BaseModel):
    exchange: str = Field(min_length=1, max_length=12)
    symbol: str = Field(min_length=1, max_length=32)
    kind: str = Field(pattern="^(buy|sell|dividend|split|rights|fee|tax)$")
    quantity: str
    price: str
    currency: str = Field(min_length=3, max_length=3)
    traded_at: datetime
    fees: str = "0"
    taxes: str = "0"
    note: str = Field(default="", max_length=255)


class CsvIn(BaseModel):
    text: str = Field(min_length=1, max_length=200_000)


class QuoteIn(BaseModel):
    exchange: str
    symbol: str
    price: str
    currency: str = Field(min_length=3, max_length=3)
    as_of: datetime
    source: str = Field(default="manual", max_length=48)
    delay_minutes: int = Field(default=0, ge=0)


class RateIn(BaseModel):
    base: str = Field(min_length=3, max_length=3)
    quote: str = Field(min_length=3, max_length=3)
    rate: str
    as_of: datetime
    source: str = Field(default="manual", max_length=48)


def _tx_row(row: StockTransaction) -> dict[str, object]:
    return {
        "id": row.id,
        "exchange": row.exchange,
        "symbol": row.symbol,
        "kind": row.kind,
        "quantity": str(row.quantity),
        "price": str(row.price),
        "currency": row.currency,
        "fees": str(row.fees),
        "taxes": str(row.taxes),
        "traded_at": row.traded_at.isoformat(),
        "source": row.source,
        "note": row.note,
    }


def _to_transaction(payload: TransactionIn) -> ledger.Transaction:
    try:
        return ledger.Transaction(
            exchange=payload.exchange.upper(),
            symbol=payload.symbol.upper(),
            kind=ledger.TxKind(payload.kind),
            quantity=Decimal(payload.quantity),
            price=Decimal(payload.price),
            currency=payload.currency.upper(),
            at=payload.traded_at.replace(tzinfo=payload.traded_at.tzinfo or UTC),
            fees=Decimal(payload.fees),
            taxes=Decimal(payload.taxes),
            note=payload.note,
        )
    except (ValueError, ArithmeticError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _store(db: Session, user: User, tx: ledger.Transaction, source: str) -> StockTransaction:
    row = StockTransaction(
        user_id=user.id,
        exchange=tx.exchange,
        symbol=tx.symbol,
        kind=tx.kind.value,
        quantity=tx.quantity,
        price=tx.price,
        currency=tx.currency,
        fees=tx.fees,
        taxes=tx.taxes,
        traded_at=tx.at,
        source=source,
        note=tx.note,
    )
    db.add(row)
    return row


@router.get("/exchanges", response_model=dict[str, object])
def list_exchanges(_: AccountReader, query: str = "", region: str | None = None) -> dict[str, object]:
    return {
        "coverage": exchange_registry.coverage(),
        "exchanges": [exchange.as_dict() for exchange in exchange_registry.search(query, region=region)],
    }


@router.get("/exchanges/{code}", response_model=dict[str, object])
def exchange_detail(code: str, _: AccountReader) -> dict[str, object]:
    try:
        exchange = exchange_registry.get(code)
    except exchange_registry.ExchangeError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return {
        "exchange": exchange.as_dict(),
        "sources": [source.as_dict() for source in REGISTRY.for_exchange(code)],
        "executable": exchange.execution_capable,
    }


@router.get("/guard/{code}", response_model=dict[str, object])
def execution_guard(code: str, _: AccountReader) -> dict[str, object]:
    """Answers whether an order could be routed here. Today the answer is no, for every code."""
    try:
        exchange_registry.assert_executable(code)
        return {"allowed": True}
    except exchange_registry.TrackingOnlyError as error:
        return {"allowed": False, "reason": str(error), "capability": "tracking_only"}


@router.get("/holdings", response_model=dict[str, object])
def holdings(user: AccountReader, db: DbSession) -> dict[str, object]:
    rows = db.scalars(
        select(StockTransaction)
        .where(StockTransaction.user_id == user.id)
        .order_by(StockTransaction.traded_at)
    ).all()
    portfolio = ledger.build(
        tuple(
            ledger.Transaction(
                exchange=row.exchange,
                symbol=row.symbol,
                kind=ledger.TxKind(row.kind),
                quantity=row.quantity,
                price=row.price,
                currency=row.currency,
                at=row.traded_at.replace(tzinfo=row.traded_at.tzinfo or UTC),
                fees=row.fees,
                taxes=row.taxes,
                source=row.source,
                note=row.note,
            )
            for row in rows
        )
    )
    return {
        "positions": [
            {
                "exchange": p.exchange,
                "symbol": p.symbol,
                "shares": f"{p.shares.normalize():f}",
                "average_cost": str(p.average_cost.quantize(Decimal("0.0001"))),
                "currency": p.currency,
                "cost_basis": str(p.cost_basis.quantize(Decimal("0.01"))),
            }
            for p in portfolio.positions()
        ],
        "transactions": [_tx_row(row) for row in rows],
    }


@router.post("/holdings", response_model=dict[str, object], status_code=201)
def add_transaction(payload: TransactionIn, user: AccountWriter, db: DbSession) -> dict[str, object]:
    tx = _to_transaction(payload)
    db.add(
        StockTransaction(
            user_id=user.id,
            exchange=tx.exchange,
            symbol=tx.symbol,
            kind=tx.kind.value,
            quantity=tx.quantity,
            price=tx.price,
            currency=tx.currency,
            fees=tx.fees,
            taxes=tx.taxes,
            traded_at=tx.at,
            source="manual",
            note=tx.note,
        )
    )
    db.commit()
    return {"stored": True, "exchange": tx.exchange, "symbol": tx.symbol, "kind": tx.kind.value}


@router.post("/holdings/import", response_model=dict[str, object], status_code=201)
def import_holdings(payload: CsvIn, user: AccountWriter, db: DbSession) -> dict[str, object]:
    try:
        transactions = ledger.import_csv(payload.text)
        portfolio = ledger.build(transactions)
        for tx in portfolio.transactions:
            db.add(
                StockTransaction(
                    user_id=user.id,
                    exchange=tx.exchange,
                    symbol=tx.symbol,
                    kind=tx.kind.value,
                    quantity=tx.quantity,
                    price=tx.price,
                    currency=tx.currency,
                    fees=tx.fees,
                    taxes=tx.taxes,
                    traded_at=tx.at,
                    source="csv",
                    note=tx.note,
                )
            )
    except ledger.LedgerError as error:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(error)) from error
    db.commit()
    return {"imported": len(transactions)}


@router.post("/quotes", response_model=dict[str, object], status_code=201)
def record_quote(payload: QuoteIn, _: AccountWriter, db: DbSession) -> dict[str, object]:
    try:
        quote = ledger.Quote(
            price=Decimal(payload.price),
            currency=payload.currency.upper(),
            as_of=payload.as_of,
            source=payload.source,
            delay_minutes=payload.delay_minutes,
        )
    except (ValueError, ArithmeticError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    row = db.scalar(
        select(StockQuote).where(
            StockQuote.exchange == payload.exchange.upper(), StockQuote.symbol == payload.symbol.upper()
        )
    )
    if row is None:
        row = StockQuote(
            exchange=payload.exchange.upper(),
            symbol=payload.symbol.upper(),
            price=quote.price,
            currency=quote.currency,
            as_of=quote.as_of,
            source=quote.source,
            delay_minutes=quote.delay_minutes,
        )
        db.add(row)
    else:
        row.price, row.currency, row.as_of = quote.price, quote.currency, quote.as_of
        row.source, row.delay_minutes = quote.source, quote.delay_minutes
    db.commit()
    return {"stored": True, "status": quote.status(now=datetime.now(UTC))}


@router.post("/fx", response_model=dict[str, object], status_code=201)
def record_rate(payload: RateIn, _: AccountWriter, db: DbSession) -> dict[str, object]:
    try:
        rate = Decimal(payload.rate)
        if rate <= 0:
            raise ValueError("rate must be positive")
    except (ValueError, ArithmeticError) as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    db.add(
        ExchangeRateRecord(
            base=payload.base.upper(),
            quote=payload.quote.upper(),
            rate=rate,
            as_of=payload.as_of,
            source=payload.source,
        )
    )
    db.commit()
    return {"stored": True}


@router.get("/portfolio", response_model=dict[str, object])
def portfolio_valuation(
    user: AccountReader,
    db: DbSession,
    target: str = Query(default="TZS", min_length=3, max_length=3),
    now: datetime | None = None,
) -> dict[str, object]:
    moment = now or datetime.now(UTC)
    rows = db.scalars(
        select(StockTransaction)
        .where(StockTransaction.user_id == user.id)
        .order_by(StockTransaction.traded_at)
    ).all()
    portfolio = ledger.build(
        tuple(
            ledger.Transaction(
                exchange=row.exchange,
                symbol=row.symbol,
                kind=ledger.TxKind(row.kind),
                quantity=row.quantity,
                price=row.price,
                currency=row.currency,
                at=row.traded_at.replace(tzinfo=row.traded_at.tzinfo or UTC),
                fees=row.fees,
                taxes=row.taxes,
                source=row.source,
                note=row.note,
            )
            for row in rows
        )
    )
    quotes = {
        (row.exchange, row.symbol): ledger.Quote(
            price=row.price,
            currency=row.currency,
            as_of=row.as_of.replace(tzinfo=row.as_of.tzinfo or UTC),
            source=row.source,
            delay_minutes=row.delay_minutes,
        )
        for row in db.scalars(select(StockQuote)).all()
    }
    fx = ledger.FxTable()
    for rate in db.scalars(select(ExchangeRateRecord)).all():
        fx.add(rate.base, rate.quote, rate.rate, rate.as_of.replace(tzinfo=rate.as_of.tzinfo or UTC))
    try:
        valuation = portfolio.valuation(quotes, fx, target=target, now=moment)
    except ledger.LedgerError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "valuation": valuation,
        "execution": "tracking only: no order is routed to any of these exchanges",
    }


@router.get("/sources", response_model=dict[str, object])
def data_sources(
    _: AccountReader, exchange: str | None = None, now: datetime | None = None
) -> dict[str, object]:
    rows = (
        [source.as_dict() for source in REGISTRY.for_exchange(exchange)]
        if exchange
        else [source.as_dict() for source in REGISTRY.sources.values()]
    )
    return {
        "sources": rows,
        "health": REGISTRY.health(now=now or datetime.now(UTC)),
        "kinds": [kind.value for kind in SourceKind],
    }
