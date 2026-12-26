"""Persistence for Deriv ticks so the quant layer can replay real history."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import TickSample

_INSERT_CHUNK = 500


def store_ticks(db: Session, symbol: str, ticks: list[tuple[int, float]]) -> int:
    """Insert ticks that are not stored yet. Returns how many rows were added."""
    if not ticks:
        return 0
    epochs = [int(epoch) for epoch, _ in ticks]
    existing: set[int] = set()
    for start in range(0, len(epochs), _INSERT_CHUNK):
        chunk = epochs[start : start + _INSERT_CHUNK]
        existing.update(
            db.scalars(
                select(TickSample.epoch).where(
                    TickSample.symbol == symbol, TickSample.epoch.in_(chunk)
                )
            )
        )
    rows = [
        TickSample(symbol=symbol, epoch=int(epoch), quote=float(quote))
        for epoch, quote in ticks
        if int(epoch) not in existing
    ]
    if not rows:
        return 0
    db.add_all(rows)
    db.commit()
    return len(rows)


def load_ticks(db: Session, symbol: str, limit: int = 5000) -> list[tuple[int, float]]:
    rows = db.execute(
        select(TickSample.epoch, TickSample.quote)
        .where(TickSample.symbol == symbol)
        .order_by(TickSample.epoch.desc())
        .limit(limit)
    ).all()
    return [(int(epoch), float(quote)) for epoch, quote in reversed(rows)]


def tick_coverage(db: Session, limit: int | None = None) -> list[dict[str, object]]:
    statement = (
        select(
            TickSample.symbol,
            func.count(TickSample.id),
            func.min(TickSample.epoch),
            func.max(TickSample.epoch),
        )
        .group_by(TickSample.symbol)
        .order_by(func.count(TickSample.id).desc())
    )
    if limit is not None:
        statement = statement.limit(limit)
    rows = db.execute(statement).all()
    return [
        {"symbol": symbol, "ticks": count, "first_epoch": first, "last_epoch": last}
        for symbol, count, first, last in rows
    ]
