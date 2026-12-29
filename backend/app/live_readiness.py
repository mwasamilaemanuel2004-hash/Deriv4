"""Live readiness for one connection: every gate, in one answer, with the exact blocker.

The desk already had a deployment readiness list (`app/live_setup.py`). This is the per-account version: given a
connection, what still stands between it and a real-money order? It reads existing state only — settings, the
connection row, provider capabilities — and never changes anything.

`ready` is true only when no check is `block`. `DATA_REQUIRED` and `warn` never block, but they stay visible:
a live account without fee accounting is not "ready", it is "ready with unmeasured costs", and saying so is the
point of the list.
"""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import capabilities
from app.config import settings
from app.connections import AUTH_EXPIRED, HEALTHY, REJECTED, UNREACHABLE, UNVERIFIED, connection_health
from app.models import AgentSettings, OrderAudit, VenueConnection
from app.providers import provider_by_id

PASS = "pass"
WARN = "warn"
BLOCK = "block"
DATA_REQUIRED = "data_required"

STATUSES = (PASS, WARN, BLOCK, DATA_REQUIRED)


def _check(check_id: str, label: str, status: str, detail: str) -> dict:
    return {"id": check_id, "label": label, "status": status, "detail": detail}


def _live_enabled_for(provider_id: str) -> bool:
    listed = {item.strip() for item in (settings.venue_live_enabled or "").split(",") if item.strip()}
    return "*" in listed or provider_id in listed


def _capability(provider_id: str, name: str) -> str:
    return next(row.status for row in capabilities.matrix(provider_id) if row.capability == name)


