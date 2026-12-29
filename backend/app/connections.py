"""User-managed provider connections: encrypted secrets, explicit permissions, honest health.

One row per (user, provider, account name). The only code that touches ciphertext is this module; every
API response goes through `public_view`, which never includes credential values.
"""

import json
from datetime import datetime, timezone

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.creds import Creds
from app.models import User, VenueConnection
from app.providers import provider_by_id
from app.venues import env_of, venue_by_id

READ_ONLY = "READ_ONLY"
READ_TRADE = "READ_TRADE"
LIVE_TRADING = "LIVE_TRADING"
PERMISSION_MODES = (READ_ONLY, READ_TRADE, LIVE_TRADING)

# Which catalogue modes a permission mode needs the provider to enable.
MODE_REQUIREMENTS = {
    READ_ONLY: ("ACCOUNT_READ",),
    READ_TRADE: ("ACCOUNT_READ", "DEMO_TRADING"),
    LIVE_TRADING: ("ACCOUNT_READ", "LIVE_TRADING"),
}

CONNECTED = "connected"
DISCONNECTED = "disconnected"
ERROR = "error"
PENDING = "pending"
REVOKED = "revoked"


def _fernet() -> Fernet:
    return Fernet(settings.token_encryption_key.encode())


def encrypt_credentials(values: dict[str, str]) -> str:
    packed = json.dumps({k: v for k, v in values.items() if v}, sort_keys=True)
    return _fernet().encrypt(packed.encode()).decode()


def decrypt_credentials(blob: str) -> dict[str, str]:
    if not blob:
        return {}
    try:
        return json.loads(_fernet().decrypt(blob.encode()).decode())
    except (InvalidToken, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=500,
            detail="Stored connection credentials cannot be decrypted; re-enter them or rotate the key.",
        ) from exc


def creds_for(connection: VenueConnection) -> Creds:
    return Creds(decrypt_credentials(connection.encrypted_credentials))


def required_fields(provider_id: str, environment: str) -> list[str]:
    venue = venue_by_id(provider_id)
    if venue is None:
        raise HTTPException(status_code=404, detail=f"Unknown provider {provider_id}.")
    return [name.lower() for name in env_of(venue, environment).credentials]


def provider_environment_ok(provider_id: str, environment: str) -> bool:
    row = provider_by_id(provider_id)
    return bool(row and environment in row.environments)


def permission_allowed(provider_id: str, permission_mode: str) -> bool:
    row = provider_by_id(provider_id)
    if row is None:
        return False
    return all(mode in row.enabled_modes for mode in MODE_REQUIREMENTS[permission_mode])


def orders_allowed(connection: VenueConnection) -> bool:
    """READ_TRADE trades demo only; LIVE_TRADING is the only mode that may reach a live venue."""
    if connection.connection_status != CONNECTED or connection.revoked_at is not None:
        return False
    if connection.permission_mode == LIVE_TRADING:
        return connection.environment == "live"
    if connection.permission_mode == READ_TRADE:
        return connection.environment == "demo"
    return False


