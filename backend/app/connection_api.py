"""Account management for user-owned provider connections.

Every route is scoped to the authenticated user: an id that belongs to someone else answers 404, exactly
like a missing one. No response ever contains a credential value.
"""

from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import binance_spot, bybit, kraken, mt5_bridge, okx, oanda
from app.config import settings
from app.connection_models import (
    ConnectionCreateIn,
    ConnectionOut,
    ConnectionUpdateIn,
    CredentialRotationIn,
)
from app.reconcile import extract_order_id, reconcile_user
from app import reconcile_scheduler
from app.connections import (
    connection_health,
    creds_for,
    create_connection,
    delete_connection,
    mark_failed,
    mark_validated,
    orders_allowed,
    public_view,
    revoke_connection,
    rotate_credentials,
    update_permissions,
    user_connection,
)
from app.database import get_db
from app.locks import user_execution_lock
from app.models import ConnectionEvent, OrderAudit, ReconciliationEvent, User, VenueConnection
from app.providers import provider_by_id
from app.security import get_current_user
from app.venue_http import VenueHttpError

DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]

router = APIRouter(prefix="/api/connections", tags=["connections"])

ADAPTERS = {
    "binance": "app/binance_spot.py",
    "bybit": "app/bybit.py",
    "okx": "app/okx.py",
    "kraken": "app/kraken.py",
    "oanda": "app/oanda.py",
    "mt5_exness": "app/mt5_bridge.py",
}


def record_event(
    db: Session, user: User, *, connection_id: int | None, provider_id: str, action: str, detail: str = ""
) -> None:
    db.add(
        ConnectionEvent(
            user_id=user.id,
            connection_id=connection_id,
            provider_id=provider_id,
            action=action,
            detail=(detail or "")[:512] or None,
        )
    )
    db.commit()


async def fetch_account(provider_id: str, environment: str, creds) -> tuple[str | None, dict]:
    """Ask the provider who the credentials belong to. Raises 501 when no adapter exists."""
    if provider_id == "binance":
        snapshot = await binance_spot.account(environment, creds)
        return (snapshot.get("account_type") or "spot"), snapshot
    if provider_id == "bybit":
        snapshot = await bybit.account(environment, creds)
        return (snapshot.get("account_type") or "unified"), snapshot
    if provider_id == "okx":
        snapshot = await okx.account(environment, creds)
        return (str(snapshot.get("totalEq") or "") or None), snapshot
    if provider_id == "kraken":
        balances = await kraken.account(environment, creds)
        return (balances.get("ZUSD") and "USD"), {"balances": balances}
    if provider_id == "oanda":
        snapshot = await oanda.account_summary(environment, creds)
        return snapshot.get("account_id"), snapshot
    if provider_id == "mt5_exness":
        snapshot = await mt5_bridge.account(environment, creds)
        return str(snapshot.get("login") or "") or None, snapshot
    raise HTTPException(
        status_code=501,
        detail=f"No adapter ships for {provider_id}; the connection can be stored but not verified.",
    )


async def validate_and_store(
    db: Session, user: User, connection: VenueConnection, *, action: str = "validate"
) -> VenueConnection:
    creds = creds_for(connection)
    try:
        label, snapshot = await fetch_account(connection.provider_id, connection.environment, creds)
    except (VenueHttpError, binance_spot.BinanceSpotError, bybit.BybitError, oanda.OandaError, mt5_bridge.Mt5BridgeError) as exc:
        mark_failed(db, connection, str(exc))
        record_event(
            db,
            user,
            connection_id=connection.id,
            provider_id=connection.provider_id,
            action=f"{action}-failed",
            detail=str(exc),
        )
        return connection
    except HTTPException:
        raise
    mark_validated(db, connection, account_label=label, balance=snapshot)
    record_event(
        db,
        user,
        connection_id=connection.id,
        provider_id=connection.provider_id,
        action=f"{action}-ok",
        detail=f"environment={connection.environment} label={label or '-'}",
    )
    return connection


@router.get("", response_model=list[ConnectionOut])
def list_connections(user: CurrentUser, db: DbSession) -> list[ConnectionOut]:
    rows = db.scalars(
        select(VenueConnection)
        .where(VenueConnection.user_id == user.id)
        .order_by(VenueConnection.id.desc())
    )
    return [ConnectionOut(**public_view(row, balances=True)) for row in rows]


@router.post("", response_model=ConnectionOut, status_code=201)
async def connect_provider(body: ConnectionCreateIn, user: CurrentUser, db: DbSession) -> ConnectionOut:
    """Store the credentials encrypted, then verify them against the provider before reporting success."""
    connection = create_connection(
        db,
        user,
        provider_id=body.provider_id,
        account_name=body.account_name,
        environment=body.environment,
        permission_mode=body.permission_mode,
        credentials=body.credentials,
        confirm_live=body.confirm_live,
    )
    record_event(
        db,
        user,
        connection_id=connection.id,
        provider_id=connection.provider_id,
        action="created",
        detail=f"environment={connection.environment} permission={connection.permission_mode}",
    )
    if connection.provider_id in ADAPTERS:
        connection = await validate_and_store(db, user, connection, action="connect")
    return ConnectionOut(**public_view(connection, balances=True))


