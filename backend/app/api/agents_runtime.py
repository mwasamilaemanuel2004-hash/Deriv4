"""Agent runtime API: run a bounded task, then read what happened.

The route accepts a list of proposed steps and runs them through the policy
layer. It cannot execute anything: the most a step can become is a proposal that
waits for a human, and the response says so in ``executed`` and ``note``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AgentTaskRun, User
from app.orchestration import agent_runtime
from app.orchestration.agent_policy import Tool
from app.provenance.contracts import DataCategory
from app.security.rbac import require_permission

router = APIRouter(prefix="/api/agents", tags=["agents"])

Reader = Annotated[User, Depends(require_permission("agents.read"))]
Writer = Annotated[User, Depends(require_permission("agents.write"))]
Db = Annotated[Session, Depends(get_db)]


class StepIn(BaseModel):
    tool: Tool
    symbol: str = Field(min_length=1, max_length=32)
    rationale: str = Field(default="", max_length=2000)
    dataset: DataCategory | None = None
    notional: Decimal | None = None


class TaskIn(BaseModel):
    agent_id: str = Field(min_length=1, max_length=64)
    objective: str = Field(min_length=1, max_length=2000)
    steps: list[StepIn] = Field(min_length=1, max_length=agent_runtime.MAX_STEPS)


class RunOut(BaseModel):
    task_key: str
    correlation_id: str | None
    agent_id: str
    objective: str
    status: str
    step_count: int
    steps: list[dict[str, object]]
    error: str | None
    note: str
    started_at: str | None
    finished_at: str | None

    @classmethod
    def of(cls, record: AgentTaskRun) -> RunOut:
        return cls(
            task_key=record.task_key,
            correlation_id=record.correlation_id,
            agent_id=record.agent_id,
            objective=record.objective,
            status=record.status,
            step_count=record.step_count,
            steps=list(record.steps or []),
            error=record.error,
            note=record.note,
            started_at=None if record.started_at is None else record.started_at.isoformat(),
            finished_at=None if record.finished_at is None else record.finished_at.isoformat(),
        )


@router.post("/tasks", status_code=201)
def run_task(payload: TaskIn, user: Writer) -> dict[str, object]:
    task = agent_runtime.AgentTask(
        agent_id=payload.agent_id,
        objective=payload.objective,
        steps=tuple(
            agent_runtime.TaskStep(
                tool=step.tool,
                symbol=step.symbol,
                rationale=step.rationale,
                dataset=step.dataset,
                notional=step.notional,
            )
            for step in payload.steps
        ),
        actor_user_id=user.id,
    )
    report = agent_runtime.AgentRuntime().run(task)
    return report.as_dict()


@router.get("/tasks", response_model=list[RunOut])
def list_tasks(
    user: Reader,
    db: Db,
    status: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
) -> list[RunOut]:
    if status is not None and status not in {member.value for member in agent_runtime.TaskStatus}:
        raise HTTPException(status_code=422, detail=f"unknown status: {status}")
    wanted = None if status is None else agent_runtime.TaskStatus(status)
    return [
        RunOut.of(record)
        for record in agent_runtime.recent_runs(
            db,
            user_id=user.id,
            limit=limit,
            status=wanted,
        )
    ]


@router.get("/tasks/{task_key}", response_model=RunOut)
def get_task(task_key: str, user: Reader, db: Db) -> RunOut:
    record = (
        db.query(AgentTaskRun)
        .filter(
            AgentTaskRun.task_key == task_key,
            AgentTaskRun.user_id == user.id,
        )
        .one_or_none()
    )
    if record is None:
        raise HTTPException(status_code=404, detail=f"unknown task: {task_key}")
    return RunOut.of(record)
