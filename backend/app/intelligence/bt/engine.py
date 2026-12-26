"""Turn a candle series into a BT brief, or refuse.

The brief is built from three existing measurements:

* ``app.markets.chart_reading.read_chart`` - the current environment on this timeframe,
  which already reports its own agreements, conflicts, reason and invalidation point.
* ``app.markets.behaviour.build_profile`` - the instrument's own personality over the same
  closes, so the two can be cross-checked.
* The series itself - bar count, coverage window and last close.

Refusals come before any number is produced: data that is stale for its timeframe, data
that claims to come from the future, a series too short to read, a series with no named
source, and a series labelled synthetic. A terminal that quietly analyses a test fixture
is worse than one that says it cannot.

What the brief deliberately does not do: it does not rank instruments, place orders, or
state expected returns. Those need data this module has not been given, and inventing
them is the failure mode this whole package exists to prevent.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.intelligence.bt.contracts import (
    BTRefusal,
    BTReport,
    Conflict,
    Evidence,
    EvidenceKind,
    Finding,
    RefusalCode,
)
from app.markets.behaviour import build_profile
from app.markets.chart_reading import ChartReadError, read_chart
from app.research.series import CandleSeries, SeriesError

#: How long a bar of each timeframe stays usable. A 1m brief built on an hour-old series
#: describes a market that has moved on, so the age is checked against the timeframe
#: rather than against a single global window.
MAX_AGE: dict[str, timedelta] = {
    "1m": timedelta(minutes=5),
    "3m": timedelta(minutes=15),
    "5m": timedelta(minutes=25),
    "15m": timedelta(minutes=75),
    "30m": timedelta(hours=2),
    "1h": timedelta(hours=4),
    "4h": timedelta(hours=16),
    "1d": timedelta(days=3),
}

#: Below this there is not enough history for the environment read to mean anything.
#: Set above ``research.series.MIN_BARS`` on purpose: a series that can be constructed is
#: not automatically long enough for a brief to mean something.
MIN_BARS = 40

SYNTHETIC_MARKERS = ("synthetic", "test-fixture", "mock", "fake")


@dataclass(frozen=True)
class Snapshot:
    """One instrument, one timeframe, and the moment the candles arrived."""

    series: CandleSeries
    retrieved_at: datetime
    provider: str
    max_age: timedelta | None = None

    def __post_init__(self) -> None:
        if self.retrieved_at.tzinfo is None:
            raise ValueError("retrieved_at must carry a timezone")
        if not self.provider.strip():
            raise ValueError("a snapshot names the provider it came from")


def _max_age_for(snapshot: Snapshot) -> timedelta:
    if snapshot.max_age is not None:
        return snapshot.max_age
    known = MAX_AGE.get(snapshot.series.timeframe)
    if known is not None:
        return known
    return timedelta(seconds=max(60.0, snapshot.series.interval_seconds * 3))


def _check_provenance(snapshot: Snapshot, now: datetime) -> None:
    series = snapshot.series
    source = f"{snapshot.provider}:{series.source}".lower()
    if not series.source.strip():
        raise BTRefusal(RefusalCode.NO_PROVENANCE, "the series does not say where it came from")
    if any(marker in source for marker in SYNTHETIC_MARKERS):
        raise BTRefusal(
            RefusalCode.SYNTHETIC_SERIES,
            f"source {series.source!r} is marked synthetic; BT will not brief on a fixture",
        )
    if snapshot.retrieved_at > now:
        raise BTRefusal(RefusalCode.FUTURE_DATA, "the series claims to be from the future")
    age = now - snapshot.retrieved_at
    limit = _max_age_for(snapshot)
    if age > limit:
        raise BTRefusal(
            RefusalCode.STALE_DATA,
            f"{series.timeframe} data is {age.total_seconds():.0f}s old, limit {limit.total_seconds():.0f}s",
        )
    if len(series) < MIN_BARS:
        raise BTRefusal(
            RefusalCode.INSUFFICIENT_HISTORY,
            f"{len(series)} bars is fewer than the {MIN_BARS} a read needs",
        )


def brief(snapshot: Snapshot, *, now: datetime | None = None) -> BTReport:
    """Produce an evidence-backed brief, or raise ``BTRefusal``."""
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    _check_provenance(snapshot, moment)
    series = snapshot.series
    evidence = Evidence(
        kind=EvidenceKind.OHLC_SERIES,
        source=f"{snapshot.provider}:{series.source}",
        retrieved_at=snapshot.retrieved_at.astimezone(UTC),
        bars=len(series),
        timeframe=series.timeframe,
        detail=f"{series.symbol} {series.timeframe}, {len(series)} bars, interval {series.interval_seconds:.0f}s",
    )

    try:
        read = read_chart(series)
        profile = build_profile(series.as_price_series())
    except (ChartReadError, SeriesError) as exc:
        raise BTRefusal(RefusalCode.INSUFFICIENT_HISTORY, str(exc)) from exc

    metrics = read.metrics
    findings: list[Finding] = [
        Finding(
            key="environment",
            label="Chart environment",
            value=read.environment,
            unit="label",
            evidence=Evidence(
                kind=EvidenceKind.CHART_READ,
                source=evidence.source,
                retrieved_at=evidence.retrieved_at,
                bars=metrics.bars,
                timeframe=series.timeframe,
                detail=", ".join(read.agreeing) or "no metric agreed",
            ),
            confidence=read.confidence,
            invalidated_by=read.invalidation,
        ),
        Finding(
            key="last_close",
            label="Last close",
            value=round(series.candles[-1].close, 8),
            unit="price",
            evidence=evidence,
            confidence=1.0,
            invalidated_by="a new bar closes",
        ),
        Finding(
            key="efficiency_ratio",
            label="Directional efficiency",
            value=round(metrics.efficiency_ratio, 4),
            unit="ratio",
            evidence=evidence,
            confidence=read.confidence,
            invalidated_by="efficiency falls below 0.20",
        ),
        Finding(
            key="atr_pct",
            label="Average true range",
            value=round(metrics.atr_pct, 6),
            unit="fraction_of_price",
            evidence=evidence,
            confidence=read.confidence,
            invalidated_by="range expansion above twice the recent ATR",
        ),
        Finding(
            key="volatility_percentile",
            label="Volatility percentile",
            value=round(metrics.volatility_percentile, 4),
            unit="percentile_of_recent_window",
            evidence=evidence,
            confidence=read.confidence,
            invalidated_by="a volatility shock outside the sampled window",
        ),
        Finding(
            key="regime",
            label="Market behaviour regime",
            value=profile.regime,
            unit="label",
            evidence=Evidence(
                kind=EvidenceKind.BEHAVIOUR_PROFILE,
                source=evidence.source,
                retrieved_at=evidence.retrieved_at,
                bars=max(profile.sample_size, 1),
                timeframe=series.timeframe,
                detail="market behaviour profile over the same closes",
            ),
            confidence=read.compatibility.get(profile.regime, read.confidence),
            invalidated_by="the profile's regime changes on a longer window",
        ),
    ]

    for key, label, value, unit, invalidated_by in (
        (
            "support",
            "Nearest support",
            None if metrics.support is None else round(metrics.support, 8),
            "price",
            "price closes below the last swing low",
        ),
        (
            "resistance",
            "Nearest resistance",
            None if metrics.resistance is None else round(metrics.resistance, 8),
            "price",
            "price closes above the last swing high",
        ),
    ):
        if value is None:
            continue
        findings.append(
            Finding(
                key=key,
                label=label,
                value=value,
                unit=unit,
                evidence=evidence,
                confidence=read.confidence,
                invalidated_by=invalidated_by,
            )
        )

    conflicts = tuple(
        Conflict(
            left="chart_read",
            right=name,
            detail="the chart read and this metric disagree; the label is not forced",
        )
        for name in read.conflicting
    )
    if read.environment == "indeterminate" and not conflicts:
        conflicts = (
            Conflict(
                left="metrics",
                right="environment",
                detail="the metrics agree on nothing, so no environment is named",
            ),
        )

    limitations = [
        "volume-derived metrics are absent when the feed carries no volume; nothing is substituted",
        "no order-book, funding, open-interest or news input was supplied to this brief",
        "the brief describes the past window; it states no expected return and places no order",
    ]
    if read.mbpi_regime and read.mbpi_regime != profile.regime:
        limitations.append(
            f"two regime measures disagree ({read.mbpi_regime} vs {profile.regime}); confidence is capped"
        )

    confidence = read.confidence
    if conflicts:
        confidence = max(0.0, confidence - 0.15 * len(conflicts))

    return BTReport(
        subject="chart-read on supplied candles",
        instrument=series.symbol,
        division=series.division,
        timeframe=series.timeframe,
        generated_at=moment,
        data_as_of=snapshot.retrieved_at.astimezone(UTC),
        findings=tuple(findings),
        conflicts=conflicts,
        confidence=confidence,
        limitations=tuple(limitations),
        sources=(f"{snapshot.provider}:{series.source}",),
        extras={
            "playbook": {"suits": list(read.suits), "avoids": list(read.avoids)},
            "environment_reason": read.reason,
            "agreeing": list(read.agreeing),
        },
    )


def policy() -> dict[str, object]:
    """The freshness rule the engine enforces, stated where a caller can read it."""
    return {
        "min_bars": MIN_BARS,
        "max_age_seconds": {name: span.total_seconds() for name, span in MAX_AGE.items()},
        "synthetic_sources_refused": list(SYNTHETIC_MARKERS),
        "refusals": [code.value for code in RefusalCode],
    }
