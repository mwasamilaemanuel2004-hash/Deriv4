"""Run the validation protocol over a real, licence-checked parquet file.

Every number printed here comes from the file named on the command line and the
existing engine. Nothing is synthesised, and a strategy that fails prints why.

    ../.venv/bin/python scripts/validate_real_dataset.py /tmp/AUDCAD_H4.parquet \
        --source hf_yllvar_fx --symbol AUDCAD --timeframe H4 --interval 14400

The file is not downloaded for you: the licence check in ``app.data.sources``
decides what may be used, and a human decides what to spend bandwidth on.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from app.data.parquet_source import ColumnMap, VolumeKind, fixed_holidays, load_candles
from app.data.sources import Usage, require_usable
from app.enums import MarketDivision
from app.research.backtest import CostModel, ValidationPolicy, evaluate
from app.research.strategies import catalogue


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--source", required=True)
    parser.add_argument("--purpose", default=Usage.RESEARCH.value, choices=[u.value for u in Usage])
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--division", required=True, choices=[d.value for d in MarketDivision])
    parser.add_argument("--timeframe", required=True)
    parser.add_argument("--interval", type=float, required=True, help="seconds per bar")
    parser.add_argument("--time-column", default="Time")
    parser.add_argument("--volume-column", default="Volume")
    parser.add_argument("--volume-kind", default=VolumeKind.TICK_COUNT.value)
    parser.add_argument("--session-gap", type=float, default=3 * 86_400)
    parser.add_argument(
        "--fixed-holidays",
        action="store_true",
        help="treat 1 January and 25 December as closures in every year of the file",
    )
    parser.add_argument("--spread-bps", type=float, default=2.5)
    parser.add_argument("--slippage-bps", type=float, default=1.0)
    parser.add_argument("--fee-bps", type=float, default=0.0)
    parser.add_argument("--bars-per-year", type=float, default=1512.0)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()

    entry = require_usable(args.source, Usage(args.purpose))
    digest = hashlib.sha256(args.path.read_bytes()).hexdigest()
    candles, report = load_candles(
        args.path,
        source_id=args.source,
        purpose=Usage(args.purpose),
        symbol=args.symbol,
        division=MarketDivision(args.division),
        timeframe=args.timeframe,
        interval_seconds=args.interval,
        columns=ColumnMap(
            time=args.time_column,
            open="Open",
            high="High",
            low="Low",
            close="Close",
            volume=args.volume_column,
        ),
        volume_kind=VolumeKind(args.volume_kind),
        session_gap_seconds=args.session_gap,
        holidays=fixed_holidays(range(1970, 2100)) if args.fixed_holidays else frozenset(),
    )
    series = candles.as_price_series()
    costs = CostModel(fee_bps=args.fee_bps, spread_bps=args.spread_bps, slippage_bps=args.slippage_bps)
    policy = ValidationPolicy()

    print(
        json.dumps(
            {
                "file": args.path.name,
                "sha256": digest,
                "licence": entry.licence,
                "status": entry.status.value,
                "quality": report.as_dict(),
                "costs": costs.as_dict(),
                "bars_per_year": args.bars_per_year,
            },
            indent=2,
        )
    )

    for spec in catalogue():
        proof = evaluate(
            series,
            spec,
            costs=costs,
            policy=policy,
            bars_per_year=args.bars_per_year,
            seed=args.seed,
        )
        payload = proof.as_dict()
        print(
            json.dumps(
                {
                    "strategy": spec.key,
                    "status": str(proof.status),
                    "in_sample": payload["in_sample"],
                    "out_of_sample": payload["out_of_sample"],
                    "reasons": payload["reasons"],
                },
                indent=2,
                default=str,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
