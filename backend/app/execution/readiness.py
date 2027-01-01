"""Live readiness: seven states, resolved from evidence, never from a checkbox.

The ladder is deliberately narrow. Each rung needs the one below it, and the top rung needs a stored activation that the
account owner set explicitly. `LIVE_BLOCKED` carries the reason so an operator can act on it instead of guessing.
"""

from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts import health as connection_health
from app.accounts import venues
from app.config import settings
from app.execution.contracts import ExecutionCapability
from app.execution.providers import build_live_adapter, live_adapter_available
from app.models import BrokerConnection, LiveActivation, TradingAccount

LIVE_CAPABLE = "LIVE_CAPABLE"
LIVE_CONFIGURED = "LIVE_CONFIGURED"
LIVE_VERIFIED = "LIVE_VERIFIED"
LIVE_READY = "LIVE_READY"
LIVE_ACTIVE = "LIVE_ACTIVE"
LIVE_DEGRADED = "LIVE_DEGRADED"
LIVE_BLOCKED = "LIVE_BLOCKED"

STATES = (
    LIVE_CAPABLE,
    LIVE_CONFIGURED,
    LIVE_VERIFIED,
    LIVE_READY,
    LIVE_ACTIVE,
    LIVE_DEGRADED,
    LIVE_BLOCKED,
)

#: A credential that may not trade cannot make an account live, whatever the adapter supports.
TRADING_PERMISSIONS = ("READ_TRADE", "FULL_TRADING")

_HEALTHY = {connection_health.CONNECTED}


def _connections(session: Session, user_id: int, venue: str, environment: str) -> list[BrokerConnection]:
    """Return every matching connection; never silently choose the first of several accounts."""
    return list(
        session.scalars(
            select(BrokerConnection)
            .where(
                BrokerConnection.user_id == user_id,
                BrokerConnection.provider == venue,
                BrokerConnection.environment == environment,
            )
            .order_by(BrokerConnection.id)
        )
    )


def _activation(
    session: Session, user_id: int, venue: str, environment: str, connection_id: int
) -> LiveActivation | None:
    return session.execute(
        select(LiveActivation).where(
            LiveActivation.user_id == user_id,
            LiveActivation.venue == venue,
            LiveActivation.environment == environment,
            LiveActivation.connection_id == connection_id,
        )
    ).scalar_one_or_none()


def _terminal_bridge_configured(environment: str) -> bool:
    url = (
        settings.mt5_demo_bridge_url
        if environment == "demo"
        else settings.mt5_live_bridge_url
    )
    secret = settings.mt5_bridge_secret
    if not url or not secret or len(secret) < 32:
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        return False
    try:
        _ = parsed.port
    except ValueError:
        return False
    return parsed.scheme == "https" or parsed.hostname in {"localhost", "127.0.0.1", "::1"}


