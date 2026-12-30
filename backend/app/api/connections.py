"""Per-user venue connections.

A user stores their own exchange or broker credentials here, verifies them against the
venue, and sees the balances the venue reported. No route returns a secret, and no route
places an order: execution has its own authority, modes and risk gate.

Reading needs ``account.read``; storing or removing a credential needs ``account.write``.
A credential always belongs to the authenticated user, so one user cannot see, verify or
delete another user's connection.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.accounts import connections, venues
from app.database import get_db
from app.models import User
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/connections", tags=["connections"])

AccountReader = Annotated[User, Depends(require_permission("account.read"))]
AccountWriter = Annotated[User, Depends(require_permission("account.write"))]
DbSession = Annotated[Session, Depends(get_db)]


class ConnectIn(BaseModel):
    venue: str = Field(min_length=1, max_length=32)
    environment: str = Field(default="live", pattern="^(demo|live)$")
    credentials: dict[str, str] = Field(default_factory=dict)
    permission: str = Field(default="READ_ONLY", pattern="^(READ_ONLY|READ_TRADE|FULL_TRADING)$")
    label: str = Field(default="", max_length=32, description="names the account when a venue has several")


@router.get("/catalogue", response_model=list[dict[str, object]])
def connection_catalogue(_: AccountReader) -> list[dict[str, object]]:
    """What each venue needs, and what it can be used for today."""
    return venues.catalogue()


@router.get("/provider-matrix", response_model=dict[str, object])
def provider_matrix(_: AccountReader) -> dict[str, object]:
    """What every provider can actually do today, with the evidence behind each claim.

    Phase 7/8 carried this as a flat capability list. Here it is derived from the authoritative ``VENUES`` registry
    plus the test suite, so a row cannot claim more than the code and its tests support. Nothing is ``VERIFIED``
    until it has been probed against the provider's own sandbox with the owner's credentials.
    """
    from app.accounts import provider_matrix as matrix

    return {"summary": matrix.summary(), "providers": matrix.all_matrices()}


@router.get("", response_model=list[dict[str, object]])
def list_connections(user: AccountReader, db: DbSession) -> list[dict[str, object]]:
    return [view.as_dict() for view in connections.list_connections(db, user_id=user.id)]


@router.post("", response_model=dict[str, object], status_code=201)
def store_connection(payload: ConnectIn, user: AccountWriter, db: DbSession) -> dict[str, object]:
    try:
        view = connections.connect(
            db,
            user_id=user.id,
            venue=payload.venue,
            credentials=payload.credentials,
            environment=payload.environment,
            permission=payload.permission,
            label=payload.label,
        )
    except venues.UnknownVenue as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    except connections.ConnectionError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message}) from exc
    return view.as_dict()


@router.post("/{venue}/{environment}/verify", response_model=dict[str, object])
def verify_connection(
    venue: str,
    environment: str,
    user: AccountWriter,
    db: DbSession,
    base_url: str | None = Query(default=None, include_in_schema=False),
    label: str = Query(default="", max_length=32),
) -> dict[str, object]:
    """Call the venue now and record the answer.

    ``base_url`` exists for tests and self-hosted gateways; it is never sent to a client
    and defaults to the venue's public endpoint.
    """
    try:
        view = connections.verify(
            db,
            user_id=user.id,
            venue=venue,
            environment=environment,
            label=label,
            base_url=base_url,
        )
    except venues.UnknownVenue as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    except connections.ConnectionError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": exc.message}) from exc
    return view.as_dict()


@router.delete("/{venue}/{environment}", response_model=dict[str, object])
def remove_connection(
    venue: str,
    environment: str,
    user: AccountWriter,
    db: DbSession,
    label: str = Query(default="", max_length=32),
) -> dict[str, object]:
    try:
        view = connections.disconnect(db, user_id=user.id, venue=venue, environment=environment, label=label)
    except connections.ConnectionError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": exc.message}) from exc
    return view.as_dict()


@router.get("/funded-capital", response_model=dict[str, object])
def funded_capital(user: AccountReader, db: DbSession) -> dict[str, object]:
    """The money that is actually at the user's verified venues, per asset."""
    return connections.funded_capital(db, user_id=user.id).as_dict()
