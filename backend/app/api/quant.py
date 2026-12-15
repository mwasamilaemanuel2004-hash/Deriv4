"""Quantitative capability surface.

Read-only. It reports what the library can do and what it needs, and it never
computes a model on the caller's behalf: a research endpoint that silently
accepted a series would be a data pipeline with no provenance.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.models import User
from app.quant import registry
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/quant", tags=["quant"])

QuantReader = Annotated[User, Depends(require_permission("trade.read"))]


class CapabilityOut(BaseModel):
    key: str
    group: str
    title: str
    status: str
    implementation: str
    evidence: str
    data_requirement: str
    notes: str


class CapabilitySummaryOut(BaseModel):
    total: int
    by_status: dict[str, int]
    by_group: dict[str, int]


class CapabilityListOut(BaseModel):
    summary: CapabilitySummaryOut
    capabilities: list[CapabilityOut]


@router.get("/capabilities", response_model=CapabilityListOut)
def capabilities(_: QuantReader) -> CapabilityListOut:
    summary = registry.summary()
    return CapabilityListOut(
        summary=CapabilitySummaryOut(
            total=summary["total"],
            by_status=summary["by_status"],
            by_group=summary["by_group"],
        ),
        capabilities=[CapabilityOut(**entry) for entry in registry.as_dicts()],
    )


@router.get("/capabilities/{key}", response_model=CapabilityOut)
def capability(key: str, _: QuantReader) -> CapabilityOut:
    try:
        entry = registry.by_key(key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown capability: {key}") from exc
    return CapabilityOut(**entry.as_dict())
