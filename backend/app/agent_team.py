from bisect import bisect_left
from decimal import ROUND_HALF_UP, Decimal
from math import log, sqrt
from statistics import pstdev
from typing import Literal

from app.schemas import AgentReport, TradeAnalysisOut


AgentStatus = Literal["pass", "block", "signal"]


def estimate_win_probability(
    ticks: list[tuple[int, float]],
    contract_type: Literal["CALL", "PUT"],
    duration: int,
    duration_unit: Literal["t", "s", "m", "h", "d"],
    prior_weight: int = 20,
    prior_wins: int = 0,
    prior_losses: int = 0,
) -> tuple[Decimal, int, int, int]:
    if duration_unit == "t":
        horizon = duration
        indices = (
            (start, start + horizon)
            for start in range(0, len(ticks) - horizon, horizon)
        )
    else:
        seconds_per_unit = {"s": 1, "m": 60, "h": 3600, "d": 86400}
        horizon_seconds = duration * seconds_per_unit[duration_unit]
        times = [tick[0] for tick in ticks]

        def intervals():
            start = 0
            while start < len(ticks):
                end = bisect_left(times, times[start] + horizon_seconds, start + 1)
                if end >= len(ticks):
                    break
                yield start, end
                start = end

        indices = intervals()

    successes = 0
    observations = 0
    for start, end in indices:
        change = ticks[end][1] - ticks[start][1]
        if change == 0:
            continue
        observations += 1
        if (change > 0) == (contract_type == "CALL"):
            successes += 1

    if observations == 0:
        return Decimal("0.5"), 0, 0, 0

    # Beta shrinkage: the flat prior (prior_weight/2 each side) keeps small samples near 0.5, and the
    # per-symbol prior adds settled history so a market with a real edge converges faster.
    alpha = Decimal(prior_weight) / 2 + Decimal(prior_wins)
    beta = Decimal(prior_weight) / 2 + Decimal(prior_losses)
    probability = (Decimal(successes) + alpha) / (Decimal(observations) + alpha + beta)
    standard_error = sqrt(float(probability * (1 - probability)) / observations)
    precision = max(0, min(99, round(100 * (1 - 1.96 * standard_error))))
    return probability, observations, successes, precision


def volatility_regime(
    ticks: list[tuple[int, float]],
    lookback: int = 120,
) -> tuple[Literal["calm", "normal", "volatile"], Decimal]:
    """Compare recent realised volatility with the full window.

    Ratio bands keep the label stable and cheap to explain: a recent stretch running at 1.5x the
    window's own volatility is "volatile", 0.6x or less is "calm".
    """
    if len(ticks) < 3:
        return "normal", Decimal("0")
    returns = [
        log(later / earlier)
        for (_, earlier), (_, later) in zip(ticks, ticks[1:])
        if earlier > 0 and later > 0
    ]
    if len(returns) < 3:
        return "normal", Decimal("0")
    baseline = pstdev(returns)
    recent = pstdev(returns[-min(lookback, len(returns)):])
    if baseline == 0:
        return "normal", Decimal("0")
    ratio = recent / baseline
    regime: Literal["calm", "normal", "volatile"] = (
        "volatile" if ratio >= 1.5 else "calm" if ratio <= 0.6 else "normal"
    )
    return regime, Decimal(str(round(recent, 8)))


