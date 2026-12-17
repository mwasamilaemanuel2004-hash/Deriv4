"""MFA verification state and recovery codes

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-16

Adds the columns the verifier needs (the replay step, the failure counter and
the lockout deadline) and the recovery-code table. Existing rows keep working:
an enrolment that was never confirmed stays pending, and a user with no
enrolment signs in exactly as before.

The downgrade removes the columns and the table. A user who had MFA enabled
would then sign in with a password alone, which is why the downgrade is a
deliberate operator action and is recorded in the audit trail.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("mfa_credentials") as batch:
        batch.add_column(sa.Column("last_used_step", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "mfa_recovery_codes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("batch", sa.String(length=36), nullable=False),
        sa.Column("code_hash", sa.String(length=255), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_mfa_recovery_codes_user_id", "mfa_recovery_codes", ["user_id"])
    op.create_index("ix_mfa_recovery_codes_user_batch", "mfa_recovery_codes", ["user_id", "batch"])
    op.create_index("ix_mfa_recovery_codes_user_used", "mfa_recovery_codes", ["user_id", "used_at"])


def downgrade() -> None:
    op.drop_index("ix_mfa_recovery_codes_user_used", table_name="mfa_recovery_codes")
    op.drop_index("ix_mfa_recovery_codes_user_batch", table_name="mfa_recovery_codes")
    op.drop_index("ix_mfa_recovery_codes_user_id", table_name="mfa_recovery_codes")
    op.drop_table("mfa_recovery_codes")

    with op.batch_alter_table("mfa_credentials") as batch:
        batch.drop_column("locked_until")
        batch.drop_column("failed_attempts")
        batch.drop_column("last_used_step")
