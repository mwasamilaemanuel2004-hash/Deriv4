"""Versioned research datasets with lineage.

A dataset is a named series (division + symbol + timeframe) and every fetch is a
new immutable version. Versions are deduplicated by content hash, so re-ingesting
the same bars returns the existing version instead of growing the table. Every
version records the adapter, the request, the quality report and its parent, so
an experiment can be traced back to the exact observations it used.

Only research-sized windows are stored here (a few thousand bars). Tick history
belongs in a time-series store; that remains open technical debt.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from statistics import median
from typing import cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.enums import DatasetStatus
from app.models import Dataset, DatasetVersion
from app.research.series import Candle, CandleSeries, PriceSeries

MAX_STORED_BARS = 5000


class DatasetRejected(ValueError):
    """The observations are unusable; nothing is stored."""


@dataclass(frozen=True)
class QualityReport:
    bars: int
    duplicates: int
    out_of_order: int
    gaps: int
    non_positive: int
    max_gap_seconds: float | None
    first_timestamp: float | None
    last_timestamp: float | None
    passed: bool
    issues: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "bars": self.bars,
            "duplicates": self.duplicates,
            "out_of_order": self.out_of_order,
            "gaps": self.gaps,
            "non_positive": self.non_positive,
            "max_gap_seconds": self.max_gap_seconds,
            "first_timestamp": self.first_timestamp,
            "last_timestamp": self.last_timestamp,
            "passed": self.passed,
            "issues": list(self.issues),
        }


def validate_series(
    series: PriceSeries,
    *,
    expected_interval_seconds: float | None = None,
    max_gap_multiple: float = 5.0,
) -> QualityReport:
    """Measure the series against what the adapter claimed to deliver."""

    if len(series) > MAX_STORED_BARS:
        raise DatasetRejected(
            f"{len(series)} bars exceed the {MAX_STORED_BARS}-bar research store; large histories need a time-series store"
        )
    issues: list[str] = []
    duplicates = 0
    out_of_order = 0
    gaps = 0
    max_gap: float | None = None
    non_positive = sum(1 for price in series.prices if price <= 0)

    if series.timestamps:
        seen: set[float] = set()
        for index, stamp in enumerate(series.timestamps):
            if stamp in seen:
                duplicates += 1
            seen.add(stamp)
            if index and stamp <= series.timestamps[index - 1]:
                out_of_order += 1
        deltas = [b - a for a, b in zip(series.timestamps, series.timestamps[1:], strict=False)]
        positive = [delta for delta in deltas if delta > 0]
        if positive:
            max_gap = max(positive)
            interval = expected_interval_seconds or median(positive)
            threshold = interval * max_gap_multiple
            gaps = sum(1 for delta in positive if delta > threshold)
    else:
        issues.append("no timestamps: session behaviour cannot be derived from this version")

    if duplicates:
        issues.append(f"{duplicates} duplicate timestamps")
    if out_of_order:
        issues.append(f"{out_of_order} out-of-order timestamps")
    if gaps:
        issues.append(f"{gaps} gaps larger than {max_gap_multiple}x the expected interval")
    if non_positive:
        issues.append(f"{non_positive} non-positive prices")

    passed = not (duplicates or out_of_order or non_positive or gaps)
    return QualityReport(
        bars=len(series),
        duplicates=duplicates,
        out_of_order=out_of_order,
        gaps=gaps,
        non_positive=non_positive,
        max_gap_seconds=max_gap,
        first_timestamp=series.timestamps[0] if series.timestamps else None,
        last_timestamp=series.timestamps[-1] if series.timestamps else None,
        passed=passed,
        issues=tuple(issues),
    )


def content_hash(series: PriceSeries, candles: CandleSeries | None = None) -> str:
    """Hash everything a version claims to hold, OHLCV included.

    Hashing only closes would let two datasets with the same closes but different
    highs and lows share a version, which would silently overwrite provenance.
    """

    digest = hashlib.sha256()
    digest.update(f"{series.division}|{series.symbol}|{series.source}".encode())
    if candles is not None:
        digest.update(f"|{candles.timeframe}|{candles.interval_seconds:g}".encode())
        for candle in candles.candles:
            digest.update(
                f"|{candle.start:.6f},{candle.open:.10g},{candle.high:.10g},"
                f"{candle.low:.10g},{candle.close:.10g},{candle.volume:.10g}".encode()
            )
        return digest.hexdigest()
    for price in series.prices:
        digest.update(f"{price:.10g}".encode())
    for stamp in series.timestamps:
        digest.update(f"{stamp:.6f}".encode())
    return digest.hexdigest()


def normalise(series: PriceSeries) -> PriceSeries:
    """Drop duplicate and non-positive observations, then order by timestamp."""

    if not series.timestamps:
        return series
    by_stamp: dict[float, float] = {}
    for stamp, price in zip(series.timestamps, series.prices, strict=True):
        if price > 0:
            by_stamp[stamp] = price
    stamps = sorted(by_stamp)
    if len(stamps) < len(series.prices) or stamps != list(series.timestamps):
        return PriceSeries(
            symbol=series.symbol,
            division=series.division,
            source=series.source,
            prices=tuple(by_stamp[stamp] for stamp in stamps),
            timestamps=tuple(stamps),
        )
    return series


def _dataset(session: Session, series: PriceSeries, timeframe: str, description: str) -> Dataset:
    row = session.scalar(
        select(Dataset).where(
            Dataset.division == series.division,
            Dataset.symbol == series.symbol,
            Dataset.timeframe == timeframe,
        )
    )
    if row is None:
        row = Dataset(
            division=series.division,
            symbol=series.symbol,
            timeframe=timeframe,
            provider=series.source.split(".")[0],
            description=description,
        )
        session.add(row)
        session.flush()
    return row


def _check_candles_match(series: PriceSeries, candles: CandleSeries) -> None:
    """Refuse a payload whose closes disagree with the series being stored."""

    if candles.symbol != series.symbol or candles.division != series.division:
        raise DatasetRejected(
            f"candles describe {candles.division}/{candles.symbol}, series describes "
            f"{series.division}/{series.symbol}"
        )
    if len(candles) != len(series):
        raise DatasetRejected(f"{len(candles)} candles cannot describe {len(series)} closes")
    for index, (candle, price) in enumerate(zip(candles.candles, series.prices, strict=True)):
        if abs(candle.close - price) > 1e-9:
            raise DatasetRejected(f"candle {index} closes at {candle.close}, series has {price}")


def _jsonable(value: object) -> object:
    """A provider timestamp may be a datetime; the payload column is JSON.

    The value is kept for audit rather than dropped, so it is rendered as ISO-8601
    instead of being lost to a serialisation error.
    """

    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _payload(series: PriceSeries, candles: CandleSeries | None) -> dict[str, object]:
    payload: dict[str, object] = {
        "symbol": series.symbol,
        "division": series.division,
        "source": series.source,
        "prices": list(series.prices),
        "timestamps": list(series.timestamps),
    }
    if candles is not None:
        payload.update(
            {
                "timeframe": candles.timeframe,
                "interval_seconds": candles.interval_seconds,
                "candles": [candle.as_row() for candle in candles.candles],
                "provider_timestamps": [_jsonable(candle.provider_timestamp) for candle in candles.candles],
            }
        )
    return payload


def ingest(
    session: Session,
    series: PriceSeries,
    *,
    timeframe: str = "ticks",
    description: str = "",
    request: dict[str, object] | None = None,
    parent_version_id: int | None = None,
    expected_interval_seconds: float | None = None,
    candles: CandleSeries | None = None,
    now: datetime | None = None,
) -> tuple[DatasetVersion, bool]:
    """Store a new immutable version. Returns ``(row, created)``.

    Re-ingesting identical content returns the existing version and writes
    nothing, which is what makes backfill jobs safe to retry. When ``candles`` is
    supplied the full OHLCV is stored next to the closes and hashed with them.
    """

    moment = now or datetime.now(UTC)
    cleaned = normalise(series)
    if candles is not None:
        _check_candles_match(cleaned, candles)
        if timeframe == "ticks":
            timeframe = candles.timeframe
        expected_interval_seconds = expected_interval_seconds or candles.interval_seconds
    report = validate_series(cleaned, expected_interval_seconds=expected_interval_seconds)
    if not report.passed and (report.duplicates or report.out_of_order or report.non_positive):
        raise DatasetRejected("; ".join(report.issues))
    if len(cleaned) < 2:
        raise DatasetRejected("a dataset version needs at least two observations")

    dataset = _dataset(session, cleaned, timeframe, description)
    digest = content_hash(cleaned, candles)
    existing = session.scalar(
        select(DatasetVersion).where(
            DatasetVersion.dataset_id == dataset.id, DatasetVersion.content_hash == digest
        )
    )
    if existing is not None:
        return existing, False

    latest = session.scalar(
        select(func.max(DatasetVersion.version)).where(DatasetVersion.dataset_id == dataset.id)
    )
    version = int(latest or 0) + 1
    status = DatasetStatus.VERIFIED if report.passed else DatasetStatus.PARTIAL
    row = DatasetVersion(
        dataset_id=dataset.id,
        version=version,
        content_hash=digest,
        bar_count=len(cleaned),
        first_timestamp=report.first_timestamp,
        last_timestamp=report.last_timestamp,
        retrieved_at=moment,
        status=status.value,
        quality=report.as_dict(),
        lineage={
            "source": cleaned.source,
            "request": dict(request or {}),
            "parent_version_id": parent_version_id,
            "normalised_from": len(series),
            "ingested_at": moment.isoformat(),
        },
        payload=_payload(cleaned, candles),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row, True


def latest_version(
    session: Session, division: str, symbol: str, timeframe: str = "ticks"
) -> DatasetVersion | None:
    dataset = session.scalar(
        select(Dataset).where(
            Dataset.division == division, Dataset.symbol == symbol, Dataset.timeframe == timeframe
        )
    )
    if dataset is None:
        return None
    return session.scalar(
        select(DatasetVersion)
        .where(DatasetVersion.dataset_id == dataset.id)
        .order_by(DatasetVersion.version.desc())
        .limit(1)
    )


def version_series(row: DatasetVersion) -> PriceSeries:
    payload = row.payload or {}
    prices = cast(list[float], payload.get("prices") or [])
    timestamps = cast(list[float], payload.get("timestamps") or [])
    return PriceSeries(
        symbol=str(payload.get("symbol", "")),
        division=str(payload.get("division", "")),
        source=str(payload.get("source", "")),
        prices=tuple(float(price) for price in prices),
        timestamps=tuple(float(stamp) for stamp in timestamps),
    )


def version_candles(row: DatasetVersion) -> CandleSeries | None:
    """Rebuild the OHLCV series of a version, or ``None`` for a close-only one."""

    payload = row.payload or {}
    rows = cast(list[list[float]], payload.get("candles") or [])
    if not rows:
        return None
    provider = cast(list[object], payload.get("provider_timestamps") or [])
    interval = float(cast(float | int | str, payload.get("interval_seconds") or 0) or 0)
    return CandleSeries(
        symbol=str(payload.get("symbol", "")),
        division=str(payload.get("division", "")),
        source=str(payload.get("source", "")),
        timeframe=str(payload.get("timeframe", "ticks")),
        interval_seconds=interval or 1.0,
        candles=tuple(
            Candle(
                start=float(values[0]),
                open=float(values[1]),
                high=float(values[2]),
                low=float(values[3]),
                close=float(values[4]),
                volume=float(values[5]),
                provider_timestamp=provider[index] if index < len(provider) else None,
            )
            for index, values in enumerate(rows)
        ),
    )


def dataset_rows(session: Session) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    datasets = session.scalars(select(Dataset).order_by(Dataset.division, Dataset.symbol)).all()
    for dataset in datasets:
        latest = session.scalar(
            select(DatasetVersion)
            .where(DatasetVersion.dataset_id == dataset.id)
            .order_by(DatasetVersion.version.desc())
            .limit(1)
        )
        versions = session.scalar(
            select(func.count()).select_from(DatasetVersion).where(DatasetVersion.dataset_id == dataset.id)
        )
        rows.append(
            {
                "division": dataset.division,
                "symbol": dataset.symbol,
                "timeframe": dataset.timeframe,
                "provider": dataset.provider,
                "versions": int(versions or 0),
                "latest_version": latest.version if latest else None,
                "latest_status": latest.status if latest else None,
                "bars": latest.bar_count if latest else 0,
                "last_retrieved_at": latest.retrieved_at.isoformat() if latest else None,
                "content_hash": latest.content_hash if latest else None,
            }
        )
    return rows


def stale_datasets(session: Session, now: datetime, max_age_seconds: float) -> list[dict[str, object]]:
    stale: list[dict[str, object]] = []
    for row in dataset_rows(session):
        retrieved = row["last_retrieved_at"]
        if retrieved is None:
            stale.append({**row, "age_seconds": None})
            continue
        stamp = datetime.fromisoformat(str(retrieved))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        age = (now - stamp).total_seconds()
        if age > max_age_seconds:
            stale.append({**row, "age_seconds": round(age, 1)})
    return stale


def freshness_for(session: Session, division: str, symbol: str, now: datetime) -> float | None:
    row = latest_version(session, division, symbol)
    if row is None:
        return None
    retrieved = row.retrieved_at if row.retrieved_at.tzinfo else row.retrieved_at.replace(tzinfo=UTC)
    return max(0.0, (now - retrieved).total_seconds())


def staleness_deadline(cadence_minutes: int) -> timedelta:
    return timedelta(minutes=max(1, cadence_minutes) * 2)


@dataclass(frozen=True)
class FreshnessGate:
    usable: bool
    reason: str
    age_seconds: float | None = None


def freshness_gate(freshness_seconds: float | None, *, cadence_minutes: int) -> FreshnessGate:
    """Decide whether a dataset is recent enough to trade or research on.

    The budget is twice the collection cadence, so one missed cycle is tolerated
    and two are not. A missing measurement is never read as fresh.
    """

    if freshness_seconds is None:
        return FreshnessGate(usable=False, reason="no dataset version exists for this instrument")
    budget = staleness_deadline(cadence_minutes).total_seconds()
    if freshness_seconds >= budget:
        return FreshnessGate(
            usable=False,
            reason=f"data is {freshness_seconds:.0f}s old and has exhausted the {budget:.0f}s budget (2x cadence)",
            age_seconds=freshness_seconds,
        )
    return FreshnessGate(
        usable=True,
        reason=f"data is {freshness_seconds:.0f}s old, within the {budget:.0f}s budget",
        age_seconds=freshness_seconds,
    )


def detect_price_jumps(series: PriceSeries, *, threshold: float = 0.25) -> list[dict[str, object]]:
    """Flag bar-to-bar moves beyond ``threshold``. A jump is reported, not deleted."""

    if not 0.0 < threshold < 1.0:
        raise ValueError("threshold must be a fraction between 0 and 1")
    jumps: list[dict[str, object]] = []
    for index in range(1, len(series.prices)):
        change = series.prices[index] / series.prices[index - 1] - 1.0
        if abs(change) >= threshold:
            jumps.append(
                {
                    "index": index,
                    "change_pct": round(change * 100.0, 4),
                    "timestamp": series.timestamps[index] if series.timestamps else None,
                }
            )
    return jumps
