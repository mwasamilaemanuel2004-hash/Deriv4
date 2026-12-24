"""Several accounts per venue

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-23

``broker_connections`` allowed one row per (user, provider, environment), so a user with
two Binance accounts had to choose which one to keep. The label separates them.

Existing rows get ``label = ''``: the account without a name. That keeps every stored
credential reachable at the same address as before, and the old unique key is replaced by
one that includes the label, so one unnamed row per venue still collides as it always did.

SQLite cannot drop a constraint in place, so the change runs through ``batch_alter_table``,
which rebuilds the table and copies the rows. The downgrade restores the three-column key
after dropping any duplicate accounts, keeping the oldest row per (user, provider,
environment) so no credential is lost silently.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("broker_connections") as batch:
        batch.add_column(sa.Column("label", sa.String(32), nullable=False, server_default=""))
        batch.drop_constraint("uq_broker_connection_owner", type_="unique")
        batch.create_unique_constraint(
            "uq_broker_connection_owner",
            ["user_id", "provider", "environment", "label"],
        )


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM broker_connections
        WHERE id NOT IN (
            SELECT MIN(id) FROM broker_connections
            GROUP BY user_id, provider, environment
        )
        """
    )
    with op.batch_alter_table("broker_connections") as batch:
        batch.drop_constraint("uq_broker_connection_owner", type_="unique")
        batch.create_unique_constraint(
            "uq_broker_connection_owner",
            ["user_id", "provider", "environment"],
        )
        batch.drop_column("label")
