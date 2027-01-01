"""Persist parent correlation IDs for coordinated agent tasks.

Revision ID: 0033
Revises: 0032

The nullable column preserves legacy task history while allowing new coordinated
tasks to be queried and traced independently of their opaque task keys.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033"
down_revision: str | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_task_runs",
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_agent_task_runs_correlation_id",
        "agent_task_runs",
        ["correlation_id"],
    )
    op.create_index(
        "ix_agent_task_runs_correlation_started",
        "agent_task_runs",
        ["correlation_id", "started_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_agent_task_runs_correlation_started", table_name="agent_task_runs")
    op.drop_index("ix_agent_task_runs_correlation_id", table_name="agent_task_runs")
    op.drop_column("agent_task_runs", "correlation_id")
