"""Growth objectives, checked rather than promised.

Given a starting balance, a target and a deadline, this computes the compound
rate the target demands and states whether that rate is inside a plausible
range. It never forecasts a return and never claims a probability that the data
cannot support: the answer is "required rate", "feasible", "aggressive" or
"not achievable without ruin risk", with the arithmetic shown.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, DivisionByZero, InvalidOperation
from enum import StrEnum

#: Annualised rates above this are treated as outside anything a retail account
#: can sustain; the number is a warning threshold, not a market fact.
EXTREME_ANNUAL_RATE = Decimal("3")


class Verdict(StrEnum):
    FEASIBLE = "feasible"
    AGGRESSIVE = "aggressive"
    NOT_FEASIBLE = "not_feasible"
    INVALID = "invalid"


@dataclass(frozen=True)
class GrowthPlan:
    start: Decimal
    target: Decimal
    days: int
    required_total_return: Decimal
    required_daily_rate: Decimal
    required_annual_rate: Decimal
    verdict: Verdict
    reasons: tuple[str, ...]
    note: str

    def as_dict(self) -> dict[str, object]:
        return {
            "start": str(self.start),
            "target": str(self.target),
            "days": self.days,
            "required_total_return": f"{self.required_total_return:.4f}",
            "required_daily_rate": f"{self.required_daily_rate:.6f}",
            "required_annual_rate": f"{self.required_annual_rate:.4f}",
            "verdict": self.verdict.value,
            "reasons": list(self.reasons),
            "note": self.note,
        }


def plan(*, start: Decimal, target: Decimal, days: int) -> GrowthPlan:
    reasons: list[str] = []
    if start <= 0 or target <= 0:
        return _invalid(start, target, days, "start and target must both be positive")
    if days <= 0:
        return _invalid(start, target, days, "the deadline must be at least one day")
    if target < start:
        return _invalid(
            start, target, days, "the target is below the starting balance; this is not a growth plan"
        )
    if target == start:
        return GrowthPlan(
            start=start,
            target=target,
            days=days,
            required_total_return=Decimal(0),
            required_daily_rate=Decimal(0),
            required_annual_rate=Decimal(0),
            verdict=Verdict.FEASIBLE,
            reasons=("the target equals the starting balance",),
            note="No return is required. Doing nothing meets this objective.",
        )

    try:
        total = target / start - 1
        daily = (target / start) ** (Decimal(1) / Decimal(days)) - 1
        annual = (Decimal(1) + daily) ** Decimal(365) - 1
    except (DivisionByZero, InvalidOperation, OverflowError):  # pragma: no cover - defensive
        return _invalid(
            start, target, days, "the numbers are outside the range this calculation can represent"
        )

    if annual > EXTREME_ANNUAL_RATE:
        verdict = Verdict.NOT_FEASIBLE
        reasons.append(
            f"the target needs {annual:.1%} a year, above the {EXTREME_ANNUAL_RATE:.0%} threshold "
            "this planner treats as unreachable without ruin risk"
        )
    elif annual > Decimal("1"):
        verdict = Verdict.AGGRESSIVE
        reasons.append(f"the target needs {annual:.1%} a year, which only a high-risk profile could pursue")
    else:
        verdict = Verdict.FEASIBLE
        reasons.append(f"the target needs {annual:.1%} a year, inside a plausible range")

    if total > 1:
        reasons.append(f"the balance must grow by {total:.0%} in {days} days")
    reasons.append(
        "the plan says nothing about the path: a 1% risk budget with a losing streak can still reach this "
        "target late or not at all"
    )
    return GrowthPlan(
        start=start,
        target=target,
        days=days,
        required_total_return=total,
        required_daily_rate=daily,
        required_annual_rate=annual,
        verdict=verdict,
        reasons=tuple(reasons),
        note=(
            "This is arithmetic on the objective, not a forecast. No strategy, model or agent in this "
            "platform is allowed to promise the rate shown."
        ),
    )


def _invalid(start: Decimal, target: Decimal, days: int, reason: str) -> GrowthPlan:
    return GrowthPlan(
        start=start,
        target=target,
        days=days,
        required_total_return=Decimal(0),
        required_daily_rate=Decimal(0),
        required_annual_rate=Decimal(0),
        verdict=Verdict.INVALID,
        reasons=(reason,),
        note="The objective cannot be evaluated as entered.",
    )
