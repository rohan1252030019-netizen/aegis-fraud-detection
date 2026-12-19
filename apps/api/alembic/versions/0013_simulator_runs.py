"""Add durable simulator_runs checkpoints.

Revision ID: 0013_simulator_runs
Revises: 0012_service_clients
Create Date: 2026-12-18

Additive and reversible.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0013_simulator_runs"
down_revision: str | None = "0012_service_clients"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "simulator_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("mode", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="RUNNING"),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("tps", sa.Float(), nullable=False, server_default="5"),
        sa.Column("speed", sa.Float(), nullable=False, server_default="1"),
        sa.Column("batch_size", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("total_events", sa.Integer(), nullable=True),
        sa.Column("emitted_events", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cursor", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("config", sa.JSON(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_tick_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_simulator_runs_org_id", "simulator_runs", ["org_id"])
    op.create_index(
        "ix_simulator_runs_org_created", "simulator_runs", ["org_id", "created_at"]
    )
    op.create_index("ix_simulator_runs_status", "simulator_runs", ["status"])
    op.create_index(
        "ix_simulator_runs_status_updated", "simulator_runs", ["status", "updated_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_simulator_runs_status_updated", table_name="simulator_runs")
    op.drop_index("ix_simulator_runs_status", table_name="simulator_runs")
    op.drop_index("ix_simulator_runs_org_created", table_name="simulator_runs")
    op.drop_index("ix_simulator_runs_org_id", table_name="simulator_runs")
    op.drop_table("simulator_runs")
