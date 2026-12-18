"""Appearance API: the style catalog, and each user's own choice.

Every route is scoped to the authenticated user. There is no route that reads or
writes another user's appearance, and no route that lets appearance touch
trading state.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.appearance import preferences
from app.appearance.tokens import ColorMode, DesignStyle, SemanticToken
from app.database import get_db
from app.models import User
from app.security.tokens import get_current_user

router = APIRouter(prefix="/api/appearance", tags=["appearance"])

CurrentUser = Annotated[User, Depends(get_current_user)]
Db = Annotated[Session, Depends(get_db)]


class PreferenceIn(BaseModel):
    style: DesignStyle = DesignStyle.MINIMAL
    mode: ColorMode = ColorMode.DARK
    density: preferences.Density = preferences.Density.COMFORTABLE
    contrast: preferences.Contrast = preferences.Contrast.NORMAL
    motion_enabled: bool = True
    motion_intensity: preferences.MotionIntensity = preferences.MotionIntensity.SUBTLE
    reduced_motion: bool = False
    colors: dict[SemanticToken, str] = Field(default_factory=dict)


@router.get("/styles")
def list_styles(user: CurrentUser) -> dict[str, object]:
    return {
        "styles": preferences.catalog(),
        "note": "Each style carries its own token palette and surface treatment; "
        "contrast is measured, not asserted.",
    }


@router.get("/preferences")
def get_preferences(user: CurrentUser, db: Db) -> dict[str, object]:
    return preferences.resolve(db, user)


@router.put("/preferences")
def put_preferences(payload: PreferenceIn, user: CurrentUser, db: Db) -> dict[str, object]:
    choice = preferences.Choice(
        style=payload.style,
        mode=payload.mode,
        density=payload.density,
        contrast=payload.contrast,
        motion_enabled=payload.motion_enabled,
        motion_intensity=payload.motion_intensity,
        reduced_motion=payload.reduced_motion,
        colors=payload.colors,
    )
    try:
        preferences.save(db, user, choice)
    except preferences.AppearanceRejected as rejection:
        raise HTTPException(status_code=422, detail=list(rejection.problems)) from rejection
    return preferences.resolve(db, user)


@router.delete("/preferences")
def delete_preferences(user: CurrentUser, db: Db) -> dict[str, object]:
    preferences.reset(db, user)
    return preferences.resolve(db, user)
