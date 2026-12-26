"""position horizon classification

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-16

The weekly cycle closes short-term positions and preserves long-term ones, so a
position needs a policy classification. It is deliberately *not* derived from
``opened_at``: age is not intent.

Existing rows are backfilled as ``unclassified``, which the shutdown never
closes. That is the safe direction: an operator classifies a position once,
and nothing is closed on the strength of a guess.

The downgrade drops the column; no earlier revision reads it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "positions",
        sa.Column("horizon", sa.String(length=16), nullable=False, server_default="unclassified"),
    )
    op.create_index("ix_positions_horizon", "positions", ["horizon"])


def downgrade() -> None:
    op.drop_index("ix_positions_horizon", table_name="positions")
    op.drop_column("positions", "horizon")
