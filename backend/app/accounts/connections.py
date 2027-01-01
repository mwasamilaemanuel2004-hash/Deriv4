"""Per-user venue connections: store, verify, and report the money that is really there.

This is the layer behind a user's settings page. A user enters their own exchange or
broker credentials; the platform stores them encrypted, calls the venue, and reports what
the venue said. The money that sits at Binance stays at Binance — this module reads it,
it never moves it.

The state machine is the whole design:

``unconfigured`` → nothing stored.
``configured_unverified`` → credentials stored, no successful call yet. A key is not a
connection.
``connected`` → a real call succeeded inside the freshness window, and the balances
shown are the ones the venue returned.
``degraded`` → the last call failed in a way that does not prove the key is bad.
``revoked`` → the venue rejected the credential; the user must replace it.
``insufficient_permission`` → the credential is valid but lacks a scope the call needs.
``disconnected`` → the user removed it, and the stored ciphertext is gone.

Nothing in this module can place an order. Verification reads an account; execution is a
separate authority with its own modes, risk gate and per-user grant.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts import venues
from app.models import BrokerConnection, CredentialAudit, TradingAccount
from app.security.audit import record_audit
from app.security.crypto import decrypt_token, encrypt_token

#: A connection older than this is no longer evidence of anything.
FRESHNESS = timedelta(hours=24)
POSITION_FRESHNESS = timedelta(minutes=15)

STATUS_UNCONFIGURED = "unconfigured"
STATUS_CONFIGURED = "configured_unverified"
STATUS_CONNECTED = "connected"
STATUS_DEGRADED = "degraded"
STATUS_REVOKED = "revoked"
STATUS_INSUFFICIENT = "insufficient_permission"
STATUS_DISCONNECTED = "disconnected"
STATUS_STALE = "stale"

MAX_FIELD_LENGTH = 4096


class ConnectionError(ValueError):
    """The request cannot be honoured as stated."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ConnectionView:
    """A connection as the user may see it: never the secret, never an invented value."""

    venue: str
    title: str
    division: str
    environment: str
    label: str
    connection_id: int
    status: str
    credential_hint: str
    divisions: tuple[str, ...] = ()
    account_id: str | None = None
    trading_account_id: int | None = None
    currency: str | None = None
    account_details: dict[str, object] = field(default_factory=dict)
    balances: tuple[dict[str, str], ...] = ()
    can_trade: bool = False
    can_withdraw: bool = False
    is_virtual: bool | None = None
    last_verified_at: datetime | None = None
    last_error: str | None = None
    keyless_market_data: bool = False
    notes: str = ""
    permission: str = "READ_ONLY"
    category: str = ""
    supports_orders: bool = False
    implemented: bool = True
    blocker: str = ""

    @property
    def verified(self) -> bool:
        return self.status == STATUS_CONNECTED

    def as_dict(self) -> dict[str, object]:
        return {
            "venue": self.venue,
            "title": self.title,
            "division": self.division,
            "divisions": list(self.divisions),
            "environment": self.environment,
            "label": self.label,
            "connection_id": self.connection_id,
            "status": self.status,
            "credential_hint": self.credential_hint,
            "account_id": self.account_id,
            "trading_account_id": self.trading_account_id,
            "currency": self.currency,
            "account_details": dict(self.account_details),
            "balances": list(self.balances),
            "can_trade": self.can_trade,
            "can_withdraw": self.can_withdraw,
            "is_virtual": self.is_virtual,
            "last_verified_at": None if self.last_verified_at is None else self.last_verified_at.isoformat(),
            "last_error": self.last_error,
            "keyless_market_data": self.keyless_market_data,
            "notes": self.notes,
            "permission": self.permission,
            "category": self.category,
            "supports_orders": self.supports_orders,
            "implemented": self.implemented,
            "blocker": self.blocker,
        }


@dataclass(frozen=True)
class AssetTotal:
    asset: str
    amount: Decimal
    venues: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {"asset": self.asset, "amount": str(self.amount), "venues": list(self.venues)}


