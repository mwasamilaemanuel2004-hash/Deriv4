"""A real venue behind the authoritative gateway.

The gateway, the router and the risk pipeline do not change to accommodate a live venue: an adapter either declares a
capability with evidence and becomes routable, or it does not and every live request is rejected with a reason.

Nothing here claims a capability by default. `claims=()` means "this deployment has not yet proven submission against
this provider", and the router will refuse LIVE orders because `ROUTABLE_BY_MODE[LIVE]` requires
`verified_order_submission`. That is the honest resting state, not a permanent one: supply verified evidence and the
same class becomes routable.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.enums import MarketDivision, OrderState
from app.execution.contracts import (
    CapabilityClaim,
    ExecutionAdapter,
    ExecutionCapability,
    ExecutionContractError,
    InstrumentRules,
    OrderDraft,
    SubmissionAck,
    VenueHealth,
    VenueOrderStatus,
)

Submitter = Callable[[OrderDraft], SubmissionAck]
RulesLookup = Callable[[str], InstrumentRules | None]
StatusLookup = Callable[[str], VenueOrderStatus]
CancelLookup = Callable[[str], VenueOrderStatus]


class LiveVenueAdapter(ExecutionAdapter):
    """One provider, one credential source, capabilities only where evidence exists."""

    def __init__(
        self,
        provider: str,
        *,
        divisions: tuple[MarketDivision, ...],
        rules_lookup: RulesLookup,
        submitter: Submitter | None = None,
        status_lookup: StatusLookup | None = None,
        cancel_lookup: CancelLookup | None = None,
        fills_lookup: Callable[..., tuple[Any, ...]] | None = None,
        claims: tuple[CapabilityClaim, ...] = (),
        health: VenueHealth | None = None,
    ) -> None:
        for claim in claims:
            claim.validate()
        self.provider = provider
        self.divisions = divisions
        self._rules = rules_lookup
        self._submitter = submitter
        self._status = status_lookup
        self._cancel = cancel_lookup
        self._fills = fills_lookup
        self._claims = claims
        self._health = health or VenueHealth(connected=False, reason="health has not been checked")

    def capabilities(self) -> tuple[CapabilityClaim, ...]:
        return self._claims

    def instrument_rules(self, symbol: str) -> InstrumentRules | None:
        return self._rules(symbol)

    def health(self) -> VenueHealth:
        return self._health

    def update_health(self, health: VenueHealth) -> None:
        """Attach the latest health observation for this exact account-scoped adapter."""
        self._health = health

    def submit(self, draft: OrderDraft) -> SubmissionAck:
        if self._submitter is None:
            raise ExecutionContractError(
                f"{self.provider} live submission is not wired: no verified submitter is configured"
            )
        ack = self._submitter(draft)
        if ack.state is OrderState.REJECTED:
            raise ExecutionContractError(f"{self.provider} rejected the order: {ack.raw.get('reason', '')}")
        return ack

    def fills(self, provider_order_id: str, symbol: str | None = None) -> tuple[Any, ...]:
        if self._fills is None:
            raise ExecutionContractError(f"{self.provider} fill capture is not verified")
        return self._fills(provider_order_id, symbol)

    def status(self, provider_order_id: str) -> VenueOrderStatus:
        if self._status is None:
            raise ExecutionContractError(f"{self.provider} order status is not verified")
        return self._status(provider_order_id)

    def cancel(self, provider_order_id: str) -> VenueOrderStatus:
        if self._cancel is None:
            raise ExecutionContractError(f"{self.provider} order cancellation is not verified")
        return self._cancel(provider_order_id)


def ack_for(
    provider_order_id: str, *, raw: dict[str, object] | None = None, now: datetime | None = None
) -> SubmissionAck:
    """Build a SUBMITTED acknowledgement, so every caller records the same shape."""
    return SubmissionAck(
        provider_order_id=provider_order_id,
        state=OrderState.SUBMITTED,
        received_at=now or datetime.now(UTC),
        raw=raw or {},
    )


def claims_from_evidence(evidence: dict[ExecutionCapability, str]) -> tuple[CapabilityClaim, ...]:
    """Turn proven evidence into claims. An empty string raises rather than being silently dropped."""
    claims = tuple(
        CapabilityClaim(capability=capability, evidence=text) for capability, text in evidence.items()
    )
    for claim in claims:
        claim.validate()
    return claims
