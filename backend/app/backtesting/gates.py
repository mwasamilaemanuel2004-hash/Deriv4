"""The acceptance ladder.

``decide`` reads the stored evidence — the mapping ``ProofReport.as_dict`` wrote
into ``BacktestRecord.metrics`` — and returns the highest rung whose requirements
are all met. It never re-runs the engine, so the same record always yields the
same decision.

Two rules give the ladder its meaning:

1. A rung is only reachable when every rung below it is satisfied. Evidence for a
   later rung does not substitute for a missing earlier one.
2. Some failures are terminal. A strategy that loses money in-sample, loses money
   out of sample, or reaches ruin in most Monte Carlo paths is ``REJECTED``; the
   decision does not creep forward because a different check happened to pass.
"""

from dataclasses import dataclass

from app.backtesting.contracts import (
    LADDER,
    GateDecision,
    GateEvidence,
    Requirement,
)
from app.backtesting.reading import block, number, sensitivity_flips, windows


@dataclass(frozen=True)
class GatePolicy:
    min_trades: int = 12
    min_is_profit_factor: float = 1.0
    min_oos_profit_factor: float = 1.05
    min_consistency: float = 0.5
    min_positive_window_fraction: float = 0.6
    max_ruin_probability: float = 0.1
    reject_ruin_probability: float = 0.2
    cost_stress_key: str = "costs_x2"
    min_deflated_sharpe: float = 0.95
    max_overfitting_probability: float = 0.5
    min_demo_trades: int = 20
    min_demo_consistency: float = 0.3

    def __post_init__(self) -> None:
        if self.min_trades < 1:
            raise ValueError("min_trades must be positive")
        if self.reject_ruin_probability <= self.max_ruin_probability:
            raise ValueError("the ruin rejection threshold must exceed the ruin gate")


