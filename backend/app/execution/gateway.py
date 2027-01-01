"""The execution gateway: the only path from an intent to a venue.

Order of authority, and why it is that order:

1. **Mode pre-check** refuses research, backtest and a disabled live mode before
   any work is done.
2. **Idempotency** returns the stored result for a key that already exists, so a
   retried request cannot place a second order.
3. **Evidence** is read from the database, never from the caller: the operator
   kill switch, the strategy's proof-gate standing, and the age of the quote.
4. **Hard Risk** evaluates independently and may veto. Its ``approved_size`` is a
   notional cap, handed to sizing rather than applied here.
5. **Routing** selects a venue that has demonstrated the capability the order
   needs, or refuses with a reason. It runs before sizing because the venue owns
   the contract specification the size depends on.
6. **Sizing** turns the approved notional, the equity, the stop and the venue's
   specification into a quantity, and refuses when the budget cannot buy the
   smallest order the venue accepts.
7. **Mode authorization** consumes the risk approval and the sized quantity; the
   existing gate still applies its own checks and records its decision.
8. **Construction** validates the order against that venue's rules without
   repairing it.
9. **Submission, capture, reconciliation** walk the lifecycle and record every
   edge in ``order_events``.

The gateway itself does not perform network I/O. Paper uses the deterministic simulator; live execution may
receive one account-scoped adapter resolved from that user's encrypted connection. The adapter must independently
prove the capabilities required by the router before any live order can be transmitted.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.enums import (
    AuditOutcome,
    ExecutionMode,
    OrderSide,
    OrderState,
    OrderType,
)
from app.execution import evidence as evidence_gate
from app.execution import lifecycle, modes
from app.execution.contracts import (
    Discrepancy,
    ExecutionAdapter,
    ExecutionCapability,
    ExecutionContractError,
    InstrumentRules,
    NoEligibleVenue,
    OrderDraft,
    OrderIntent,
    ReconciliationReport,
    VenueError,
    VenueErrorClass,
    VenueFill,
)
from app.execution.orders import OrderBuilder, OrderValidationError
from app.execution.router import ExecutionRouter, RoutingDecision, VenueHealth
from app.execution.sizing import SizingOutcome, size_position
from app.intelligence import temperament as temperament_rules
from app.markets import quotes as quote_gate
from app.markets import sizing as market_sizing
from app.models import (
    BrokerConnection,
    Execution,
    ExecutionReconciliation,
    LiveActivation,
    Order,
    OrderEvent,
    Position,
)
from app.orchestration.risk_guardian import RiskContext, RiskDecision, RiskGuardian
from app.security.audit import record_audit

ZERO = Decimal("0")
BPS = Decimal("10000")

#: Legacy coarse status, kept in sync so readers of the old column keep working.
LEGACY_STATUS: dict[OrderState, str] = {
    OrderState.CREATED: "pending",
    OrderState.VALIDATING: "pending",
    OrderState.RISK_APPROVED: "pending",
    OrderState.ROUTING: "pending",
    OrderState.READY_TO_SUBMIT: "pending",
    OrderState.SUBMITTED: "submitted",
    OrderState.ACKNOWLEDGED: "submitted",
    OrderState.PARTIALLY_FILLED: "partially_filled",
    OrderState.FILLED: "filled",
    OrderState.CANCEL_PENDING: "submitted",
    OrderState.CANCELLED: "cancelled",
    OrderState.REJECTED: "rejected",
    OrderState.EXPIRED: "cancelled",
    OrderState.FAILED: "rejected",
    OrderState.UNKNOWN: "submitted",
}

EXECUTING_MODES = (ExecutionMode.PAPER, ExecutionMode.SANDBOX, ExecutionMode.LIVE)


class GatewayError(ValueError):
    """A request cannot be accepted at all (bad mode, wrong owner, no order)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass
class GatewayOutcome:
    order: Order
    state: OrderState
    risk: RiskDecision | None = None
    routing: RoutingDecision | None = None
    fills: tuple[VenueFill, ...] = ()
    reconciliation: ReconciliationReport | None = None
    replayed: bool = False
    reasons: tuple[str, ...] = ()

    @property
    def accepted(self) -> bool:
        return self.state not in (
            OrderState.REJECTED,
            OrderState.FAILED,
            OrderState.CANCELLED,
            OrderState.EXPIRED,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "order_id": self.order.id,
            "state": self.state.value,
            "accepted": self.accepted,
            "provider": self.order.provider,
            "provider_order_id": self.order.provider_order_id,
            "risk_verdict": None if self.risk is None else self.risk.verdict.value,
            "routing": None if self.routing is None else self.routing.as_dict(),
            "fills": len(self.fills),
            "reconciliation": None if self.reconciliation is None else self.reconciliation.as_dict(),
            "replayed": self.replayed,
            "reasons": list(self.reasons),
        }


