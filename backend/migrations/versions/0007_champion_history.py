"""champion decision history

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-13

Additive only: one new table. Existing champion rows stay valid, and the
downgrade drops the history table without touching ``strategy_champions`` or
``strategy_evaluations``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "strategy_champion_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "champion_id",
            sa.Integer(),
            sa.ForeignKey("strategy_champions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("division", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=48), nullable=False),
        sa.Column("strategy_key", sa.String(length=64), nullable=False),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("actor", sa.String(length=96), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_strategy_champion_events_scope_created",
        "strategy_champion_events",
        ["division", "symbol", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_strategy_champion_events_scope_created", table_name="strategy_champion_events")
    op.drop_table("strategy_champion_events")
