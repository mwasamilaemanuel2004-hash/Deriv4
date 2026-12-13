"""Universal division readiness.

Answers one question per division: can this division be used right now, and if
not, why not? The answer combines three independent pieces of evidence — is an
adapter registered, is there stored data, and is that data fresh — and never
infers one from another. A division with an adapter but no verified data is
``partially_implemented``, not ``verified``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.data.datasets import freshness_gate
from app.enums import CapabilityState, DivisionReadiness, MarketDivision
from app.markets.contracts import DivisionBundle
from app.markets.registry import DIVISION_SPECS, DivisionRegistry, division_registry
from app.models import Dataset, DatasetVersion

DERIV_LAB_SYMBOLS = ("R_100", "BOOM1000", "CRASH1000", "JD100", "STPRNG")


@dataclass(frozen=True)
class DivisionReport:
    division: str
    title: str
    scope: str
    status: str
    adapter_state: str
    data_state: str
    providers: tuple[str, ...]
    instruments: tuple[str, ...]
    last_update: str | None
    data_quality: dict[str, object]
    execution_available: bool
    notes: str
    technical_debt: str

    def as_dict(self) -> dict[str, object]:
        return {
            "division": self.division,
            "title": self.title,
            "scope": self.scope,
            "status": self.status,
            "adapter_state": self.adapter_state,
            "data_state": self.data_state,
            "providers": list(self.providers),
            "instruments": list(self.instruments),
            "last_update": self.last_update,
            "data_quality": self.data_quality,
            "execution_available": self.execution_available,
            "notes": self.notes,
            "technical_debt": self.technical_debt,
        }


def _latest_dataset(session: Session, division: MarketDivision) -> tuple[Dataset, DatasetVersion] | None:
    """The most recent version across every dataset in the division."""

    row = session.execute(
        select(Dataset, DatasetVersion)
        .join(DatasetVersion, DatasetVersion.dataset_id == Dataset.id)
        .where(Dataset.division == division.value)
        .order_by(DatasetVersion.retrieved_at.desc(), DatasetVersion.version.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    return row[0], row[1]


def _instruments(session: Session, division: MarketDivision) -> tuple[str, ...]:
    return tuple(
        session.scalars(
            select(Dataset.symbol).where(Dataset.division == division.value).order_by(Dataset.symbol)
        ).all()
    )


def _report_for(
    session: Session,
    division: MarketDivision,
    bundle: DivisionBundle | None,
    now: datetime,
) -> DivisionReport:
    spec = DIVISION_SPECS[division]
    latest = _latest_dataset(session, division)
    adapter_state = bundle.spec.state.value if bundle is not None else CapabilityState.UNAVAILABLE.value
    execution_available = bool(bundle and bundle.execution)

    if bundle is None:
        status = DivisionReadiness.NO_ADAPTER
        data_state = DivisionReadiness.NO_DATA_SOURCE.value
        quality: dict[str, object] = {}
        last_update = None
        instruments: tuple[str, ...] = ()
        debt = (
            "No provider selected."
            if not spec.providers
            else "Provider named in the spec; no adapter implemented or credentialled."
        )
    elif latest is None:
        status = DivisionReadiness.PARTIALLY_IMPLEMENTED
        data_state = DivisionReadiness.UNKNOWN.value
        quality = {"note": "no dataset version has been stored for this division"}
        last_update = None
        instruments = DERIV_LAB_SYMBOLS if division is MarketDivision.DERIV else ()
        debt = "Adapter exists; no verified data has been collected yet."
    else:
        _dataset, version = latest
        retrieved = (
            version.retrieved_at if version.retrieved_at.tzinfo else version.retrieved_at.replace(tzinfo=UTC)
        )
        gate = freshness_gate((now - retrieved).total_seconds(), cadence_minutes=60)
        last_update = retrieved.isoformat()
        quality = dict(version.quality or {})
        instruments = _instruments(session, division)
        if not gate.usable:
            status = DivisionReadiness.STALE
            data_state = DivisionReadiness.STALE.value
            debt = f"Latest dataset version is stale: {gate.reason}"
        elif version.status != "verified":
            status = DivisionReadiness.PARTIALLY_IMPLEMENTED
            data_state = version.status
            debt = "Latest dataset version has quality issues; see data_quality."
        else:
            status = DivisionReadiness.VERIFIED
            data_state = version.status
            debt = "Dataset verified by the ingestion checks; execution is still disabled for live orders."

    return DivisionReport(
        division=division.value,
        title=spec.title,
        scope=spec.scope,
        status=status.value,
        adapter_state=adapter_state,
        data_state=data_state,
        providers=spec.providers,
        instruments=instruments,
        last_update=last_update,
        data_quality=quality,
        execution_available=execution_available,
        notes=spec.notes,
        technical_debt=debt,
    )


def division_reports(
    session: Session,
    *,
    registry: DivisionRegistry | None = None,
    now: datetime | None = None,
) -> list[DivisionReport]:
    moment = now or datetime.now(UTC)
    active = registry or division_registry
    return [_report_for(session, division, active.get(division), moment) for division in DIVISION_SPECS]


def readiness_summary(session: Session, *, now: datetime | None = None) -> dict[str, object]:
    reports = division_reports(session, now=now)
    counts: dict[str, int] = {}
    for report in reports:
        counts[report.status] = counts.get(report.status, 0) + 1
    usable = [report.division for report in reports if report.status == DivisionReadiness.VERIFIED.value]
    return {
        "divisions": [report.as_dict() for report in reports],
        "by_status": counts,
        "usable": usable,
        "generated_at": (now or datetime.now(UTC)).isoformat(),
    }
