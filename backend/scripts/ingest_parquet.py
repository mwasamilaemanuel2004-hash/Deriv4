"""Ingest a licence-checked parquet bar file into the dataset registry.

The registry in ``app.data.sources`` decides whether a file may be used for the
declared purpose; this script refuses anything it cannot vouch for. Every stored
version carries the file's SHA-256, the licence, the loader's quality report and
the exact request that produced it, so a backtest can name the bytes it read.

    ../.venv/bin/python scripts/ingest_parquet.py /tmp/fx/EURUSD_H4.parquet \
        --source hf_yllvar_fx --symbol EURUSD --division forex \
        --timeframe H4 --interval 14400

Re-running on identical content writes nothing and returns the existing version.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from app.data import datasets
from app.data.parquet_source import ColumnMap, VolumeKind, fixed_holidays, load_candles
from app.data.sources import Usage, require_usable
from app.database import SessionLocal
from app.enums import MarketDivision


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--source", required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--division", required=True, choices=[d.value for d in MarketDivision])
    parser.add_argument("--timeframe", required=True)
    parser.add_argument("--interval", type=float, required=True, help="seconds per bar")
    parser.add_argument("--purpose", default=Usage.RESEARCH.value, choices=[u.value for u in Usage])
    parser.add_argument("--time-column", default="Time")
    parser.add_argument("--volume-column", default="Volume")
    parser.add_argument("--volume-kind", default=VolumeKind.TICK_COUNT.value)
    parser.add_argument("--session-gap", type=float, default=3 * 86_400)
    parser.add_argument("--holidays", action="store_true", help="declare New Year and Christmas")
    parser.add_argument(
        "--tail-bars",
        type=int,
        default=None,
        help="ingest only the most recent N bars. The raw file is never modified: a derived "
        "file is written beside it and the derivation is recorded in the provenance, because "
        "the relational research store caps one version at 5000 bars",
    )
    args = parser.parse_args()

    entry = require_usable(args.source, Usage(args.purpose))
    digest = hashlib.sha256(args.path.read_bytes()).hexdigest()
    derived_from: dict[str, object] = {}
    path = args.path
    if args.tail_bars is not None:
        import pyarrow.parquet as pq

        table = pq.read_table(args.path)
        if table.num_rows > args.tail_bars:
            path = args.path.with_name(f"{args.path.stem}.tail{args.tail_bars}.parquet")
            pq.write_table(table.slice(table.num_rows - args.tail_bars), path)
            derived_from = {
                "derived_from": args.path.name,
                "derived_from_sha256": digest,
                "rows_in_source": table.num_rows,
                "rows_kept": args.tail_bars,
                "rule": f"most recent {args.tail_bars} rows, no other transformation",
            }
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
    candles, report = load_candles(
        path,
        source_id=args.source,
        purpose=Usage(args.purpose),
        symbol=args.symbol,
        division=MarketDivision(args.division),
        timeframe=args.timeframe,
        interval_seconds=args.interval,
        columns=ColumnMap(args.time_column, "Open", "High", "Low", "Close", args.volume_column),
        volume_kind=VolumeKind(args.volume_kind),
        session_gap_seconds=args.session_gap,
        holidays=fixed_holidays(range(1990, 2100)) if args.holidays else frozenset(),
    )
    with SessionLocal() as session:
        row, created = datasets.ingest(
            session,
            candles.as_price_series(),
            timeframe=args.timeframe,
            description=f"{args.symbol} {args.timeframe} from {entry.provider}",
            request={
                "source_id": entry.id,
                "source_url": entry.url,
                "licence": entry.licence,
                "purpose": args.purpose,
                "file": path.name,
                "file_sha256": digest,
                "volume_kind": args.volume_kind,
                "interval_seconds": args.interval,
                "rows_in_file": report.rows,
                **derived_from,
            },
            expected_interval_seconds=args.interval,
            candles=candles,
        )
    print(
        json.dumps(
            {
                "dataset_id": row.dataset_id,
                "version": row.version,
                "created": created,
                "content_hash": row.content_hash,
                "bar_count": row.bar_count,
                "status": row.status,
                "first": datetime.fromtimestamp(row.first_timestamp or 0, UTC).isoformat(),
                "last": datetime.fromtimestamp(row.last_timestamp or 0, UTC).isoformat(),
                "file_sha256": digest,
                "licence": entry.licence,
                "quality": report.as_dict(),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
