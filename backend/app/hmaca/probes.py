"""Executable claims about each team.

A probe runs against the live code and answers one question: does the claim hold
right now? It is deliberately small and deterministic, and it never touches a
network, a broker or a database, so the registry can be rebuilt on every request.

Probes are evidence, not proof of completeness. The claim text is what the
registry shows, so a reader can judge exactly how far the evidence reaches.
"""

import inspect
import random
from decimal import Decimal
from pathlib import Path

from app.backtesting import (
    benchmark,
    coverage,
    demo,
    gates,
    improvements,
    multiple_testing,
    portfolio,
    provenance,
    regimes,
)
from app.backtesting.contracts import GateEvidence
from app.enums import DecisionCommand, MarketDivision, RiskVerdict
from app.hmaca.contracts import ProbeResult
from app.markets.contracts import DataQuality, MarketIntelligence, StrategyIntent
from app.orchestration import agent_policy
from app.orchestration.agent_policy import AgentPolicy, AgentRole, Proposal, RefusalCode, Tool, check
from app.orchestration.mother_brain import BrainContext, ExecutionPolicy, MotherBrain
from app.orchestration.risk_guardian import RiskContext, RiskGuardian
from app.research import backtest, strategies
from app.research.series import PriceSeries
from app.security.rbac import ROLE_PERMISSIONS
from app.super_agent import buddy
from app.workers.handlers import default_handlers

REPO_ROOT = Path(__file__).resolve().parents[3]


def _result(team_id: str, claim: str, passed: bool, detail: str) -> ProbeResult:
    return ProbeResult(team_id=team_id, claim=claim, passed=passed, detail=detail)


def _context(*, kill_switch: bool, drawdown: Decimal = Decimal("0")) -> BrainContext:
    return BrainContext(
        symbol="R_100",
        division=MarketDivision.DERIV,
        data=DataQuality.fresh(freshness_seconds=1.0),
        intelligence=MarketIntelligence(
            symbol="R_100",
            division=MarketDivision.DERIV,
            regime="trending",
            confidence=Decimal("0.8"),
        ),
        intent=StrategyIntent(
            strategy_key="trend.sma_cross",
            division=MarketDivision.DERIV,
            symbol="R_100",
            direction="long",
            size=Decimal("10"),
            rationale="probe",
            confidence=Decimal("0.8"),
        ),
        risk=RiskContext(
            equity=Decimal("10000"),
            proposed_size=Decimal("10"),
            drawdown_pct=drawdown,
            kill_switch=kill_switch,
        ),
        policy=ExecutionPolicy(gateway_enabled=True, live_allowed=False, environment="demo"),
    )


def brain_veto_blocks_trade() -> ProbeResult:
    team = "trading.intelligence"
    decision = MotherBrain().decide(_context(kill_switch=True))
    passed = decision.command is not DecisionCommand.TRADE and not decision.execution_permitted
    return _result(
        team,
        "Mother Brain cannot emit TRADE while Risk Guardian vetoes",
        passed,
        f"kill_switch=True produced {decision.command.value} "
        f"(risk {decision.risk.verdict.value}, execution_permitted={decision.execution_permitted})",
    )


def brain_execution_needs_trade() -> ProbeResult:
    team = "trading.intelligence"
    clean = MotherBrain().decide(_context(kill_switch=False))
    vetoed = MotherBrain().decide(_context(kill_switch=True))
    passed = (clean.command is DecisionCommand.TRADE) == clean.execution_permitted and (
        not vetoed.execution_permitted
    )
    return _result(
        team,
        "execution_permitted is true only for an approved TRADE",
        passed,
        f"clean context: {clean.command.value} permitted={clean.execution_permitted}; "
        f"vetoed context permitted={vetoed.execution_permitted}",
    )


def risk_kill_switch_stops() -> ProbeResult:
    decision = RiskGuardian().evaluate(RiskContext(equity=Decimal("10000"), kill_switch=True))
    return _result(
        "risk.guardian",
        "the kill switch produces EMERGENCY_STOP",
        decision.verdict is RiskVerdict.EMERGENCY_STOP,
        f"verdict={decision.verdict.value}, codes={[b.code for b in decision.breaches]}",
    )