def decide(evidence: GateEvidence, policy: GatePolicy | None = None) -> GateDecision:
    rules = policy or GatePolicy()
    report = evidence.report
    status = str(report.get("status") or "")
    satisfied: list[str] = []
    reasons: list[str] = list(report.get("reasons") or [])

    if status == "insufficient_data":
        return GateDecision(
            status="INCONCLUSIVE",
            satisfied=(),
            missing=(Requirement("sample", "a dataset with enough bars to split", False),),
            reasons=tuple(reasons) or ("the sample was too small to evaluate",),
            next_action="collect a longer or denser history for this instrument",
        )
    if status not in {"rejected", "tested", "validated"}:
        return GateDecision(
            status="BACKTEST_FAILED",
            satisfied=(),
            missing=(Requirement("engine", "a completed evaluation", False),),
            reasons=tuple(reasons) or (f"unknown report status {status!r}",),
            next_action="re-run the evaluation and inspect the engine error",
        )

    inside = block(report, "in_sample")
    outside = block(report, "out_of_sample")
    is_trades = int(number(inside.get("total_trades")) or 0)
    is_net = number(inside.get("net_profit")) or 0.0
    is_factor = number(inside.get("profit_factor"))
    oos_trades = int(number(outside.get("total_trades")) or 0)
    oos_net = number(outside.get("net_profit")) or 0.0
    oos_factor = number(outside.get("profit_factor"))
    oos_consistency = number(outside.get("consistency"))
    ruin = number(block(report, "monte_carlo").get("ruin_probability"))

    if is_net <= 0.0 and is_trades >= rules.min_trades:
        return _reject(
            satisfied,
            reasons,
            f"in-sample net profit {is_net:.4f} is not positive",
            next_action="change the strategy, not the sample",
        )
    if oos_net <= 0.0 and oos_trades >= rules.min_trades:
        return _reject(
            satisfied,
            reasons,
            f"out-of-sample net profit {oos_net:.4f} is not positive",
            next_action="the edge did not survive the holdout; treat it as absent",
        )
    if ruin is not None and ruin > rules.reject_ruin_probability:
        return _reject(
            satisfied,
            reasons,
            f"Monte Carlo ruin probability {ruin:.3f} exceeds {rules.reject_ruin_probability}",
            next_action="reduce size or stop; this path loses the account too often",
        )
    if status == "rejected":
        return _reject(satisfied, reasons, "the evaluation rejected the strategy", "return to research")

    satisfied.append("RESEARCH_ONLY")

    is_requirements = (
        Requirement(
            "in_sample_trades", f"at least {rules.min_trades} in-sample trades", is_trades >= rules.min_trades
        ),
        Requirement(
            "in_sample_profit_factor",
            f"in-sample profit factor at least {rules.min_is_profit_factor}",
            is_factor is not None and is_factor >= rules.min_is_profit_factor,
        ),
    )
    if not all(item.met for item in is_requirements):
        return _stop(satisfied, reasons, is_requirements, "lengthen the in-sample window or loosen nothing")
    satisfied.append("IN_SAMPLE_PASSED")

    oos_requirements = (
        Requirement(
            "chronological_separation",
            "the holdout starts after the in-sample period ends",
            evidence.oos_independent,
        ),
        Requirement(
            "out_of_sample_trades",
            f"at least {rules.min_trades} out-of-sample trades",
            oos_trades >= rules.min_trades,
        ),
        Requirement(
            "out_of_sample_profit_factor",
            f"out-of-sample profit factor at least {rules.min_oos_profit_factor}",
            oos_factor is not None and oos_factor >= rules.min_oos_profit_factor,
        ),
        Requirement(
            "out_of_sample_consistency",
            f"equity consistency at least {rules.min_consistency}",
            oos_consistency is not None and oos_consistency >= rules.min_consistency,
        ),
    )
    if not all(item.met for item in oos_requirements):
        return _stop(
            satisfied,
            reasons,
            oos_requirements,
            "collect more out-of-sample trades before reading the holdout result",
        )
    satisfied.append("OUT_OF_SAMPLE_PASSED")

    wf_windows = windows(report)
    positive = sum(1 for window in wf_windows if (number(window.get("net_profit")) or 0.0) > 0)
    fraction = positive / len(wf_windows) if wf_windows else 0.0
    wf_requirements = (
        Requirement("walk_forward_windows", "at least two walk-forward windows", len(wf_windows) >= 2),
        Requirement(
            "positive_window_fraction",
            f"at least {rules.min_positive_window_fraction:.0%} of windows positive",
            fraction >= rules.min_positive_window_fraction,
        ),
    )
    if not all(item.met for item in wf_requirements):
        return _stop(
            satisfied,
            reasons,
            wf_requirements,
            "the result is not stable across the holdout's own sub-periods",
        )
    satisfied.append("WALK_FORWARD_PASSED")

    stressed = block(report, "stress")
    stressed_net = number(block(stressed, rules.cost_stress_key).get("net_profit"))
    flips = sensitivity_flips(report)
    deflated = (evidence.multiple_testing or {}).get("deflated_sharpe") or {}
    overfitting = (evidence.multiple_testing or {}).get("overfitting") or {}
    deflated_value = number(deflated.get("deflated_sharpe"))
    overfitting_value = number(overfitting.get("probability"))
    robustness = (
        Requirement(
            "cost_stress",
            f"still profitable when costs are multiplied ({rules.cost_stress_key})",
            stressed_net is not None and stressed_net > 0.0,
        ),
        Requirement(
            "ruin_probability",
            f"Monte Carlo ruin probability at most {rules.max_ruin_probability}",
            ruin is not None and ruin <= rules.max_ruin_probability,
        ),
        Requirement("parameter_stability", "no parameter sign flip in the sensitivity check", not flips),
        Requirement(
            "multiple_testing",
            f"deflated Sharpe at least {rules.min_deflated_sharpe} and PBO at most {rules.max_overfitting_probability}",
            deflated_value is not None
            and deflated_value >= rules.min_deflated_sharpe
            and overfitting_value is not None
            and overfitting_value <= rules.max_overfitting_probability,
        ),
    )
    if not all(item.met for item in robustness):
        return _stop(
            satisfied, reasons, robustness, "robustness is not established; do not promote this version"
        )
    satisfied.append("ROBUSTNESS_PASSED")

    demo = evidence.demo or {}
    demo_trades = int(number(demo.get("trades")) or 0)
    demo_consistency = number(demo.get("consistency_vs_backtest"))
    if demo_trades <= 0:
        return _stop(
            satisfied,
            reasons,
            (Requirement("demo_trades", "demo trading records for this version", False),),
            "run the version in demo before any paper claim",
        )
    satisfied.append("DEMO_RUNNING")

    demo_requirements = (
        Requirement(
            "demo_sample",
            f"at least {rules.min_demo_trades} demo trades",
            demo_trades >= rules.min_demo_trades,
        ),
        Requirement(
            "demo_consistency",
            f"demo performance within {rules.min_demo_consistency:.0%} of the backtest",
            demo_consistency is not None and demo_consistency >= rules.min_demo_consistency,
        ),
    )
    if not all(item.met for item in demo_requirements):
        return _stop(
            satisfied,
            reasons,
            demo_requirements,
            "keep the version in demo; the sample is too small to compare",
        )
    satisfied.append("DEMO_VALIDATED")

    if not evidence.risk_clear:
        return _stop(
            satisfied,
            reasons,
            (Requirement("risk_clearance", "Hard Risk approval for this version and size", False),),
            "obtain a Risk Guardian decision before paper eligibility",
        )
    satisfied.append("PAPER_ELIGIBLE")

    if not evidence.owner_approved:
        return _stop(
            satisfied,
            reasons,
            (Requirement("owner_approval", "recorded owner authorisation", False),),
            "the owner must authorise the next stage; this decision cannot",
        )
    satisfied.append("OWNER_APPROVAL_REQUIRED")
    return GateDecision(
        status=LADDER[-1],
        satisfied=tuple(satisfied),
        missing=(),
        reasons=tuple(reasons),
        next_action="owner sign-off recorded; live execution still requires Hard Risk at order time",
    )


def _reject(satisfied: list[str], reasons: list[str], reason: str, next_action: str) -> GateDecision:
    return GateDecision(
        status="REJECTED",
        satisfied=tuple(satisfied),
        missing=(Requirement("strategy_edge", reason, False),),
        reasons=(*reasons, reason),
        next_action=next_action,
    )


def _stop(
    satisfied: list[str],
    reasons: list[str],
    requirements: tuple[Requirement, ...],
    next_action: str,
) -> GateDecision:
    return GateDecision(
        status=satisfied[-1],
        satisfied=tuple(satisfied),
        missing=tuple(item for item in requirements if not item.met),
        reasons=tuple(reasons),
        next_action=next_action,
    )
