"""Orders record which connection placed them.

Revision ID: 0027
Revises: 0026
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("orders", sa.Column("connection_id", sa.Integer(), nullable=True))
    op.add_column("orders", sa.Column("connection_label", sa.String(length=32), nullable=True))
    op.add_column("orders", sa.Column("connection_method", sa.String(length=16), nullable=True))
    op.create_index("ix_orders_connection_id", "orders", ["connection_id"])


def downgrade() -> None:
    op.drop_index("ix_orders_connection_id", table_name="orders")
    op.drop_column("orders", "connection_method")
    op.drop_column("orders", "connection_label")
    op.drop_column("orders", "connection_id")
