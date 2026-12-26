"""Execution routing.

The router answers one question: which venue, if any, may legally accept this
order? It never guesses. A venue that has not demonstrated order submission is
rejected with a reason, a venue that cannot price the instrument is rejected, and
a simulated order is never sent to a venue that would send it somewhere real.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from app.enums import OrderType, TimeInForce
from app.execution.contracts import (
    ROUTABLE_BY_MODE,
    CostEstimate,
    ExecutionAdapter,
    ExecutionCapability,
    InstrumentRules,
    NoEligibleVenue,
    OrderIntent,
    VenueHealth,
)


@dataclass(frozen=True)
class RoutingDecision:
    provider: str
    adapter: ExecutionAdapter
    rules: InstrumentRules
    reason: str
    rejected: dict[str, str] = field(default_factory=dict)
    cost: CostEstimate | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "reason": self.reason,
            "rejected": dict(sorted(self.rejected.items())),
            "cost": None
            if self.cost is None
            else {
                "fee_bps": str(self.cost.fee_bps),
                "spread_bps": str(self.cost.spread_bps),
                "slippage_bps": str(self.cost.slippage_bps),
                "source": self.cost.source,
            },
        }


class ExecutionRouter:
    def __init__(self, adapters: tuple[ExecutionAdapter, ...]) -> None:
        self.adapters = adapters

    def route(self, intent: OrderIntent, *, health: dict[str, VenueHealth] | None = None) -> RoutingDecision:
        required = ROUTABLE_BY_MODE.get(intent.mode)
        if required is None:
            raise NoEligibleVenue(f"{intent.mode.value} mode does not route orders")
        rejected: dict[str, str] = {}
        eligible: list[tuple[ExecutionAdapter, InstrumentRules, CostEstimate | None]] = []

        for adapter in self.adapters:
            if intent.provider is not None and adapter.provider != intent.provider:
                continue
            problem = self._rejection(adapter, intent, required, health)
            if problem is not None:
                rejected[adapter.provider] = problem
                continue
            rules = adapter.instrument_rules(intent.symbol)
            if rules is None:  # narrowed by _rejection, kept for the type checker
                rejected[adapter.provider] = f"no instrument rules for {intent.symbol}"
                continue
            eligible.append((adapter, rules, self._cost(adapter, intent.symbol)))

        if not eligible:
            if intent.provider is not None and not rejected:
                rejected[intent.provider] = "provider is not registered"
            raise NoEligibleVenue("no eligible venue", rejected)

        eligible.sort(key=lambda item: (self._rank(item[2]), item[0].provider))
        adapter, rules, cost = eligible[0]
        return RoutingDecision(
            provider=adapter.provider,
            adapter=adapter,
            rules=rules,
            reason=(
                f"{adapter.provider} accepts {intent.order_type.value} for {intent.symbol} in "
                f"{intent.mode.value} mode"
            ),
            rejected=rejected,
            cost=cost,
        )

    def _rejection(
        self,
        adapter: ExecutionAdapter,
        intent: OrderIntent,
        required: frozenset[ExecutionCapability],
        health: dict[str, VenueHealth] | None,
    ) -> str | None:
        capabilities = adapter.capability_names()
        if intent.division not in adapter.divisions:
            return f"does not serve {intent.division.value}"
        if ExecutionCapability.RESTRICTED in capabilities:
            return "restricted in this jurisdiction"
        if ExecutionCapability.DISCONNECTED in capabilities:
            return "disconnected"
        if ExecutionCapability.UNAVAILABLE in capabilities:
            return "unavailable"
        if not required <= capabilities:
            missing = ", ".join(sorted(item.value for item in required - capabilities))
            return f"missing capability: {missing}"
        status = (health or {}).get(adapter.provider)
        if status is not None and not status.connected:
            return f"unhealthy: {status.reason or 'no reason given'}"
        rules = adapter.instrument_rules(intent.symbol)
        if rules is None:
            return f"no instrument rules for {intent.symbol}"
        if intent.order_type not in rules.order_types:
            return f"{intent.order_type.value} not offered for {intent.symbol}"
        if intent.time_in_force not in rules.time_in_force:
            return f"{intent.time_in_force.value} not offered for {intent.symbol}"
        if intent.reduce_only and not rules.supports_reduce_only:
            return "reduce-only not offered"
        if intent.order_type is OrderType.BRACKET and not rules.supports_bracket:
            return "bracket not offered"
        if intent.time_in_force is TimeInForce.GTD and intent.expires_at is None:
            return "GTD needs an expiry"
        return None

    @staticmethod
    def _cost(adapter: ExecutionAdapter, symbol: str) -> CostEstimate | None:
        return adapter.cost_estimate(symbol)

    @staticmethod
    def _rank(cost: CostEstimate | None) -> Decimal:
        # A venue with no estimate is not preferred over one with a published
        # cost, but it is not excluded either: the estimate is a tiebreak.
        return cost.total_bps if cost is not None else Decimal("1e6")
