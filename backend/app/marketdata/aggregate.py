"""Aggregation with point-in-time semantics.

Two rules decide whether an aggregate is honest:

1. A coarse bar exists only when every fine bar inside it exists. Otherwise the aggregate is
   a partial bucket dressed as a complete bar.
2. A bar is usable for a decision only after its ``close_time``. ``latest_closed`` enforces
   this so a strategy cannot read a bar the market has not finished printing.

Resampling is floor-aligned to the Unix epoch, which is what exchanges and charting
libraries assume; the module states it rather than leaving the alignment implicit.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.marketdata.contracts import (
    TIMEFRAME_SECONDS,
    Bar,
    MarketDataError,
    Provenance,
    Trade,
)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _floor(moment: datetime, seconds: int) -> datetime:
    return EPOCH + timedelta(seconds=(moment - EPOCH).total_seconds() // seconds * seconds)


def bars_from_trades(
    trades: list[Trade],
    *,
    timeframe: str,
    provider: str,
    retrieved_at: datetime,
    collection_id: str = "",
) -> list[Bar]:
    """Build bars from prints. Buckets with no prints produce no bar."""
    if timeframe not in TIMEFRAME_SECONDS:
        raise MarketDataError(f"unknown timeframe {timeframe!r}")
    if not trades:
        return []
    symbols = {trade.symbol for trade in trades}
    if len(symbols) != 1:
        raise MarketDataError("a bar series is built from one symbol at a time")
    symbol = trades[0].symbol
    seconds = TIMEFRAME_SECONDS[timeframe]
    ordered = sorted(trades, key=lambda trade: trade.traded_at)
    buckets: dict[datetime, list[Trade]] = {}
    for trade in ordered:
        buckets.setdefault(_floor(trade.traded_at, seconds), []).append(trade)
    provenance = Provenance(provider=provider, retrieved_at=retrieved_at, collection_id=collection_id)
    bars: list[Bar] = []
    for opened in sorted(buckets):
        bucket = buckets[opened]
        prices = [trade.price for trade in bucket]
        bars.append(
            Bar(
                symbol=symbol,
                timeframe=timeframe,
                open_time=opened,
                close_time=opened + timedelta(seconds=seconds),
                open=prices[0],
                high=max(prices),
                low=min(prices),
                close=prices[-1],
                volume=sum(trade.size for trade in bucket),
                trades=len(bucket),
                provenance=provenance,
            )
        )
    return bars


def resample(bars: list[Bar], target: str, *, allow_partial: bool = False) -> list[Bar]:
    """Aggregate finer bars into ``target`` timeframe, refusing partial buckets by default."""
    if target not in TIMEFRAME_SECONDS:
        raise MarketDataError(f"unknown timeframe {target!r}")
    if not bars:
        return []
    source = bars[0].timeframe
    if TIMEFRAME_SECONDS[target] <= TIMEFRAME_SECONDS[source]:
        raise MarketDataError(f"{target} is not coarser than {source}")
    if TIMEFRAME_SECONDS[target] % TIMEFRAME_SECONDS[source] != 0:
        raise MarketDataError(f"{target} is not a multiple of {source}")
    expected = TIMEFRAME_SECONDS[target] // TIMEFRAME_SECONDS[source]
    ordered = sorted(bars, key=lambda bar: bar.open_time)
    seconds = TIMEFRAME_SECONDS[target]
    groups: dict[datetime, list[Bar]] = {}
    for bar in ordered:
        groups.setdefault(_floor(bar.open_time, seconds), []).append(bar)
    output: list[Bar] = []
    for opened in sorted(groups):
        group = groups[opened]
        if not allow_partial and len(group) < expected:
            continue
        output.append(
            Bar(
                symbol=group[0].symbol,
                timeframe=target,
                open_time=opened,
                close_time=opened + timedelta(seconds=seconds),
                open=group[0].open,
                high=max(bar.high for bar in group),
                low=min(bar.low for bar in group),
                close=group[-1].close,
                volume=sum(bar.volume for bar in group),
                trades=sum(bar.trades or 0 for bar in group) or None,
                provenance=group[0].provenance,
            )
        )
    return output


def latest_closed(bars: list[Bar], *, now: datetime) -> Bar | None:
    """The most recent bar that has finished printing at ``now``."""
    closed = [bar for bar in bars if bar.close_time <= now]
    return max(closed, key=lambda bar: bar.close_time) if closed else None


def align_on_close(*series: list[Bar]) -> list[tuple[Bar, ...]]:
    """Join series on ``close_time``. Only timestamps present in every series survive."""
    if not series:
        return []
    indexes = [{bar.close_time: bar for bar in bars} for bars in series]
    shared = set(indexes[0])
    for index in indexes[1:]:
        shared &= set(index)
    return [tuple(index[moment] for index in indexes) for moment in sorted(shared)]
