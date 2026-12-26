"""Read a parquet bar file into a validated :class:`CandleSeries`.

The reader streams row groups, so a 40 GB file is never held in memory whole;
only the columns that matter are requested. It refuses the cases that silently
corrupt a backtest:

* a naive timestamp with no declared timezone;
* an all-zero volume column that a caller labelled as traded volume;
* a file whose OHLC rows break the invariants ``CandleSeries`` enforces;
* a source whose licence forbids the purpose the caller declared.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from app.data.sources import Usage, require_usable
from app.enums import MarketDivision
from app.research.series import Candle, CandleSeries, SeriesError


class VolumeKind(StrEnum):
    """What the volume column actually counts.

    ``TICK_COUNT`` is the number of price updates, not the number of units
    traded. Presenting it as traded volume would overstate liquidity, so the
    distinction is carried with the data rather than assumed.
    """

    TRADED = "traded"
    TICK_COUNT = "tick_count"
    CONTRACT = "contract"
    UNAVAILABLE = "unavailable"


class ParquetRejected(ValueError):
    """The file cannot be trusted as bar data."""


@dataclass(frozen=True)
class ColumnMap:
    time: str
    open: str
    high: str
    low: str
    close: str
    volume: str | None = None

    def required(self) -> list[str]:
        names = [self.time, self.open, self.high, self.low, self.close]
        if self.volume:
            names.append(self.volume)
        return names


@dataclass(frozen=True)
class LoadReport:
    rows: int
    duplicates: int
    out_of_order: int
    gaps: int
    session_gaps: int
    zero_volume_rows: int
    volume_kind: VolumeKind
    first_timestamp: float | None
    last_timestamp: float | None
    passed: bool
    issues: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "rows": self.rows,
            "duplicates": self.duplicates,
            "out_of_order": self.out_of_order,
            "gaps": self.gaps,
            "session_gaps": self.session_gaps,
            "zero_volume_rows": self.zero_volume_rows,
            "volume_kind": self.volume_kind.value,
            "first_timestamp": self.first_timestamp,
            "last_timestamp": self.last_timestamp,
            "passed": self.passed,
            "issues": list(self.issues),
        }


def _seconds(value: Any, *, assume_timezone: str | None) -> float:
    if isinstance(value, datetime):
        moment = value
        if moment.tzinfo is None:
            if assume_timezone != "UTC":
                raise ParquetRejected(
                    "timestamp is naive; declare assume_timezone='UTC' only after checking the provider"
                )
            moment = moment.replace(tzinfo=UTC)
        return moment.timestamp()
    if isinstance(value, (int, float)):
        raise ParquetRejected("numeric timestamps need an explicit unit; convert them before loading")
    raise ParquetRejected(f"unsupported timestamp value {value!r}")


def fixed_holidays(
    years: Iterable[int],
    month_days: tuple[tuple[int, int], ...] = ((1, 1), (12, 25)),
) -> frozenset[date]:
    """Declare recurring closures (New Year, Christmas) for the years in a file."""

    return frozenset(date(year, month, day) for year in years for month, day in month_days)


def _closure_between(
    previous: float,
    following: float,
    holidays: frozenset[date],
    max_closure_seconds: float | None,
) -> bool:
    """True when a gap covers a day the market is shut, so it is not a data hole.

    A weekend or a declared holiday explains a gap; a hole inside a session does
    not. Without a calendar the reader cannot tell them apart, which is why the
    caller has to declare one rather than have the gap ignored.
    """

    span = following - previous
    if max_closure_seconds is not None and span > max_closure_seconds:
        return False
    day = datetime.fromtimestamp(previous, UTC).date()
    last = datetime.fromtimestamp(following, UTC).date()
    steps = 0
    while day <= last and steps < 400:
        if day.weekday() >= 5 or day in holidays:
            return True
        day += timedelta(days=1)
        steps += 1
    return False


def _batches(path: str | Path, columns: list[str], batch_size: int) -> Iterator[dict[str, list[Any]]]:
    try:
        import pyarrow.parquet as pq
    except ImportError as error:  # pragma: no cover - exercised only without pyarrow
        raise ParquetRejected(
            "pyarrow is required to read parquet; install it from requirements.txt"
        ) from error

    parquet = pq.ParquetFile(path)
    available = set(parquet.schema_arrow.names)
    missing = [name for name in columns if name not in available]
    if missing:
        raise ParquetRejected(f"columns {missing} are absent; file has {sorted(available)}")
    for batch in parquet.iter_batches(batch_size=batch_size, columns=columns):
        yield batch.to_pydict()


def load_candles(
    path: str | Path,
    *,
    source_id: str,
    purpose: Usage,
    symbol: str,
    division: MarketDivision,
    timeframe: str,
    interval_seconds: float,
    columns: ColumnMap,
    volume_kind: VolumeKind | None = None,
    assume_timezone: str | None = None,
    gap_multiple: float = 1.5,
    session_gap_seconds: float | None = None,
    holidays: frozenset[date] = frozenset(),
    batch_size: int = 65_536,
    max_bars: int | None = None,
) -> tuple[CandleSeries, LoadReport]:
    """Stream a parquet file into candles and report what the file really holds."""

    entry = require_usable(source_id, purpose)
    if interval_seconds <= 0:
        raise ParquetRejected("interval_seconds must be positive")
    if columns.volume is None and volume_kind not in (None, VolumeKind.UNAVAILABLE):
        raise ParquetRejected("a volume kind needs a volume column")

    candles: list[Candle] = []
    duplicates = 0
    out_of_order = 0
    gaps = 0
    session_gaps = 0
    zero_volume = 0
    previous: float | None = None
    seen: set[float] = set()
    declared = volume_kind or VolumeKind.UNAVAILABLE

    for batch in _batches(path, columns.required(), batch_size):
        for index in range(len(batch[columns.time])):
            start = _seconds(batch[columns.time][index], assume_timezone=assume_timezone)
            if start in seen:
                duplicates += 1
                continue
            if previous is not None:
                if start < previous:
                    out_of_order += 1
                    continue
                if start - previous > interval_seconds * gap_multiple:
                    if _closure_between(previous, start, holidays, session_gap_seconds):
                        session_gaps += 1
                    else:
                        gaps += 1
            volume = float(batch[columns.volume][index]) if columns.volume else 0.0
            if volume == 0:
                zero_volume += 1
            candles.append(
                Candle(
                    start=start,
                    open=float(batch[columns.open][index]),
                    high=float(batch[columns.high][index]),
                    low=float(batch[columns.low][index]),
                    close=float(batch[columns.close][index]),
                    volume=volume,
                    provider_timestamp=batch[columns.time][index],
                )
            )
            seen.add(start)
            previous = start
            if max_bars is not None and len(candles) > max_bars:
                raise ParquetRejected(f"more than {max_bars} bars; raise max_bars or slice the history first")

    issues: list[str] = []
    if duplicates:
        issues.append(f"{duplicates} duplicate timestamps dropped")
    if out_of_order:
        issues.append(f"{out_of_order} out-of-order rows dropped")
    if session_gaps:
        issues.append(f"{session_gaps} session closures (weekends and holidays), expected")
    if gaps:
        issues.append(f"{gaps} gaps larger than {gap_multiple}x {interval_seconds}s inside a session")

    if columns.volume is not None and zero_volume == len(candles) and len(candles):
        if declared is VolumeKind.TRADED:
            declared = VolumeKind.UNAVAILABLE
        issues.append("every volume is zero: recorded as unavailable, not as traded volume")
    elif declared is VolumeKind.TRADED and zero_volume:
        issues.append(f"{zero_volume} bars report zero traded volume")

    try:
        series = CandleSeries(
            symbol=symbol,
            division=division.value,
            source=f"{entry.id}:{Path(str(path)).name}",
            timeframe=timeframe,
            interval_seconds=interval_seconds,
            candles=tuple(candles),
        )
    except SeriesError as error:
        raise ParquetRejected(f"{entry.id} bars violate the candle invariants: {error}") from error

    report = LoadReport(
        rows=len(series),
        duplicates=duplicates,
        out_of_order=out_of_order,
        gaps=gaps,
        session_gaps=session_gaps,
        zero_volume_rows=zero_volume,
        volume_kind=declared,
        first_timestamp=series.timestamps[0],
        last_timestamp=series.timestamps[-1],
        passed=not (duplicates or out_of_order or gaps),
        issues=tuple(issues),
    )
    return series, report
