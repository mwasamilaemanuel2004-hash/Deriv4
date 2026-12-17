"""Platform selection: which venue, what it can offer today, and what may be done there.

Reading is open to ``system.read``. There is no write route: a platform becomes
connected by an adapter passing its probe, not by a user marking it connected, and
no endpoint here can enable execution.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.enums import MarketDivision
from app.models import User
from app.platforms import selection
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/platforms", tags=["platforms"])

PlatformReader = Annotated[User, Depends(require_permission("system.read"))]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("", response_model=list[dict[str, object]])
def list_platforms(_: PlatformReader) -> list[dict[str, object]]:
    return [record.as_dict() for record in selection.platforms()]


@router.get("/{platform_id}", response_model=dict[str, object])
def one_platform(platform_id: str, _: PlatformReader) -> dict[str, object]:
    record = selection.platform(platform_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"unknown platform: {platform_id}")
    return {
        **record.as_dict(),
        "instruments": selection.instruments_for(platform_id),
    }


@router.get("/{platform_id}/eligibility", response_model=dict[str, object])
def platform_eligibility(
    platform_id: str,
    db: DbSession,
    _: PlatformReader,
    division: str = Query(..., max_length=16),
    symbol: str = Query(..., min_length=1, max_length=48),
) -> dict[str, object]:
    if selection.platform(platform_id) is None:
        raise HTTPException(status_code=404, detail=f"unknown platform: {platform_id}")
    try:
        parsed = MarketDivision(division)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"unknown division: {division}") from None
    return selection.eligibility(db, platform_id, parsed, symbol).as_dict()
