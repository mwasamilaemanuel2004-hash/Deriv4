"""Capability activations

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-17

A skill is usable because someone granted it for a market, not because its module
exists. This table is that grant: one row per skill, market and scope, with the
approver and the moment. A revoke writes ``revoked_at`` rather than deleting the
row, so the history of who activated what cannot be erased by a later revoke.

The downgrade drops the table. It holds no evidence about trading, only about
permissions, so nothing else depends on it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "capability_activations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("skill_id", sa.String(length=96), nullable=False),
        sa.Column("skill_version", sa.String(length=32), nullable=False),
        sa.Column("market", sa.String(length=16), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("approver_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "revoked_by_user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL")
        ),
    )
    op.create_index("ix_capability_activations_skill_id", "capability_activations", ["skill_id"])
    op.create_index(
        "ix_capability_activations_approver_user_id", "capability_activations", ["approver_user_id"]
    )
    op.create_index(
        "ix_capability_activations_skill_market", "capability_activations", ["skill_id", "market"]
    )


def downgrade() -> None:
    op.drop_index("ix_capability_activations_skill_market", table_name="capability_activations")
    op.drop_index("ix_capability_activations_approver_user_id", table_name="capability_activations")
    op.drop_index("ix_capability_activations_skill_id", table_name="capability_activations")
    op.drop_table("capability_activations")