class ExecutionGateway:
    def __init__(
        self,
        adapters: tuple[ExecutionAdapter, ...],
        *,
        risk: RiskGuardian | None = None,
        builder: OrderBuilder | None = None,
        duplicate_window: timedelta = timedelta(seconds=60),
        authorizer: object | None = None,
        require_approval: bool = False,
    ) -> None:
        self.router = ExecutionRouter(adapters)
        self.risk = risk or RiskGuardian()
        # Per-process ordering memory: a replayed or reordered provider tick
        # must not be accepted twice as if it were new.
        self.quotes = quote_gate.QuoteLedger()
        self.builder = builder or OrderBuilder()
        self.duplicate_window = duplicate_window
        # Optional standing authorization. When present, a refusal is raised before an order
        # row exists, so a failed screen has nothing to reach a venue with.
        self.authorizer = authorizer
        #: Set on the gateway that serves live traffic: a live intent without a bound approval is refused outright.
        self.require_approval = require_approval

    # -- submission ---------------------------------------------------------

    def submit(
        self,
        session: Session,
        *,
        user_id: int,
        intent: OrderIntent,
        risk_context: RiskContext,
        account: object | None = None,
        actor: str = "execution.gateway",
        now: datetime | None = None,
        approval: object | None = None,
    ) -> GatewayOutcome:
        """Place an order.

        ``account`` is an :class:`~app.execution.context.AccountContext` plus its adapter. A live or sandbox intent
        without one is refused, because a process-scoped adapter cannot know whose credential it is holding. Paper mode
        continues to use the registered simulator.
        """
        moment = now or datetime.now(UTC)
        self._check_mode(intent)
        context, adapter = self._account_scope(user_id=user_id, intent=intent, account=account)

        existing = self._by_key(session, intent.idempotency_key)
        if existing is not None:
            if existing.user_id != user_id:
                raise GatewayError("idempotency_conflict", "that key belongs to another user")
            return self._replay(session, existing)

        if self.authorizer is not None:
            decision = self.authorizer.from_intent(intent, risk_context)  # type: ignore[attr-defined]
            if not decision.allowed:
                raise GatewayError("authorization_denied", ",".join(decision.codes))

        self._check_approval(
            approval,
            session=session,
            intent=intent,
            user_id=user_id,
            connection_id=getattr(context, "connection_id", None),
            moment=moment,
        )

        if intent.mode is ExecutionMode.LIVE:
            selected_connection_id = getattr(context, "connection_id", None)
            selected_connection = session.scalar(
                select(BrokerConnection.id).where(
                    BrokerConnection.id == selected_connection_id,
                    BrokerConnection.user_id == user_id,
                    BrokerConnection.provider == getattr(context, "venue", ""),
                    BrokerConnection.environment == getattr(context, "environment", "live"),
                )
            )
            if selected_connection is None:
                raise GatewayError(
                    "connection_not_found",
                    "live execution requires an owned connection matching the selected provider and environment",
                )
            activation = session.execute(
                select(LiveActivation).where(
                    LiveActivation.user_id == user_id,
                    LiveActivation.venue == getattr(context, "venue", ""),
                    LiveActivation.environment == getattr(context, "environment", "live"),
                    LiveActivation.connection_id == selected_connection_id,
                    LiveActivation.active.is_(True),
                )
            ).scalar_one_or_none()
            if activation is None:
                raise GatewayError(
                    "live_not_activated",
                    "the account owner has not activated live trading for this venue and environment",
                )

        order = self._new_order(user_id=user_id, intent=intent, moment=moment)
        if context is not None:
            order.connection_id = getattr(context, "connection_id", None)
            order.connection_label = getattr(context, "connection_label", None)
            order.connection_method = getattr(context, "method", None)
        session.add(order)
        try:
            session.commit()
        except IntegrityError:
            # A concurrent request used the same key first; return its order.
            session.rollback()
            raced = self._by_key(session, intent.idempotency_key)
            if raced is None:
                raise
            return self._replay(session, raced)
        session.refresh(order)
        if approval is not None:
            claim = getattr(approval, "consume", None)
            if callable(claim) and not claim(session, order_id=order.id, now=moment):
                self._reject(
                    session,
                    order,
                    "approval_consumed",
                    "that risk approval was already used for another order",
                    actor=actor,
                    now=moment,
                )
                raise GatewayError(
                    "approval_consumed", "that risk approval was already used for another order"
                )
        self._move(session, order, OrderState.VALIDATING, actor=actor, reason="request accepted", now=moment)

        duplicate = self._duplicate(session, order, moment)
        if duplicate is not None:
            return self._reject(session, order, "duplicate_order", duplicate, actor=actor, now=moment)

        try:
            provenance = quote_gate.QuoteProvenance(intent.quote_provenance)
        except ValueError:
            provenance = quote_gate.QuoteProvenance.UNKNOWN
        ordering = self.quotes.observe(
            quote_gate.QuoteStamp(
                symbol=intent.symbol,
                source=intent.quote_source,
                provider_time=intent.quote_at,
                sequence=intent.quote_sequence,
                provenance=provenance,
            )
        )
        found = evidence_gate.collect(
            session,
            mode=intent.mode,
            division=intent.division.value,
            symbol=intent.symbol,
            strategy_key=intent.strategy_key,
            quote_at=intent.quote_at,
            now=moment,
            quote_source=intent.quote_source,
            quote_sequence=intent.quote_sequence,
            quote_provenance=provenance,
            ordering_issues=ordering,
        )
        order.evidence = found.as_dict()
        # The caller may tighten these flags but never loosen them: a strategy
        # can pause itself, and only the database can clear the operator's kill
        # switch or grant a proof gate.
        risk_context = replace(
            risk_context,
            kill_switch=found.kill_switch or risk_context.kill_switch,
            strategy_approved=found.strategy_approved and risk_context.strategy_approved,
            data_fresh=found.data_fresh and risk_context.data_fresh,
        )

        decision = self.risk.evaluate(risk_context)
        order.risk_verdict = decision.verdict.value
        if decision.veto or decision.approved_size <= ZERO:
            return self._reject(
                session,
                order,
                "risk_blocked",
                "; ".join(decision.reasons),
                actor="risk.guardian",
                now=moment,
                risk=decision,
            )

        self._move(
            session,
            order,
            OrderState.RISK_APPROVED,
            actor="risk.guardian",
            reason=decision.reasons[0],
            now=moment,
        )

        self._move(session, order, OrderState.ROUTING, actor=actor, reason="selecting venue", now=moment)
        if adapter is not None:
            order.connection_id = context.connection_id  # type: ignore[union-attr]
            order.connection_label = context.connection_label  # type: ignore[union-attr]
            order.connection_method = context.method  # type: ignore[union-attr]
            session.commit()
        router = self.router if adapter is None else ExecutionRouter((adapter,))
        route_health = self._health() if adapter is None else {adapter.provider: adapter.health()}
        try:
            routing = router.route(intent, health=route_health)
        except NoEligibleVenue as exc:
            return self._reject(
                session,
                order,
                "no_eligible_venue",
                self._venue_reason(exc),
                actor="execution.router",
                now=moment,
                risk=decision,
            )

        # Size against the rules of the venue that will actually accept the order.
        capped, failure, sized_reason, sizing = self._size_order(
            intent, decision, routing.rules, risk_context
        )
        if capped is None or failure is not None or sizing is None:
            return self._reject(
                session,
                order,
                failure or "sizing_refused",
                sized_reason,
                actor="execution.sizing",
                now=moment,
                risk=decision,
            )
        intent = capped
        order.sizing_method = sizing.method
        order.sizing_detail = sizing.as_dict()
        order.risk_approval_ref = intent.risk_approval_ref

        gate = modes.authorize(
            session,
            modes.ExecutionRequest(
                mode=intent.mode,
                division=intent.division.value,
                symbol=intent.symbol,
                size=intent.quantity * (intent.price or intent.reference_price or ZERO),
                risk_approved=True,
                scope="global",
            ),
            live_enabled=settings.live_trading_enabled,
            now=moment,
        )
        if not gate.allowed:
            return self._reject(
                session, order, "mode_gate", gate.reason, actor="execution.gate", now=moment, risk=decision
            )

        try:
            draft = self.builder.build(intent, routing.rules, provider=routing.provider, now=moment)
        except OrderValidationError as exc:
            return self._reject(
                session, order, exc.code, exc.message, actor="execution.builder", now=moment, risk=decision
            )

        problem = self._position_problem(routing.adapter, draft)
        if problem is not None:
            return self._reject(
                session,
                order,
                "position_mismatch",
                problem,
                actor="execution.builder",
                now=moment,
                risk=decision,
            )

        self._apply_draft(session, order, draft, routing)
        self._move(
            session,
            order,
            OrderState.READY_TO_SUBMIT,
            actor=actor,
            reason=routing.reason,
            now=moment,
            detail={"rejected_venues": routing.rejected, "sizing": sized_reason or sizing.method},
        )
        return self._transmit(session, order, draft, routing, decision, actor=actor, now=moment)

    def cancel(
        self,
        session: Session,
        *,
        order_id: int,
        user_id: int,
        actor: str = "execution.gateway",
        now: datetime | None = None,
    ) -> GatewayOutcome:
        moment = now or datetime.now(UTC)
        order = session.get(Order, order_id)
        if order is None or order.user_id != user_id:
            raise GatewayError("order_not_found", f"no order {order_id}")
        state = self._state(order)
        if state is OrderState.CANCEL_PENDING:
            raise GatewayError(
                "cancel_pending",
                "the previous cancellation is unresolved; refresh provider status before retrying",
            )
        if not lifecycle.is_working(state):
            raise GatewayError("order_not_cancellable", f"order is {state.value}")
        adapter = self._adapter_for_order(session, order)
        if adapter is None or order.provider_order_id is None:
            raise GatewayError("venue_unknown", "no account-scoped venue adapter for this order")

        self._move(
            session, order, OrderState.CANCEL_PENDING, actor=actor, reason="cancel requested", now=moment
        )
        try:
            status = adapter.cancel(order.provider_order_id)
            status.validate()
            if status.provider_order_id != order.provider_order_id:
                raise ExecutionContractError("cancel response belongs to a different provider order")
        except Exception as exc:  # noqa: BLE001 - cancel outcome may be ambiguous after network I/O
            # The cancel request may have reached the venue. Keep CANCEL_PENDING and
            # require a status refresh/reconciliation; never infer CANCELLED or retry blindly.
            order.last_error = f"cancel_outcome_unknown: {exc}"[:256]
            session.commit()
            self._audit(
                session,
                user_id=user_id,
                action="execution.cancel",
                order=order,
                outcome=AuditOutcome.FAILURE,
                detail={"error_class": str(getattr(exc, "kind", getattr(exc, "error_class", "unknown")))},
            )
            return GatewayOutcome(
                order=order,
                state=OrderState.CANCEL_PENDING,
                reasons=(str(exc), "refresh provider status before retrying cancellation"),
            )
        fills = self._capture(session, order, adapter)
        if status.state is OrderState.CANCELLED:
            self._move(session, order, OrderState.CANCELLED, actor=actor, reason=status.reason, now=moment)
        elif status.state is OrderState.FILLED:
            self._move(
                session, order, OrderState.FILLED, actor=actor, reason="filled before cancel", now=moment
            )
        elif status.state is OrderState.PARTIALLY_FILLED:
            self._move(
                session,
                order,
                OrderState.PARTIALLY_FILLED,
                actor=actor,
                reason=status.reason or "partially filled",
                now=moment,
            )
        else:
            self._move(
                session,
                order,
                OrderState.ACKNOWLEDGED,
                actor=actor,
                reason=status.reason or "venue refused cancellation",
                now=moment,
            )
        session.commit()
        self._audit(
            session, user_id=user_id, action="execution.cancel", order=order, outcome=AuditOutcome.SUCCESS
        )
        return GatewayOutcome(
            order=order,
            state=self._state(order),
            fills=fills,
            reasons=(status.reason,) if status.reason else (),
        )

    def refresh(
        self,
        session: Session,
        *,
        order_id: int,
        user_id: int,
        actor: str = "execution.gateway",
        now: datetime | None = None,
    ) -> GatewayOutcome:
        """Ask the venue what happened and record any fill it has since reported."""

        moment = now or datetime.now(UTC)
        order = session.get(Order, order_id)
        if order is None or order.user_id != user_id:
            raise GatewayError("order_not_found", f"no order {order_id}")
        state = self._state(order)
        if not lifecycle.is_working(state):
            return GatewayOutcome(order=order, state=state, reasons=("order is not working",))
        adapter = self._adapter_for_order(session, order)
        if adapter is None or order.provider_order_id is None:
            raise GatewayError("venue_unknown", "no account-scoped venue adapter for this order")

        try:
            status = adapter.status(order.provider_order_id)
            status.validate()
            if status.provider_order_id != order.provider_order_id:
                raise ExecutionContractError("status response belongs to a different provider order")
        except Exception as exc:  # noqa: BLE001 - failed reads cannot establish provider state
            # A failed read is not evidence that an order disappeared or failed.
            order.last_error = f"status_unavailable: {exc}"[:256]
            session.commit()
            return GatewayOutcome(
                order=order,
                state=state,
                reasons=(str(exc), "provider state remains unverified"),
            )
        fills = self._capture(session, order, adapter)
        session.flush()
        filled = sum(
            (
                row.filled_quantity
                for row in session.scalars(select(Execution).where(Execution.order_id == order.id))
            ),
            ZERO,
        )
        if status.state is OrderState.REJECTED:
            return self._reject(
                session, order, "venue_rejected", status.reason or "venue rejected", actor=actor, now=moment
            )
        if filled >= order.quantity and filled > ZERO:
            self._move(
                session, order, OrderState.FILLED, actor=actor, reason="venue reports full fill", now=moment
            )
        elif filled > ZERO:
            self._move(
                session,
                order,
                OrderState.PARTIALLY_FILLED,
                actor=actor,
                reason="venue reports a partial fill",
                now=moment,
            )
        elif status.state is OrderState.CANCELLED:
            self._move(session, order, OrderState.CANCELLED, actor=actor, reason=status.reason, now=moment)
        elif status.state is OrderState.EXPIRED:
            self._move(session, order, OrderState.EXPIRED, actor=actor, reason=status.reason, now=moment)
        elif state is OrderState.UNKNOWN:
            self._move(
                session,
                order,
                OrderState.ACKNOWLEDGED,
                actor=actor,
                reason="venue confirms the order exists",
                now=moment,
            )
        elif state is OrderState.CANCEL_PENDING and status.state in {
            OrderState.SUBMITTED,
            OrderState.ACKNOWLEDGED,
        }:
            self._move(
                session,
                order,
                OrderState.ACKNOWLEDGED,
                actor=actor,
                reason="venue confirms the order is still working; cancel was not confirmed",
                now=moment,
            )
        session.commit()
        return GatewayOutcome(order=order, state=self._state(order), fills=fills)

    def _check_approval(
        self,
        approval: object | None,
        *,
        session: Session,
        intent: OrderIntent,
        user_id: int,
        connection_id: int | None,
        moment: datetime,
    ) -> None:
        """A supplied approval must be for this exact order. A missing one is refused when the gateway demands it."""
        if approval is None:
            if self.require_approval and intent.mode in {ExecutionMode.LIVE, ExecutionMode.SANDBOX}:
                raise GatewayError(
                    "risk_approval_required",
                    f"{intent.mode.value} execution requires a bound, single-order risk approval",
                )
            return
        if getattr(approval, "veto", False):
            codes = ",".join(getattr(approval, "reason_codes", ()))
            raise GatewayError("risk_veto", codes or "hard risk blocked this order")
        matches = getattr(approval, "matches", None)
        if not callable(matches) or not matches(
            intent, user_id=user_id, connection_id=connection_id, now=moment
        ):
            raise GatewayError("approval_binding_mismatch", "that approval was not issued for this order")

    # -- reconciliation -----------------------------------------------------

    def reconcile(
        self,
        session: Session,
        *,
        provider: str,
        account_id: int | None = None,
        connection_id: int | None = None,
        user_id: int | None = None,
        now: datetime | None = None,
        adapter: ExecutionAdapter | None = None,
    ) -> ReconciliationReport:
        moment = now or datetime.now(UTC)
        query = select(Order).where(Order.provider == provider, Order.provider_order_id.is_not(None))
        if provider != "simulated":
            known_adapter = adapter or self._adapter(provider)
            if known_adapter is None:
                raise GatewayError("venue_unknown", f"no adapter for {provider}")
            if user_id is None:
                raise GatewayError(
                    "user_scope_required",
                    "provider reconciliation must be scoped to the requesting owner",
                )
            if connection_id is None:
                raise GatewayError(
                    "connection_selection_required",
                    "provider reconciliation requires the exact owned connection_id",
                )
        if user_id is not None:
            query = query.where(Order.user_id == user_id)
        if account_id is not None:
            query = query.where(Order.account_id == account_id)
        if connection_id is not None:
            query = query.where(Order.connection_id == connection_id)
        orders = list(session.scalars(query))
        connection_ids = {order.connection_id for order in orders}
        if connection_id is None and len(connection_ids) > 1:
            raise GatewayError(
                "connection_selection_required",
                "reconciliation spans multiple broker connections; select one connection_id",
            )
        if adapter is None and orders:
            adapter = self._adapter_for_order(session, orders[0])
        if adapter is None and not orders:
            adapter = self._adapter(provider)
        if adapter is None:
            raise GatewayError("venue_unknown", f"no account-scoped adapter for {provider}")
        discrepancies: list[Discrepancy] = []
        fills_checked = 0

        for order in orders:
            assert order.provider_order_id is not None
            order_adapter = adapter if adapter is not None else self._adapter_for_order(session, order)
            if order_adapter is None:
                raise GatewayError("venue_unknown", f"no account-scoped adapter for {provider}")
            try:
                venue_fills = order_adapter.fills(order.provider_order_id, symbol=order.symbol)
            except Exception as exc:  # noqa: BLE001 - reconciliation must expose every provider read failure
                discrepancies.append(
                    Discrepancy(
                        "provider_read_failed",
                        f"{order.provider_order_id}: provider fill state unavailable: {exc}",
                        "critical",
                    )
                )
                continue
            valid_venue_fills: list[VenueFill] = []
            for fill in venue_fills:
                try:
                    fill.validate()
                except ExecutionContractError as exc:
                    discrepancies.append(
                        Discrepancy(
                            "invalid_provider_fill",
                            f"{order.provider_order_id}: provider returned an invalid fill: {exc}",
                            "critical",
                        )
                    )
                    continue
                valid_venue_fills.append(fill)
            fills_checked += len(valid_venue_fills)
            stored = {
                row.provider_execution_id: row
                for row in session.scalars(select(Execution).where(Execution.order_id == order.id))
            }
            venue_ids = {fill.provider_execution_id for fill in valid_venue_fills}
            for fill in valid_venue_fills:
                if fill.provider_execution_id not in stored:
                    discrepancies.append(
                        Discrepancy(
                            "missing_fill",
                            f"{order.provider_order_id}: {fill.provider_execution_id} is at the venue only",
                            "critical",
                        )
                    )
            for execution_id in sorted({key for key in set(stored) - venue_ids if key}):
                discrepancies.append(
                    Discrepancy(
                        "unknown_fill",
                        f"{order.provider_order_id}: {execution_id} is stored but the venue does not report it",
                        "critical",
                    )
                )
            venue_total = sum((fill.quantity for fill in valid_venue_fills), ZERO)
            stored_total = sum((row.filled_quantity for row in stored.values()), ZERO)
            if venue_total != stored_total:
                discrepancies.append(
                    Discrepancy(
                        "quantity_mismatch",
                        f"{order.provider_order_id}: stored {stored_total}, venue {venue_total}",
                        "critical",
                    )
                )

        if (
            account_id is not None
            and ExecutionCapability.VERIFIED_POSITION_ACCESS in adapter.capability_names()
        ):
            try:
                discrepancies.extend(self._position_discrepancies(session, adapter, account_id))
            except Exception as exc:  # noqa: BLE001 - a failed position read is not an empty portfolio
                discrepancies.append(
                    Discrepancy(
                        "provider_position_read_failed",
                        f"provider position state unavailable: {exc}",
                        "critical",
                    )
                )

        report = ReconciliationReport(
            provider=provider,
            checked_at=moment,
            orders_checked=len(orders),
            fills_checked=fills_checked,
            discrepancies=tuple(discrepancies),
        )
        connection = session.get(BrokerConnection, connection_id) if connection_id is not None else None
        if connection_id is not None and (
            connection is None
            or connection.user_id != user_id
            or connection.provider != provider
        ):
            raise GatewayError(
                "connection_scope_mismatch",
                "reconciliation requires the exact owned connection for this provider",
            )
        session.add(
            ExecutionReconciliation(
                account_id=account_id,
                user_id=user_id,
                connection_id=connection_id,
                environment=connection.environment if connection is not None else None,
                started_at=moment,
                finished_at=moment,
                provider=provider,
                orders_checked=report.orders_checked,
                fills_checked=report.fills_checked,
                status=report.status,
                discrepancies=[item.as_dict() for item in report.discrepancies],
                created_at=moment,
            )
        )
        session.commit()
        return report

    # -- internals ----------------------------------------------------------

    def _account_scope(
        self, *, user_id: int, intent: OrderIntent, account: object | None
    ) -> tuple[object | None, ExecutionAdapter | None]:
        """Validate the account context. Refuses rather than guessing, before an order row exists."""
        if account is None:
            if intent.mode in {ExecutionMode.LIVE, ExecutionMode.SANDBOX}:
                raise GatewayError(
                    "account_context_required",
                    f"{intent.mode.value} execution needs an account context; a process-scoped adapter cannot know "
                    "whose credential or provider environment it holds",
                )
            return None, None
        context = getattr(account, "context", account)
        adapter = getattr(account, "adapter", None)
        if adapter is None:
            raise GatewayError("account_context_invalid", "the account context carries no adapter")
        if int(getattr(context, "user_id", -1)) != int(user_id):
            raise GatewayError("account_owner_mismatch", "that account belongs to another user")
        if intent.provider is not None and intent.provider != getattr(context, "venue", None):
            raise GatewayError("venue_mismatch", "the intent's provider is not the account's venue")
        if getattr(context, "strategy_key", None) != intent.strategy_key:
            raise GatewayError("strategy_mismatch", "the account context was resolved for another strategy")
        environment = str(getattr(context, "environment", ""))
        if intent.mode is ExecutionMode.LIVE and environment != "live":
            raise GatewayError("environment_mismatch", "live execution requires a live broker connection")
        if intent.mode is ExecutionMode.SANDBOX and environment not in {"demo", "sandbox"}:
            raise GatewayError("environment_mismatch", "sandbox execution requires a demo or sandbox broker connection")
        return context, adapter

    def _check_mode(self, intent: OrderIntent) -> None:
        if intent.mode not in EXECUTING_MODES:
            raise GatewayError(
                "mode_not_executing", f"{intent.mode.value} mode produces evidence, not orders"
            )
        if intent.mode is ExecutionMode.LIVE and not settings.live_trading_enabled:
            raise GatewayError("live_disabled", "live trading is disabled in this deployment")

    def _new_order(self, *, user_id: int, intent: OrderIntent, moment: datetime) -> Order:
        return Order(
            user_id=user_id,
            account_id=intent.account_id,
            provider=intent.provider or "router",
            symbol=intent.symbol,
            side=intent.side.value,
            order_type=intent.order_type.value,
            quantity=intent.quantity,
            limit_price=intent.price,
            status="pending",
            idempotency_key=intent.idempotency_key,
            requested_at=moment,
            updated_at=moment,
            division=intent.division.value,
            agent_id=intent.agent_id,
            strategy_key=intent.strategy_key,
            execution_mode=intent.mode.value,
            state=OrderState.CREATED.value,
            stop_price=intent.stop_price,
            take_profit_price=intent.take_profit_price,
            time_in_force=intent.time_in_force.value,
            expires_at=intent.expires_at,
            risk_approval_ref=intent.risk_approval_ref,
            quote_at=intent.quote_at,
            notional=ZERO,
        )

    def _by_key(self, session: Session, key: str) -> Order | None:
        return session.scalar(select(Order).where(Order.idempotency_key == key))

    def _duplicate(self, session: Session, order: Order, moment: datetime) -> str | None:
        since = moment - self.duplicate_window
        rows = session.scalars(
            select(Order).where(
                Order.id != order.id,
                Order.user_id == order.user_id,
                Order.account_id == order.account_id,
                Order.symbol == order.symbol,
                Order.side == order.side,
                Order.strategy_key == order.strategy_key,
                Order.requested_at >= since,
            )
        ).all()
        for row in rows:
            state = self._state(row)
            if lifecycle.is_working(state) or state is OrderState.FILLED:
                return f"order {row.id} already covers {order.symbol} {order.side} for {order.strategy_key}"
        return None

    def _size_order(
        self,
        intent: OrderIntent,
        decision: RiskDecision,
        rules: InstrumentRules | None,
        context: RiskContext,
    ) -> tuple[OrderIntent | None, str | None, str, SizingOutcome | None]:
        """Size the order from the risk budget, then the venue minimums.

        Delegates every formula to ``app.markets.sizing`` through
        ``app.execution.sizing``. A budget that cannot buy the smallest order the
        venue accepts is a refusal, not a reason to round up.
        """

        price = intent.price or intent.reference_price
        state = temperament_rules.assess(
            drawdown_pct=context.drawdown_pct,
            consecutive_losses=context.consecutive_losses,
            daily_pnl=context.daily_pnl,
            equity=context.equity,
            win_streak=context.win_streak,
        )
        entry = intent.order_type not in (OrderType.CLOSE_POSITION, OrderType.PARTIAL_CLOSE)
        if entry and not state.permits_new_entry():
            return None, "temperament_block", "; ".join(state.reasons), None
        try:
            outcome = size_position(
                quantity_step=rules.quantity_step if rules else Decimal("0.00000001"),
                min_quantity=rules.min_quantity if rules else Decimal("0.00000001"),
                min_notional=rules.min_notional if rules else ZERO,
                tick_size=rules.tick_size if rules else Decimal("0.00000001"),
                approved_notional=state.applied_to(decision.approved_size),
                equity=context.equity,
                entry=price,
                stop=intent.stop_price,
                risk_fraction=intent.risk_fraction,
                spec=rules.spec if rules else None,
                requested_quantity=intent.quantity,
            )
        except market_sizing.RiskBudgetError as exc:
            return None, "risk_cap_below_minimum", str(exc), None
        except market_sizing.SizingError as exc:
            return None, "sizing_input_invalid", str(exc), None

        reason = ""
        if outcome.quantity != intent.quantity:
            reason = f"quantity {intent.quantity} sized to {outcome.quantity} by {outcome.method}"
        if state.reasons:
            joined = "; ".join(state.reasons)
            reason = f"{reason}; temperament: {joined}".lstrip("; ")
            outcome = replace(
                outcome,
                notes=outcome.notes
                + (
                    f"temperament x{state.size_multiplier}: {joined}",
                    f"temperament prohibitions: {', '.join(state.prohibitions) or 'none'}",
                ),
            )
        return replace(intent, quantity=outcome.quantity), None, reason, outcome

    def _position_problem(self, adapter: ExecutionAdapter, draft: OrderDraft) -> str | None:
        if draft.intent.order_type not in (OrderType.CLOSE_POSITION, OrderType.PARTIAL_CLOSE):
            return None
        held = {position.symbol: position.quantity for position in adapter.positions()}
        quantity = held.get(draft.symbol, ZERO)
        if quantity == ZERO:
            return f"no open position in {draft.symbol} to close"
        if draft.quantity > abs(quantity):
            return f"close of {draft.quantity} exceeds the open position {abs(quantity)}"
        if draft.intent.order_type is OrderType.CLOSE_POSITION and draft.quantity != abs(quantity):
            return f"a full close must equal the open position {abs(quantity)}"
        return None

    def _apply_draft(
        self, session: Session, order: Order, draft: OrderDraft, routing: RoutingDecision
    ) -> None:
        order.provider = routing.provider
        order.quantity = draft.quantity
        order.limit_price = draft.intent.price
        order.notional = draft.notional
        order.reference_price = draft.intent.reference_price or draft.intent.price
        order.venue_capability = (
            ExecutionCapability.SIMULATION_ONLY.value
            if (ExecutionCapability.SIMULATION_ONLY in routing.adapter.capability_names())
            else ExecutionCapability.VERIFIED_ORDER_SUBMISSION.value
        )
        session.commit()

    def _transmit(
        self,
        session: Session,
        order: Order,
        draft: OrderDraft,
        routing: RoutingDecision,
        decision: RiskDecision,
        *,
        actor: str,
        now: datetime,
    ) -> GatewayOutcome:
        adapter = routing.adapter
        try:
            ack = adapter.submit(draft)
        except VenueError as exc:
            error_class = exc.error_class.value
            state = (
                OrderState.UNKNOWN
                if exc.error_class in (VenueErrorClass.TRANSIENT, VenueErrorClass.UNKNOWN)
                else OrderState.FAILED
            )
            return self._record_submission_failure(
                session, order, state, str(exc), error_class, decision, routing, actor, now
            )
        except ExecutionContractError as exc:
            # Binance and other adapters may expose provider-specific rejection kinds.
            # An unclassified transport/venue error is ambiguous: never retry it as a new order.
            error_class = str(getattr(exc, "kind", "contract"))
            state = OrderState.UNKNOWN if error_class == "venue_error" else OrderState.FAILED
            return self._record_submission_failure(
                session, order, state, str(exc), error_class, decision, routing, actor, now
            )
        except Exception as exc:  # noqa: BLE001 - adapter boundary must preserve submission uncertainty
            return self._record_submission_failure(
                session, order, OrderState.UNKNOWN, str(exc), "unclassified_adapter_error",
                decision, routing, actor, now
            )

        try:
            ack.validate()
        except ExecutionContractError as exc:
            # A malformed acknowledgement follows a network side effect; the venue may
            # have accepted the order even though its response violates our contract.
            return self._record_submission_failure(
                session, order, OrderState.UNKNOWN, str(exc), "invalid_acknowledgement",
                decision, routing, actor, now
            )
        order.provider_order_id = ack.provider_order_id
        order.submitted_at = now
        self._move(session, order, OrderState.SUBMITTED, actor=actor, reason="submission accepted", now=now)

        if ack.state is OrderState.REJECTED:
            return self._reject(
                session,
                order,
                "venue_rejected",
                "the venue rejected the order",
                actor=actor,
                now=now,
                risk=decision,
                routing=routing,
            )

        order.acknowledged_at = ack.received_at
        self._move(session, order, OrderState.ACKNOWLEDGED, actor=actor, reason="venue acknowledged", now=now)

        fills = self._capture(session, order, adapter)
        total = sum((fill.quantity for fill in fills), ZERO)
        if total > ZERO and total >= draft.quantity:
            self._move(session, order, OrderState.FILLED, actor=actor, reason="filled in full", now=now)
        elif total > ZERO:
            self._move(
                session, order, OrderState.PARTIALLY_FILLED, actor=actor, reason="partially filled", now=now
            )
        session.commit()

        report = self.reconcile(
            session,
            provider=order.provider,
            account_id=order.account_id,
            connection_id=order.connection_id,
            user_id=order.user_id,
            adapter=adapter,
            now=now,
        )
        self._audit(
            session,
            user_id=order.user_id,
            action="execution.submit",
            order=order,
            outcome=AuditOutcome.SUCCESS,
            detail={"fills": len(fills), "reconciliation": report.status},
        )
        return GatewayOutcome(
            order=order,
            state=self._state(order),
            risk=decision,
            routing=routing,
            fills=fills,
            reconciliation=report,
        )

    def _record_submission_failure(
        self,
        session: Session,
        order: Order,
        state: OrderState,
        message: str,
        error_class: str,
        decision: RiskDecision,
        routing: RoutingDecision,
        actor: str,
        now: datetime,
    ) -> GatewayOutcome:
        order.last_error = message[:256]
        self._move(
            session,
            order,
            state,
            actor=actor,
            reason=f"submission outcome {state.value} ({error_class}): {message}",
            now=now,
        )
        session.commit()
        self._audit(
            session,
            user_id=order.user_id,
            action="execution.submit",
            order=order,
            outcome=AuditOutcome.FAILURE,
            detail={"error_class": error_class, "state": state.value},
        )
        return GatewayOutcome(
            order=order,
            state=state,
            risk=decision,
            routing=routing,
            reasons=(
                (message, "reconcile before any resubmission")
                if state is OrderState.UNKNOWN
                else (message,)
            ),
        )

    def _capture(self, session: Session, order: Order, adapter: ExecutionAdapter) -> tuple[VenueFill, ...]:
        assert order.provider_order_id is not None
        try:
            venue_fills = adapter.fills(order.provider_order_id)
        except Exception as exc:  # noqa: BLE001 - provider read failures must not erase order state
            order.last_error = f"fill_capture_unavailable: {exc}"[:256]
            return ()
        stored = {
            row.provider_execution_id
            for row in session.scalars(select(Execution).where(Execution.order_id == order.id))
        }
        recorded: list[VenueFill] = []
        for fill in venue_fills:
            try:
                fill.validate()
            except ExecutionContractError as exc:
                order.last_error = f"invalid_provider_fill: {exc}"[:256]
                continue
            if fill.provider_execution_id in stored:
                continue
            session.add(
                Execution(
                    order_id=order.id,
                    provider=order.provider,
                    provider_execution_id=fill.provider_execution_id,
                    filled_quantity=fill.quantity,
                    fill_price=fill.price,
                    fee=fill.fee,
                    commission=fill.commission,
                    funding=fill.funding,
                    status="filled",
                    raw=dict(fill.raw),
                    executed_at=fill.executed_at,
                    slippage_bps=self._slippage_bps(order, fill),
                    liquidity_role=fill.liquidity_role,
                    verification_status=(
                        "simulated"
                        if ExecutionCapability.SIMULATION_ONLY in adapter.capability_names()
                        else "venue_reported"
                    ),
                )
            )
            self._apply_position(session, order, fill)
            recorded.append(fill)
        session.flush()
        return tuple(recorded)

    @staticmethod
    def _slippage_bps(order: Order, fill: VenueFill) -> Decimal | None:
        reference = order.limit_price or order.reference_price
        if reference is None or reference <= ZERO:
            return None
        direction = Decimal("1") if order.side == OrderSide.BUY.value else Decimal("-1")
        return ((fill.price - reference) / reference * BPS * direction).quantize(Decimal("0.0001"))

    @staticmethod
    def _apply_position(session: Session, order: Order, fill: VenueFill) -> None:
        if order.account_id is None:
            return
        row = session.scalar(
            select(Position).where(
                Position.account_id == order.account_id,
                Position.provider == order.provider,
                Position.symbol == order.symbol,
            )
        )
        signed = fill.quantity if order.side == OrderSide.BUY.value else -fill.quantity
        if row is None:
            row = Position(
                account_id=order.account_id,
                provider=order.provider,
                symbol=order.symbol,
                quantity=ZERO,
                average_price=ZERO,
                opened_at=fill.executed_at,
            )
            session.add(row)
            session.flush()
        held = row.quantity
        new_quantity = held + signed
        if held == ZERO or (held > ZERO) == (signed > ZERO):
            row.average_price = (
                ZERO
                if new_quantity == ZERO
                else ((held * row.average_price) + (signed * fill.price)) / new_quantity
            )
        row.quantity = new_quantity
        if new_quantity == ZERO:
            row.closed_at = fill.executed_at

    def _position_discrepancies(
        self, session: Session, adapter: ExecutionAdapter, account_id: int
    ) -> list[Discrepancy]:
        venue: dict[str, Decimal] = {}
        found: list[Discrepancy] = []
        for position in adapter.positions():
            try:
                position.validate()
            except ExecutionContractError as exc:
                found.append(
                    Discrepancy(
                        "invalid_provider_position",
                        f"provider returned an invalid position: {exc}",
                        "critical",
                    )
                )
                continue
            venue[position.symbol] = position.quantity
        internal = {
            row.symbol: row.quantity
            for row in session.scalars(select(Position).where(Position.account_id == account_id))
        }
        for symbol in sorted(set(venue) | set(internal)):
            if venue.get(symbol, ZERO) != internal.get(symbol, ZERO):
                found.append(
                    Discrepancy(
                        "position_mismatch",
                        f"{symbol}: internal {internal.get(symbol, ZERO)}, venue {venue.get(symbol, ZERO)}",
                        "critical",
                    )
                )
        return found

    def _replay(self, session: Session, order: Order) -> GatewayOutcome:
        fills = tuple(
            VenueFill(
                provider_execution_id=row.provider_execution_id or "",
                quantity=row.filled_quantity,
                price=row.fill_price or ZERO,
                executed_at=row.executed_at,
                fee=row.fee,
                commission=row.commission,
                funding=row.funding,
                liquidity_role=row.liquidity_role,
                raw=dict(row.raw),
            )
            for row in session.scalars(select(Execution).where(Execution.order_id == order.id))
        )
        return GatewayOutcome(
            order=order,
            state=self._state(order),
            fills=fills,
            replayed=True,
            reasons=("idempotency key already used; the stored order was returned",),
        )

    def _reject(
        self,
        session: Session,
        order: Order,
        code: str,
        message: str,
        *,
        actor: str,
        now: datetime,
        risk: RiskDecision | None = None,
        routing: RoutingDecision | None = None,
    ) -> GatewayOutcome:
        order.rejection_reason = f"{code}: {message}"[:256]
        state = self._state(order)
        target = OrderState.REJECTED
        if lifecycle.can_transition(state, target):
            self._move(session, order, target, actor=actor, reason=f"{code}: {message}", now=now)
        else:
            order.state = target.value
            order.status = LEGACY_STATUS[target]
        session.commit()
        self._audit(
            session,
            user_id=order.user_id,
            action="execution.reject",
            order=order,
            outcome=AuditOutcome.DENIED,
            detail={"code": code, "message": message},
        )
        return GatewayOutcome(
            order=order,
            state=target,
            risk=risk,
            routing=routing,
            reasons=(f"{code}: {message}",),
        )

    def _move(
        self,
        session: Session,
        order: Order,
        target: OrderState,
        *,
        actor: str,
        reason: str,
        now: datetime,
        detail: dict[str, object] | None = None,
    ) -> None:
        current = self._state(order)
        if current is target:
            return
        lifecycle.require_transition(current, target)
        order.state = target.value
        order.status = LEGACY_STATUS[target]
        if target is OrderState.FILLED or lifecycle.is_terminal(target):
            order.closed_at = order.closed_at or now
        session.add(
            OrderEvent(
                order_id=order.id,
                from_state=current.value,
                to_state=target.value,
                actor=actor,
                reason=reason[:256],
                detail=dict(detail or {}),
                created_at=now,
            )
        )
        session.commit()

    @staticmethod
    def _state(order: Order) -> OrderState:
        raw = order.state or OrderState.CREATED.value
        try:
            return OrderState(raw)
        except ValueError:
            return OrderState.CREATED

    @staticmethod
    def _venue_reason(exc: NoEligibleVenue) -> str:
        if not exc.rejected:
            return exc.reason
        detail = "; ".join(f"{provider}: {why}" for provider, why in sorted(exc.rejected.items()))
        return f"{exc.reason} ({detail})"

    def _health(self) -> dict[str, VenueHealth]:
        return {adapter.provider: adapter.health() for adapter in self.router.adapters}

    def _adapter_for_order(self, session: Session, order: Order) -> ExecutionAdapter | None:
        """Resolve a follow-up adapter from the exact connection persisted on the order."""
        if order.connection_id is None:
            if order.execution_mode in {ExecutionMode.LIVE.value, ExecutionMode.SANDBOX.value}:
                raise GatewayError(
                    "connection_missing",
                    "live/sandbox order has no persisted broker connection; refusing process-global fallback",
                )
            return self._adapter(order.provider)
        from app.execution.context import resolve_account_context
        from app.models import BrokerConnection

        connection = session.get(BrokerConnection, order.connection_id)
        if (
            connection is None
            or connection.user_id != order.user_id
            or connection.provider != order.provider
        ):
            raise GatewayError(
                "connection_not_found",
                "the order's original broker connection is missing or no longer owned by this user",
            )
        if not order.execution_mode:
            raise GatewayError("execution_mode_invalid", "order has no persisted execution mode")
        if not order.strategy_key:
            raise GatewayError("strategy_missing", "order has no persisted strategy key for account scoping")
        try:
            mode = ExecutionMode(order.execution_mode)
        except ValueError as exc:
            raise GatewayError("execution_mode_invalid", "order has an unknown execution mode") from exc
        scoped = resolve_account_context(
            session,
            user_id=order.user_id,
            venue=order.provider,
            environment=connection.environment,
            strategy_key=order.strategy_key,
            connection_id=connection.id,
            mode=mode,
        )
        return scoped.adapter

    def _adapter(self, provider: str) -> ExecutionAdapter | None:
        for adapter in self.router.adapters:
            if adapter.provider == provider:
                return adapter
        return None

    def _audit(
        self,
        session: Session,
        *,
        user_id: int | None,
        action: str,
        order: Order,
        outcome: AuditOutcome,
        detail: dict[str, object] | None = None,
    ) -> None:
        record_audit(
            action=action,
            actor_user_id=user_id,
            resource_type="order",
            resource_id=order.id,
            outcome=outcome,
            detail={
                "provider": order.provider,
                "symbol": order.symbol,
                "state": order.state,
                **(detail or {}),
            },
            db=session,
        )
