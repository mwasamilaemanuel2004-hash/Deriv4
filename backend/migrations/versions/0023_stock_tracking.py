"""Stock tracking: holdings ledger, price and FX records

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-26

Three new tables. The ledger is the source of truth: a holding is derived from dated
transactions, so a restart reproduces the same shares and cost basis. Price and FX rows carry
the instant they were observed and the source that reported them, because a value without a
timestamp cannot be labelled live, delayed or stale.

Nothing existing is altered. The downgrade drops only these three tables.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "stock_transactions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("exchange", sa.String(12), nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("quantity", sa.Numeric(24, 8), nullable=False, server_default="0"),
        sa.Column("price", sa.Numeric(24, 8), nullable=False, server_default="0"),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("fees", sa.Numeric(24, 8), nullable=False, server_default="0"),
        sa.Column("taxes", sa.Numeric(24, 8), nullable=False, server_default="0"),
        sa.Column("traded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(24), nullable=False, server_default="manual"),
        sa.Column("note", sa.String(255), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_stock_transactions_user_id", "stock_transactions", ["user_id"])
    op.create_index("ix_stock_transactions_exchange", "stock_transactions", ["exchange"])
    op.create_index("ix_stock_transactions_symbol", "stock_transactions", ["symbol"])
    op.create_index("ix_stock_transactions_traded_at", "stock_transactions", ["traded_at"])

    op.create_table(
        "stock_quotes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("exchange", sa.String(12), nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("price", sa.Numeric(24, 8), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(48), nullable=False),
        sa.Column("delay_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("exchange", "symbol", name="uq_stock_quote_instrument"),
    )
    op.create_index("ix_stock_quotes_exchange", "stock_quotes", ["exchange"])
    op.create_index("ix_stock_quotes_symbol", "stock_quotes", ["symbol"])

    op.create_table(
        "exchange_rates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("base", sa.String(3), nullable=False),
        sa.Column("quote", sa.String(3), nullable=False),
        sa.Column("rate", sa.Numeric(24, 8), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(48), nullable=False, server_default="manual"),
        sa.UniqueConstraint("base", "quote", "as_of", name="uq_fx_rate_instant"),
    )
    op.create_index("ix_exchange_rates_base", "exchange_rates", ["base"])
    op.create_index("ix_exchange_rates_quote", "exchange_rates", ["quote"])


def downgrade() -> None:
    op.drop_table("exchange_rates")
    op.drop_table("stock_quotes")
    op.drop_table("stock_transactions")
