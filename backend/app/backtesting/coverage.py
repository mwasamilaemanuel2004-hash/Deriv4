"""What has actually been tested, per market.

The matrix is built from two sources of truth and nothing else:

- the data registry in ``app.data.sources``, for which divisions have a source
  whose licence permits decision use;
- the persisted ``BacktestRecord`` rows, for which instruments have a recorded
  evaluation and what it concluded.

A division with no decision-grade source is ``DATA_REQUIRED``. It is never
"tested", and it is never filled in with another market's series — a synthetic
index is not a proxy for a currency pair.
"""

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backtesting.contracts import CoverageCell, CoverageStatus, DivisionCoverage
from app.data.sources import Usage, usable_sources
from app.enums import CapabilityState, MarketDivision
from app.models import BacktestRecord, StrategyDefinition, StrategyVersion

#: The instruments the application can actually request from Deriv today.
DERIV_INSTRUMENTS: tuple[str, ...] = ("R_100", "BOOM1000", "CRASH1000", "JD100", "STPRNG")


@dataclass(frozen=True)
class CoverageReport:
    divisions: tuple[DivisionCoverage, ...]
    totals: dict[str, int] = field(default_factory=dict)
    note: str = (
        "A cell is TESTED only when a backtest record exists for that instrument. "
        "A division with no decision-grade source is DATA_REQUIRED; no series from "
        "another market stands in for it."
    )

    def as_dict(self) -> dict[str, object]:
        return {
            "divisions": [division.as_dict() for division in self.divisions],
            "totals": dict(self.totals),
            "note": self.note,
        }


def _tested(session: Session) -> dict[str, list[dict[str, Any]]]:
    rows = session.execute(
        select(
            StrategyDefinition.division,
            BacktestRecord.symbol,
            BacktestRecord.timeframe,
            BacktestRecord.status,
            BacktestRecord.id,
        )
        .join(StrategyVersion, StrategyVersion.id == BacktestRecord.strategy_version_id)
        .join(StrategyDefinition, StrategyDefinition.id == StrategyVersion.strategy_id)
        .order_by(BacktestRecord.id)
    ).all()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for division, symbol, timeframe, status, _ in rows:
        grouped.setdefault(str(division), []).append(
            {"symbol": str(symbol), "timeframe": str(timeframe), "status": str(status)}
        )
    return grouped


def build(session: Session) -> CoverageReport:
    from app.markets.registry import DIVISION_SPECS

    tested = _tested(session)
    divisions: list[DivisionCoverage] = []
    totals = {"TESTED": 0, "DATA_AVAILABLE_UNTESTED": 0, "DATA_REQUIRED": 0}

    for division, spec in DIVISION_SPECS.items():
        decision = usable_sources(division, Usage.DECISION)
        research_only = [
            entry
            for entry in usable_sources(division, Usage.RESEARCH)
            if entry.id not in {item.id for item in decision}
        ]
        decision_ids = tuple(entry.id for entry in decision)
        timeframes = tuple(sorted({timeframe for entry in decision for timeframe in entry.timeframes})) or (
            "unknown",
        )

        records = tested.get(division.value, [])
        instruments = _instruments_for(division, records)
        cells = _cells(division, instruments, timeframes, decision_ids, records)
        status = division_status(cells, decision_ids)
        totals[status] = totals.get(status, 0) + 1

        reasons = []
        if not decision_ids and spec.state is CapabilityState.IMPLEMENTED:
            reasons.append(
                f"the {division.value} adapter serves live data, but no historical dataset is "
                "registered, so no backtest can run against this division"
            )
        elif not decision_ids:
            reasons.append(
                f"no licence-cleared source for {division.value}; "
                f"{len(research_only)} research-only source(s) are not enough for a decision"
            )
        if records:
            reasons.append(f"{len(records)} backtest record(s) on file")
        if not instruments:
            reasons.append("no instrument has been enumerated for this division yet")

        divisions.append(
            DivisionCoverage(
                division=division.value,
                title=spec.title,
                adapter_state=str(spec.state),
                data_status=status,
                decision_sources=decision_ids,
                declared_instruments=instruments,
                timeframes=timeframes,
                cells=cells,
                reasons=tuple(reasons),
            )
        )

    return CoverageReport(divisions=tuple(divisions), totals=totals)


def _instruments_for(division: MarketDivision, records: list[dict[str, Any]]) -> tuple[str, ...]:
    tested = {item["symbol"] for item in records}
    if division is MarketDivision.DERIV:
        return tuple(sorted(set(DERIV_INSTRUMENTS) | tested))
    # Other divisions declare coverage in prose. Only a recorded backtest names an
    # instrument precisely enough to put it in a matrix.
    return tuple(sorted(tested))


def _cells(
    division: MarketDivision,
    instruments: tuple[str, ...],
    timeframes: tuple[str, ...],
    decision_ids: tuple[str, ...],
    records: list[dict[str, Any]],
) -> tuple[CoverageCell, ...]:
    cells: list[CoverageCell] = []
    for instrument in instruments:
        for timeframe in timeframes:
            matches = [
                item
                for item in records
                if item["symbol"] == instrument and (item["timeframe"] == timeframe or timeframe == "unknown")
            ]
            if matches:
                rejected = all(item["status"] in {"rejected", "insufficient_data"} for item in matches)
                cells.append(
                    CoverageCell(
                        division=division.value,
                        instrument=instrument,
                        timeframe=timeframe,
                        status="TESTED_AND_REJECTED" if rejected else "TESTED",
                        source_ids=decision_ids,
                        backtests=len(matches),
                        last_status=matches[-1]["status"],
                    )
                )
            elif decision_ids:
                cells.append(
                    CoverageCell(
                        division=division.value,
                        instrument=instrument,
                        timeframe=timeframe,
                        status="DATA_AVAILABLE_UNTESTED",
                        source_ids=decision_ids,
                        reasons=("a decision-grade source exists but no backtest has been recorded",),
                    )
                )
            else:
                cells.append(
                    CoverageCell(
                        division=division.value,
                        instrument=instrument,
                        timeframe=timeframe,
                        status="DATA_REQUIRED",
                        reasons=("no decision-grade source for this division",),
                    )
                )
    return tuple(cells)


def division_status(cells: tuple[CoverageCell, ...], decision_ids: tuple[str, ...]) -> CoverageStatus:
    if any(cell.status.startswith("TESTED") for cell in cells):
        return "TESTED"
    if decision_ids:
        return "DATA_AVAILABLE_UNTESTED"
    return "DATA_REQUIRED"
