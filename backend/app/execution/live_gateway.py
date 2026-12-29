"""The one authoritative live execution path.

Mother Brain decides; this module is where a decision becomes an order, and it is the only place that
does. It enforces, in order: account ownership, demo/live separation, idempotency, the hourly cap
reserved atomically, and the submission states returned by the venue client. An order that may have
reached the venue is never reported as rejected and never resubmitted.

The order row is committed as SUBMITTING before the venue is called, so a crash mid-submission leaves
a record that reconciliation can find. That is the whole point of committing first.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.instruments.currency import audit_quote
from app.models import ExecutionSlot, Order, TradingAccount, User
from app.venue_http import SubmissionState, VenueHttpError

HOURLY_CAP = 10


class Refusal(StrEnum):
    NOT_OWNER = "not_owner"
    UNKNOWN_ACCOUNT = "unknown_account"
    LIVE_DISABLED = "live_disabled"
    HOURLY_CAP_REACHED = "hourly_cap_reached"
    INVALID_QUANTITY = "invalid_quantity"
    INVALID_SYMBOL = "invalid_symbol"
    DUPLICATE_ORDER = "duplicate_order"
    VENUE_NOT_PERMITTED = "venue_not_permitted"


class GatewayRefusal(RuntimeError):
    def __init__(self, refusal: Refusal, detail: str = "") -> None:
        super().__init__(f"{refusal.value}: {detail}" if detail else refusal.value)
        self.refusal = refusal


class Adapter(Protocol):
    """What the gateway needs from a connector. Implemented by venue adapters, replaced in tests."""

    name: str

    def submit(self, order: dict[str, Any]) -> dict[str, Any]: ...

    def get_order(self, client_order_id: str) -> dict[str, Any] | None: ...


@dataclass(frozen=True)
class LiveOrderRequest:
    account_id: int
    venue: str
    symbol: str
    side: str
    quantity: Decimal
    mode: str = "demo"
    idempotency_key: str = ""
    catalogue: Mapping[str, str] | None = None


@dataclass(frozen=True)
class Submission:
    state: SubmissionState
    order_id: int
    client_order_id: str
    quote_currency: str | None
    detail: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state.value,
            "order_id": self.order_id,
            "client_order_id": self.client_order_id,
            "quote_currency": self.quote_currency,
            "detail": self.detail,
        }


def hour_window(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def reserve_slot(db: Session, *, user_id: int, window_start: datetime, cap: int = HOURLY_CAP) -> int | None:
    """Reserve one unit of the hourly cap in its own transaction, or return None at the cap.

    Correctness comes from the unique constraint on (user_id, window_start, slot_no): racing
    requests insert the same row and the database picks the winner, which an in-process lock could
    not do across workers. The reservation commits on its own connection because it must survive a
    crash mid-submission, and because a refused slot must not roll back the caller's pending work
    (SQLite savepoints give no such guarantee, so nothing here relies on them).

    The caller must have committed its own pending writes first: the reservation cannot see them,
    and on SQLite a write held open by the caller blocks this second connection outright.
    """
    engine = db.get_bind()
    for slot_no in range(max(cap, 0)):
        own = Session(bind=engine, expire_on_commit=False)
        try:
            own.add(
                ExecutionSlot(
                    user_id=user_id, window_start=window_start, slot_no=slot_no, created_at=datetime.now(UTC)
                )
            )
            own.commit()
            return int(
                own.scalar(
                    select(ExecutionSlot.id).where(
                        ExecutionSlot.user_id == user_id,
                        ExecutionSlot.window_start == window_start,
                        ExecutionSlot.slot_no == slot_no,
                    )
                )
                or 0
            )
        except IntegrityError:
            own.rollback()
            continue
        finally:
            own.close()
    return None


def _record(order: Order, state: SubmissionState, reason: str, detail: dict[str, Any]) -> None:
    raw_history = (order.evidence or {}).get("lifecycle")
    history: list[object] = list(raw_history) if isinstance(raw_history, list) else []
    history.append({"state": state.value, "reason": reason, "at": datetime.now(UTC).isoformat()})
    order.evidence = {**(order.evidence or {}), **detail, "lifecycle": history}
    order.state = state.value


#: A second order with the same shape inside this window is treated as a double submission.
DUPLICATE_WINDOW = timedelta(seconds=60)


def _check_quantity(quantity: Decimal | float) -> None:
    if quantity != quantity or quantity in {Decimal("Infinity"), Decimal("-Infinity")}:
        raise GatewayRefusal(Refusal.INVALID_QUANTITY, f"not a finite number: {quantity!r}")
    if quantity <= 0:
        raise GatewayRefusal(Refusal.INVALID_QUANTITY, str(quantity))
    exponent = Decimal(str(quantity)).as_tuple().exponent
    if isinstance(exponent, int) and exponent < -8:
        raise GatewayRefusal(Refusal.INVALID_QUANTITY, "more than 8 decimal places")


def _check_symbol(symbol: str) -> str:
    clean = symbol.strip().upper()
    if not 2 <= len(clean) <= 24 or not all(ch.isalnum() or ch in "-_./" for ch in clean):
        raise GatewayRefusal(Refusal.INVALID_SYMBOL, repr(symbol))
    return clean


def _check_duplicate(db: Session, *, user: User, request: LiveOrderRequest, moment: datetime) -> None:
    """Refuse the same order twice while the first is still unresolved.

    Idempotency protects a retry of one submission. This catches the other shape of double
    submission — a second identical order under a fresh key while the first has not come back yet,
    which is how a looping strategy doubles a position. Once the first is resolved, repeating it is
    a new intent and the hourly cap is the control that applies.
    """
    recent = db.scalar(
        select(Order.id)
        .where(
            Order.user_id == user.id,
            Order.account_id == request.account_id,
            Order.symbol == _check_symbol(request.symbol),
            Order.side == request.side.upper(),
            Order.quantity == request.quantity,
            Order.requested_at >= moment - DUPLICATE_WINDOW,
            Order.status.in_(("submitting", "reconciliation_required")),
        )
        .limit(1)
    )
    if recent is not None:
        raise GatewayRefusal(Refusal.DUPLICATE_ORDER, f"order {recent} within {DUPLICATE_WINDOW}")


def _scoped_key(user_id: int, key: str) -> str:
    """An idempotency key belongs to its user; two users may pick the same string."""
    return f"u{user_id}:{key}"


def _currency(source: object) -> str | None:
    value = source.get("quote_currency") if isinstance(source, dict) else None
    return value if isinstance(value, str) else None


def _check_ownership(db: Session, user: User, account_id: int) -> TradingAccount:
    account = db.get(TradingAccount, account_id)
    if account is None:
        raise GatewayRefusal(Refusal.UNKNOWN_ACCOUNT, f"account {account_id} does not exist")
    if account.user_id != user.id:
        raise GatewayRefusal(Refusal.NOT_OWNER, f"account {account_id} belongs to another user")
    return account


def submit(
    db: Session,
    *,
    user: User,
    request: LiveOrderRequest,
    adapter: Adapter,
    now: datetime | None = None,
    cap: int = HOURLY_CAP,
) -> Submission:
    moment = now or datetime.now(UTC)
    _check_quantity(request.quantity)
    symbol = _check_symbol(request.symbol)
    if request.mode not in {"demo", "live"}:
        raise GatewayRefusal(Refusal.VENUE_NOT_PERMITTED, f"mode {request.mode!r}")
    if request.mode == "live" and not settings.live_trading_enabled:
        raise GatewayRefusal(Refusal.LIVE_DISABLED, "live trading is disabled; demo orders only")
    _check_ownership(db, user, request.account_id)
    _check_duplicate(db, user=user, request=request, moment=moment)

    if request.idempotency_key:
        existing = db.scalar(
            select(Order).where(Order.idempotency_key == _scoped_key(user.id, request.idempotency_key))
        )
        if existing is not None:
            raw_lifecycle = (existing.evidence or {}).get("lifecycle")
            lifecycle = raw_lifecycle if isinstance(raw_lifecycle, list) else []
            state = (
                SubmissionState(str(lifecycle[-1]["state"]))
                if lifecycle
                else SubmissionState.SUBMISSION_UNKNOWN
            )
            return Submission(
                state=state,
                order_id=existing.id,
                client_order_id=str(existing.idempotency_key),
                quote_currency=_currency(existing.evidence or {}),
                detail={"idempotent_replay": True},
            )

    currency = audit_quote(request.symbol, request.catalogue)
    slot_id = reserve_slot(db, user_id=user.id, window_start=hour_window(moment), cap=cap)
    if slot_id is None:
        raise GatewayRefusal(Refusal.HOURLY_CAP_REACHED, f"{cap} orders already reserved in this hour")

    client_order_id = request.idempotency_key or f"mwasa-{user.id}-{int(moment.timestamp())}"
    stored_key = _scoped_key(user.id, client_order_id)
    order = Order(
        user_id=user.id,
        account_id=request.account_id,
        provider=request.venue,
        symbol=symbol,
        side=request.side.upper(),
        order_type="market",
        quantity=request.quantity,
        status="submitting",
        state=SubmissionState.NOT_SENT.value,
        execution_mode=request.mode,
        idempotency_key=stored_key,
        requested_at=moment,
        updated_at=moment,
        submitted_at=moment,
        evidence={
            "quote_currency": currency["quote_currency"],
            "currency_source": currency["source"],
            "mode": request.mode,
            "lifecycle": [],
        },
    )
    db.add(order)
    db.flush()
    db.execute(update(ExecutionSlot).where(ExecutionSlot.id == slot_id).values(order_id=order.id))
    _record(order, SubmissionState.NOT_SENT, "reserved", {"client_order_id": client_order_id})
    db.commit()

    try:
        response = adapter.submit(
            {
                "client_order_id": client_order_id,
                "symbol": order.symbol,
                "side": order.side,
                "quantity": str(order.quantity),
                "venue": request.venue,
                "mode": request.mode,
            }
        )
    except Exception as error:  # noqa: BLE001 - the state of the venue is what matters, not the class
        state = (
            error.submission_state
            if isinstance(error, VenueHttpError)
            else SubmissionState.SUBMISSION_UNKNOWN
        )
        if state in {SubmissionState.NOT_SENT, SubmissionState.REJECTED}:
            order.status = "rejected"
            order.rejection_reason = str(error)[:256]
            _record(order, SubmissionState.REJECTED, str(error), {})
        else:
            order.status = "reconciliation_required"
            order.last_error = str(error)[:256]
            _record(
                order, SubmissionState.RECONCILIATION_REQUIRED, str(error), {"reconciliation_required": True}
            )
        db.commit()
        return Submission(
            state=state,
            order_id=order.id,
            client_order_id=client_order_id,
            quote_currency=_currency(currency),
            detail={"error": str(error)},
        )

    order.provider_order_id = str(response.get("order_id") or "") or None
    order.status = "submitted"
    order.acknowledged_at = datetime.now(UTC)
    _record(order, SubmissionState.SUBMITTED, "venue accepted", {"response": response})
    db.commit()
    return Submission(
        state=SubmissionState.SUBMITTED,
        order_id=order.id,
        client_order_id=client_order_id,
        quote_currency=_currency(currency),
        detail=response,
    )


def reconcile(db: Session, *, user: User, order_id: int, adapter: Adapter) -> Submission:
    """Ask the venue what actually happened. Never guesses, never resubmits."""
    order = db.get(Order, order_id)
    if order is None:
        raise GatewayRefusal(Refusal.UNKNOWN_ACCOUNT, f"order {order_id} does not exist")
    if order.user_id != user.id:
        raise GatewayRefusal(Refusal.NOT_OWNER, f"order {order_id} belongs to another user")
    # The stored key is namespaced to its owner; the venue only ever saw the client's own id.
    venue_key = str(order.idempotency_key).split(":", 1)[-1]
    seen = adapter.get_order(venue_key)
    if seen is None:
        _record(order, SubmissionState.RECONCILIATION_REQUIRED, "venue has no record yet", {})
        db.commit()
        return Submission(
            SubmissionState.RECONCILIATION_REQUIRED, order.id, order.idempotency_key, None, {"found": False}
        )
    status = str(seen.get("status") or "").lower()
    state = (
        SubmissionState.SUBMITTED
        if status in {"filled", "partially_filled", "open", "new", "submitted"}
        else SubmissionState.REJECTED
        if status in {"rejected", "canceled", "cancelled", "expired"}
        else SubmissionState.RECONCILIATION_REQUIRED
    )
    order.status = "submitted" if state is SubmissionState.SUBMITTED else "reconciliation_required"
    _record(order, state, f"reconciled: {status}", {"venue": seen})
    db.commit()
    return Submission(state, order.id, order.idempotency_key, _currency(order.evidence or {}), seen)


__all__ = [
    "Adapter",
    "GatewayRefusal",
    "LiveOrderRequest",
    "Refusal",
    "Submission",
    "hour_window",
    "reconcile",
    "reserve_slot",
    "submit",
]
