"""Order construction.

The builder is the only place an :class:`OrderIntent` becomes something a venue
could accept. It never repairs an order: a quantity that is not a multiple of the
venue step, a price that is not a multiple of the tick, or a bracket without a
stop is rejected with a code, because silently rounding any of those changes the
risk the operator approved.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from app.enums import OrderSide, OrderType, TimeInForce
from app.execution.contracts import (
    ExecutionContractError,
    InstrumentRules,
    OrderDraft,
    OrderIntent,
)

ZERO = Decimal("0")

#: Order types that must carry a limit price.
PRICE_REQUIRED = frozenset({OrderType.LIMIT, OrderType.STOP_LIMIT})
#: Order types that must carry a trigger price.
STOP_REQUIRED = frozenset({OrderType.STOP, OrderType.STOP_LIMIT})


class OrderValidationError(ExecutionContractError):
    """A field violates the venue or platform contract."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def _now(moment: datetime | None) -> datetime:
    if moment is None:
        return datetime.now(UTC)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class OrderBuilder:
    """Validate an intent against one venue's rules and produce a draft."""

    def build(
        self,
        intent: OrderIntent,
        rules: InstrumentRules,
        *,
        provider: str,
        now: datetime | None = None,
    ) -> OrderDraft:
        rules.validate()
        moment = _now(now)

        self._check_identity(intent)
        self._check_side(intent, rules)
        self._check_type_support(intent, rules)
        self._check_time(intent, rules, moment)
        self._check_quantity(intent, rules)

        price = self._effective_price(intent)
        self._check_price_signs(intent)
        notional = self._check_notional(intent, rules, price)
        self._check_prices(intent, rules, price)
        self._check_attachments(intent, price)

        return OrderDraft(
            internal_id=f"ord-{uuid4().hex[:20]}",
            intent=intent,
            provider=provider,
            rules=rules,
            notional=notional,
            created_at=moment,
        )

    def _check_identity(self, intent: OrderIntent) -> None:
        if not intent.symbol.strip():
            raise OrderValidationError("symbol_missing", "symbol is required")
        if not intent.strategy_key.strip():
            raise OrderValidationError("strategy_missing", "strategy_key is required")
        if not intent.agent_id.strip():
            raise OrderValidationError("agent_missing", "agent_id is required")
        if not intent.risk_approval_ref.strip():
            raise OrderValidationError(
                "risk_reference_missing",
                "an order must cite the Hard Risk approval it was built from",
            )
        if not intent.idempotency_key.strip():
            raise OrderValidationError("idempotency_key_missing", "idempotency_key is required")
        if len(intent.idempotency_key) > 96:
            raise OrderValidationError("idempotency_key_too_long", "idempotency_key exceeds 96 chars")

    def _check_side(self, intent: OrderIntent, rules: InstrumentRules) -> None:
        if intent.side not in rules.allowed_sides:
            allowed = ", ".join(sorted(side.value for side in rules.allowed_sides)) or "none"
            raise OrderValidationError(
                "side_unsupported",
                f"{intent.side.value} is not permitted for {rules.symbol}; venue allows {allowed}",
            )

    def _check_type_support(self, intent: OrderIntent, rules: InstrumentRules) -> None:
        if intent.order_type not in rules.order_types:
            supported = ", ".join(sorted(item.value for item in rules.order_types))
            raise OrderValidationError(
                "order_type_unsupported",
                f"{intent.order_type.value} is not offered for {rules.symbol}; venue offers {supported}",
            )
        if intent.reduce_only and not rules.supports_reduce_only:
            raise OrderValidationError(
                "reduce_only_unsupported",
                f"{rules.symbol} does not support reduce-only orders",
            )
        if intent.order_type is OrderType.BRACKET and not rules.supports_bracket:
            raise OrderValidationError(
                "bracket_unsupported", f"{rules.symbol} does not support bracket orders"
            )

    def _check_time(self, intent: OrderIntent, rules: InstrumentRules, moment: datetime) -> None:
        if intent.time_in_force not in rules.time_in_force:
            raise OrderValidationError(
                "time_in_force_unsupported",
                f"{intent.time_in_force.value} is not offered for {rules.symbol}",
            )
        if intent.time_in_force is TimeInForce.GTD and intent.expires_at is None:
            raise OrderValidationError("expiry_missing", "GTD requires expires_at")
        if intent.expires_at is not None:
            expires = _now(intent.expires_at)
            if expires <= moment:
                raise OrderValidationError("expiry_in_past", "expires_at must be in the future")

    def _check_quantity(self, intent: OrderIntent, rules: InstrumentRules) -> None:
        quantity = intent.quantity
        if quantity <= ZERO:
            raise OrderValidationError("quantity_not_positive", "quantity must be positive")
        if quantity < rules.min_quantity:
            raise OrderValidationError(
                "quantity_below_minimum",
                f"{quantity} is below the venue minimum {rules.min_quantity}",
            )
        if rules.max_quantity is not None and quantity > rules.max_quantity:
            raise OrderValidationError(
                "quantity_above_maximum",
                f"{quantity} exceeds the venue maximum {rules.max_quantity}",
            )
        if not rules.aligns_quantity(quantity):
            raise OrderValidationError(
                "quantity_not_aligned",
                f"{quantity} is not a multiple of the venue step {rules.quantity_step}",
            )

    def _effective_price(self, intent: OrderIntent) -> Decimal | None:
        return intent.price if intent.price is not None else intent.reference_price

    def _check_notional(self, intent: OrderIntent, rules: InstrumentRules, price: Decimal | None) -> Decimal:
        if price is None:
            raise OrderValidationError(
                "reference_price_missing",
                "a reference price is required to value the order and check the venue minimum",
            )
        notional = intent.quantity * price * rules.contract_multiplier
        if notional < rules.min_notional:
            raise OrderValidationError(
                "notional_below_minimum",
                f"notional {notional} is below the venue minimum {rules.min_notional}",
            )
        return notional

    @staticmethod
    def _check_price_signs(intent: OrderIntent) -> None:
        for label, value in (
            ("price", intent.price),
            ("stop_price", intent.stop_price),
            ("take_profit_price", intent.take_profit_price),
        ):
            if value is not None and value <= ZERO:
                raise OrderValidationError(f"{label}_not_positive", f"{label} must be positive")

    def _check_prices(self, intent: OrderIntent, rules: InstrumentRules, price: Decimal | None) -> None:
        if intent.order_type in PRICE_REQUIRED and intent.price is None:
            raise OrderValidationError("price_missing", f"{intent.order_type.value} requires a limit price")
        if intent.order_type in STOP_REQUIRED and intent.stop_price is None:
            raise OrderValidationError("stop_missing", f"{intent.order_type.value} requires a stop price")
        for label, value in (
            ("price", intent.price),
            ("stop_price", intent.stop_price),
            ("take_profit_price", intent.take_profit_price),
        ):
            if value is None:
                continue
            if not rules.aligns_price(value):
                raise OrderValidationError(
                    f"{label}_not_aligned",
                    f"{label} {value} is not a multiple of the tick {rules.tick_size}",
                )
        self._check_stop_direction(intent, price)

    def _check_stop_direction(self, intent: OrderIntent, price: Decimal | None) -> None:
        """A stop's valid side depends on whether it opens or protects a position.

        A stop entry sits beyond the market (buy above, sell below). A protective
        stop sits behind it (buy below, sell above), which is why the same
        ``STOP`` type has opposite rules for ``reduce_only`` orders.
        """

        anchor = price if price is not None else intent.stop_price
        if anchor is None:
            return
        if intent.stop_price is not None:
            self._check_stop_side(intent, anchor)
        self._check_take_profit_side(intent, anchor)

    def _check_stop_side(self, intent: OrderIntent, anchor: Decimal) -> None:
        stop_entry = intent.order_type in STOP_REQUIRED and not intent.reduce_only
        if intent.stop_price is None:
            return
        if stop_entry:
            if intent.side is OrderSide.BUY and intent.stop_price <= anchor:
                raise OrderValidationError(
                    "stop_wrong_side", "a buy stop entry must sit above the reference price"
                )
            if intent.side is OrderSide.SELL and intent.stop_price >= anchor:
                raise OrderValidationError(
                    "stop_wrong_side", "a sell stop entry must sit below the reference price"
                )
        else:
            if intent.side is OrderSide.BUY and intent.stop_price >= anchor:
                raise OrderValidationError(
                    "stop_wrong_side", "a protective buy stop must sit below the reference price"
                )
            if intent.side is OrderSide.SELL and intent.stop_price <= anchor:
                raise OrderValidationError(
                    "stop_wrong_side", "a protective sell stop must sit above the reference price"
                )

    def _check_take_profit_side(self, intent: OrderIntent, anchor: Decimal) -> None:
        if intent.take_profit_price is not None:
            if intent.side is OrderSide.BUY and intent.take_profit_price <= anchor:
                raise OrderValidationError(
                    "take_profit_wrong_side",
                    "a buy take-profit must sit above the reference price",
                )
            if intent.side is OrderSide.SELL and intent.take_profit_price >= anchor:
                raise OrderValidationError(
                    "take_profit_wrong_side",
                    "a sell take-profit must sit below the reference price",
                )

    def _check_attachments(self, intent: OrderIntent, price: Decimal | None) -> None:
        if intent.order_type is OrderType.BRACKET and (
            intent.stop_price is None or intent.take_profit_price is None
        ):
            raise OrderValidationError(
                "bracket_incomplete", "a bracket order needs both a stop and a take-profit"
            )
        if intent.order_type is OrderType.STOP_LIMIT and price is None:
            raise OrderValidationError("price_missing", "stop-limit requires a limit price")
        if intent.order_type is OrderType.CLOSE_POSITION and intent.reduce_only is False:
            raise OrderValidationError(
                "close_requires_reduce_only",
                "a close-position order must be reduce-only",
            )
        if intent.order_type is OrderType.PARTIAL_CLOSE and intent.reduce_only is False:
            raise OrderValidationError(
                "partial_close_requires_reduce_only",
                "a partial close must be reduce-only",
            )
