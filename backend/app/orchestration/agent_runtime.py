"""The agent runtime: bounded, audited execution of an agent's proposed steps.

An agent never calls a broker. A task is a list of *proposals*; the runtime asks
the policy layer whether each one is within the agent's grant, records the
verdict, and stops at the first refusal. The only thing a step can produce is a
proposal waiting for a human, so there is no code path from here to an order.

The pipeline is the one the Mother Brain contract names, restricted to what an
agent is allowed to do:

    REQUEST -> PLAN -> AUTHORIZE -> ENFORCE -> EXECUTE -> OBSERVE -> EVALUATE -> REPORT

What the runtime guarantees:

* **Bounded.** The step count, the wall clock (the policy's timeout) and the
  retry count are all capped before the first step runs.
* **Fail closed.** A refusal, a timeout, a cancellation or an exception ends the
  task. Nothing after a refusal is attempted.
* **Audited.** Each verdict comes from ``agent_policy.enforce``, which writes to
  the audit log; the runtime adds the task lifecycle around it.
* **Durable.** The run and every step outcome are stored in ``agent_task_runs``,
  so a crash after the task started still leaves a record.
* **Isolated.** One task's failure is recorded and returned; it never escapes as
  an exception to the caller and never touches another task's state.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.database import SessionLocal
from app.enums import AuditOutcome
from app.models import AgentTaskRun
from app.orchestration import agent_policy
from app.orchestration.agent_policy import AgentPolicy, Proposal, Tool, Verdict
from app.provenance.contracts import DataCategory
from app.security.audit import record_audit

logger = logging.getLogger(__name__)

#: Hard ceiling on steps per task, whatever a caller asks for.
MAX_STEPS = 12


class TaskStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    AWAITING_APPROVAL = "awaiting_approval"
    REFUSED = "refused"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"
    FAILED = "failed"
    REJECTED = "rejected"


class StepOutcome(StrEnum):
    PROPOSED = "proposed"
    REFUSED = "refused"
    ERROR = "error"
    SKIPPED = "skipped"


class TransientExecutionError(RuntimeError):
    """An executor failure that is safe to retry. A refusal is never retryable."""


@dataclass(frozen=True)
class TaskStep:
    tool: Tool
    symbol: str
    rationale: str
    dataset: DataCategory | None = None
    notional: Decimal | None = None


@dataclass(frozen=True)
class AgentTask:
    agent_id: str
    objective: str
    steps: tuple[TaskStep, ...]
    actor_user_id: int | None = None
    task_key: str = field(default_factory=lambda: uuid.uuid4().hex)
    correlation_id: str | None = None

    def __post_init__(self) -> None:
        if not self.objective.strip():
            raise ValueError("a task needs an objective; an unrecorded task cannot be audited")


@dataclass
class StepRecord:
    index: int
    tool: str
    symbol: str
    outcome: StepOutcome
    reason: str
    code: str | None = None
    attempts: int = 1

    def as_dict(self) -> dict[str, object]:
        return {
            "index": self.index,
            "tool": self.tool,
            "symbol": self.symbol,
            "outcome": self.outcome.value,
            "reason": self.reason,
            "code": self.code,
            "attempts": self.attempts,
        }


@dataclass
class TaskReport:
    task_key: str
    agent_id: str
    objective: str
    status: TaskStatus
    steps: list[StepRecord]
    started_at: datetime
    finished_at: datetime
    error: str | None = None
    note: str = ""
    correlation_id: str | None = None

    @property
    def executed(self) -> bool:
        """Always false. A proposal is not a trade."""

        return False

    @property
    def pending_approvals(self) -> int:
        return sum(1 for step in self.steps if step.outcome is StepOutcome.PROPOSED)

    def as_dict(self) -> dict[str, object]:
        return {
            "task_key": self.task_key,
            "correlation_id": self.correlation_id,
            "agent_id": self.agent_id,
            "objective": self.objective,
            "status": self.status.value,
            "steps": [step.as_dict() for step in self.steps],
            "pending_approvals": self.pending_approvals,
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "duration_ms": int((self.finished_at - self.started_at).total_seconds() * 1000),
            "error": self.error,
            "executed": self.executed,
            "note": self.note,
        }


#: An executor receives an authorized proposal and does whatever a proposal is
#: allowed to do. The default records nothing beyond the audit trail.
Executor = Callable[[Proposal], None]


def _default_executor(proposal: Proposal) -> None:
    return None


class AgentRuntime:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] = SessionLocal,
        executor: Executor = _default_executor,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._sessions = session_factory
        self._execute = executor
        self._clock = clock

    def run(
        self,
        task: AgentTask,
        *,
        cancel: Callable[[], bool] | None = None,
    ) -> TaskReport:
        """Run one task. Never raises: every failure becomes a report."""

        started = self._clock()
        policy = agent_policy.policy_for(task.agent_id)
        if policy is None:
            return TaskReport(
                task_key=task.task_key,
                agent_id=task.agent_id,
                objective=task.objective,
                status=TaskStatus.REJECTED,
                steps=[],
                started_at=started,
                finished_at=self._clock(),
                error=f"unknown agent: {task.agent_id}",
                note="No policy exists for this agent, so no step was attempted.",
                correlation_id=task.correlation_id,
            )
        if not task.steps:
            return TaskReport(
                task_key=task.task_key,
                agent_id=task.agent_id,
                objective=task.objective,
                status=TaskStatus.REJECTED,
                steps=[],
                started_at=started,
                finished_at=self._clock(),
                error="a task needs at least one step",
                note="An empty task proves nothing, so it is not run.",
                correlation_id=task.correlation_id,
            )
        if len(task.steps) > MAX_STEPS:
            return TaskReport(
                task_key=task.task_key,
                agent_id=task.agent_id,
                objective=task.objective,
                status=TaskStatus.REJECTED,
                steps=[],
                started_at=started,
                finished_at=self._clock(),
                error=f"{len(task.steps)} steps requested, the ceiling is {MAX_STEPS}",
                note="The task was refused before the first step.",
                correlation_id=task.correlation_id,
            )

        with self._sessions() as db:
            record = self._open(db, task, policy, started)
            report = self._walk(db, task, policy, started, cancel)
            self._close(db, record, report)
        return report

    def _walk(
        self,
        db: Session,
        task: AgentTask,
        policy: AgentPolicy,
        started: datetime,
        cancel: Callable[[], bool] | None,
    ) -> TaskReport:
        deadline = started + timedelta(seconds=policy.timeout_seconds)
        steps: list[StepRecord] = []
        status = TaskStatus.COMPLETED
        error: str | None = None

        for index, step in enumerate(task.steps):
            if cancel is not None and cancel():
                status = TaskStatus.CANCELLED
                error = "cancelled before this step"
                steps.append(StepRecord(index, step.tool.value, step.symbol, StepOutcome.SKIPPED, error))
                break
            if self._clock() >= deadline:
                status = TaskStatus.TIMED_OUT
                error = f"the {policy.timeout_seconds}s budget ran out"
                steps.append(StepRecord(index, step.tool.value, step.symbol, StepOutcome.SKIPPED, error))
                break

            proposal = Proposal(
                agent_id=task.agent_id,
                tool=step.tool,
                symbol=step.symbol,
                rationale=step.rationale,
                dataset=step.dataset,
                notional=step.notional,
            )
            verdict = agent_policy.enforce(policy, proposal, db=db, actor_user_id=task.actor_user_id)
            if not verdict.allowed:
                steps.append(self._from_verdict(index, step, verdict, StepOutcome.REFUSED))
                status = TaskStatus.REFUSED
                error = verdict.reason
                break

            record, failure = self._attempt(policy, proposal)
            if record is not None:
                record.index = index
                steps.append(record)
                continue
            steps.append(StepRecord(index, step.tool.value, step.symbol, StepOutcome.ERROR, failure or ""))
            status = TaskStatus.FAILED
            error = failure
            break

        if status is TaskStatus.COMPLETED and any(step.outcome is StepOutcome.PROPOSED for step in steps):
            status = TaskStatus.AWAITING_APPROVAL
        return TaskReport(
            task_key=task.task_key,
            agent_id=task.agent_id,
            objective=task.objective,
            status=status,
            steps=steps,
            started_at=started,
            finished_at=self._clock(),
            error=error,
            note=_NOTE[status],
            correlation_id=task.correlation_id,
        )

    def _attempt(self, policy: AgentPolicy, proposal: Proposal) -> tuple[StepRecord | None, str | None]:
        """Execute one authorized step, retrying only transient failures."""

        attempts = 0
        while attempts <= policy.retry_limit:
            attempts += 1
            try:
                self._execute(proposal)
            except TransientExecutionError as reason:
                if attempts > policy.retry_limit:
                    return None, f"after {attempts} attempts: {reason}"
                continue
            except Exception as reason:  # noqa: BLE001 - isolation: one step cannot stop the task
                logger.exception("Agent step failed for %s", policy.agent_id)
                return None, f"{type(reason).__name__}: {reason}"
            return (
                StepRecord(
                    index=-1,
                    tool=proposal.tool.value,
                    symbol=proposal.symbol,
                    outcome=StepOutcome.PROPOSED,
                    reason="authorized and recorded as a proposal; a human must approve it",
                    attempts=attempts,
                ),
                None,
            )
        return None, "retries exhausted"

    @staticmethod
    def _from_verdict(index: int, step: TaskStep, verdict: Verdict, outcome: StepOutcome) -> StepRecord:
        return StepRecord(
            index=index,
            tool=step.tool.value,
            symbol=step.symbol,
            outcome=outcome,
            reason=verdict.reason,
            code=None if verdict.code is None else verdict.code.value,
        )

    def _open(self, db: Session, task: AgentTask, policy: AgentPolicy, started: datetime) -> AgentTaskRun:
        record = AgentTaskRun(
            task_key=task.task_key,
            correlation_id=task.correlation_id,
            user_id=task.actor_user_id,
            agent_id=task.agent_id,
            objective=task.objective,
            status=TaskStatus.RUNNING.value,
            step_count=len(task.steps),
            steps=[],
            started_at=started,
            finished_at=None,
            error=None,
            note="",
        )
        db.add(record)
        db.commit()
        record_audit(
            action="agent.task.started",
            actor_user_id=task.actor_user_id,
            resource_type="agent",
            resource_id=task.agent_id,
            detail={
                "task_key": task.task_key,
                "correlation_id": task.correlation_id,
                "objective": task.objective,
                "steps": len(task.steps),
                "timeout_seconds": policy.timeout_seconds,
            },
            db=db,
        )
        return record

    def _close(self, db: Session, record: AgentTaskRun, report: TaskReport) -> None:
        record.status = report.status.value
        record.steps = [step.as_dict() for step in report.steps]
        record.finished_at = report.finished_at
        record.error = report.error
        record.note = report.note
        try:
            db.commit()
        except Exception:  # pragma: no cover - defensive
            logger.exception("Could not persist the outcome of task %s", report.task_key)
            db.rollback()
        record_audit(
            action=f"agent.task.{report.status.value}",
            actor_user_id=record.user_id,
            resource_type="agent",
            resource_id=report.agent_id,
            outcome=(
                AuditOutcome.SUCCESS
                if report.status in {TaskStatus.COMPLETED, TaskStatus.AWAITING_APPROVAL}
                else AuditOutcome.DENIED
            ),
            detail={
                "task_key": report.task_key,
                "correlation_id": report.correlation_id,
                "steps": len(report.steps),
                "pending_approvals": report.pending_approvals,
                "error": report.error,
            },
            db=db,
        )


_NOTE = {
    TaskStatus.COMPLETED: "Every step was within the grant. Nothing was executed.",
    TaskStatus.AWAITING_APPROVAL: (
        "The proposals are recorded and wait for a human. Execution stays off until then."
    ),
    TaskStatus.REFUSED: "A step was outside the agent's grant, so the task stopped there.",
    TaskStatus.TIMED_OUT: "The task stopped when its time budget ran out.",
    TaskStatus.CANCELLED: "The task was cancelled.",
    TaskStatus.FAILED: "A step failed and the task stopped.",
    TaskStatus.REJECTED: "The task was refused before it started.",
    TaskStatus.RUNNING: "The task has not finished.",
}


def recent_runs(
    db: Session,
    *,
    user_id: int,
    limit: int = 20,
    status: TaskStatus | None = None,
) -> Sequence[AgentTaskRun]:
    """Return only task history owned by the requesting user."""

    query = (
        select(AgentTaskRun)
        .where(AgentTaskRun.user_id == user_id)
        .order_by(AgentTaskRun.started_at.desc())
        .limit(limit)
    )
    if status is not None:
        query = query.where(AgentTaskRun.status == status.value)
    return db.scalars(query).all()
