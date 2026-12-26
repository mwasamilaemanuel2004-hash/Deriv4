"""Backtest provenance

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-17

Records which engine version produced a backtest and a fingerprint of the series
it ran on, so a stored result can be checked rather than trusted. Existing rows
keep a NULL value, which reads as "written before stamping, cannot be checked" -
the alternative, back-filling a guess, would be a false claim of reproducibility.

The downgrade drops the column. Nothing else reads it, and no record is deleted.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("backtest_records") as batch:
        batch.add_column(sa.Column("provenance", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("backtest_records") as batch:
        batch.drop_column("provenance")
