"""research and validation indexes

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-13 18:10:00.000000

The Phase 4 research layer writes behaviour profiles, backtest records and lab
jobs into tables that already existed. This revision adds only the composite
indexes those queries need; no table, column or row is touched, so a downgrade
restores the 0003 shape without losing data.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_backtest_records_symbol_status",
        "backtest_records",
        ["symbol", "status"],
        unique=False,
    )
    op.create_index(
        "ix_backtest_records_status_finished",
        "backtest_records",
        ["status", "finished_at"],
        unique=False,
    )
    op.create_index(
        "ix_automation_jobs_kind_status",
        "automation_jobs",
        ["kind", "status"],
        unique=False,
    )
    op.create_index(
        "ix_automation_jobs_next_run",
        "automation_jobs",
        ["next_run_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_automation_jobs_next_run", table_name="automation_jobs")
    op.drop_index("ix_automation_jobs_kind_status", table_name="automation_jobs")
    op.drop_index("ix_backtest_records_status_finished", table_name="backtest_records")
    op.drop_index("ix_backtest_records_symbol_status", table_name="backtest_records")