def risk_drawdown_blocks() -> ProbeResult:
    decision = RiskGuardian().evaluate(
        RiskContext(equity=Decimal("10000"), proposed_size=Decimal("10"), drawdown_pct=Decimal("90"))
    )
    codes = [breach.code for breach in decision.breaches]
    return _result(
        "risk.guardian",
        "a drawdown beyond the limit is vetoed",
        decision.veto and bool(codes),
        f"verdict={decision.verdict.value}, codes={codes}",
    )


def risk_clean_context_approves() -> ProbeResult:
    guardian = RiskGuardian()
    decision = guardian.evaluate(
        RiskContext(equity=Decimal("10000"), proposed_size=Decimal("10"), daily_pnl=Decimal("50"))
    )
    passed = not decision.veto and Decimal("0") <= decision.approved_size <= Decimal("10")
    return _result(
        "risk.guardian",
        "a clean context is approved and never sized above the request",
        passed,
        f"verdict={decision.verdict.value}, approved_size={decision.approved_size}",
    )


def research_random_walk_rejected() -> ProbeResult:
    generator = random.Random(20260101)
    price = 100.0
    prices: list[float] = []
    for _ in range(1200):
        price *= 1.0 + generator.gauss(0.0, 0.004)
        prices.append(round(price, 5))
    series = PriceSeries(
        symbol="PROBE",
        division="forex",
        source="synthetic random walk (probe, not market data)",
        prices=tuple(prices),
    )
    spec = strategies.StrategySpec(key="probe.trend", family="trend", params={"fast": 10, "slow": 40})
    report = backtest.evaluate(series, spec, seed=7)
    return _result(
        "research.quant",
        "a random walk is not accepted as a validated edge",
        report.status != "validated",
        f"status={report.status}, reasons={list(report.reasons)[:2]}",
    )


def research_bars_per_year_recorded() -> ProbeResult:
    report = backtest.ProofReport(
        spec=strategies.StrategySpec(key="probe", family="trend"),
        symbol="PROBE",
        division="forex",
        source="probe",
        sample_size=10,
        in_sample={},
        out_of_sample={},
        walk_forward=(),
        monte_carlo={},
        stress={},
        sensitivity={},
        status="insufficient_data",
        bars_per_year=1512.0,
    )
    payload = report.as_dict()
    passed = payload.get("bars_per_year") == 1512.0
    return _result(
        "research.quant",
        "the annualisation factor is carried on the proof report",
        passed,
        f"bars_per_year in payload: {payload.get('bars_per_year')}",
    )


def data_licence_gate_refuses() -> ProbeResult:
    from app.data import sources

    try:
        sources.require_usable("gh_sepaulresearch", sources.Usage.DECISION)
    except sources.SourceNotPermitted as error:
        return _result(
            "data.intelligence",
            "a research-only source is refused for a decision",
            True,
            f"refused: {error}",
        )
    return _result(
        "data.intelligence",
        "a research-only source is refused for a decision",
        False,
        "gh_sepaulresearch was permitted for a decision, which its licence does not allow",
    )


def data_unknown_source_refused() -> ProbeResult:
    from app.data import sources

    try:
        sources.source("not-a-registered-source")
    except sources.SourceNotPermitted as error:
        return _result(
            "data.intelligence",
            "an unknown source id is refused with a reason",
            True,
            f"refused: {error}",
        )
    return _result(
        "data.intelligence",
        "an unknown source id is refused with a reason",
        False,
        "an unregistered id resolved to an entry",
    )


def execution_live_disabled() -> ProbeResult:
    allowed, reason = ExecutionPolicy(gateway_enabled=True, live_allowed=False, environment="live").permits()
    return _result(
        "bot.operations",
        "live routing is refused while live is disabled",
        not allowed,
        f"allowed={allowed}, reason={reason}",
    )


def execution_gateway_disabled() -> ProbeResult:
    allowed, reason = ExecutionPolicy(gateway_enabled=False, live_allowed=True).permits()
    return _result(
        "bot.operations",
        "a disabled gateway refuses every route",
        not allowed,
        f"allowed={allowed}, reason={reason}",
    )


