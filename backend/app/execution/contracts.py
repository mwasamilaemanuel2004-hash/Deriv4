"""Execution contracts shared by the gateway, the router and every venue adapter.

Capability is proved one function at a time. A venue that answers a public price
request has not thereby agreed to accept an order, so ``VERIFIED_PUBLIC_DATA``
never implies ``VERIFIED_ORDER_SUBMISSION``. Every adapter states its
capabilities as claims with the evidence behind them, and the router refuses to
route to an adapter that cannot claim the capability the request needs.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from app.enums import ExecutionMode, MarketDivision, OrderSide, OrderState, OrderType, TimeInForce
from app.execution.sizing import ContractSpec

ZERO = Decimal("0")


class ExecutionCapability(StrEnum):
    """What a venue adapter has actually demonstrated."""

    VERIFIED_PUBLIC_DATA = "verified_public_data"
    VERIFIED_HISTORICAL_DATA = "verified_historical_data"
    VERIFIED_ACCOUNT_ACCESS = "verified_account_access"
    VERIFIED_SANDBOX_SUBMISSION = "verified_sandbox_submission"
    VERIFIED_ORDER_SUBMISSION = "verified_order_submission"
    VERIFIED_ORDER_STATUS = "verified_order_status"
    VERIFIED_FILL_CAPTURE = "verified_fill_capture"
    VERIFIED_POSITION_ACCESS = "verified_position_access"
    VERIFIED_RECONCILIATION = "verified_reconciliation"
    CANDIDATE_ONLY = "candidate_only"
    SIMULATION_ONLY = "simulation_only"
    UNVERIFIED = "unverified"
    DISCONNECTED = "disconnected"
    UNAVAILABLE = "unavailable"
    RESTRICTED = "restricted"


#: The capability a mode needs before any venue may accept its order.
#:
#: ``PAPER`` fills exist only in the simulator. ``SANDBOX`` means the venue's own
#: documented sandbox endpoint, which is a different capability from live order
#: submission and must be demonstrated separately. ``LIVE`` needs the real thing.
ROUTABLE_BY_MODE: dict[ExecutionMode, frozenset[ExecutionCapability]] = {
    ExecutionMode.PAPER: frozenset({ExecutionCapability.SIMULATION_ONLY}),
    ExecutionMode.SANDBOX: frozenset({ExecutionCapability.VERIFIED_SANDBOX_SUBMISSION}),
    ExecutionMode.LIVE: frozenset({ExecutionCapability.VERIFIED_ORDER_SUBMISSION}),
}

#: Modes whose fills are generated rather than sent to a venue.
SIMULATED_MODES = (ExecutionMode.PAPER,)


class VenueErrorClass(StrEnum):
    TRANSIENT = "transient"
    PERMANENT = "permanent"
    RATE_LIMITED = "rate_limited"
    AUTH = "auth"
    UNKNOWN = "unknown"


class ExecutionContractError(ValueError):
    """An order, a rule set or a venue response violates the contract."""


class NoEligibleVenue(RuntimeError):
    """No adapter may legally accept this order."""

    def __init__(self, reason: str, rejected: dict[str, str] | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.rejected = rejected or {}


class VenueError(RuntimeError):
    """A venue refused or failed a call, classified so callers can decide."""

    def __init__(self, message: str, *, error_class: VenueErrorClass = VenueErrorClass.UNKNOWN) -> None:
        super().__init__(message)
        self.error_class = error_class


@dataclass(frozen=True)
class CapabilityClaim:
    capability: ExecutionCapability
    evidence: str

    def validate(self) -> None:
        if not self.evidence.strip():
            raise ExecutionContractError(f"{self.capability.value} needs evidence")


@dataclass(frozen=True)
class VenueHealth:
    connected: bool
    reason: str = ""


@dataclass(frozen=True)
class CostEstimate:
    """A published or assumed cost, never a measured one.

    ``source`` records where the number came from, so a placeholder cannot be
    mistaken for evidence.
    """

    fee_bps: Decimal = ZERO
    spread_bps: Decimal = ZERO
    slippage_bps: Decimal = ZERO
    source: str = "unverified"

    @property
    def total_bps(self) -> Decimal:
        return self.fee_bps + self.spread_bps + self.slippage_bps


@dataclass(frozen=True)
class InstrumentRules:
    """What a venue will accept for one instrument.

    ``quantity_step`` and ``tick_size`` are the venue's own increments. The
    builder refuses an order that is not aligned instead of rounding it: rounding
    a quantity silently changes the risk the operator approved.
    """

    symbol: str
    tick_size: Decimal
    quantity_step: Decimal
    min_quantity: Decimal
    min_notional: Decimal = ZERO
    max_quantity: Decimal | None = None
    contract_multiplier: Decimal = Decimal("1")
    order_types: frozenset[OrderType] = frozenset({OrderType.MARKET, OrderType.LIMIT})
    allowed_sides: frozenset[OrderSide] = frozenset({OrderSide.BUY, OrderSide.SELL})
    time_in_force: frozenset[TimeInForce] = frozenset({TimeInForce.GTC, TimeInForce.DAY})
    supports_reduce_only: bool = False
    supports_bracket: bool = False
    spec: ContractSpec | None = None
    source: str = ""

    def validate(self) -> None:
        if self.tick_size <= ZERO:
            raise ExecutionContractError(f"{self.symbol}: tick_size must be positive")
        if self.quantity_step <= ZERO:
            raise ExecutionContractError(f"{self.symbol}: quantity_step must be positive")
        if self.min_quantity <= ZERO:
            raise ExecutionContractError(f"{self.symbol}: min_quantity must be positive")
        if self.contract_multiplier <= ZERO:
            raise ExecutionContractError(f"{self.symbol}: contract_multiplier must be positive")
        if self.max_quantity is not None and self.max_quantity < self.min_quantity:
            raise ExecutionContractError(f"{self.symbol}: max_quantity below min_quantity")
        if self.spec is not None:
            self.spec.validate()

    def aligns_quantity(self, quantity: Decimal) -> bool:
        if quantity <= ZERO:
            return False
        return quantity % self.quantity_step == ZERO

    def aligns_price(self, price: Decimal) -> bool:
        return price > ZERO and price % self.tick_size == ZERO

    def as_dict(self) -> dict[str, object]:
        return {
            "symbol": self.symbol,
            "tick_size": str(self.tick_size),
            "quantity_step": str(self.quantity_step),
            "min_quantity": str(self.min_quantity),
            "min_notional": str(self.min_notional),
            "max_quantity": None if self.max_quantity is None else str(self.max_quantity),
            "contract_multiplier": str(self.contract_multiplier),
            "order_types": sorted(order_type.value for order_type in self.order_types),
            "allowed_sides": sorted(side.value for side in self.allowed_sides),
            "time_in_force": sorted(tif.value for tif in self.time_in_force),
            "supports_reduce_only": self.supports_reduce_only,
            "supports_bracket": self.supports_bracket,
            "spec": None if self.spec is None else self.spec.as_dict(),
            "source": self.source,
        }


@dataclass(frozen=True)
class OrderIntent:
    """What a strategy bot is allowed to ask for.

    An intent is not an order. It carries no venue price precision guarantee and
    no approval; the gateway turns it into a draft only after Hard Risk and
    sizing have spoken.
    """

    division: MarketDivision
    symbol: str
    side: OrderSide
    order_type: OrderType
    quantity: Decimal
    mode: ExecutionMode
    strategy_key: str
    agent_id: str
    risk_approval_ref: str
    idempotency_key: str
    price: Decimal | None = None
    stop_price: Decimal | None = None
    take_profit_price: Decimal | None = None
    reference_price: Decimal | None = None
    time_in_force: TimeInForce = TimeInForce.GTC
    provider: str | None = None
    account_id: int | None = None
    expires_at: datetime | None = None
    reduce_only: bool = False
    #: Fraction of equity the trade may lose if ``stop_price`` is hit. Supplying
    #: it lets the gateway size from the risk budget instead of a notional cap.
    risk_fraction: Decimal | None = None
    #: When the reference price was observed. A strict mode refuses a quote it
    #: cannot date; paper records the age without blocking.
    quote_at: datetime | None = None
    #: Who produced the timestamp, and their sequence number when the feed
    #: carries one. ``quote_provenance`` is ``provider`` only when the venue
    #: itself stamped the price; a caller-supplied stamp is ``client``.
    quote_source: str | None = None
    quote_sequence: int | None = None
    quote_provenance: str = "unknown"
    note: str = ""


@dataclass(frozen=True)
class OrderDraft:
    """A validated order, ready for the router."""

    internal_id: str
    intent: OrderIntent
    provider: str
    rules: InstrumentRules
    notional: Decimal
    created_at: datetime

    @property
    def quantity(self) -> Decimal:
        return self.intent.quantity

    @property
    def symbol(self) -> str:
        return self.intent.symbol

    def as_dict(self) -> dict[str, object]:
        intent = self.intent
        return {
            "internal_id": self.internal_id,
            "provider": self.provider,
            "division": intent.division.value,
            "symbol": intent.symbol,
            "side": intent.side.value,
            "order_type": intent.order_type.value,
            "quantity": str(intent.quantity),
            "price": None if intent.price is None else str(intent.price),
            "stop_price": None if intent.stop_price is None else str(intent.stop_price),
            "take_profit_price": None if intent.take_profit_price is None else str(intent.take_profit_price),
            "time_in_force": intent.time_in_force.value,
            "mode": intent.mode.value,
            "strategy_key": intent.strategy_key,
            "agent_id": intent.agent_id,
            "risk_approval_ref": intent.risk_approval_ref,
            "idempotency_key": intent.idempotency_key,
            "reduce_only": intent.reduce_only,
            "notional": str(self.notional),
            "created_at": self.created_at.isoformat(),
        }


@dataclass(frozen=True)
class SubmissionAck:
    provider_order_id: str
    state: OrderState
    received_at: datetime
    raw: dict[str, object] = field(default_factory=dict)

    def validate(self) -> None:
        if not self.provider_order_id:
            raise ExecutionContractError("a venue acknowledgement needs a provider order id")
        if self.state not in (OrderState.SUBMITTED, OrderState.ACKNOWLEDGED, OrderState.REJECTED):
            raise ExecutionContractError(f"a venue may not acknowledge as {self.state.value}")


@dataclass(frozen=True)
class VenueFill:
    provider_execution_id: str
    quantity: Decimal
    price: Decimal
    executed_at: datetime
    fee: Decimal = ZERO
    commission: Decimal = ZERO
    funding: Decimal = ZERO
    liquidity_role: str = "unknown"
    raw: dict[str, object] = field(default_factory=dict)

    def validate(self) -> None:
        numeric = {
            "quantity": self.quantity,
            "price": self.price,
            "fee": self.fee,
            "commission": self.commission,
            "funding": self.funding,
        }
        for name, value in numeric.items():
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ExecutionContractError(f"fill {name} must be a finite Decimal")
        if self.quantity <= ZERO:
            raise ExecutionContractError("a fill needs a positive quantity")
        if self.price <= ZERO:
            raise ExecutionContractError("a fill needs a positive price")
        if not self.provider_execution_id.strip():
            raise ExecutionContractError("a fill needs a provider execution id")

    @property
    def total_cost(self) -> Decimal:
        return self.fee + self.commission + self.funding


@dataclass(frozen=True)
class VenueOrderStatus:
    provider_order_id: str
    state: OrderState
    filled_quantity: Decimal
    remaining_quantity: Decimal
    reason: str = ""

    def validate(self) -> None:
        if not self.provider_order_id.strip():
            raise ExecutionContractError("a provider status needs an order id")
        for name, value in (
            ("filled_quantity", self.filled_quantity),
            ("remaining_quantity", self.remaining_quantity),
        ):
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ExecutionContractError(f"provider status {name} must be a finite Decimal")
            if value < ZERO:
                raise ExecutionContractError("quantities cannot be negative")


@dataclass(frozen=True)
class VenuePosition:
    symbol: str
    quantity: Decimal
    average_price: Decimal

    def validate(self) -> None:
        if not self.symbol.strip():
            raise ExecutionContractError("a provider position needs a symbol")
        for name, value in (("quantity", self.quantity), ("average_price", self.average_price)):
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ExecutionContractError(f"provider position {name} must be a finite Decimal")


@dataclass(frozen=True)
class VenueBalance:
    currency: str
    available: Decimal
    total: Decimal

    def validate(self) -> None:
        if not self.currency.strip():
            raise ExecutionContractError("a provider balance needs a currency")
        for name, value in (("available", self.available), ("total", self.total)):
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ExecutionContractError(f"provider balance {name} must be a finite Decimal")


@dataclass(frozen=True)
class Discrepancy:
    code: str
    detail: str
    severity: str = "warning"

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail, "severity": self.severity}


@dataclass(frozen=True)
class ReconciliationReport:
    provider: str
    checked_at: datetime
    orders_checked: int
    fills_checked: int
    discrepancies: tuple[Discrepancy, ...] = field(default_factory=tuple)

    @property
    def clean(self) -> bool:
        return not self.discrepancies

    @property
    def status(self) -> str:
        return "matched" if self.clean else "discrepancy"

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider,
            "checked_at": self.checked_at.isoformat(),
            "orders_checked": self.orders_checked,
            "fills_checked": self.fills_checked,
            "status": self.status,
            "discrepancies": [item.as_dict() for item in self.discrepancies],
        }


class ExecutionAdapter(ABC):
    """The only way an order may reach a venue.

    Implementations are synchronous on purpose: the gateway records every step,
    and an async venue client belongs behind this interface rather than inside
    the state machine.
    """

    provider: str
    divisions: tuple[MarketDivision, ...]

    @abstractmethod
    def capabilities(self) -> tuple[CapabilityClaim, ...]: ...

    @abstractmethod
    def instrument_rules(self, symbol: str) -> InstrumentRules | None: ...

    @abstractmethod
    def submit(self, draft: OrderDraft) -> SubmissionAck: ...

    @abstractmethod
    def status(self, provider_order_id: str) -> VenueOrderStatus: ...

    @abstractmethod
    def cancel(self, provider_order_id: str) -> VenueOrderStatus: ...

    @abstractmethod
    def fills(self, provider_order_id: str, symbol: str | None = None) -> tuple[VenueFill, ...]: ...

    def positions(self) -> tuple[VenuePosition, ...]:
        return ()

    def balances(self) -> tuple[VenueBalance, ...]:
        return ()

    def health(self) -> VenueHealth:
        return VenueHealth(connected=True)

    def cost_estimate(self, symbol: str) -> CostEstimate | None:
        return None

    def has_capability(self, capability: ExecutionCapability) -> bool:
        return any(claim.capability is capability for claim in self.capabilities())

    def capability_names(self) -> frozenset[ExecutionCapability]:
        return frozenset(claim.capability for claim in self.capabilities())

    def describe(self) -> dict[str, object]:
        claims = sorted(self.capabilities(), key=lambda claim: claim.capability.value)
        return {
            "provider": self.provider,
            "divisions": [division.value for division in self.divisions],
            "capabilities": {claim.capability.value: claim.evidence for claim in claims},
        }
