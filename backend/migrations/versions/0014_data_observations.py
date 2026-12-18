"""data observations

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-16

One table for every externally sourced measurement that is not a quote or an
OHLCV series (those already live in ``app.markets.quotes`` and
``app.data.datasets``). ``value`` is nullable so a missing print stays missing,
and ``data_id`` is unique so a redelivered observation cannot be stored twice.

The downgrade drops the table. No earlier revision reads it, so a rollback loses
stored observations and nothing else.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "data_observations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("data_id", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.String(length=96), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("instrument", sa.String(length=48), nullable=True),
        sa.Column("market", sa.String(length=32), nullable=True),
        sa.Column("data_category", sa.String(length=32), nullable=False),
        sa.Column("value", sa.Numeric(28, 10), nullable=True),
        sa.Column("unit", sa.String(length=24), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=True),
        sa.Column("event_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provider_timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("freshness_status", sa.String(length=16), nullable=False),
        sa.Column("quality_status", sa.String(length=16), nullable=False),
        sa.Column("verification_status", sa.String(length=16), nullable=False),
        sa.Column("transformation_version", sa.String(length=16), nullable=False),
        sa.Column("dataset_version", sa.String(length=64), nullable=True),
        sa.Column("raw_reference", sa.String(length=512), nullable=True),
        sa.Column("error_reason", sa.String(length=512), nullable=True),
        sa.Column("issues", sa.JSON(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_data_observations_data_id", "data_observations", ["data_id"], unique=True)
    op.create_index("ix_data_observations_provider", "data_observations", ["provider"])
    op.create_index("ix_data_observations_data_category", "data_observations", ["data_category"])
    op.create_index("ix_data_observations_freshness_status", "data_observations", ["freshness_status"])
    op.create_index("ix_data_observations_quality_status", "data_observations", ["quality_status"])
    op.create_index(
        "ix_data_observations_series",
        "data_observations",
        ["provider", "data_category", "instrument", "event_time"],
    )
    op.create_index(
        "ix_data_observations_category_status",
        "data_observations",
        ["data_category", "quality_status"],
    )


def downgrade() -> None:
    for name in (
        "ix_data_observations_category_status",
        "ix_data_observations_series",
        "ix_data_observations_quality_status",
        "ix_data_observations_freshness_status",
        "ix_data_observations_data_category",
        "ix_data_observations_provider",
        "ix_data_observations_data_id",
    ):
        op.drop_index(name, table_name="data_observations")
    op.drop_table("data_observations")
