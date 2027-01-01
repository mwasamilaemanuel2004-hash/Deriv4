"""Per-user venue connections.

A user stores their own exchange or broker credentials here, verifies them against the
venue, and sees the balances the venue reported. No route returns a secret, and no route
places an order: execution has its own authority, modes and risk gate.

Reading needs ``account.read``; storing or removing a credential needs ``account.write``.
A credential always belongs to the authenticated user, so one user cannot see, verify or
delete another user's connection.
"""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts import connections, venues
from app.accounts import provider_matrix as provider_matrix_module
from app.database import get_db
from app.models import BrokerConnection, User
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/connections", tags=["connections"])

AccountReader = Annotated[User, Depends(require_permission("account.read"))]
AccountWriter = Annotated[User, Depends(require_permission("account.write"))]
DbSession = Annotated[Session, Depends(get_db)]


class LiveActivationIn(BaseModel):
    active: bool
    confirm: str = ""
    note: str = ""


class ConnectIn(BaseModel):
    venue: str = Field(min_length=1, max_length=32)
    environment: str = Field(default="live", pattern="^(demo|live)$")
    credentials: dict[str, str] = Field(default_factory=dict)
    permission: str = Field(default="READ_ONLY", pattern="^(READ_ONLY|READ_TRADE|FULL_TRADING)$")
    label: str = Field(default="", max_length=32, description="names the account when a venue has several")


@router.get("/catalogue", response_model=list[dict[str, object]])
def connection_catalogue(_: AccountReader) -> list[dict[str, object]]:
    """What each venue needs, and what it can be used for today."""
    return [
        {**spec.as_dict(), "connection_methods": provider_matrix_module.connection_methods(spec)}
        for spec in venues.VENUES.values()
        if spec.venue != "mt4"
    ]


@router.get("/{venue}/{environment}/health", response_model=dict[str, object])
def connection_health(
    venue: str,
    environment: str,
    reader: AccountReader,
    db: DbSession,
    connection_id: int | None = Query(default=None, gt=0),
) -> dict[str, object]:
    """The last probe result for this connection, or an honest "never checked"."""
    from app.accounts import health

    view = health.current(
        db, user_id=reader.id, venue=venue, environment=environment, connection_id=connection_id
    )
    if view is None:
        matching_ids = list(
            db.scalars(
                select(BrokerConnection.id)
                .where(
                    BrokerConnection.user_id == reader.id,
                    BrokerConnection.provider == venue,
                    BrokerConnection.environment == environment,
                )
                .order_by(BrokerConnection.id)
            )
        )
        if connection_id is not None and connection_id not in matching_ids:
            raise HTTPException(status_code=404, detail={"code": "connection_not_found"})
        return {
            "venue": venue,
            "environment": environment,
            "connection_id": connection_id,
            "status": "UNKNOWN",
            "checked": False,
            "stale": True,
            "selection_required": len(matching_ids) > 1 and connection_id is None,
            "available_connection_ids": matching_ids,
        }
    return {**view, "checked": True}


@router.post("/{venue}/{environment}/health/check", response_model=dict[str, object])
def connection_health_check(
    venue: str,
    environment: str,
    reader: AccountReader,
    db: DbSession,
    base_url: str | None = None,
    connection_id: int | None = Query(default=None, gt=0),
) -> dict[str, object]:
    """Probe the venue once and record the outcome. A failure here is reported, not raised."""
    from app.accounts import health

    try:
        return health.probe(
            db,
            user_id=reader.id,
            venue=venue,
            environment=environment,
            connection_id=connection_id,
            base_url=base_url,
        )
    except health.ConnectionSelectionRequired as exc:
        raise HTTPException(
            status_code=409,
            detail={"code": "connection_selection_required", "message": str(exc)},
        ) from exc


@router.get("/{venue}/{environment}/instruments", response_model=dict[str, object])
def connection_instruments(
    venue: str, environment: str, _: AccountReader, refresh: bool = False
) -> dict[str, object]:
    """Public instrument metadata and its freshness. Never claims authenticated trading capability."""
    from app.accounts import instruments

    snapshot = instruments.cached(venue)
    if refresh:
        spec = venues.spec_for(venue)
        snapshot = instruments.refresh(venue, base_url=spec.base_url)
    if snapshot is None:
        return {
            "venue": venue,
            "environment": environment,
            "status": "DATA_REQUIRED",
            "evidence": instruments.PUBLIC_ONLY_EVIDENCE,
            "symbols": 0,
            "fetched_at": None,
            "stale": True,
        }
    return {
        "venue": venue,
        "environment": environment,
        "status": "IMPLEMENTED",
        "evidence": instruments.PUBLIC_ONLY_EVIDENCE,
        "symbols": len(snapshot.rules),
        "fetched_at": snapshot.fetched_at.isoformat(),
        "stale": snapshot.is_stale(),
    }


