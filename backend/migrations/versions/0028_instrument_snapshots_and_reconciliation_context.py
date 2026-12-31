"""Persist instrument rules, and record who ran a reconciliation.

Revision ID: 0028
Revises: 0027
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels = None
depends_on = None

_RULE_COLUMNS = (
    ("tick_size", sa.Numeric(20, 10)),
    ("step_size", sa.Numeric(20, 10)),
    ("min_qty", sa.Numeric(24, 10)),
    ("max_qty", sa.Numeric(24, 10)),
    ("min_notional", sa.Numeric(24, 10)),
)


def upgrade() -> None:
    for name, kind in _RULE_COLUMNS:
        op.add_column("instruments", sa.Column(name, kind, nullable=True))
    op.add_column("instruments", sa.Column("price_precision", sa.Integer(), nullable=True))
    op.add_column("instruments", sa.Column("qty_precision", sa.Integer(), nullable=True))
    op.add_column("instruments", sa.Column("base_asset", sa.String(length=16), nullable=True))
    op.add_column("instruments", sa.Column("quote_asset", sa.String(length=16), nullable=True))
    op.add_column("instruments", sa.Column("market_order_allowed", sa.Boolean(), nullable=True))
    op.add_column("instruments", sa.Column("trading_allowed", sa.Boolean(), nullable=True))
    op.add_column("instruments", sa.Column("rules_source", sa.String(length=48), nullable=True))
    op.add_column("instruments", sa.Column("rules_fetched_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("instruments", sa.Column("rules_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("instruments", sa.Column("rules_version", sa.Integer(), nullable=False, server_default="0"))
    op.create_index("ix_instruments_rules_fetched_at", "instruments", ["rules_fetched_at"])

    op.add_column("execution_reconciliations", sa.Column("user_id", sa.Integer(), nullable=True))
    op.add_column("execution_reconciliations", sa.Column("environment", sa.String(length=16), nullable=True))
    op.add_column("execution_reconciliations", sa.Column("connection_id", sa.Integer(), nullable=True))
    op.add_column("execution_reconciliations", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("execution_reconciliations", sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("execution_reconciliations", sa.Column("error_class", sa.String(length=48), nullable=True))
    op.add_column(
        "execution_reconciliations", sa.Column("incidents", sa.Integer(), nullable=False, server_default="0")
    )
    op.create_index("ix_execution_reconciliations_user_id", "execution_reconciliations", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_execution_reconciliations_user_id", table_name="execution_reconciliations")
    for name in ("incidents", "error_class", "finished_at", "started_at", "connection_id", "environment", "user_id"):
        op.drop_column("execution_reconciliations", name)
    op.drop_index("ix_instruments_rules_fetched_at", table_name="instruments")
    for name in (
        "rules_version",
        "rules_expires_at",
        "rules_fetched_at",
        "rules_source",
        "trading_allowed",
        "market_order_allowed",
        "quote_asset",
        "base_asset",
        "qty_precision",
        "price_precision",
        "min_notional",
        "max_qty",
        "min_qty",
        "step_size",
        "tick_size",
    ):
        op.drop_column("instruments", name)
