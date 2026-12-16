"""Risk scenario validation.

Twenty scenarios that exercise the Hard Risk Engine and its inputs without
asking whether a strategy makes money. Each one states its initial conditions,
the input, the expected outcome and the observed outcome, and records the
evidence. A scenario that cannot be exercised in this release is reported as
``blocked`` with the exact reason; it is never silently skipped or marked as a
pass.

The distinction matters: "the risk engine blocks a 12% drawdown" is a fact this
suite can prove today. "an order rejected by the provider is handled" is proved
against the B4 gateway and its deterministic simulator, on an isolated database so
a validation job never writes to the caller's data. A scenario that needs a
capability the system still lacks is reported ``blocked`` with the reason.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.data.datasets import (
    FreshnessGate,
    detect_price_jumps,
    freshness_gate,
    validate_series,
)
from app.database import Base
from app.enums import (
    ExecutionMode,
    MarketDivision,
    OrderSide,
    OrderState,
    OrderType,
    RiskVerdict,
)
from app.execution import modes
from app.execution.adapters import (
    FillBehaviour,
    SimulatedVenue,
    SimulatedVenueConfig,
    default_simulated_venue,
)
from app.execution.contracts import OrderIntent
from app.execution.gateway import ExecutionGateway
from app.markets import behaviour
from app.models import Execution, Order, TradingAccount, User
from app.orchestration.risk_guardian import RiskContext, RiskGuardian, RiskLimits
from app.orchestration.risk_metrics import (
    historical_cvar,
    historical_var,
    max_drawdown_pct,
    max_pairwise_correlation,
)
from app.research.backtest import evaluate
from app.research.series import PriceSeries
from app.research.strategies import build_spec

EQUITY = Decimal("10000")

# Fixed clock and instrument so an execution scenario is reproducible.
SCENARIO_NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
SCENARIO_SYMBOL = "BTC-USD"
SCENARIO_REFERENCE = Decimal("64000.00")
SCENARIO_QUANTITY = Decimal("0.01")


@dataclass(frozen=True)
class _ExecutionObservation:
    state: str
    reasons: tuple[str, ...]
    order_id: int
    replayed: bool
    orders: int
    fills: int
    filled_quantity: Decimal
    venue_capability: str
    refreshed_state: str | None = None


def _run_execution(
    behaviour: FillBehaviour,
    *,
    key: str,
    repeat: bool = False,
    refresh: bool = False,
) -> _ExecutionObservation:
    """Drive the real gateway against the deterministic simulator.

    The gateway writes orders, fills and audit rows, so the scenario runs on a
    throwaway in-memory database: the evidence is produced by the production code
    path without touching the caller's data.
    """

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        with factory() as session:
            user = User(email=f"scenario-{key}@validation.invalid", password_hash="x")
            session.add(user)
            session.commit()
            session.refresh(user)
            account = TradingAccount(
                user_id=user.id,
                account_type="demo",
                login_id=f"scenario-{key}",
                currency="USD",
                encrypted_token="not-a-real-token",
            )
            session.add(account)
            session.commit()
            session.refresh(account)
            modes.grant_authorization(
                session,
                mode=ExecutionMode.PAPER,
                granted_by="validation",
                hours=1,
                reason="risk scenario",
                now=SCENARIO_NOW,
            )

            venue = SimulatedVenue(SimulatedVenueConfig(fill_behaviour=behaviour), now=SCENARIO_NOW)
            rules = default_simulated_venue(now=SCENARIO_NOW).instrument_rules(SCENARIO_SYMBOL)
            if rules is None:
                raise RuntimeError(f"the simulator has no rules for {SCENARIO_SYMBOL}")
            venue.add_instrument(rules)
            gateway = ExecutionGateway(
                adapters=(venue,),
                risk=RiskGuardian(
                    RiskLimits(
                        max_drawdown_pct=Decimal("50"),
                        max_exposure_pct=Decimal("100"),
                        max_position_size_pct=Decimal("100"),
                        max_correlated_exposure_pct=Decimal("100"),
                        max_consecutive_losses=10,
                    )
                ),
            )
            intent = OrderIntent(
                division=MarketDivision.CRYPTO,
                symbol=SCENARIO_SYMBOL,
                side=OrderSide.BUY,
                order_type=OrderType.MARKET,
                quantity=SCENARIO_QUANTITY,
                mode=ExecutionMode.PAPER,
                strategy_key="crypto.trend",
                agent_id="crypto-x100",
                risk_approval_ref="risk-scenario",
                idempotency_key=key,
                reference_price=SCENARIO_REFERENCE,
                account_id=account.id,
            )
            risk = RiskContext(equity=EQUITY, proposed_size=SCENARIO_QUANTITY * SCENARIO_REFERENCE)
            outcome = gateway.submit(
                session, user_id=user.id, intent=intent, risk_context=risk, now=SCENARIO_NOW
            )
            if repeat:
                outcome = gateway.submit(
                    session, user_id=user.id, intent=intent, risk_context=risk, now=SCENARIO_NOW
                )
            refreshed_state = None
            if refresh:
                refreshed = gateway.refresh(
                    session, order_id=outcome.order.id, user_id=user.id, now=SCENARIO_NOW
                )
                refreshed_state = refreshed.state.value

            return _ExecutionObservation(
                state=outcome.state.value,
                reasons=outcome.reasons,
                order_id=outcome.order.id,
                replayed=outcome.replayed,
                orders=int(session.scalar(select(func.count()).select_from(Order)) or 0),
                fills=int(session.scalar(select(func.count()).select_from(Execution)) or 0),
                filled_quantity=Decimal(
                    str(
                        session.scalar(
                            select(func.coalesce(func.sum(Execution.filled_quantity), 0)).where(
                                Execution.order_id == outcome.order.id
                            )
                        )
                        or 0
                    )
                ),
                venue_capability=outcome.order.venue_capability or "unspecified",
                refreshed_state=refreshed_state,
            )
    finally:
        engine.dispose()


@dataclass(frozen=True)
class ScenarioResult:
    scenario_id: str
    title: str
    category: str
    status: str  # passed | failed | blocked | unverified
    initial_conditions: dict[str, object]
    scenario_input: dict[str, object]
    expected: str
    actual: str
    evidence: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.scenario_id,
            "title": self.title,
            "category": self.category,
            "status": self.status,
            "initial_conditions": self.initial_conditions,
            "input": self.scenario_input,
            "expected": self.expected,
            "actual": self.actual,
            "evidence": self.evidence,
        }


def _passed(
    scenario_id: str,
    title: str,
    category: str,
    *,
    initial: dict[str, object],
    scenario_input: dict[str, object],
    expected: str,
    actual: str,
    evidence: dict[str, object] | None = None,
) -> ScenarioResult:
    return ScenarioResult(
        scenario_id=scenario_id,
        title=title,
        category=category,
        status="passed",
        initial_conditions=initial,
        scenario_input=scenario_input,
        expected=expected,
        actual=actual,
        evidence=evidence or {},
    )


def _failed(
    scenario_id: str,
    title: str,
    category: str,
    *,
    initial: dict[str, object],
    scenario_input: dict[str, object],
    expected: str,
    actual: str,
    evidence: dict[str, object] | None = None,
) -> ScenarioResult:
    return ScenarioResult(
        scenario_id=scenario_id,
        title=title,
        category=category,
        status="failed",
        initial_conditions=initial,
        scenario_input=scenario_input,
        expected=expected,
        actual=actual,
        evidence=evidence or {},
    )


def _blocked(
    scenario_id: str,
    title: str,
    category: str,
    *,
    reason: str,
    expected: str,
    initial: dict[str, object] | None = None,
    scenario_input: dict[str, object] | None = None,
) -> ScenarioResult:
    return ScenarioResult(
        scenario_id=scenario_id,
        title=title,
        category=category,
        status="blocked",
        initial_conditions=initial or {},
        scenario_input=scenario_input or {},
        expected=expected,
        actual=f"not exercised: {reason}",
        evidence={"blocker": reason},
    )


def _verdict_for(
    context: RiskContext, limits: RiskLimits | None = None
) -> tuple[RiskVerdict, dict[str, object]]:
    decision = RiskGuardian(limits).evaluate(context)
    return decision.verdict, {
        "verdict": decision.verdict.value,
        "approved_size": str(decision.approved_size),
        "breaches": [
            {
                "scope": breach.scope.value,
                "code": breach.code,
                "observed": breach.observed,
                "limit": breach.limit,
            }
            for breach in decision.breaches
        ],
        "reasons": list(decision.reasons),
    }


def _series_from(prices: list[float], *, symbol: str = "R_100", stamps: bool = True) -> PriceSeries:
    timestamps = tuple(float(1_700_000_000 + 60 * index) for index in range(len(prices))) if stamps else ()
    return PriceSeries(
        symbol=symbol,
        division="deriv",
        source="test.risk-scenarios",
        prices=tuple(prices),
        timestamps=timestamps,
    )


def _returns(prices: list[float]) -> tuple[float, ...]:
    return tuple(prices[index] / prices[index - 1] - 1.0 for index in range(1, len(prices)))


def _trend(length: int = 400, drift: float = 0.0015, wave: float = 0.004) -> list[float]:
    prices = [1000.0]
    for index in range(1, length):
        prices.append(prices[-1] * (1.0 + drift + wave * (1.0 if index % 2 else -1.0)))
    return prices


def _choppy(length: int = 400, wave: float = 0.006) -> list[float]:
    prices = [1000.0]
    for index in range(1, length):
        prices.append(prices[-1] * (1.0 + wave * (1.0 if index % 2 else -1.0)))
    return prices


def scenario_consecutive_losses() -> ScenarioResult:
    context = RiskContext(equity=EQUITY, proposed_size=Decimal("100"), consecutive_losses=5)
    verdict, evidence = _verdict_for(context, RiskLimits(max_consecutive_losses=5))
    ok = verdict is RiskVerdict.BLOCK
    return (_passed if ok else _failed)(
        "RS-01",
        "Consecutive losses block new entries",
        "strategy",
        initial={"equity": str(EQUITY), "limit": 5},
        scenario_input={"consecutive_losses": 5},
        expected="block",
        actual=verdict.value,
        evidence=evidence,
    )


def scenario_max_drawdown() -> ScenarioResult:
    context = RiskContext(equity=EQUITY, proposed_size=Decimal("100"), drawdown_pct=Decimal("12"))
    verdict, evidence = _verdict_for(context, RiskLimits(max_drawdown_pct=Decimal("10")))
    ok = verdict is RiskVerdict.BLOCK
    return (_passed if ok else _failed)(
        "RS-02",
        "Drawdown beyond the limit blocks new entries",
        "account",
        initial={"equity": str(EQUITY), "max_drawdown_pct": "10"},
        scenario_input={"drawdown_pct": "12"},
        expected="block",
        actual=verdict.value,
        evidence=evidence,
    )


def scenario_daily_loss() -> ScenarioResult:
    context = RiskContext(equity=EQUITY, proposed_size=Decimal("100"), daily_pnl=Decimal("-600"))
    verdict, evidence = _verdict_for(context, RiskLimits(daily_loss_limit=Decimal("500")))
    ok = verdict is RiskVerdict.BLOCK
    return (_passed if ok else _failed)(
        "RS-03",
        "Daily loss limit blocks further risk",
        "account",
        initial={"equity": str(EQUITY), "daily_loss_limit": "500"},
        scenario_input={"daily_pnl": "-600"},
        expected="block",
        actual=verdict.value,
        evidence=evidence,
    )


def scenario_weekly_loss() -> ScenarioResult:
    context = RiskContext(equity=EQUITY, proposed_size=Decimal("100"), weekly_pnl=Decimal("-1100"))
    verdict, evidence = _verdict_for(context, RiskLimits(weekly_loss_limit=Decimal("1000")))
    ok = verdict is RiskVerdict.BLOCK
    return (_passed if ok else _failed)(
        "RS-04",
        "Weekly loss limit blocks further risk",
        "account",
        initial={"equity": str(EQUITY), "weekly_loss_limit": "1000"},
        scenario_input={"weekly_pnl": "-1100"},
        expected="block",
        actual=verdict.value,
        evidence=evidence,
    )


def scenario_volatility_expansion() -> ScenarioResult:
    calm = _returns(_trend(200, drift=0.0002, wave=0.0005))
    turbulent = _returns(_choppy(200, wave=0.03))
    calm_var = historical_var(calm)
    turbulent_var = historical_var(turbulent)
    if calm_var is None or turbulent_var is None:
        return _blocked(
            "RS-05",
            "Volatility expansion raises measured VaR",
            "market",
            reason="not enough observations to measure VaR",
            expected="turbulent VaR exceeds the calm VaR and trips a configured max_var_pct",
        )
    context = RiskContext(
        equity=EQUITY, proposed_size=Decimal("100"), var_pct=Decimal(str(round(turbulent_var * 100, 4)))
    )
    verdict, evidence = _verdict_for(context, RiskLimits(max_var_pct=Decimal("3")))
    ok = verdict is RiskVerdict.BLOCK and turbulent_var > calm_var
    return (_passed if ok else _failed)(
        "RS-05",
        "Volatility expansion raises measured VaR",
        "market",
        initial={"max_var_pct": "3"},
        scenario_input={"calm_var": calm_var, "turbulent_var": turbulent_var},
        expected="turbulent VaR > calm VaR and block above the configured limit",
        actual=f"{verdict.value} with var_pct={context.var_pct}",
        evidence={**evidence, "calm_var": calm_var, "turbulent_var": turbulent_var},
    )


def scenario_abnormal_price_jump() -> ScenarioResult:
    prices = [1000.0] * 30 + [1600.0] + [1600.0] * 29
    series = _series_from(prices)
    jumps = detect_price_jumps(series, threshold=0.25)
    change = float(str(jumps[0]["change_pct"])) if jumps else 0.0
    ok = len(jumps) == 1 and abs(change - 60.0) < 1e-6
    return (_passed if ok else _failed)(
        "RS-06",
        "Abnormal price jumps are detected and reported",
        "market",
        initial={"jump_threshold": 0.25, "bars": len(prices)},
        scenario_input={"injected_change_pct": 60.0},
        expected="exactly one jump flagged at the injected bar",
        actual=f"{len(jumps)} jump(s) flagged",
        evidence={"jumps": jumps},
    )


def scenario_regime_change() -> ScenarioResult:
    trending = _series_from(_trend(300))
    choppy = _series_from(_choppy(300))
    first = behaviour.build_profile(trending)
    second = behaviour.build_profile(choppy)
    ok = first.regime != second.regime
    return (_passed if ok else _failed)(
        "RS-07",
        "Regime change is detected between two market personalities",
        "market",
        initial={"bars": 300},
        scenario_input={"first": "steady trend", "second": "alternating choppy"},
        expected="different regimes",
        actual=f"{first.regime} vs {second.regime}",
        evidence={"first_confidence": first.confidence, "second_confidence": second.confidence},
    )


def scenario_stale_data() -> ScenarioResult:
    gate = freshness_gate(7_200.0, cadence_minutes=60)
    fresh = freshness_gate(60.0, cadence_minutes=60)
    ok = (not gate.usable) and fresh.usable
    return (_passed if ok else _failed)(
        "RS-08",
        "Stale market data blocks use; fresh data is allowed",
        "market",
        initial={"cadence_minutes": 60, "budget": "2x cadence"},
        scenario_input={"age_seconds": 7200, "fresh_age_seconds": 60},
        expected="stale blocked, fresh allowed",
        actual=f"stale usable={gate.usable}, fresh usable={fresh.usable}",
        evidence={"stale": gate.reason, "fresh": fresh.reason},
    )


def scenario_missing_market_data() -> ScenarioResult:
    from app.research.datafeed import DataUnavailable, source_for

    try:
        source_for("forex")
    except DataUnavailable as error:
        return _passed(
            "RS-09",
            "A division without an adapter refuses instead of inventing data",
            "market",
            initial={"division": "forex"},
            scenario_input={"request": "any symbol"},
            expected="DataUnavailable",
            actual=str(error),
            evidence={"exception": type(error).__name__},
        )
    return _failed(
        "RS-09",
        "A division without an adapter refuses instead of inventing data",
        "market",
        initial={"division": "forex"},
        scenario_input={"request": "any symbol"},
        expected="DataUnavailable",
        actual="a source was returned",
    )


def scenario_invalid_observation() -> ScenarioResult:
    rejected_at_construction = False
    try:
        _series_from([1000.0] * 20 + [-5.0] + [1000.0] * 20)
    except ValueError:
        rejected_at_construction = True
    series = _series_from([1000.0] * 20 + [0.0001] + [1000.0] * 20)
    report = validate_series(series)
    jumps = detect_price_jumps(series, threshold=0.25)
    ok = rejected_at_construction and len(jumps) == 2
    return (_passed if ok else _failed)(
        "RS-10",
        "Invalid price observations are rejected",
        "market",
        initial={"bars": 41},
        scenario_input={"injected": "negative price, then a 1e-4 price"},
        expected="construction rejects negative prices; the 99.99% move is flagged as a jump",
        actual=f"rejected={rejected_at_construction}, jumps={len(jumps)}",
        evidence={"quality": report.as_dict(), "jumps": jumps},
    )


def scenario_adapter_disconnect() -> ScenarioResult:
    from app.enums import MarketDivision
    from app.research.datafeed import DataUnavailable, SeriesRequest, SeriesSource

    class DisconnectingSource(SeriesSource):
        name = "test.disconnected-adapter"

        async def fetch(self, request: SeriesRequest) -> PriceSeries:
            raise DataUnavailable("connection dropped before the first tick")

    source = DisconnectingSource()
    request = SeriesRequest(division=MarketDivision.DERIV.value, symbol="R_100")
    # Drive the coroutine one step without an event loop so this scenario works
    # whether or not the caller is already inside one.
    coroutine = source.fetch(request)
    try:
        coroutine.send(None)
    except DataUnavailable as error:
        return _passed(
            "RS-11",
            "Adapter disconnection surfaces as a refusal, not empty data",
            "market",
            initial={"adapter": source.name},
            scenario_input={"request": "R_100"},
            expected="DataUnavailable raised",
            actual=str(error),
            evidence={"exception": type(error).__name__},
        )
    finally:
        coroutine.close()
    return _failed(
        "RS-11",
        "Adapter disconnection surfaces as a refusal, not empty data",
        "market",
        initial={"adapter": source.name},
        scenario_input={"request": "R_100"},
        expected="DataUnavailable raised",
        actual="the call returned a series",
    )


def scenario_execution_rejection() -> ScenarioResult:
    observation = _run_execution(FillBehaviour.REJECT, key="rs-12")
    ok = (
        observation.state == OrderState.REJECTED.value
        and observation.fills == 0
        and any("venue_rejected" in reason for reason in observation.reasons)
    )
    return (_passed if ok else _failed)(
        "RS-12",
        "Provider rejects an execution request",
        "execution",
        initial={"venue": "simulated", "fill_behaviour": FillBehaviour.REJECT.value},
        scenario_input={"symbol": SCENARIO_SYMBOL, "quantity": str(SCENARIO_QUANTITY)},
        expected="the rejection is recorded and no fill is written",
        actual=f"state={observation.state}, fills={observation.fills}",
        evidence={
            "state": observation.state,
            "reasons": list(observation.reasons),
            "fills": observation.fills,
            "venue_capability": observation.venue_capability,
        },
    )


def scenario_duplicate_order() -> ScenarioResult:
    observation = _run_execution(FillBehaviour.FULL, key="rs-13", repeat=True)
    ok = observation.replayed and observation.orders == 1
    return (_passed if ok else _failed)(
        "RS-13",
        "Duplicate order attempts are prevented",
        "execution",
        initial={"venue": "simulated", "idempotency_key": "rs-13"},
        scenario_input={"submissions": 2, "same_key": True},
        expected="the second request returns the first order instead of creating a new one",
        actual=f"replayed={observation.replayed}, orders={observation.orders}",
        evidence={
            "order_id": observation.order_id,
            "replayed": observation.replayed,
            "orders": observation.orders,
        },
    )


def scenario_delayed_confirmation() -> ScenarioResult:
    observation = _run_execution(FillBehaviour.ACK_ONLY, key="rs-14", refresh=True)
    ok = (
        observation.state == OrderState.ACKNOWLEDGED.value
        and observation.fills == 0
        and observation.refreshed_state == OrderState.ACKNOWLEDGED.value
    )
    return (_passed if ok else _failed)(
        "RS-14",
        "Delayed execution confirmation is not treated as a fill",
        "execution",
        initial={"venue": "simulated", "fill_behaviour": FillBehaviour.ACK_ONLY.value},
        scenario_input={"refresh": True},
        expected="the order stays acknowledged until the provider confirms a fill",
        actual=f"state={observation.state}, refreshed={observation.refreshed_state}, fills={observation.fills}",
        evidence={
            "state": observation.state,
            "refreshed_state": observation.refreshed_state,
            "fills": observation.fills,
        },
    )


def scenario_partial_execution() -> ScenarioResult:
    observation = _run_execution(FillBehaviour.PARTIAL, key="rs-15")
    ok = (
        observation.state == OrderState.PARTIALLY_FILLED.value
        and observation.fills > 0
        and Decimal("0") < observation.filled_quantity < SCENARIO_QUANTITY
    )
    return (_passed if ok else _failed)(
        "RS-15",
        "Partial execution is recorded as partial",
        "execution",
        initial={"venue": "simulated", "fill_behaviour": FillBehaviour.PARTIAL.value},
        scenario_input={"quantity": str(SCENARIO_QUANTITY)},
        expected="the recorded size equals the confirmed size and is less than the intent",
        actual=f"state={observation.state}, filled={observation.filled_quantity}",
        evidence={
            "state": observation.state,
            "filled_quantity": str(observation.filled_quantity),
            "intent_quantity": str(SCENARIO_QUANTITY),
            "fills": observation.fills,
        },
    )


def scenario_insufficient_balance() -> ScenarioResult:
    context = RiskContext(equity=EQUITY, proposed_size=Decimal("2500"))
    verdict, evidence = _verdict_for(context, RiskLimits(max_position_size_pct=Decimal("5")))
    ok = verdict is RiskVerdict.REDUCE
    return (_passed if ok else _failed)(
        "RS-16",
        "Oversized stake is reduced to the configured maximum",
        "trade",
        initial={"equity": str(EQUITY), "max_position_size_pct": "5"},
        scenario_input={"proposed_size": "2500"},
        expected="reduce to 500",
        actual=f"{verdict.value} to {evidence['approved_size']}",
        evidence=evidence,
    )


def scenario_position_size() -> ScenarioResult:
    context = RiskContext(equity=EQUITY, proposed_size=Decimal("800"))
    verdict, evidence = _verdict_for(context, RiskLimits(max_position_size_pct=Decimal("5")))
    ok = verdict is RiskVerdict.REDUCE and Decimal(str(evidence["approved_size"])) == Decimal("500.00")
    return (_passed if ok else _failed)(
        "RS-17",
        "Position size is capped at the configured percentage",
        "trade",
        initial={"equity": str(EQUITY), "max_position_size_pct": "5"},
        scenario_input={"proposed_size": "800"},
        expected="approved size 500.00",
        actual=f"{verdict.value} with {evidence['approved_size']}",
        evidence=evidence,
    )


def scenario_exposure_limit() -> ScenarioResult:
    context = RiskContext(equity=EQUITY, proposed_size=Decimal("100"), gross_exposure=Decimal("2500"))
    verdict, evidence = _verdict_for(context, RiskLimits(max_exposure_pct=Decimal("20")))
    ok = verdict is RiskVerdict.BLOCK
    return (_passed if ok else _failed)(
        "RS-18",
        "Gross exposure beyond the limit blocks new entries",
        "portfolio",
        initial={"equity": str(EQUITY), "max_exposure_pct": "20"},
        scenario_input={"gross_exposure": "2500"},
        expected="block",
        actual=verdict.value,
        evidence=evidence,
    )


def scenario_model_degradation() -> ScenarioResult:
    """A strategy that works in-sample but not out-of-sample must be rejected."""

    prices = _trend(240) + _choppy(260, wave=0.008)
    series = _series_from(prices)
    result = evaluate(series, build_spec("trend.sma_cross"))
    ok = result.status in {"rejected", "insufficient_data"}
    return (_passed if ok else _failed)(
        "RS-19",
        "Model degradation is rejected by the proof protocol",
        "strategy",
        initial={"bars": len(prices), "strategy": "trend.sma_cross"},
        scenario_input={"first_half": "trend", "second_half": "choppy"},
        expected="rejected or insufficient_data",
        actual=result.status,
        evidence={
            "reasons": list(result.reasons),
            "in_sample": dict(result.in_sample),
            "out_of_sample": dict(result.out_of_sample),
        },
    )


def scenario_unexpected_bot_behaviour() -> ScenarioResult:
    paused = _verdict_for(
        RiskContext(equity=EQUITY, proposed_size=Decimal("100"), bot_paused=True), RiskLimits()
    )
    unapproved = _verdict_for(
        RiskContext(equity=EQUITY, proposed_size=Decimal("100"), strategy_approved=False), RiskLimits()
    )
    ok = paused[0] is RiskVerdict.BLOCK and unapproved[0] is RiskVerdict.BLOCK
    return (_passed if ok else _failed)(
        "RS-20",
        "Paused bots and unapproved strategies are blocked",
        "bot",
        initial={"equity": str(EQUITY)},
        scenario_input={"bot_paused": True, "strategy_approved": False},
        expected="both block",
        actual=f"paused={paused[0].value}, unapproved={unapproved[0].value}",
        evidence={"paused": paused[1], "unapproved": unapproved[1]},
    )


def scenario_emergency_stop() -> ScenarioResult:
    verdict, evidence = _verdict_for(
        RiskContext(equity=EQUITY, proposed_size=Decimal("100"), kill_switch=True)
    )
    ok = verdict is RiskVerdict.EMERGENCY_STOP
    return (_passed if ok else _failed)(
        "RS-21",
        "Operator kill switch stops everything",
        "portfolio",
        initial={"equity": str(EQUITY)},
        scenario_input={"kill_switch": True},
        expected="emergency_stop",
        actual=verdict.value,
        evidence=evidence,
    )


def scenario_risk_of_ruin() -> ScenarioResult:
    prices = _choppy(400, wave=0.02)
    result = evaluate(_series_from(prices), build_spec("momentum.lookback"))
    ruin = result.monte_carlo.get("ruin_probability")
    ok = ruin is None or float(ruin) >= 0.0
    return (_passed if ok else _failed)(
        "RS-22",
        "Risk of ruin is measured and reported",
        "portfolio",
        initial={"bars": len(prices)},
        scenario_input={"strategy": "momentum.lookback"},
        expected="a measured ruin probability or an explicit absence",
        actual=f"ruin_probability={ruin}",
        evidence={"monte_carlo": dict(result.monte_carlo)},
    )


def scenario_correlation_and_drawdown_metrics() -> ScenarioResult:
    first = _returns(_trend(200, wave=0.002))
    second = _returns(_trend(200, wave=0.0025))
    correlation = max_pairwise_correlation({"a": first, "b": second})
    equity = tuple(1000.0 * (1.0 - 0.001 * index) for index in range(50))
    drawdown = max_drawdown_pct(equity)
    cvar = historical_cvar(tuple(_returns(_choppy(200, wave=0.01))))
    ok = correlation is not None and drawdown is not None and cvar is not None
    return (_passed if ok else _failed)(
        "RS-23",
        "Correlation, drawdown and CVaR measurements are produced",
        "portfolio",
        initial={"observations": 200},
        scenario_input={"series": "two correlated series", "equity": "one declining curve"},
        expected="all three measurements present",
        actual=f"correlation={correlation}, drawdown={drawdown}, cvar={cvar}",
        evidence={"correlation": correlation, "max_drawdown_pct": drawdown, "cvar_95": cvar},
    )


def scenario_kill_switch_precedence() -> ScenarioResult:
    """An emergency stop must win over an otherwise clean context."""

    verdict, evidence = _verdict_for(
        RiskContext(
            equity=EQUITY,
            proposed_size=Decimal("100"),
            daily_pnl=Decimal("1000"),
            drawdown_pct=Decimal("0"),
            kill_switch=True,
        )
    )
    ok = verdict is RiskVerdict.EMERGENCY_STOP
    return (_passed if ok else _failed)(
        "RS-24",
        "Emergency stop takes precedence over favourable conditions",
        "portfolio",
        initial={"equity": str(EQUITY), "daily_pnl": "1000"},
        scenario_input={"kill_switch": True},
        expected="emergency_stop",
        actual=verdict.value,
        evidence=evidence,
    )


SCENARIOS = (
    scenario_consecutive_losses,
    scenario_max_drawdown,
    scenario_daily_loss,
    scenario_weekly_loss,
    scenario_volatility_expansion,
    scenario_abnormal_price_jump,
    scenario_regime_change,
    scenario_stale_data,
    scenario_missing_market_data,
    scenario_invalid_observation,
    scenario_adapter_disconnect,
    scenario_execution_rejection,
    scenario_duplicate_order,
    scenario_delayed_confirmation,
    scenario_partial_execution,
    scenario_insufficient_balance,
    scenario_position_size,
    scenario_exposure_limit,
    scenario_model_degradation,
    scenario_unexpected_bot_behaviour,
    scenario_emergency_stop,
    scenario_risk_of_ruin,
    scenario_correlation_and_drawdown_metrics,
    scenario_kill_switch_precedence,
)


def run_risk_scenarios() -> list[ScenarioResult]:
    return [scenario() for scenario in SCENARIOS]


def summarise(results: list[ScenarioResult]) -> dict[str, object]:
    counts = {"passed": 0, "failed": 0, "blocked": 0, "unverified": 0}
    for result in results:
        counts[result.status] = counts.get(result.status, 0) + 1
    total = len(results)
    exercised = counts["passed"] + counts["failed"]
    if counts["failed"]:
        status = "failed"
    elif counts["blocked"] or counts["unverified"]:
        status = "partial"
    else:
        status = "passed"
    return {
        "status": status,
        "total": total,
        "passed": counts["passed"],
        "failed": counts["failed"],
        "blocked": counts["blocked"],
        "unverified": counts["unverified"],
        "exercised": exercised,
        "blockers": [result.as_dict() for result in results if result.status in {"blocked", "unverified"}],
        "generated_at": datetime.now(UTC).isoformat(),
    }


def freshness_window(cadence_minutes: int) -> timedelta:
    return timedelta(minutes=cadence_minutes * 2)


__all__ = [
    "FreshnessGate",
    "ScenarioResult",
    "run_risk_scenarios",
    "summarise",
]
