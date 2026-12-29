"""User-managed provider connections: encrypted secrets, explicit permissions, honest health.

One row per (user, provider, account name). The only code that touches ciphertext is this module; every
API response goes through `public_view`, which never includes credential values.
"""

import json
import re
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


_HTTP_STATUS = re.compile(r"HTTP (\d{3})")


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
        "funding_permissions": list(connection.funding_permissions or []),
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

# ---- health ---------------------------------------------------------------------------------------
# Computed from what we actually observed, never from what we hope. A connection is only `healthy` when a
# provider call succeeded recently; anything else names the specific reason.
HEALTHY = "healthy"
STALE = "stale"
AUTH_EXPIRED = "auth_expired"
RATE_LIMITED = "rate_limited"
UNREACHABLE = "unreachable"
REJECTED = "rejected"
UNVERIFIED = "unverified"
REVOKED_HEALTH = "revoked"


def classify_error(error: object) -> str:
    """Turn a provider failure into one of the health reasons above."""
    status = getattr(error, "status", None)
    message = str(error)
    if status is None:
        found = _HTTP_STATUS.search(message)
        if found:
            status = int(found.group(1))
    message = message.lower()
    if status in (401, 403) or any(
        phrase in message
        for phrase in (
            "invalid api",
            "api key",
            "signature",
            "unauthorized",
            "authentication",
            "invalid key",
            "invalid signature",
            "permission denied",
        )
    ):
        return AUTH_EXPIRED
    if status == 429 or "rate limit" in message or "too many requests" in message:
        return RATE_LIMITED
    if status is None or "unreachable" in message or "timed out" in message or "timeout" in message:
        return UNREACHABLE
    return REJECTED


def connection_health(
    connection: VenueConnection, *, stale_seconds: int | None = None
) -> dict:
    """One honest health verdict per connection, with the evidence behind it."""
    stale_after = settings.connection_stale_seconds if stale_seconds is None else stale_seconds
    now = _now()

    def payload(state: str, detail: str, *, age: float | None = None) -> dict:
        return {
            "id": connection.id,
            "provider_id": connection.provider_id,
            "account_name": connection.account_name,
            "environment": connection.environment,
            "permission_mode": connection.permission_mode,
            "connection_status": connection.connection_status,
            "validation_status": connection.validation_status,
            "health": state,
            "detail": detail,
            "orders_allowed": orders_allowed(connection),
            "last_sync_at": connection.last_sync_at,
            "last_sync_age_seconds": age,
            "last_error": connection.last_error,
        }

    if connection.revoked_at is not None or connection.connection_status == REVOKED:
        return payload(REVOKED_HEALTH, "Credentials were revoked; nothing can trade on this connection.")

    if connection.connection_status == ERROR:
        reason = classify_error(connection.last_error or "")
        detail = {
            AUTH_EXPIRED: "The provider rejected the credentials (expired, revoked or wrong permissions).",
            RATE_LIMITED: "The provider is rate limiting this key; health returns after the next successful call.",
            UNREACHABLE: "The provider could not be reached; this is not evidence about the account itself.",
        }.get(reason, "The last provider call failed; see last_error.")
        return payload(reason, detail)

    if connection.connection_status != CONNECTED:
        return payload(UNVERIFIED, "Stored but never validated against the provider.")

    last_sync = connection.last_sync_at
    age: float | None = None
    if last_sync is not None:
        if last_sync.tzinfo is None:
            last_sync = last_sync.replace(tzinfo=timezone.utc)
        age = (now - last_sync).total_seconds()
    if age is None or age > stale_after:
        return payload(
            STALE,
            f"Last successful provider call was {int(age) if age is not None else 'unknown'}s ago "
            f"(stale after {stale_after}s).",
            age=age,
        )
    return payload(HEALTHY, f"Last provider call succeeded {int(age)}s ago.", age=age)


def rotate_credentials(
    db: Session, connection: VenueConnection, credentials: dict[str, str]
) -> VenueConnection:
    """Replace the stored secrets without touching the permission mode or the account identity.

    Rotation is how a user recovers from an expired key. It must not be a way to revive a revoked
    connection, because revocation deliberately destroyed the secrets and the audit trail says so.
    """
    if connection.revoked_at is not None or connection.connection_status == REVOKED:
        raise HTTPException(
            status_code=409,
            detail="A revoked connection cannot be rotated. Create a new connection instead.",
        )
    needed = required_fields(connection.provider_id, connection.environment)
    provided = {name: credentials.get(name, "").strip() for name in needed}
    missing = [name for name, value in provided.items() if not value]
    if missing:
        raise HTTPException(status_code=422, detail=f"Missing credential fields: {', '.join(missing)}.")

    connection.encrypted_credentials = encrypt_credentials(provided)
    connection.credential_fields = needed
    connection.connection_status = PENDING
    connection.validation_status = "unvalidated"
    connection.last_error = None
    db.commit()
    db.refresh(connection)
    return connection


def update_funding_permissions(
    db: Session, connection: VenueConnection, permissions: list[str], *, confirm: bool = False
) -> VenueConnection:
    """Grant or clear funding permissions, on the separate axis from trading permission.

    Today no provider in the catalogue can move money through an API, so every grant is refused with the
    provider's own reason and handoff URL. The code path exists so that adding a real funding adapter is a
    reviewed change to `app/funding.py`, not a silent widening of trading permissions.
    """
    from app import funding

    if connection.revoked_at is not None or connection.connection_status == REVOKED:
        raise HTTPException(status_code=409, detail="A revoked connection cannot hold permissions.")

    cleaned = [item for item in dict.fromkeys(permissions) if item]
    unknown = [item for item in cleaned if item not in funding.ALL_PERMISSIONS]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown funding permissions: {unknown}. Known: {list(funding.ALL_PERMISSIONS)}.",
        )
    if funding.TRADING in cleaned:
        raise HTTPException(
            status_code=422,
            detail="TRADING is the connection's permission_mode, not a funding permission.",
        )
    for item in cleaned:
        if item in funding.FUNDING_PERMISSIONS:
            funding.require_supported(connection.provider_id, item)
            if item in funding.CONFIRMATION_REQUIRED and not confirm:
                raise HTTPException(
                    status_code=400,
                    detail=f"{item} moves money: send confirm=true to acknowledge it explicitly.",
                )

    connection.funding_permissions = cleaned
    db.commit()
    db.refresh(connection)
    return connection
