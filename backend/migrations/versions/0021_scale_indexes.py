"""Composite indexes for the queries every user runs

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-21

Every authenticated page starts with "my rows, newest first". A single-column index on
``user_id`` answers the filter and then sorts the result in memory; at 19,000 users that
sort is the cost, not the lookup. These composite indexes answer filter and order in one
pass:

* ``orders (user_id, id)`` — the order list, ordered by id descending.
* ``orders (user_id, state)`` — the filtered order list.
* ``trades (user_id, created_at)`` — the trade history.
* ``executions (order_id, id)`` — the fills of one order, in fill order.
* ``audit_events (actor_user_id, created_at)`` — a user's own audit trail.

They add write cost proportional to the number of indexes, which is why only the queries
that run per page load are covered.

The downgrade drops exactly these five indexes and leaves the single-column ones alone.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEXES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("ix_orders_user_id_id", "orders", ("user_id", "id")),
    ("ix_orders_user_state", "orders", ("user_id", "state")),
    ("ix_trades_user_created", "trades", ("user_id", "created_at")),
    ("ix_executions_order_id_id", "executions", ("order_id", "id")),
    ("ix_audit_events_actor_created", "audit_events", ("actor_user_id", "created_at")),
)


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.create_index(name, table, list(columns), unique=False)


def downgrade() -> None:
    for name, table, _columns in reversed(INDEXES):
        op.drop_index(name, table_name=table)
