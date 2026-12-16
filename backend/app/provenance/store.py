"""The only place an observation meets the database.

The order is fixed: assess freshness, validate quality, then store. A stored row
carries its own verdict, so a later reader never has to re-derive it from a
clock that has moved on.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.models import DataObservation
from app.observability.latency import RECORDER, Stage
from app.provenance import freshness, quality
from app.provenance.contracts import (
    DataCategory,
    FreshnessStatus,
    Observation,
    QualityStatus,
    SourceType,
    VerificationStatus,
)


@dataclass(frozen=True)
class RecordResult:
    observation: Observation
    stored: bool
    duplicate: bool
    validation: quality.Validation

    def as_dict(self) -> dict[str, object]:
        return {
            "observation": self.observation.as_dict(),
            "stored": self.stored,
            "duplicate": self.duplicate,
            "validation": self.validation.as_dict(),
        }


def to_observation(row: DataObservation) -> Observation:
    """Rebuild the contract from a stored row. One mapping, used everywhere."""

    return Observation(
        data_id=row.data_id,
        source_id=row.source_id,
        provider=row.provider,
        source_type=SourceType(row.source_type),
        data_category=DataCategory(row.data_category),
        value=row.value,
        unit=row.unit,
        currency=row.currency,
        instrument=row.instrument,
        market=row.market,
        event_time=row.event_time,
        published_at=row.published_at,
        retrieved_at=row.retrieved_at,
        provider_timestamp=row.provider_timestamp,
        freshness_status=FreshnessStatus(row.freshness_status),
        quality_status=QualityStatus(row.quality_status),
        verification_status=VerificationStatus(row.verification_status),
        transformation_version=row.transformation_version,
        dataset_version=row.dataset_version,
        raw_reference=row.raw_reference,
        revision=row.revision,
    )


def _series_matches(observation: Observation) -> ColumnElement[bool]:
    if observation.instrument is None:
        return DataObservation.instrument.is_(None)
    return DataObservation.instrument == observation.instrument


def _previous(session: Session, observation: Observation) -> Observation | None:
    row = session.execute(
        select(DataObservation)
        .where(
            DataObservation.provider == observation.provider,
            DataObservation.data_category == observation.data_category.value,
            _series_matches(observation),
        )
        .order_by(DataObservation.event_time.desc())
        .limit(1)
    ).scalar_one_or_none()
    return None if row is None else to_observation(row)


def _to_row(observation: Observation, *, now: datetime, issues: tuple[str, ...]) -> DataObservation:
    return DataObservation(
        data_id=observation.data_id,
        source_id=observation.source_id,
        provider=observation.provider,
        source_type=observation.source_type.value,
        instrument=observation.instrument,
        market=observation.market,
        data_category=observation.data_category.value,
        value=observation.value,
        unit=observation.unit,
        currency=observation.currency,
        event_time=observation.event_time,
        published_at=observation.published_at,
        retrieved_at=observation.retrieved_at,
        provider_timestamp=observation.provider_timestamp,
        freshness_status=observation.freshness_status.value,
        quality_status=observation.quality_status.value,
        verification_status=observation.verification_status.value,
        transformation_version=observation.transformation_version,
        dataset_version=observation.dataset_version,
        raw_reference=observation.raw_reference,
        error_reason=observation.error_reason,
        issues=list(issues),
        revision=observation.revision,
        recorded_at=now,
    )


def record(
    session: Session,
    observation: Observation,
    *,
    now: datetime,
    disconnected: bool = False,
    commit: bool = True,
) -> RecordResult:
    with RECORDER.measure(Stage.PERSIST):
        return _record(session, observation, now=now, disconnected=disconnected, commit=commit)


def _record(
    session: Session,
    observation: Observation,
    *,
    now: datetime,
    disconnected: bool,
    commit: bool,
) -> RecordResult:
    existing = session.execute(
        select(DataObservation).where(DataObservation.data_id == observation.data_id)
    ).scalar_one_or_none()
    if existing is not None:
        return RecordResult(
            observation,
            stored=False,
            duplicate=True,
            validation=quality.Validation(QualityStatus(existing.quality_status), ("duplicate_data_id",)),
        )

    fresh, _age, freshness_issues = freshness.evaluate(observation, now=now, disconnected=disconnected)
    validation = quality.validate(
        observation, now=now, previous=_previous(session, observation), freshness=fresh
    )
    issues = tuple(validation.issues) + freshness_issues
    judged = replace(
        observation,
        freshness_status=fresh,
        quality_status=validation.quality_status,
        error_reason="; ".join(issues) or observation.error_reason,
    )
    session.add(_to_row(judged, now=now, issues=issues))
    if commit:
        session.commit()
    return RecordResult(judged, stored=True, duplicate=False, validation=validation)
