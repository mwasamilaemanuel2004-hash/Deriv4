"""market events

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-16

One new table, nothing altered. ``market_events`` persists what the news
pipeline concluded about an item: category, materiality, surprise, affected
divisions and the scenarios it generated. ``event_id`` is unique, so a
syndicated copy updates the existing row instead of creating a second one.

The downgrade drops the table. No earlier revision reads it, so the rollback
loses event history and nothing else.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "market_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("event_id", sa.String(length=32), nullable=False, unique=True),
        sa.Column("fingerprint", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("tier", sa.String(length=16), nullable=False),
        sa.Column("confirmation", sa.String(length=16), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("headline", sa.Text(), nullable=False),
        sa.Column("url", sa.String(length=1024), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("entities", sa.JSON(), nullable=False),
        sa.Column("symbols", sa.JSON(), nullable=False),
        sa.Column("divisions", sa.JSON(), nullable=False),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("notes", sa.JSON(), nullable=False),
        sa.Column("scenarios", sa.JSON(), nullable=False),
        sa.Column("materiality", sa.Float(), nullable=False, server_default="0"),
        sa.Column("surprise", sa.Float(), nullable=True),
        sa.Column("duplicate_of", sa.String(length=32), nullable=True),
        sa.Column("correction_of", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_market_events_fingerprint", "market_events", ["fingerprint"])
    op.create_index("ix_market_events_retrieved", "market_events", ["retrieved_at"])
    op.create_index("ix_market_events_category_event", "market_events", ["category", "event_at"])
    op.create_index("ix_market_events_category", "market_events", ["category"])


def downgrade() -> None:
    op.drop_index("ix_market_events_category", table_name="market_events")
    op.drop_index("ix_market_events_category_event", table_name="market_events")
    op.drop_index("ix_market_events_retrieved", table_name="market_events")
    op.drop_index("ix_market_events_fingerprint", table_name="market_events")
    op.drop_table("market_events")