@dataclass(frozen=True)
class FundingReport:
    """The verified money, per asset, with the caveat that currencies are not summed.

    Converting BTC and USD into one number needs a rate, and a rate needs a source and a
    timestamp. Rather than invent one, the report keeps assets apart and says so.
    """

    verified_connections: int
    unverified_connections: int
    totals: tuple[AssetTotal, ...] = ()
    as_of: datetime = field(default_factory=lambda: datetime.now(UTC))
    note: str = (
        "Assets are reported separately. Summing them needs an exchange rate with a "
        "source and a timestamp, and this report does not invent one."
    )

    def as_dict(self) -> dict[str, object]:
        return {
            "verified_connections": self.verified_connections,
            "unverified_connections": self.unverified_connections,
            "totals": [total.as_dict() for total in self.totals],
            "as_of": self.as_of.isoformat(),
            "note": self.note,
        }


def _hint(credentials: Mapping[str, str], spec: venues.VenueSpec) -> str:
    """The last four characters of the first non-secret field, and nothing else."""
    for field_spec in spec.credential_fields:
        if not field_spec.secret:
            value = credentials.get(field_spec.name, "")
            if value:
                return f"…{value[-4:]}" if len(value) > 4 else "…"
    return "configured"


def _clean(credentials: Mapping[str, str], spec: venues.VenueSpec) -> dict[str, str]:
    cleaned: dict[str, str] = {}
    for field_spec in spec.credential_fields:
        raw = credentials.get(field_spec.name)
        if raw is None or not str(raw).strip():
            raise ConnectionError("credential_incomplete", f"{spec.venue} needs {field_spec.label}")
        value = str(raw).strip()
        if len(value) > MAX_FIELD_LENGTH:
            raise ConnectionError("credential_too_long", f"{field_spec.label} is implausibly long")
        cleaned[field_spec.name] = value
    unknown = set(credentials) - {field_spec.name for field_spec in spec.credential_fields}
    if unknown:
        raise ConnectionError("credential_unknown_field", f"unexpected fields: {', '.join(sorted(unknown))}")
    return cleaned


def _clean_label(label: str) -> str:
    cleaned = label.strip()
    if len(cleaned) > 32:
        raise ConnectionError("label_too_long", "a label is at most 32 characters")
    return cleaned


def _row(
    session: Session,
    user_id: int,
    venue: str,
    environment: str,
    label: str = "",
    *,
    connection_id: int | None = None,
) -> BrokerConnection | None:
    query = select(BrokerConnection).where(
        BrokerConnection.user_id == user_id,
        BrokerConnection.provider == venue,
        BrokerConnection.environment == environment,
    )
    if connection_id is not None:
        query = query.where(BrokerConnection.id == connection_id)
    else:
        query = query.where(BrokerConnection.label == label)
    rows = list(session.scalars(query.order_by(BrokerConnection.id)))
    if len(rows) > 1:
        raise ConnectionError(
            "connection_selection_required",
            "multiple owned connections match this label; select one by connection_id",
        )
    return rows[0] if rows else None


