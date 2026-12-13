"""job runs, worker heartbeats, datasets and validation records

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-13

Additive only. No existing table is altered, so databases created by 0004 keep
working and the downgrade can drop these four tables without touching records.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NEW_TABLES = ("validation_runs", "dataset_versions", "datasets", "worker_heartbeats", "job_runs")


def upgrade() -> None:
    op.create_table(
        "job_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("automation_jobs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_name", sa.String(length=96), nullable=False),
        sa.Column("kind", sa.String(length=48), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="running"),
        sa.Column("idempotency_key", sa.String(length=160), nullable=True),
        sa.Column("worker_id", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_job_runs_idempotency"),
    )
    op.create_index("ix_job_runs_job_id", "job_runs", ["job_id"])
    op.create_index("ix_job_runs_kind", "job_runs", ["kind"])
    op.create_index("ix_job_runs_job_started", "job_runs", ["job_id", "started_at"])
    op.create_index("ix_job_runs_status_started", "job_runs", ["status", "started_at"])

    op.create_table(
        "worker_heartbeats",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("worker_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="idle"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("jobs_completed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("jobs_failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.UniqueConstraint("worker_id"),
    )
    op.create_index("ix_worker_heartbeats_worker_id", "worker_heartbeats", ["worker_id"])

    op.create_table(
        "datasets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("division", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=48), nullable=False),
        sa.Column("timeframe", sa.String(length=16), nullable=False, server_default="ticks"),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("description", sa.String(length=256), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("division", "symbol", "timeframe", name="uq_dataset_identity"),
    )
    op.create_index("ix_datasets_division", "datasets", ["division"])
    op.create_index("ix_datasets_symbol", "datasets", ["symbol"])

    op.create_table(
        "dataset_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("dataset_id", sa.Integer(), sa.ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("bar_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("first_timestamp", sa.Float(), nullable=True),
        sa.Column("last_timestamp", sa.Float(), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="verified"),
        sa.Column("quality", sa.JSON(), nullable=False),
        sa.Column("lineage", sa.JSON(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.UniqueConstraint("dataset_id", "version", name="uq_dataset_version"),
        sa.UniqueConstraint("dataset_id", "content_hash", name="uq_dataset_version_hash"),
    )
    op.create_index("ix_dataset_versions_dataset_id", "dataset_versions", ["dataset_id"])
    op.create_index("ix_dataset_versions_dataset_retrieved", "dataset_versions", ["dataset_id", "retrieved_at"])

    op.create_table(
        "validation_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("passed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("results", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("triggered_by", sa.String(length=96), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_validation_runs_kind", "validation_runs", ["kind"])
    op.create_index("ix_validation_runs_kind_started", "validation_runs", ["kind", "started_at"])


def downgrade() -> None:
    for index in (
        "ix_validation_runs_kind_started",
        "ix_validation_runs_kind",
        "ix_dataset_versions_dataset_retrieved",
        "ix_dataset_versions_dataset_id",
        "ix_datasets_symbol",
        "ix_datasets_division",
        "ix_worker_heartbeats_worker_id",
        "ix_job_runs_status_started",
        "ix_job_runs_job_started",
        "ix_job_runs_kind",
        "ix_job_runs_job_id",
    ):
        op.drop_index(index)
    for table in NEW_TABLES:
        op.drop_table(table)
