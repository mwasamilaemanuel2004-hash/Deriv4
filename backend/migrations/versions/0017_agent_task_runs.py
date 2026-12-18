"""Agent task runs

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-16

Adds the durable record of a bounded agent task: the objective, the status, and
one entry per step with its verdict. Nothing in the table can hold an execution
because an agent never executes.

The downgrade drops the table. Existing audit events remain, so the history of
what an agent proposed survives the rollback even though the task rows do not.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_task_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("task_key", sa.String(length=64), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("agent_id", sa.String(length=64), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("step_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_agent_task_runs_task_key", "agent_task_runs", ["task_key"], unique=True)
    op.create_index("ix_agent_task_runs_user_id", "agent_task_runs", ["user_id"])
    op.create_index("ix_agent_task_runs_agent_id", "agent_task_runs", ["agent_id"])
    op.create_index("ix_agent_task_runs_status", "agent_task_runs", ["status"])
    op.create_index(
        "ix_agent_task_runs_agent_started", "agent_task_runs", ["agent_id", "started_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_agent_task_runs_agent_started", table_name="agent_task_runs")
    op.drop_index("ix_agent_task_runs_status", table_name="agent_task_runs")
    op.drop_index("ix_agent_task_runs_agent_id", table_name="agent_task_runs")
    op.drop_index("ix_agent_task_runs_user_id", table_name="agent_task_runs")
    op.drop_index("ix_agent_task_runs_task_key", table_name="agent_task_runs")
    op.drop_table("agent_task_runs")
