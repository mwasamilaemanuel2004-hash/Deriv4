"""Record when a risk approval was consumed, so one approval can never place two orders.

Revision ID: 0030
Revises: 0029
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("risk_decisions", sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("risk_decisions", sa.Column("consumed_order_id", sa.Integer(), nullable=True))
    op.create_index("ix_risk_decisions_consumed_at", "risk_decisions", ["consumed_at"])


def downgrade() -> None:
    op.drop_index("ix_risk_decisions_consumed_at", table_name="risk_decisions")
    op.drop_column("risk_decisions", "consumed_order_id")
    op.drop_column("risk_decisions", "consumed_at")
