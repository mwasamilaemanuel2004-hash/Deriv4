"""Execution slots: the hourly cap as a unique constraint, not a race.

Revision ID: 0024
Revises: 0023
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "execution_slots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("slot_no", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.Integer(), sa.ForeignKey("orders.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "window_start", "slot_no", name="uq_execution_slots_slot"),
    )
    op.create_index("ix_execution_slots_user_id", "execution_slots", ["user_id"])
    op.create_index("ix_execution_slots_window_start", "execution_slots", ["window_start"])


def downgrade() -> None:
    op.drop_index("ix_execution_slots_window_start", table_name="execution_slots")
    op.drop_index("ix_execution_slots_user_id", table_name="execution_slots")
    op.drop_table("execution_slots")