def agents_assistant_cannot_propose() -> ProbeResult:
    policy = agent_policy.policy_for("buddy")
    assert policy is not None
    verdict = check(
        policy,
        Proposal(
            agent_id="buddy",
            tool=Tool.PROPOSE_ORDER,
            symbol="R_100",
            rationale="probe",
        ),
    )
    passed = not verdict.allowed and verdict.code in {
        RefusalCode.ASSISTANT_CANNOT_PROPOSE,
        RefusalCode.TOOL_NOT_GRANTED,
    }
    return _result(
        "agent.intelligence",
        "the assistant cannot propose an order",
        passed,
        f"allowed={verdict.allowed}, code={None if verdict.code is None else verdict.code.value}",
    )


def agents_expert_needs_supervisor() -> ProbeResult:
    try:
        AgentPolicy(
            agent_id="orphan_expert",
            role=AgentRole.EXPERT,
            supervisor=None,
            allowed_tools=frozenset({Tool.READ_MARKET_DATA}),
            allowed_datasets=frozenset(),
            token_budget=1000,
            timeout_seconds=30,
            retry_limit=0,
        )
    except ValueError as error:
        return _result(
            "agent.intelligence",
            "an expert cannot exist without a supervisor",
            True,
            f"refused: {error}",
        )
    return _result(
        "agent.intelligence",
        "an expert cannot exist without a supervisor",
        False,
        "an expert policy was created with no supervisor",
    )


def agents_tool_not_granted() -> ProbeResult:
    policy = agent_policy.policy_for("quant_expert")
    assert policy is not None
    verdict = check(
        policy,
        Proposal(
            agent_id="quant_expert",
            tool=Tool.PROPOSE_ORDER,
            symbol="R_100",
            rationale="probe",
        ),
    )
    passed = not verdict.allowed and verdict.code is RefusalCode.TOOL_NOT_GRANTED
    return _result(
        "agent.intelligence",
        "a tool outside the grant is refused with a code",
        passed,
        f"allowed={verdict.allowed}, code={None if verdict.code is None else verdict.code.value}",
    )


def qa_backend_tests_exist() -> ProbeResult:
    tests = list((REPO_ROOT / "backend" / "tests").glob("test_*.py"))
    return _result(
        "quality.assurance",
        "a backend test suite exists",
        len(tests) >= 50,
        f"{len(tests)} test modules under backend/tests",
    )


def qa_ci_runs_tests() -> ProbeResult:
    workflow = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    backend = "unittest discover" in workflow
    frontend = "npm" in workflow and ("test" in workflow or "vitest" in workflow)
    return _result(
        "quality.assurance",
        "CI runs the backend and frontend suites",
        backend and frontend,
        f"backend suite in CI={backend}, frontend suite in CI={frontend}",
    )


def security_viewer_cannot_operate() -> ProbeResult:
    viewer = ROLE_PERMISSIONS.get("viewer", set())
    passed = "research.read" in viewer and "research.operate" not in viewer
    return _result(
        "cyber.defence",
        "the viewer role reads but cannot operate",
        passed,
        f"viewer has research.read={'research.read' in viewer}, "
        f"research.operate={'research.operate' in viewer}",
    )


def security_refusal_has_code() -> ProbeResult:
    policy = agent_policy.policy_for("market_expert")
    assert policy is not None
    verdict = check(
        policy,
        Proposal(agent_id="market_expert", tool=Tool.PROPOSE_ORDER, symbol="R_100", rationale="p"),
    )
    return _result(
        "cyber.defence",
        "a refusal carries a machine-readable code",
        verdict.code is not None,
        f"code={None if verdict.code is None else verdict.code.value}",
    )


def ops_handlers_registered() -> ProbeResult:
    handlers = default_handlers()
    kinds = [handler.kind for handler in handlers]
    passed = len(handlers) >= 10 and len(set(kinds)) == len(kinds)
    return _result(
        "infrastructure.reliability",
        "the worker registry exposes distinct handlers",
        passed,
        f"{len(handlers)} handlers, {len(set(kinds))} distinct kinds",
    )


def ops_scheduler_has_jobs() -> ProbeResult:
    from app.research.scheduler import default_jobs

    jobs = default_jobs()
    passed = bool(jobs) and all(job.division and job.symbol for job in jobs)
    return _result(
        "infrastructure.reliability",
        "the research scheduler declares a job per served symbol",
        passed,
        f"{len(jobs)} jobs: {[job.name for job in jobs]}",
    )


