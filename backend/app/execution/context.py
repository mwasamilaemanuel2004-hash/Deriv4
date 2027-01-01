"""Account context for a live execution.

The gateway used to route to whatever adapters a process happened to register. That is correct for the simulator and
wrong for a live venue: an order belongs to one user, one account, one environment and one connection. This module
resolves that context once, before an order row exists, and hands the gateway a single adapter built from the owner's
own encrypted credential.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.accounts import health as connection_health
from app.accounts import scopes, venues
from app.execution.contracts import ExecutionAdapter, ExecutionMode, VenueHealth
from app.execution.credentials import CredentialUnavailable, trading_credential
from app.execution.gateway import GatewayError
from app.execution.providers import build_live_adapter
from app.models import BrokerConnection

#: Which execution mode each connection environment may serve. A demo credential must never place a live order.
_ENVIRONMENT_MODES: dict[str, frozenset[ExecutionMode]] = {
    "live": frozenset({ExecutionMode.LIVE}),
    "demo": frozenset({ExecutionMode.PAPER, ExecutionMode.SANDBOX}),
    "sandbox": frozenset({ExecutionMode.PAPER, ExecutionMode.SANDBOX}),
}


@dataclass(frozen=True)
class AccountContext:
    """Who is trading, through which connection, in which environment."""

    user_id: int
    venue: str
    environment: str
    connection_id: int
    connection_label: str
    permission: str
    strategy_key: str
    risk_profile_ref: str = ""

    @property
    def method(self) -> str:
        methods = scopes.capabilities_for(venues.spec_for(self.venue)).methods
        return methods[0].value if methods else scopes.ConnectionMethod.MANUAL.value

    def as_public_dict(self) -> dict[str, object]:
        """Safe to persist and to return: identifiers only, never secret material."""
        return {
            "user_id": self.user_id,
            "venue": self.venue,
            "environment": self.environment,
            "connection_id": self.connection_id,
            "connection_label": self.connection_label,
            "permission": self.permission,
            "strategy_key": self.strategy_key,
            "risk_profile_ref": self.risk_profile_ref,
            "method": self.method,
        }


@dataclass(frozen=True)
class ScopedAccount:
    """The resolved context and the one adapter allowed to serve it."""

    context: AccountContext
    adapter: ExecutionAdapter


def resolve_account_context(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str = "live",
    strategy_key: str,
    label: str | None = None,
    connection_id: int | None = None,
    mode: ExecutionMode = ExecutionMode.LIVE,
    base_url: str | None = None,
):
    """Resolve the account and build its adapter, or refuse with a typed reason.

    Every refusal happens before an order row is written, so a misconfigured account has nothing to send anywhere.
    """
    spec = venues.spec_for(venue)
    if not spec.implemented:
        raise GatewayError("venue_not_implemented", f"{venue} has no connector in this repository")
    if not spec.supports_orders:
        raise GatewayError("venue_cannot_trade", f"{venue} does not accept orders")
    if not spec.execution_adapter:
        raise GatewayError(
            "execution_adapter_unavailable",
            f"{venue} has no provider-specific execution adapter wired for this connection",
        )

    allowed = _ENVIRONMENT_MODES.get(environment)
    if allowed is None:
        raise GatewayError("unknown_environment", f"unknown environment {environment}")
    if mode not in allowed:
        raise GatewayError(
            "environment_mismatch",
            f"a {environment} connection cannot serve {mode.value} execution",
        )

    try:
        credential = trading_credential(
            session,
            user_id=user_id,
            venue=venue,
            environment=environment,
            label=label,
            connection_id=connection_id,
        )
    except CredentialUnavailable as exc:
        raise GatewayError(exc.code, str(exc)) from exc

    connection = session.get(BrokerConnection, credential.connection_id)
    if connection is None or connection.user_id != user_id:
        raise GatewayError("connection_missing", "the selected owned broker connection no longer exists")
    provider_can_trade = (connection.metadata_json or {}).get("can_trade") is True
    if not provider_can_trade:
        raise GatewayError(
            "provider_trading_disabled",
            "the selected provider account has not reported trading permission; verify the connection first",
        )
    verified_at = connection.last_verified_at
    if verified_at is None:
        raise GatewayError("connection_not_verified", "verify the selected broker connection before live execution")
    if verified_at.tzinfo is None:
        verified_at = verified_at.replace(tzinfo=UTC)
    age = datetime.now(UTC) - verified_at
    if age < -timedelta(seconds=60) or age > connection_health.FRESH_FOR:
        raise GatewayError("connection_stale", "the selected broker connection verification is stale")
    if connection.status != "connected":
        raise GatewayError("connection_not_verified", "the selected broker connection is not in connected state")

    context = AccountContext(
        user_id=user_id,
        venue=venue,
        environment=environment,
        connection_id=credential.connection_id,
        connection_label=credential.label,
        permission=credential.permission,
        strategy_key=strategy_key,
    )
    adapter = build_live_adapter(
        session,
        user_id=user_id,
        venue=venue,
        environment=environment,
        label=label,
        connection_id=credential.connection_id,
        base_url=base_url,
    )
    observed = connection_health.current(
        session,
        user_id=user_id,
        venue=venue,
        environment=environment,
        connection_id=credential.connection_id,
    )
    connected = bool(
        observed
        and observed.get("status") == connection_health.CONNECTED
        and not observed.get("stale", True)
    )
    if mode in {ExecutionMode.LIVE, ExecutionMode.SANDBOX} and not connected:
        raise GatewayError(
            "connection_unverified",
            "the selected broker connection needs a fresh successful provider health probe before execution",
        )
    if hasattr(adapter, "update_health"):
        adapter.update_health(
            VenueHealth(
                connected=connected,
                reason=(
                    "selected connection has a fresh successful provider probe"
                    if connected
                    else str((observed or {}).get("failure_reason") or "selected connection health is stale or not connected")
                ),
            )
        )
    return ScopedAccount(context=context, adapter=adapter)
