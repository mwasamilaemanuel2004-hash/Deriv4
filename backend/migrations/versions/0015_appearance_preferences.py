"""appearance preferences

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-16

Per-user appearance, keyed one-to-one with ``users``. Nothing here is read by
trading, risk or execution code: a theme cannot change a decision.

The downgrade drops the table; a user then falls back to the defaults.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "appearance_preferences",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("style", sa.String(length=24), nullable=False),
        sa.Column("mode", sa.String(length=8), nullable=False),
        sa.Column("density", sa.String(length=16), nullable=False),
        sa.Column("contrast", sa.String(length=8), nullable=False),
        sa.Column("motion_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("motion_intensity", sa.String(length=8), nullable=False),
        sa.Column("reduced_motion", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("colors", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_appearance_preferences_user_id",
        "appearance_preferences",
        ["user_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_appearance_preferences_user_id", table_name="appearance_preferences")
    op.drop_table("appearance_preferences")