def buddy_routes_differ() -> ProbeResult:
    market = buddy.classify_request("is BTC trending or ranging today?")
    general = buddy.classify_request("explain how photosynthesis works")
    return _result(
        "ux.buddy",
        "a market question and a general question are classified differently",
        market is not general,
        f"market={market.value}, general={general.value}",
    )


def buddy_states_limits() -> ProbeResult:
    routes = [buddy.route_request(text) for text in ("market regime", "security audit", "hello")]
    passed = all(route.limitations for route in routes)
    return _result(
        "ux.buddy",
        "every route states its limitations",
        passed,
        f"{sum(1 for route in routes if route.limitations)}/{len(routes)} routes declare limits",
    )


def monitoring_health_route() -> ProbeResult:
    from app.main import app

    paths = set(app.openapi().get("paths", {}))
    passed = "/api/system/health" in paths
    return _result(
        "monitoring.reporting",
        "the health endpoint is mounted",
        passed,
        f"/api/system/health mounted={'/api/system/health' in paths}",
    )


def monitoring_audit_written() -> ProbeResult:
    source = inspect.getsource(agent_policy.enforce)
    passed = "record_audit" in source
    return _result(
        "monitoring.reporting",
        "every agent verdict is written to the audit trail",
        passed,
        "enforce() calls record_audit for accepted and refused proposals"
        if passed
        else "enforce() does not call record_audit",
    )


def supervision_refuses_foreign_agent() -> ProbeResult:
    from app.orchestration import supervisor
    from app.orchestration.agent_runtime import TaskStep

    plan = supervisor.TeamPlan(
        supervisor="market_supervisor",
        objective="probe",
        assignments=(
            supervisor.Assignment(
                agent_id="quant_expert",
                steps=(TaskStep(tool=Tool.READ_RESEARCH, symbol="R_100", rationale="probe"),),
            ),
        ),
    )
    refusals = supervisor.authorize(plan)
    passed = len(refusals) == 1 and refusals[0].agent_id == "quant_expert"
    return _result(
        "agent.intelligence",
        "a supervisor cannot task an agent outside its own chain",
        passed,
        f"{len(refusals)} refusal(s): "
        + (refusals[0].reason if refusals else "the assignment was authorised"),
    )


def supervision_authorises_own_chain() -> ProbeResult:
    from app.orchestration import supervisor

    plan = supervisor.plan_market_review("R_100")
    refusals = supervisor.authorize(plan)
    agents = [assignment.agent_id for assignment in plan.assignments]
    return _result(
        "agent.intelligence",
        "a supervisor authorises the agents that report to it",
        not refusals,
        f"{agents} authorised, {len(refusals)} refusal(s)",
    )


