"""Bar validation: find the defects instead of averaging over them.

The rules are chosen because each one has silently ruined a backtest somewhere:

* duplicate timestamps -> a bar counted twice, inflating volume and performance
* gaps -> an indicator computed across a hole, or a return that never happened
* out-of-order rows -> look-ahead when a window assumes increasing time
* misaligned close times -> a bar that claims to be complete before its data exists
* abnormal volume -> a data error or a real event; flagged, never corrected
* future knowledge -> the row's close time later than the decision time it is used for

Every finding is an ``Issue`` with a code, and the report is a value: nothing is mutated.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np

from app.marketdata.contracts import (
    TIMEFRAME_SECONDS,
    Bar,
    Issue,
    Provenance,
    QualityReport,
    SourceKind,
)

#: Robust z-score above which volume is called abnormal. Median/MAD, not mean/std, so one
#: genuine spike cannot raise its own threshold.
ABNORMAL_VOLUME_Z = 8.0
#: Fraction of a bar's price at which the high/low band is called impossible.
MAX_IMPOSSIBLE_MOVE = 0.90


def _volume_z(values: np.ndarray) -> float:
    median = float(np.median(values))
    deviations = np.abs(values - median)
    mad = float(np.median(deviations))
    if mad == 0.0:
        # With more than half the bars at the same volume the robust scale is zero and no
        # z-score exists. A print ten times the typical volume is then the only signal
        # available, so it is flagged outright instead of being called normal.
        typical = float(np.median(values))
        if typical <= 0.0:
            return 0.0
        return float("inf") if float(np.max(deviations)) > 10.0 * typical else 0.0
    return float(np.max(deviations) / (1.4826 * mad))


def validate_bars(
    bars: list[Bar],
    *,
    expected_rows: int | None = None,
    volume_z_limit: float = ABNORMAL_VOLUME_Z,
) -> QualityReport:
    """Check a series for the defects that make research dishonest."""
    if not bars:
        return QualityReport(
            symbol="",
            timeframe="",
            rows=0,
            first_open=None,
            last_close=None,
            issues=(Issue("EMPTY", "no bars supplied"),),
        )

    symbol = bars[0].symbol
    timeframe = bars[0].timeframe
    issues: list[Issue] = []

    mixed = {(bar.symbol, bar.timeframe) for bar in bars}
    if len(mixed) > 1:
        issues.append(Issue("MIXED_SERIES", f"input contains {len(mixed)} symbol/timeframe pairs"))

    unordered = sum(
        1 for previous, current in zip(bars, bars[1:], strict=False) if current.open_time < previous.open_time
    )
    if unordered:
        issues.append(Issue("OUT_OF_ORDER", f"{unordered} rows move backwards in time"))

    seen: set[datetime] = set()
    duplicates = 0
    for bar in bars:
        if bar.open_time in seen:
            duplicates += 1
        seen.add(bar.open_time)
    if duplicates:
        issues.append(Issue("DUPLICATE", f"{duplicates} duplicate open times"))

    step = timedelta(seconds=TIMEFRAME_SECONDS[timeframe])
    gaps = 0
    for previous, current in zip(bars, bars[1:], strict=False):
        difference = current.open_time - previous.open_time
        if difference > step:
            gaps += int(difference / step) - 1
    if gaps:
        issues.append(Issue("GAP", f"{gaps} missing bars inside the span"))

    for bar in bars:
        if bar.high > bar.low * (1.0 + MAX_IMPOSSIBLE_MOVE):
            issues.append(Issue("IMPOSSIBLE_RANGE", f"range at {bar.open_time.isoformat()} exceeds 90%"))
            break

    volumes = np.asarray([bar.volume for bar in bars], dtype=float)
    z_score = _volume_z(volumes) if volumes.size > 2 else 0.0
    if z_score > volume_z_limit:
        issues.append(Issue("ABNORMAL_VOLUME", f"robust volume z-score {z_score:.1f}"))

    if expected_rows is not None and len(bars) != expected_rows:
        issues.append(Issue("PARTIAL_DATASET", f"{len(bars)} rows, expected {expected_rows}"))

    first_open = min(bar.open_time for bar in bars)
    last_close = max(bar.close_time for bar in bars)
    span_minutes = (last_close - first_open).total_seconds() / 60.0
    return QualityReport(
        symbol=symbol,
        timeframe=timeframe,
        rows=len(bars),
        first_open=first_open,
        last_close=last_close,
        issues=tuple(issues),
        metrics={
            "span_minutes": span_minutes,
            "volume_z_max": z_score,
            "duplicates": float(duplicates),
            "gaps": float(gaps),
        },
    )


def look_ahead_violations(bars: list[Bar], decision_time: datetime) -> list[Bar]:
    """Bars that were not yet complete at ``decision_time``. In a backtest these are leaks."""
    return [bar for bar in bars if bar.close_time > decision_time]


def stale_bars(bars: list[Bar], *, now: datetime, max_age_bars: float = 2.0) -> bool:
    """True when the newest bar is older than ``max_age_bars`` timeframes."""
    if not bars:
        return True
    newest = max(bar.close_time for bar in bars)
    budget = TIMEFRAME_SECONDS[bars[0].timeframe] * max_age_bars
    return (now - newest).total_seconds() > budget


def assert_single_provider(bars: list[Bar]) -> Provenance | None:
    """Return the shared provenance, or ``None`` when the series mixes providers.

    A series assembled from two providers is not automatically wrong, but it is not one
    dataset either: spreads, timestamps and gaps differ, so the caller has to decide.
    """
    providers = {bar.provenance.provider for bar in bars}
    if len(providers) != 1:
        return None
    return bars[0].provenance


def usable_for_evaluation(bars: list[Bar]) -> tuple[bool, tuple[str, ...]]:
    """Whether a series may enter a strategy evaluation. Fixtures may not."""
    reasons: list[str] = []
    report = validate_bars(bars)
    if not report.passed:
        reasons.extend(report.codes())
    if any(bar.provenance.source_kind is SourceKind.FIXTURE for bar in bars):
        reasons.append("FIXTURE_SOURCE")
    if assert_single_provider(bars) is None:
        reasons.append("MIXED_PROVIDERS")
    return (not reasons, tuple(reasons))
