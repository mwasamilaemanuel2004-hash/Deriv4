"""Weekly cycle API.

The plan is an assessment: it says what the shutdown *would* do to each
position and which gate would refuse it. Nothing here submits, cancels or
closes an order.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.enums import MarketDivision
from app.execution import modes
from app.models import Position, User
from app.schedule import cycle
from app.schedule import plan as plan_module
from app.schedule.policy import DEFAULT_POLICY, Horizon
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/schedule", tags=["schedule"])

Reader = Annotated[User, Depends(require_permission("system.read"))]
Operator = Annotated[User, Depends(require_permission("system.operate"))]
Db = Annotated[Session, Depends(get_db)]


class ClassifyIn(BaseModel):
    position_id: int
    horizon: Horizon


def _division_for(position: Position) -> MarketDivision:
    provider = (position.provider or "").lower()
    if provider.startswith("deriv"):
        return MarketDivision.DERIV
    if provider in {"binance", "okx", "bybit", "coinbase"}:
        return MarketDivision.CRYPTO
    return MarketDivision.FOREX


def _permit(session: Session):
    """A close would be permitted only when the gate says so for a live exit."""

    def check(position: plan_module.PositionView) -> tuple[bool, str]:
        request = modes.ExecutionRequest(
            division=position.division,
            symbol=position.symbol,
            mode=modes.ExecutionMode.LIVE,
            size=position.quantity,
            scope="schedule.weekly_shutdown",
            risk_approved=True,
        )
        decision = modes.authorize(session, request, live_enabled=False)
        if decision.allowed:
            return True, "permitted"
        return False, f"the execution gate refuses a live close: {decision.reason}"

    return check


@router.get("")
def get_schedule(user: Reader, at: datetime | None = None) -> dict[str, object]:
    moment = at or datetime.now(UTC)
    position = cycle.phase_at(moment, DEFAULT_POLICY)
    return {
        "policy": DEFAULT_POLICY.as_dict(),
        "phase": position.phase.value,
        "local_time": position.local_time,
        "next_phase": position.next_phase.value,
        "next_transition": position.next_transition,
        "seconds_until_transition": position.seconds_until_transition,
        "short_term_entries_allowed": position.phase is cycle.Phase.TRADING,
    }


@router.get("/shutdown-plan")
def get_shutdown_plan(user: Reader, db: Db, at: datetime | None = None) -> dict[str, object]:
    moment = at or datetime.now(UTC)
    positions = db.query(Position).filter(Position.closed_at.is_(None)).all()
    views = [
        plan_module.PositionView(
            position_id=position.id,
            symbol=position.symbol,
            division=_division_for(position),
            horizon=Horizon(position.horizon or Horizon.UNCLASSIFIED.value),
            quantity=position.quantity,
            unrealized_pnl=position.unrealized_pnl,
        )
        for position in positions
    ]
    rows = plan_module.build(views, now=moment, policy=DEFAULT_POLICY, permit=_permit(db))
    return {
        "at": moment.isoformat(),
        "phase": cycle.phase_at(moment, DEFAULT_POLICY).phase.value,
        "positions": [row.as_dict() for row in rows],
        "summary": plan_module.summarise(rows),
        "note": "Assessment only. No order was submitted, cancelled or closed by this endpoint.",
    }


@router.post("/classify")
def classify(user: Operator, db: Db, payload: ClassifyIn) -> dict[str, object]:
    position = db.get(Position, payload.position_id)
    if position is None:
        raise HTTPException(status_code=404, detail="Position not found")
    position.horizon = payload.horizon.value
    db.commit()
    return {
        "position_id": position.id,
        "symbol": position.symbol,
        "horizon": position.horizon,
        "note": "Classification only. It changes what the weekly plan would do, not what was executed.",
    }
