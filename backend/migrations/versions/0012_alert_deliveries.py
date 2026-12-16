"""alert deliveries

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-16

One new table. ``alert_deliveries`` records notification per (dedupe_key,
channel): attempt count, last error, delivery moment and the alert it carried.
The unique pair is what makes "one alert per condition per channel" a database
fact rather than a convention.

The downgrade drops the table. No earlier revision reads it, so a rollback loses
the delivery history and nothing else.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "alert_deliveries",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("dedupe_key", sa.String(length=160), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False, server_default="system"),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="warning"),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("source", sa.String(length=96), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.String(length=255), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("dedupe_key", "channel", name="uq_alert_deliveries_key_channel"),
    )
    op.create_index(
        "ix_alert_deliveries_status_updated", "alert_deliveries", ["status", "updated_at"]
    )
    op.create_index(
        "ix_alert_deliveries_severity_created", "alert_deliveries", ["severity", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_alert_deliveries_severity_created", table_name="alert_deliveries")
    op.drop_index("ix_alert_deliveries_status_updated", table_name="alert_deliveries")
    op.drop_table("alert_deliveries")
