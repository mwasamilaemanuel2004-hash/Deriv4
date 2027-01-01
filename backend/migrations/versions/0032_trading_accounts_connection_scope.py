"""Allow one TradingAccount per exact BrokerConnection.

Revision ID: 0032
Revises: 0031

Legacy TradingAccount rows remain unbound (connection_id NULL). They are never
assigned to an arbitrary BrokerConnection. New verified connections create one
account row per owner/connection pair.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("trading_accounts") as batch:
        batch.add_column(sa.Column("connection_id", sa.Integer(), nullable=True))
        batch.alter_column(
            "login_id",
            existing_type=sa.String(length=32),
            type_=sa.String(length=128),
            existing_nullable=False,
        )
        batch.create_foreign_key(
            "fk_trading_accounts_connection_id",
            "broker_connections",
            ["connection_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.drop_constraint("uq_trading_accounts_user_id", type_="unique")
        batch.create_unique_constraint(
            "uq_trading_accounts_user_connection",
            ["user_id", "connection_id"],
        )
    op.create_index("ix_trading_accounts_user_id", "trading_accounts", ["user_id"])
    op.create_index("ix_trading_accounts_connection_id", "trading_accounts", ["connection_id"])


def downgrade() -> None:
    bind = op.get_bind()
    duplicates = bind.execute(
        sa.text(
            """
            SELECT user_id, COUNT(*) AS account_count
            FROM trading_accounts
            GROUP BY user_id
            HAVING COUNT(*) > 1
            """
        )
    ).all()
    if duplicates:
        raise RuntimeError("cannot downgrade TradingAccount connection scope while users own multiple accounts")
    long_ids = bind.execute(
        sa.text("SELECT COUNT(*) FROM trading_accounts WHERE length(login_id) > 32")
    ).scalar_one()
    if long_ids:
        raise RuntimeError("cannot downgrade TradingAccount.login_id while values exceed 32 characters")

    op.drop_index("ix_trading_accounts_connection_id", table_name="trading_accounts")
    op.drop_index("ix_trading_accounts_user_id", table_name="trading_accounts")
    with op.batch_alter_table("trading_accounts") as batch:
        batch.drop_constraint("uq_trading_accounts_user_connection", type_="unique")
        batch.drop_constraint("fk_trading_accounts_connection_id", type_="foreignkey")
        batch.create_unique_constraint("uq_trading_accounts_user_id", ["user_id"])
        batch.drop_column("connection_id")
        batch.alter_column(
            "login_id",
            existing_type=sa.String(length=128),
            type_=sa.String(length=32),
            existing_nullable=False,
        )
