"""The gate every order passes through before the gateway will transmit it.

Risk Guardian stays the decision maker; this module does the resolving, the Stage 2 state checks and the binding, so an
approval is only valid for the exact order it was issued for.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.accounts import instruments
from app.enums import RiskVerdict
from app.execution.contracts import OrderIntent
from app.models import (
    ExecutionReconciliation,
    Incident,
    Instrument,
    Order,
    PortfolioSnapshot,
    RiskDecisionRecord,
)
from app.orchestration.risk_guardian import RiskContext, RiskDecision, RiskGuardian, RiskLimits
from app.orchestration.risk_profiles import EffectiveProfile, effective_profile, limits_from

ZERO = Decimal("0")
PENDING_STATES = ("pending", "submitted", "acknowledged", "partially_filled", "open")
APPROVAL_TTL = timedelta(seconds=60)


class RiskGateError(RuntimeError):
    """Raised when the gate cannot establish the state a decision needs. Never treated as approval."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{detail} ({code})")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class AccountRiskState:
    equity: Decimal
    gross_exposure: Decimal
    pending_exposure: Decimal
    open_positions: int
    daily_trades: int
    source: str

    @property
    def total_exposure(self) -> Decimal:
        return self.gross_exposure + self.pending_exposure


@dataclass(frozen=True)
class RiskApproval:
    """A decision bound to one order. Anything else reusing it is refused by `matches`."""

    decision: RiskDecision
    verdict: RiskVerdict
    approved_quantity: Decimal
    reason_codes: tuple[str, ...]
    profile_versions: dict[str, int]
    binding_hash: str
    issued_at: datetime
    expires_at: datetime
    record_id: int
    detail: dict[str, object] = field(default_factory=dict)

    @property
    def veto(self) -> bool:
        return self.verdict in (RiskVerdict.BLOCK, RiskVerdict.EMERGENCY_STOP)

    def matches(
        self, intent: OrderIntent, *, user_id: int, connection_id: int | None, now: datetime | None = None
    ) -> bool:
        moment = now or datetime.now(UTC)
        if moment > self.expires_at:
            return False
        expected = binding_hash(
            user_id=user_id,
            connection_id=connection_id,
            venue=intent.provider or "",
            environment=intent.mode.value,
            strategy_key=intent.strategy_key,
            symbol=intent.symbol,
            side=intent.side.value,
            quantity=intent.quantity,
            notional=self.detail.get("notional", "0"),
        )
        return expected == self.binding_hash


