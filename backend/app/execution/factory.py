"""Execution gateway factory.

One gateway per process. The simulator is always registered: paper mode must work with no credentials and no network.

Live venues are registered when two things hold - the deployment sets `LIVE_TRADING_ENABLED`, and an adapter is
available for that provider. Registration is not activation: a registered adapter still has to declare
`verified_order_submission` for the router to consider a live order, and the account still needs an explicit, current
`LiveActivation`. `describe_gateway()` is the single source of truth for what this process can actually do, so no
health payload, contract check or UI has to hardcode "simulated_only".
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from app.accounts import venues
from app.config import settings
from app.execution.adapters import default_simulated_venue
from app.execution.contracts import ExecutionAdapter
from app.execution.gateway import ExecutionGateway

_LIVE_ADAPTER_FACTORIES: dict[str, Any] = {}


def register_live_adapter(provider: str, factory: Any) -> None:
    """Record how to build a live adapter for one provider. Evidence still decides whether it is routable."""
    _LIVE_ADAPTER_FACTORIES[provider] = factory


def live_adapters() -> tuple[ExecutionAdapter, ...]:
    if not settings.live_trading_enabled:
        return ()
    built: list[ExecutionAdapter] = []
    for _provider, factory in _LIVE_ADAPTER_FACTORIES.items():
        try:
            built.append(factory())
        except Exception:  # noqa: BLE001 - a broken adapter must not stop the gateway from starting
            continue
    return tuple(built)


def build_gateway() -> ExecutionGateway:
    # Server-side, not a UI or environment flag: the gateway this process serves live traffic with refuses a live
    # intent that carries no bound approval.
    return ExecutionGateway(adapters=(default_simulated_venue(), *live_adapters()), require_approval=True)


@lru_cache(maxsize=1)
def get_gateway() -> ExecutionGateway:
    return build_gateway()


def describe_gateway() -> dict[str, Any]:
    """What this process can do, computed from the same objects the gateway uses."""
    gateway = get_gateway()
    adapters = tuple(gateway.router.adapters)
    providers = [adapter.provider for adapter in adapters]
    capabilities: dict[str, list[str]] = {}
    for adapter in adapters:
        try:
            capabilities[adapter.provider] = sorted(
                claim.capability.value for claim in adapter.capabilities()
            )
        except Exception:  # noqa: BLE001 - a venue that cannot list claims claims nothing
            capabilities[adapter.provider] = []
    live = [name for name in providers if name != "simulated"]
    return {
        "mode": "multi_venue" if live else "simulated_only",
        "providers": providers,
        "live_providers": live,
        "capabilities": capabilities,
        "live_trading_enabled": bool(settings.live_trading_enabled),
        "mother_brain_routes_orders": bool(
            settings.live_trading_enabled and settings.mother_brain_live_routing
        ),
        "activation_required": True,
        "venue_catalogue": len(venues.VENUES),
    }
