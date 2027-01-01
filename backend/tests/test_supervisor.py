"""Delegation: a supervisor tasks only its own agents, and the runtime enforces each grant."""

import unittest
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.models import AgentTaskRun, AuditEvent
from app.orchestration import agent_policy, supervisor
from app.orchestration.agent_runtime import TaskStep
from app.orchestration.agent_policy import Tool
from app.provenance.contracts import DataCategory


class DelegationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def tearDown(self) -> None:
        support.fresh_database()

    def test_a_supervisor_runs_a_plan_for_its_own_agents(self) -> None:
        plan = supervisor.plan_market_review("R_100")
        report = supervisor.Supervisor("market_supervisor").delegate(plan)

        self.assertEqual(report.supervisor, "market_supervisor")
        self.assertEqual(len(report.reports), 1)
        self.assertEqual(report.refusals, ())
        task = report.reports[0]
        self.assertEqual(task.agent_id, "market_expert")
        self.assertEqual(len(task.steps), 2)
        self.assertTrue(all(step.outcome.value == "proposed" for step in task.steps))
        self.assertFalse(task.executed, "a proposal is never an execution")

    def test_the_run_is_recorded_for_the_agent_that_ran_it(self) -> None:
        supervisor.Supervisor("market_supervisor").delegate(supervisor.plan_market_review("R_100"))
        with SessionLocal() as db:
            runs = db.query(AgentTaskRun).all()
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].agent_id, "market_expert")
            audits = db.query(AuditEvent).filter(AuditEvent.resource_type == "agent").all()
            self.assertTrue(audits, "every step must leave an audit record")

    def test_a_supervisor_cannot_task_an_agent_from_another_chain(self) -> None:
        plan = supervisor.TeamPlan(
            supervisor="market_supervisor",
            objective="try to borrow the quant expert",
            assignments=(
                supervisor.Assignment(
                    agent_id="quant_expert",
                    steps=(TaskStep(tool=Tool.READ_RESEARCH, symbol="R_100", rationale="probe"),),
                ),
            ),
        )
        refusals = supervisor.authorize(plan)
        self.assertEqual([refusal.agent_id for refusal in refusals], ["quant_expert"])
        self.assertIn("reports to quant_supervisor", refusals[0].reason)

        report = supervisor.Supervisor("market_supervisor").delegate(plan)
        self.assertEqual(report.reports, (), "a refused assignment must not run")
        self.assertEqual(len(report.refusals), 1)

    def test_a_refused_assignment_leaves_no_run(self) -> None:
        plan = supervisor.TeamPlan(
            supervisor="quant_supervisor",
            objective="borrow the market expert",
            assignments=(
                supervisor.Assignment(
                    agent_id="market_expert",
                    steps=(TaskStep(tool=Tool.READ_MARKET_DATA, symbol="R_100", rationale="p"),),
                ),
            ),
        )
        supervisor.Supervisor("quant_supervisor").delegate(plan)
        with SessionLocal() as db:
            self.assertEqual(db.query(AgentTaskRun).count(), 0)

    def test_an_unregistered_supervisor_cannot_delegate(self) -> None:
        with self.assertRaises(supervisor.DelegationError):
            supervisor.Supervisor("market_expert")

    def test_a_plan_must_match_the_supervisor_that_runs_it(self) -> None:
        plan = supervisor.plan_risk_view("R_100")
        with self.assertRaises(supervisor.DelegationError):
            supervisor.Supervisor("market_supervisor").delegate(plan)

    def test_an_empty_plan_is_refused_before_it_runs(self) -> None:
        with self.assertRaises(supervisor.DelegationError):
            supervisor.TeamPlan(supervisor="market_supervisor", objective="nothing", assignments=())
        with self.assertRaises(supervisor.DelegationError):
            supervisor.TeamPlan(supervisor="market_supervisor", objective="  ", assignments=())

    def test_the_assistant_is_never_taskable(self) -> None:
        plan = supervisor.TeamPlan(
            supervisor="market_supervisor",
            objective="ask buddy to trade",
            assignments=(
                supervisor.Assignment(
                    agent_id="buddy",
                    steps=(
                        TaskStep(
                            tool=Tool.PROPOSE_ORDER,
                            symbol="R_100",
                            rationale="probe",
                            notional=Decimal("10"),
                        ),
                    ),
                ),
            ),
        )
        refusals = supervisor.authorize(plan)
        self.assertEqual([refusal.agent_id for refusal in refusals], ["buddy"])

    def test_a_step_outside_the_grant_is_refused_by_the_runtime(self) -> None:
        plan = supervisor.TeamPlan(
            supervisor="market_supervisor",
            objective="ask the market expert to size an order",
            assignments=(
                supervisor.Assignment(
                    agent_id="market_expert",
                    steps=(
                        TaskStep(
                            tool=Tool.PROPOSE_ORDER,
                            symbol="R_100",
                            rationale="probe",
                            notional=Decimal("10"),
                        ),
                    ),
                ),
            ),
        )
        report = supervisor.Supervisor("market_supervisor").delegate(plan)
        self.assertEqual(report.refusals, ())
        step = report.reports[0].steps[0]
        self.assertEqual(step.outcome.value, "refused")
        self.assertEqual(step.code, agent_policy.RefusalCode.TOOL_NOT_GRANTED.value)

    def test_objective_decomposition_selects_only_relevant_chains_and_keeps_risk_independent(self) -> None:
        plan = supervisor.decompose_objective("Review BTC market trend and risk", "BTCUSDT")
        self.assertEqual(
            plan.selected_supervisors,
            ("market_supervisor", "risk_supervisor"),
        )
        self.assertTrue(all(item.assignments for item in plan.plans))

    def test_unclassified_objective_falls_back_to_all_review_chains(self) -> None:
        plan = supervisor.decompose_objective("Provide a comprehensive system review", "R_100")
        self.assertEqual(
            plan.selected_supervisors,
            (
                "market_supervisor",
                "quant_supervisor",
                "risk_supervisor",
                "backtesting_supervisor",
            ),
        )

    def test_objective_routing_uses_word_boundaries_not_substring_accidents(self) -> None:
        plan = supervisor.decompose_objective("Review golden ratio and risk exposure", "R_100")
        self.assertEqual(plan.selected_supervisors, ("risk_supervisor",))

    def test_objective_routing_recognises_swahili_market_and_risk_terms(self) -> None:
        plan = supervisor.decompose_objective(
            "Tathmini soko, mwenendo na hatari ya mtaji", "R_100"
        )
        self.assertEqual(
            plan.selected_supervisors,
            ("market_supervisor", "risk_supervisor"),
        )

    def test_backtest_objectives_include_the_existing_backtesting_chain(self) -> None:
        plan = supervisor.decompose_objective(
            "Run walk-forward backtest and out-of-sample validation", "EURUSD"
        )
        self.assertEqual(
            plan.selected_supervisors,
            ("quant_supervisor", "risk_supervisor", "backtesting_supervisor"),
        )
        self.assertEqual(
            plan.plans[-1].assignments[0].agent_id,
            "backtest_analyst",
        )

    def test_coordinated_objective_runs_through_existing_policy_enforced_chains(self) -> None:
        report = supervisor.delegate_objective(
            "Comprehensive market, quant and capital risk review", "R_100"
        )
        self.assertEqual(
            [item.supervisor for item in report.reports],
            ["market_supervisor", "quant_supervisor", "risk_supervisor"],
        )
        self.assertFalse(report.executed)
        self.assertEqual(
            sum(len(item.reports) for item in report.reports),
            3,
        )
        payload = report.as_dict()
        self.assertFalse(payload["execution_permitted"])
        self.assertTrue(payload["correlation_id"])
        self.assertTrue(
            all(
                task.task_key.startswith(f"{report.correlation_id[:12]}-")
                and task.correlation_id == report.correlation_id
                for item in report.reports
                for task in item.reports
            )
        )
        with SessionLocal() as db:
            stored = db.query(AgentTaskRun).all()
            self.assertEqual(len(stored), 3)
            self.assertTrue(all(row.correlation_id == report.correlation_id for row in stored))

    def test_three_plans_can_run_through_three_chains(self) -> None:
        reports = [
            supervisor.Supervisor(plan.supervisor).delegate(plan)
            for plan in (
                supervisor.plan_market_review("R_100"),
                supervisor.plan_risk_view("R_100"),
                supervisor.plan_research_review("R_100"),
            )
        ]
        self.assertEqual(
            [report.supervisor for report in reports],
            [
                "market_supervisor",
                "risk_supervisor",
                "quant_supervisor",
            ],
        )
        with SessionLocal() as db:
            self.assertEqual(db.query(AgentTaskRun).count(), 3)

    def test_a_market_review_only_reads_ohlcv_it_is_granted(self) -> None:
        plan = supervisor.plan_market_review("R_100", dataset=DataCategory.OHLCV)
        report = supervisor.Supervisor("market_supervisor").delegate(plan)
        self.assertEqual(report.reports[0].steps[0].outcome.value, "proposed")


if __name__ == "__main__":
    unittest.main()
