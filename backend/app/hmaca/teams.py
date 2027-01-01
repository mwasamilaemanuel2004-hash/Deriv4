"""The teams this repository actually contains, one per department.

A team appears here only if code exists for it. Departments from the directive
that have no implementation are listed in :data:`ABSENT_DEPARTMENTS` with the
reason, so their absence is data rather than an omission a reader has to notice.
"""

from app.hmaca.contracts import Team

#: Improvement history is written by hand. Most teams have no entry, and saying so
#: is better than leaving the field out and letting a reader assume it is empty.
UNRECORDED: tuple[str, ...] = (
    "No entry: improvement history is maintained by hand and none has been recorded.",
)

TEAMS: tuple[Team, ...] = (
    Team(
        team_id="trading.intelligence",
        department="Trading Intelligence",
        level="L2",
        supervisor="market_supervisor",
        purpose="Turn market data and regime evidence into a strategy intent, then hand it to Hard Risk.",
        modules=(
            "app.orchestration.mother_brain",
            "app.markets.contracts",
            "app.markets.behaviour",
            "app.research.strategies",
        ),
        agents=("market_expert",),
        dependencies=("data.intelligence", "research.quant", "risk.guardian"),
        input_contracts=("market data for one symbol, with its behaviour profile",),
        output_contracts=("a strategy intent with a rationale, or no trade",),
        job_kinds=(),
        test_modules=("tests/test_mother_brain.py", "tests/test_market_behaviour.py"),
        improvement_history=UNRECORDED,
        verification_scope=(
            "Mother Brain cannot emit TRADE while Risk Guardian vetoes, and execution stays "
            "permitted=false whenever the veto is active."
        ),
        known_weaknesses=(
            "Objective-driven routing now selects existing market, quant, risk and backtesting "
            "chains, but it is deterministic and does not yet build a model-planned dynamic DAG.",
            "Intents are produced by deterministic reference strategies only; no learned model "
            "proposes anything.",
        ),
        probe_names=("brain.veto_blocks_trade", "brain.execution_needs_trade"),
    ),
    Team(
        team_id="risk.guardian",
        department="Risk (independent authority)",
        level="L2",
        supervisor=None,
        purpose="Veto any intent that breaches account, portfolio, market, strategy or trade limits.",
        modules=("app.orchestration.risk_guardian", "app.orchestration.risk_metrics"),
        dependencies=(),
        input_contracts=("a strategy intent and the account context it would run in",),
        output_contracts=("APPROVED, REJECTED, BLOCK or EMERGENCY_STOP, with a reason",),
        job_kinds=(),
        test_modules=("tests/test_risk_guardian.py", "tests/test_risk_metrics.py"),
        improvement_history=UNRECORDED,
        verification_scope=(
            "Kill switch produces EMERGENCY_STOP; a drawdown beyond the limit produces BLOCK; "
            "a clean context is approved with a size no larger than the limit."
        ),
        known_weaknesses=("Limits are process defaults; there is no per-account override table.",),
        probe_names=(
            "risk.kill_switch_stops",
            "risk.drawdown_blocks",
            "risk.clean_context_approves",
        ),
    ),
    Team(
        team_id="research.quant",
        department="Quantitative Research",
        level="L2",
        supervisor="quant_supervisor",
        purpose="Validate strategies in and out of sample before anything is proposed.",
        modules=("app/research/backtest.py", "app/research/strategies.py", "app/research/series.py"),
        agents=("quant_expert",),
        dependencies=("data.intelligence",),
        input_contracts=("a price series and a strategy spec",),
        output_contracts=("a proof report: in-sample, out-of-sample, walk-forward, Monte Carlo",),
        job_kinds=("research.lab", "research.quantum_scaling"),
        test_modules=("tests/test_research_backtest.py", "tests/test_research_sweep.py"),
        improvement_history=UNRECORDED,
        verification_scope=(
            "A random-walk series is rejected out of sample, and the annualisation factor is "
            "carried on the proof report."
        ),
        known_weaknesses=(
            "No correction for the number of variants tested: deflated Sharpe and PBO are not implemented.",
            "The validation plan is fixed to one symbol per call; no batch study exists.",
        ),
        probe_names=("research.random_walk_rejected", "research.bars_per_year_recorded"),
    ),
    Team(
        team_id="data.intelligence",
        department="Market Data Intelligence",
        level="L2",
        supervisor=None,
        purpose="Decide which datasets may be used for what, and refuse the ones that may not.",
        modules=(
            "app/data/sources.py",
            "app/data/parquet_source.py",
            "app/data/datasets.py",
            "app/research/datafeed.py",
        ),
        dependencies=(),
        input_contracts=("a source id, its licence and a dataset payload",),
        output_contracts=("an immutable dataset version, or a refusal with a reason",),
        job_kinds=("data.backfill", "data.validate"),
        test_modules=("tests/test_data_sources.py", "tests/test_api_data_sources.py"),
        improvement_history=UNRECORDED,
        verification_scope=(
            "A source licensed for research only is refused for a decision, and an unknown id "
            "is refused with a reason."
        ),
        known_weaknesses=(
            "One licensed FX file has been carried through the protocol; the remaining "
            "registered sources are readable but unmeasured.",
        ),
        probe_names=("data.licence_gate_refuses", "data.unknown_source_refused"),
    ),
    Team(
        team_id="bot.operations",
        department="Bot Engineering and Operations",
        level="L2",
        supervisor=None,
        purpose="Supervise bot configuration, execution policy and reconciliation.",
        modules=(
            "app/super_agent/bots.py",
            "app/execution",
            "app/orchestration/mother_brain.py",
            "app/platforms/selection.py",
            "app/platforms/weltrade.py",
            "app/platforms/crypto.py",
        ),
        agents=("execution_supervisor",),
        dependencies=("risk.guardian", "trading.intelligence"),
        input_contracts=("a bot configuration and an intent that passed Hard Risk",),
        output_contracts=("an execution decision, and a reconciliation record once a fill exists",),
        job_kinds=(),
        test_modules=(
            "tests/test_execution_gateway.py",
            "tests/test_execution_modes.py",
            "tests/test_platforms.py",
        ),
        improvement_history=UNRECORDED,
        verification_scope=(
            "Execution policy refuses live routing while live is disabled and refuses a disabled "
            "gateway; Weltrade is selectable while asserting no symbol or contract value, and "
            "every crypto instrument states its kind, volume semantics and data state."
        ),
        known_weaknesses=(
            "No bot has produced a broker-confirmed demo fill in this environment, so "
            "reconciliation has never run against real confirmations.",
        ),
        probe_names=(
            "execution.live_disabled",
            "execution.gateway_disabled",
            "platforms.weltrade_asserts_nothing",
            "platforms.crypto_semantics_hold",
        ),
    ),
    Team(
        team_id="agent.intelligence",
        department="Agent Intelligence",
        level="L2",
        supervisor=None,
        purpose="Run agent tasks under per-agent policy, budget and audit.",
        modules=("app/orchestration/agent_policy.py", "app/orchestration/agent_runtime.py"),
        agents=(
            "buddy",
            "market_expert",
            "quant_expert",
            "risk_analyst",
            "execution_supervisor",
            "backtesting_supervisor",
            "backtest_analyst",
        ),
        dependencies=("risk.guardian",),
        input_contracts=("a task, an agent id and the tool grant its policy carries",),
        output_contracts=("a policy verdict with a refusal code, and an audited task result",),
        job_kinds=("intelligence.champion", "intelligence.director", "intelligence.drift"),
        test_modules=("tests/test_agent_policy.py", "tests/test_agent_runtime.py"),
        improvement_history=UNRECORDED,
        verification_scope=(
            "The assistant cannot propose, an expert cannot be created without a supervisor, "
            "and a tool outside the grant is refused with a code."
        ),
        known_weaknesses=(
            "Objective-driven routing now selects existing supervisor chains and persists a "
            "shared trace, but it remains deterministic; model-backed planning and dynamic DAG "
            "replanning are not implemented.",
            "There are no L1 executives above the L2 supervisors, so Mother Brain reaches the "
            "supervisors directly.",
            "No LLM is involved: an agent's reasoning is the deterministic code behind its tool.",
        ),
        probe_names=(
            "agents.assistant_cannot_propose",
            "agents.expert_needs_supervisor",
            "agents.tool_not_granted",
            "supervision.refuses_foreign_agent",
            "supervision.authorises_own_chain",
        ),
    ),
    Team(
        team_id="quality.assurance",
        department="Quality Assurance and Verification",
        level="L2",
        supervisor=None,
        purpose="Test the platform and refuse to release on a failing check.",
        modules=("backend/tests", "frontend/src", ".github/workflows/ci.yml"),
        dependencies=(),
        input_contracts=("a commit and the suites that are supposed to test it",),
        output_contracts=("a pass or fail for release, from tests that actually ran",),
        job_kinds=("validation.replay", "validation.risk", "validation.security"),
        test_modules=("tests/test_validation_center.py", "tests/test_migrations.py"),
        improvement_history=UNRECORDED,
        verification_scope=(
            "A backend test suite and a CI workflow with a test job exist and the workflow "
            "is wired to run them."
        ),
        known_weaknesses=(
            "There is no browser-level test of the dashboard; frontend coverage is component level only.",
        ),
        probe_names=("qa.backend_tests_exist", "qa.ci_runs_tests"),
    ),
    Team(
        team_id="cyber.defence",
        department="Cyber Defence",
        level="L2",
        supervisor=None,
        purpose="Keep permissions, secrets and dependencies from becoming an incident.",
        modules=("app/security", "app/api/auth_mfa.py"),
        dependencies=("agent.intelligence",),
        input_contracts=("a request, a role and the permission it claims",),
        output_contracts=("an allow or deny verdict with a refusal code and an audit row",),
        job_kinds=(),
        test_modules=("tests/test_security.py", "tests/test_mfa.py"),
        improvement_history=UNRECORDED,
        verification_scope=(
            "A viewer role lacks research.operate, and a refusal is recorded with a code "
            "rather than silently allowed."
        ),
        known_weaknesses=(
            "There is no scheduled vulnerability scan; bandit, pip-audit and the secret scan run only in CI.",
            "No runtime detection of prompt injection or tool-output tampering, because no LLM is wired in.",
        ),
        probe_names=("security.viewer_cannot_operate", "security.refusal_has_code"),
    ),
    Team(
        team_id="infrastructure.reliability",
        department="Infrastructure and Reliability",
        level="L2",
        supervisor=None,
        purpose="Run background work, scheduling and health checks without losing tasks.",
        modules=("app/workers/runtime.py", "app/workers/handlers.py", "app/research/scheduler.py"),
        dependencies=("data.intelligence",),
        input_contracts=("queued jobs, schedules, worker heartbeats and job leases",),
        output_contracts=("claimed work, retries, recovered leases, and a recovery report",),
        job_kinds=(),
        test_modules=("tests/test_worker_runtime.py", "tests/test_worker_priority.py"),
        improvement_history=UNRECORDED,
        verification_scope=(
            "The worker registry exposes handlers and the research scheduler declares jobs "
            "for every Deriv symbol it serves."
        ),
        known_weaknesses=(
            "There is no automatic restart of a failed handler; recovery is a retry of the "
            "same job by the scheduler.",
        ),
        probe_names=("ops.handlers_registered", "ops.scheduler_has_jobs"),
    ),
    Team(
        team_id="ux.buddy",
        department="User Experience and Buddy",
        level="L2",
        supervisor=None,
        purpose="Answer the owner, route the request to the right capability and state limits.",
        modules=("app/super_agent/buddy.py", "app/super_agent/catalog.py"),
        agents=("buddy",),
        dependencies=("agent.intelligence",),
        input_contracts=("a user request in Kiswahili or English",),
        output_contracts=("a route with its limitations, an answer, or a stated refusal",),
        job_kinds=(),
        test_modules=("tests/test_super_agent_catalog.py", "tests/test_api_super_agent.py"),
        improvement_history=UNRECORDED,
        verification_scope=(
            "A market question and a general question are classified differently, and every "
            "route states its limitations."
        ),
        known_weaknesses=(
            "Buddy is rule-based: it classifies and routes but does not call a language model, "
            "so it cannot answer a question outside the rules it knows.",
            "No Kiswahili-specific intent handling beyond the shared keyword patterns.",
        ),
        probe_names=("buddy.routes_differ", "buddy.states_limits"),
    ),
    Team(
        team_id="monitoring.reporting",
        department="Monitoring, Inspection and Reporting",
        level="L2",
        supervisor=None,
        purpose="Record what happened and report it without inventing activity.",
        modules=("app/security/audit.py", "app/observability/latency.py", "app/api/system.py"),
        dependencies=(),
        input_contracts=("audit rows, latency samples, queue state and probe results",),
        output_contracts=("health, capability and incident reports with their evidence",),
        job_kinds=("ops.health", "ops.provider_check", "ops.report", "alerts.sweep", "news.retention"),
        test_modules=("tests/test_api_system.py", "tests/test_latency.py"),
        improvement_history=(
            "Phase 4: the registry gained the seventeen capability fields, each labelled "
            "measured or declared, so a missing field is visible rather than assumed.",
        ),
        verification_scope=(
            "Audit records are written for an agent decision, and the health route is mounted."
        ),
        known_weaknesses=("There is no scheduled report delivery; reports are produced on request.",),
        probe_names=("monitoring.health_route", "monitoring.audit_written"),
    ),
    Team(
        team_id="backtesting.department",
        department="Backtesting and Strategy Validation",
        level="L2",
        supervisor="backtesting_supervisor",
        purpose=(
            "Decide what a stored backtest is worth: which rung of the acceptance ladder it "
            "reaches, which weaknesses it exposes, and whether a candidate beats the champion."
        ),
        modules=(
            "app.backtesting.gates",
            "app.backtesting.multiple_testing",
            "app.backtesting.regimes",
            "app.backtesting.weaknesses",
            "app.backtesting.improvements",
            "app.backtesting.coverage",
            "app.backtesting.department",
            "app.backtesting.provenance",
            "app.backtesting.benchmark",
            "app.backtesting.portfolio",
            "app.backtesting.demo",
            "app.backtesting.campaign",
        ),
        agents=("backtest_analyst",),
        dependencies=("research.quant", "data.intelligence", "risk.guardian"),
        input_contracts=("a stored backtest record and the demo fills recorded for its strategy",),
        output_contracts=("an acceptance rung, the weaknesses found, and measured evidence",),
        job_kinds=("backtest.campaign",),
        test_modules=("tests/test_backtesting_department.py", "tests/test_backtesting_evidence.py"),
        improvement_history=(
            "Phase 4: the ladder, multiple-testing corrections, regime split, weaknesses and "
            "improvement comparison were added.",
            "Phase 4: provenance, benchmark, demo evidence, portfolio correlation and the "
            "campaign job were added, so the department measures what it used to be told.",
        ),
        verification_scope=(
            "A thin in-sample sample cannot advance on a strong holdout; a fully passed ladder "
            "still reports execution_permitted=false; the same Sharpe is worth less when it was "
            "chosen from more trials; PBO separates noise from a persistent edge; a division "
            "without a decision-grade source is DATA_REQUIRED; a candidate that earns less on "
            "the holdout is rejected; a record is reproducible only against the series it was "
            "made from; buy-and-hold is measured and a strategy below it is called "
            "underperformance; demo evidence is matched from fills; two legs that move together "
            "are called one bet."
        ),
        known_weaknesses=(
            "Thirteen of the eighteen named roles are implemented and five are partial; none is "
            "absent. Portfolio testing measures co-movement and combined drawdown but does not "
            "model shared margin, joint limits or simultaneous exposure.",
            "The campaign job runs only cells backed by an ingested dataset, and it is not on a "
            "schedule: an operator or a job dispatch starts it.",
            "Coverage cannot enumerate instruments for divisions whose providers state coverage "
            "in prose, so those cells appear only once a dataset is ingested and a record stored.",
        ),
        probe_names=(
            "backtesting.gates_cannot_skip",
            "backtesting.gate_is_not_permission",
            "backtesting.deflated_sharpe_penalises_search",
            "backtesting.pbo_separates_noise_from_edge",
            "backtesting.data_required_is_not_tested",
            "backtesting.regime_split_runs",
            "backtesting.regression_rejected",
            "backtesting.provenance_catches_change",
            "backtesting.benchmark_is_a_reference",
            "backtesting.demo_evidence_is_measured",
            "backtesting.portfolio_sees_one_bet",
        ),
    ),
)

#: Departments named in the directive with no implementation in this repository.
ABSENT_DEPARTMENTS: dict[str, str] = {
    "Learning and Evolution": (
        "No learning loop exists. Research validates strategies but nothing collects demo "
        "outcomes, scores them or proposes a change."
    ),
    "Engineering and System Development": (
        "Engineering happens in the repository and CI, not as a runtime team with a supervisor and workers."
    ),
    "LLM Router": (
        "No LLM provider is configured anywhere in the codebase. Buddy is deterministic, so "
        "there is nothing to route between."
    ),
    "Self-improvement": (
        "No component inspects a failure, proposes a code or strategy change, tests it in "
        "isolation and compares it with the current behaviour. Queue recovery is automatic; "
        "improvement is not."
    ),
}
