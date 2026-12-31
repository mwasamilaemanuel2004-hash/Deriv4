"""Per-account credential resolution for live execution.

The gateway must place an order on the account owner's key, never on a deployment-wide key that happens to be in the
environment. This module is the single place that turns `(user, venue, environment, account)` into credentials, and it
reads the same encrypted store the connections API writes.

A user may hold several accounts on one exchange, so the account is chosen explicitly. Two candidates without a selector
is an error, never a coin toss: silently picking one is how an order lands on the wrong account.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.execution.contracts import ExecutionContractError
from app.models import BrokerConnection
from app.security.crypto import decrypt_token

#: Scope a credential needs before it may place an order.
TRADING_PERMISSIONS = ("READ_TRADE", "FULL_TRADING")


class CredentialUnavailable(ExecutionContractError):
    """Raised when an account has no usable credential. The message never contains secret material."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ResolvedCredential:
    user_id: int
    connection_id: int
    label: str
    venue: str
    environment: str
    permission: str
    values: dict[str, str]

    @property
    def may_trade(self) -> bool:
        return self.permission in TRADING_PERMISSIONS


def live_credential_provider(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str = "live",
    label: str | None = None,
    connection_id: int | None = None,
) -> ResolvedCredential:
    """Resolve one account's credential. Isolation is the query, not a convention."""
    query = select(BrokerConnection).where(
        BrokerConnection.user_id == user_id,
        BrokerConnection.provider == venue,
        BrokerConnection.environment == environment,
    )
    if connection_id is not None:
        query = query.where(BrokerConnection.id == connection_id)
    if label is not None:
        query = query.where(BrokerConnection.label == label)
    rows = list(session.execute(query).scalars())
    if len(rows) > 1:
        choices = ", ".join(sorted(row.label or f"id:{row.id}" for row in rows))
        raise CredentialUnavailable(
            "ambiguous_account",
            f"{len(rows)} {venue} {environment} accounts match ({choices}); select one by label or connection id",
        )
    row = rows[0] if rows else None
    if row is None:
        raise CredentialUnavailable("credential_missing", f"no {venue} connection is stored for this user")
    if not row.encrypted_credentials:
        raise CredentialUnavailable("credential_missing", f"the {venue} connection holds no credential")
    try:
        values = json.loads(decrypt_token(row.encrypted_credentials))
    except Exception as exc:  # noqa: BLE001 - a decryption failure is a configuration error, not a crash
        raise CredentialUnavailable(
            "credential_unreadable", "the stored credential could not be decrypted"
        ) from exc
    if not isinstance(values, dict):
        raise CredentialUnavailable("credential_unreadable", "the stored credential is not a mapping")
    permission = str((row.metadata_json or {}).get("permission") or "READ_ONLY")
    return ResolvedCredential(
        user_id=user_id,
        connection_id=row.id,
        label=row.label or "",
        venue=venue,
        environment=environment,
        permission=permission,
        values={str(key): str(value) for key, value in values.items()},
    )


def trading_credential(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str = "live",
    label: str | None = None,
    connection_id: int | None = None,
) -> ResolvedCredential:
    """Resolve a credential and refuse it unless it is allowed to trade."""
    credential = live_credential_provider(
        session,
        user_id=user_id,
        venue=venue,
        environment=environment,
        label=label,
        connection_id=connection_id,
    )
    if not credential.may_trade:
        raise CredentialUnavailable(
            "credential_read_only",
            f"the {venue} credential permission is {credential.permission}, not trading",
        )
    return credential
