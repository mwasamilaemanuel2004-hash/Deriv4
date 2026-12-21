"""Split a multi-symbol parquet file into one symbol's bars.

Most published market-data files are not one instrument: the Twelve Data financial
world model carries 51 US equities in a single table, and the Garyliuwen set carries
thousands. ``app.data.parquet_source.load_candles`` reads one series, so a study on a
multi-symbol file needs the rows for one symbol extracted first.

Extraction is deliberately a separate, explicit step rather than a hidden filter inside
the loader: a filter applied quietly is a filter nobody checks, and a study that claims
to be about AAPL while averaging over 51 symbols would be worse than no study.

The output is written with standard column names so the loader's ``ColumnMap`` stays
trivial, and rows are sorted by time so a downstream loader sees a monotonic series.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

OUTPUT_COLUMNS = ("time", "open", "high", "low", "close", "volume")


class SymbolExtractError(ValueError):
    """The file cannot be reduced to the requested symbol."""


@dataclass(frozen=True)
class ExtractReport:
    source_path: str
    output_path: str
    symbol: str
    rows_in_file: int
    rows_written: int
    symbols_in_file: int
    first_time: str | None
    last_time: str | None
    sha256: str

    def as_dict(self) -> dict[str, object]:
        return {
            "source_path": self.source_path,
            "output_path": self.output_path,
            "symbol": self.symbol,
            "rows_in_file": self.rows_in_file,
            "rows_written": self.rows_written,
            "symbols_in_file": self.symbols_in_file,
            "first_time": self.first_time,
            "last_time": self.last_time,
            "sha256": self.sha256,
        }


def extract_symbol(
    source: str | Path,
    destination: str | Path,
    *,
    symbol: str,
    symbol_column: str = "symbol",
    time_column: str = "datetime",
    columns: dict[str, str] | None = None,
) -> ExtractReport:
    """Write one symbol's OHLCV bars to ``destination`` and report what was found.

    ``columns`` maps an output name (``open``/``high``/``low``/``close``/``volume``) to
    the file's column name, for files that spell them differently.
    """
    path = Path(source)
    if not path.exists():
        raise SymbolExtractError(f"{path} does not exist")
    table = pq.read_table(path)
    names = set(table.column_names)
    if symbol_column not in names:
        raise SymbolExtractError(f"{path} has no {symbol_column!r} column")
    if time_column not in names:
        raise SymbolExtractError(f"{path} has no {time_column!r} column")

    mapping = columns or {}
    resolved: dict[str, str] = {}
    for name in ("open", "high", "low", "close", "volume"):
        column = mapping.get(name, name)
        if column not in names:
            if name == "volume":
                continue
            raise SymbolExtractError(f"{path} has no {column!r} column for {name}")
        resolved[name] = column

    symbols = pc.unique(table[symbol_column])
    mask = pc.equal(table[symbol_column], pa.scalar(symbol))
    selected = table.filter(mask)
    rows_written = selected.num_rows
    if rows_written == 0:
        known = sorted(str(value) for value in symbols.to_pylist())[:10]
        raise SymbolExtractError(f"{symbol!r} is not in {path}; first symbols are {known}")

    ordered = selected.sort_by([(time_column, "ascending")])
    output: dict[str, pa.Array] = {name: ordered[column] for name, column in resolved.items()}
    out_table = pa.table({"time": ordered[time_column], **output})
    destination_path = Path(destination)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(out_table, destination_path)

    digest = hashlib.sha256(destination_path.read_bytes()).hexdigest()
    times = out_table["time"]
    return ExtractReport(
        source_path=str(path),
        output_path=str(destination_path),
        symbol=symbol,
        rows_in_file=table.num_rows,
        rows_written=rows_written,
        symbols_in_file=len(symbols),
        first_time=str(pc.min(times).as_py()),
        last_time=str(pc.max(times).as_py()),
        sha256=digest,
    )
