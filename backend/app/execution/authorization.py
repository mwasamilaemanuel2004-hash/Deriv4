"""The gate between a decision and the execution gateway: eligibility, dynamic risk, kernel.

Three authorities answer three different questions, and an order passes only if all three
agree:

* `assess` - is this trade worth taking with this equity, at this cost, right now?
* `budget_for` - how much of the class budget do today's conditions justify?
* `pretrade_check` - is the price on the tick grid and inside the notional and collar caps?

The gateway is not asked to re-derive any of it. It calls `from_intent`, and a refusal is
raised before an order row exists, so a failed screen has nothing to reach the venue with.
A passing authorisation is still not permission to bypass Hard Risk; it is the floor beneath
it.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.capital.classes import CapitalError, classify
from app.capital.dynamic_risk import ConditionError, MarketCondition, RiskBudget, budget_for
from app.capital.eligibility import Assessment, Proposal, ProposalError, Verdict, assess
from app.execution.micro import MicroRules
from app.execution.native_kernel import pretrade_check

ZERO = Decimal("0")


class AuthorizerConfigError(ValueError):
    """The authoriser is configured with something it cannot use."""


@dataclass(frozen=True)
class AuthorizerConfig:
    rules: MicroRules
    expected_edge_bps: Decimal
    tick_price: Decimal  # one tick, in price units
    tick_size_ticks: int  # the same tick, in integer tick units
    max_notional_ticks: int  # ticks * lots cap for the kernel screen
    reference_price_ticks: int
    collar_bps: int = 50
    data_budget_seconds: int = 60

    def __post_init__(self) -> None:
        if self.tick_price <= ZERO:
            raise AuthorizerConfigError("tick_price must be positive")
        if self.tick_size_ticks <= 0 or self.max_notional_ticks <= 0:
            raise AuthorizerConfigError("kernel caps must be positive")
        if self.reference_price_ticks <= 0:
            raise AuthorizerConfigError("reference_price_ticks must be positive")
        if self.collar_bps <= 0:
            raise AuthorizerConfigError("collar_bps must be positive")


@dataclass(frozen=True)
class AuthorizationRequest:
    equity: Decimal
    price: Decimal
    price_ticks: int
    stop_pct: Decimal
    condition: MarketCondition
    open_positions: int = 0


@dataclass(frozen=True)
class Authorization:
    allowed: bool
    codes: tuple[str, ...]
    reasons: tuple[str, ...]
    verdict: str
    budget: RiskBudget | None
    assessment: Assessment | None
    kernel_mask: int

    def as_dict(self) -> dict[str, object]:
        return {
            "allowed": self.allowed,
            "codes": list(self.codes),
            "reasons": list(self.reasons),
            "verdict": self.verdict,
            "risk_budget": None if self.budget is None else self.budget.as_dict(),
            "assessment": None if self.assessment is None else self.assessment.as_dict(),
            "kernel_mask": self.kernel_mask,
        }


def _code(reason: str) -> str:
    return reason.split(":", 1)[0].strip()


class OrderAuthorizer:
    """One composition of the three authorities, callable from the gateway."""

    def __init__(self, config: AuthorizerConfig) -> None:
        self.config = config

    def authorize(self, request: AuthorizationRequest) -> Authorization:
        try:
            position = classify(request.equity)
        except CapitalError as error:
            return self._deny(("UNCLASSIFIABLE_EQUITY",), (str(error),))

        try:
            budget = budget_for(
                position,
                request.condition,
                data_budget_seconds=self.config.data_budget_seconds,
            )
        except ConditionError as error:
            return self._deny(("CONDITION_INVALID",), (str(error),))

        if budget.halted:
            return self._deny(
                tuple(_code(reason) for reason in budget.reasons), budget.reasons, budget=budget
            )

        try:
            assessment = assess(
                Proposal(
                    equity=request.equity,
                    price=request.price,
                    stop_pct=request.stop_pct,
                    expected_edge_bps=self.config.expected_edge_bps,
                    rules=self.config.rules,
                    open_positions=request.open_positions,
                ),
                risk_budget_override=budget.effective,
            )
        except ProposalError as error:
            return self._deny(("PROPOSAL_INVALID",), (str(error),), budget=budget)

        if assessment.verdict is not Verdict.TRADE:
            codes = tuple(_code(reason) for reason in assessment.reasons) or (
                assessment.verdict.value.upper(),
            )
            return self._deny(codes, assessment.reasons, budget=budget, assessment=assessment)

        quantity = assessment.quantity
        if quantity is None or quantity != quantity.to_integral_value():
            return self._deny(
                ("LOT_FRACTIONAL",),
                (
                    f"authorised quantity {quantity} is not a whole number of contracts; the "
                    "kernel screens integer lots, so this instrument needs an explicit mapping",
                ),
                budget=budget,
                assessment=assessment,
            )
        lots = int(quantity)

        screen = pretrade_check(
            request.price_ticks,
            lots,
            tick_size=self.config.tick_size_ticks,
            max_notional=self.config.max_notional_ticks,
            reference_price=self.config.reference_price_ticks,
            collar_bps=self.config.collar_bps,
        )
        if not screen.ok:
            return self._deny(
                tuple(f"KERNEL_{name}" for name in screen.failures),
                (f"the kernel refused the order: {', '.join(screen.failures)}",),
                budget=budget,
                assessment=assessment,
                kernel_mask=screen.mask,
            )

        return Authorization(
            allowed=True,
            codes=(),
            reasons=(),
            verdict=Verdict.TRADE.value,
            budget=budget,
            assessment=assessment,
            kernel_mask=0,
        )

    def from_intent(self, intent: object, risk_context: object) -> Authorization:
        """Adapt a gateway intent. Missing price or stop is a refusal, not a default."""
        price = getattr(intent, "price", None) or getattr(intent, "reference_price", None)
        reference = getattr(intent, "reference_price", None)
        stop = getattr(intent, "stop_price", None)
        equity = getattr(risk_context, "equity", None)
        if price is None or reference is None:
            return self._deny(("PRICE_REQUIRED",), ("an order without a price cannot be screened",))
        if stop is None:
            return self._deny(("STOP_REQUIRED",), ("an order without a stop has no bounded loss",))
        if equity is None:
            return self._deny(("EQUITY_REQUIRED",), ("no equity means no risk budget",))
        ticks = Decimal(price) / self.config.tick_price
        if ticks != ticks.to_integral_value():
            return self._deny(
                ("PRICE_NOT_ON_TICK_GRID",),
                (f"{price} is not a whole number of ticks of {self.config.tick_price}",),
            )
        stop_pct = abs(Decimal(price) - Decimal(stop)) / Decimal(price)
        if not ZERO < stop_pct < Decimal("1"):
            return self._deny(("STOP_INVALID",), (f"stop distance is {stop_pct}",))
        return self.authorize(
            AuthorizationRequest(
                equity=Decimal(equity),
                price=Decimal(price),
                price_ticks=int(ticks),
                stop_pct=stop_pct,
                condition=getattr(risk_context, "condition", None)
                or MarketCondition(
                    regime_quality=Decimal("1"),
                    volatility_percentile=Decimal("0.5"),
                    recent_drawdown_pct=Decimal("0"),
                    data_age_seconds=0,
                ),
            )
        )

    @staticmethod
    def _deny(
        codes: tuple[str, ...],
        reasons: tuple[str, ...],
        *,
        budget: RiskBudget | None = None,
        assessment: Assessment | None = None,
        kernel_mask: int = 0,
    ) -> Authorization:
        return Authorization(
            allowed=False,
            codes=codes,
            reasons=tuple(reasons),
            verdict=assessment.verdict.value if assessment else Verdict.BLOCKED.value,
            budget=budget,
            assessment=assessment,
            kernel_mask=kernel_mask,
        )