def binding_hash(
    *,
    user_id: int,
    connection_id: int | None,
    venue: str,
    environment: str,
    strategy_key: str,
    symbol: str,
    side: str,
    quantity: Decimal,
    notional: object,
) -> str:
    payload = json.dumps(
        {
            "user": user_id,
            "connection": connection_id,
            "venue": venue,
            "environment": environment,
            "strategy": strategy_key,
            "symbol": symbol,
            "side": side,
            "quantity": str(quantity),
            "notional": str(notional),
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def account_state(session: Session, *, account_id: int, venue: str) -> AccountRiskState:
    """Read the newest provider-sourced snapshot. No snapshot means no state, and no state means no approval."""
    snapshot = (
        session.execute(
            select(PortfolioSnapshot)
            .where(PortfolioSnapshot.account_id == account_id)
            .order_by(PortfolioSnapshot.taken_at.desc())
        )
        .scalars()
        .first()
    )
    if snapshot is None:
        raise RiskGateError(
            "account_state_unavailable", "no provider-sourced balance snapshot for this account"
        )
    if not str(snapshot.provenance).startswith("provider:"):
        raise RiskGateError(
            "account_state_unverified", f"balance snapshot provenance {snapshot.provenance} is not a provider"
        )
    orders = list(
        session.execute(
            select(Order).where(Order.provider == venue, Order.status.in_(PENDING_STATES))
        ).scalars()
    )
    pending = sum((order.quantity * (order.limit_price or ZERO) for order in orders), ZERO)
    return AccountRiskState(
        equity=Decimal(snapshot.equity),
        gross_exposure=Decimal(snapshot.gross_exposure),
        pending_exposure=pending,
        open_positions=len(orders),
        daily_trades=len(list(session.execute(select(Order).where(Order.provider == venue)).scalars())),
        source=str(snapshot.provenance),
    )


def instrument_state(
    session: Session, *, venue: str, symbol: str, now: datetime | None = None
) -> dict[str, object]:
    """Stage 2 rules, checked for presence and expiry. Stale rules are a refusal, not a fallback."""
    moment = now or datetime.now(UTC)
    row = session.execute(
        select(Instrument).where(Instrument.provider == venue, Instrument.symbol == symbol)
    ).scalar_one_or_none()
    if row is None or row.tick_size is None or row.step_size is None:
        return {"missing": True, "stale": False, "rules": None}
    expires = row.rules_expires_at
    stale = expires is not None and (expires if expires.tzinfo else expires.replace(tzinfo=UTC)) < moment
    snapshot = instruments.Snapshot(
        venue=venue,
        fetched_at=row.rules_fetched_at or moment,
        rules={
            row.symbol: instruments.SymbolRules(
                symbol=row.symbol,
                status="TRADING" if row.trading_allowed else "UNKNOWN",
                base_asset=row.base_asset or "",
                quote_asset=row.quote_asset or "",
                min_qty=row.min_qty or ZERO,
                max_qty=row.max_qty or ZERO,
                step_size=row.step_size,
                min_notional=row.min_notional or ZERO,
                tick_size=row.tick_size,
                price_precision=int(row.price_precision or 0),
                qty_precision=int(row.qty_precision or 0),
                market_order_allowed=bool(row.market_order_allowed),
                trading_allowed=bool(row.trading_allowed),
            )
        },
    )
    return {"missing": False, "stale": stale, "rules": snapshot}


def reconciliation_state(session: Session, *, connection_id: int | None, venue: str) -> tuple[bool, str]:
    """Stage 2 truth: a failed sweep is a failed sweep, and an unresolved critical discrepancy restricts trading."""
    if connection_id is None:
        return False, ""
    run = (
        session.execute(
            select(ExecutionReconciliation)
            .where(
                ExecutionReconciliation.connection_id == connection_id,
                ExecutionReconciliation.provider == venue,
            )
            .order_by(ExecutionReconciliation.id.desc())
        )
        .scalars()
        .first()
    )
    if run is None:
        return False, "never_reconciled"
    if run.status == "failed":
        return True, f"reconciliation_failed:{run.error_class or 'unknown'}"
    if run.status == "discrepancies":
        open_incidents = list(
            session.execute(
                select(Incident).where(
                    Incident.source == "execution.reconciliation",
                    Incident.status == "open",
                    Incident.severity.in_(("critical", "high")),
                )
            ).scalars()
        )
        return (True, "unresolved_critical_discrepancy") if open_incidents else (False, run.status)
    return False, run.status


def evaluate_order(
    session: Session,
    *,
    user_id: int,
    connection_id: int,
    venue: str,
    environment: str,
    strategy_key: str,
    symbol: str,
    side: str,
    quantity: Decimal,
    price: Decimal,
    equity_override: Decimal | None = None,
    kill_switch: bool = False,
    hard_limits: RiskLimits | None = None,
    now: datetime | None = None,
) -> RiskApproval:
    """Resolve, check and decide. Returns a bound approval, including refusals, so every attempt is auditable."""
    moment = now or datetime.now(UTC)
    hard = hard_limits or RiskLimits()
    profile = effective_profile(
        session,
        user_id=user_id,
        account_id=connection_id,
        strategy_key=strategy_key,
        venue=venue,
        environment=environment,
        now=moment,
    )
    try:
        limits = limits_from(profile, hard)
    except Exception as error:  # noqa: BLE001 - an unusable profile blocks, it never falls back to defaults
        return _record(
            session,
            verdict=RiskVerdict.BLOCK,
            codes=("profile_invalid",),
            decision=RiskDecision(verdict=RiskVerdict.BLOCK, reasons=(str(error),)),
            user_id=user_id,
            connection_id=connection_id,
            venue=venue,
            environment=environment,
            strategy_key=strategy_key,
            symbol=symbol,
            side=side,
            quantity=ZERO,
            profile=profile,
            detail={"error": str(error)},
            now=moment,
        )

    state = account_state(session, account_id=connection_id, venue=venue)
    rules = instrument_state(session, venue=venue, symbol=symbol, now=moment)
    degraded, reason = reconciliation_state(session, connection_id=connection_id, venue=venue)

    proposed = quantity * price
    equity = equity_override if equity_override is not None else state.equity
    context = RiskContext(
        equity=equity,
        proposed_size=proposed,
        gross_exposure=state.total_exposure,
        open_positions=state.open_positions,
        daily_trades=state.daily_trades,
        pending_exposure=state.pending_exposure,
        kill_switch=kill_switch,
        instrument_rules_missing=bool(rules["missing"]),
        instrument_rules_stale=bool(rules["stale"]),
        reconciliation_degraded=degraded,
        reconciliation_reason=reason,
    )
    decision = RiskGuardian(limits).evaluate(context)
    codes = tuple(breach.code for breach in decision.breaches) or ("approved",)
    return _record(
        session,
        verdict=decision.verdict,
        codes=codes,
        decision=decision,
        user_id=user_id,
        connection_id=connection_id,
        venue=venue,
        environment=environment,
        strategy_key=strategy_key,
        symbol=symbol,
        side=side,
        quantity=quantity,
        profile=profile,
        detail={
            "requested_quantity": str(quantity),
            "notional": str(proposed),
            "exposure": str(state.total_exposure),
            "reconciliation": reason,
            "sources": list(profile.sources),
        },
        now=moment,
    )


def _record(
    session: Session,
    *,
    verdict: RiskVerdict,
    codes: tuple[str, ...],
    decision: RiskDecision,
    user_id: int,
    connection_id: int,
    venue: str,
    environment: str,
    strategy_key: str,
    symbol: str,
    side: str,
    quantity: Decimal,
    profile: EffectiveProfile,
    detail: dict[str, object],
    now: datetime,
) -> RiskApproval:
    digest = binding_hash(
        user_id=user_id,
        connection_id=connection_id,
        venue=venue,
        environment=environment,
        strategy_key=strategy_key,
        symbol=symbol,
        side=side,
        quantity=quantity,
        notional=detail.get("notional", "0"),
    )
    row = RiskDecisionRecord(
        user_id=user_id,
        account_id=connection_id,
        connection_id=connection_id,
        venue=venue,
        environment=environment,
        strategy_key=strategy_key,
        symbol=symbol,
        verdict=verdict.value,
        reason_codes=list(codes),
        profile_versions=dict(profile.versions),
        approved_quantity=Decimal(str(detail.get("approved_quantity", quantity))),
        binding_hash=digest,
        detail=detail,
        decided_at=now,
    )
    session.add(row)
    session.commit()
    return RiskApproval(
        decision=decision,
        verdict=verdict,
        approved_quantity=Decimal(str(detail.get("approved_quantity", quantity))),
        reason_codes=codes,
        profile_versions=dict(profile.versions),
        binding_hash=digest,
        issued_at=now,
        expires_at=now + APPROVAL_TTL,
        record_id=row.id,
        detail=dict(detail),
    )
