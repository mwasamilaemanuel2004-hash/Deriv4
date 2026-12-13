"""autonomous operations, research intelligence and governance

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-13

Additive only. The three new columns on ``automation_jobs`` carry server
defaults, so existing rows stay valid and the downgrade can drop them together
with the seven new tables without touching recorded data.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = (
    "system_flags",
    "execution_mode_events",
    "execution_authorizations",
    "incidents",
    "drift_observations",
    "strategy_champions",
    "strategy_evaluations",
    "research_tasks",
)


def upgrade() -> None:
    op.add_column("automation_jobs", sa.Column("priority", sa.Integer(), nullable=False, server_default="100"))
    op.add_column("automation_jobs", sa.Column("claimed_by", sa.String(length=64), nullable=True))
    op.add_column("automation_jobs", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_automation_jobs_priority", "automation_jobs", ["priority"])

    op.create_table(
        "research_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(length=160), nullable=False),
        sa.Column("kind", sa.String(length=48), nullable=False),
        sa.Column("division", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=48), nullable=False, server_default=""),
        sa.Column("strategy", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="proposed"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("reason", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("job_name", sa.String(length=96), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("key", name="uq_research_tasks_key"),
    )
    op.create_index("ix_research_tasks_kind", "research_tasks", ["kind"])
    op.create_index("ix_research_tasks_division", "research_tasks", ["division"])
    op.create_index("ix_research_tasks_status_created", "research_tasks", ["status", "created_at"])

    op.create_table(
        "strategy_evaluations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("strategy_key", sa.String(length=64), nullable=False),
        sa.Column("fingerprint", sa.String(length=32), nullable=False),
        sa.Column("division", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=48), nullable=False),
        sa.Column("dataset_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("dataset_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("sample_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="rejected"),
        sa.Column("in_sample_return", sa.Float(), nullable=True),
        sa.Column("out_of_sample_return", sa.Float(), nullable=True),
        sa.Column("walk_forward_positive", sa.Float(), nullable=True),
        sa.Column("trades", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("gates", sa.JSON(), nullable=False),
        sa.Column("reasons", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_strategy_evaluations_strategy_key", "strategy_evaluations", ["strategy_key"])
    op.create_index(
        "ix_strategy_evaluations_key_created", "strategy_evaluations", ["strategy_key", "created_at"]
    )
    op.create_index(
        "ix_strategy_evaluations_division_symbol", "strategy_evaluations", ["division", "symbol"]
    )

    op.create_table(
        "strategy_champions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("division", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=48), nullable=False),
        sa.Column("strategy_key", sa.String(length=64), nullable=False),
        sa.Column("fingerprint", sa.String(length=32), nullable=False),
        sa.Column(
            "evaluation_id",
            sa.Integer(),
            sa.ForeignKey("strategy_evaluations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="champion"),
        sa.Column("out_of_sample_return", sa.Float(), nullable=True),
        sa.Column("promoted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("promoted_by", sa.String(length=64), nullable=False, server_default="intelligence.champion"),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("division", "symbol", name="uq_strategy_champions_scope"),
    )
    op.create_index("ix_strategy_champions_status", "strategy_champions", ["status"])

    op.create_table(
        "drift_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("division", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=48), nullable=False),
        sa.Column("strategy_key", sa.String(length=64), nullable=False),
        sa.Column("metric", sa.String(length=32), nullable=False, server_default="return"),
        sa.Column("baseline", sa.Float(), nullable=True),
        sa.Column("observed", sa.Float(), nullable=True),
        sa.Column("delta", sa.Float(), nullable=True),
        sa.Column("threshold", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("verdict", sa.String(length=16), nullable=False, server_default="insufficient"),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_drift_observations_scope_created", "drift_observations", ["division", "symbol", "created_at"]
    )

    op.create_table(
        "incidents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(length=160), nullable=False),
        sa.Column("source", sa.String(length=48), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="warning"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="open"),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_by", sa.String(length=96), nullable=True),
        sa.UniqueConstraint("key", name="uq_incidents_key"),
    )
    op.create_index("ix_incidents_status_opened", "incidents", ["status", "opened_at"])

    op.create_table(
        "execution_authorizations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("scope", sa.String(length=96), nullable=False, server_default="global"),
        sa.Column("granted_by", sa.String(length=96), nullable=False),
        sa.Column("reason", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_execution_authorizations_mode_expires", "execution_authorizations", ["mode", "expires_at"]
    )

    op.create_table(
        "execution_mode_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("previous_mode", sa.String(length=16), nullable=True),
        sa.Column("actor", sa.String(length=96), nullable=False),
        sa.Column("allowed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("reason", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_execution_mode_events_created", "execution_mode_events", ["created_at"])

    op.create_table(
        "system_flags",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(length=48), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=96), nullable=False, server_default="system"),
        sa.UniqueConstraint("key"),
    )
    op.create_index("ix_system_flags_key", "system_flags", ["key"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_system_flags_key", table_name="system_flags")
    op.drop_table("system_flags")
    op.drop_index("ix_execution_mode_events_created", table_name="execution_mode_events")
    op.drop_table("execution_mode_events")
    op.drop_index("ix_execution_authorizations_mode_expires", table_name="execution_authorizations")
    op.drop_table("execution_authorizations")
    op.drop_index("ix_incidents_status_opened", table_name="incidents")
    op.drop_table("incidents")
    op.drop_index("ix_drift_observations_scope_created", table_name="drift_observations")
    op.drop_table("drift_observations")
    op.drop_index("ix_strategy_champions_status", table_name="strategy_champions")
    op.drop_table("strategy_champions")
    op.drop_index("ix_strategy_evaluations_division_symbol", table_name="strategy_evaluations")
    op.drop_index("ix_strategy_evaluations_key_created", table_name="strategy_evaluations")
    op.drop_index("ix_strategy_evaluations_strategy_key", table_name="strategy_evaluations")
    op.drop_table("strategy_evaluations")
    op.drop_index("ix_research_tasks_status_created", table_name="research_tasks")
    op.drop_index("ix_research_tasks_division", table_name="research_tasks")
    op.drop_index("ix_research_tasks_kind", table_name="research_tasks")
    op.drop_table("research_tasks")
    op.drop_index("ix_automation_jobs_priority", table_name="automation_jobs")
    op.drop_column("automation_jobs", "lease_expires_at")
    op.drop_column("automation_jobs", "claimed_by")
    op.drop_column("automation_jobs", "priority")