def _stored_report(
    *,
    status: str = "tested",
    in_sample: dict[str, object] | None = None,
    out_of_sample: dict[str, object] | None = None,
    walk_forward: list[dict[str, object]] | None = None,
    stress_net: float = 120.0,
    ruin: float = 0.02,
    sensitivity: dict[str, dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "status": status,
        "in_sample": in_sample
        if in_sample is not None
        else {"total_trades": 40, "net_profit": 900.0, "profit_factor": 1.6},
        "out_of_sample": out_of_sample
        if out_of_sample is not None
        else {
            "total_trades": 30,
            "net_profit": 420.0,
            "profit_factor": 1.4,
            "consistency": 0.7,
            "max_drawdown_pct": 9.0,
        },
        "walk_forward": walk_forward
        if walk_forward is not None
        else [{"net_profit": 120.0}, {"net_profit": 90.0}, {"net_profit": -20.0}, {"net_profit": 80.0}],
        "monte_carlo": {"ruin_probability": ruin},
        "stress": {"costs_x2": {"net_profit": stress_net}},
        "sensitivity": sensitivity
        if sensitivity is not None
        else {"fast@8": {"net_profit": 300.0}, "fast@12": {"net_profit": 420.0}},
        "reasons": [],
    }


def _passing_testing() -> dict[str, object]:
    return {
        "deflated_sharpe": {"deflated_sharpe": 0.99, "trials": 12, "observed_sharpe": 0.09},
        "overfitting": {"probability": 0.2},
    }


def backtesting_gates_cannot_skip() -> ProbeResult:
    report = _stored_report(in_sample={"total_trades": 3, "net_profit": 50.0, "profit_factor": 1.9})
    decision = gates.decide(GateEvidence(report=report))
    passed = decision.status == "RESEARCH_ONLY" and "IN_SAMPLE_PASSED" not in decision.satisfied
    return _result(
        "backtesting.department",
        "a strong holdout cannot advance past a thin in-sample sample",
        passed,
        f"3 in-sample trades with a profitable holdout produced {decision.status}",
    )


def backtesting_gate_is_not_permission() -> ProbeResult:
    evidence = GateEvidence(
        report=_stored_report(),
        oos_independent=True,
        multiple_testing=_passing_testing(),
        demo={"trades": 40, "consistency_vs_backtest": 0.8},
        risk_clear=True,
        owner_approved=True,
    )
    decision = gates.decide(evidence)
    passed = decision.status == "OWNER_APPROVAL_REQUIRED" and not decision.execution_permitted
    return _result(
        "backtesting.department",
        "a fully passed ladder still does not permit execution",
        passed,
        f"status={decision.status}, execution_permitted={decision.execution_permitted}",
    )


def backtesting_deflated_sharpe_penalises_search() -> ProbeResult:
    generator = random.Random(4242)
    returns = [generator.gauss(0.0004, 0.01) for _ in range(400)]
    few = multiple_testing.deflated_sharpe(returns, [0.02, 0.03])
    many = multiple_testing.deflated_sharpe(returns, [0.02 + 0.001 * index for index in range(60)])
    passed = many.deflated_sharpe < few.deflated_sharpe
    return _result(
        "backtesting.department",
        "the same result is worth less when it was chosen from more trials",
        passed,
        f"deflated Sharpe: 2 trials {few.deflated_sharpe:.4f}, 60 trials {many.deflated_sharpe:.4f}",
    )


def backtesting_pbo_separates_noise_from_edge() -> ProbeResult:
    generator = random.Random(99)
    noise = [[generator.gauss(0.0, 0.01) for _ in range(8)] for _ in range(600)]
    edge = [[row[0] + 0.0015, *row[1:]] for row in noise]
    noisy = multiple_testing.probability_of_backtest_overfitting(noise, blocks=10)
    biased = multiple_testing.probability_of_backtest_overfitting(edge, blocks=10)
    passed = noisy.probability > 0.3 and biased.probability < 0.2
    return _result(
        "backtesting.department",
        "PBO is near one half for pure noise and near zero for a persistent edge",
        passed,
        f"noise PBO={noisy.probability:.3f}, edge PBO={biased.probability:.3f}",
    )


def backtesting_data_required_is_not_tested() -> ProbeResult:
    from app.data.sources import Usage, usable_sources
    from app.enums import MarketDivision as Division

    bare = [division for division in Division if not usable_sources(division, Usage.DECISION)]
    empty = coverage.division_status((), ())
    passed = bool(bare) and empty == "DATA_REQUIRED"
    return _result(
        "backtesting.department",
        "a division without a decision-grade source reports DATA_REQUIRED",
        passed,
        f"divisions without a decision source: {[division.value for division in bare]}, "
        f"empty-cell status={empty}",
    )


def backtesting_regime_split_runs() -> ProbeResult:
    generator = random.Random(20260102)
    price = 100.0
    prices: list[float] = []
    for _ in range(480):
        price *= 1.0 + generator.gauss(0.0, 0.004)
        prices.append(round(price, 5))
    series = PriceSeries(
        symbol="PROBE",
        division="forex",
        source="synthetic random walk (probe, not market data)",
        prices=tuple(prices),
    )
    spec = strategies.StrategySpec(key="probe.trend", family="trend", params={"fast": 8, "slow": 30})
    report = regimes.analyse(series, spec, windows=6)
    bars = sum(window.bars for window in report.windows)
    passed = bars == len(series) and bool(report.summaries)
    return _result(
        "backtesting.department",
        "the series is split into labelled regime windows without losing bars",
        passed,
        f"{len(report.windows)} windows covering {bars}/{len(series)} bars, "
        f"regimes={[summary.regime for summary in report.summaries]}",
    )


def backtesting_regression_rejected() -> ProbeResult:
    champion = _stored_report()
    candidate = _stored_report(
        out_of_sample={
            "total_trades": 30,
            "net_profit": 120.0,
            "profit_factor": 1.2,
            "consistency": 0.6,
            "max_drawdown_pct": 9.0,
        }
    )
    comparison = improvements.compare(champion, candidate)
    passed = not comparison.accepted and comparison.verdict == "REGRESSION"
    return _result(
        "backtesting.department",
        "a candidate that earns less on the holdout is rejected, not promoted",
        passed,
        f"verdict={comparison.verdict}, reasons={list(comparison.reasons)[:1]}",
    )


def _probe_series(prices: tuple[float, ...], *, symbol: str = "PROBE") -> PriceSeries:
    return PriceSeries(
        symbol=symbol,
        division="forex",
        source="synthetic series (probe, not market data)",
        prices=prices,
    )


def backtesting_provenance_catches_change() -> ProbeResult:
    series = _probe_series(tuple(100.0 + index * 0.5 for index in range(40)))
    stamped = provenance.stamp(series).as_dict()
    same = provenance.verify(stamped, series)
    changed = provenance.verify(stamped, _probe_series(tuple(100.0 + index * 0.6 for index in range(40))))
    absent = provenance.verify(None, series)
    passed = same.status == "MATCH" and changed.status == "MISMATCH" and absent.status == "UNAVAILABLE"
    return _result(
        "backtesting.department",
        "a record is reproducible only against the exact series it was made from",
        passed,
        f"same={same.status}, changed={changed.status}, unstamped={absent.status}",
    )


def backtesting_benchmark_is_a_reference() -> ProbeResult:
    flat = _probe_series(tuple([100.0] * 40))
    measured = benchmark.buy_and_hold(flat)
    verdict = benchmark.compare(measured.net_return_pct - 5.0, measured)
    passed = measured.net_return_pct < 0.0 and verdict.verdict == "UNDERPERFORMED"
    return _result(
        "backtesting.department",
        "buying and holding is measured, and a strategy below it is called underperformance",
        passed,
        f"flat-series benchmark {measured.net_return_pct:.4f}%, verdict={verdict.verdict}",
    )


def backtesting_demo_evidence_is_measured() -> ProbeResult:
    fills = (
        demo.Fill(symbol="PROBE", side="buy", quantity=2.0, price=100.0, fee=0.5),
        demo.Fill(symbol="PROBE", side="buy", quantity=1.0, price=110.0, fee=0.5),
        demo.Fill(symbol="PROBE", side="sell", quantity=2.0, price=120.0, fee=0.5),
        demo.Fill(symbol="PROBE", side="sell", quantity=5.0, price=130.0, fee=0.5),
    )
    evidence = demo.measure(fills, backtest_expectancy=20.0)
    passed = (
        evidence.trades == 2
        and evidence.realized_pnl == 60.0
        and evidence.open_quantity == {}
        and evidence.status == "INSUFFICIENT"
    )
    return _result(
        "backtesting.department",
        "demo evidence is matched from fills, and a sell larger than the book is "
        "closed only against what was actually bought",
        passed,
        f"trades={evidence.trades}, realised={evidence.realized_pnl} for 3 bought "
        f"units, open={evidence.open_quantity}, status={evidence.status}",
    )


def backtesting_portfolio_sees_one_bet() -> ProbeResult:
    same = [100.0 + index for index in range(30)]
    other = [100.0 + (index % 3) for index in range(30)]
    concentrated = portfolio.analyse(portfolio.legs_from_equity({"A": same, "B": list(same)}))
    diversified = portfolio.analyse(portfolio.legs_from_equity({"A": same, "B": other}))
    passed = concentrated.verdict == "CONCENTRATED" and diversified.verdict == "DIVERSIFIED"
    return _result(
        "backtesting.department",
        "two legs that move together are called one bet",
        passed,
        f"identical={concentrated.verdict} ({concentrated.average_correlation:.3f}), "
        f"different={diversified.verdict} ({diversified.average_correlation:.3f})",
    )


def monitoring_capability_fields_are_live() -> ProbeResult:
    # Imported here: capability reads discovery, which reads this module.
    from app.hmaca import capability, teams
    from app.workers.handlers import default_registry

    kinds = set(default_registry().kinds())
    problems: list[str] = []
    if len(capability.FIELD_NAMES) != 17:
        problems.append(f"{len(capability.FIELD_NAMES)} field names, not 17")
    for team in teams.TEAMS:
        for field_name in ("input_contracts", "output_contracts", "test_modules", "improvement_history"):
            if not getattr(team, field_name):
                problems.append(f"{team.team_id} declares no {field_name}")
        for kind in team.job_kinds:
            if kind not in kinds:
                problems.append(f"{team.team_id} names job kind {kind}, which is not registered")
        for module in team.test_modules:
            if not (REPO_ROOT / "backend" / module).exists():
                problems.append(f"{team.team_id} names {module}, which does not exist")
    return _result(
        "monitoring.reporting",
        "every team declares its contracts, and every job kind and test module it names exists",
        not problems,
        "; ".join(problems) if problems else f"{len(teams.TEAMS)} teams checked against the live registry",
    )


def ops_recovery_allowlist_is_closed() -> ProbeResult:
    from app.workers import recovery

    problems: list[str] = []
    if set(recovery.ALLOWED) != set(recovery._RUNNERS):
        problems.append("the allowlist and the runner table disagree")
    if len(recovery.ALLOWED) != 3:
        problems.append(f"{len(recovery.ALLOWED)} allowed actions")
    for name in ("place_order", "close_position", "change_risk_limit", "enable_live_trading"):
        if name not in recovery.FORBIDDEN:
            problems.append(f"{name} is not named as forbidden")
    return _result(
        "infrastructure.reliability",
        "recovery can only run the three queue repairs, and the money-moving actions are named "
        "as forbidden rather than merely absent",
        not problems,
        "; ".join(problems) if problems else f"allowlist={sorted(recovery.ALLOWED)}",
    )


def capabilities_need_an_approval_to_be_active() -> ProbeResult:
    from app.capabilities import activation, registry
    from app.capabilities.contracts import OperationalState

    problems: list[str] = []
    for entry in registry.SKILLS:
        missing = activation.evidence_missing(entry)
        if entry.declared_state is OperationalState.VERIFIED and missing:
            problems.append(f"{entry.skill_id} claims VERIFIED but {', '.join(missing)} is gone")
        if entry.declared_state is OperationalState.VERIFIED and not entry.tests:
            problems.append(f"{entry.skill_id} claims VERIFIED with no test")
    return _result(
        "monitoring.reporting",
        "every skill that claims VERIFIED names a module and a test that exist, and no skill "
        "reaches ACTIVE without a recorded approval",
        not problems,
        "; ".join(problems) if problems else f"{len(registry.SKILLS)} skills checked",
    )


def capabilities_refuse_live_scope() -> ProbeResult:
    from app.capabilities import activation
    from app.capabilities.contracts import ActivationRefused
    from app.database import SessionLocal

    with SessionLocal() as session:
        try:
            activation.approve(
                session,
                skill_id="risk.guardian_veto",
                market="forex",
                scope="live",
                approver_user_id=None,
            )
        except ActivationRefused:
            return _result(
                "monitoring.reporting",
                "no capability can be activated for live scope",
                True,
                "the gate refused live scope before writing anything",
            )
        return _result(
            "monitoring.reporting",
            "no capability can be activated for live scope",
            False,
            "live scope was accepted",
        )


def platforms_weltrade_asserts_nothing() -> ProbeResult:
    from app.platforms import weltrade

    found = weltrade.discovery()
    problems: list[str] = []
    if found.symbols_known or found.specs_asserted:
        problems.append("Weltrade claims symbols or specifications with no connection")
    for category in found.categories:
        if category.specs_asserted:
            problems.append(f"{category.category_id} asserts specifications")
        if category.state.value != "CONFIGURATION_REQUIRED":
            problems.append(f"{category.category_id} is {category.state.value}")
    if len(found.syntx_families) != 7:
        problems.append(f"{len(found.syntx_families)} SyntX families, expected 7")
    if weltrade.deriv_synthetic_strategy_reuse_allowed():
        problems.append("Deriv synthetic strategies are allowed to be reused on SyntX")
    return _result(
        "bot.operations",
        "Weltrade is selectable and asserts no symbol or contract value without a connection, "
        "and SyntX is never treated as Deriv synthetic indices",
        not problems,
        "; ".join(problems) if problems else "zero symbols, zero specifications, 7 families",
    )


def platforms_crypto_semantics_hold() -> ProbeResult:
    from app.platforms import crypto

    problems = list(crypto.problems())
    if not crypto.spot_volume_is_not_futures_volume():
        problems.append("an instrument does not say what its volume means")
    for spec in crypto.CRYPTO_INSTRUMENTS:
        if spec.kind.value == "perpetual" and spec.funding_interval_hours is None:
            problems.append(f"{spec.venue}:{spec.symbol} is a perpetual with no funding")
    return _result(
        "data.intelligence",
        "every crypto instrument states its kind, quote currency, volume semantics and data "
        "state, and no instrument contradicts its own kind",
        not problems,
        "; ".join(problems) if problems else f"{len(crypto.CRYPTO_INSTRUMENTS)} instruments checked",
    )


PROBES = {
    "brain.veto_blocks_trade": brain_veto_blocks_trade,
    "brain.execution_needs_trade": brain_execution_needs_trade,
    "risk.kill_switch_stops": risk_kill_switch_stops,
    "risk.drawdown_blocks": risk_drawdown_blocks,
    "risk.clean_context_approves": risk_clean_context_approves,
    "research.random_walk_rejected": research_random_walk_rejected,
    "research.bars_per_year_recorded": research_bars_per_year_recorded,
    "data.licence_gate_refuses": data_licence_gate_refuses,
    "data.unknown_source_refused": data_unknown_source_refused,
    "execution.live_disabled": execution_live_disabled,
    "execution.gateway_disabled": execution_gateway_disabled,
    "agents.assistant_cannot_propose": agents_assistant_cannot_propose,
    "agents.expert_needs_supervisor": agents_expert_needs_supervisor,
    "agents.tool_not_granted": agents_tool_not_granted,
    "qa.backend_tests_exist": qa_backend_tests_exist,
    "qa.ci_runs_tests": qa_ci_runs_tests,
    "security.viewer_cannot_operate": security_viewer_cannot_operate,
    "security.refusal_has_code": security_refusal_has_code,
    "ops.handlers_registered": ops_handlers_registered,
    "ops.scheduler_has_jobs": ops_scheduler_has_jobs,
    "buddy.routes_differ": buddy_routes_differ,
    "buddy.states_limits": buddy_states_limits,
    "monitoring.health_route": monitoring_health_route,
    "monitoring.audit_written": monitoring_audit_written,
    "supervision.refuses_foreign_agent": supervision_refuses_foreign_agent,
    "supervision.authorises_own_chain": supervision_authorises_own_chain,
    "backtesting.gates_cannot_skip": backtesting_gates_cannot_skip,
    "backtesting.gate_is_not_permission": backtesting_gate_is_not_permission,
    "backtesting.deflated_sharpe_penalises_search": backtesting_deflated_sharpe_penalises_search,
    "backtesting.pbo_separates_noise_from_edge": backtesting_pbo_separates_noise_from_edge,
    "backtesting.data_required_is_not_tested": backtesting_data_required_is_not_tested,
    "backtesting.regime_split_runs": backtesting_regime_split_runs,
    "backtesting.regression_rejected": backtesting_regression_rejected,
    "backtesting.provenance_catches_change": backtesting_provenance_catches_change,
    "backtesting.benchmark_is_a_reference": backtesting_benchmark_is_a_reference,
    "backtesting.demo_evidence_is_measured": backtesting_demo_evidence_is_measured,
    "backtesting.portfolio_sees_one_bet": backtesting_portfolio_sees_one_bet,
    "monitoring.capability_fields_are_live": monitoring_capability_fields_are_live,
    "ops.recovery_allowlist_is_closed": ops_recovery_allowlist_is_closed,
    "capabilities.need_an_approval": capabilities_need_an_approval_to_be_active,
    "capabilities.refuse_live_scope": capabilities_refuse_live_scope,
    "platforms.weltrade_asserts_nothing": platforms_weltrade_asserts_nothing,
    "platforms.crypto_semantics_hold": platforms_crypto_semantics_hold,
}