def public_view(connection: VenueConnection, *, balances: bool = False) -> dict:
    """Everything an API may show: no ciphertext, no credential values, ever."""
    return {
        "id": connection.id,
        "provider_id": connection.provider_id,
        "account_name": connection.account_name,
        "account_label": connection.account_label,
        "environment": connection.environment,
        "permission_mode": connection.permission_mode,
        "credential_fields": list(connection.credential_fields or []),
        "connection_status": connection.connection_status,
        "validation_status": connection.validation_status,
        "orders_allowed": orders_allowed(connection),
        "last_balance": connection.last_balance if balances else None,
        "last_connected_at": connection.last_connected_at,
        "last_sync_at": connection.last_sync_at,
        "last_error": connection.last_error,
        "revoked_at": connection.revoked_at,
        "created_at": connection.created_at,
        "updated_at": connection.updated_at,
    }


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_connection(
    db: Session,
    user: User,
    *,
    provider_id: str,
    account_name: str,
    environment: str,
    permission_mode: str,
    credentials: dict[str, str],
    confirm_live: bool = False,
) -> VenueConnection:
    if permission_mode not in PERMISSION_MODES:
        raise HTTPException(status_code=422, detail=f"permission_mode must be one of {PERMISSION_MODES}.")
    if environment not in {"demo", "live"}:
        raise HTTPException(status_code=422, detail="environment must be demo or live.")
    if not provider_environment_ok(provider_id, environment):
        raise HTTPException(
            status_code=409,
            detail=f"{provider_id} is not catalogued for {environment}; see /api/providers.",
        )
    if not permission_allowed(provider_id, permission_mode):
        raise HTTPException(
            status_code=409,
            detail=(
                f"{provider_id} does not enable the modes {permission_mode} requires "
                f"({', '.join(MODE_REQUIREMENTS[permission_mode])})."
            ),
        )
    if permission_mode == LIVE_TRADING and not confirm_live:
        raise HTTPException(
            status_code=400,
            detail="Live trading needs explicit confirmation: send confirm_live=true.",
        )

    needed = required_fields(provider_id, environment)
    provided = {name: credentials.get(name, "").strip() for name in needed}
    missing = [name for name, value in provided.items() if not value]
    if missing:
        raise HTTPException(status_code=422, detail=f"Missing credential fields: {', '.join(missing)}.")

    connection = VenueConnection(
        user_id=user.id,
        provider_id=provider_id,
        account_name=account_name.strip()[:64],
        environment=environment,
        permission_mode=permission_mode,
        encrypted_credentials=encrypt_credentials(provided),
        credential_fields=needed,
        connection_status=PENDING,
        validation_status="unvalidated",
    )
    db.add(connection)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A connection with that account name already exists for this provider.",
        ) from exc
    db.refresh(connection)
    return connection


def user_connection(db: Session, user: User, connection_id: int) -> VenueConnection:
    connection = db.get(VenueConnection, connection_id)
    if connection is None or connection.user_id != user.id:
        # Same answer for "missing" and "someone else's", so ids cannot be probed.
        raise HTTPException(status_code=404, detail="Connection not found.")
    return connection


def update_permissions(
    db: Session,
    connection: VenueConnection,
    *,
    permission_mode: str | None = None,
    account_name: str | None = None,
    confirm_live: bool = False,
) -> VenueConnection:
    if permission_mode is not None and permission_mode != connection.permission_mode:
        if permission_mode not in PERMISSION_MODES:
            raise HTTPException(status_code=422, detail=f"permission_mode must be one of {PERMISSION_MODES}.")
        if not permission_allowed(connection.provider_id, permission_mode):
            raise HTTPException(
                status_code=409,
                detail=f"{connection.provider_id} does not enable {permission_mode}.",
            )
        if permission_mode == LIVE_TRADING and not confirm_live:
            raise HTTPException(
                status_code=400,
                detail="Enabling live trading needs explicit confirmation: send confirm_live=true.",
            )
        connection.permission_mode = permission_mode
    if account_name:
        connection.account_name = account_name.strip()[:64]
    db.commit()
    db.refresh(connection)
    return connection


def mark_validated(
    db: Session, connection: VenueConnection, *, account_label: str | None, balance: dict | None
) -> VenueConnection:
    connection.connection_status = CONNECTED
    connection.validation_status = "valid"
    connection.account_label = (account_label or connection.account_label or "")[:64] or None
    connection.last_balance = balance
    connection.last_error = None
    connection.last_connected_at = _now()
    connection.last_sync_at = _now()
    db.commit()
    db.refresh(connection)
    return connection


def mark_failed(db: Session, connection: VenueConnection, error: str) -> VenueConnection:
    connection.connection_status = ERROR
    connection.validation_status = "invalid"
    connection.last_error = error[:512]
    db.commit()
    db.refresh(connection)
    return connection


def revoke_connection(db: Session, connection: VenueConnection) -> VenueConnection:
    """Wipe the secrets first: a revoked connection must not be able to place anything, ever."""
    connection.encrypted_credentials = ""
    connection.credential_fields = []
    connection.connection_status = REVOKED
    connection.validation_status = "invalid"
    connection.last_balance = None
    connection.revoked_at = _now()
    connection.last_error = "Credentials revoked by the user."
    db.commit()
    db.refresh(connection)
    return connection


def delete_connection(db: Session, connection: VenueConnection) -> None:
    db.delete(connection)
    db.commit()
