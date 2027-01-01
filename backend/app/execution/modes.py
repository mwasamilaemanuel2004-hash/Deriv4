"""Execution modes.

The pipeline is ``DATA -> INTELLIGENCE -> STRATEGY -> HARD RISK -> EXECUTION``.
This module owns the last arrow and nothing else. It never builds an order and
never talks to a broker: it answers one question, "may this intent travel
further?", and records the answer.

``LIVE`` requires four independent agreements, so no single mistake is enough:

1. an unexpired authorization exists for the scope,
2. the caller states the Risk Guardian approved this specific intent,
3. the emergency stop is not engaged,
4. LIVE additionally requires the deployment switch; SANDBOX requires an isolated provider sandbox connection.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import ExecutionMode
from app.governance.incidents import EXECUTION_MODE_FLAG, emergency_stop_active, get_flag, set_flag
from app.models import ExecutionAuthorization, ExecutionModeEvent

NON_EXECUTING_MODES = (ExecutionMode.RESEARCH, ExecutionMode.BACKTEST)
SIMULATED_MODES = (ExecutionMode.PAPER,)


class ExecutionError(ValueError):
    """The execution request is malformed or forbidden."""


@dataclass(frozen=True)
class ExecutionRequest:
    mode: ExecutionMode
    division: str
    symbol: str
    size: Decimal = Decimal("0")
    risk_approved: bool = False
    scope: str = "global"


@dataclass(frozen=True)
class ExecutionDecision:
    allowed: bool
    mode: ExecutionMode
    routes_to_broker: bool
    reason: str
    checks: dict[str, bool] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "allowed": self.allowed,
            "mode": self.mode.value,
            "routes_to_broker": self.routes_to_broker,
            "reason": self.reason,
            "checks": dict(self.checks),
        }


def _now(moment: datetime | None) -> datetime:
    return moment or datetime.now(UTC)


def current_mode(session: Session) -> ExecutionMode:
    value = get_flag(session, EXECUTION_MODE_FLAG) or {}
    raw = str(value.get("mode", ExecutionMode.RESEARCH.value))
    try:
        return ExecutionMode(raw)
    except ValueError:
        return ExecutionMode.RESEARCH


def active_authorization(
    session: Session, mode: ExecutionMode, *, scope: str = "global", now: datetime | None = None
) -> ExecutionAuthorization | None:
    moment = _now(now)
    rows = session.scalars(
        select(ExecutionAuthorization)
        .where(
            ExecutionAuthorization.mode == mode.value,
            ExecutionAuthorization.scope == scope,
            ExecutionAuthorization.revoked_at.is_(None),
            ExecutionAuthorization.expires_at > moment,
        )
        .order_by(ExecutionAuthorization.expires_at.desc())
    ).all()
    return rows[0] if rows else None


def grant_authorization(
    session: Session,
    *,
    mode: ExecutionMode,
    granted_by: str,
    hours: float,
    scope: str = "global",
    reason: str = "",
    now: datetime | None = None,
) -> ExecutionAuthorization:
    if hours <= 0 or hours > 168:
        raise ExecutionError("authorization must last between 0 and 168 hours")
    if mode in NON_EXECUTING_MODES:
        raise ExecutionError(f"{mode.value} mode does not need an authorization")
    moment = _now(now)
    row = ExecutionAuthorization(
        mode=mode.value,
        scope=scope,
        granted_by=granted_by,
        reason=reason[:256],
        created_at=moment,
        expires_at=moment + timedelta(hours=hours),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def revoke_authorization(
    session: Session, authorization_id: int, *, actor: str, now: datetime | None = None
) -> ExecutionAuthorization:
    row = session.get(ExecutionAuthorization, authorization_id)
    if row is None:
        raise ExecutionError(f"no authorization {authorization_id}")
    row.revoked_at = _now(now)
    session.commit()
    session.refresh(row)
    return row


def authorize(
    session: Session,
    request: ExecutionRequest,
    *,
    live_enabled: bool,
    now: datetime | None = None,
) -> ExecutionDecision:
    """Decide whether an intent may proceed, and record the decision."""

    if not request.division or not request.symbol:
        raise ExecutionError("division and symbol are required")

    mode = request.mode
    checks: dict[str, bool] = {}

    if mode in NON_EXECUTING_MODES:
        decision = ExecutionDecision(
            allowed=False,
            mode=mode,
            routes_to_broker=False,
            reason=f"{mode.value} mode produces evidence, not orders",
            checks={"executes": False},
        )
        return _record(session, decision, actor="execution.gate", now=now)

    checks["risk_approved"] = request.risk_approved
    checks["emergency_stop_clear"] = not emergency_stop_active(session)
    checks["authorization"] = active_authorization(session, mode, scope=request.scope, now=now) is not None

    if mode is ExecutionMode.LIVE:
        checks["live_trading_enabled"] = bool(live_enabled)
        checks["size_positive"] = request.size > 0
    elif mode is ExecutionMode.SANDBOX:
        checks["size_positive"] = request.size > 0
    else:
        checks["simulated"] = True

    if not checks["risk_approved"]:
        return _record(
            session,
            ExecutionDecision(False, mode, False, "Risk Guardian approval is required", checks),
            actor="execution.gate",
            now=now,
        )
    if not checks["emergency_stop_clear"]:
        return _record(
            session,
            ExecutionDecision(False, mode, False, "Emergency stop is engaged", checks),
            actor="execution.gate",
            now=now,
        )

    if mode is ExecutionMode.LIVE:
        missing = [name for name, ok in checks.items() if not ok]
        if missing:
            return _record(
                session,
                ExecutionDecision(
                    False,
                    mode,
                    False,
                    f"live execution refused; unmet: {', '.join(sorted(missing))}",
                    checks,
                ),
                actor="execution.gate",
                now=now,
            )
        return _record(
            session,
            ExecutionDecision(True, mode, True, "live execution authorized", checks),
            actor="execution.gate",
            now=now,
        )

    if not checks["authorization"]:
        return _record(
            session,
            ExecutionDecision(False, mode, False, f"{mode.value} requires an authorization", checks),
            actor="execution.gate",
            now=now,
        )
    if mode is ExecutionMode.SANDBOX and not checks["size_positive"]:
        return _record(
            session,
            ExecutionDecision(False, mode, False, "sandbox execution requires a positive size", checks),
            actor="execution.gate",
            now=now,
        )
    if mode is ExecutionMode.SANDBOX:
        return _record(
            session,
            ExecutionDecision(
                True,
                mode,
                True,
                "sandbox execution authorized; route only to the selected provider sandbox",
                checks,
            ),
            actor="execution.gate",
            now=now,
        )
    return _record(
        session,
        ExecutionDecision(
            True,
            mode,
            False,
            "paper authorized; fills are simulated and never sent to a provider",
            checks,
        ),
        actor="execution.gate",
        now=now,
    )


def _record(
    session: Session, decision: ExecutionDecision, *, actor: str, now: datetime | None = None
) -> ExecutionDecision:
    session.add(
        ExecutionModeEvent(
            mode=decision.mode.value,
            previous_mode=current_mode(session).value,
            actor=actor,
            allowed=decision.allowed,
            reason=decision.reason[:256],
            created_at=_now(now),
        )
    )
    session.commit()
    return decision


def set_mode(
    session: Session,
    mode: ExecutionMode,
    *,
    actor: str,
    reason: str,
    live_enabled: bool,
    now: datetime | None = None,
) -> ExecutionDecision:
    """Change the platform mode, refusing live unless every gate is satisfied."""

    moment = _now(now)
    previous = current_mode(session)
    checks = {
        "live_trading_enabled": bool(live_enabled),
        "authorization": active_authorization(session, mode, now=moment) is not None,
        "emergency_stop_clear": not emergency_stop_active(session),
    }
    if mode is ExecutionMode.LIVE:
        allowed = all(checks.values())
        decision = ExecutionDecision(
            allowed,
            mode,
            False,
            "live mode enabled"
            if allowed
            else "live mode refused; unmet: "
            + ", ".join(sorted(name for name, ok in checks.items() if not ok)),
            checks,
        )
    else:
        allowed = True
        decision = ExecutionDecision(True, mode, False, f"mode set to {mode.value}", checks)

    if allowed:
        set_flag(
            session,
            EXECUTION_MODE_FLAG,
            {"mode": mode.value, "changed_at": moment.isoformat(), "changed_by": actor, "reason": reason},
            actor=actor,
            now=moment,
        )
    session.add(
        ExecutionModeEvent(
            mode=mode.value,
            previous_mode=previous.value,
            actor=actor,
            allowed=allowed,
            reason=decision.reason[:256],
            created_at=moment,
        )
    )
    session.commit()
    return decision
