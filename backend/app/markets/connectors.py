"""Connector coverage: how many independent ways to reach a market actually exist.

One connector is not a redundancy plan. If the only path to a venue is that venue, then
a maintenance window, a rate limit, a revoked key or a regional block is a full stop
for that division — and a system that says "live trading enabled" while holding a
single path is lying about its resilience.

So live readiness here is a count, not a flag. A division is live-ready only when at
least two *distinct venues* have each demonstrated ``VERIFIED_ORDER_SUBMISSION``.
Two connectors to the same venue do not count: they fail together. A connector that
has only proved public market data does not count either, because reading a price is
not permission to send an order.

The default registry is built from what this repository has actually implemented. It
reports every division as not live-ready, because no venue has demonstrated order
submission here yet. That is the intended output, not a defect.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.enums import CapabilityState, MarketDivision
from app.execution.contracts import ExecutionCapability
from app.integrations.public_market import VENUES as PUBLIC_VENUES

#: The capability a connector must hold before it counts towards live readiness.
LIVE_CAPABILITY = ExecutionCapability.VERIFIED_ORDER_SUBMISSION

#: Independent paths required before a division may be called live-ready.
REQUIRED_DISTINCT_VENUES = 2


class ConnectorError(ValueError):
    """The connector registration is invalid."""


@dataclass(frozen=True)
class ConnectorSpec:
    """One implemented path to a venue, and what that path has proved."""

    connector_id: str
    venue: str
    division: MarketDivision
    capabilities: frozenset[ExecutionCapability] = field(default_factory=frozenset)
    state: CapabilityState = CapabilityState.UNAVAILABLE
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.connector_id:
            raise ConnectorError("a connector needs an id")
        if not self.venue:
            raise ConnectorError("a connector needs a venue")

    @property
    def can_submit_orders(self) -> bool:
        return LIVE_CAPABILITY in self.capabilities

    def as_dict(self) -> dict[str, object]:
        return {
            "connector_id": self.connector_id,
            "venue": self.venue,
            "division": self.division.value,
            "state": self.state.value,
            "capabilities": sorted(capability.value for capability in self.capabilities),
            "can_submit_orders": self.can_submit_orders,
            "notes": self.notes,
        }


@dataclass(frozen=True)
class DivisionCoverage:
    """How many independent order paths a division has, and what blocks the rest."""

    division: MarketDivision
    connectors: tuple[ConnectorSpec, ...]
    verified_venues: tuple[str, ...]
    live_ready: bool
    reason: str

    @property
    def connector_count(self) -> int:
        return len(self.connectors)

    def as_dict(self) -> dict[str, object]:
        return {
            "division": self.division.value,
            "connector_count": self.connector_count,
            "verified_venues": list(self.verified_venues),
            "live_ready": self.live_ready,
            "reason": self.reason,
            "connectors": [connector.as_dict() for connector in self.connectors],
        }


class ConnectorRegistry:
    """The implemented connectors, grouped by division."""

    def __init__(self, connectors: tuple[ConnectorSpec, ...] = ()) -> None:
        self._connectors: list[ConnectorSpec] = []
        self._ids: set[str] = set()
        for connector in connectors:
            self.register(connector)

    def register(self, connector: ConnectorSpec) -> None:
        if connector.connector_id in self._ids:
            raise ConnectorError(f"connector {connector.connector_id} is already registered")
        self._connectors.append(connector)
        self._ids.add(connector.connector_id)

    def for_division(self, division: MarketDivision) -> tuple[ConnectorSpec, ...]:
        return tuple(connector for connector in self._connectors if connector.division is division)

    def coverage(self, division: MarketDivision) -> DivisionCoverage:
        connectors = self.for_division(division)
        verified_venues = tuple(
            sorted({connector.venue for connector in connectors if connector.can_submit_orders})
        )
        if not connectors:
            reason = "no connector is implemented for this division"
        elif not verified_venues:
            reason = (
                "no connector has demonstrated verified order submission; "
                f"{len(connectors)} connector(s) exist but none may send an order"
            )
        elif len(verified_venues) < REQUIRED_DISTINCT_VENUES:
            reason = (
                f"only one venue ({verified_venues[0]}) can submit orders; a second "
                "independent venue is required before live trading is defensible"
            )
        else:
            reason = f"{len(verified_venues)} independent venues can submit orders"
        return DivisionCoverage(
            division=division,
            connectors=connectors,
            verified_venues=verified_venues,
            live_ready=len(verified_venues) >= REQUIRED_DISTINCT_VENUES,
            reason=reason,
        )

    def coverages(self) -> list[DivisionCoverage]:
        return [self.coverage(division) for division in MarketDivision]

    def live_ready_divisions(self) -> tuple[MarketDivision, ...]:
        return tuple(coverage.division for coverage in self.coverages() if coverage.live_ready)

    def single_points_of_failure(self) -> tuple[DivisionCoverage, ...]:
        """Divisions with exactly one order path: one outage from standing still."""
        return tuple(coverage for coverage in self.coverages() if len(coverage.verified_venues) == 1)


def default_connector_registry() -> ConnectorRegistry:
    """What this repository has implemented, stated without optimism.

    Deriv has a real market-data path and a proposal/execution path in the code, but no
    venue confirmation has been recorded, so it claims no order-submission capability
    here. Crypto has public market data through Coinbase. Everything else has nothing.
    """
    return ConnectorRegistry(
        (
            ConnectorSpec(
                connector_id="deriv-websocket",
                venue="deriv",
                division=MarketDivision.DERIV,
                capabilities=frozenset({ExecutionCapability.VERIFIED_PUBLIC_DATA}),
                state=CapabilityState.IMPLEMENTED,
                notes=(
                    "WebSocket ticks, proposals and contract calls exist; order submission "
                    "has not been confirmed against a live account, so it is not claimed."
                ),
            ),
            ConnectorSpec(
                connector_id="coinbase-market-data",
                venue="coinbase",
                division=MarketDivision.CRYPTO,
                capabilities=frozenset({ExecutionCapability.VERIFIED_PUBLIC_DATA}),
                state=CapabilityState.IMPLEMENTED,
                notes="Candles, trades and ticker stream. No execution path.",
            ),
            *[
                ConnectorSpec(
                    connector_id=f"{spec.venue_id}-public-data",
                    venue=spec.venue_id,
                    division=MarketDivision.CRYPTO,
                    capabilities=frozenset({ExecutionCapability.VERIFIED_PUBLIC_DATA}),
                    state=(CapabilityState.TESTED if spec.reachable else CapabilityState.UNVERIFIED),
                    notes=(
                        "Public candles through app/integrations/public_market.py. "
                        + (
                            "No execution path."
                            if spec.reachable
                            else f"Unreachable from this deployment (HTTP {spec.blocked_status})."
                        )
                    ),
                )
                for spec in PUBLIC_VENUES.values()
                if spec.venue_id != "coinbase"
            ],
        )
    )
