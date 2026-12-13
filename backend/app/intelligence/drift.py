"""Champion drift monitoring.

Drift compares what the champion did on new data with what it did when it was
validated. A champion that stops behaving like its validated self is not
"still working" — it is an incident waiting to be recorded.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from app.enums import DriftVerdict, IncidentSeverity
from app.governance.incidents import raise_incident
from app.models import DriftObservation
from app.research.backtest import run_backtest
from app.research.series import PriceSeries
from app.research.strategies import StrategySpec

DEFAULT_THRESHOLD = 0.5
MIN_WINDOW_BARS = 60


@dataclass(frozen=True)
class DriftResult:
    verdict: str
    baseline: float | None
    observed: float | None
    delta: float | None
    threshold: float
    window: int
    detail: dict[str, object]

    def as_dict(self) -> dict[str, object]:
        return {
            "verdict": self.verdict,
            "baseline": self.baseline,
            "observed": self.observed,
            "delta": self.delta,
            "threshold": self.threshold,
            "window": self.window,
            "detail": self.detail,
        }


def measure_window(series: PriceSeries, spec: StrategySpec, window: int = 100) -> float | None:
    if window < MIN_WINDOW_BARS or len(series) < window:
        return None
    recent = series.slice(len(series) - window)
    result = run_backtest(recent, spec)
    return round(result.net_profit / result.starting_equity, 6)


def evaluate_drift(
    series: PriceSeries,
    spec: StrategySpec,
    *,
    baseline: float | None,
    threshold: float = DEFAULT_THRESHOLD,
    window: int = 100,
) -> DriftResult:
    observed = measure_window(series, spec, window)
    if baseline is None or observed is None:
        return DriftResult(
            verdict=DriftVerdict.INSUFFICIENT.value,
            baseline=baseline,
            observed=observed,
            delta=None,
            threshold=threshold,
            window=window,
            detail={"reason": "baseline or recent window is missing"},
        )
    delta = round(observed - baseline, 6)
    if baseline <= 0:
        return DriftResult(
            verdict=DriftVerdict.INSUFFICIENT.value,
            baseline=baseline,
            observed=observed,
            delta=delta,
            threshold=threshold,
            window=window,
            detail={"reason": "a non-positive baseline cannot be measured for degradation"},
        )
    floor = baseline * (1.0 - threshold)
    if observed < 0 < baseline or observed < floor:
        verdict = DriftVerdict.DEGRADING.value
    elif observed > baseline * (1.0 + threshold):
        verdict = DriftVerdict.IMPROVING.value
    else:
        verdict = DriftVerdict.STABLE.value
    return DriftResult(
        verdict=verdict,
        baseline=baseline,
        observed=observed,
        delta=delta,
        threshold=threshold,
        window=window,
        detail={
            "floor": round(floor, 6),
            "rule": "degrading when the recent return falls below baseline*(1-threshold) or turns negative",
        },
    )


def observe_drift(
    session: Session,
    *,
    division: str,
    symbol: str,
    strategy_key: str,
    result: DriftResult,
    now: datetime | None = None,
) -> DriftObservation:
    moment = now or datetime.now(UTC)
    row = DriftObservation(
        division=division,
        symbol=symbol,
        strategy_key=strategy_key,
        metric="return",
        baseline=result.baseline,
        observed=result.observed,
        delta=result.delta,
        threshold=result.threshold,
        verdict=result.verdict,
        detail={**result.detail, "window_bars": result.window, "metric": "return"},
        created_at=moment,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    if result.verdict == DriftVerdict.DEGRADING.value:
        raise_incident(
            session,
            key=f"drift:{division}:{symbol}:{strategy_key}",
            source="intelligence.drift",
            severity=IncidentSeverity.WARNING,
            title=f"Champion {strategy_key} is degrading on {division}/{symbol}",
            detail={
                "observation_id": row.id,
                "metric": "return",
                "strategy_key": strategy_key,
                "baseline": result.baseline,
                "observed": result.observed,
                "delta": result.delta,
                "threshold": result.threshold,
                "window_bars": result.window,
                "observed_at": moment.isoformat(),
                "action_required": (
                    "human review: demotion needs a governance decision, not an automatic one"
                ),
            },
            now=moment,
        )
    return row
