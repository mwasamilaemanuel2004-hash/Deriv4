"""The agent runtime: bounds, refusals, cancellation and the absence of execution.

Every test here drives the real policy layer and a real database. The clock is
injected so a timeout is deterministic, and the executor is a plain function so
a retry is counted rather than guessed.
"""

from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import support  # noqa: F401

from sqlalchemy import select

from app.database import SessionLocal
from app.models import AgentTaskRun, AuditEvent, Order
from app.orchestration import agent_runtime
from app.orchestration.agent_policy import Tool
from app.orchestration.agent_runtime import (
    AgentRuntime,
    AgentTask,
    StepOutcome,
    TaskStatus,
    TaskStep,
    TransientExecutionError,
)
from app.provenance.contracts import DataCategory

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


def strategy_task(agent_id: str = "market_expert", steps: int = 1) -> AgentTask:
    return AgentTask(
        agent_id=agent_id,
        objective="Review R_100 and propose a strategy",
        steps=tuple(
            TaskStep(
                tool=Tool.PROPOSE_STRATEGY,
                symbol="R_100",
                rationale="volatility is inside its normal band",
                dataset=DataCategory.OHLCV,
            )
            for _ in range(steps)
        ),
    )


class HappyPathTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_an_allowed_proposal_waits_for_a_human_and_executes_nothing(self) -> None:
        report = AgentRuntime().run(strategy_task())

        self.assertEqual(report.status, TaskStatus.AWAITING_APPROVAL)
        self.assertEqual(report.pending_approvals, 1)
        self.assertFalse(report.executed)
        self.assertEqual(report.steps[0].outcome, StepOutcome.PROPOSED)
        with SessionLocal() as session:
            self.assertEqual(session.scalars(select(Order)).all(), [])

    def test_the_run_is_persisted_before_and_after_the_steps(self) -> None:
        report = AgentRuntime().run(strategy_task(steps=2))

        with SessionLocal() as session:
            record = session.scalar(select(AgentTaskRun).where(AgentTaskRun.task_key == report.task_key))
        assert record is not None
        self.assertEqual(record.status, TaskStatus.AWAITING_APPROVAL.value)
        self.assertEqual(record.step_count, 2)
        self.assertEqual(len(record.steps), 2)
        self.assertIsNotNone(record.finished_at)
        self.assertEqual(record.objective, "Review R_100 and propose a strategy")

    def test_the_lifecycle_is_audited(self) -> None:
        report = AgentRuntime().run(strategy_task())

        with SessionLocal() as session:
            actions = {event.action for event in session.scalars(select(AuditEvent)).all()}
        self.assertIn("agent.task.started", actions)
        self.assertIn("agent.task.awaiting_approval", actions)
        self.assertIn("agent.proposal.accepted", actions)
        self.assertEqual(report.task_key.count("-"), 0)

    def test_the_executor_sees_one_authorized_proposal(self) -> None:
        seen: list[str] = []
        AgentRuntime(executor=lambda proposal: seen.append(proposal.symbol)).run(strategy_task())
        self.assertEqual(seen, ["R_100"])


class RefusalTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_an_agent_cannot_use_a_tool_it_was_not_granted(self) -> None:
        task = AgentTask(
            agent_id="buddy",
            objective="Place an order",
            steps=(TaskStep(tool=Tool.PROPOSE_ORDER, symbol="R_100", rationale="looks good"),),
        )
        report = AgentRuntime().run(task)

        self.assertEqual(report.status, TaskStatus.REFUSED)
        self.assertEqual(report.steps[0].code, "tool_not_granted")
        self.assertEqual(report.pending_approvals, 0)
        self.assertFalse(report.executed)

    def test_a_denied_step_stops_the_task(self) -> None:
        task = AgentTask(
            agent_id="buddy",
            objective="Read, then propose",
            steps=(
                TaskStep(
                    tool=Tool.READ_MARKET_DATA,
                    symbol="R_100",
                    rationale="need the quote",
                    dataset=DataCategory.QUOTE,
                ),
                TaskStep(tool=Tool.PROPOSE_ORDER, symbol="R_100", rationale="then trade"),
            ),
        )
        report = AgentRuntime().run(task)

        self.assertEqual(report.status, TaskStatus.REFUSED)
        self.assertEqual(len(report.steps), 2)
        self.assertEqual(report.steps[0].outcome, StepOutcome.PROPOSED)
        self.assertEqual(report.steps[1].outcome, StepOutcome.REFUSED)

    def test_a_notional_proposal_is_refused_because_sizing_belongs_to_risk(self) -> None:
        task = AgentTask(
            agent_id="execution_supervisor",
            objective="Size and propose",
            steps=(
                TaskStep(
                    tool=Tool.PROPOSE_ORDER,
                    symbol="R_100",
                    rationale="momentum",
                    notional=Decimal("25"),
                ),
            ),
        )
        report = AgentRuntime().run(task)

        self.assertEqual(report.status, TaskStatus.REFUSED)
        self.assertEqual(report.steps[0].code, "size_not_allowed")

    def test_a_dataset_outside_the_grant_is_refused(self) -> None:
        task = AgentTask(
            agent_id="market_expert",
            objective="Read volatility",
            steps=(
                TaskStep(
                    tool=Tool.READ_MARKET_DATA,
                    symbol="R_100",
                    rationale="vol study",
                    dataset=DataCategory.VOLATILITY,
                ),
            ),
        )
        report = AgentRuntime().run(task)
        self.assertEqual(report.status, TaskStatus.REFUSED)
        self.assertEqual(report.steps[0].code, "dataset_not_granted")

    def test_an_unknown_agent_is_rejected_without_touching_the_database(self) -> None:
        report = AgentRuntime().run(
            AgentTask(
                agent_id="intruder",
                objective="Do something",
                steps=(TaskStep(tool=Tool.READ_MARKET_DATA, symbol="R_100", rationale="x"),),
            )
        )
        self.assertEqual(report.status, TaskStatus.REJECTED)
        self.assertIn("unknown agent", report.error or "")
        with SessionLocal() as session:
            self.assertIsNone(session.scalar(select(AgentTaskRun)))

    def test_an_empty_task_is_rejected(self) -> None:
        report = AgentRuntime().run(AgentTask(agent_id="buddy", objective="Nothing", steps=()))
        self.assertEqual(report.status, TaskStatus.REJECTED)

    def test_a_task_over_the_step_ceiling_is_rejected(self) -> None:
        report = AgentRuntime().run(strategy_task(steps=agent_runtime.MAX_STEPS + 1))
        self.assertEqual(report.status, TaskStatus.REJECTED)
        self.assertIn("ceiling", report.error or "")

    def test_an_objective_is_mandatory(self) -> None:
        with self.assertRaises(ValueError):
            AgentTask(agent_id="buddy", objective="   ", steps=())


class BoundTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_a_clock_past_the_deadline_times_the_task_out(self) -> None:
        moments = iter([NOW, NOW + timedelta(seconds=10_000)])

        def clock() -> datetime:
            return next(moments, NOW + timedelta(seconds=10_000))

        report = AgentRuntime(clock=clock).run(strategy_task())
        self.assertEqual(report.status, TaskStatus.TIMED_OUT)
        self.assertEqual(report.steps[0].outcome, StepOutcome.SKIPPED)
        self.assertIn("budget", report.note)

    def test_a_cancelled_task_stops_before_the_next_step(self) -> None:
        calls = {"count": 0}

        def cancel() -> bool:
            calls["count"] += 1
            return calls["count"] > 1

        report = AgentRuntime().run(strategy_task(steps=3), cancel=cancel)
        self.assertEqual(report.status, TaskStatus.CANCELLED)
        self.assertEqual(len(report.steps), 2)
        self.assertEqual(report.steps[1].outcome, StepOutcome.SKIPPED)

    def test_a_transient_failure_is_retried_within_the_policy_limit(self) -> None:
        attempts = {"count": 0}

        def flaky(_proposal: object) -> None:
            attempts["count"] += 1
            if attempts["count"] < 2:
                raise TransientExecutionError("provider timed out")

        report = AgentRuntime(executor=flaky).run(strategy_task())
        self.assertEqual(report.status, TaskStatus.AWAITING_APPROVAL)
        self.assertEqual(report.steps[0].attempts, 2)

    def test_a_persistent_failure_ends_the_task_as_failed(self) -> None:
        def broken(_proposal: object) -> None:
            raise TransientExecutionError("provider is down")

        report = AgentRuntime(executor=broken).run(strategy_task())
        self.assertEqual(report.status, TaskStatus.FAILED)
        self.assertEqual(report.steps[0].outcome, StepOutcome.ERROR)
        self.assertIn("attempts", report.steps[0].reason)

    def test_an_unexpected_exception_is_isolated_and_recorded(self) -> None:
        def explode(_proposal: object) -> None:
            raise KeyError("unexpected shape")

        report = AgentRuntime(executor=explode).run(strategy_task())
        self.assertEqual(report.status, TaskStatus.FAILED)
        self.assertIn("KeyError", report.error or "")

    def test_a_refusal_is_never_retried(self) -> None:
        attempts = {"count": 0}

        def counting(_proposal: object) -> None:
            attempts["count"] += 1

        task = AgentTask(
            agent_id="buddy",
            objective="Place an order",
            steps=(TaskStep(tool=Tool.PROPOSE_ORDER, symbol="R_100", rationale="x"),),
        )
        report = AgentRuntime(executor=counting).run(task)
        self.assertEqual(report.status, TaskStatus.REFUSED)
        self.assertEqual(attempts["count"], 0)


class ListingTests(unittest.TestCase):
    def setUp(self) -> None:
        support.fresh_database()

    def test_recent_runs_are_newest_first_and_filterable(self) -> None:
        AgentRuntime().run(strategy_task())
        AgentRuntime().run(
            AgentTask(
                agent_id="buddy",
                objective="Place an order",
                steps=(TaskStep(tool=Tool.PROPOSE_ORDER, symbol="R_100", rationale="x"),),
            )
        )
        with SessionLocal() as session:
            everything = agent_runtime.recent_runs(session)
            refused = agent_runtime.recent_runs(session, status=agent_runtime.TaskStatus.REFUSED)
        self.assertEqual(len(everything), 2)
        self.assertEqual(len(refused), 1)
        self.assertEqual(refused[0].status, TaskStatus.REFUSED.value)