def _provider_read_status(exc: connections.ConnectionError) -> int:
    if exc.code in {"connection_not_found", "provider_not_found"}:
        return 404
    if exc.code == "invalid_symbol":
        return 422
    if exc.code == "capability_not_implemented":
        return 501
    if exc.code in {"provider_unavailable", "provider_response_invalid"}:
        return 502
    return 409


@router.get("/{venue}/{environment}/quote", response_model=dict[str, object])
def connection_quote(
    venue: str,
    environment: str,
    reader: AccountReader,
    db: DbSession,
    connection_id: int = Query(gt=0),
    symbol: str = Query(min_length=1, max_length=64),
) -> dict[str, object]:
    """Read a provider quote through one fresh, owner-selected connection."""
    try:
        return connections.read_quote(
            db,
            user_id=reader.id,
            venue=venue,
            environment=environment,
            connection_id=connection_id,
            symbol=symbol,
        )
    except connections.ConnectionError as exc:
        status = _provider_read_status(exc)
        raise HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message}) from exc


@router.get("/{venue}/{environment}/positions", response_model=dict[str, object])
def connection_positions(
    venue: str,
    environment: str,
    reader: AccountReader,
    db: DbSession,
    connection_id: int = Query(gt=0),
) -> dict[str, object]:
    """Read positions from one verified, owner-selected provider connection."""
    try:
        return connections.read_positions(
            db,
            user_id=reader.id,
            venue=venue,
            environment=environment,
            connection_id=connection_id,
        )
    except connections.ConnectionError as exc:
        status = _provider_read_status(exc)
        raise HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message}) from exc


@router.get("/{venue}/{environment}/pending-orders", response_model=dict[str, object])
def connection_pending_orders(
    venue: str,
    environment: str,
    reader: AccountReader,
    db: DbSession,
    connection_id: int = Query(gt=0),
) -> dict[str, object]:
    """Read provider pending orders without submitting, modifying or cancelling them."""
    try:
        return connections.read_pending_orders(
            db,
            user_id=reader.id,
            venue=venue,
            environment=environment,
            connection_id=connection_id,
        )
    except connections.ConnectionError as exc:
        status = _provider_read_status(exc)
        raise HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message}) from exc


@router.get("/{venue}/{environment}/funding-history", response_model=dict[str, object])
def connection_funding_history(
    venue: str,
    environment: str,
    reader: AccountReader,
    db: DbSession,
    connection_id: int = Query(gt=0),
) -> dict[str, object]:
    """Read account funding and balance operations; never initiate transfers or withdrawals."""
    try:
        return connections.read_funding_history(
            db,
            user_id=reader.id,
            venue=venue,
            environment=environment,
            connection_id=connection_id,
        )
    except connections.ConnectionError as exc:
        raise HTTPException(
            status_code=_provider_read_status(exc),
            detail={"code": exc.code, "message": exc.message},
        ) from exc


@router.post("/{venue}/{environment}/credentials/rotate", response_model=dict[str, object])
def rotate_credentials(
    venue: str,
    environment: str,
    payload: ConnectIn,
    writer: AccountWriter,
    db: DbSession,
    connection_id: int | None = Query(default=None, gt=0),
) -> dict[str, object]:
    """Replace a stored credential. Requires account.write; the secret never comes back."""
    from app.accounts import connections as service

    try:
        view = service.rotate(
            db,
            user_id=writer.id,
            venue=venue,
            environment=environment,
            label=payload.label,
            credentials=payload.credentials,
            connection_id=connection_id,
        )
    except service.ConnectionError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.message}) from exc
    return view.as_dict()


@router.get("/{venue}/{environment}/credentials/history", response_model=list[dict[str, object]])
def credential_history(
    venue: str, environment: str, reader: AccountReader, db: DbSession
) -> list[dict[str, object]]:
    """Credential lifecycle events, newest first. Contains no secret material."""
    from app.accounts import connections as service

    return service.credential_history(db, user_id=reader.id, venue=venue, environment=environment)