def evaluate(db: Session, user_id: int, connection: VenueConnection) -> dict:
    """The 22 checks, in the order an operator would walk them."""
    spec = provider_by_id(connection.provider_id)
    health = connection_health(connection)
    agent = db.scalar(select(AgentSettings).where(AgentSettings.user_id == user_id))
    checks: list[dict] = []

    checks.append(
        _check(
            "ownership",
            "Account ownership",
            PASS,
            f"Connection {connection.id} belongs to user {user_id}.",
        )
    )

    if health["health"] == AUTH_EXPIRED:
        checks.append(_check("authentication", "Authentication", BLOCK, "The provider rejected the credential."))
    elif health["health"] == UNVERIFIED:
        checks.append(
            _check("authentication", "Authentication", BLOCK, "The credential has never been validated.")
        )
    elif health["health"] in (UNREACHABLE, REJECTED):
        checks.append(
            _check("authentication", "Authentication", BLOCK, f"Provider unreachable or rejecting: {health['health']}.")
        )
    else:
        checks.append(_check("authentication", "Authentication", PASS, f"Observed health: {health['health']}."))

    checks.append(
        _check(
            "credential_validity",
            "Credential validity",
            PASS if connection.validation_status == "validated" else BLOCK,
            f"validation_status={connection.validation_status}.",
        )
    )
    checks.append(
        _check(
            "environment",
            "Live environment",
            PASS if connection.environment == "live" else BLOCK,
            f"environment={connection.environment}.",
        )
    )
    checks.append(
        _check(
            "live_permission",
            "Explicit live permission",
            PASS if connection.permission_mode == "LIVE_TRADING" else BLOCK,
            f"permission_mode={connection.permission_mode}.",
        )
    )
    checks.append(
        _check(
            "account_status",
            "Account status",
            PASS if connection.connection_status == "connected" else BLOCK,
            f"connection_status={connection.connection_status}.",
        )
    )

    balance = connection.last_balance or {}
    checks.append(
        _check(
            "account_balance",
            "Account balance",
            PASS if balance else DATA_REQUIRED,
            f"last observed balance: {balance}" if balance else "No balance has been read from the provider yet.",
        )
    )

    instruments = _capability(connection.provider_id, "instruments")
    metadata_ok = instruments in (capabilities.IMPLEMENTED, capabilities.TESTED)
    checks.append(
        _check(
            "instrument_metadata",
            "Instrument metadata",
            PASS if metadata_ok else BLOCK,
            f"capability instruments={instruments}.",
        )
    )
    checks.append(
        _check(
            "order_precision",
            "Order precision and step size",
            PASS if metadata_ok else BLOCK,
            "Tick size and step size come from instrument metadata."
            if metadata_ok
            else "Without instrument metadata an order can be rejected for precision, so this blocks.",
        )
    )
    checks.append(
        _check(
            "min_notional",
            "Minimum notional",
            PASS if metadata_ok else BLOCK,
            "Minimum notional is read from instrument metadata."
            if metadata_ok
            else "Minimum notional is unknown; a valid-looking order may be below it.",
        )
    )
    checks.append(
        _check(
            "market_availability",
            "Market availability",
            DATA_REQUIRED,
            "Market open/closed is not tracked per instrument in this repository.",
        )
    )
    checks.append(
        _check(
            "spread",
            "Spread",
            DATA_REQUIRED,
            "No stored spread snapshot for this connection; the gateway cannot compare spread to a limit.",
        )
    )
    fees = _capability(connection.provider_id, "fees")
    checks.append(
        _check(
            "fees",
            "Fee accounting",
            PASS if fees in (capabilities.IMPLEMENTED, capabilities.TESTED) else WARN,
            f"capability fees={fees}; live P&L without fees is overstated.",
        )
    )
    checks.append(
        _check(
            "slippage",
            "Slippage assumptions",
            WARN,
            "Slippage is measured after the fact by reconciliation, not assumed before submission.",
        )
    )
    checks.append(
        _check(
            "max_order_notional",
            "Maximum order notional",
            PASS,
            "Per-order stake caps and exposure limits are enforced by the execution gateway.",
        )
    )
    open_orders = db.scalar(
        select(OrderAudit.id).where(OrderAudit.user_id == user_id, OrderAudit.outcome == "submitted").limit(1)
    )
    checks.append(
        _check(
            "portfolio_exposure",
            "Portfolio exposure",
            WARN if open_orders else PASS,
            "An order is still open at the venue; reconcile before adding exposure."
            if open_orders
            else "No unreconciled submitted order for this user.",
        )
    )
    checks.append(
        _check(
            "daily_loss_stop",
            "Daily loss stop",
            PASS if agent and agent.daily_loss_limit is not None else BLOCK,
            f"daily_loss_limit={agent.daily_loss_limit if agent else None}.",
        )
    )
    checks.append(
        _check(
            "daily_profit_target",
            "Daily profit target",
            PASS if agent and agent.daily_profit_target is not None else WARN,
            f"daily_profit_target={agent.daily_profit_target if agent else None}.",
        )
    )
    checks.append(
        _check(
            "provider_health",
            "Provider health",
            PASS if health["health"] == HEALTHY else BLOCK,
            f"Observed health: {health['health']} ({health.get('detail', 'no detail recorded')}).",
        )
    )
    reconciliation = _capability(connection.provider_id, "reconciliation")
    checks.append(
        _check(
            "reconciliation",
            "Reconciliation capability",
            PASS if reconciliation in (capabilities.IMPLEMENTED, capabilities.TESTED) else BLOCK,
            f"capability reconciliation={reconciliation}.",
        )
    )
    gateway_ok = bool(settings.venue_orders_enabled) and _live_enabled_for(connection.provider_id)
    checks.append(
        _check(
            "execution_gateway",
            "Execution gateway",
            PASS if gateway_ok else BLOCK,
            f"VENUE_ORDERS_ENABLED={settings.venue_orders_enabled}, "
            f"VENUE_LIVE_ENABLED={settings.venue_live_enabled or '(empty)'}.",
        )
    )
    checks.append(
        _check(
            "kill_switch",
            "Operator kill switch",
            PASS if not settings.execution_halted else BLOCK,
            "EXECUTION_HALT is set." if settings.execution_halted else "EXECUTION_HALT is clear.",
        )
    )

    blockers = [item for item in checks if item["status"] == BLOCK]
    return {
        "connection_id": connection.id,
        "provider_id": connection.provider_id,
        "provider_name": spec.name if spec else connection.provider_id,
        "environment": connection.environment,
        "ready": not blockers,
        "checks": checks,
        "blockers": [f"{item['id']}: {item['detail']}" for item in blockers],
        "unmeasured": [item["id"] for item in checks if item["status"] == DATA_REQUIRED],
        "warnings": [item["id"] for item in checks if item["status"] == WARN],
    }


def notional_headroom(connection: VenueConnection) -> Decimal | None:
    """What the stored balance says is available, when it says anything at all."""
    balance = connection.last_balance or {}
    for key in ("available", "free", "balance", "equity"):
        value = balance.get(key) if isinstance(balance, dict) else None
        if value is not None:
            try:
                return Decimal(str(value))
            except (ArithmeticError, ValueError):
                return None
    return None
