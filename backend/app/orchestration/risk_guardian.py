"""Independent risk authority.

Risk Guardian is intentionally a leaf module: it depends on nothing in the
orchestration or market packages, so no orchestration path can import around it.
Every decision is deterministic and explainable, and a veto is final.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from app.enums import RiskScope, RiskVerdict
from app.observability.latency import RECORDER, Stage

ZERO = Decimal("0")


class RiskConfigurationError(ValueError):
    pass


@dataclass(frozen=True)
class RiskLimits:
    """Hard limits. ``None`` means the limit is not configured, not unlimited."""

    max_drawdown_pct: Decimal | None = Decimal("10")
    daily_loss_limit: Decimal | None = None
    max_consecutive_losses: int | None = 5
    max_exposure_pct: Decimal | None = Decimal("20")
    max_position_size_pct: Decimal | None = Decimal("5")
    max_correlated_exposure_pct: Decimal | None = Decimal("30")
    weekly_loss_limit: Decimal | None = None
    max_var_pct: Decimal | None = None
    max_concentration_hhi: Decimal | None = None
    max_execution_failure_rate: Decimal | None = None
    max_notional: Decimal | None = None
    max_open_positions: int | None = None
    max_daily_trades: int | None = None
    allow_new_positions: bool = True

    def validate(self) -> None:
        for name in (
            "max_drawdown_pct",
            "max_exposure_pct",
            "max_position_size_pct",
            "max_correlated_exposure_pct",
            "max_var_pct",
            "max_concentration_hhi",
        ):
            value = getattr(self, name)
            if value is not None and value <= ZERO:
                raise RiskConfigurationError(f"{name} must be positive when configured")
        if self.daily_loss_limit is not None and self.daily_loss_limit <= ZERO:
            raise RiskConfigurationError("daily_loss_limit must be positive when configured")
        if self.weekly_loss_limit is not None and self.weekly_loss_limit <= ZERO:
            raise RiskConfigurationError("weekly_loss_limit must be positive when configured")
        if self.max_execution_failure_rate is not None and not (
            ZERO <= self.max_execution_failure_rate <= Decimal("1")
        ):
            raise RiskConfigurationError("max_execution_failure_rate must be a fraction between 0 and 1")
        if self.max_consecutive_losses is not None and self.max_consecutive_losses < 1:
            raise RiskConfigurationError("max_consecutive_losses must be at least 1")
        if self.max_notional is not None and self.max_notional <= ZERO:
            raise RiskConfigurationError("max_notional must be positive when configured")
        for name in ("max_open_positions", "max_daily_trades"):
            value = getattr(self, name)
            if value is not None and value < 1:
                raise RiskConfigurationError(f"{name} must be at least 1")


@dataclass(frozen=True)
class RiskContext:
    """Everything Risk Guardian needs, grouped by the scope that owns it."""

    equity: Decimal
    proposed_size: Decimal = ZERO
    daily_pnl: Decimal = ZERO
    drawdown_pct: Decimal = ZERO
    gross_exposure: Decimal = ZERO
    correlated_exposure: Decimal = ZERO
    consecutive_losses: int = 0
    win_streak: int = 0
    open_positions: int = 0
    market_open: bool = True
    kill_switch: bool = False
    bot_paused: bool = False
    strategy_approved: bool = True
    weekly_pnl: Decimal = ZERO
    var_pct: Decimal | None = None
    concentration_hhi: Decimal | None = None
    execution_failure_rate: Decimal | None = None
    data_fresh: bool = True
    #: Stage 2 state: rules that expired, and a reconciliation that did not come back clean.
    instrument_rules_stale: bool = False
    instrument_rules_missing: bool = False
    reconciliation_degraded: bool = False
    reconciliation_reason: str = ""
    pending_exposure: Decimal = ZERO
    daily_trades: int = 0
    #: Set when a profile is missing, disabled, unapproved or explicitly stale. It is a refusal, not a warning.
    profile_state: str = "active"


@dataclass(frozen=True)
class RiskBreach:
    scope: RiskScope
    code: str
    message: str
    observed: str
    limit: str


@dataclass(frozen=True)
class RiskDecision:
    verdict: RiskVerdict
    breaches: tuple[RiskBreach, ...] = field(default_factory=tuple)
    approved_size: Decimal = ZERO
    reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def veto(self) -> bool:
        return self.verdict in (RiskVerdict.BLOCK, RiskVerdict.EMERGENCY_STOP)


def _pct_of(equity: Decimal, pct: Decimal) -> Decimal:
    return (equity * pct / Decimal("100")).quantize(Decimal("0.01"))


class RiskGuardian:
    """Single risk authority with veto power over every execution path."""

    def __init__(self, limits: RiskLimits | None = None) -> None:
        self.limits = limits or RiskLimits()
        self.limits.validate()

    def evaluate(self, context: RiskContext) -> RiskDecision:
        with RECORDER.measure(Stage.RISK):
            return self._evaluate(context)

    def _evaluate(self, context: RiskContext) -> RiskDecision:
        breaches: list[RiskBreach] = []

        if context.kill_switch:
            return RiskDecision(
                verdict=RiskVerdict.EMERGENCY_STOP,
                breaches=(
                    RiskBreach(
                        scope=RiskScope.PORTFOLIO,
                        code="kill_switch_active",
                        message="Operator kill switch is active.",
                        observed="active",
                        limit="inactive",
                    ),
                ),
                approved_size=ZERO,
                reasons=("Emergency stop is engaged; no new or existing exposure may be opened.",),
            )

        if context.profile_state != "active":
            return RiskDecision(
                verdict=RiskVerdict.BLOCK,
                breaches=(
                    RiskBreach(
                        scope=RiskScope.ACCOUNT,
                        code=f"profile_{context.profile_state}",
                        message="The effective risk profile cannot authorise trading.",
                        observed=context.profile_state,
                        limit="active",
                    ),
                ),
                approved_size=ZERO,
                reasons=(f"Risk profile state is {context.profile_state}.",),
            )

        if context.instrument_rules_missing:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.MARKET,
                    code="instrument_rules_missing",
                    message="No persisted instrument rules for this venue and symbol.",
                    observed="missing",
                    limit="present",
                )
            )
        if context.instrument_rules_stale:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.MARKET,
                    code="instrument_rules_stale",
                    message="Instrument rules have expired; refresh before trading.",
                    observed="expired",
                    limit="fresh",
                )
            )
        if context.reconciliation_degraded:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.ACCOUNT,
                    code="reconciliation_degraded",
                    message="Execution state is not reconciled; trading is restricted by policy.",
                    observed=context.reconciliation_reason or "unresolved",
                    limit="matched",
                )
            )
        if not context.data_fresh:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.MARKET,
                    code="stale_market_data",
                    message="Market data is stale.",
                    observed="stale",
                    limit="fresh",
                )
            )
        if limits := self.limits:
            if limits.max_notional is not None and context.proposed_size > limits.max_notional:
                breaches.append(
                    RiskBreach(
                        scope=RiskScope.TRADE,
                        code="max_notional",
                        message="Proposed notional exceeds the configured maximum.",
                        observed=str(context.proposed_size),
                        limit=str(limits.max_notional),
                    )
                )
            if limits.max_open_positions is not None and context.open_positions >= limits.max_open_positions:
                breaches.append(
                    RiskBreach(
                        scope=RiskScope.ACCOUNT,
                        code="max_open_positions",
                        message="Maximum simultaneous positions reached.",
                        observed=str(context.open_positions),
                        limit=str(limits.max_open_positions),
                    )
                )
            if limits.max_daily_trades is not None and context.daily_trades >= limits.max_daily_trades:
                breaches.append(
                    RiskBreach(
                        scope=RiskScope.TRADE,
                        code="max_daily_trades",
                        message="Daily trade count reached.",
                        observed=str(context.daily_trades),
                        limit=str(limits.max_daily_trades),
                    )
                )
        if context.equity <= ZERO:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.ACCOUNT,
                    code="non_positive_equity",
                    message="Account equity must be positive.",
                    observed=str(context.equity),
                    limit="> 0",
                )
            )

        limits = self.limits
        if limits.daily_loss_limit is not None and context.daily_pnl <= -limits.daily_loss_limit:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.ACCOUNT,
                    code="daily_loss_limit",
                    message="Daily loss limit reached.",
                    observed=str(context.daily_pnl),
                    limit=f"-{limits.daily_loss_limit}",
                )
            )
        if limits.max_drawdown_pct is not None and context.drawdown_pct >= limits.max_drawdown_pct:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.PORTFOLIO,
                    code="max_drawdown",
                    message="Maximum drawdown reached.",
                    observed=f"{context.drawdown_pct}%",
                    limit=f"{limits.max_drawdown_pct}%",
                )
            )
        if limits.weekly_loss_limit is not None and context.weekly_pnl <= -limits.weekly_loss_limit:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.ACCOUNT,
                    code="weekly_loss_limit",
                    message="Weekly loss limit reached.",
                    observed=str(context.weekly_pnl),
                    limit=f"-{limits.weekly_loss_limit}",
                )
            )
        if (
            limits.max_var_pct is not None
            and context.var_pct is not None
            and context.var_pct >= limits.max_var_pct
        ):
            breaches.append(
                RiskBreach(
                    scope=RiskScope.PORTFOLIO,
                    code="var_limit",
                    message="Value at Risk exceeds the configured limit.",
                    observed=f"{context.var_pct}%",
                    limit=f"{limits.max_var_pct}%",
                )
            )
        if (
            limits.max_concentration_hhi is not None
            and context.concentration_hhi is not None
            and context.concentration_hhi >= limits.max_concentration_hhi
        ):
            breaches.append(
                RiskBreach(
                    scope=RiskScope.PORTFOLIO,
                    code="concentration_limit",
                    message="Portfolio concentration exceeds the configured limit.",
                    observed=str(context.concentration_hhi),
                    limit=str(limits.max_concentration_hhi),
                )
            )
        if (
            limits.max_execution_failure_rate is not None
            and context.execution_failure_rate is not None
            and context.execution_failure_rate >= limits.max_execution_failure_rate
        ):
            breaches.append(
                RiskBreach(
                    scope=RiskScope.TRADE,
                    code="execution_failure_rate",
                    message="Execution failure rate exceeds the configured limit.",
                    observed=str(context.execution_failure_rate),
                    limit=str(limits.max_execution_failure_rate),
                )
            )
        if (
            limits.max_consecutive_losses is not None
            and context.consecutive_losses >= limits.max_consecutive_losses
        ):
            breaches.append(
                RiskBreach(
                    scope=RiskScope.ACCOUNT,
                    code="consecutive_losses",
                    message="Consecutive loss limit reached.",
                    observed=str(context.consecutive_losses),
                    limit=str(limits.max_consecutive_losses),
                )
            )
        if not context.market_open:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.MARKET,
                    code="market_closed",
                    message="Market is closed.",
                    observed="closed",
                    limit="open",
                )
            )
        if not context.strategy_approved:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.STRATEGY,
                    code="strategy_not_approved",
                    message="Strategy is not approved for execution.",
                    observed="unapproved",
                    limit="approved",
                )
            )
        if not context.data_fresh:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.MARKET,
                    code="stale_data",
                    message="Market data is stale or of unknown age.",
                    observed="stale",
                    limit="fresh",
                )
            )
        if context.bot_paused:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.BOT,
                    code="bot_paused",
                    message="Bot is paused.",
                    observed="paused",
                    limit="running",
                )
            )
        if not limits.allow_new_positions:
            breaches.append(
                RiskBreach(
                    scope=RiskScope.PORTFOLIO,
                    code="new_positions_disabled",
                    message="New positions are disabled by policy.",
                    observed="disabled",
                    limit="enabled",
                )
            )

        approved_size = context.proposed_size

        if limits.max_position_size_pct is not None and context.equity > ZERO:
            cap = _pct_of(context.equity, limits.max_position_size_pct)
            if approved_size > cap:
                if cap > ZERO:
                    breaches.append(
                        RiskBreach(
                            scope=RiskScope.TRADE,
                            code="position_size_cap",
                            message="Proposed size reduced to the position size cap.",
                            observed=str(approved_size),
                            limit=str(cap),
                        )
                    )
                else:
                    breaches.append(
                        RiskBreach(
                            scope=RiskScope.TRADE,
                            code="position_size_exceeds_equity",
                            message="Equity is too small for any position.",
                            observed=str(approved_size),
                            limit=str(cap),
                        )
                    )
                approved_size = cap

        if limits.max_exposure_pct is not None and context.equity > ZERO:
            cap = _pct_of(context.equity, limits.max_exposure_pct)
            remaining = cap - context.gross_exposure
            if remaining <= ZERO:
                breaches.append(
                    RiskBreach(
                        scope=RiskScope.PORTFOLIO,
                        code="max_exposure",
                        message="Gross exposure cap reached.",
                        observed=str(context.gross_exposure),
                        limit=str(cap),
                    )
                )
                approved_size = ZERO
            elif approved_size > remaining:
                breaches.append(
                    RiskBreach(
                        scope=RiskScope.PORTFOLIO,
                        code="exposure_cap",
                        message="Proposed size reduced to remaining exposure capacity.",
                        observed=str(approved_size),
                        limit=str(remaining),
                    )
                )
                approved_size = remaining

        if limits.max_correlated_exposure_pct is not None and context.equity > ZERO:
            cap = _pct_of(context.equity, limits.max_correlated_exposure_pct)
            if context.correlated_exposure >= cap:
                breaches.append(
                    RiskBreach(
                        scope=RiskScope.PORTFOLIO,
                        code="correlated_exposure",
                        message="Correlated exposure cap reached.",
                        observed=str(context.correlated_exposure),
                        limit=str(cap),
                    )
                )

        hard_codes = {
            "non_positive_equity",
            "daily_loss_limit",
            "max_drawdown",
            "consecutive_losses",
            "market_closed",
            "strategy_not_approved",
            "bot_paused",
            "new_positions_disabled",
            "max_exposure",
            "correlated_exposure",
            "position_size_exceeds_equity",
            "weekly_loss_limit",
            "var_limit",
            "concentration_limit",
            "execution_failure_rate",
            "stale_data",
            "stale_market_data",
            "instrument_rules_missing",
            "instrument_rules_stale",
            "reconciliation_degraded",
            "max_notional",
            "max_open_positions",
            "max_daily_trades",
        }
        if any(breach.code in hard_codes for breach in breaches):
            verdict = RiskVerdict.BLOCK
            approved_size = ZERO
        elif breaches:
            verdict = RiskVerdict.REDUCE
        else:
            verdict = RiskVerdict.ALLOW

        reasons = tuple(breach.message for breach in breaches) or ("All configured risk limits passed.",)
        return RiskDecision(
            verdict=verdict,
            breaches=tuple(breaches),
            approved_size=max(approved_size, ZERO),
            reasons=reasons,
        )
