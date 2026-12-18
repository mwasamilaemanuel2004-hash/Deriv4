"""execution gateway

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-15

Additive only. ``orders`` and ``executions`` gain nullable columns so rows
written by earlier releases remain readable, and two new tables record order
state history and reconciliation runs. The downgrade drops the new tables and the
new columns, which is safe because nothing else reads them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ORDER_COLUMNS = (
    ("division", sa.String(length=16)),
    ("agent_id", sa.String(length=64)),
    ("strategy_key", sa.String(length=64)),
    ("execution_mode", sa.String(length=16)),
    ("state", sa.String(length=24)),
    ("stop_price", sa.Numeric(20, 8)),
    ("take_profit_price", sa.Numeric(20, 8)),
    ("time_in_force", sa.String(length=8)),
    ("expires_at", sa.DateTime(timezone=True)),
    ("risk_approval_ref", sa.String(length=96)),
    ("risk_verdict", sa.String(length=16)),
    ("provider_order_id", sa.String(length=96)),
    ("notional", sa.Numeric(20, 8)),
    ("reference_price", sa.Numeric(20, 8)),
    ("venue_capability", sa.String(length=32)),
    ("rejection_reason", sa.String(length=256)),
    ("last_error", sa.String(length=256)),
    ("submitted_at", sa.DateTime(timezone=True)),
    ("acknowledged_at", sa.DateTime(timezone=True)),
    ("closed_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    with op.batch_alter_table("orders") as batch:
        for name, column_type in ORDER_COLUMNS:
            batch.add_column(sa.Column(name, column_type, nullable=True))
    op.create_index("ix_orders_division", "orders", ["division"])
    op.create_index("ix_orders_strategy_key", "orders", ["strategy_key"])
    op.create_index("ix_orders_state", "orders", ["state"])
    op.create_index("ix_orders_provider_order_id", "orders", ["provider_order_id"])

    with op.batch_alter_table("executions") as batch:
        batch.add_column(
            sa.Column("commission", sa.Numeric(20, 8), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("funding", sa.Numeric(20, 8), nullable=False, server_default="0"))
        batch.add_column(sa.Column("slippage_bps", sa.Numeric(10, 4), nullable=True))
        batch.add_column(
            sa.Column("liquidity_role", sa.String(length=16), nullable=False, server_default="unknown")
        )
        batch.add_column(
            sa.Column(
                "verification_status", sa.String(length=20), nullable=False, server_default="unverified"
            )
        )

    op.create_table(
        "order_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "order_id",
            sa.Integer(),
            sa.ForeignKey("orders.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_state", sa.String(length=24), nullable=True),
        sa.Column("to_state", sa.String(length=24), nullable=False),
        sa.Column("actor", sa.String(length=96), nullable=False, server_default="execution.gateway"),
        sa.Column("reason", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_order_events_order_id", "order_events", ["order_id"])
    op.create_index("ix_order_events_order_created", "order_events", ["order_id", "created_at"])

    op.create_table(
        "execution_reconciliations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "account_id",
            sa.Integer(),
            sa.ForeignKey("trading_accounts.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("orders_checked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("fills_checked", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="unknown"),
        sa.Column("discrepancies", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_execution_reconciliations_account_id", "execution_reconciliations", ["account_id"]
    )
    op.create_index("ix_execution_reconciliations_provider", "execution_reconciliations", ["provider"])
    op.create_index(
        "ix_execution_reconciliations_created_at", "execution_reconciliations", ["created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_execution_reconciliations_created_at", table_name="execution_reconciliations")
    op.drop_index("ix_execution_reconciliations_provider", table_name="execution_reconciliations")
    op.drop_index("ix_execution_reconciliations_account_id", table_name="execution_reconciliations")
    op.drop_table("execution_reconciliations")

    op.drop_index("ix_order_events_order_created", table_name="order_events")
    op.drop_index("ix_order_events_order_id", table_name="order_events")
    op.drop_table("order_events")

    with op.batch_alter_table("executions") as batch:
        for name in ("commission", "funding", "slippage_bps", "liquidity_role", "verification_status"):
            batch.drop_column(name)

    op.drop_index("ix_orders_provider_order_id", table_name="orders")
    op.drop_index("ix_orders_state", table_name="orders")
    op.drop_index("ix_orders_strategy_key", table_name="orders")
    op.drop_index("ix_orders_division", table_name="orders")
    with op.batch_alter_table("orders") as batch:
        for name, _ in reversed(ORDER_COLUMNS):
            batch.drop_column(name)
