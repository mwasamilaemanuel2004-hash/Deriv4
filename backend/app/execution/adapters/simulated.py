"""A deterministic venue used to exercise the gateway end to end.

Nothing here touches a network. Fill behaviour is chosen by the caller, prices
are computed from the intent's reference price and the configured cost model, and
every timestamp is supplied by the caller's clock so a test can assert exact
values.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from app.enums import MarketDivision, OrderSide, OrderState, OrderType
from app.execution.contracts import (
    CapabilityClaim,
    CostEstimate,
    ExecutionAdapter,
    ExecutionCapability,
    InstrumentRules,
    OrderDraft,
    SubmissionAck,
    VenueBalance,
    VenueError,
    VenueErrorClass,
    VenueFill,
    VenueHealth,
    VenueOrderStatus,
    VenuePosition,
)
from app.execution.sizing import ContractSpec, SizingKind

ZERO = Decimal("0")
BPS = Decimal("10000")


class FillBehaviour(StrEnum):
    FULL = "full"
    PARTIAL = "partial"
    REJECT = "reject"
    TIMEOUT = "timeout"
    ACK_ONLY = "ack_only"


class CancelBehaviour(StrEnum):
    ACCEPT = "accept"
    REFUSE = "refuse"


@dataclass(frozen=True)
class SimulatedVenueConfig:
    provider: str = "simulated"
    divisions: tuple[MarketDivision, ...] = tuple(MarketDivision)
    fee_bps: Decimal = ZERO
    slippage_bps: Decimal = ZERO
    fill_behaviour: FillBehaviour = FillBehaviour.FULL
    partial_fraction: Decimal = Decimal("0.4")
    reject_reason: str = "simulated venue rejected the order"
    cancel_behaviour: CancelBehaviour = CancelBehaviour.ACCEPT
    balances: tuple[VenueBalance, ...] = (VenueBalance("USD", Decimal("100000"), Decimal("100000")),)


@dataclass
class _SimOrder:
    provider_order_id: str
    draft: OrderDraft
    state: OrderState
    fills: list[VenueFill] = field(default_factory=list)
    reason: str = ""

    @property
    def filled_quantity(self) -> Decimal:
        return sum((fill.quantity for fill in self.fills), ZERO)


class SimulatedVenue(ExecutionAdapter):
    """A venue that fills orders exactly as instructed, and says so."""

    def __init__(
        self,
        config: SimulatedVenueConfig | None = None,
        rules: dict[str, InstrumentRules] | None = None,
        *,
        now: datetime | None = None,
    ) -> None:
        self.config = config or SimulatedVenueConfig()
        self.provider = self.config.provider
        self.divisions = self.config.divisions
        self._rules = dict(rules or {})
        self._orders: dict[str, _SimOrder] = {}
        self._positions: dict[str, tuple[Decimal, Decimal]] = {}
        self._balances = {balance.currency: balance for balance in self.config.balances}
        self._clock = now
        self._counter = 0

    # -- capability ---------------------------------------------------------

    def capabilities(self) -> tuple[CapabilityClaim, ...]:
        return (
            CapabilityClaim(
                ExecutionCapability.SIMULATION_ONLY,
                "in-process simulator; fills are generated, never sent anywhere",
            ),
        )

    def cost_estimate(self, symbol: str) -> CostEstimate | None:
        return CostEstimate(
            fee_bps=self.config.fee_bps,
            slippage_bps=self.config.slippage_bps,
            source="simulated venue configuration",
        )

    def health(self) -> VenueHealth:
        return VenueHealth(connected=True, reason="in-process simulator")

    # -- instruments --------------------------------------------------------

    def instrument_rules(self, symbol: str) -> InstrumentRules | None:
        return self._rules.get(symbol)

    def add_instrument(self, rules: InstrumentRules) -> None:
        rules.validate()
        self._rules[rules.symbol] = rules

    # -- orders -------------------------------------------------------------

    def submit(self, draft: OrderDraft) -> SubmissionAck:
        if draft.provider != self.provider:
            raise VenueError(
                f"{draft.provider} was routed to {self.provider}", error_class=VenueErrorClass.PERMANENT
            )
        existing = self._find_by_idempotency(draft.intent.idempotency_key)
        if existing is not None:
            replay_state = (
                OrderState.REJECTED if existing.state is OrderState.REJECTED else OrderState.ACKNOWLEDGED
            )
            return SubmissionAck(
                provider_order_id=existing.provider_order_id,
                state=replay_state,
                received_at=self._now(),
                raw={"duplicate": True},
            )
        if self.config.fill_behaviour is FillBehaviour.TIMEOUT:
            raise VenueError("simulated acknowledgement timeout", error_class=VenueErrorClass.TRANSIENT)

        self._counter += 1
        provider_order_id = f"{self.provider}-{self._counter:06d}"
        order = _SimOrder(
            provider_order_id=provider_order_id,
            draft=draft,
            state=OrderState.ACKNOWLEDGED,
        )
        self._orders[provider_order_id] = order

        if self.config.fill_behaviour is FillBehaviour.REJECT:
            order.state = OrderState.REJECTED
            order.reason = self.config.reject_reason
        elif self.config.fill_behaviour is FillBehaviour.FULL:
            self._fill(order, draft.quantity)
        elif self.config.fill_behaviour is FillBehaviour.PARTIAL:
            self._fill(order, self._partial_quantity(draft))

        # An acknowledgement is not a fill: the state here says the venue took
        # the order, and the gateway learns about fills through ``fills``.
        return SubmissionAck(
            provider_order_id=provider_order_id,
            state=OrderState.REJECTED if order.state is OrderState.REJECTED else OrderState.ACKNOWLEDGED,
            received_at=self._now(),
            raw={"state": order.state.value},
        )

    def status(self, provider_order_id: str) -> VenueOrderStatus:
        order = self._require(provider_order_id)
        filled = order.filled_quantity
        remaining = max(ZERO, order.draft.quantity - filled)
        return VenueOrderStatus(
            provider_order_id=provider_order_id,
            state=order.state,
            filled_quantity=filled,
            remaining_quantity=remaining,
            reason=order.reason,
        )

    def cancel(self, provider_order_id: str) -> VenueOrderStatus:
        order = self._require(provider_order_id)
        if order.state in (OrderState.FILLED, OrderState.CANCELLED, OrderState.REJECTED):
            return self.status(provider_order_id)
        if self.config.cancel_behaviour is CancelBehaviour.REFUSE:
            order.reason = "venue refused cancellation"
            return self.status(provider_order_id)
        order.state = OrderState.CANCELLED
        order.reason = "cancelled by operator"
        return self.status(provider_order_id)

    def fills(self, provider_order_id: str, symbol: str | None = None) -> tuple[VenueFill, ...]:
        return tuple(self._require(provider_order_id).fills)

    def positions(self) -> tuple[VenuePosition, ...]:
        return tuple(
            VenuePosition(symbol=symbol, quantity=quantity, average_price=price)
            for symbol, (quantity, price) in sorted(self._positions.items())
            if quantity != ZERO
        )

    def balances(self) -> tuple[VenueBalance, ...]:
        return tuple(self._balances[key] for key in sorted(self._balances))

    # -- test controls ------------------------------------------------------

    def pump(self, provider_order_id: str) -> VenueOrderStatus:
        """Add another partial fill, so a test can walk partial to full."""

        order = self._require(provider_order_id)
        if order.state not in (OrderState.ACKNOWLEDGED, OrderState.PARTIALLY_FILLED):
            raise VenueError(f"cannot pump an order in {order.state.value}")
        remaining = order.draft.quantity - order.filled_quantity
        self._fill(order, min(remaining, self._partial_quantity(order.draft)))
        return self.status(provider_order_id)

    def known_orders(self) -> tuple[str, ...]:
        return tuple(sorted(self._orders))

    # -- internals ----------------------------------------------------------

    def _fill(self, order: _SimOrder, quantity: Decimal) -> None:
        if quantity <= ZERO:
            return
        price = self._execution_price(order.draft)
        notional = quantity * price * order.draft.rules.contract_multiplier
        fee = (notional * self.config.fee_bps / BPS).quantize(Decimal("0.00000001"))
        fill = VenueFill(
            provider_execution_id=f"{order.provider_order_id}-f{len(order.fills) + 1}",
            quantity=quantity,
            price=price,
            executed_at=self._now(),
            fee=fee,
            liquidity_role="taker" if self._crosses(order.draft) else "maker",
            raw={"simulated": True},
        )
        fill.validate()
        order.fills.append(fill)
        self._apply_position(order.draft, quantity, price)
        self._apply_balance(notional, fee)
        order.state = (
            OrderState.FILLED
            if order.filled_quantity >= order.draft.quantity
            else OrderState.PARTIALLY_FILLED
        )

    def _execution_price(self, draft: OrderDraft) -> Decimal:
        intent = draft.intent
        if intent.order_type is OrderType.LIMIT and intent.price is not None:
            return intent.price
        reference = intent.reference_price or intent.price or intent.stop_price
        if reference is None:
            raise VenueError("no reference price to fill against", error_class=VenueErrorClass.PERMANENT)
        slip = reference * self.config.slippage_bps / BPS
        price = reference + slip if intent.side is OrderSide.BUY else reference - slip
        return max(price, draft.rules.tick_size)

    def _crosses(self, draft: OrderDraft) -> bool:
        return draft.intent.order_type is not OrderType.LIMIT

    def _partial_quantity(self, draft: OrderDraft) -> Decimal:
        raw = (draft.quantity * self.config.partial_fraction).quantize(draft.rules.quantity_step)
        if raw <= ZERO:
            return draft.quantity
        return min(raw, draft.quantity)

    def _apply_position(self, draft: OrderDraft, quantity: Decimal, price: Decimal) -> None:
        held, average = self._positions.get(draft.symbol, (ZERO, ZERO))
        signed = quantity if draft.intent.side is OrderSide.BUY else -quantity
        new_quantity = held + signed
        if held == ZERO or (held > ZERO) == (signed > ZERO):
            total = held + signed
            new_average = ZERO if total == ZERO else ((held * average) + (signed * price)) / total
        else:
            new_average = average
        self._positions[draft.symbol] = (new_quantity, new_average)

    def _apply_balance(self, notional: Decimal, fee: Decimal) -> None:
        currency = "USD"
        balance = self._balances.get(currency)
        if balance is None:
            return
        self._balances[currency] = VenueBalance(
            currency=currency,
            available=balance.available - fee,
            total=balance.total - fee,
        )

    def _find_by_idempotency(self, key: str) -> _SimOrder | None:
        for order in self._orders.values():
            if order.draft.intent.idempotency_key == key:
                return order
        return None

    def _require(self, provider_order_id: str) -> _SimOrder:
        order = self._orders.get(provider_order_id)
        if order is None:
            raise VenueError(
                f"unknown provider order {provider_order_id}", error_class=VenueErrorClass.PERMANENT
            )
        return order

    def _now(self) -> datetime:
        return self._clock or datetime.now(UTC)


def default_simulated_venue(now: datetime | None = None) -> SimulatedVenue:
    """A simulator configured for the instruments the platform can price today."""

    venue = SimulatedVenue(
        SimulatedVenueConfig(fee_bps=Decimal("10")),
        rules={
            "BTC-USD": InstrumentRules(
                symbol="BTC-USD",
                tick_size=Decimal("0.01"),
                quantity_step=Decimal("0.00000001"),
                min_quantity=Decimal("0.00000001"),
                min_notional=Decimal("1"),
                order_types=frozenset(
                    {
                        OrderType.MARKET,
                        OrderType.LIMIT,
                        OrderType.STOP,
                        OrderType.STOP_LIMIT,
                        OrderType.BRACKET,
                        OrderType.CLOSE_POSITION,
                        OrderType.PARTIAL_CLOSE,
                    }
                ),
                supports_reduce_only=True,
                supports_bracket=True,
                spec=ContractSpec(
                    kind=SizingKind.SPOT,
                    contract_multiplier=Decimal("1"),
                    source="spot pair: one unit is one base unit (Coinbase BTC-USD metadata)",
                ),
                source="Coinbase BTC-USD instrument metadata (verified 2026-12-15)",
            ),
            "EUR-USD": InstrumentRules(
                symbol="EUR-USD",
                tick_size=Decimal("0.00001"),
                quantity_step=Decimal("1000"),
                min_quantity=Decimal("1000"),
                min_notional=Decimal("0"),
                order_types=frozenset({OrderType.MARKET, OrderType.LIMIT, OrderType.STOP}),
                supports_reduce_only=True,
                source="simulator default; no venue verified for forex execution",
            ),
            "XAU-USD": InstrumentRules(
                symbol="XAU-USD",
                tick_size=Decimal("0.01"),
                quantity_step=Decimal("1"),
                min_quantity=Decimal("1"),
                min_notional=Decimal("0"),
                order_types=frozenset({OrderType.MARKET, OrderType.LIMIT, OrderType.STOP}),
                supports_reduce_only=True,
                source="simulator default; no venue verified for metals execution",
            ),
        },
        now=now,
    )
    return venue
