"""Command endpoints. The catalogue is public to any authenticated reader; execution checks the
declared permission per command, so a viewer cannot run an operator command by guessing its name.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.commands import registry as commands
from app.database import get_db
from app.models import User
from app.security.rbac import has_permission, require_permission

router = APIRouter(prefix="/api/commands", tags=["commands"])

Reader = Annotated[User, Depends(require_permission("system.read"))]
DbSession = Annotated[Session, Depends(get_db)]


class CommandIn(BaseModel):
    args: dict[str, str] = Field(default_factory=dict)


@router.get("", response_model=dict[str, object])
def catalogue(_: Reader) -> dict[str, object]:
    return {"commands": [command.as_dict() for command in commands.REGISTRY.values()]}


@router.post("/{name}", response_model=dict[str, object])
def run(name: str, payload: CommandIn, user: Reader, db: DbSession) -> dict[str, object]:
    try:
        command = commands.get(name)
    except commands.UnknownCommand as error:
        raise HTTPException(status_code=404, detail=f"unknown command {name!r}") from error
    if not has_permission(db, user, command.permission):
        raise HTTPException(status_code=403, detail=f"{command.name} requires {command.permission}")
    try:
        outcome = commands.execute(
            name, context=commands.Context(actor_id=user.id, actor_email=user.email, db=db), args=payload.args
        )
    except commands.InvalidArguments as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return outcome.as_dict()
