"""Execution API.

Every endpoint here is scoped to the calling user: an order belonging to someone
else is reported as missing, not as forbidden, so the API never confirms that
another account's order exists. Live submission resolves an owned BrokerConnection and a separate
TradingAccount before the gateway can reach a venue.
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AliasChoices, BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.enums import ExecutionMode, MarketDivision, OrderSide, OrderState, OrderType, TimeInForce
from app.execution import lifecycle, risk_gate
from app.execution.contracts import ROUTABLE_BY_MODE, OrderIntent
from app.execution.factory import get_gateway
from app.execution.gateway import ExecutionGateway, GatewayError
from app.execution.orders import OrderValidationError
from app.governance.incidents import emergency_stop_active
from app.models import BrokerConnection, Execution, Order, OrderEvent, PortfolioSnapshot, TradingAccount, User
from app.orchestration.risk_guardian import RiskContext
from app.security import step_up
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/execution", tags=["execution"])

Reader = Annotated[User, Depends(require_permission("trade.read"))]
Writer = Annotated[User, Depends(require_permission("trade.write"))]
DbSession = Annotated[Session, Depends(get_db)]


class OrderRequestBody(BaseModel):
    # A misspelled safety field must fail, not fall back to paper.
    model_config = ConfigDict(extra="forbid")

    division: MarketDivision
    symbol: str = Field(min_length=1, max_length=48)
    side: OrderSide
    order_type: OrderType = OrderType.MARKET
    quantity: Decimal = Field(gt=0)
    strategy_key: str = Field(min_length=1, max_length=64)
    agent_id: str = Field(min_length=1, max_length=64)
    risk_approval_ref: str = Field(min_length=1, max_length=96)
    idempotency_key: str = Field(min_length=1, max_length=96)
    # The response calls this ``execution_mode``; accept both names rather than
    # let a client that used the response spelling silently trade paper.
    mode: ExecutionMode = Field(
        default=ExecutionMode.PAPER,
        validation_alias=AliasChoices("mode", "execution_mode"),
    )
    price: Decimal | None = None
    stop_price: Decimal | None = None
    take_profit_price: Decimal | None = None
    reference_price: Decimal | None = None
    time_in_force: TimeInForce = TimeInForce.GTC
    provider: str | None = None
    account_id: int | None = None
    connection_id: int | None = None
    expires_at: datetime | None = None
    reduce_only: bool = False
    #: Fraction of equity the trade may lose if ``stop_price`` is hit. With a
    #: stop and a venue contract specification, sizing uses the risk budget.
    risk_fraction: Decimal | None = Field(default=None, gt=0, le=1)
    #: When ``reference_price`` was observed. A strict mode (sandbox, live)
    #: refuses a quote it cannot date or one older than 60 seconds.
    quote_at: datetime | None = None
    #: Which feed produced the price, its sequence number, and who stamped the
    #: time. A caller-supplied stamp is recorded as ``client``; only a provider
    #: stamp is provenance, and strict modes say so in the order evidence.
    quote_source: str | None = Field(default=None, max_length=32)
    quote_sequence: int | None = Field(default=None, ge=0)
    quote_provenance: Literal["provider", "client", "unknown"] = "unknown"
    # Risk inputs. When an account snapshot exists it wins; otherwise the caller
    # must supply equity and the response labels it as caller-supplied.
    equity: Decimal | None = Field(default=None, gt=0)
    daily_pnl: Decimal = Decimal("0")
    drawdown_pct: Decimal = Decimal("0")
    gross_exposure: Decimal = Decimal("0")
    correlated_exposure: Decimal = Decimal("0")
    consecutive_losses: int = Field(default=0, ge=0)
    open_positions: int = Field(default=0, ge=0)


def _order_payload(
    session: Session,
    order: Order,
    fills: list[Execution] | None = None,
    events: list[OrderEvent] | None = None,
) -> dict[str, object]:
    if fills is None:
        fills = list(session.scalars(select(Execution).where(Execution.order_id == order.id)))
    if events is None:
        events = list(
            session.scalars(select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.id))
        )
    return {
        "id": order.id,
        "state": order.state,
        "status": order.status,
        "provider": order.provider,
        "provider_order_id": order.provider_order_id,
        "venue_capability": order.venue_capability,
        "division": order.division,
        "symbol": order.symbol,
        "side": order.side,
        "order_type": order.order_type,
        "quantity": str(order.quantity),
        "notional": None if order.notional is None else str(order.notional),
        "limit_price": None if order.limit_price is None else str(order.limit_price),
        "stop_price": None if order.stop_price is None else str(order.stop_price),
        "take_profit_price": None if order.take_profit_price is None else str(order.take_profit_price),
        "time_in_force": order.time_in_force,
        "execution_mode": order.execution_mode,
        "strategy_key": order.strategy_key,
        "agent_id": order.agent_id,
        "risk_approval_ref": order.risk_approval_ref,
        "risk_verdict": order.risk_verdict,
        "sizing_method": order.sizing_method,
        "sizing": order.sizing_detail,
        "evidence": order.evidence,
        "quote_at": order.quote_at.isoformat() if order.quote_at else None,
        "idempotency_key": order.idempotency_key,
        "rejection_reason": order.rejection_reason,
        "last_error": order.last_error,
        "requested_at": order.requested_at.isoformat() if order.requested_at else None,
        "submitted_at": order.submitted_at.isoformat() if order.submitted_at else None,
        "acknowledged_at": order.acknowledged_at.isoformat() if order.acknowledged_at else None,
        "closed_at": order.closed_at.isoformat() if order.closed_at else None,
        "working": lifecycle.is_working(OrderState(order.state or "created")),
        "fills": [
            {
                "provider_execution_id": fill.provider_execution_id,
                "quantity": str(fill.filled_quantity),
                "price": None if fill.fill_price is None else str(fill.fill_price),
                "fee": str(fill.fee),
                "commission": str(fill.commission),
                "funding": str(fill.funding),
                "slippage_bps": None if fill.slippage_bps is None else str(fill.slippage_bps),
                "liquidity_role": fill.liquidity_role,
                "verification_status": fill.verification_status,
                "executed_at": fill.executed_at.isoformat(),
            }
            for fill in fills
        ],
        "events": [
            {
                "from_state": event.from_state,
                "to_state": event.to_state,
                "actor": event.actor,
                "reason": event.reason,
                "at": event.created_at.isoformat(),
            }
            for event in events
        ],
    }


def _risk_context(session: Session, body: OrderRequestBody) -> tuple[RiskContext, str]:
    snapshot = None
    if body.account_id is not None:
        snapshot = session.scalar(
            select(PortfolioSnapshot)
            .where(PortfolioSnapshot.account_id == body.account_id)
            .order_by(PortfolioSnapshot.taken_at.desc())
        )
    if snapshot is not None:
        return (
            RiskContext(
                equity=snapshot.equity,
                proposed_size=body.quantity * (body.price or body.reference_price or Decimal("0")),
                daily_pnl=body.daily_pnl,
                drawdown_pct=snapshot.drawdown,
                gross_exposure=snapshot.gross_exposure,
                correlated_exposure=body.correlated_exposure,
                consecutive_losses=body.consecutive_losses,
                open_positions=body.open_positions,
            ),
            f"portfolio snapshot {snapshot.id}",
        )
    if body.equity is None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "risk_input_unavailable",
                "message": (
                    "no portfolio snapshot exists for this account and no equity was supplied; "
                    "Hard Risk cannot evaluate the order"
                ),
            },
        )
    return (
        RiskContext(
            equity=body.equity,
            proposed_size=body.quantity * (body.price or body.reference_price or Decimal("0")),
            daily_pnl=body.daily_pnl,
            drawdown_pct=body.drawdown_pct,
            gross_exposure=body.gross_exposure,
            correlated_exposure=body.correlated_exposure,
            consecutive_losses=body.consecutive_losses,
            open_positions=body.open_positions,
        ),
        "caller_supplied",
    )


@router.get("/venues")
def list_venues(
    _: Reader,
    db: DbSession,
    gateway: Annotated[ExecutionGateway, Depends(get_gateway)],
) -> dict[str, object]:
    venues = []
    for adapter in gateway.router.adapters:
        health = adapter.health()
        venues.append(
            {
                **adapter.describe(),
                "connected": health.connected,
                "health_reason": health.reason,
                "routable_for": [
                    mode.value
                    for mode, needed in ROUTABLE_BY_MODE.items()
                    if adapter.capability_names() >= needed
                ],
            }
        )
    return {
        "venues": venues,
        "system": {
            "live_trading_enabled": settings.live_trading_enabled,
            "kill_switch": emergency_stop_active(db),
            "gateway": "simulated_only" if len(gateway.router.adapters) == 1 else "multi_venue",
            "strict_modes": ["sandbox", "live"],
            "strict_mode_policy": (
                "sandbox and live refuse an order without a proof-gated champion strategy and a "
                "quote dated within 60 seconds; paper records the same evidence without blocking"
            ),
        },
        "note": (
            "A capability is what an adapter has demonstrated. The simulator is process-registered; "
            "sandbox and live adapters are resolved only from the selected owner's connection and are "
            "routable only after the adapter proves the mode-specific submission capability."
        ),
    }


@router.get("/orders")
def list_orders(
    user: Reader,
    db: DbSession,
    state: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, object]:
    query = select(Order).where(Order.user_id == user.id).order_by(Order.id.desc()).limit(limit)
    if state:
        query = query.where(Order.state == state)
    orders = list(db.scalars(query))
    # Two queries for the whole page instead of two per order: a 50-order page costs
    # 3 statements rather than 101, which is the difference between a page and an outage
    # once thousands of users load it at the same time.
    order_ids = [order.id for order in orders]
    fills_by_order: dict[int, list[Execution]] = {order_id: [] for order_id in order_ids}
    events_by_order: dict[int, list[OrderEvent]] = {order_id: [] for order_id in order_ids}
    if order_ids:
        for fill in db.scalars(
            select(Execution).where(Execution.order_id.in_(order_ids)).order_by(Execution.id)
        ):
            fills_by_order.setdefault(fill.order_id, []).append(fill)
        for event in db.scalars(
            select(OrderEvent).where(OrderEvent.order_id.in_(order_ids)).order_by(OrderEvent.id)
        ):
            events_by_order.setdefault(event.order_id, []).append(event)
    return {
        "orders": [
            _order_payload(db, order, fills_by_order[order.id], events_by_order[order.id]) for order in orders
        ]
    }


@router.post("/orders", status_code=201)
def submit_order(
    body: OrderRequestBody,
    user: Writer,
    db: DbSession,
    gateway: Annotated[ExecutionGateway, Depends(get_gateway)],
) -> dict[str, object]:
    approval = None
    scoped_account = None
    if body.account_id is not None:
        account = db.get(TradingAccount, body.account_id)
        if account is None or account.user_id != user.id:
            raise HTTPException(
                status_code=404, detail={"code": "account_not_found", "message": "no such account"}
            )

    if body.mode is ExecutionMode.LIVE:
        step_up.require(db, user, action="live order submission")
        if not settings.live_trading_enabled:
            raise HTTPException(
                status_code=409,
                detail={"code": "live_disabled", "message": "live trading is disabled in this deployment"},
            )
        if body.provider is None or body.account_id is None or body.connection_id is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "live_account_scope_required",
                    "message": (
                        "live orders require provider, TradingAccount account_id and "
                        "owned BrokerConnection connection_id"
                    ),
                },
            )
        live_account = db.get(TradingAccount, body.account_id)
        if live_account is None or live_account.user_id != user.id:
            raise HTTPException(
                status_code=404,
                detail={"code": "account_not_found", "message": "no such account"},
            )
        if live_account.account_type.strip().lower() not in {"live", "real"}:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "account_environment_mismatch",
                    "message": "a demo TradingAccount cannot back a live order",
                },
            )
        if live_account.connection_id != body.connection_id:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "account_connection_mismatch",
                    "message": "the TradingAccount is not bound to the selected BrokerConnection",
                },
            )
        from app.execution.context import resolve_account_context

        try:
            scoped_account = resolve_account_context(
                db,
                user_id=user.id,
                venue=body.provider,
                environment="live",
                strategy_key=body.strategy_key,
                connection_id=body.connection_id,
                mode=ExecutionMode.LIVE,
            )
        except GatewayError as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
        price = body.price if body.price is not None else body.reference_price
        if price is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "risk_price_unavailable",
                    "message": "live orders need a price or reference price; notional is never guessed",
                },
            )
        try:
            approval = risk_gate.evaluate_order(
                db,
                user_id=user.id,
                account_id=body.account_id,
                connection_id=body.connection_id,
                venue=body.provider,
                environment="live",
                strategy_key=body.strategy_key,
                symbol=body.symbol,
                side=body.side.value,
                quantity=body.quantity,
                price=price,
            )
        except risk_gate.RiskGateError as exc:
            raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.detail}) from exc
        if approval.veto:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "risk_veto",
                    "message": ", ".join(approval.reason_codes),
                    "reasons": list(approval.reason_codes),
                    "risk_decision_id": approval.record_id,
                },
            )

    elif body.mode is ExecutionMode.SANDBOX:
        if body.provider is None or body.account_id is None or body.connection_id is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "sandbox_account_scope_required",
                    "message": (
                        "sandbox orders require provider, demo TradingAccount account_id and "
                        "owned demo/sandbox BrokerConnection connection_id"
                    ),
                },
            )
        sandbox_account = db.get(TradingAccount, body.account_id)
        if sandbox_account is None or sandbox_account.user_id != user.id:
            raise HTTPException(
                status_code=404,
                detail={"code": "account_not_found", "message": "no such account"},
            )
        if sandbox_account.account_type.strip().lower() not in {"demo", "sandbox"}:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "account_environment_mismatch",
                    "message": "a live TradingAccount cannot back a sandbox order",
                },
            )
        if sandbox_account.connection_id != body.connection_id:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "account_connection_mismatch",
                    "message": "the TradingAccount is not bound to the selected BrokerConnection",
                },
            )
        sandbox_connection = db.get(BrokerConnection, body.connection_id)
        if (
            sandbox_connection is None
            or sandbox_connection.user_id != user.id
            or sandbox_connection.provider != body.provider
            or sandbox_connection.environment not in {"demo", "sandbox"}
        ):
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "sandbox_connection_mismatch",
                    "message": "the selected owned connection must match the provider and be demo or sandbox",
                },
            )
        from app.execution.context import resolve_account_context

        try:
            scoped_account = resolve_account_context(
                db,
                user_id=user.id,
                venue=body.provider,
                environment=sandbox_connection.environment,
                strategy_key=body.strategy_key,
                connection_id=body.connection_id,
                mode=ExecutionMode.SANDBOX,
            )
        except GatewayError as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.message}) from exc
        price = body.price if body.price is not None else body.reference_price
        if price is None:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "risk_price_unavailable",
                    "message": "sandbox orders need a price or reference price; notional is never guessed",
                },
            )
        try:
            approval = risk_gate.evaluate_order(
                db,
                user_id=user.id,
                account_id=body.account_id,
                connection_id=body.connection_id,
                venue=body.provider,
                environment=sandbox_connection.environment,
                strategy_key=body.strategy_key,
                symbol=body.symbol,
                side=body.side.value,
                quantity=body.quantity,
                price=price,
            )
        except risk_gate.RiskGateError as exc:
            raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.detail}) from exc
        if approval.veto:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "risk_veto",
                    "message": ", ".join(approval.reason_codes),
                    "reasons": list(approval.reason_codes),
                    "risk_decision_id": approval.record_id,
                },
            )

    intent = OrderIntent(
        division=body.division,
        symbol=body.symbol,
        side=body.side,
        order_type=body.order_type,
        quantity=body.quantity,
        mode=body.mode,
        strategy_key=body.strategy_key,
        agent_id=body.agent_id,
        risk_approval_ref=body.risk_approval_ref,
        idempotency_key=body.idempotency_key,
        price=body.price,
        stop_price=body.stop_price,
        take_profit_price=body.take_profit_price,
        reference_price=body.reference_price,
        time_in_force=body.time_in_force,
        provider=body.provider,
        account_id=body.account_id,
        expires_at=body.expires_at,
        reduce_only=body.reduce_only,
        risk_fraction=body.risk_fraction,
        quote_at=body.quote_at,
        quote_source=body.quote_source,
        quote_sequence=body.quote_sequence,
        quote_provenance=body.quote_provenance,
    )
    risk_context, risk_source = _risk_context(db, body)
    try:
        outcome = gateway.submit(
            db,
            user_id=user.id,
            intent=intent,
            risk_context=risk_context,
            approval=approval,
            account=scoped_account,
        )
    except GatewayError as exc:
        status = 409 if exc.code in {"live_disabled", "mode_not_executing"} else 400
        raise HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message}) from exc
    except OrderValidationError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": exc.message}) from exc

    payload = _order_payload(db, outcome.order)
    payload["risk_inputs"] = risk_source
    payload["accepted"] = outcome.accepted
    payload["reasons"] = list(outcome.reasons)
    payload["replayed"] = outcome.replayed
    payload["reconciliation"] = None if outcome.reconciliation is None else outcome.reconciliation.as_dict()
    if approval is not None:
        payload["risk_approval"] = approval.as_dict()
    return payload


@router.get("/orders/{order_id}")
def get_order(order_id: int, user: Reader, db: DbSession) -> dict[str, object]:
    order = db.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise HTTPException(status_code=404, detail={"code": "order_not_found", "message": "no such order"})
    return _order_payload(db, order)


@router.post("/orders/{order_id}/refresh")
def refresh_order(
    order_id: int,
    user: Writer,
    db: DbSession,
    gateway: Annotated[ExecutionGateway, Depends(get_gateway)],
) -> dict[str, object]:
    try:
        outcome = gateway.refresh(db, order_id=order_id, user_id=user.id)
    except GatewayError as exc:
        raise HTTPException(status_code=404, detail={"code": exc.code, "message": exc.message}) from exc
    payload = _order_payload(db, outcome.order)
    payload["reasons"] = list(outcome.reasons)
    return payload


@router.post("/orders/{order_id}/cancel")
def cancel_order(
    order_id: int,
    user: Writer,
    db: DbSession,
    gateway: Annotated[ExecutionGateway, Depends(get_gateway)],
) -> dict[str, object]:
    try:
        outcome = gateway.cancel(db, order_id=order_id, user_id=user.id)
    except GatewayError as exc:
        status = 404 if exc.code == "order_not_found" else 409
        raise HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message}) from exc
    payload = _order_payload(db, outcome.order)
    payload["reasons"] = list(outcome.reasons)
    return payload


@router.post("/reconcile")
def reconcile(
    user: Writer,
    db: DbSession,
    gateway: Annotated[ExecutionGateway, Depends(get_gateway)],
    provider: str = Query(default="simulated"),
    account_id: int | None = Query(default=None),
    connection_id: int | None = Query(default=None),
) -> dict[str, object]:
    if account_id is not None:
        account = db.get(TradingAccount, account_id)
        if account is None or account.user_id != user.id:
            raise HTTPException(
                status_code=404, detail={"code": "account_not_found", "message": "no such account"}
            )
    if connection_id is not None:
        connection = db.get(BrokerConnection, connection_id)
        if connection is None or connection.user_id != user.id or connection.provider != provider:
            raise HTTPException(
                status_code=404,
                detail={"code": "connection_not_found", "message": "no matching owned provider connection"},
            )
    try:
        report = gateway.reconcile(
            db,
            provider=provider,
            account_id=account_id,
            connection_id=connection_id,
            user_id=user.id,
        )
    except GatewayError as exc:
        status = 409 if exc.code in {"connection_selection_required", "connection_unverified"} else 404
        raise HTTPException(status_code=status, detail={"code": exc.code, "message": exc.message}) from exc
    return report.as_dict()


@router.get("/costs")
def execution_costs(user: Reader, db: DbSession) -> dict[str, object]:
    row = db.execute(
        select(
            func.count(Execution.id),
            func.coalesce(func.sum(Execution.fee), 0),
            func.coalesce(func.sum(Execution.commission), 0),
            func.coalesce(func.sum(Execution.funding), 0),
            func.avg(Execution.slippage_bps),
        )
        .join(Order, Order.id == Execution.order_id)
        .where(Order.user_id == user.id)
    ).one()
    count = int(row[0] or 0)
    fee, commission, funding, slippage = row[1], row[2], row[3], row[4]
    if not count:
        return {
            "fills": 0,
            "status": "no_fills",
            "note": (
                "No fills are recorded for this user, so no cost can be reported. A zero here "
                "would be a fabricated measurement."
            ),
        }
    return {
        "fills": count,
        "status": "simulated" if _only_simulated(db, user.id) else "mixed",
        "fees": str(fee),
        "commission": str(commission),
        "funding": str(funding),
        "average_slippage_bps": None if slippage is None else str(slippage),
        "note": "Costs come from recorded fills; slippage is measured against the order reference price.",
    }


def _only_simulated(db: Session, user_id: int) -> bool:
    providers = set(
        db.scalars(
            select(Execution.provider)
            .join(Order, Order.id == Execution.order_id)
            .where(Order.user_id == user_id)
        )
    )
    return providers == {"simulated"}
