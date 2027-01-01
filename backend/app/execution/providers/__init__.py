"""Per-account live adapters, built from the owner's own credential.

One place decides how a provider becomes a `LiveVenueAdapter`. The adapter is built per user and per environment,
because an adapter that does not know whose account it is cannot be trusted with an order.

Claims stay empty until evidence exists. The wiring being real is not the same as the venue having been verified.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.accounts import instruments, venues
from app.enums import MarketDivision, OrderSide, OrderState, OrderType, TimeInForce
from app.execution.adapters.live import LiveVenueAdapter, ack_for
from app.execution.contracts import (
    ExecutionContractError,
    InstrumentRules,
    OrderDraft,
    SubmissionAck,
    VenueFill,
    VenueHealth,
    VenueOrderStatus,
)
from app.execution.credentials import trading_credential
from app.execution.providers import binance as binance_client
from app.mt5_bridge import Mt5BridgeError
from app.mt5_bridge import account as mt5_account
from app.mt5_bridge import cancel_order as mt5_cancel_order
from app.mt5_bridge import close_position as mt5_close_position
from app.mt5_bridge import history as mt5_history
from app.mt5_bridge import modify_position as mt5_modify_position
from app.mt5_bridge import orders as mt5_orders
from app.mt5_bridge import place_market_order as mt5_place_market_order
from app.mt5_bridge import place_pending_order as mt5_place_pending_order
from app.mt5_bridge import positions as mt5_positions
from app.mt5_bridge import symbols as mt5_symbols


def _rules_for(venue: str):
    def lookup(symbol: str) -> InstrumentRules | None:
        snapshot = instruments.cached(venue)
        if snapshot is None or snapshot.is_stale():
            return None
        rules = snapshot.rules.get(symbol)
        if rules is None:
            return None
        return InstrumentRules(
            symbol=rules.symbol,
            tick_size=rules.tick_size,
            quantity_step=rules.step_size,
            min_quantity=rules.min_qty,
            min_notional=rules.min_notional,
            max_quantity=rules.max_qty or None,
        )

    return lookup


def _decimal(value: object, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _integer(value: object, default: int = 0) -> int:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return default


def _state_for(payload: dict[str, object]) -> OrderState:
    status = str(payload.get("status") or "").upper()
    if status in {"FILLED", "PARTIALLY_FILLED"}:
        return OrderState.FILLED if status == "FILLED" else OrderState.PARTIALLY_FILLED
    if status in {"CANCELED", "CANCELLED", "EXPIRED", "REJECTED"}:
        return OrderState.CANCELLED
    if status in {"NEW", "PENDING_NEW"}:
        return OrderState.SUBMITTED
    return OrderState.SUBMITTED


class BinanceAccountAdapter(LiveVenueAdapter):
    """Binance spot, wired to one account's credential, claiming nothing it has not proven."""

    def __init__(self, client: binance_client.BinanceAccountClient, *, environment: str = "live") -> None:
        self.client = client
        self.environment = environment
        self._symbols: dict[str, str] = {}
        super().__init__(
            "binance",
            divisions=(MarketDivision.CRYPTO,),
            rules_lookup=_rules_for("binance"),
            status_lookup=self._status,
            cancel_lookup=self._cancel,
            fills_lookup=self._venue_fills,
            claims=(),
            health=VenueHealth(connected=True, reason="credential resolved; submission still unverified"),
        )

    def account_balances(self) -> dict[str, tuple[Decimal, Decimal]]:
        """Asset -> (free, locked) from the venue. Raises on failure; an error never becomes an empty balance."""
        payload = self.client.account()
        balances: dict[str, tuple[Decimal, Decimal]] = {}
        for entry in payload.get("balances", []):
            free = Decimal(str(entry.get("free", "0")))
            locked = Decimal(str(entry.get("locked", "0")))
            if free == 0 and locked == 0:
                continue
            balances[str(entry.get("asset"))] = (free, locked)
        return balances

    def account_orders(self) -> tuple[dict[str, object], ...]:
        """Read open orders for this exact Binance credential."""
        payload = self.client.open_orders()
        return tuple(dict(item) for item in payload)

    def _venue_fills(self, provider_order_id: str, symbol: str | None = None) -> tuple[VenueFill, ...]:
        payload = self.client.order_fills(
            symbol=symbol or self._symbol_for(provider_order_id), provider_order_id=provider_order_id
        )
        fills: list[VenueFill] = []
        for item in payload:
            executed_at = datetime.fromtimestamp(int(item.get("time", 0)) / 1000, tz=UTC)
            fills.append(
                VenueFill(
                    provider_execution_id=str(item.get("id")),
                    quantity=Decimal(str(item.get("qty", "0"))),
                    price=Decimal(str(item.get("price", "0"))),
                    executed_at=executed_at,
                    commission=Decimal(str(item.get("commission", "0"))),
                )
            )
        return tuple(fills)

    def _submit(self, draft: OrderDraft) -> SubmissionAck:
        intent = draft.intent
        payload = self.client.submit_order(
            symbol=intent.symbol,
            side=intent.side.value,
            order_type=intent.order_type.value,
            quantity=str(intent.quantity),
            price=str(intent.price)
            if intent.price is not None and intent.order_type is not OrderType.MARKET
            else None,
            client_order_id=intent.idempotency_key[:36] or None,
        )
        provider_order_id = str(payload.get("orderId") or "")
        if provider_order_id:
            self._symbols[provider_order_id] = intent.symbol
        if not provider_order_id:
            raise ExecutionContractError("binance returned no order id; the submission outcome is unknown")
        return ack_for(
            provider_order_id, raw={"status": payload.get("status"), "environment": self.environment}
        )

    def _status(self, provider_order_id: str) -> VenueOrderStatus:
        payload = self.client.order_status(
            symbol=self._symbol_for(provider_order_id), provider_order_id=provider_order_id
        )
        filled = _decimal(payload.get("executedQty"))
        original = _decimal(payload.get("origQty"))
        return VenueOrderStatus(
            provider_order_id=provider_order_id,
            state=_state_for(payload),
            filled_quantity=filled,
            remaining_quantity=max(Decimal("0"), original - filled),
            reason=str(payload.get("status") or ""),
        )

    def _cancel(self, provider_order_id: str) -> VenueOrderStatus:
        payload = self.client.cancel_order(
            symbol=self._symbol_for(provider_order_id), provider_order_id=provider_order_id
        )
        filled = _decimal(payload.get("executedQty"))
        return VenueOrderStatus(
            provider_order_id=provider_order_id,
            state=OrderState.CANCELLED,
            filled_quantity=filled,
            remaining_quantity=Decimal("0"),
            reason="cancelled by the account owner",
        )

    def _symbol_for(self, provider_order_id: str) -> str:
        """Binance needs the symbol on every follow-up call; it is remembered from submission, per adapter instance."""
        return self._symbols.get(provider_order_id, "")