def evaluate(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str = "live",
    connection_id: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Resolve the highest state this account has actually earned, with every gate reported."""
    moment = now or datetime.now(UTC)
    spec = venues.spec_for(venue)
    matching_connections = _connections(session, user_id, venue, environment)
    row = (
        next((item for item in matching_connections if item.id == connection_id), None)
        if connection_id is not None
        else matching_connections[0]
        if len(matching_connections) == 1
        else None
    )
    # A missing connection is not an unambiguous selection. Require one exact owned row even when the provider has zero matches.
    selection_valid = row is not None
    permission = "READ_ONLY"
    if row is not None and row.metadata_json:
        permission = str(row.metadata_json.get("permission") or "READ_ONLY")

    health_view = (
        connection_health.current(
            session,
            user_id=user_id,
            venue=venue,
            environment=environment,
            connection_id=row.id if row is not None else None,
        )
        or {}
    )
    activation = _activation(session, user_id, venue, environment, row.id) if row is not None else None
    trading_account = (
        session.execute(
            select(TradingAccount).where(
                TradingAccount.user_id == user_id,
                TradingAccount.connection_id == row.id,
            )
        ).scalar_one_or_none()
        if row is not None
        else None
    )

    adapter_claims: list[str] = []
    adapter_error = ""
    if row is not None and row.encrypted_credentials and live_adapter_available(venue):
        try:
            scoped_adapter = build_live_adapter(
                session,
                user_id=user_id,
                venue=venue,
                environment=environment,
                connection_id=row.id,
            )
            adapter_claims = sorted(claim.capability.value for claim in scoped_adapter.capabilities())
        except Exception as exc:  # noqa: BLE001 - an unavailable adapter must fail closed
            adapter_error = type(exc).__name__

    gates: dict[str, dict[str, Any]] = {
        "connection_selection_unambiguous": {
            "passed": selection_valid,
            "detail": (
                "no connection stored yet"
                if not matching_connections
                else "exactly one connection is available"
                if len(matching_connections) == 1
                else f"{len(matching_connections)} connections share this provider/environment; supply a valid connection_id"
            ),
        },
        "provider_implemented": {
            "passed": bool(spec.implemented and spec.supports_orders),
            "detail": "the venue declares order support"
            if spec.supports_orders
            else spec.blocker or "orders unsupported",
        },
        "deployment_allows_live": {
            "passed": bool(settings.live_trading_enabled),
            "detail": "LIVE_TRADING_ENABLED is true in this deployment"
            if settings.live_trading_enabled
            else "LIVE_TRADING_ENABLED is false, so no live order can be placed by any account",
        },
        "adapter_registered": {
            "passed": live_adapter_available(venue),
            "detail": (
                "an account-scoped provider adapter can be built for the selected connection"
                if live_adapter_available(venue)
                else "no provider-specific account-scoped execution adapter is implemented"
            ),
        },
        "terminal_bridge_configured": {
            "passed": venue != "mt5" or _terminal_bridge_configured(environment),
            "detail": (
                "MT5 bridge URL uses HTTPS (or loopback HTTP) and a 32+ character HMAC secret is configured"
                if venue != "mt5" or _terminal_bridge_configured(environment)
                else "configure a secure environment-specific MT5 bridge URL and a 32+ character MT5_BRIDGE_SECRET"
            ),
        },
        "trading_account_mapped": {
            "passed": trading_account is not None,
            "detail": (
                f"TradingAccount {trading_account.id} is bound to this exact BrokerConnection"
                if trading_account is not None
                else "verify this connection to create its owner-scoped TradingAccount"
            ),
        },
        "connection_status_healthy": {
            "passed": row is not None and row.status == "connected",
            "detail": f"stored connection status is {row.status if row is not None else 'MISSING'}",
        },
        "credentials_stored": {
            "passed": row is not None and bool(row.encrypted_credentials),
            "detail": "encrypted credential present"
            if row is not None and row.encrypted_credentials
            else "no credential stored",
        },
        "trading_permission": {
            "passed": permission in TRADING_PERMISSIONS and bool(
                row is not None and row.metadata_json and row.metadata_json.get("can_trade") is True
            ),
            "detail": (
                f"connection permission is {permission}; provider reports can_trade="
                f"{bool(row is not None and row.metadata_json and row.metadata_json.get('can_trade') is True)}"
            ),
        },
        "authentication_verified": {
            "passed": (
                row is not None
                and row.status == "connected"
                and health_view.get("status") in _HEALTHY
                and not health_view.get("stale", True)
            ),
            "detail": (
                f"connection={row.status if row is not None else 'MISSING'}; "
                f"health={health_view.get('status', 'UNKNOWN')}"
            ),
        },
        "order_submission_verified": {
            "passed": ExecutionCapability.VERIFIED_ORDER_SUBMISSION.value in adapter_claims,
            "detail": (
                "the selected connection's adapter has verified order-submission evidence"
                if ExecutionCapability.VERIFIED_ORDER_SUBMISSION.value in adapter_claims
                else f"selected account adapter has no verified submission claim{': ' + adapter_error if adapter_error else ''}"
            ),
        },
        "activation_stored": {
            "passed": bool(activation and activation.active),
            "detail": "the account owner has activated live trading"
            if activation and activation.active
            else "live trading is not activated for this account",
        },
    }

    state: str
    if (
        (bool(matching_connections) and not gates["connection_selection_unambiguous"]["passed"])
        or not gates["provider_implemented"]["passed"]
        or not gates["adapter_registered"]["passed"]
        or not gates["terminal_bridge_configured"]["passed"]
        or not gates["deployment_allows_live"]["passed"]
    ):
        state = LIVE_BLOCKED
    elif row is not None and row.status in {"degraded", "revoked", "disconnected"}:
        state = LIVE_DEGRADED
    elif (
        not gates["credentials_stored"]["passed"]
        or not gates["trading_permission"]["passed"]
        or not gates["trading_account_mapped"]["passed"]
    ):
        state = LIVE_CAPABLE
    elif not gates["authentication_verified"]["passed"]:
        state = (
            LIVE_DEGRADED
            if health_view.get("status") in {connection_health.CONNECTED, connection_health.DEGRADED}
            and health_view.get("stale")
            else (
                LIVE_CONFIGURED
                if health_view.get("status") in {None, connection_health.UNKNOWN}
                else LIVE_DEGRADED
            )
        )
    elif not gates["order_submission_verified"]["passed"]:
        state = LIVE_VERIFIED
    elif not gates["activation_stored"]["passed"]:
        state = LIVE_READY
    else:
        state = LIVE_ACTIVE

    failing = [name for name, gate in gates.items() if not gate["passed"]]
    return {
        "venue": venue,
        "environment": environment,
        "connection_id": row.id if row is not None else None,
        "trading_account_id": trading_account.id if trading_account is not None else None,
        "matching_connections": len(matching_connections),
        "state": state,
        "states_model": list(STATES),
        "gates": gates,
        "blocking_gates": failing,
        "health": health_view,
        "capabilities": adapter_claims,
        "activation": {
            "active": bool(activation and activation.active),
            "activated_at": activation.activated_at.isoformat()
            if activation and activation.activated_at
            else None,
        },
        "note": (
            "Live orders are refused unless deployment, adapter, credential permission, authenticated health, verified "
            "order submission and an explicit per-account activation all hold. Nothing here is inferred from the "
            "presence of an API key."
        ),
        "evaluated_at": moment.isoformat(),
    }