@router.post("/{connection_id}/validate", response_model=ConnectionOut)
async def validate_connection(connection_id: int, user: CurrentUser, db: DbSession) -> ConnectionOut:
    """Health check / reconnect: re-authenticate with the stored credentials."""
    connection = user_connection(db, user, connection_id)
    if not connection.encrypted_credentials:
        raise HTTPException(status_code=409, detail="Credentials were revoked; connect again.")
    if connection.provider_id not in ADAPTERS:
        raise HTTPException(
            status_code=501, detail=f"No adapter ships for {connection.provider_id}."
        )
    connection = await validate_and_store(db, user, connection, action="reconnect")
    return ConnectionOut(**public_view(connection, balances=True))


@router.patch("/{connection_id}", response_model=ConnectionOut)
def update_connection(
    connection_id: int, body: ConnectionUpdateIn, user: CurrentUser, db: DbSession
) -> ConnectionOut:
    connection = user_connection(db, user, connection_id)
    before = connection.permission_mode
    connection = update_permissions(
        db,
        connection,
        permission_mode=body.permission_mode,
        account_name=body.account_name,
        confirm_live=body.confirm_live,
    )
    if connection.permission_mode != before:
        record_event(
            db,
            user,
            connection_id=connection.id,
            provider_id=connection.provider_id,
            action="permission-changed",
            detail=f"{before} -> {connection.permission_mode}",
        )
    return ConnectionOut(**public_view(connection, balances=True))


@router.post("/{connection_id}/revoke", response_model=ConnectionOut)
def revoke(connection_id: int, user: CurrentUser, db: DbSession) -> ConnectionOut:
    connection = user_connection(db, user, connection_id)
    connection = revoke_connection(db, connection)
    record_event(
        db,
        user,
        connection_id=connection.id,
        provider_id=connection.provider_id,
        action="revoked",
    )
    return ConnectionOut(**public_view(connection))


@router.delete("/{connection_id}", status_code=204)
def remove(connection_id: int, user: CurrentUser, db: DbSession) -> None:
    connection = user_connection(db, user, connection_id)
    provider_id, conn_id = connection.provider_id, connection.id
    delete_connection(db, connection)
    record_event(
        db, user, connection_id=conn_id, provider_id=provider_id, action="deleted"
    )


@router.get("/reconcile/events")
def reconcile_events(user: CurrentUser, db: DbSession, limit: int = 50) -> list[dict]:
    """Findings only. Nothing here retries or corrects an order."""
    rows = db.scalars(
        select(ReconciliationEvent)
        .where(ReconciliationEvent.user_id == user.id)
        .order_by(ReconciliationEvent.id.desc())
        .limit(min(max(limit, 1), 200))
    )
    return [
        {
            "id": event.id,
            "provider_id": event.provider_id,
            "kind": event.kind,
            "severity": event.severity,
            "order_audit_id": event.order_audit_id,
            "detail": event.detail,
            "created_at": event.created_at,
        }
        for event in rows
    ]


@router.post("/reconcile/run")
async def reconcile_now(user: CurrentUser, db: DbSession) -> dict:
    return await reconcile_user(db, user.id)


@router.get("/{connection_id}/account")
async def connection_account(connection_id: int, user: CurrentUser, db: DbSession) -> dict:
    connection = user_connection(db, user, connection_id)
    if not connection.encrypted_credentials:
        raise HTTPException(status_code=409, detail="Credentials were revoked; connect again.")
    label, snapshot = await fetch_account(
        connection.provider_id, connection.environment, creds_for(connection)
    )
    mark_validated(db, connection, account_label=label, balance=snapshot)
    return {"connection_id": connection.id, "provider_id": connection.provider_id, "account": snapshot}


class ConnectionOrderIn(BaseModel):
    symbol: str = Field(min_length=3, max_length=24)
    side: Literal["BUY", "SELL"]
    amount: Decimal = Field(gt=0)