class Mt5AccountAdapter(LiveVenueAdapter):
    """Account-scoped MT5 bridge adapter; deliberately claims no verified execution capability yet."""

    def __init__(self, credentials: dict[str, str], *, environment: str) -> None:
        self.credentials = credentials
        self.environment = environment
        self.mode = "demo" if environment == "demo" else "live"
        super().__init__(
            "mt5",
            divisions=(
                MarketDivision.FOREX,
                MarketDivision.CRYPTO,
                MarketDivision.STOCKS,
                MarketDivision.COMMODITIES,
                MarketDivision.INDICES,
                MarketDivision.METALS,
            ),
            rules_lookup=self._rules,
            submitter=self._submit,
            status_lookup=self._status,
            cancel_lookup=self._cancel,
            fills_lookup=self._fills,
            claims=(),
            health=VenueHealth(
                connected=False,
                reason="MT5 bridge lifecycle is wired per account; broker-demo evidence is still required",
            ),
        )

    def _history(self) -> dict:
        from datetime import timedelta

        now = datetime.now(UTC)
        start = int((now - timedelta(days=365)).timestamp())
        end = int(now.timestamp())
        return asyncio.run(mt5_history(start, end, self.credentials, self.mode))

    def _submit(self, draft: OrderDraft) -> SubmissionAck:
        intent = draft.intent
        try:
            if intent.order_type is OrderType.MARKET:
                payload = asyncio.run(
                    mt5_place_market_order(
                        intent.symbol,
                        intent.side.value,
                        intent.quantity,
                        self.credentials,
                        self.mode,
                        intent.idempotency_key,
                    )
                )
            elif intent.order_type in (OrderType.LIMIT, OrderType.STOP):
                price = intent.price if intent.order_type is OrderType.LIMIT else intent.stop_price
                if price is None:
                    raise ExecutionContractError("MT5 pending order requires a limit/stop price")
                kind = f"{intent.side.value.upper()}_{'LIMIT' if intent.order_type is OrderType.LIMIT else 'STOP'}"
                payload = asyncio.run(
                    mt5_place_pending_order(
                        intent.symbol,
                        intent.side.value,
                        kind,
                        intent.quantity,
                        price,
                        self.credentials,
                        self.mode,
                        intent.idempotency_key,
                    )
                )
            else:
                raise ExecutionContractError(f"MT5 bridge does not support {intent.order_type.value} orders")
        except Mt5BridgeError as exc:
            raise ExecutionContractError(f"MT5 submission failed or is uncertain: {exc}") from exc
        ticket = str(payload.get("ticket", ""))
        if not ticket:
            raise ExecutionContractError("MT5 returned no order ticket; submission outcome is unknown")
        return ack_for(ticket, raw={"mode": self.mode, "symbol": intent.symbol})

    def _status(self, provider_order_id: str) -> VenueOrderStatus:
        current_orders = asyncio.run(mt5_orders(self.credentials, self.mode))
        active = next(
            (item for item in current_orders if str(item.get("ticket", "")) == provider_order_id),
            None,
        )
        if active is not None:
            initial = _decimal(active.get("volume_initial"))
            remaining = _decimal(active.get("volume_current"))
            filled = max(Decimal("0"), initial - remaining)
            state = OrderState.PARTIALLY_FILLED if filled > 0 else OrderState.SUBMITTED
            return VenueOrderStatus(
                provider_order_id=provider_order_id,
                state=state,
                filled_quantity=filled,
                remaining_quantity=max(Decimal("0"), remaining),
                reason="MT5 pending order is active",
            )
        history = self._history()
        rows = history.get("orders", [])
        row = next((item for item in rows if str(item.get("ticket", "")) == provider_order_id), None)
        if row is None:
            raise ExecutionContractError(f"MT5 order {provider_order_id} was not found in the one-year history window")
        state_code = _integer(row.get("state", -1), -1)
        state = {
            1: OrderState.SUBMITTED,
            2: OrderState.CANCELLED,
            3: OrderState.PARTIALLY_FILLED,
            4: OrderState.FILLED,
            5: OrderState.REJECTED,
            6: OrderState.EXPIRED,
        }.get(state_code, OrderState.UNKNOWN)
        initial = _decimal(row.get("volume_initial"))
        order_deals = [
            item for item in history.get("deals", []) if str(item.get("order", "")) == provider_order_id
        ]
        filled = sum((_decimal(item.get("volume")) for item in order_deals), Decimal("0"))
        if state in (OrderState.FILLED, OrderState.PARTIALLY_FILLED) and filled <= 0:
            raise ExecutionContractError(
                f"MT5 order {provider_order_id} reports execution but has no matching deal evidence"
            )
        remaining = max(Decimal("0"), initial - filled)
        return VenueOrderStatus(
            provider_order_id=provider_order_id,
            state=state,
            filled_quantity=filled,
            remaining_quantity=remaining,
            reason=f"MT5 order state={state_code}",
        )

    def _cancel(self, provider_order_id: str) -> VenueOrderStatus:
        try:
            asyncio.run(mt5_cancel_order(provider_order_id, self.credentials, self.mode))
        except Mt5BridgeError as exc:
            raise ExecutionContractError(f"MT5 cancel failed: {exc}") from exc
        return self._status(provider_order_id)

    def account_balances(self) -> dict[str, tuple[Decimal, Decimal]]:
        """Return provider-reported cash balance for this exact MT5 account."""
        try:
            payload = asyncio.run(mt5_account(self.credentials, self.mode))
        except Mt5BridgeError as exc:
            raise ExecutionContractError(f"MT5 account balance read failed: {exc}") from exc
        currency = str(payload.get("currency") or "USD")
        return {currency: (_decimal(payload.get("balance")), Decimal("0"))}

    def account_summary(self) -> dict:
        """Return raw account equity/margin fields without converting them into a risk snapshot."""
        try:
            return asyncio.run(mt5_account(self.credentials, self.mode))
        except Mt5BridgeError as exc:
            raise ExecutionContractError(f"MT5 account summary read failed: {exc}") from exc

    def account_positions(self) -> tuple[dict[str, object], ...]:
        """Read open MT5 positions for this exact broker login."""
        try:
            return tuple(asyncio.run(mt5_positions(self.credentials, self.mode)))
        except Mt5BridgeError as exc:
            raise ExecutionContractError(f"MT5 positions read failed: {exc}") from exc

    def account_orders(self) -> tuple[dict[str, object], ...]:
        """Read open/pending MT5 orders for this exact broker login."""
        try:
            return tuple(asyncio.run(mt5_orders(self.credentials, self.mode)))
        except Mt5BridgeError as exc:
            raise ExecutionContractError(f"MT5 orders read failed: {exc}") from exc

    def close_position(self, position_ticket: str) -> dict:
        """Close one exact MT5 position through the selected account's terminal session."""
        try:
            return asyncio.run(mt5_close_position(position_ticket, self.credentials, self.mode))
        except Mt5BridgeError as exc:
            raise ExecutionContractError(f"MT5 position close failed: {exc}") from exc

    def modify_position(
        self, position_ticket: str, *, stop_loss: Decimal | str = "0", take_profit: Decimal | str = "0"
    ) -> dict:
        """Modify protective stops for one exact MT5 position through the selected account."""
        try:
            return asyncio.run(
                mt5_modify_position(
                    position_ticket,
                    self.credentials,
                    stop_loss=stop_loss,
                    take_profit=take_profit,
                    mode=self.mode,
                )
            )
        except Mt5BridgeError as exc:
            raise ExecutionContractError(f"MT5 position modification failed: {exc}") from exc

    def _fills(self, provider_order_id: str, symbol: str | None = None) -> tuple[VenueFill, ...]:
        history = self._history()
        fills: list[VenueFill] = []
        for row in history.get("deals", []):
            if str(row.get("order", "")) != provider_order_id:
                continue
            if symbol is not None and str(row.get("symbol", "")) != symbol:
                continue
            time_ms = _integer(row.get("time_msc", 0))
            quantity = _decimal(row.get("volume"))
            price = _decimal(row.get("price"))
            execution_id = str(row.get("ticket", ""))
            if time_ms <= 0 or quantity <= 0 or price <= 0 or not execution_id:
                continue
            fills.append(
                VenueFill(
                    provider_execution_id=execution_id,
                    quantity=quantity,
                    price=price,
                    executed_at=datetime.fromtimestamp(time_ms / 1000, tz=UTC),
                    commission=_decimal(row.get("commission")),
                    funding=_decimal(row.get("swap")),
                    raw={"position_id": str(row.get("position_id", ""))},
                )
            )
        return tuple(fills)

    def _rules(self, symbol: str) -> InstrumentRules | None:
        try:
            rows = asyncio.run(mt5_symbols(self.credentials, self.mode))
        except (Mt5BridgeError, RuntimeError):
            return None
        row = next((item for item in rows if str(item.get("symbol", "")) == symbol), None)
        if row is None:
            return None
        try:
            digits = _integer(row.get("digits", 0))
            tick = Decimal(str(row.get("trade_tick_size") or Decimal(1).scaleb(-digits)))
            step = Decimal(str(row.get("volume_step", "0")))
            minimum = Decimal(str(row.get("volume_min", "0")))
            maximum = Decimal(str(row.get("volume_max", "0")))
            trade_mode = int(row.get("trade_mode", -1))
            order_mode = int(row.get("order_mode", 0))
        except (InvalidOperation, TypeError, ValueError):
            return None
        if tick <= 0 or step <= 0 or minimum <= 0 or trade_mode not in (1, 2, 4):
            return None
        allowed_sides = {
            1: frozenset({OrderSide.BUY}),
            2: frozenset({OrderSide.SELL}),
            4: frozenset({OrderSide.BUY, OrderSide.SELL}),
        }[trade_mode]
        order_types: set[OrderType] = set()
        if order_mode & 1:
            order_types.add(OrderType.MARKET)
        if order_mode & 2:
            order_types.add(OrderType.LIMIT)
        if order_mode & 4:
            order_types.add(OrderType.STOP)
        if not order_types:
            return None
        return InstrumentRules(
            symbol=symbol,
            tick_size=tick,
            quantity_step=step,
            min_quantity=minimum,
            max_quantity=maximum if maximum > 0 else None,
            order_types=frozenset(order_types),
            allowed_sides=allowed_sides,
            time_in_force=frozenset({TimeInForce.GTC}),
            source="MT5 terminal symbol_info",
        )


