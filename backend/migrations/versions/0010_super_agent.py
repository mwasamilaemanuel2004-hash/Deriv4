"""super agent entitlements and objectives

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-16

Two new tables, nothing altered.

``super_agent_entitlements`` records what a token level may use Super Agent for.
It carries no financial permission: ``trade.write`` and ``trade.live`` stay with
roles and the execution authorization table.

``super_agent_objectives`` records an objective, its plan, its feasibility figure
and its approval state. The approval columns are nullable because an objective
starts unapproved, and a status of ``approved`` records who authorised it rather
than claiming that anything ran.

The downgrade drops both tables. They hold no data any earlier revision reads, so
the rollback loses Super Agent records and nothing else.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "super_agent_entitlements",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_level", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("opt_in_modes", sa.JSON(), nullable=False),
        sa.Column("bot_ids", sa.JSON(), nullable=False),
        sa.Column("max_objectives_per_day", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("max_bot_reviews_per_hour", sa.Integer(), nullable=False, server_default="20"),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "granted_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.Text(), nullable=False, server_default=""),
    )
    op.create_index("ix_super_agent_entitlements_user_id", "super_agent_entitlements", ["user_id"])
    op.create_index(
        "ix_super_agent_entitlements_user", "super_agent_entitlements", ["user_id", "created_at"]
    )

    op.create_table(
        "super_agent_objectives",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mode", sa.String(length=24), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="planned"),
        sa.Column("financial_target", sa.JSON(), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("feasibility", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("approval_required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "approved_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_super_agent_objectives_user_id", "super_agent_objectives", ["user_id"])
    op.create_index(
        "ix_super_agent_objectives_user_created", "super_agent_objectives", ["user_id", "created_at"]
    )
    op.create_index("ix_super_agent_objectives_status", "super_agent_objectives", ["status"])


def downgrade() -> None:
    op.drop_index("ix_super_agent_objectives_status", table_name="super_agent_objectives")
    op.drop_index("ix_super_agent_objectives_user_created", table_name="super_agent_objectives")
    op.drop_index("ix_super_agent_objectives_user_id", table_name="super_agent_objectives")
    op.drop_table("super_agent_objectives")
    op.drop_index("ix_super_agent_entitlements_user", table_name="super_agent_entitlements")
    op.drop_index("ix_super_agent_entitlements_user_id", table_name="super_agent_entitlements")
    op.drop_table("super_agent_entitlements")