@router.get("/{venue}/{environment}/live-readiness", response_model=dict[str, object])
def live_readiness(
    venue: str,
    environment: str,
    reader: AccountReader,
    db: DbSession,
    connection_id: int | None = Query(default=None, gt=0),
) -> dict[str, object]:
    """Which live state this account has earned, and which gate blocks the next one."""
    from app.execution import readiness

    return readiness.evaluate(
        db, user_id=reader.id, venue=venue, environment=environment, connection_id=connection_id
    )


@router.post("/{venue}/{environment}/live-activation", response_model=dict[str, object])
def set_live_activation(
    venue: str,
    environment: str,
    payload: LiveActivationIn,
    writer: AccountWriter,
    db: DbSession,
    connection_id: int | None = Query(default=None, gt=0),
) -> dict[str, object]:
    """Turn live trading on/off for one exact connection; never share activation across accounts."""
    from app.execution import readiness
    from app.models import LiveActivation
    from app.security.audit import record_audit

    if payload.active:
        expected = f"LIVE:{venue}:{environment}"
        if payload.confirm != expected:
            raise HTTPException(
                status_code=400,
                detail={"code": "confirmation_required", "message": f"confirm with {expected}"},
            )
    state = readiness.evaluate(
        db, user_id=writer.id, venue=venue, environment=environment, connection_id=connection_id
    )
    selected_connection_id = state.get("connection_id")
    if selected_connection_id is None:
        if payload.active or state["matching_connections"]:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "connection_selection_required",
                    "message": "select one owned connection before changing live activation",
                    "blocking_gates": state["blocking_gates"],
                },
            )
        return state

    now = datetime.now(UTC)
    row = db.execute(
        select(LiveActivation).where(
            LiveActivation.user_id == writer.id,
            LiveActivation.venue == venue,
            LiveActivation.environment == environment,
            LiveActivation.connection_id == int(selected_connection_id),
        )
    ).scalar_one_or_none()
    if row is None and state.get("matching_connections") == 1:
        # Safely adopt a legacy unbound row only when the owner has exactly one matching
        # connection. The migration applies the same rule; this covers rows created later
        # by older clients during a rolling deployment.
        legacy = db.execute(
            select(LiveActivation).where(
                LiveActivation.user_id == writer.id,
                LiveActivation.venue == venue,
                LiveActivation.environment == environment,
                LiveActivation.connection_id.is_(None),
            )
        ).scalar_one_or_none()
        if legacy is not None:
            legacy.connection_id = int(selected_connection_id)
            row = legacy

    if payload.active:
        if state["state"] != readiness.LIVE_READY:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "not_live_ready",
                    "message": "this connection has not earned LIVE_READY",
                    "state": state["state"],
                    "blocking_gates": state["blocking_gates"],
                },
            )
        if row is None:
            row = LiveActivation(
                user_id=writer.id,
                venue=venue,
                environment=environment,
                connection_id=int(selected_connection_id),
            )
            db.add(row)
        row.active = True
        row.activated_at = now
        row.deactivated_at = None
        row.note = payload.note[:200]
    elif row is not None:
        row.active = False
        row.deactivated_at = now
        row.note = payload.note[:200]

    db.commit()
    record_audit(
        action="live.activation_changed",
        actor_user_id=writer.id,
        resource_type="live_activation",
        resource_id=f"{venue}:{environment}:{selected_connection_id}",
        outcome="success",
        detail={
            "active": payload.active,
            "connection_id": selected_connection_id,
            "note": payload.note[:200],
        },
        db=db,
    )
    return readiness.evaluate(
        db,
        user_id=writer.id,
        venue=venue,
        environment=environment,
        connection_id=int(selected_connection_id),
    )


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
    connection_id: int | None = Query(default=None, gt=0),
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
            connection_id=connection_id,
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
    connection_id: int | None = Query(default=None, gt=0),
) -> dict[str, object]:
    try:
        view = connections.disconnect(
            db,
            user_id=user.id,
            venue=venue,
            environment=environment,
            label=label,
            connection_id=connection_id,
        )
    except connections.ConnectionError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": exc.message}) from exc
    return view.as_dict()


@router.get("/funded-capital", response_model=dict[str, object])
def funded_capital(user: AccountReader, db: DbSession) -> dict[str, object]:
    """The money that is actually at the user's verified venues, per asset."""
    return connections.funded_capital(db, user_id=user.id).as_dict()
