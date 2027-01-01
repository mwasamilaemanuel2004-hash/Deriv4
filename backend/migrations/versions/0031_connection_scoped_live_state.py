"""Bind connection health and live activation to an exact broker connection.

Revision ID: 0031
Revises: 0030

Legacy rows are backfilled only when exactly one matching BrokerConnection exists.
Ambiguous or orphaned active activations are disabled; they are never assigned to
an arbitrary account. Ambiguous health rows remain UNKNOWN and unbound.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("connection_health") as batch:
        batch.add_column(sa.Column("connection_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_connection_health_connection_id",
            "broker_connections",
            ["connection_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.drop_constraint("uq_connection_health_owner", type_="unique")
        batch.create_unique_constraint(
            "uq_connection_health_connection",
            ["user_id", "venue", "environment", "connection_id"],
        )

    op.execute(
        sa.text(
            """
            UPDATE connection_health
            SET connection_id = (
                SELECT MIN(bc.id)
                FROM broker_connections AS bc
                WHERE bc.user_id = connection_health.user_id
                  AND bc.provider = connection_health.venue
                  AND bc.environment = connection_health.environment
            )
            WHERE (
                SELECT COUNT(*)
                FROM broker_connections AS bc
                WHERE bc.user_id = connection_health.user_id
                  AND bc.provider = connection_health.venue
                  AND bc.environment = connection_health.environment
            ) = 1
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE connection_health
            SET status = 'UNKNOWN',
                failure_reason = 'legacy health was ambiguous; probe a selected connection'
            WHERE connection_id IS NULL
            """
        )
    )
    op.create_index("ix_connection_health_connection_id", "connection_health", ["connection_id"])

    with op.batch_alter_table("live_activations") as batch:
        batch.add_column(sa.Column("connection_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            "fk_live_activations_connection_id",
            "broker_connections",
            ["connection_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.drop_constraint("uq_live_activation_owner", type_="unique")
        batch.create_unique_constraint(
            "uq_live_activation_connection",
            ["user_id", "venue", "environment", "connection_id"],
        )

    op.execute(
        sa.text(
            """
            UPDATE live_activations
            SET connection_id = (
                SELECT MIN(bc.id)
                FROM broker_connections AS bc
                WHERE bc.user_id = live_activations.user_id
                  AND bc.provider = live_activations.venue
                  AND bc.environment = live_activations.environment
            )
            WHERE (
                SELECT COUNT(*)
                FROM broker_connections AS bc
                WHERE bc.user_id = live_activations.user_id
                  AND bc.provider = live_activations.venue
                  AND bc.environment = live_activations.environment
            ) = 1
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE live_activations
            SET active = false,
                deactivated_at = CURRENT_TIMESTAMP,
                note = 'legacy activation disabled: connection selection was ambiguous or missing'
            WHERE connection_id IS NULL AND active = true
            """
        )
    )
    op.create_index("ix_live_activations_connection_id", "live_activations", ["connection_id"])


def downgrade() -> None:
    op.drop_index("ix_live_activations_connection_id", table_name="live_activations")
    with op.batch_alter_table("live_activations") as batch:
        batch.drop_constraint("uq_live_activation_connection", type_="unique")
        batch.drop_constraint("fk_live_activations_connection_id", type_="foreignkey")
        batch.create_unique_constraint(
            "uq_live_activation_owner", ["user_id", "venue", "environment"]
        )
        batch.drop_column("connection_id")

    op.drop_index("ix_connection_health_connection_id", table_name="connection_health")
    with op.batch_alter_table("connection_health") as batch:
        batch.drop_constraint("uq_connection_health_connection", type_="unique")
        batch.drop_constraint("fk_connection_health_connection_id", type_="foreignkey")
        batch.create_unique_constraint(
            "uq_connection_health_owner", ["user_id", "venue", "environment"]
        )
        batch.drop_column("connection_id")
