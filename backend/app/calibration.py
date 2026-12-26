"""Per-symbol calibration from settled trades.

A single global prior treats every market as equally predictable. `symbol_calibration` records wins and
losses per symbol from contracts the desk actually settled, so the Beta prior for a symbol that has
behaved becomes tighter than the default Beta(10, 10). With no history the global prior applies.
"""

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import SymbolCalibration, Trade

PRIOR_STRENGTH = 10  # alpha = beta = PRIOR_STRENGTH with no settled history


def symbol_prior(db: Session, symbol: str) -> tuple[int, int]:
    """Wins and losses recorded for a symbol, used as extra Beta prior mass."""
    row = db.scalar(select(SymbolCalibration).where(SymbolCalibration.symbol == symbol))
    if row is None:
        return 0, 0
    wins = max(0, int(row.wins))
    losses = max(0, int(row.trials) - wins)
    return wins, losses


def record_outcome(db: Session, symbol: str, won: bool) -> SymbolCalibration:
    row = db.scalar(select(SymbolCalibration).where(SymbolCalibration.symbol == symbol))
    if row is None:
        row = SymbolCalibration(symbol=symbol, wins=0, trials=0)
        db.add(row)
    row.trials += 1
    if won:
        row.wins += 1
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    return row


def backfill_from_trades(db: Session) -> int:
    """Rebuild the table from settled trades. Returns the number of symbols updated."""
    settled = db.scalars(
        select(Trade).where(Trade.status.in_(("won", "lost")), Trade.profit.is_not(None))
    ).all()
    totals: dict[str, list[int]] = {}
    for trade in settled:
        wins, trials = totals.setdefault(trade.symbol, [0, 0])
        trials += 1
        if trade.profit is not None and trade.profit > 0:
            wins += 1
        totals[trade.symbol] = [wins, trials]

    now = datetime.now(timezone.utc)
    for symbol, (wins, trials) in totals.items():
        row = db.scalar(select(SymbolCalibration).where(SymbolCalibration.symbol == symbol))
        if row is None:
            row = SymbolCalibration(symbol=symbol, wins=0, trials=0)
            db.add(row)
        row.wins = wins
        row.trials = trials
        row.updated_at = now
    db.commit()
    return len(totals)


def calibration_table(db: Session, limit: int | None = None) -> list[dict[str, object]]:
    statement = (
        select(
            SymbolCalibration.symbol,
            SymbolCalibration.wins,
            SymbolCalibration.trials,
            SymbolCalibration.updated_at,
        )
        .order_by(SymbolCalibration.trials.desc(), SymbolCalibration.symbol)
    )
    if limit is not None:
        statement = statement.limit(limit)
    rows = db.execute(statement).all()
    table: list[dict[str, object]] = []
    for symbol, wins, trials, updated_at in rows:
        alpha = PRIOR_STRENGTH + int(wins)
        beta = PRIOR_STRENGTH + int(trials) - int(wins)
        table.append(
            {
                "symbol": symbol,
                "wins": int(wins),
                "losses": int(trials) - int(wins),
                "trials": int(trials),
                "alpha": alpha,
                "beta": beta,
                "mean": round(alpha / (alpha + beta), 4),
                "updated_at": updated_at,
            }
        )
    return table


def totals(db: Session) -> dict[str, int]:
    row = db.execute(
        select(func.count(SymbolCalibration.id), func.coalesce(func.sum(SymbolCalibration.trials), 0))
    ).one()
    return {"symbols": int(row[0]), "settled_trades": int(row[1])}
