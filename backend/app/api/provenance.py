"""Provenance API: what the platform can source, and what it has stored.

The category matrix and the readiness answers are the honest part: they say
which categories have a supplier today. The observation routes store and read
measurements with their verdict attached.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import DataObservation, User
from app.provenance import capabilities, readiness
from app.provenance.contracts import (
    DataCategory,
    Observation,
    SourceType,
    VerificationStatus,
)
from app.provenance.store import record
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/provenance", tags=["provenance"])

Reader = Annotated[User, Depends(require_permission("system.read"))]
Operator = Annotated[User, Depends(require_permission("system.operate"))]
Db = Annotated[Session, Depends(get_db)]


class ObservationIn(BaseModel):
    source_id: str = Field(min_length=1, max_length=96)
    provider: str = Field(min_length=1, max_length=64)
    source_type: SourceType
    data_category: DataCategory
    value: Decimal | None = None
    unit: str = Field(min_length=1, max_length=24)
    currency: str | None = Field(default=None, max_length=8)
    instrument: str | None = Field(default=None, max_length=48)
    market: str | None = Field(default=None, max_length=32)
    event_time: datetime
    published_at: datetime | None = None
    retrieved_at: datetime
    provider_timestamp: datetime | None = None
    dataset_version: str | None = Field(default=None, max_length=64)
    raw_reference: str | None = Field(default=None, max_length=512)
    revision: int = Field(default=1, ge=1)


@router.get("/categories")
def get_categories(user: Reader) -> dict[str, object]:
    rows = capabilities.matrix()
    return {
        "categories": [row.as_dict() for row in rows],
        "summary": {
            state.value: sum(1 for row in rows if row.state is state) for state in capabilities.CategoryState
        },
        "note": "A category in the schema is not a category with a supplier. Only 'active' has an adapter.",
    }


@router.get("/readiness")
def get_readiness(user: Reader) -> dict[str, object]:
    return {
        "modules": [row.as_dict() for row in readiness.all_modules()],
        "note": "DATA_REQUIRED means the inputs are missing, not that the module is broken.",
    }


@router.get("/observations")
def list_observations(
    user: Reader,
    db: Db,
    category: DataCategory | None = None,
    quality: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, object]:
    statement = select(DataObservation).order_by(DataObservation.event_time.desc()).limit(limit)
    if category is not None:
        statement = statement.where(DataObservation.data_category == category.value)
    if quality is not None:
        statement = statement.where(DataObservation.quality_status == quality)
    rows = db.execute(statement).scalars().all()
    total = db.execute(select(func.count()).select_from(DataObservation)).scalar_one()
    return {
        "total": total,
        "count": len(rows),
        "observations": [
            {
                "data_id": row.data_id,
                "provider": row.provider,
                "data_category": row.data_category,
                "instrument": row.instrument,
                "value": None if row.value is None else str(row.value),
                "unit": row.unit,
                "event_time": row.event_time.isoformat(),
                "freshness_status": row.freshness_status,
                "quality_status": row.quality_status,
                "issues": list(row.issues or []),
                "revision": row.revision,
            }
            for row in rows
        ],
    }


@router.post("/observations")
def post_observation(user: Operator, db: Db, payload: ObservationIn) -> dict[str, object]:
    capability = capabilities.for_category(payload.data_category)
    if capability.state is capabilities.CategoryState.NOT_SUPPORTED:
        raise HTTPException(
            status_code=409,
            detail=f"{payload.data_category.value} has no supplier: {capability.note}",
        )
    observation = Observation(
        source_id=payload.source_id,
        provider=payload.provider,
        source_type=payload.source_type,
        data_category=payload.data_category,
        value=payload.value,
        unit=payload.unit,
        currency=payload.currency,
        instrument=payload.instrument,
        market=payload.market,
        event_time=payload.event_time,
        published_at=payload.published_at,
        retrieved_at=payload.retrieved_at,
        provider_timestamp=payload.provider_timestamp,
        dataset_version=payload.dataset_version,
        raw_reference=payload.raw_reference,
        revision=payload.revision,
        verification_status=VerificationStatus.UNVERIFIED,
    )
    result = record(db, observation, now=datetime.now(UTC))
    return result.as_dict()
