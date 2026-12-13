"""Research lab scheduler.

A lab cycle fetches a real series, measures the instrument's behaviour profile
and runs pattern discovery on it. If no data is available the cycle is recorded
as ``skipped`` with the reason; nothing is invented to fill the gap. Job state
lives in the existing ``automation_jobs`` table so there is one scheduler view,
not two.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data import datasets
from app.enums import JobStatus, MarketDivision
from app.markets import behaviour
from app.models import AutomationJob, PatternDiscovery
from app.quantum import patterns as quantum_patterns
from app.quantum.providers import QuantumProvider, quantum_registry
from app.research.datafeed import DataUnavailable, SeriesRequest, SeriesSource, source_for

LabStatus = Literal["completed", "skipped_no_data", "failed"]

STATUS_MAP = {
    "completed": JobStatus.SUCCEEDED,
    "skipped_no_data": JobStatus.SKIPPED,
    "failed": JobStatus.FAILED,
}


@dataclass(frozen=True)
class LabJob:
    name: str
    division: str
    symbol: str
    cadence_minutes: int = 60
    count: int = 500
    window: int = 8
    n_qubits: int = 4

    def __post_init__(self) -> None:
        if self.cadence_minutes < 1:
            raise ValueError("cadence_minutes must be positive")
        if self.division not in {member.value for member in MarketDivision}:
            raise ValueError(f"unknown division: {self.division}")


@dataclass(frozen=True)
class LabOutcome:
    job: LabJob
    status: LabStatus
    detail: dict[str, object]
    series_bars: int = 0

    def as_dict(self) -> dict[str, object]:
        return {
            "job": self.job.name,
            "division": self.job.division,
            "symbol": self.job.symbol,
            "status": self.status,
            "series_bars": self.series_bars,
            "detail": self.detail,
        }


def default_jobs() -> tuple[LabJob, ...]:
    """One lab job per instrument family Deriv actually serves today."""
    symbols = ("R_100", "BOOM1000", "CRASH1000", "JD100", "STPRNG")
    return tuple(LabJob(name=f"deriv-lab-{symbol}", division="deriv", symbol=symbol) for symbol in symbols)


def next_run_at(job: LabJob, last_run: datetime | None, now: datetime) -> datetime:
    if last_run is None:
        return now
    candidate = last_run + timedelta(minutes=job.cadence_minutes)
    return max(candidate, now) if candidate < now else candidate


def is_due(job: LabJob, last_run: datetime | None, now: datetime) -> bool:
    if last_run is None:
        return True
    return now >= last_run + timedelta(minutes=job.cadence_minutes)


def due_jobs(
    jobs: tuple[LabJob, ...], last_runs: dict[str, datetime | None], now: datetime
) -> tuple[LabJob, ...]:
    return tuple(job for job in jobs if is_due(job, last_runs.get(job.name), now))


def _job_row(session: Session, job: LabJob) -> AutomationJob:
    row = session.scalar(select(AutomationJob).where(AutomationJob.name == job.name))
    if row is None:
        row = AutomationJob(
            name=job.name,
            kind="research.lab",
            schedule=f"every {job.cadence_minutes}m",
            enabled=True,
            status=JobStatus.PENDING.value,
            payload={
                "division": job.division,
                "symbol": job.symbol,
                "count": job.count,
                "cadence_minutes": job.cadence_minutes,
            },
        )
        session.add(row)
        session.flush()
    return row


def ensure_jobs(session: Session, jobs: tuple[LabJob, ...]) -> list[AutomationJob]:
    rows = [_job_row(session, job) for job in jobs]
    session.commit()
    return rows


async def run_lab_cycle(
    session: Session,
    job: LabJob,
    *,
    source: SeriesSource | None = None,
    provider: QuantumProvider | None = None,
    now: datetime | None = None,
) -> LabOutcome:
    moment = now or datetime.now(UTC)
    row = _job_row(session, job)
    try:
        series_source = source or source_for(job.division)
    except DataUnavailable as error:
        return _record(
            session,
            row,
            job,
            moment,
            LabOutcome(job=job, status="skipped_no_data", detail={"reason": str(error)}),
        )

    try:
        series = await series_source.fetch(
            SeriesRequest(division=job.division, symbol=job.symbol, count=job.count)
        )
    except DataUnavailable as error:
        return _record(
            session,
            row,
            job,
            moment,
            LabOutcome(job=job, status="skipped_no_data", detail={"reason": str(error)}),
        )

    dataset_row, dataset_created = datasets.ingest(
        session,
        series,
        description=f"{job.symbol} research window",
        request={"division": job.division, "symbol": job.symbol, "count": job.count},
        now=moment,
    )
    profile = behaviour.build_profile(series)
    profile_row = behaviour.persist_profile(session, profile)

    quantum_series = quantum_patterns.PriceSeries(
        symbol=series.symbol,
        division=series.division,
        source=series.source,
        prices=series.prices,
        timestamps=series.timestamps,
    )
    report = quantum_patterns.discover_patterns(
        provider or quantum_registry.default_simulator(),
        quantum_series,
        window=job.window,
        n_qubits=job.n_qubits,
        seed=0,
    )
    discoveries = [
        PatternDiscovery(
            division=series.division,
            symbol=series.symbol,
            source=series.source,
            kind=item.kind,
            position=item.position,
            score=item.score,
            classical_score=item.classical_score,
            status="experimental",
            spec_hash=report.spec_hash,
            detail=dict(item.detail),
        )
        for item in report.discoveries
    ]
    session.add_all(discoveries)
    session.commit()

    detail = {
        "source": series_source.name,
        "dataset_version": dataset_row.version,
        "dataset_hash": dataset_row.content_hash,
        "dataset_created": dataset_created,
        "profile_version": profile_row.version,
        "regime": profile.regime,
        "confidence": profile.confidence,
        "rank_agreement": report.rank_agreement,
        "discoveries": len(discoveries),
        "provider": report.provider,
        "is_hardware": report.is_hardware,
    }
    return _record(
        session,
        row,
        job,
        moment,
        LabOutcome(job=job, status="completed", detail=detail, series_bars=len(series)),
    )


def _record(
    session: Session,
    row: AutomationJob,
    job: LabJob,
    moment: datetime,
    outcome: LabOutcome,
) -> LabOutcome:
    row.status = STATUS_MAP[outcome.status].value
    row.last_run_at = moment
    row.next_run_at = moment + timedelta(minutes=job.cadence_minutes)
    payload = dict(row.payload or {})
    payload["last_outcome"] = {
        "status": outcome.status,
        "at": moment.isoformat(),
        "detail": outcome.detail,
        "series_bars": outcome.series_bars,
    }
    row.payload = payload
    session.commit()
    return outcome
