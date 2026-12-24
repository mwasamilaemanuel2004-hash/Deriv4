"""A durable bar store with idempotent writes and coverage reporting.

The store is SQLite: it needs no server, survives a process restart, and is fast enough for
research-scale ingestion (measured, see `docs/marketdata/MAI01_DATA_INFRASTRUCTURE.md`). The
schema is intentionally the subset of a Postgres schema that a migration can copy line for
line, so moving to the platform database later is a migration, not a rewrite.

Rules enforced here:

* the primary key is ``(symbol, timeframe, open_time)``, so re-ingesting the same bar is an
  update and never a duplicate;
* a bar without provenance cannot be written, because the ``Provenance`` type has no default;
* coverage, gaps and freshness are queries, not assumptions. A caller asks the store what it
  actually holds before a backtest.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.marketdata.contracts import (
    TIMEFRAME_SECONDS,
    Bar,
    Provenance,
    SourceKind,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS bars (
    symbol        TEXT NOT NULL,
    timeframe     TEXT NOT NULL,
    open_time     TEXT NOT NULL,
    close_time    TEXT NOT NULL,
    open          REAL NOT NULL,
    high          REAL NOT NULL,
    low           REAL NOT NULL,
    close         REAL NOT NULL,
    volume        REAL NOT NULL,
    trades        INTEGER,
    provider      TEXT NOT NULL,
    retrieved_at  TEXT NOT NULL,
    source_kind   TEXT NOT NULL,
    collection_id TEXT NOT NULL,
    PRIMARY KEY (symbol, timeframe, open_time)
);
CREATE INDEX IF NOT EXISTS bars_by_symbol_time ON bars (symbol, timeframe, open_time);
CREATE TABLE IF NOT EXISTS ingest_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol        TEXT NOT NULL,
    timeframe     TEXT NOT NULL,
    rows_written  INTEGER NOT NULL,
    rows_replaced INTEGER NOT NULL,
    provider      TEXT NOT NULL,
    recorded_at   TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class Coverage:
    symbol: str
    timeframe: str
    rows: int
    first_open: datetime | None
    last_close: datetime | None
    missing_inside_span: int

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "rows": self.rows,
            "first_open": self.first_open.isoformat() if self.first_open else None,
            "last_close": self.last_close.isoformat() if self.last_close else None,
            "missing_inside_span": self.missing_inside_span,
            "complete": self.missing_inside_span == 0,
        }


class BarStore:
    """Append-or-replace bar storage, keyed to make ingestion idempotent."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        self._connection = sqlite3.connect(self.path)
        self._connection.executescript(SCHEMA)
        self._connection.commit()

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> BarStore:
        return self

    def __exit__(self, *_exception: object) -> None:
        self.close()

    def upsert(self, bars: list[Bar]) -> tuple[int, int]:
        """Write bars; returns (inserted, replaced). Same bar twice is not two bars."""
        if not bars:
            return (0, 0)
        inserted = 0
        replaced = 0
        for bar in bars:
            existing = self._connection.execute(
                "SELECT 1 FROM bars WHERE symbol = ? AND timeframe = ? AND open_time = ?",
                (bar.symbol, bar.timeframe, bar.open_time.isoformat()),
            ).fetchone()
            self._connection.execute(
                """
                INSERT INTO bars (
                    symbol, timeframe, open_time, close_time, open, high, low, close,
                    volume, trades, provider, retrieved_at, source_kind, collection_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, timeframe, open_time) DO UPDATE SET
                    close_time = excluded.close_time,
                    open = excluded.open, high = excluded.high, low = excluded.low,
                    close = excluded.close, volume = excluded.volume, trades = excluded.trades,
                    provider = excluded.provider, retrieved_at = excluded.retrieved_at,
                    source_kind = excluded.source_kind, collection_id = excluded.collection_id
                """,
                (
                    bar.symbol,
                    bar.timeframe,
                    bar.open_time.isoformat(),
                    bar.close_time.isoformat(),
                    bar.open,
                    bar.high,
                    bar.low,
                    bar.close,
                    bar.volume,
                    bar.trades,
                    bar.provenance.provider,
                    bar.provenance.retrieved_at.isoformat(),
                    bar.provenance.source_kind.value,
                    bar.provenance.collection_id,
                ),
            )
            if existing:
                replaced += 1
            else:
                inserted += 1
        first = bars[0]
        self._connection.execute(
            "INSERT INTO ingest_log (symbol, timeframe, rows_written, rows_replaced, provider, recorded_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                first.symbol,
                first.timeframe,
                inserted,
                replaced,
                first.provenance.provider,
                datetime.now(UTC).isoformat(),
            ),
        )
        self._connection.commit()
        return (inserted, replaced)

    def series(
        self,
        symbol: str,
        timeframe: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int | None = None,
    ) -> list[Bar]:
        query = "SELECT * FROM bars WHERE symbol = ? AND timeframe = ?"
        parameters: list[object] = [symbol, timeframe]
        if start is not None:
            query += " AND open_time >= ?"
            parameters.append(start.astimezone(UTC).isoformat())
        if end is not None:
            query += " AND close_time <= ?"
            parameters.append(end.astimezone(UTC).isoformat())
        query += " ORDER BY open_time"
        if limit is not None:
            query += " LIMIT ?"
            parameters.append(limit)
        return [self._row_to_bar(row) for row in self._connection.execute(query, parameters)]

    @staticmethod
    def _row_to_bar(row: tuple[object, ...]) -> Bar:
        (
            symbol,
            timeframe,
            open_time,
            close_time,
            opened,
            high,
            low,
            close,
            volume,
            trades,
            provider,
            retrieved_at,
            source_kind,
            collection_id,
        ) = row
        return Bar(
            symbol=str(symbol),
            timeframe=str(timeframe),
            open_time=datetime.fromisoformat(str(open_time)),
            close_time=datetime.fromisoformat(str(close_time)),
            open=float(opened),  # type: ignore[arg-type]
            high=float(high),  # type: ignore[arg-type]
            low=float(low),  # type: ignore[arg-type]
            close=float(close),  # type: ignore[arg-type]
            volume=float(volume),  # type: ignore[arg-type]
            trades=None if trades is None else int(str(trades)),
            provenance=Provenance(
                provider=str(provider),
                retrieved_at=datetime.fromisoformat(str(retrieved_at)),
                source_kind=SourceKind(str(source_kind)),
                collection_id=str(collection_id),
            ),
        )

    def coverage(self, symbol: str, timeframe: str) -> Coverage:
        row = self._connection.execute(
            "SELECT COUNT(*), MIN(open_time), MAX(close_time) FROM bars WHERE symbol = ? AND timeframe = ?",
            (symbol, timeframe),
        ).fetchone()
        assert row is not None
        count = int(row[0])
        if count == 0:
            return Coverage(symbol, timeframe, 0, None, None, 0)
        first_open = datetime.fromisoformat(str(row[1]))
        last_close = datetime.fromisoformat(str(row[2]))
        step = TIMEFRAME_SECONDS[timeframe]
        expected = int((last_close - first_open).total_seconds() // step)
        return Coverage(
            symbol=symbol,
            timeframe=timeframe,
            rows=count,
            first_open=first_open,
            last_close=last_close,
            missing_inside_span=max(expected - count, 0),
        )

    def gaps(self, symbol: str, timeframe: str) -> list[tuple[datetime, datetime]]:
        """Missing ranges inside the stored span, as (last_present_close, next_present_open)."""
        bars = self.series(symbol, timeframe)
        if len(bars) < 2:
            return []
        step = timedelta(seconds=TIMEFRAME_SECONDS[timeframe])
        return [
            (previous.close_time, current.open_time)
            for previous, current in zip(bars, bars[1:], strict=False)
            if current.open_time - previous.close_time >= step
        ]

    def ingest_log(self) -> list[dict[str, object]]:
        rows = self._connection.execute(
            "SELECT symbol, timeframe, rows_written, rows_replaced, provider, recorded_at"
            " FROM ingest_log ORDER BY id"
        )
        columns = ("symbol", "timeframe", "rows_written", "rows_replaced", "provider", "recorded_at")
        return [dict(zip(columns, row, strict=True)) for row in rows]