def _as_utc(value: datetime) -> datetime:
    """SQLite hands back naive datetimes; stored timestamps are always UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _optional_str(value: object) -> str | None:
    return None if value is None else str(value)


def _optional_bool(value: object) -> bool | None:
    return None if value is None else bool(value)


def _optional_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _derive(row: BrokerConnection, now: datetime) -> str:
    status = row.status
    if (
        status == STATUS_CONNECTED
        and row.last_verified_at is not None
        and _as_utc(now) - _as_utc(row.last_verified_at) > FRESHNESS
    ):
        return STATUS_STALE
    return status


def _view(row: BrokerConnection, now: datetime) -> ConnectionView:
    metadata = dict(row.metadata_json or {})
    spec = venues.VENUES.get(row.provider)
    stored = metadata.get("balances")
    balances = tuple(
        {str(key): str(value) for key, value in balance.items()}
        for balance in (stored if isinstance(stored, list) else [])
        if isinstance(balance, dict)
    )
    return ConnectionView(
        venue=row.provider,
        title=str(metadata.get("title") or (spec.title if spec else row.provider)),
        division=str(metadata.get("division") or (spec.division.value if spec else "")),
        environment=row.environment,
        label=row.label,
        connection_id=row.id,
        status=_derive(row, now),
        credential_hint=str(metadata.get("credential_hint") or ""),
        divisions=tuple(item.value for item in spec.market_divisions) if spec else (),
        account_id=_optional_str(metadata.get("account_id")),
        trading_account_id=_optional_int(metadata.get("trading_account_id")),
        currency=_optional_str(metadata.get("currency")),
        account_details=(
            dict(metadata["account_details"])
            if isinstance(metadata.get("account_details"), dict)
            else {}
        ),
        balances=balances,
        can_trade=bool(metadata.get("can_trade", False)),
        can_withdraw=bool(metadata.get("can_withdraw", False)),
        is_virtual=_optional_bool(metadata.get("is_virtual")),
        last_verified_at=None if row.last_verified_at is None else _as_utc(row.last_verified_at),
        last_error=_optional_str(metadata.get("last_error")),
        keyless_market_data=bool(spec.keyless_market_data) if spec else False,
        notes=spec.notes if spec else "",
        permission=str(metadata.get("permission") or "READ_ONLY"),
        category=spec.group if spec else "",
        supports_orders=bool(spec.supports_orders) if spec else False,
        implemented=bool(spec.implemented) if spec else False,
        blocker=spec.blocker if spec else "",

    )


def connect(
    session: Session,
    *,
    user_id: int,
    venue: str,
    credentials: Mapping[str, str],
    environment: str = "live",
    permission: str = "READ_ONLY",
    label: str = "",
    actor: str = "accounts.connections",
    now: datetime | None = None,
) -> ConnectionView:
    """Store a user's credentials, encrypted, and mark the connection unverified.

    ``permission`` records what the user says this credential may do. It is stored as a
    claim, not as a capability: the venue's own answer during verification decides what
    is actually permitted, and withdrawal is never among the options.
    """
    moment = now or datetime.now(UTC)
    spec = venues.spec_for(venue)
    if not spec.implemented:
        raise ConnectionError(
            "venue_not_available",
            f"{spec.title} cannot be connected yet: {spec.blocker or 'no adapter is implemented'}",
        )
    if permission not in venues.PERMISSION_MODES:
        raise ConnectionError(
            "permission_not_supported",
            f"{permission} is not one of {', '.join(venues.PERMISSION_MODES)}",
        )
    if environment not in spec.environments:
        raise ConnectionError("environment_not_supported", f"{venue} has no {environment} environment")
    cleaned = _clean(credentials, spec)
    name = _clean_label(label)

    row = _row(session, user_id, venue, environment, name)
    if row is None:
        row = BrokerConnection(user_id=user_id, provider=venue, environment=environment, label=name)
        session.add(row)
    row.encrypted_credentials = encrypt_token(json.dumps(cleaned, sort_keys=True))
    row.status = STATUS_CONFIGURED
    row.last_verified_at = None
    row.metadata_json = {
        "title": spec.title,
        "division": spec.division.value,
        "credential_hint": _hint(cleaned, spec),
        "permission": permission,
        "last_error": None,
    }
    row.updated_at = moment
    session.commit()
    session.refresh(row)
    record_audit(
        action="connection.configured",
        actor_user_id=user_id,
        resource_type="broker_connection",
        resource_id=row.id,
        detail={"venue": venue, "environment": environment, "label": name, "actor": actor},
        db=session,
    )
    return _view(row, moment)


def verify(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str = "live",
    label: str = "",
    connection_id: int | None = None,
    base_url: str | None = None,
    actor: str = "accounts.connections",
    now: datetime | None = None,
) -> ConnectionView:
    """Call the venue with the stored credential and record what it answered.

    The returned view is the outcome: ``connected`` with the venue's balances, or
    ``revoked`` / ``degraded`` with the reason. A failed verification is not an exception
    the caller has to guess at.
    """
    moment = now or datetime.now(UTC)
    spec = venues.spec_for(venue)
    row = _row(
        session, user_id, venue, environment, _clean_label(label), connection_id=connection_id
    )
    if row is None or not row.encrypted_credentials:
        raise ConnectionError("connection_missing", f"no {venue} credentials are stored")

    credentials = json.loads(decrypt_token(row.encrypted_credentials))
    client = venues.client_for(venue, base_url, environment=environment)
    metadata = dict(row.metadata_json or {})
    metadata["title"] = spec.title
    metadata["division"] = spec.division.value

    try:
        account = client.fetch_account(credentials)
    except venues.VenueAuthError as exc:
        row.status = STATUS_REVOKED
        metadata["last_error"] = exc.message
        # A rejected credential cannot continue presenting an earlier account snapshot.
        for key in (
            "account_id",
            "currency",
            "balances",
            "account_details",
            "can_trade",
            "can_withdraw",
            "is_virtual",
            "observed_at",
        ):
            metadata.pop(key, None)
        row.metadata_json = metadata
        session.commit()
        record_audit(
            action="connection.rejected",
            actor_user_id=user_id,
            resource_type="broker_connection",
            resource_id=row.id,
            outcome="failure",
            detail={"venue": venue, "reason": exc.message[:200]},
            db=session,
        )
        session.refresh(row)
        return _view(row, moment)
    except venues.VenuePermissionError as exc:
        row.status = STATUS_INSUFFICIENT
        metadata["last_error"] = exc.message
        # Permission loss invalidates the cached account snapshot just like revocation.
        for key in (
            "account_id",
            "currency",
            "balances",
            "account_details",
            "can_trade",
            "can_withdraw",
            "is_virtual",
            "observed_at",
        ):
            metadata.pop(key, None)
        row.metadata_json = metadata
        session.commit()
        record_audit(
            action="connection.permission_missing",
            actor_user_id=user_id,
            resource_type="broker_connection",
            resource_id=row.id,
            outcome="failure",
            detail={"venue": venue, "reason": exc.message[:200]},
            db=session,
        )
        session.refresh(row)
        return _view(row, moment)
    except venues.VenueError as exc:
        row.status = STATUS_DEGRADED
        metadata["last_error"] = exc.message
        # A failed refresh must not leave old balances or margin metrics looking current.
        for key in (
            "account_id",
            "currency",
            "balances",
            "account_details",
            "can_trade",
            "can_withdraw",
            "is_virtual",
            "observed_at",
        ):
            metadata.pop(key, None)
        row.metadata_json = metadata
        session.commit()
        record_audit(
            action="connection.degraded",
            actor_user_id=user_id,
            resource_type="broker_connection",
            resource_id=row.id,
            outcome="failure",
            detail={"venue": venue, "reason": exc.message[:200]},
            db=session,
        )
        session.refresh(row)
        return _view(row, moment)

    row.status = STATUS_CONNECTED
    row.last_verified_at = moment
    if account.is_virtual is not None and account.is_virtual != (environment in {"demo", "sandbox"}):
        row.status = STATUS_DEGRADED
        for key in ("account_id", "currency", "balances", "account_details", "can_trade", "can_withdraw", "is_virtual"):
            metadata.pop(key, None)
        metadata["last_error"] = "provider account environment does not match the selected demo/live connection"
        row.metadata_json = metadata
        session.commit()
        record_audit(
            action="connection.environment_mismatch",
            actor_user_id=user_id,
            resource_type="broker_connection",
            resource_id=row.id,
            outcome="failure",
            detail={"venue": venue, "environment": environment},
            db=session,
        )
        session.refresh(row)
        return _view(row, moment)

    trading_account = session.scalar(
        select(TradingAccount).where(
            TradingAccount.user_id == user_id,
            TradingAccount.connection_id == row.id,
        )
    )
    account_type = "DEMO" if account.is_virtual is True or environment in {"demo", "sandbox"} else "LIVE"
    verified_login_id = str(account.account_id)[:128]
    if trading_account is not None and (
        trading_account.login_id != verified_login_id or trading_account.account_type != account_type
    ):
        row.status = STATUS_DEGRADED
        for key in ("account_id", "currency", "balances", "account_details", "can_trade", "can_withdraw", "is_virtual"):
            metadata.pop(key, None)
        metadata["last_error"] = (
            "provider account identity changed; create a new connection instead of rebinding existing orders"
        )
        row.metadata_json = metadata
        session.commit()
        record_audit(
            action="connection.identity_changed",
            actor_user_id=user_id,
            resource_type="broker_connection",
            resource_id=row.id,
            outcome="failure",
            detail={"venue": venue, "previous_account_id": trading_account.login_id},
            db=session,
        )
        session.refresh(row)
        return _view(row, moment)
    if trading_account is None:
        trading_account = TradingAccount(
            user_id=user_id,
            connection_id=row.id,
            account_type=account_type,
            login_id=verified_login_id,
            currency=str(account.currency or "USD"),
            encrypted_token="",
        )
        session.add(trading_account)
        session.flush()
    else:
        trading_account.currency = str(account.currency or trading_account.currency or "USD")
    metadata["trading_account_id"] = trading_account.id
    metadata.update(
        {
            "account_id": account.account_id,
            "currency": account.currency,
            "balances": [balance.as_dict() for balance in account.balances],
            "account_details": dict(account.details),
            "can_trade": account.can_trade,
            "can_withdraw": account.can_withdraw,
            "is_virtual": account.is_virtual,
            "observed_at": account.observed_at.isoformat(),
            "last_error": None,
        }
    )
    row.metadata_json = metadata
    session.commit()
    record_audit(
        action="connection.verified",
        actor_user_id=user_id,
        resource_type="broker_connection",
        resource_id=row.id,
        detail={
            "venue": venue,
            "environment": environment,
            "account_id": account.account_id,
            "assets": [balance.asset for balance in account.balances],
            "actor": actor,
        },
        db=session,
    )
    session.refresh(row)
    return _view(row, moment)



def _read_provider_rows(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str,
    connection_id: int,
    reader_name: str,
    result_key: str,
    reader_args: tuple[object, ...] = (),
) -> dict[str, object]:
    """Read provider-owned state through one fresh, explicitly selected connection."""
    row = session.get(BrokerConnection, connection_id)
    if (
        row is None
        or row.user_id != user_id
        or row.provider != venue
        or row.environment != environment
    ):
        raise ConnectionError("connection_not_found", "no matching owned provider connection")
    if row.status != STATUS_CONNECTED or not row.encrypted_credentials:
        raise ConnectionError(
            "connection_not_verified",
            "verify the selected provider connection before reading it",
        )
    verified_at = row.last_verified_at
    if verified_at is None:
        raise ConnectionError(
            "connection_not_verified",
            "the selected provider connection has no verification time",
        )
    if verified_at.tzinfo is None:
        verified_at = verified_at.replace(tzinfo=UTC)
    age = datetime.now(UTC) - verified_at
    if age < -timedelta(seconds=60) or age > POSITION_FRESHNESS:
        raise ConnectionError(
            "connection_stale",
            "the selected provider connection verification is stale for live position/order reads",
        )
    try:
        credentials = json.loads(decrypt_token(row.encrypted_credentials))
    except Exception as exc:  # noqa: BLE001 - never expose ciphertext or credential material
        raise ConnectionError("credential_unreadable", "the selected provider credential cannot be decrypted") from exc
    if not isinstance(credentials, dict):
        raise ConnectionError("credential_unreadable", "the selected provider credential is not a mapping")
    spec = venues.VENUES.get(venue)
    if spec is None:
        raise ConnectionError(
            "provider_not_found",
            "the requested provider is not in the authoritative venue catalogue",
        )
    if not spec.implemented:
        raise ConnectionError(
            "capability_not_implemented",
            spec.blocker or "this provider has no account reader implemented",
        )
    try:
        client = venues.client_for(venue, environment=environment)
    except venues.VenueError as exc:
        raise ConnectionError("provider_unavailable", exc.message) from exc
    reader = getattr(client, reader_name, None)
    if not callable(reader):
        raise ConnectionError(
            "capability_not_implemented",
            f"{venue} does not currently expose {result_key} through an implemented account reader",
        )
    try:
        values = reader(
            {str(key): str(value) for key, value in credentials.items()},
            *reader_args,
        )
    except venues.VenueError as exc:
        raise ConnectionError("provider_unavailable", exc.message) from exc
    if isinstance(values, dict):
        items = [values]
    elif isinstance(values, (list, tuple)):
        items = list(values)
    else:
        raise ConnectionError("provider_response_invalid", "provider returned an invalid account snapshot")
    rows = [
        {
            str(key): str(value) if isinstance(value, Decimal) else value
            for key, value in item.items()
        }
        for item in items
        if isinstance(item, dict)
    ]
    if result_key == "quote" and not rows:
        raise ConnectionError("provider_response_invalid", "provider returned no quote data")
    payload: object = rows[0] if result_key == "quote" else rows
    return {
        "venue": venue,
        "environment": environment,
        "connection_id": connection_id,
        "observed_at": datetime.now(UTC).isoformat(),
        result_key: payload,
    }


def read_positions(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str,
    connection_id: int,
) -> dict[str, object]:
    return _read_provider_rows(
        session,
        user_id=user_id,
        venue=venue,
        environment=environment,
        connection_id=connection_id,
        reader_name="fetch_positions",
        result_key="positions",
    )


def read_quote(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str,
    connection_id: int,
    symbol: str,
) -> dict[str, object]:
    if not symbol or len(symbol) > 64:
        raise ConnectionError("invalid_symbol", "symbol must contain 1 to 64 characters")
    return _read_provider_rows(
        session,
        user_id=user_id,
        venue=venue,
        environment=environment,
        connection_id=connection_id,
        reader_name="fetch_quote",
        result_key="quote",
        reader_args=(symbol,),
    )


def read_funding_history(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str,
    connection_id: int,
) -> dict[str, object]:
    return _read_provider_rows(
        session,
        user_id=user_id,
        venue=venue,
        environment=environment,
        connection_id=connection_id,
        reader_name="fetch_funding_history",
        result_key="funding_history",
    )


def read_pending_orders(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str,
    connection_id: int,
) -> dict[str, object]:
    return _read_provider_rows(
        session,
        user_id=user_id,
        venue=venue,
        environment=environment,
        connection_id=connection_id,
        reader_name="fetch_orders",
        result_key="pending_orders",
    )


def disconnect(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str = "live",
    label: str = "",
    connection_id: int | None = None,
    actor: str = "accounts.connections",
    now: datetime | None = None,
) -> ConnectionView:
    """Forget a credential. The ciphertext is removed, not just hidden."""
    moment = now or datetime.now(UTC)
    row = _row(
        session, user_id, venue, environment, _clean_label(label), connection_id=connection_id
    )
    if row is None:
        raise ConnectionError("connection_missing", f"no {venue} connection exists")
    row.encrypted_credentials = None
    row.status = STATUS_DISCONNECTED
    row.last_verified_at = None
    metadata = dict(row.metadata_json or {})
    for key in (
        "account_id",
        "currency",
        "balances",
        "account_details",
        "can_trade",
        "can_withdraw",
        "is_virtual",
        "last_error",
    ):
        metadata.pop(key, None)
    row.metadata_json = metadata
    row.updated_at = moment
    session.commit()
    record_audit(
        action="connection.disconnected",
        actor_user_id=user_id,
        resource_type="broker_connection",
        resource_id=row.id,
        detail={"venue": venue, "environment": environment, "label": row.label, "actor": actor},
        db=session,
    )
    session.refresh(row)
    return _view(row, moment)


def list_connections(session: Session, *, user_id: int, now: datetime | None = None) -> list[ConnectionView]:
    moment = now or datetime.now(UTC)
    rows = session.scalars(
        select(BrokerConnection)
        .where(BrokerConnection.user_id == user_id)
        .order_by(BrokerConnection.provider, BrokerConnection.environment)
    )
    return [_view(row, moment) for row in rows]


def funded_capital(session: Session, *, user_id: int, now: datetime | None = None) -> FundingReport:
    """The money a user has at verified venues, per asset.

    Only connections that are ``connected`` and inside the freshness window count. A
    stale balance is a historical fact, not available capital.
    """
    moment = now or datetime.now(UTC)
    views = list_connections(session, user_id=user_id, now=moment)
    totals: dict[str, Decimal] = {}
    sources: dict[str, set[str]] = {}
    verified = 0
    for view in views:
        if not view.verified:
            continue
        verified += 1
        for balance in view.balances:
            asset = str(balance.get("asset", ""))
            try:
                amount = Decimal(str(balance.get("free", "0"))) + Decimal(str(balance.get("locked", "0")))
            except Exception:  # noqa: BLE001 - a malformed stored balance is not capital
                continue
            if not asset or amount == 0:
                continue
            totals[asset] = totals.get(asset, Decimal("0")) + amount
            sources.setdefault(asset, set()).add(view.venue)
    ordered = tuple(
        AssetTotal(asset=asset, amount=amount, venues=tuple(sorted(sources[asset])))
        for asset, amount in sorted(totals.items())
    )
    return FundingReport(
        verified_connections=verified,
        unverified_connections=len(views) - verified,
        totals=ordered,
        as_of=moment,
        note=(
            "Assets are reported separately. Summing them needs an exchange rate with a "
            "source and a timestamp, and this report does not invent one."
        ),
    )


def _audit_credential(
    session: Session,
    *,
    user_id: int,
    connection_id: int | None,
    venue: str,
    environment: str,
    action: str,
    outcome: str = "success",
    detail: str = "",
) -> None:
    """Record a credential lifecycle event. The detail is a reason, never a secret."""
    session.add(
        CredentialAudit(
            user_id=user_id,
            connection_id=connection_id,
            venue=venue,
            environment=environment,
            action=action,
            outcome=outcome,
            detail=detail[:200],
        )
    )
    session.commit()
    record_audit(
        action=f"credential.{action}",
        actor_user_id=user_id,
        resource_type="broker_connection",
        resource_id=connection_id,
        outcome=outcome,
        detail={"venue": venue, "environment": environment, "reason": detail[:200]},
        db=session,
    )


def rotate(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str = "live",
    label: str = "",
    credentials: Mapping[str, str],
    connection_id: int | None = None,
) -> ConnectionView:
    """Replace a stored credential with a new one, through the same encryption service.

    The row keeps its identity so history and health stay attached; it returns to `configured_unverified` because a new
    secret has not been proven against the venue yet.
    """
    spec = venues.spec_for(venue)
    cleaned = _clean(credentials, spec)
    missing = [field.name for field in spec.credential_fields if field.name not in cleaned]
    if missing:
        raise ConnectionError("credentials_incomplete", f"missing {', '.join(missing)}")
    row = _row(
        session, user_id, venue, environment, _clean_label(label), connection_id=connection_id
    )
    if row is None:
        raise ConnectionError("connection_missing", f"no {venue} connection is stored")
    row.encrypted_credentials = encrypt_token(json.dumps(cleaned, sort_keys=True))
    row.status = STATUS_CONFIGURED
    row.last_verified_at = None
    metadata = dict(row.metadata_json or {})
    metadata.pop("last_error", None)
    row.metadata_json = metadata
    session.commit()
    _audit_credential(
        session,
        user_id=user_id,
        connection_id=row.id,
        venue=venue,
        environment=environment,
        action="rotated",
        detail=f"{len(cleaned)} fields replaced",
    )
    return _view(row, datetime.now(UTC))


def credential_history(
    session: Session, *, user_id: int, venue: str, environment: str = "live"
) -> list[dict[str, object]]:
    """Lifecycle events for one connection, newest first. Contains no secret material."""
    rows = session.execute(
        select(CredentialAudit)
        .where(
            CredentialAudit.user_id == user_id,
            CredentialAudit.venue == venue,
            CredentialAudit.environment == environment,
        )
        .order_by(CredentialAudit.id.desc())
        .limit(50)
    ).scalars()
    return [
        {
            "action": row.action,
            "outcome": row.outcome,
            "detail": row.detail,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
