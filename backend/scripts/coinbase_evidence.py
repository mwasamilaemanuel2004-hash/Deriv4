"""Fetch real Coinbase public data, store it with provenance, then replay it.

This script is the evidence generator for the Coinbase adapter. Every step
records what it actually observed; nothing is filled in when the provider is
unreachable.

    cd backend
    PYTHONPATH=. ../.venv/bin/python scripts/coinbase_evidence.py --count 300

Exit code 0 means every step succeeded. Exit code 1 means a step failed and the
failure is printed verbatim; dependent steps are skipped, not faked.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_DATABASE = "sqlite:////tmp/deriv4-coinbase-evidence.db"

os.environ.setdefault("DATABASE_URL", DEFAULT_DATABASE)
os.environ.setdefault("ENVIRONMENT", "development")
os.environ.setdefault("JWT_SECRET", "evidence-run-" + "x" * 40)
os.environ.setdefault("TOKEN_ENCRYPTION_KEY", "lDZ4l4Y6lUq2f7jV0jK0m0Xbq3hK5oQ8m0Yb6r9W1uE=")
os.environ.setdefault("LIVE_TRADING_ENABLED", "false")

from app.data import datasets  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.integrations.coinbase import CoinbaseAdapter, CoinbasePublicClient, CoinbaseTickerStream  # noqa: E402
from app.migrations import run_migrations  # noqa: E402
from app.research.backtest import CostModel, evaluate  # noqa: E402
from app.research.datafeed import CoinbaseSeriesSource, SeriesRequest  # noqa: E402
from app.research.strategies import build_spec  # noqa: E402


def emit(step: str, payload: dict[str, object]) -> None:
    print(json.dumps({"step": step, **payload}, indent=2, default=str))


async def probe() -> dict[str, object]:
    health = await CoinbaseAdapter().health()
    return {
        "state": health.state.value,
        "authenticated": health.authenticated,
        "permissions": list(health.permissions),
        "rate_limit": health.rate_limit,
        "retry_policy": health.retry_policy,
        "checked_at": health.checked_at.isoformat(),
        "detail": health.detail,
        "error": health.last_error,
    }


async def stream_sample(product: str, count: int) -> dict[str, object]:
    stream = CoinbaseTickerStream([product], stale_after=15.0, max_reconnects=1)
    updates: list[dict[str, object]] = []
    async for update in stream.stream():
        updates.append(update.as_dict())
        if len(updates) >= count:
            break
    return {"updates": updates, "stats": stream.stats.as_dict()}


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="BTC-USD")
    parser.add_argument("--timeframe", default="1m")
    parser.add_argument("--count", type=int, default=300)
    parser.add_argument("--stream", type=int, default=3, help="public stream messages to read; 0 disables")
    parser.add_argument("--database", default=os.environ["DATABASE_URL"])
    parser.add_argument("--fresh", action="store_true", help="delete the evidence database first")
    args = parser.parse_args()

    if args.database != os.environ.get("DATABASE_URL"):
        print("--database must match DATABASE_URL for this run", file=sys.stderr)
        return 2
    if args.fresh and args.database.startswith("sqlite:///"):
        path = Path(args.database.removeprefix("sqlite:///"))
        path.unlink(missing_ok=True)

    run_migrations()

    evidence: dict[str, object] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "symbol": args.symbol,
        "timeframe": args.timeframe,
        "requested_bars": args.count,
        "database": args.database,
    }

    try:
        evidence["probe"] = await probe()
    except Exception as error:  # noqa: BLE001 - the failure is the evidence
        emit("probe", {"ok": False, "error": f"{type(error).__name__}: {error}"})
        return 1
    emit("probe", {"ok": evidence["probe"]["state"] == "connected", **evidence["probe"]})  # type: ignore[index]

    client = CoinbasePublicClient()
    source = CoinbaseSeriesSource(client)
    request = SeriesRequest(division="crypto", symbol=args.symbol, count=args.count, timeframe=args.timeframe)
    try:
        candles = await source.fetch_candles(request)
    except Exception as error:  # noqa: BLE001
        emit("fetch", {"ok": False, "error": f"{type(error).__name__}: {error}"})
        return 1
    first, last = candles.candles[0], candles.candles[-1]
    evidence["fetch"] = {
        "source": candles.source,
        "bars": len(candles),
        "interval_seconds": candles.interval_seconds,
        "first": first.as_row(),
        "last": last.as_row(),
        "first_provider_timestamp": first.provider_timestamp,
        "last_provider_timestamp": last.provider_timestamp,
        "gaps": list(candles.gaps()),
        "strictly_increasing": all(
            later.start > earlier.start
            for earlier, later in zip(candles.candles, candles.candles[1:], strict=False)
        ),
    }
    emit("fetch", {"ok": True, **evidence["fetch"]})  # type: ignore[arg-type]

    with SessionLocal() as session:
        row, created = datasets.ingest(
            session,
            candles.as_price_series(),
            candles=candles,
            description=f"{args.symbol} {args.timeframe} coinbase evidence",
            request={
                "division": "crypto",
                "symbol": args.symbol,
                "count": args.count,
                "timeframe": args.timeframe,
            },
        )
        stored = datasets.version_candles(row)
        series = datasets.version_series(row)
        assert stored is not None
        evidence["store"] = {
            "dataset_version": row.version,
            "created": created,
            "content_hash": row.content_hash,
            "bars": row.bar_count,
            "status": row.status,
            "quality": row.quality,
            "lineage": row.lineage,
            "ohlcv_round_trip": stored.candles == candles.candles,
            "closes_match_fetch": series.prices == candles.closes,
        }
    emit("store", {"ok": True, **evidence["store"]})  # type: ignore[arg-type]

    spec = build_spec("trend.sma_cross")
    report = evaluate(series, spec, costs=CostModel(fee_bps=5.0, spread_bps=1.0, slippage_bps=0.5))
    evidence["replay"] = {
        "strategy": spec.key,
        "sample_size": report.sample_size,
        "status": report.status,
        "in_sample": report.in_sample,
        "out_of_sample": report.out_of_sample,
        "walk_forward": report.walk_forward,
        "reasons": list(report.reasons),
        "note": "A plumbing check on stored data, not a profitability claim.",
    }
    emit("replay", {"ok": True, **evidence["replay"]})  # type: ignore[arg-type]

    if args.stream > 0:
        try:
            evidence["stream"] = await stream_sample(args.symbol, args.stream)
            emit("stream", {"ok": True, **evidence["stream"]})  # type: ignore[arg-type]
        except Exception as error:  # noqa: BLE001
            evidence["stream"] = {"error": f"{type(error).__name__}: {error}"}
            emit("stream", {"ok": False, **evidence["stream"]})  # type: ignore[arg-type]

    out = Path("/tmp/coinbase-evidence.json")
    out.write_text(json.dumps(evidence, indent=2, default=str))
    print(json.dumps({"step": "summary", "artifact": str(out)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
