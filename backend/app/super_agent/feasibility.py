"""Feasibility arithmetic for financial objectives.

A target is an objective, not a forecast. This module answers one question with
arithmetic: what return would the target require, and does the platform have any
evidence that such a return is available at the stated risk?

Nothing here produces a probability of success unless the caller supplies an edge
estimate, and even then the number is a model estimate under named assumptions,
computed from simulated paths with a fixed seed so it can be reproduced.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

MONTHS_PER_YEAR = 12


class FeasibilityVerdict(StrEnum):
    ALREADY_MET = "already_met"
    MODEST = "modest"
    AGGRESSIVE_UNPROVEN = "aggressive_unproven"
    UNSUPPORTED_BY_EVIDENCE = "unsupported_by_evidence"
    INVALID_INPUT = "invalid_input"


#: Annual returns above this are not supported by any evidence in the platform.
UNSUPPORTED_ANNUAL_RETURN = Decimal("1.0")
#: Above this, the objective is aggressive and needs proof before any work.
AGGRESSIVE_ANNUAL_RETURN = Decimal("0.25")


class FeasibilityError(ValueError):
    pass


@dataclass(frozen=True)
class Edge:
    """A measured edge. Without one, no probability may be reported."""

    win_rate: Decimal
    payoff_ratio: Decimal
    risk_fraction: Decimal
    sample_size: int
    source: str

    def __post_init__(self) -> None:
        if not Decimal("0") < self.win_rate < Decimal("1"):
            raise FeasibilityError("win_rate must be between 0 and 1")
        if self.payoff_ratio <= 0 or self.risk_fraction <= 0:
            raise FeasibilityError("payoff_ratio and risk_fraction must be positive")
        if self.sample_size <= 0:
            raise FeasibilityError("an edge without a sample size is not an edge")


@dataclass(frozen=True)
class Assumptions:
    monthly_cost_bps: Decimal = Decimal("0")
    drawdown_tolerance_pct: Decimal | None = None
    monthly_loss_scenario_pct: Decimal = Decimal("10")


@dataclass(frozen=True)
class FeasibilityReport:
    capital: Decimal
    target: Decimal
    months: int
    required_growth_pct: Decimal
    required_monthly_return_pct: Decimal
    required_annual_return_pct: Decimal
    required_gross_monthly_return_pct: Decimal
    verdict: FeasibilityVerdict
    reasons: tuple[str, ...]
    drawdown_months_to_breach: int | None
    risk_of_ruin: Decimal | None
    ruin_method: str | None
    assumptions: dict[str, str] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "capital": str(self.capital),
            "target": str(self.target),
            "months": self.months,
            "required_growth_pct": str(self.required_growth_pct),
            "required_monthly_return_pct": str(self.required_monthly_return_pct),
            "required_annual_return_pct": str(self.required_annual_return_pct),
            "required_gross_monthly_return_pct": str(self.required_gross_monthly_return_pct),
            "verdict": self.verdict.value,
            "reasons": list(self.reasons),
            "drawdown_months_to_breach": self.drawdown_months_to_breach,
            "risk_of_ruin": None if self.risk_of_ruin is None else str(self.risk_of_ruin),
            "ruin_method": self.ruin_method,
            "assumptions": dict(self.assumptions),
        }


def _pct(value: Decimal) -> Decimal:
    return (value * 100).quantize(Decimal("0.0001"))


def assess(
    *,
    capital: Decimal,
    target: Decimal,
    months: int,
    assumptions: Assumptions | None = None,
    edge: Edge | None = None,
) -> FeasibilityReport:
    plan = assumptions or Assumptions()
    reasons: list[str] = []

    if capital <= 0 or target <= 0 or months <= 0:
        return FeasibilityReport(
            capital=capital,
            target=target,
            months=months,
            required_growth_pct=Decimal("0"),
            required_monthly_return_pct=Decimal("0"),
            required_annual_return_pct=Decimal("0"),
            required_gross_monthly_return_pct=Decimal("0"),
            verdict=FeasibilityVerdict.INVALID_INPUT,
            reasons=("Capital, target and horizon must all be positive.",),
            drawdown_months_to_breach=None,
            risk_of_ruin=None,
            ruin_method=None,
        )

    growth = target / capital
    monthly = growth ** (Decimal(1) / Decimal(months)) - Decimal(1) if growth != 1 else Decimal("0")
    annual = (Decimal(1) + monthly) ** MONTHS_PER_YEAR - Decimal(1)
    cost = plan.monthly_cost_bps / Decimal("10000")
    gross_monthly = (Decimal(1) + monthly) * (Decimal(1) + cost) - Decimal(1)

    if growth <= 1:
        verdict = FeasibilityVerdict.ALREADY_MET
        reasons.append("The target is at or below the starting capital.")
    elif annual <= AGGRESSIVE_ANNUAL_RETURN:
        verdict = FeasibilityVerdict.MODEST
        reasons.append(
            f"A required annual return of {_pct(annual)}% is within the range the platform treats as "
            "worth testing, which is not evidence that it is achievable."
        )
    elif annual <= UNSUPPORTED_ANNUAL_RETURN:
        verdict = FeasibilityVerdict.AGGRESSIVE_UNPROVEN
        reasons.append(
            f"A required annual return of {_pct(annual)}% is aggressive. No strategy in this platform "
            "has produced validated evidence at that level, so the objective must be proven before "
            "capital is exposed."
        )
    else:
        verdict = FeasibilityVerdict.UNSUPPORTED_BY_EVIDENCE
        reasons.append(
            f"A required annual return of {_pct(annual)}% is not supported by any evidence recorded in "
            "this platform. Compounding at that rate would require a sustained edge that has not been "
            "demonstrated."
        )

    if plan.monthly_cost_bps > 0:
        reasons.append(
            f"Monthly costs of {plan.monthly_cost_bps} bps raise the gross monthly return required to "
            f"{_pct(gross_monthly)}%."
        )

    drawdown_months = None
    if plan.drawdown_tolerance_pct is not None and plan.monthly_loss_scenario_pct > 0:
        tolerance = plan.drawdown_tolerance_pct / 100
        loss = plan.monthly_loss_scenario_pct / 100
        if tolerance <= 0:
            drawdown_months = 0
        elif loss >= 1:
            drawdown_months = 1
        else:
            remaining = Decimal(1) - tolerance
            months_at_loss = 0
            equity = Decimal(1)
            while equity > remaining and months_at_loss < 120:
                equity *= Decimal(1) - loss
                months_at_loss += 1
            drawdown_months = months_at_loss
        reasons.append(
            f"At a {plan.monthly_loss_scenario_pct}% monthly loss, a "
            f"{plan.drawdown_tolerance_pct}% drawdown tolerance is breached in {drawdown_months} month(s)."
        )

    ruin, method = (None, None)
    if edge is not None:
        ruin = risk_of_ruin(
            win_rate=edge.win_rate,
            payoff_ratio=edge.payoff_ratio,
            risk_fraction=edge.risk_fraction,
        )
        method = (
            f"simulated {RUIN_PATHS} paths of {RUIN_TRADES} trades at win rate {edge.win_rate}, payoff "
            f"{edge.payoff_ratio}, risk {edge.risk_fraction} per trade; edge source: {edge.source}"
        )
        reasons.append(
            f"Estimated risk of ruin {_pct(ruin)}% under the stated edge; this is a model estimate, "
            "not a prediction."
        )
    else:
        reasons.append("No measured edge was supplied, so no probability of success is reported.")

    return FeasibilityReport(
        capital=capital,
        target=target,
        months=months,
        required_growth_pct=_pct(growth - 1),
        required_monthly_return_pct=_pct(monthly),
        required_annual_return_pct=_pct(annual),
        required_gross_monthly_return_pct=_pct(gross_monthly),
        verdict=verdict,
        reasons=tuple(reasons),
        drawdown_months_to_breach=drawdown_months,
        risk_of_ruin=ruin,
        ruin_method=method,
        assumptions={
            "compounding": "monthly",
            "monthly_cost_bps": str(plan.monthly_cost_bps),
            "drawdown_tolerance_pct": str(plan.drawdown_tolerance_pct),
            "monthly_loss_scenario_pct": str(plan.monthly_loss_scenario_pct),
        },
    )


RUIN_PATHS = 2000
RUIN_TRADES = 100
RUIN_SEED = 7


def risk_of_ruin(
    *,
    win_rate: Decimal,
    payoff_ratio: Decimal,
    risk_fraction: Decimal,
    ruin_drawdown: Decimal = Decimal("0.5"),
    paths: int = RUIN_PATHS,
    trades: int = RUIN_TRADES,
    seed: int = RUIN_SEED,
) -> Decimal:
    """Fraction of simulated paths that lose ``ruin_drawdown`` of equity.

    Fixed-fraction betting, independent trades, constant win rate and payoff.
    The seed is fixed so the same inputs give the same number.
    """

    if not Decimal("0") < ruin_drawdown < 1:
        raise FeasibilityError("ruin_drawdown must be between 0 and 1")
    if paths <= 0 or trades <= 0:
        raise FeasibilityError("paths and trades must be positive")

    rng = random.Random(seed)
    p = float(win_rate)
    b = float(payoff_ratio)
    f = float(risk_fraction)
    floor = 1.0 - float(ruin_drawdown)
    ruined = 0
    for _ in range(paths):
        equity = 1.0
        for _ in range(trades):
            if rng.random() < p:
                equity *= 1.0 + b * f
            else:
                equity *= 1.0 - f
            if equity <= floor:
                ruined += 1
                break
    return (Decimal(ruined) / Decimal(paths)).quantize(Decimal("0.0001"))
