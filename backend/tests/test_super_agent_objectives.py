"""Objective lifecycle and feasibility arithmetic."""

import unittest
from datetime import UTC, datetime
from decimal import Decimal

import support  # noqa: F401  (must be imported before app modules)

from app.database import SessionLocal
from app.models import SuperAgentObjective, User
from app.security import hash_password
from app.super_agent.feasibility import (
    Edge,
    FeasibilityError,
    FeasibilityVerdict,
    assess,
    risk_of_ruin,
)
from app.super_agent.objectives import (
    ObjectiveError,
    ObjectiveStatus,
    approve_objective,
    cancel_objective,
    create_objective,
)
from app.super_agent.planning import ObjectiveKind, PlanError, TaskOwner, build_plan, classify

NOW = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)


class PlanningTests(unittest.TestCase):
    def test_classification_picks_the_dominant_subject(self):
        self.assertEqual(classify("improve the crypto bot configuration"), ObjectiveKind.BOT_IMPROVEMENT)
        self.assertEqual(classify("research funding regimes in small caps"), ObjectiveKind.RESEARCH)
        self.assertEqual(classify("reduce portfolio drawdown and exposure"), ObjectiveKind.RISK_REDUCTION)

    def test_a_financial_target_forces_a_capital_plan(self):
        kind = ObjectiveKind.CAPITAL_GROWTH
        plan = build_plan(kind, financial_target=True)
        self.assertIn("feasibility", [task.key for task in plan.tasks])
        self.assertTrue(any("not a promise" in note for note in plan.notes))

    def test_every_plan_that_changes_money_requires_approval(self):
        for kind in ObjectiveKind:
            plan = build_plan(kind, financial_target=kind is ObjectiveKind.CAPITAL_GROWTH)
            with self.subTest(kind=kind.value):
                self.assertTrue(plan.stop_conditions)
                if kind in {
                    ObjectiveKind.BOT_IMPROVEMENT,
                    ObjectiveKind.STRATEGY_DEVELOPMENT,
                    ObjectiveKind.RISK_REDUCTION,
                    ObjectiveKind.CAPITAL_GROWTH,
                }:
                    self.assertTrue(plan.approvals_required)

    def test_approval_tasks_belong_to_a_human(self):
        plan = build_plan(ObjectiveKind.BOT_IMPROVEMENT)
        approvers = {task.owner for task in plan.tasks if task.requires_approval}
        self.assertEqual(approvers, {TaskOwner.HUMAN})

    def test_dependencies_are_satisfied_by_the_plan_itself(self):
        plan = build_plan(ObjectiveKind.STRATEGY_DEVELOPMENT)
        keys = {task.key for task in plan.tasks}
        for task in plan.tasks:
            self.assertTrue(set(task.depends_on) <= keys)

    def test_a_cycle_is_refused(self):
        from app.super_agent.planning import Plan, PlanTask

        with self.assertRaises(PlanError):
            Plan(
                kind=ObjectiveKind.RESEARCH,
                tasks=(
                    PlanTask("a", "a", TaskOwner.L3_EXPERT, depends_on=("b",)),
                    PlanTask("b", "b", TaskOwner.L3_EXPERT, depends_on=("a",)),
                ),
                milestones=(),
                stop_conditions=(),
            )

    def test_runnable_respects_completion(self):
        plan = build_plan(ObjectiveKind.RESEARCH)
        first = plan.runnable(set())
        self.assertEqual([task.key for task in first], ["define_question"])
        second = plan.runnable({"define_question"})
        self.assertEqual([task.key for task in second], ["inventory_evidence"])