def live_adapter_available(venue: str) -> bool:
    """Whether a provider-specific account-scoped execution adapter is implemented.

    This is deliberately separate from process-global gateway registration: live API
    requests build an adapter from the selected owner's connection at request time.
    """
    return venues.spec_for(venue).execution_adapter


def build_live_adapter(
    session: Session,
    *,
    user_id: int,
    venue: str,
    environment: str = "live",
    label: str | None = None,
    connection_id: int | None = None,
    base_url: str | None = None,
) -> LiveVenueAdapter:
    """Build the live adapter for one account, from that account's encrypted credential."""
    credential = trading_credential(
        session,
        user_id=user_id,
        venue=venue,
        environment=environment,
        label=label,
        connection_id=connection_id,
    )
    if venue == "mt5":
        return Mt5AccountAdapter(dict(credential.values), environment=environment)
    if venue == "binance":
        client = binance_client.BinanceAccountClient(
            api_key=credential.values.get("api_key", ""),
            api_secret=credential.values.get("api_secret", ""),
            base_url=base_url
            or (
                binance_client.SPOT_TESTNET
                if environment in {"demo", "sandbox"}
                else binance_client.SPOT_BASE
            ),
        )
        return BinanceAccountAdapter(client, environment=environment)
    return LiveVenueAdapter(
        venue,
        divisions=(MarketDivision.CRYPTO,),
        rules_lookup=_rules_for(venue),
        health=VenueHealth(connected=False, reason=f"no live adapter is wired for {venue}"),
    )
