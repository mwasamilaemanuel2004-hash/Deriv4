"""Is this trade worth taking with this equity? A verdict, with reasons.

The existing micro planner (`app.execution.micro.plan_micro_trade`) answers "what is the
largest order this capital can send at this venue". That is necessary and not sufficient: the
largest sendable order is often too large for the risk budget, and an order whose costs exceed
its expected edge should never be sent at all.

So this module composes the floor check with two more questions:

* can the account afford the risk if the stop is hit? (risk budget from the capital class)
* is the expected edge a multiple of the round-trip cost? (capital class threshold)

It returns TRADE, WAIT, NOT_FEASIBLE or BLOCKED. WAIT is a real answer, not a failure: on a
micro account, waiting is usually the correct decision. Nothing here sends an order, sizes a
live position, or overrides Hard Risk.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum

from app.capital.classes import CapitalError, CapitalPosition, classify
from app.execution.micro import MicroCapitalError, MicroPlan, MicroRules, plan_micro_trade

HUNDRED = Decimal("100")


class Verdict(StrEnum):
    TRADE = "trade"
    WAIT = "wait"
    NOT_FEASIBLE = "not_feasible"
    BLOCKED = "blocked"


class ProposalError(ValueError):
    """The proposal is malformed, not merely unattractive."""


@dataclass(frozen=True)
class Proposal:
    equity: Decimal
    price: Decimal
    stop_pct: Decimal
    expected_edge_bps: Decimal
    rules: MicroRules
    open_positions: int = 0

    def __post_init__(self) -> None:
        if self.price <= 0:
            raise ProposalError("price must be positive")
        if not Decimal("0") < self.stop_pct < Decimal("1"):
            raise ProposalError("stop_pct must be a fraction between 0 and 1")
        if self.expected_edge_bps < 0:
            raise ProposalError("expected_edge_bps cannot be negative")
        if self.open_positions < 0:
            raise ProposalError("open_positions cannot be negative")


@dataclass(frozen=True)
class Assessment:
    verdict: Verdict
    reasons: tuple[str, ...]
    position: CapitalPosition
    plan: MicroPlan
    quantity: Decimal | None
    notional: Decimal | None
    risk_amount: Decimal | None
    risk_budget: Decimal
    round_trip_cost_bps: Decimal
    edge_to_cost: Decimal | None

    @property
    def actionable(self) -> bool:
        return self.verdict is Verdict.TRADE and not self.reasons

    def as_dict(self) -> dict[str, object]:
        return {
            "verdict": self.verdict.value,
            "actionable": self.actionable,
            "reasons": list(self.reasons),
            "class": self.position.band.letter.value,
            "level": self.position.level,
            "risk_budget": str(self.risk_budget),
            "quantity": None if self.quantity is None else str(self.quantity),
            "notional": None if self.notional is None else str(self.notional),
            "risk_amount": None if self.risk_amount is None else str(self.risk_amount),
            "round_trip_cost_bps": str(self.round_trip_cost_bps),
            "edge_to_cost": None if self.edge_to_cost is None else str(round(self.edge_to_cost, 4)),
            "venue_floor": str(self.plan.capital_required),
            "note": "a TRADE verdict still requires Hard Risk and the execution gateway",
        }


def _align_down(value: Decimal, step: Decimal) -> Decimal:
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


def assess(proposal: Proposal, *, risk_budget_override: Decimal | None = None) -> Assessment:
    """Compose the venue floor, the risk budget and the cost threshold into one verdict.

    ``risk_budget_override`` lets dynamic risk lower today's budget. It can never raise it
    above the class budget: a larger budget is a Hard Risk change, not a market condition.
    """
    try:
        position = classify(proposal.equity)
    except CapitalError as error:
        raise ProposalError(str(error)) from error

    risk_budget = position.risk_budget
    if risk_budget_override is not None:
        if not Decimal("0") < risk_budget_override <= position.risk_budget:
            raise ProposalError(
                "a risk budget override must be positive and no greater than the class budget"
            )
        risk_budget = risk_budget_override
    cost_bps = proposal.rules.round_trip_cost_bps
    edge_to_cost = None if cost_bps <= 0 else proposal.expected_edge_bps / cost_bps

    try:
        plan = plan_micro_trade(
            capital=proposal.equity,
            price=proposal.price,
            rules=proposal.rules,
            stop_pct=proposal.stop_pct,
        )
    except MicroCapitalError as error:
        raise ProposalError(str(error)) from error

    def result(
        verdict: Verdict,
        reasons: tuple[str, ...],
        quantity: Decimal | None = None,
        notional: Decimal | None = None,
        risk_amount: Decimal | None = None,
    ) -> Assessment:
        return Assessment(
            verdict=verdict,
            reasons=reasons,
            position=position,
            plan=plan,
            quantity=quantity,
            notional=notional,
            risk_amount=risk_amount,
            risk_budget=risk_budget,
            round_trip_cost_bps=cost_bps,
            edge_to_cost=edge_to_cost,
        )

    if proposal.open_positions >= position.band.max_concurrent_positions:
        return result(
            Verdict.BLOCKED,
            (
                f"POSITION_CAP: {proposal.open_positions} open, class "
                f"{position.band.letter.value} allows {position.band.max_concurrent_positions}",
            ),
        )

    if not plan.executable or plan.quantity is None:
        return result(Verdict.NOT_FEASIBLE, (f"VENUE_FLOOR: {plan.reason}",))

    risk_quantity = _align_down(
        risk_budget / (proposal.price * proposal.stop_pct), proposal.rules.quantity_step
    )
    if risk_quantity < proposal.rules.min_quantity:
        return result(
            Verdict.NOT_FEASIBLE,
            (
                f"RISK_SIZING_BELOW_LOT: risk budget {risk_budget} buys {risk_quantity} units, "
                f"venue minimum is {proposal.rules.min_quantity}",
            ),
        )

    quantity = min(risk_quantity, plan.quantity)
    notional = quantity * proposal.price
    risk_amount = notional * proposal.stop_pct

    if edge_to_cost is None or edge_to_cost < position.band.min_edge_multiple:
        return result(
            Verdict.WAIT,
            (
                f"EDGE_BELOW_COST: edge {proposal.expected_edge_bps} bps is "
                f"{edge_to_cost if edge_to_cost is not None else 'undefined'}x the "
                f"{cost_bps} bps round-trip cost, class needs "
                f"{position.band.min_edge_multiple}x",
            ),
            quantity,
            notional,
            risk_amount,
        )

    return result(Verdict.TRADE, (), quantity, notional, risk_amount)
