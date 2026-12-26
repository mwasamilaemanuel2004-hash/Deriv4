"""One study over real, licensed market data: skills track, data track, capital curve.

Three questions, asked of the same bars so the answers are comparable:

1. **Skills track.** Does a declared rule survive walk-forward validation on this data?
   Each strategy goes through the existing ``evaluate`` gates; the study only reports
   what those gates said.
2. **Data track.** Can a model fitted on features from these bars beat the base rate on
   held-out bars? Chronological split with an embargo, fitted on train only.
3. **Capital curve.** At what account size does the same rule become executable, and what
   does the cost model actually say about size?

The third one is where it is easy to lie. This cost model is proportional: a 10 bps
round trip is 10 bps whether the account is 100 or 1,000,000. So percentage returns are
identical across capital by construction, and the only size-dependent fact the model can
speak to is whether the smallest ticket clears the venue minimum. Market impact at large
size is **not** modelled, because it needs traded volume and participation limits that
these bars do not carry (the FX archive's volume column is a tick count, which the
registry already warns is not liquidity). The report says that instead of inventing an
impact curve.

Every number in a report is computed here from the bars. Nothing is filled in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from math import log
from pathlib import Path

from app.data.archive import ArchiveFile, ArchiveUnavailable, fetch
from app.data.parquet_source import ColumnMap, LoadReport, VolumeKind, load_candles
from app.data.sources import Usage
from app.enums import MarketDivision
from app.learning.features import FeatureError, build_features
from app.learning.splits import SplitError, chronological_split
from app.learning.trainer import TrainingError, train
from app.learning.trainer import evaluate as evaluate_model
from app.research.backtest import CostModel, ProofReport, ValidationPolicy, evaluate, run_backtest
from app.research.series import PriceSeries, SeriesError
from app.research.strategies import StrategySpec

TRACK_SKILLS = "skills"
TRACK_DATA = "data"


class StudyError(ValueError):
    """The study cannot be run as requested."""


@dataclass(frozen=True)
class Provenance:
    """Where the bars came from, in enough detail for a reader to check them.

    ``kind`` is ``archive`` for a file fetched from a registered public archive and
    ``live`` for a provider adapter that returned the candles directly. A live series
    has no file hash, and the report says ``sha256: None`` rather than inventing one.
    """

    kind: str
    source_id: str
    provider: str
    licence: str
    licence_url: str
    url: str
    fetched_at: datetime
    sha256: str | None = None
    size_bytes: int | None = None
    cached: bool | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "source_id": self.source_id,
            "provider": self.provider,
            "licence": self.licence,
            "licence_url": self.licence_url,
            "url": self.url,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "cached": self.cached,
            "fetched_at": self.fetched_at.isoformat(),
        }


def provenance_of(archive: ArchiveFile) -> Provenance:
    return Provenance(
        kind="archive",
        source_id=archive.source_id,
        provider=archive.provider,
        licence=archive.licence,
        licence_url=archive.licence_url,
        url=archive.url,
        fetched_at=archive.downloaded_at,
        sha256=archive.sha256,
        size_bytes=archive.size_bytes,
        cached=archive.cached,
    )


@dataclass(frozen=True)
class StudyRequest:
    """What to study, and on which file.

    ``source_id`` and ``relative_path`` name a registered, licensed archive file. The
    licence check happens in ``app.data.archive.fetch`` and again in ``load_candles``,
    so a study cannot quietly use a source that is not permitted for research.
    """

    source_id: str
    relative_path: str
    symbol: str
    division: MarketDivision
    timeframe: str
    interval_seconds: float
    columns: ColumnMap
    strategies: tuple[StrategySpec, ...]
    volume_kind: VolumeKind | None = None
    costs: CostModel | None = None
    policy: ValidationPolicy | None = None
    capitals: tuple[float, ...] = (100.0, 1_000.0, 10_000.0, 100_000.0, 1_000_000.0)
    min_notional: float | None = None
    bars_per_year: float = 252.0
    max_bars: int | None = None
    label_horizon: int = 1
    cache_dir: Path | str | None = None
    holidays: frozenset[date] = frozenset()
    session_gap_seconds: float | None = None
    assume_timezone: str | None = None

    def __post_init__(self) -> None:
        if not self.strategies:
            raise StudyError("a study needs at least one strategy")
        if any(capital <= 0 for capital in self.capitals):
            raise StudyError("capitals must be positive")
        if self.min_notional is not None and self.min_notional < 0:
            raise StudyError("min_notional cannot be negative")


@dataclass(frozen=True)
class StrategyOutcome:
    spec: StrategySpec
    status: str
    out_of_sample: dict[str, float | int | None]
    in_sample: dict[str, float | int | None]
    walk_forward_windows: int
    walk_forward_profitable: int
    reasons: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "spec": {
                "key": self.spec.key,
                "family": self.spec.family,
                "params": dict(sorted(self.spec.params.items())),
                "fingerprint": self.spec.fingerprint(),
            },
            "status": self.status,
            "out_of_sample": self.out_of_sample,
            "in_sample": self.in_sample,
            "walk_forward_windows": self.walk_forward_windows,
            "walk_forward_profitable": self.walk_forward_profitable,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class DataTrackOutcome:
    status: str
    rows: int
    split: dict[str, object] = field(default_factory=dict)
    validation: dict[str, float] = field(default_factory=dict)
    test: dict[str, float] = field(default_factory=dict)
    beats_base_rate: bool | None = None
    informative: bool | None = None
    log_loss_margin: float | None = None
    reasons: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "rows": self.rows,
            "split": dict(self.split),
            "validation": dict(self.validation),
            "test": dict(self.test),
            "beats_base_rate": self.beats_base_rate,
            "informative": self.informative,
            "log_loss_margin": self.log_loss_margin,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class CapitalPoint:
    capital: float
    executable: bool | None
    reason: str
    net_return_pct: float
    max_drawdown_pct: float | None
    trades: int

    def as_dict(self) -> dict[str, object]:
        return {
            "capital": self.capital,
            "executable": self.executable,
            "reason": self.reason,
            "net_return_pct": self.net_return_pct,
            "max_drawdown_pct": self.max_drawdown_pct,
            "trades": self.trades,
        }


@dataclass(frozen=True)
class StudyReport:
    request: StudyRequest
    provenance: Provenance
    load: LoadReport | None
    bars: int
    first_bar: str | None
    last_bar: str | None
    strategies: tuple[StrategyOutcome, ...]
    data_track: DataTrackOutcome
    capital_curve: tuple[CapitalPoint, ...]
    capital_curve_spec: str
    min_notional: float | None
    failures: tuple[str, ...]
    generated_at: datetime

    @property
    def best_strategy(self) -> StrategyOutcome | None:
        accepted = [item for item in self.strategies if item.status == "validated"]
        if accepted:
            return accepted[0]
        tested = [item for item in self.strategies if item.status == "tested"]
        return tested[0] if tested else None

    def as_dict(self) -> dict[str, object]:
        best = self.best_strategy
        return {
            "source": self.provenance.as_dict(),
            "symbol": self.request.symbol,
            "division": self.request.division.value,
            "timeframe": self.request.timeframe,
            "bars": self.bars,
            "first_bar": self.first_bar,
            "last_bar": self.last_bar,
            "load": None if self.load is None else self.load.as_dict(),
            "costs": (self.request.costs or CostModel()).as_dict(),
            "strategies": [item.as_dict() for item in self.strategies],
            "best_strategy": None if best is None else best.as_dict(),
            "data_track": self.data_track.as_dict(),
            "capital_curve": {
                "spec": self.capital_curve_spec,
                "min_notional": self.min_notional,
                "points": [point.as_dict() for point in self.capital_curve],
                "size_invariant_returns": True,
                "market_impact_modelled": False,
                "note": (
                    "The cost model is proportional, so percentage returns are identical at "
                    "every capital by construction. The only size-dependent fact reported is "
                    "whether the smallest ticket clears min_notional. Market impact at large "
                    "size is not modelled: these bars carry no traded volume to size it."
                ),
            },
            "failures": list(self.failures),
            "generated_at": self.generated_at.isoformat(),
            "note": (
                "Every figure comes from the bars named in 'source'. A profitable window is "
                "evidence that a rule was profitable on this sample, never a promise about "
                "the next one."
            ),
        }


def _stamp(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def _series(report: StudyRequest, candles) -> PriceSeries:
    return PriceSeries(
        symbol=report.symbol,
        division=report.division.value,
        source=report.source_id,
        prices=tuple(candle.close for candle in candles.candles),
        timestamps=tuple(candle.start for candle in candles.candles),
    )


def _strategy_outcome(report: ProofReport) -> StrategyOutcome:
    windows = report.walk_forward
    profitable = sum(1 for window in windows if (window.net_profit or 0.0) > 0)
    return StrategyOutcome(
        spec=report.spec,
        status=str(report.status),
        out_of_sample=report.out_of_sample,
        in_sample=report.in_sample,
        walk_forward_windows=len(windows),
        walk_forward_profitable=profitable,
        reasons=report.reasons,
    )


def _data_track(series: PriceSeries, *, label_horizon: int) -> DataTrackOutcome:
    try:
        rows = build_features(series, label_horizon=label_horizon)
    except FeatureError as error:
        return DataTrackOutcome(status="insufficient_data", rows=0, reasons=(str(error),))
    try:
        split = chronological_split(len(rows))
    except SplitError as error:
        return DataTrackOutcome(status="insufficient_data", rows=len(rows), reasons=(str(error),))
    try:
        model = train(
            rows,
            split.train,
            split.validation,
            name=f"{series.symbol}-{series.division}",
            division=series.division,
            version="study-1",
            dataset_version=f"{series.source}:{len(series)}",
        )
    except TrainingError as error:
        return DataTrackOutcome(
            status="not_trainable",
            rows=len(rows),
            split=split.as_dict(),
            reasons=(str(error),),
        )
    validation = evaluate_model(model, rows, split.validation)
    test = evaluate_model(model, rows, split.test)
    beats = test.accuracy > test.base_rate
    # Accuracy alone is a weak test: predicting the majority class on a 50/50 series
    # already scores about 0.5. Log loss is the sharper one — ln 2 is the score of a
    # model that knows nothing, so a value at or above it means the probabilities
    # carry no information however the accuracy reads.
    informative = test.log_loss < log(2)
    reasons: list[str] = []
    if not beats:
        reasons.append(
            "held-out accuracy did not beat the base rate, so the features carry no "
            "demonstrated predictive edge on this sample"
        )
    margin = log(2) - test.log_loss
    if not informative:
        reasons.append(
            f"held-out log loss {test.log_loss:.4f} is not below ln 2 ({log(2):.4f}), so the "
            "model's probabilities carry no information even where accuracy looks better"
        )
    elif margin < 0.005:
        reasons.append(f"the margin over ln 2 is only {margin:.4f} nats, which is too small to call an edge")
    return DataTrackOutcome(
        status="trained",
        rows=len(rows),
        split=split.as_dict(),
        validation=validation.as_dict(),
        test=test.as_dict(),
        beats_base_rate=beats,
        informative=informative,
        log_loss_margin=round(margin, 6),
        reasons=tuple(reasons),
    )


def _capital_curve(
    series: PriceSeries,
    spec: StrategySpec,
    request: StudyRequest,
) -> tuple[CapitalPoint, ...]:
    points: list[CapitalPoint] = []
    for capital in request.capitals:
        result = run_backtest(
            series,
            spec,
            costs=request.costs,
            starting_equity=capital,
            bars_per_year=request.bars_per_year,
        )
        net_return = (result.equity[-1] / capital - 1.0) * 100.0
        drawdown = result.metrics.get("max_drawdown_pct")
        trades = int(result.metrics.get("total_trades") or 0)
        if request.min_notional is None:
            executable: bool | None = None
            reason = "no venue minimum was supplied, so executability is not claimed"
        else:
            executable = capital >= request.min_notional
            reason = (
                f"a full-notional position of {capital:,.2f} clears the {request.min_notional:,.2f} minimum"
                if executable
                else f"a full-notional position of {capital:,.2f} is below the "
                f"{request.min_notional:,.2f} minimum"
            )
        points.append(
            CapitalPoint(
                capital=capital,
                executable=executable,
                reason=reason,
                net_return_pct=round(net_return, 6),
                max_drawdown_pct=None if drawdown is None else float(drawdown),
                trades=trades,
            )
        )
    return tuple(points)


def run_study_on_series(
    request: StudyRequest,
    series: PriceSeries,
    provenance: Provenance,
    *,
    load: LoadReport | None = None,
    now: datetime | None = None,
) -> StudyReport:
    """Answer all three questions for a series somebody else already produced.

    The series must carry its own source name and timestamps; a live provider series and
    an archive series take the same path from here, so their results are comparable.
    """
    moment = now or datetime.now(UTC)
    if not series.timestamps:
        raise StudyError("a study needs timestamped bars, so a capital curve has a clock")

    failures: list[str] = []
    if load is not None and not load.passed:
        failures.append(f"data quality: {'; '.join(load.issues) or 'the loader did not pass this file'}")
    outcomes: list[StrategyOutcome] = []
    for spec in request.strategies:
        try:
            proof = evaluate(
                series,
                spec,
                costs=request.costs,
                policy=request.policy,
                bars_per_year=request.bars_per_year,
            )
        except (ValueError, ZeroDivisionError) as error:
            failures.append(f"{spec.key}: {error}")
            continue
        outcomes.append(_strategy_outcome(proof))
        if proof.status not in ("validated", "tested"):
            failures.append(f"{spec.key}: {proof.status} — {'; '.join(proof.reasons) or 'no reason given'}")

    data_track = _data_track(series, label_horizon=request.label_horizon)
    failures.extend(data_track.reasons)

    curve_spec = request.strategies[0]
    for outcome in outcomes:
        if outcome.status == "validated":
            curve_spec = outcome.spec
            break
    curve = _capital_curve(series, curve_spec, request)

    return StudyReport(
        request=request,
        provenance=provenance,
        load=load,
        bars=len(series),
        first_bar=_stamp(series.timestamps[0]),
        last_bar=_stamp(series.timestamps[-1]),
        strategies=tuple(outcomes),
        data_track=data_track,
        capital_curve=curve,
        capital_curve_spec=curve_spec.key,
        min_notional=request.min_notional,
        failures=tuple(failures),
        generated_at=moment,
    )


def run_study(request: StudyRequest, *, now: datetime | None = None) -> StudyReport:
    """Fetch a licensed archive file, load the bars, and run the study."""
    moment = now or datetime.now(UTC)
    archive = fetch(request.source_id, request.relative_path, cache_dir=request.cache_dir, now=moment)
    candles, load = load_candles(
        archive.path,
        source_id=request.source_id,
        purpose=Usage.RESEARCH,
        symbol=request.symbol,
        division=request.division,
        timeframe=request.timeframe,
        interval_seconds=request.interval_seconds,
        columns=request.columns,
        volume_kind=request.volume_kind,
        holidays=request.holidays,
        session_gap_seconds=request.session_gap_seconds,
        assume_timezone=request.assume_timezone,
        max_bars=request.max_bars,
    )
    try:
        series = _series(request, candles)
    except SeriesError as error:
        raise StudyError(f"the archive did not yield a usable series: {error}") from error
    return run_study_on_series(request, series, provenance_of(archive), load=load, now=moment)


__all__ = [
    "ArchiveUnavailable",
    "Provenance",
    "CapitalPoint",
    "DataTrackOutcome",
    "StudyError",
    "StudyReport",
    "StudyRequest",
    "StrategyOutcome",
    "provenance_of",
    "run_study",
    "run_study_on_series",
]
