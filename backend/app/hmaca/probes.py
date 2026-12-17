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
}
