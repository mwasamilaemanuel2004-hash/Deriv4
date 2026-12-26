"""Step-up verification timestamp

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-17

Records when a second factor was last proven, so a sensitive action can require a
recent proof instead of trusting a session that was opened hours ago. Existing
rows keep a NULL value, which reads as "never verified in this build": an account
with a confirmed factor is asked to prove it again before a sensitive action.

The downgrade drops the column. Nothing else depends on it, and the factor itself
is untouched.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("mfa_credentials") as batch:
        batch.add_column(sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("mfa_credentials") as batch:
        batch.drop_column("last_verified_at")
