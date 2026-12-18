"""Running backtests without a human typing each one.

Until now every stored backtest was created by hand: someone called the research
API with a symbol and a strategy. That makes coverage a function of who had time,
and it is why the coverage matrix shows three divisions with data and no record.

A campaign is that work made explicit. ``plan`` says which cells can be run and
which cannot, with the reason; ``run`` evaluates the runnable ones, stamps
provenance and a benchmark, and stores a record per cell. It never invents a
series: a cell exists only when an ingested dataset does.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.backtesting import benchmark, provenance
from app.data import datasets
from app.research.backtest import CostModel, ValidationPolicy, evaluate, persist_report, run_backtest
from app.research.series import MIN_BARS, PriceSeries, SeriesError
from app.research.strategies import StrategyError, StrategySpec, catalogue


def minimum_bars(policy: ValidationPolicy | None = None) -> int:
    """The shortest series the engine can split, window and still test.

    ``evaluate`` holds back a fraction for out-of-sample work, then cuts that
    holdout into walk-forward windows. Each piece must clear ``MIN_BARS``, so a
    campaign planned against this number does not queue cells that are certain to
    fail on arithmetic alone.
    """

    rules = policy or ValidationPolicy()
    pieces = max(rules.walk_forward_windows, 1)
    return math.ceil(MIN_BARS * pieces / (1.0 - rules.train_fraction))


@dataclass(frozen=True)
class Cell:
    division: str
    symbol: str
    timeframe: str
    strategy_key: str
    bars: int
    content_hash: str | None

    def as_dict(self) -> dict[str, object]:
        return {
            "division": self.division,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "strategy_key": self.strategy_key,
            "bars": self.bars,
            "content_hash": self.content_hash,
        }


@dataclass(frozen=True)
class Skipped:
    division: str
    symbol: str
    timeframe: str
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "division": self.division,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CampaignPlan:
    cells: tuple[Cell, ...]
    skipped: tuple[Skipped, ...]
    strategies: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "cells": [cell.as_dict() for cell in self.cells],
            "skipped": [item.as_dict() for item in self.skipped],
            "strategies": list(self.strategies),
            "counts": {
                "runnable": len(self.cells),
                "skipped": len(self.skipped),
                "divisions": len({cell.division for cell in self.cells}),
            },
            "note": (
                "A cell exists only when an ingested dataset does. Nothing here "
                "creates a series, and a division with no dataset produces no cell."
            ),
        }


@dataclass(frozen=True)
class Outcome:
    division: str
    symbol: str
    strategy_key: str
    status: str
    record_id: int | None = None
    engine_status: str | None = None
    benchmark_verdict: str | None = None
    reasons: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {
            "division": self.division,
            "symbol": self.symbol,
            "strategy_key": self.strategy_key,
            "status": self.status,
            "record_id": self.record_id,
            "engine_status": self.engine_status,
            "benchmark_verdict": self.benchmark_verdict,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class CampaignResult:
    outcomes: tuple[Outcome, ...]
    skipped: tuple[Skipped, ...] = field(default_factory=tuple)

    @property
    def stored(self) -> tuple[Outcome, ...]:
        return tuple(item for item in self.outcomes if item.status == "STORED")

    @property
    def failed(self) -> tuple[Outcome, ...]:
        return tuple(item for item in self.outcomes if item.status == "FAILED")

    def as_dict(self) -> dict[str, object]:
        return {
            "outcomes": [item.as_dict() for item in self.outcomes],
            "skipped": [item.as_dict() for item in self.skipped],
            "counts": {
                "stored": len(self.stored),
                "failed": len(self.failed),
                "skipped": len(self.skipped),
            },
        }


def plan(
    session: Session,
    *,
    strategies: Sequence[StrategySpec] | None = None,
    divisions: Iterable[str] | None = None,
    min_bars: int | None = None,
) -> CampaignPlan:
    """Which (dataset, strategy) cells can be evaluated right now."""

    floor = minimum_bars() if min_bars is None else min_bars
    specs = tuple(strategies) if strategies is not None else catalogue()
    wanted = {str(value) for value in divisions} if divisions is not None else None
    cells: list[Cell] = []
    skipped: list[Skipped] = []
    for row in datasets.dataset_rows(session):
        division = str(row["division"])
        symbol = str(row["symbol"])
        timeframe = str(row["timeframe"])
        if wanted is not None and division not in wanted:
            continue
        if row["latest_version"] is None:
            skipped.append(Skipped(division, symbol, timeframe, "the dataset has no stored version"))
            continue
        raw_bars = row["bars"]
        bars = raw_bars if isinstance(raw_bars, int) else 0
        if bars < floor:
            skipped.append(
                Skipped(
                    division,
                    symbol,
                    timeframe,
                    f"{bars} bars is fewer than the {floor} a chronological split needs",
                )
            )
            continue
        for spec in specs:
            cells.append(
                Cell(
                    division=division,
                    symbol=symbol,
                    timeframe=timeframe,
                    strategy_key=spec.key,
                    bars=bars,
                    content_hash=row["content_hash"] if isinstance(row["content_hash"], str) else None,
                )
            )
    return CampaignPlan(
        cells=tuple(cells),
        skipped=tuple(skipped),
        strategies=tuple(spec.key for spec in specs),
    )


def _series_for(session: Session, cell: Cell) -> PriceSeries | None:
    version = datasets.latest_version(session, cell.division, cell.symbol, cell.timeframe)
    if version is None:
        return None
    return datasets.version_series(version)


def run(
    session: Session,
    campaign: CampaignPlan | None = None,
    *,
    costs: CostModel | None = None,
    starting_equity: float = 10_000.0,
    seed: int = 0,
    limit: int | None = None,
    created_by: int | None = None,
) -> CampaignResult:
    """Evaluate every runnable cell and store one record per success.

    A failing cell is recorded as ``FAILED`` with its reason and the campaign
    continues. Nothing is retried here: the worker decides that.
    """

    campaign = campaign or plan(session)
    specs = {spec.key: spec for spec in catalogue()}
    outcomes: list[Outcome] = []
    processed = 0
    for cell in campaign.cells:
        if limit is not None and processed >= limit:
            break
        processed += 1
        spec = specs.get(cell.strategy_key)
        if spec is None:
            outcomes.append(
                Outcome(
                    cell.division,
                    cell.symbol,
                    cell.strategy_key,
                    status="FAILED",
                    reasons=("the strategy key is no longer in the catalogue",),
                )
            )
            continue
        series = _series_for(session, cell)
        if series is None:
            outcomes.append(
                Outcome(
                    cell.division,
                    cell.symbol,
                    cell.strategy_key,
                    status="FAILED",
                    reasons=("the dataset version disappeared between planning and running",),
                )
            )
            continue
        try:
            result = run_backtest(series, spec, costs=costs, starting_equity=starting_equity)
            report = evaluate(series, spec, costs=costs, starting_equity=starting_equity, seed=seed)
            hold = benchmark.buy_and_hold(series, costs=costs)
            comparison = benchmark.compare(benchmark.return_pct(result.equity) or 0.0, hold)
            record = persist_report(
                session,
                report,
                created_by=created_by,
                timeframe=cell.timeframe,
                provenance=provenance.stamp(series, seed=seed).as_dict(),
                extras={"benchmark": comparison.as_dict()},
            )
        except (SeriesError, StrategyError, ValueError) as exc:
            session.rollback()
            outcomes.append(
                Outcome(
                    cell.division,
                    cell.symbol,
                    cell.strategy_key,
                    status="FAILED",
                    reasons=(str(exc),),
                )
            )
            continue
        outcomes.append(
            Outcome(
                cell.division,
                cell.symbol,
                cell.strategy_key,
                status="STORED",
                record_id=record.id,
                engine_status=str(report.status),
                benchmark_verdict=comparison.verdict,
            )
        )
    return CampaignResult(outcomes=tuple(outcomes), skipped=campaign.skipped)