class FeasibilityTests(unittest.TestCase):
    def test_almost_doubling_in_a_year_is_aggressive_but_measurable(self):
        report = assess(capital=Decimal("1000"), target=Decimal("1900"), months=12)
        self.assertEqual(report.verdict, FeasibilityVerdict.AGGRESSIVE_UNPROVEN)
        self.assertGreater(report.required_annual_return_pct, Decimal("85"))
        self.assertLess(report.required_annual_return_pct, Decimal("91"))

    def test_doubling_in_a_year_sits_at_the_boundary_of_what_is_supported(self):
        report = assess(capital=Decimal("1000"), target=Decimal("2000"), months=12)
        self.assertGreaterEqual(report.required_annual_return_pct, Decimal("99"))
        # Exactly 100% a year is the line the platform treats as unsupported.
        self.assertIn(
            report.verdict,
            {FeasibilityVerdict.AGGRESSIVE_UNPROVEN, FeasibilityVerdict.UNSUPPORTED_BY_EVIDENCE},
        )

    def test_ten_times_in_a_year_is_unsupported(self):
        report = assess(capital=Decimal("1000"), target=Decimal("10000"), months=12)
        self.assertEqual(report.verdict, FeasibilityVerdict.UNSUPPORTED_BY_EVIDENCE)
        self.assertIn("not supported", " ".join(report.reasons))

    def test_a_modest_target_is_not_called_achievable(self):
        report = assess(capital=Decimal("10000"), target=Decimal("10500"), months=12)
        self.assertEqual(report.verdict, FeasibilityVerdict.MODEST)
        self.assertIn("not evidence that it is achievable", " ".join(report.reasons))

    def test_a_target_below_capital_is_already_met(self):
        report = assess(capital=Decimal("1000"), target=Decimal("900"), months=6)
        self.assertEqual(report.verdict, FeasibilityVerdict.ALREADY_MET)

    def test_invalid_input_is_reported_not_guessed(self):
        report = assess(capital=Decimal("0"), target=Decimal("100"), months=12)
        self.assertEqual(report.verdict, FeasibilityVerdict.INVALID_INPUT)

    def test_costs_raise_the_required_gross_return(self):
        free = assess(capital=Decimal("1000"), target=Decimal("1100"), months=12)
        costly = assess(
            capital=Decimal("1000"),
            target=Decimal("1100"),
            months=12,
            assumptions=__import__("app.super_agent.feasibility", fromlist=["Assumptions"]).Assumptions(
                monthly_cost_bps=Decimal("50")
            ),
        )
        self.assertGreater(costly.required_gross_monthly_return_pct, free.required_gross_monthly_return_pct)

    def test_drawdown_tolerance_is_turned_into_months(self):
        from app.super_agent.feasibility import Assumptions

        report = assess(
            capital=Decimal("1000"),
            target=Decimal("1200"),
            months=12,
            assumptions=Assumptions(
                drawdown_tolerance_pct=Decimal("20"), monthly_loss_scenario_pct=Decimal("10")
            ),
        )
        self.assertEqual(report.drawdown_months_to_breach, 3)

    def test_no_probability_without_a_measured_edge(self):
        report = assess(capital=Decimal("1000"), target=Decimal("1100"), months=12)
        self.assertIsNone(report.risk_of_ruin)
        self.assertIn("no probability of success is reported", " ".join(report.reasons))

    def test_risk_of_ruin_is_reproducible_and_labelled(self):
        edge = Edge(
            win_rate=Decimal("0.55"),
            payoff_ratio=Decimal("1.5"),
            risk_fraction=Decimal("0.02"),
            sample_size=200,
            source="unit test",
        )
        first = assess(capital=Decimal("1000"), target=Decimal("1200"), months=12, edge=edge)
        second = assess(capital=Decimal("1000"), target=Decimal("1200"), months=12, edge=edge)
        self.assertEqual(first.risk_of_ruin, second.risk_of_ruin)
        self.assertIsNotNone(first.ruin_method)
        self.assertIn("model estimate", " ".join(first.reasons))

    def test_a_bad_edge_is_refused(self):
        with self.assertRaises(FeasibilityError):
            Edge(
                win_rate=Decimal("1.5"),
                payoff_ratio=Decimal("1"),
                risk_fraction=Decimal("0.01"),
                sample_size=10,
                source="bad",
            )
        with self.assertRaises(FeasibilityError):
            Edge(
                win_rate=Decimal("0.5"),
                payoff_ratio=Decimal("1"),
                risk_fraction=Decimal("0.01"),
                sample_size=0,
                source="no sample",
            )

    def test_risk_of_ruin_grows_with_risk_per_trade(self):
        small = risk_of_ruin(
            win_rate=Decimal("0.5"), payoff_ratio=Decimal("1"), risk_fraction=Decimal("0.01")
        )
        large = risk_of_ruin(
            win_rate=Decimal("0.5"), payoff_ratio=Decimal("1"), risk_fraction=Decimal("0.10")
        )
        self.assertGreater(large, small)


class ObjectiveLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        support.fresh_database()

    def setUp(self) -> None:
        self.db = SessionLocal()
        self.owner = self.make_user("owner-obj@example.com")
        self.approver = self.make_user("approver-obj@example.com")

    def tearDown(self) -> None:
        self.db.close()
        support.fresh_database()

    def make_user(self, email: str) -> User:
        user = User(email=email, password_hash=hash_password("password1234"))
        self.db.add(user)
        self.db.commit()
        return user

    def test_an_objective_with_an_approval_gate_waits(self):
        objective = create_objective(
            self.db,
            user_id=self.owner.id,
            mode="super_agent",
            goal="improve the crypto bot configuration",
            now=NOW,
        )
        self.db.commit()
        self.assertEqual(objective.status, ObjectiveStatus.AWAITING_APPROVAL.value)
        self.assertTrue(objective.approval_required)
        self.assertEqual(objective.evidence["executor"], "none")

    def test_a_financial_target_stores_its_feasibility(self):
        objective = create_objective(
            self.db,
            user_id=self.owner.id,
            mode="super_agent",
            goal="grow capital",
            target={"capital": 1000, "target": 5000, "months": 12},
            now=NOW,
        )
        self.db.commit()
        self.assertEqual(objective.kind, ObjectiveKind.CAPITAL_GROWTH.value)
        self.assertEqual(objective.feasibility["verdict"], "unsupported_by_evidence")
        self.assertIn("required_annual_return_pct", objective.feasibility)

    def test_an_invalid_target_is_refused(self):
        with self.assertRaises(ObjectiveError) as caught:
            create_objective(
                self.db,
                user_id=self.owner.id,
                mode="super_agent",
                goal="grow capital",
                target={"capital": -5, "target": 10, "months": 12},
                now=NOW,
            )
        self.assertEqual(caught.exception.code, "invalid_target")

    def test_the_owner_cannot_approve_their_own_objective(self):
        objective = create_objective(
            self.db, user_id=self.owner.id, mode="super_agent", goal="research", now=NOW
        )
        self.db.commit()
        with self.assertRaises(ObjectiveError) as caught:
            approve_objective(self.db, objective, approver_id=self.owner.id, now=NOW)
        self.assertEqual(caught.exception.code, "self_approval")

    def test_a_second_person_can_approve_and_it_is_recorded(self):
        objective = create_objective(
            self.db, user_id=self.owner.id, mode="super_agent", goal="research", now=NOW
        )
        self.db.commit()
        approve_objective(self.db, objective, approver_id=self.approver.id, now=NOW)
        self.db.commit()
        self.assertEqual(objective.status, ObjectiveStatus.APPROVED.value)
        self.assertEqual(objective.approved_by, self.approver.id)
        self.assertEqual(objective.approved_at, NOW)

    def test_a_cancelled_objective_cannot_be_approved(self):
        objective = create_objective(
            self.db, user_id=self.owner.id, mode="super_agent", goal="research", now=NOW
        )
        self.db.commit()
        cancel_objective(self.db, objective, actor_id=self.owner.id, now=NOW)
        self.db.commit()
        with self.assertRaises(ObjectiveError) as caught:
            approve_objective(self.db, objective, approver_id=self.approver.id, now=NOW)
        self.assertEqual(caught.exception.code, "cancelled")

    def test_an_empty_goal_is_refused(self):
        with self.assertRaises(ObjectiveError) as caught:
            create_objective(self.db, user_id=self.owner.id, mode="super_agent", goal="   ", now=NOW)
        self.assertEqual(caught.exception.code, "empty_goal")

    def test_approval_never_implies_execution(self):
        objective = create_objective(
            self.db, user_id=self.owner.id, mode="super_agent", goal="research", now=NOW
        )
        self.db.commit()
        approve_objective(self.db, objective, approver_id=self.approver.id, now=NOW)
        self.db.commit()
        stored = self.db.get(SuperAgentObjective, objective.id)
        assert stored is not None
        self.assertEqual(stored.evidence["executor"], "none")
        self.assertIn("No autonomous executor", stored.evidence["executor_note"])