@router.post("/{connection_id}/orders")
async def connection_order(
    connection_id: int, body: ConnectionOrderIn, user: CurrentUser, db: DbSession
) -> dict:
    """Place an order through this connection only. Demo trades READ_TRADE; live needs LIVE_TRADING."""
    connection = user_connection(db, user, connection_id)
    if not settings.venue_orders_enabled:
        raise HTTPException(status_code=409, detail="Venue order routing is off (VENUE_ORDERS_ENABLED).")
    if settings.execution_halted:
        raise HTTPException(status_code=503, detail="Trading is halted by the operator.")
    if not orders_allowed(connection):
        raise HTTPException(
            status_code=409,
            detail=(
                f"Permission {connection.permission_mode} on a {connection.environment} account cannot "
                "place orders. Use READ_TRADE on a demo account, or LIVE_TRADING on a live account."
            ),
        )
    if connection.environment == "live":
        allowed = {part.strip() for part in settings.venue_live_enabled.split(",") if part.strip()}
        if connection.provider_id not in allowed:
            raise HTTPException(
                status_code=409,
                detail=f"Live routing for {connection.provider_id} is not enabled by the operator.",
            )
    row = provider_by_id(connection.provider_id)
    if row is None or not row.can("ORDER_MANAGEMENT"):
        raise HTTPException(status_code=409, detail="Provider does not enable order management.")

    amount = body.amount.quantize(Decimal("0.01"))
    if amount < settings.min_crypto_trade_stake or amount > settings.max_trade_stake:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Order size {amount} is outside the allowed range "
                f"{settings.min_crypto_trade_stake}–{settings.max_trade_stake}."
            ),
        )

    creds = creds_for(connection)
    source = f"conn:{connection.provider_id}:{connection.environment}"
    async with user_execution_lock(user.id):
        try:
            if connection.provider_id == "binance":
                result = await binance_spot.place_market_order(
                    body.symbol, body.side, str(amount), connection.environment, creds
                )
            elif connection.provider_id == "bybit":
                result = await bybit.place_market_order(
                    body.symbol, body.side, str(amount), connection.environment, creds
                )
            elif connection.provider_id == "okx":
                result = await okx.place_market_order(
                    body.symbol, body.side, str(amount), connection.environment, creds
                )
            elif connection.provider_id == "kraken":
                result = await kraken.place_market_order(
                    body.symbol, body.side, str(amount), connection.environment, creds
                )
            else:
                raise HTTPException(
                    status_code=501,
                    detail=f"Order routing through a connection is not implemented for {connection.provider_id}.",
                )
        except HTTPException as exc:
            db.add(
                OrderAudit(
                    user_id=user.id,
                    trade_id=None,
                    source=source,
                    account_type=connection.environment,
                    symbol=body.symbol[:32],
                    contract_type=body.side,
                    stake=amount,
                    currency="USD",
                    outcome="rejected",
                    reason=str(exc.detail)[:512],
                )
            )
            db.commit()
            raise
        except (VenueHttpError, binance_spot.BinanceSpotError, bybit.BybitError, okx.OkxError, kraken.KrakenError) as exc:
            db.add(
                OrderAudit(
                    user_id=user.id,
                    trade_id=None,
                    source=source,
                    account_type=connection.environment,
                    symbol=body.symbol[:32],
                    contract_type=body.side,
                    stake=amount,
                    currency="USD",
                    outcome="rejected",
                    reason=str(exc)[:512],
                )
            )
            db.commit()
            raise HTTPException(status_code=502, detail="The venue rejected the order.") from exc

    db.add(
        OrderAudit(
            user_id=user.id,
            trade_id=None,
            source=source,
            account_type=connection.environment,
            symbol=body.symbol[:32],
            contract_type=body.side,
            stake=amount,
            currency="USD",
            outcome="submitted",
            reason=f"connection={connection.id} status={result.get('status') or 'ack'}",
            venue_order_id=extract_order_id(connection.provider_id, result),
        )
    )
    db.commit()
    return {
        "connection_id": connection.id,
        "provider_id": connection.provider_id,
        "environment": connection.environment,
        "submitted": True,
        "confirmed": str(result.get("status", "")).upper() in {"FILLED", "PARTIALLY_FILLED"},
        "order": result,
    }

@router.get("/health")
def connections_health(user: CurrentUser, db: DbSession) -> dict:
    """Every connection with a computed health verdict, plus how many sit in each state.

    This is the answer to "can the desk trade right now, and if not, why" — not a green badge.
    """
    rows = list(
        db.scalars(
            select(VenueConnection)
            .where(VenueConnection.user_id == user.id)
            .order_by(VenueConnection.id)
        )
    )
    items = [connection_health(row) for row in rows]
    summary: dict[str, int] = {}
    for item in items:
        summary[item["health"]] = summary.get(item["health"], 0) + 1
    return {"connections": items, "summary": summary, "total": len(items)}


@router.post("/{connection_id}/credentials", response_model=ConnectionOut)
def rotate_connection_credentials(
    connection_id: int, body: CredentialRotationIn, user: CurrentUser, db: DbSession
) -> ConnectionOut:
    connection = user_connection(db, user, connection_id)
    rotate_credentials(db, connection, body.credentials)
    record_event(
        db,
        user,
        connection_id=connection.id,
        provider_id=connection.provider_id,
        action="credentials-rotated",
        detail=f"fields={','.join(connection.credential_fields or [])}",
    )
    return public_view(connection)


@router.post("/{connection_id}/reconcile")
async def reconcile_one_connection(connection_id: int, user: CurrentUser, db: DbSession) -> dict:
    connection = user_connection(db, user, connection_id)
    if connection.revoked_at is not None:
        raise HTTPException(
            status_code=409, detail="A revoked connection has no orders to reconcile."
        )
    summary = await reconcile_user(db, user.id, connection_id=connection.id)
    summary["connection_id"] = connection.id
    summary["provider_id"] = connection.provider_id
    return summary


@router.get("/reconcile/scheduler")
def reconcile_scheduler_status(user: CurrentUser, db: DbSession) -> dict:
    """Schedule configuration plus how many of *this user's* orders are due right now."""
    return reconcile_scheduler.status(db, user_id=user.id)
