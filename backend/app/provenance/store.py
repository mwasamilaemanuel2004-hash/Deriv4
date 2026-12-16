"""The only place an observation meets the database.

The order is fixed: assess freshness, validate quality, then store. A stored row
carries its own verdict, so a later reader never has to re-derive it from a
clock that has moved on.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DataObservation
from app.observability.latency import RECORDER, Stage
from app.provenance import freshness, quality
from app.provenance.contracts import (
    DataCategory,
    FreshnessStatus,
    Observation,
    QualityStatus,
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


def _previous(session: Session, observation: Observation) -> Observation | None:
    row = session.execute(
        select(DataObservation)
        .where(
            DataObservation.provider == observation.provider,
            DataObservation.data_category == observation.data_category.value,
            DataObservation.instrument.is_(observation.instrument)
            if observation.instrument is None
            else DataObservation.instrument == observation.instrument,
        )
        .order_by(DataObservation.event_time.desc())
        .limit(1)
    ).scalar_one_or_none()
    if row is None:
        return None
    return Observation(
        data_id=row.data_id,
        source_id=row.source_id,
        provider=row.provider,
        source_type=row.source_type,  # type: ignore[arg-type]
        data_category=DataCategory(row.data_category),
        value=row.value,
        unit=row.unit,
        currency=row.currency,
        event_time=row.event_time,
        published_at=row.published_at,
        retrieved_at=row.retrieved_at,
        provider_timestamp=row.provider_timestamp,
        freshness_status=FreshnessStatus(row.freshness_status),
        quality_status=QualityStatus(row.quality_status),
        instrument=row.instrument,
        market=row.market,
        raw_reference=row.raw_reference,
        revision=row.revision,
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
    disconnected: bool = False,
    commit: bool = True,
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

    fresh, age, freshness_issues = freshness.evaluate(observation, now=now, disconnected=disconnected)
    validation = quality.validate(
        observation, now=now, previous=_previous(session, observation), freshness=fresh
    )

    judged = Observation(
        **{
            **observation.__dict__,
            "freshness_status": fresh,
            "quality_status": validation.quality_status,
            "error_reason": "; ".join(validation.issues) or observation.error_reason,
        }
    )
    row = DataObservation(
        data_id=judged.data_id,
        source_id=judged.source_id,
        provider=judged.provider,
        source_type=judged.source_type.value,
        instrument=judged.instrument,
        market=judged.market,
        data_category=judged.data_category.value,
        value=judged.value,
        unit=judged.unit,
        currency=judged.currency,
        event_time=judged.event_time,
        published_at=judged.published_at,
        retrieved_at=judged.retrieved_at,
        provider_timestamp=judged.provider_timestamp,
        freshness_status=fresh.value,
        quality_status=validation.quality_status.value,
        verification_status=judged.verification_status.value,
        transformation_version=judged.transformation_version,
        dataset_version=judged.dataset_version,
        raw_reference=judged.raw_reference,
        error_reason=judged.error_reason,
        issues=list(validation.issues) + list(freshness_issues),
        revision=judged.revision,
        recorded_at=now,
    )
    session.add(row)
    if commit:
        session.commit()
    return RecordResult(judged, stored=True, duplicate=False, validation=validation)
