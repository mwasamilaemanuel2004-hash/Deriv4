"""Live trading activation per account.

Revision ID: 0026
Revises: 0025
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "live_activations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("venue", sa.String(length=32), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False, server_default="live"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.String(length=200), nullable=False, server_default=""),
        sa.UniqueConstraint("user_id", "venue", "environment", name="uq_live_activation_owner"),
    )
    op.create_index("ix_live_activations_user_id", "live_activations", ["user_id"])
    op.create_index("ix_live_activations_venue", "live_activations", ["venue"])


def downgrade() -> None:
    op.drop_index("ix_live_activations_venue", table_name="live_activations")
    op.drop_index("ix_live_activations_user_id", table_name="live_activations")
    op.drop_table("live_activations")
