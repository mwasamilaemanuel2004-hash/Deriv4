"""quantum research records

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-13 13:40:00.000000

Creates the Phase 3 research tables. Nothing in 0002 or earlier is altered, so a
database upgraded to 0002 keeps every row and every column.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "quantum_experiments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("division", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=48), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("spec_hash", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key", "spec_hash", name="uq_quantum_experiment_spec"),
    )
    op.create_index(op.f("ix_quantum_experiments_key"), "quantum_experiments", ["key"])
    op.create_index(op.f("ix_quantum_experiments_kind"), "quantum_experiments", ["kind"])
    op.create_index(op.f("ix_quantum_experiments_division"), "quantum_experiments", ["division"])
    op.create_index(op.f("ix_quantum_experiments_symbol"), "quantum_experiments", ["symbol"])
    op.create_index(op.f("ix_quantum_experiments_spec_hash"), "quantum_experiments", ["spec_hash"])

    op.create_table(
        "quantum_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("experiment_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=48), nullable=False),
        sa.Column("provider_kind", sa.String(length=16), nullable=False),
        sa.Column("is_hardware", sa.Boolean(), nullable=False),
        sa.Column("simulator_status", sa.String(length=16), nullable=False),
        sa.Column("hardware_status", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("metrics", sa.JSON(), nullable=False),
        sa.Column("artifacts", sa.JSON(), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["experiment_id"], ["quantum_experiments.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_quantum_runs_experiment_id"), "quantum_runs", ["experiment_id"])
    op.create_index(op.f("ix_quantum_runs_provider"), "quantum_runs", ["provider"])
    op.create_index(op.f("ix_quantum_runs_status"), "quantum_runs", ["status"])
    op.create_index(
        "ix_quantum_runs_experiment_created", "quantum_runs", ["experiment_id", "created_at"]
    )

    op.create_table(
        "research_hypotheses",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("division", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=48), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("experiment_id", sa.Integer(), nullable=True),
        sa.Column("validation", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["experiment_id"], ["quantum_experiments.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_research_hypotheses_division"), "research_hypotheses", ["division"])
    op.create_index(op.f("ix_research_hypotheses_symbol"), "research_hypotheses", ["symbol"])
    op.create_index(op.f("ix_research_hypotheses_status"), "research_hypotheses", ["status"])

    op.create_table(
        "quantum_benchmarks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("problem", sa.String(length=48), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("classical_objective", sa.Float(), nullable=False),
        sa.Column("quantum_objective", sa.Float(), nullable=False),
        sa.Column("classical_seconds", sa.Float(), nullable=False),
        sa.Column("quantum_seconds", sa.Float(), nullable=False),
        sa.Column("winner", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.String(length=48), nullable=False),
        sa.Column("is_hardware", sa.Boolean(), nullable=False),
        sa.Column("spec_hash", sa.String(length=128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_quantum_benchmarks_problem"), "quantum_benchmarks", ["problem"])

    op.create_table(
        "pattern_discoveries",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("division", sa.String(length=16), nullable=False),
        sa.Column("symbol", sa.String(length=48), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("classical_score", sa.Float(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("spec_hash", sa.String(length=128), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_pattern_discoveries_division"), "pattern_discoveries", ["division"])
    op.create_index(op.f("ix_pattern_discoveries_symbol"), "pattern_discoveries", ["symbol"])
    op.create_index(op.f("ix_pattern_discoveries_spec_hash"), "pattern_discoveries", ["spec_hash"])
    op.create_index(
        "ix_pattern_discoveries_symbol_created", "pattern_discoveries", ["symbol", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_pattern_discoveries_symbol_created", table_name="pattern_discoveries")
    op.drop_index(op.f("ix_pattern_discoveries_spec_hash"), table_name="pattern_discoveries")
    op.drop_index(op.f("ix_pattern_discoveries_symbol"), table_name="pattern_discoveries")
    op.drop_index(op.f("ix_pattern_discoveries_division"), table_name="pattern_discoveries")
    op.drop_table("pattern_discoveries")

    op.drop_index(op.f("ix_quantum_benchmarks_problem"), table_name="quantum_benchmarks")
    op.drop_table("quantum_benchmarks")

    op.drop_index(op.f("ix_research_hypotheses_status"), table_name="research_hypotheses")
    op.drop_index(op.f("ix_research_hypotheses_symbol"), table_name="research_hypotheses")
    op.drop_index(op.f("ix_research_hypotheses_division"), table_name="research_hypotheses")
    op.drop_table("research_hypotheses")

    op.drop_index("ix_quantum_runs_experiment_created", table_name="quantum_runs")
    op.drop_index(op.f("ix_quantum_runs_status"), table_name="quantum_runs")
    op.drop_index(op.f("ix_quantum_runs_provider"), table_name="quantum_runs")
    op.drop_index(op.f("ix_quantum_runs_experiment_id"), table_name="quantum_runs")
    op.drop_table("quantum_runs")

    op.drop_index(op.f("ix_quantum_experiments_spec_hash"), table_name="quantum_experiments")
    op.drop_index(op.f("ix_quantum_experiments_symbol"), table_name="quantum_experiments")
    op.drop_index(op.f("ix_quantum_experiments_division"), table_name="quantum_experiments")
    op.drop_index(op.f("ix_quantum_experiments_kind"), table_name="quantum_experiments")
    op.drop_index(op.f("ix_quantum_experiments_key"), table_name="quantum_experiments")
    op.drop_table("quantum_experiments")
