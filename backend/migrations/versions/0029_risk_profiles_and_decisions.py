"""Risk profiles with versions and the decisions taken against them.

Revision ID: 0029
Revises: 0028
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "risk_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("scope", sa.String(length=20), nullable=False),
        sa.Column("owner_key", sa.String(length=160), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("trading_accounts.id", ondelete="CASCADE"), nullable=True),
        sa.Column("connection_id", sa.Integer(), nullable=True),
        sa.Column("strategy_key", sa.String(length=48), nullable=True),
        sa.Column("venue", sa.String(length=32), nullable=True),
        sa.Column("environment", sa.String(length=16), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("parameters", sa.JSON(), nullable=False),
        sa.Column("approval_state", sa.String(length=16), nullable=False, server_default="approved"),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("effective_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("change_reason", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(length=96), nullable=False, server_default="system"),
        sa.Column("updated_by", sa.String(length=96), nullable=False, server_default="system"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("owner_key", "version", name="uq_risk_profiles_owner_version"),
    )
    op.create_index("ix_risk_profiles_scope", "risk_profiles", ["scope"])
    op.create_index("ix_risk_profiles_user_id", "risk_profiles", ["user_id"])
    op.create_index("ix_risk_profiles_account_id", "risk_profiles", ["account_id"])
    op.create_index("ix_risk_profiles_strategy_key", "risk_profiles", ["strategy_key"])
    op.create_index("ix_risk_profiles_lookup", "risk_profiles", ["owner_key", "enabled", "effective_from"])

    op.create_table(
        "risk_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column("connection_id", sa.Integer(), nullable=True),
        sa.Column("venue", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("environment", sa.String(length=16), nullable=False, server_default=""),
        sa.Column("strategy_key", sa.String(length=48), nullable=False, server_default=""),
        sa.Column("symbol", sa.String(length=48), nullable=False, server_default=""),
        sa.Column("verdict", sa.String(length=24), nullable=False),
        sa.Column("reason_codes", sa.JSON(), nullable=False),
        sa.Column("profile_versions", sa.JSON(), nullable=False),
        sa.Column("approved_quantity", sa.Numeric(precision=24, scale=10), nullable=False),
        sa.Column("binding_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_risk_decisions_user_id", "risk_decisions", ["user_id"])
    op.create_index("ix_risk_decisions_account_id", "risk_decisions", ["account_id"])
    op.create_index("ix_risk_decisions_binding_hash", "risk_decisions", ["binding_hash"])
    op.create_index("ix_risk_decisions_decided_at", "risk_decisions", ["decided_at"])
    op.create_index("ix_risk_decisions_account_time", "risk_decisions", ["account_id", "decided_at"])


def downgrade() -> None:
    op.drop_table("risk_decisions")
    op.drop_table("risk_profiles")
