"""Measure the market-data path. Numbers here go into the MAI-01 report, not into a slide.

Run: PYTHONPATH=. ../.venv/bin/python scripts/bench_marketdata.py
"""

from __future__ import annotations

import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.marketdata.aggregate import bars_from_trades, resample
from app.marketdata.contracts import TIMEFRAME_SECONDS, Bar, Provenance, Timeframe, Trade
from app.marketdata.store import BarStore
from app.marketdata.validate import validate_bars

SYMBOL = "R_100"
START = datetime(2025, 1, 1, tzinfo=UTC)
PROVIDER = Provenance(provider="deriv", retrieved_at=START)


def build(count: int) -> list[Bar]:
    bars = []
    for index in range(count):
        opened = START + timedelta(minutes=index)
        price = 100.0 + (index % 500) * 0.01
        bars.append(
            Bar(
                symbol=SYMBOL,
                timeframe=Timeframe.M1,
                open_time=opened,
                close_time=opened + timedelta(minutes=1),
                open=price,
                high=price + 0.05,
                low=price - 0.05,
                close=price + 0.01,
                volume=10.0 + (index % 7),
                trades=4,
                provenance=PROVIDER,
            )
        )
    return bars


def timed(label: str, function, *args, **kwargs):  # type: ignore[no-untyped-def]
    started = time.perf_counter()
    result = function(*args, **kwargs)
    elapsed = time.perf_counter() - started
    print(f"{label:<44}{elapsed:>10.3f} s")
    return result, elapsed


def main() -> None:
    count = 120_000
    bars = build(count)
    print(f"rows built: {count:,}")

    _, validation_seconds = timed("validate 120k bars", validate_bars, bars)

    directory = tempfile.mkdtemp()
    path = Path(directory) / "bench.sqlite"
    with BarStore(path) as store:
        _, ingest_seconds = timed("ingest 120k bars (sqlite, one commit)", store.upsert, bars)
        print(f"{'ingest throughput':<44}{count / ingest_seconds:>10,.0f} bars/s")

        _, query_seconds = timed("query newest 5,000 bars", store.series, SYMBOL, Timeframe.M1, limit=5000)
        _, coverage_seconds = timed("coverage query", store.coverage, SYMBOL, Timeframe.M1)
        _, count_seconds = timed("count 120k rows", store.coverage, SYMBOL, Timeframe.M1)

        coarse, resample_seconds = timed("resample 120k x 1m -> 15m", resample, bars, Timeframe.M15)

    trades = [
        Trade(SYMBOL, 100.0 + (index % 50) * 0.01, 1.0, START + timedelta(seconds=index * 7))
        for index in range(50_000)
    ]
    aggregated, trade_seconds = timed(
        "50k trades -> 1m bars",
        bars_from_trades,
        trades,
        timeframe=Timeframe.M1,
        provider="deriv",
        retrieved_at=START,
    )

    size_mb = path.stat().st_size / 1_048_576
    print()
    print(f"sqlite file: {size_mb:.1f} MB for {count:,} bars")
    print(f"validation: {count / validation_seconds:,.0f} bars/s")
    print(f"query:      {5000 / query_seconds:,.0f} bars/s")
    print(f"coverage:   {coverage_seconds * 1000:.1f} ms")
    print(f"resample:   {len(coarse):,} fifteen-minute bars in {resample_seconds * 1000:.1f} ms")
    print(f"aggregate:  {len(aggregated):,} bars from 50k trades in {trade_seconds * 1000:.1f} ms")
    print(f"bar seconds: {TIMEFRAME_SECONDS[Timeframe.M1]} (sanity check)")
    _ = count_seconds


if __name__ == "__main__":
    main()
