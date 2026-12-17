"""The department's roster.

Eighteen roles are named in the operating model. They are *logical* roles: the
code that does the work is the existing research engine, plus the modules in this
package. Declaring eighteen agents would have been theatre — eighteen rows in a
policy table that no runtime could distinguish. So each role names the code that
answers its question, and says plainly how far that answer goes.

``capability`` is about the code today:

- ``IMPLEMENTED`` — the question is answered by code that runs, with limits stated.
- ``PARTIAL`` — the question is answered for part of the space, or with an
  assumption the operator must supply.
- ``ABSENT`` — nothing answers it. No agent is implied to exist.
"""

from dataclasses import dataclass

from app.backtesting.contracts import RoleSpec

SUPERVISOR = RoleSpec(
    role_id="backtesting_supervisor",
    title="Backtesting Department Supervisor (L2)",
    capability="IMPLEMENTED",
    implementation="app/orchestration/agent_policy.py::POLICIES['backtesting_supervisor']",
    question="Which version is tested, against which evidence, and what may it claim?",
    limitations=(
        "It delegates fixed plans to one analyst and reads stored evidence. It does "
        "not schedule work by itself and it cannot approve a version."
    ),
)

ROLES: tuple[RoleSpec, ...] = (
    RoleSpec(
        role_id="historical_data_validation",
        title="Historical Data Validation Agent",
        capability="IMPLEMENTED",
        implementation="app/data/parquet_source.py",
        question="Is this file a usable price history?",
        limitations=(
            "Checks declaration, timezone, volume kind, calendar gaps and bar count. "
            "It cannot detect a provider that silently resampled its own bars."
        ),
    ),
    RoleSpec(
        role_id="backtest_engine_testing",
        title="Backtest Engine Testing Agent",
        capability="IMPLEMENTED",
        implementation="app/research/backtest.py (tests/test_research_backtest.py)",
        question="Does the engine cost, fill and account correctly?",
        limitations="Fills are at the bar close with a bps cost model; intrabar paths are not simulated.",
    ),
    RoleSpec(
        role_id="strategy_testing",
        title="Strategy Testing Agent",
        capability="IMPLEMENTED",
        implementation="app/research/backtest.py::evaluate",
        question="Does this strategy work on this series?",
        limitations="Runs one strategy on one series at a time; no cross-sectional testing.",
    ),
    RoleSpec(
        role_id="bot_testing",
        title="Bot Testing Agent",
        capability="PARTIAL",
        implementation="app/models.py::Bot, app/orchestration/agent_runtime.py",
        question="Does this bot behave under historical conditions?",
        limitations=(
            "Bots are registry rows pointing at a strategy version. There is no "
            "per-bot replay of signals, restarts or duplicate-signal handling."
        ),
    ),
    RoleSpec(
        role_id="multi_timeframe_testing",
        title="Multi-Timeframe Testing Agent",
        capability="PARTIAL",
        implementation="app/research/backtest.py (bars_per_year)",
        question="Does the result hold on another timeframe?",
        limitations=(
            "The timeframe is a label on the record and an annualisation factor. The "
            "engine does not resample, so every timeframe needs its own dataset."
        ),
    ),
    RoleSpec(
        role_id="walk_forward_validation",
        title="Walk-Forward Validation Agent",
        capability="IMPLEMENTED",
        implementation="app/research/backtest.py::_walk_forward",
        question="Does the holdout work in each of its own sub-periods?",
        limitations="Windows are contiguous slices of the holdout; parameters are not re-fitted per window.",
    ),
    RoleSpec(
        role_id="out_of_sample_validation",
        title="Out-of-Sample Validation Agent",
        capability="IMPLEMENTED",
        implementation="app/research/backtest.py::evaluate",
        question="Does the result survive data the rule was not chosen on?",
        limitations=(
            "The split is chronological within one series. A search that touched the "
            "holdout has consumed it, and no code can undo that."
        ),
    ),
    RoleSpec(
        role_id="monte_carlo_testing",
        title="Monte Carlo Testing Agent",
        capability="IMPLEMENTED",
        implementation="app/research/metrics.py::risk_of_ruin, app/research/backtest.py::_monte_carlo",
        question="How much of the result is the order the trades happened to arrive in?",
        limitations="Resamples observed trades. It cannot invent paths the sample never contained.",
    ),
    RoleSpec(
        role_id="transaction_cost_testing",
        title="Transaction Cost and Slippage Testing Agent",
        capability="IMPLEMENTED",
        implementation="app/research/backtest.py::CostModel",
        question="Does the edge survive the cost of trading it?",
        limitations=(
            "Costs are bps assumptions with a 2x stress. Funding, swap and borrow are "
            "not modelled, and no venue spread is measured."
        ),
    ),
    RoleSpec(
        role_id="market_regime_testing",
        title="Market Regime Testing Agent",
        capability="IMPLEMENTED",
        implementation="app/backtesting/regimes.py",
        question="In which market conditions does this work?",
        limitations=(
            "Labels windows as trend_up, trend_down or range from a linear fit. "
            "Volatility is reported, not labelled, and windows are independent tests."
        ),
    ),
    RoleSpec(
        role_id="parameter_sensitivity",
        title="Parameter Sensitivity Agent",
        capability="IMPLEMENTED",
        implementation="app/research/backtest.py::_sensitivity",
        question="Is the result a plateau or a spike?",
        limitations="Probes ±25% of each parameter. A spike between probes is invisible.",
    ),
    RoleSpec(
        role_id="portfolio_and_correlation",
        title="Portfolio and Correlation Testing Agent",
        capability="PARTIAL",
        implementation="app/backtesting/portfolio.py (POST /api/backtesting/portfolio)",
        question="Does this strategy add to the book, or duplicate it?",
        limitations=(
            "Measures bar-return correlation across independent runs and combines them "
            "equal-weighted, so co-movement and combined drawdown are answerable. Shared "
            "margin, joint position limits and simultaneous exposure are not modelled, "
            "and no record holds a multi-instrument result."
        ),
    ),
    RoleSpec(
        role_id="statistical_robustness",
        title="Statistical Robustness Agent",
        capability="IMPLEMENTED",
        implementation="app/backtesting/multiple_testing.py",
        question="Is this Sharpe unusual for the best of N trials?",
        limitations=(
            "Deflated Sharpe and PBO need the trial count and the trial Sharpes. "
            "A caller that hides its trials gets no correction."
        ),
    ),
    RoleSpec(
        role_id="benchmark_comparison",
        title="Benchmark Comparison Agent",
        capability="IMPLEMENTED",
        implementation="app/backtesting/benchmark.py (stored as the record's benchmark block)",
        question="Does this beat doing nothing, or holding the market?",
        limitations=(
            "The benchmark is buy-and-hold over the same bars with one round trip of "
            "costs. Dividends, funding and financing are ignored, and there is no index "
            "or sector benchmark."
        ),
    ),
    RoleSpec(
        role_id="reproducibility",
        title="Backtest Reproducibility Agent",
        capability="IMPLEMENTED",
        implementation="app/backtesting/provenance.py (GET /api/backtesting/records/{id}/reproduce)",
        question="Can this result be reproduced exactly?",
        limitations=(
            "Records written since migration 0019 carry the engine version, a series "
            "fingerprint and the seed, and are re-checked on demand. Older records carry "
            "none and report UNAVAILABLE; nothing is back-filled."
        ),
    ),
    RoleSpec(
        role_id="weakness_detection",
        title="Strategy Weakness Detection Agent",
        capability="IMPLEMENTED",
        implementation="app/backtesting/weaknesses.py",
        question="What is wrong with this result?",
        limitations="Threshold rules over stored measurements. It reports what it measured, not causes it did not observe.",
    ),
    RoleSpec(
        role_id="improvement_research",
        title="Strategy Improvement Research Agent",
        capability="PARTIAL",
        implementation="app/backtesting/improvements.py",
        question="Is the candidate genuinely better than the champion?",
        limitations=(
            "Compares a candidate report with a champion and rejects regressions. It "
            "does not generate candidates; that needs a researcher or a model."
        ),
    ),
    RoleSpec(
        role_id="report_and_evidence",
        title="Backtest Report and Evidence Agent",
        capability="PARTIAL",
        implementation="app/api/research.py (records), app/api/backtesting.py (gates, coverage)",
        question="What is the evidence, and where is it recorded?",
        limitations=(
            "Every report is stored whole with its parameters and status. There is no "
            "CSV export and no dashboard view yet; JSON over the API is the only output."
        ),
    ),
)


@dataclass(frozen=True)
class Roster:
    supervisor: RoleSpec
    roles: tuple[RoleSpec, ...]

    @property
    def counts(self) -> dict[str, int]:
        counts = {"IMPLEMENTED": 0, "PARTIAL": 0, "ABSENT": 0}
        for item in self.roles:
            counts[item.capability] += 1
        return counts

    def as_dict(self) -> dict[str, object]:
        return {
            "supervisor": self.supervisor.as_dict(),
            "roles": [item.as_dict() for item in self.roles],
            "counts": self.counts,
            "note": (
                "Roles are logical. capability describes the code that answers each "
                "question today, and ABSENT means no code answers it."
            ),
        }


def roster() -> Roster:
    return Roster(supervisor=SUPERVISOR, roles=ROLES)


def role(role_id: str) -> RoleSpec | None:
    return next((item for item in ROLES if item.role_id == role_id), None)
