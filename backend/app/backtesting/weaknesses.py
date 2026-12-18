"""Weakness detection.

Every finding is a measurement that crossed a threshold, and the measurement is
reported with it. A finding without a number is an opinion, and this module does
not produce opinions.

Thresholds live in ``WeaknessPolicy`` so a stricter reviewer can raise them
without editing the rules.
"""

from dataclasses import dataclass
from typing import Any

from app.backtesting.contracts import Weakness
from app.backtesting.reading import block, number, sensitivity_flips, windows


@dataclass(frozen=True)
class WeaknessPolicy:
    max_drawdown_pct: float = 25.0
    min_profit_factor: float = 1.2
    min_win_rate: float = 0.35
    min_oos_trades: int = 30
    min_oos_retention: float = 0.25
    max_ruin_probability: float = 0.05
    min_deflated_sharpe: float = 0.95
    max_overfitting_probability: float = 0.5
    min_positive_window_fraction: float = 0.6
    min_demo_consistency: float = 0.3
    max_regime_windows: int = 2
    benchmark_tolerance_pct: float = 1.0


def detect(
    *,
    report: dict[str, Any],
    regimes: dict[str, Any] | None = None,
    multiple_testing: dict[str, Any] | None = None,
    demo: dict[str, Any] | None = None,
    policy: WeaknessPolicy | None = None,
) -> tuple[Weakness, ...]:
    rules = policy or WeaknessPolicy()
    inside = block(report, "in_sample")
    outside = block(report, "out_of_sample")
    findings: list[Weakness] = []

    drawdown = number(outside.get("max_drawdown_pct"))
    if drawdown is not None and drawdown > rules.max_drawdown_pct:
        findings.append(
            Weakness(
                code="excessive_drawdown",
                title="Out-of-sample drawdown is larger than the mandate allows",
                severity="HIGH" if drawdown > rules.max_drawdown_pct * 2 else "MEDIUM",
                evidence={"max_drawdown_pct": drawdown, "limit": rules.max_drawdown_pct},
                recommendation="reduce size per trade or add a drawdown-triggered exit before promoting this version",
            )
        )

    factor = number(outside.get("profit_factor"))
    if factor is not None and factor < rules.min_profit_factor:
        findings.append(
            Weakness(
                code="weak_profit_factor",
                title="Gross profit barely exceeds gross loss",
                severity="HIGH" if factor <= 1.0 else "MEDIUM",
                evidence={"profit_factor": factor, "threshold": rules.min_profit_factor},
                recommendation="the edge is thin; a small rise in cost removes it, so test at higher costs first",
            )
        )

    expectancy = number(outside.get("expectancy"))
    if expectancy is not None and expectancy <= 0.0:
        findings.append(
            Weakness(
                code="negative_expectancy",
                title="Average trade does not pay for itself",
                severity="HIGH",
                evidence={"expectancy": expectancy},
                recommendation="the entry or exit is not adding value; change the rule, not the size",
            )
        )

    win_rate = number(outside.get("win_rate"))
    if win_rate is not None and win_rate < rules.min_win_rate and factor is not None and factor < 1.3:
        findings.append(
            Weakness(
                code="loss_dependent_profile",
                title="Most trades lose and the profit factor does not compensate",
                severity="MEDIUM",
                evidence={"win_rate": win_rate, "profit_factor": factor},
                recommendation="check whether a few large winners carry the result; that is fragile across regimes",
            )
        )

    trades = int(number(outside.get("total_trades")) or 0)
    if trades < rules.min_oos_trades:
        findings.append(
            Weakness(
                code="thin_out_of_sample_sample",
                title="Too few holdout trades to separate edge from luck",
                severity="INFO",
                evidence={"out_of_sample_trades": trades, "threshold": rules.min_oos_trades},
                recommendation="extend the holdout or lower the timeframe; do not add trades by loosening filters",
            )
        )

    oos_net = number(outside.get("net_profit")) or 0.0
    is_net = number(inside.get("net_profit")) or 0.0
    if is_net > 0.0 and oos_net < is_net * rules.min_oos_retention:
        findings.append(
            Weakness(
                code="out_of_sample_decay",
                title="Most of the in-sample profit did not survive the holdout",
                severity="MEDIUM",
                evidence={
                    "in_sample_net_profit": is_net,
                    "out_of_sample_net_profit": oos_net,
                    "retention": round(oos_net / is_net, 6) if is_net else None,
                    "threshold": rules.min_oos_retention,
                },
                recommendation="assume the in-sample figure was fitted; the holdout number is the honest one",
            )
        )

    flips = sensitivity_flips(report)
    if flips:
        findings.append(
            Weakness(
                code="unstable_parameters",
                title="Neighbouring parameter values change the sign of the result",
                severity="HIGH",
                evidence={"parameters": flips},
                recommendation="the rule is tuned to this sample; widen the parameter grid and prefer a plateau over a peak",
            )
        )

    stressed = block(block(report, "stress"), "costs_x2")
    stressed_net = number(stressed.get("net_profit"))
    if stressed_net is not None and stressed_net <= 0.0:
        findings.append(
            Weakness(
                code="cost_sensitivity",
                title="Profit disappears when costs double",
                severity="HIGH",
                evidence={"net_profit_at_2x_costs": stressed_net},
                recommendation="measure the real spread and commission for this venue before trusting any costed result",
            )
        )

    ruin = number(block(report, "monte_carlo").get("ruin_probability"))
    if ruin is not None and ruin > rules.max_ruin_probability:
        findings.append(
            Weakness(
                code="ruin_risk",
                title="Too many resampled trade orders lose half the account",
                severity="HIGH",
                evidence={"ruin_probability": ruin, "threshold": rules.max_ruin_probability},
                recommendation="size down until the resampled ruin probability is inside the mandate",
            )
        )

    wf_windows = windows(report)
    if wf_windows:
        positive = sum(1 for window in wf_windows if (number(window.get("net_profit")) or 0.0) > 0)
        fraction = positive / len(wf_windows)
        if fraction < rules.min_positive_window_fraction:
            findings.append(
                Weakness(
                    code="unstable_across_subperiods",
                    title="The result depends on a minority of walk-forward windows",
                    severity="MEDIUM",
                    evidence={"positive_window_fraction": round(fraction, 6), "windows": len(wf_windows)},
                    recommendation="find the regime the losing windows share; that is the condition to filter on",
                )
            )

    if multiple_testing:
        deflated = multiple_testing.get("deflated_sharpe") or {}
        value = number(deflated.get("deflated_sharpe"))
        if value is not None and value < rules.min_deflated_sharpe:
            findings.append(
                Weakness(
                    code="not_distinguishable_from_search",
                    title="The Sharpe ratio is not unusual for the best of this many trials",
                    severity="HIGH",
                    evidence={
                        "deflated_sharpe": value,
                        "trials": deflated.get("trials"),
                        "observed_sharpe": deflated.get("observed_sharpe"),
                        "expected_max_sharpe": deflated.get("expected_max_sharpe"),
                    },
                    recommendation="report the trial count with the result; a lower Sharpe from fewer trials is worth more",
                )
            )
        overfitting = multiple_testing.get("overfitting") or {}
        probability = number(overfitting.get("probability"))
        if probability is not None and probability > rules.max_overfitting_probability:
            findings.append(
                Weakness(
                    code="selection_overfit",
                    title="The in-sample winner is usually below median out of sample",
                    severity="HIGH",
                    evidence={"overfitting_probability": probability, "splits": overfitting.get("splits")},
                    recommendation="select on a rule fixed before the search, or hold out a period the search never saw",
                )
            )

    measured = report.get("benchmark")
    if isinstance(measured, dict):
        verdict = measured.get("verdict")
        excess = number(measured.get("excess_return_pct"))
        if verdict == "UNDERPERFORMED" and excess is not None:
            findings.append(
                Weakness(
                    code="underperforms_benchmark",
                    title="Buying and holding would have beaten this strategy",
                    severity="HIGH",
                    evidence={
                        "strategy_return_pct": measured.get("strategy_return_pct"),
                        "benchmark_return_pct": measured.get("benchmark_return_pct"),
                        "excess_return_pct": excess,
                        "tolerance_pct": rules.benchmark_tolerance_pct,
                    },
                    recommendation="compare the equity curves bar by bar; if the edge is only in a sub-period, say which",
                )
            )
    else:
        findings.append(
            Weakness(
                code="benchmark_unavailable",
                title="No benchmark was measured for this record",
                severity="INFO",
                evidence={"expected_block": "benchmark"},
                recommendation="run the campaign, which stores buy-and-hold beside every result",
            )
        )

    if regimes:
        summaries = [item for item in regimes.get("summaries", []) if isinstance(item, dict)]
        losing = [
            item
            for item in summaries
            if (number(item.get("net_profit")) or 0.0) <= 0.0 and int(number(item.get("trades")) or 0) >= 2
        ]
        if losing:
            findings.append(
                Weakness(
                    code="regime_dependence",
                    title="At least one labelled regime loses money on its own",
                    severity="MEDIUM",
                    evidence={
                        "losing_regimes": [
                            {
                                "regime": item.get("regime"),
                                "net_profit": item.get("net_profit"),
                                "trades": item.get("trades"),
                            }
                            for item in losing
                        ]
                    },
                    recommendation="state the regime the strategy needs; do not run it outside that regime",
                )
            )
        if len(summaries) <= rules.max_regime_windows:
            findings.append(
                Weakness(
                    code="thin_regime_coverage",
                    title="Only one or two regimes were observed",
                    severity="INFO",
                    evidence={"regimes": [item.get("regime") for item in summaries]},
                    recommendation="the result describes one market condition, not a strategy that adapts",
                )
            )

    if demo is None:
        findings.append(
            Weakness(
                code="no_demo_evidence",
                title="Nothing has been observed outside the backtest",
                severity="INFO",
                evidence={},
                recommendation="run the version in demo; execution and fills are not simulated here",
            )
        )
    else:
        consistency = number(demo.get("consistency_vs_backtest"))
        if consistency is not None and consistency < rules.min_demo_consistency:
            findings.append(
                Weakness(
                    code="backtest_demo_divergence",
                    title="Demo performance is far below the backtest",
                    severity="MEDIUM",
                    evidence={
                        "consistency_vs_backtest": consistency,
                        "threshold": rules.min_demo_consistency,
                    },
                    recommendation="the cost, spread or fill assumption is wrong; fix the model before trusting the backtest",
                )
            )

    return tuple(findings)
