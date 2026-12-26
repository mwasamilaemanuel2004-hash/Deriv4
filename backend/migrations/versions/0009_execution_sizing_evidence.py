"""execution sizing and evidence

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-15

Additive only. Four nullable columns on ``orders`` record how the quantity was
sized and what the gateway saw when it decided: the kill switch, the strategy's
proof standing and the age of the quote. Rows written before this revision stay
readable, and their absence is the honest answer "we did not record it".

The downgrade drops the four columns, which is safe because nothing else reads
them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORDER_COLUMNS = (
    ("sizing_method", sa.String(length=24)),
    ("sizing_detail", sa.JSON()),
    ("evidence", sa.JSON()),
    ("quote_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    with op.batch_alter_table("orders") as batch:
        for name, column_type in ORDER_COLUMNS:
            batch.add_column(sa.Column(name, column_type, nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("orders") as batch:
        for name, _ in reversed(ORDER_COLUMNS):
            batch.drop_column(name)