def review_trade(
    analysis: TradeAnalysisOut,
    account_type: Literal["demo", "live"],
    stake: Decimal,
    balance: Decimal,
    max_trade_stake: Decimal,
    min_trade_stake: Decimal,
    open_contracts: int,
    open_exposure: Decimal,
    daily_profit: Decimal,
    daily_profit_target: Decimal | None,
    daily_loss_limit: Decimal | None,
    demo_automation_enabled: bool,
    live_execution_enabled: bool,
    orders_last_hour: int = 0,
    max_orders_per_hour: int | None = None,
) -> tuple[Literal["enter", "signal", "wait"], list[AgentReport]]:
    market_open = analysis.exchange_is_open
    market_status: AgentStatus = "pass" if market_open else "block"
    market_summary = (
        f"{analysis.market_name} is open for {analysis.symbol}."
        if market_open
        else f"{analysis.market_name} is reported closed for {analysis.symbol}."
    )
    market = AgentReport(
        name="Market Scout",
        role="Market availability",
        status=market_status,
        summary=market_summary,
    )

    thin_volatile_sample = (
        analysis.volatility_regime == "volatile" and analysis.sample_size < 60
    )
    quant_pass = (
        analysis.sample_size >= 100
        and analysis.probability >= Decimal("0.58")
        and analysis.ev > 0
        and analysis.confidence >= 55
        and not thin_volatile_sample
    )
    quant = AgentReport(
        name="Quant Analyst",
        role="Statistical signal review",
        status="pass" if quant_pass else "block",
        summary=(
            f"p={analysis.probability:.3f}, EV={analysis.ev}, "
            f"confidence={analysis.confidence}%, n={analysis.sample_size}, "
            f"regime={analysis.volatility_regime}"
            + (", volatile regime with a thin sample" if thin_volatile_sample else "")
            + "; these calibrated tick statistics are heuristic, not a forecast guarantee."
        ),
    )

    risk_reasons: list[str] = []
    if stake < min_trade_stake:
        risk_reasons.append(f"stake is below minimum {min_trade_stake}")
    if stake > max_trade_stake:
        risk_reasons.append(f"stake exceeds configured cap {max_trade_stake}")
    if stake > balance * Decimal("0.02"):
        risk_reasons.append("stake exceeds 2% of current account balance")
    if open_contracts >= 3:
        risk_reasons.append("three or more contracts are already open")
    if open_exposure + stake > balance * Decimal("0.05"):
        risk_reasons.append("open exposure would exceed 5% of current balance")
    if daily_profit_target is not None and daily_profit >= daily_profit_target:
        risk_reasons.append("daily profit target has been reached")
    if daily_loss_limit is not None and daily_profit <= -daily_loss_limit:
        risk_reasons.append("daily loss limit has been reached")
    if max_orders_per_hour is not None and orders_last_hour >= max_orders_per_hour:
        risk_reasons.append(
            f"hourly order cap reached ({orders_last_hour} of {max_orders_per_hour} in the last hour)"
        )
    if account_type == "demo" and not demo_automation_enabled:
        risk_reasons.append("demo agent trading is disabled in settings")
    risk_pass = not risk_reasons
    risk = AgentReport(
        name="Risk Officer",
        role="Stake and exposure limits",
        status="pass" if risk_pass else "block",
        summary="Risk limits passed." if risk_pass else "; ".join(risk_reasons) + ".",
    )

    goals_configured = daily_profit_target is not None and daily_loss_limit is not None
    goal_reached = daily_profit_target is not None and daily_profit >= daily_profit_target
    loss_limit_reached = daily_loss_limit is not None and daily_profit <= -daily_loss_limit
    goal_pass = goals_configured and not goal_reached and not loss_limit_reached
    goal_summary = (
        f"Today's UTC settled P/L from trades opened today is {daily_profit}; "
        f"target is {daily_profit_target} and "
        f"loss limit is {daily_loss_limit}."
        if goals_configured
        else "Set both a daily profit target and daily loss limit to activate goal monitoring."
    )
    goal_manager = AgentReport(
        name="Profit Goal Manager",
        role="Daily target and stop controls",
        status="pass" if goal_pass else "block",
        summary=goal_summary,
    )

    approved = market_open and quant_pass and risk_pass and goal_pass
    if not approved:
        decision: Literal["enter", "signal", "wait"] = "wait"
        execution_status: AgentStatus = "block"
        execution_summary = "No execution: one or more review gates blocked the trade."
    elif account_type == "demo" and daily_profit_target is not None and daily_loss_limit is not None:
        decision = "enter"
        execution_status = "pass"
        execution_summary = "Demo execution is allowed after all agent gates pass."
    elif account_type == "demo":
        decision = "wait"
        execution_status = "block"
        execution_summary = "Set a daily profit target and daily loss limit before demo agent execution."
    elif live_execution_enabled and goals_configured:
        decision = "enter"
        execution_status = "pass"
        execution_summary = (
            "Live execution is enabled for this account and every agent gate passed; "
            "the order is submitted with real funds under the configured limits."
        )
    else:
        decision = "signal"
        execution_status = "signal"
        execution_summary = "Live signal only; enable live agent execution in settings to place orders."

    execution = AgentReport(
        name="Execution Supervisor",
        role="Execution policy",
        status=execution_status,
        summary=execution_summary,
    )
    return decision, [market, quant, risk, goal_manager, execution]


HORIZON_CANDIDATES: tuple[tuple[int, Literal["t"]], ...] = ((1, "t"), (3, "t"), (5, "t"), (10, "t"))


def horizon_scan(
    ticks: list[tuple[int, float]],
    contract_type: Literal["CALL", "PUT"],
    payout_ratio: Decimal,
    prior_wins: int = 0,
    prior_losses: int = 0,
    candidates: tuple[tuple[int, Literal["t"]], ...] = HORIZON_CANDIDATES,
) -> list[dict[str, object]]:
    """Expected value per candidate horizon, so the desk picks a duration instead of assuming one.

    `payout_ratio` is payout per unit stake from the proposal. EV is expressed per unit stake so
    horizons with different payouts stay comparable.
    """
    scan: list[dict[str, object]] = []
    for duration, unit in candidates:
        probability, observations, successes, confidence = estimate_win_probability(
            ticks,
            contract_type,
            duration,
            unit,
            prior_wins=prior_wins,
            prior_losses=prior_losses,
        )
        if observations == 0:
            continue
        ev = (probability * payout_ratio) - Decimal("1")
        scan.append(
            {
                "duration": duration,
                "duration_unit": unit,
                "probability": probability,
                "ev": ev,
                "sample_size": observations,
                "wins": successes,
                "confidence": confidence,
            }
        )
    scan.sort(key=lambda option: (option["ev"], option["confidence"]), reverse=True)
    return scan
