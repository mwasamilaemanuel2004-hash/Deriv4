"""Connection health and credential audit: what a credential did, and whether it still works.

Revision ID: 0025
Revises: 0024
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "connection_health",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("venue", sa.String(length=32), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False, server_default="live"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="UNKNOWN"),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_reason", sa.String(length=200), nullable=False, server_default=""),
        sa.UniqueConstraint("user_id", "venue", "environment", name="uq_connection_health_owner"),
    )
    op.create_index("ix_connection_health_user_id", "connection_health", ["user_id"])
    op.create_index("ix_connection_health_venue", "connection_health", ["venue"])

    op.create_table(
        "credential_audit",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "connection_id",
            sa.Integer(),
            sa.ForeignKey("broker_connections.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("venue", sa.String(length=32), nullable=False),
        sa.Column("environment", sa.String(length=8), nullable=False, server_default="live"),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False, server_default="success"),
        sa.Column("detail", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_credential_audit_user_id", "credential_audit", ["user_id"])
    op.create_index("ix_credential_audit_connection_id", "credential_audit", ["connection_id"])
    op.create_index("ix_credential_audit_venue", "credential_audit", ["venue"])


def downgrade() -> None:
    op.drop_index("ix_credential_audit_venue", table_name="credential_audit")
    op.drop_index("ix_credential_audit_connection_id", table_name="credential_audit")
    op.drop_index("ix_credential_audit_user_id", table_name="credential_audit")
    op.drop_table("credential_audit")
    op.drop_index("ix_connection_health_venue", table_name="connection_health")
    op.drop_index("ix_connection_health_user_id", table_name="connection_health")
    op.drop_table("connection_health")
