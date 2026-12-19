"""Add continuous_ml_decisions fast-path ledger.

Revision ID: 0014_continuous_ml
Revises: 0013_simulator_runs
Create Date: 2026-12-18

Additive and reversible.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0014_continuous_ml"
down_revision: str | None = "0013_simulator_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "continuous_ml_decisions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("transaction_id", sa.String(length=128), nullable=True),
        sa.Column("account_id", sa.String(length=128), nullable=True),
        sa.Column("dataset", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("threshold", sa.Float(), nullable=True),
        sa.Column("risk_band", sa.String(length=16), nullable=True),
        sa.Column("flagged", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("ml_scored_event_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("alert_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("deep_job_id", sa.String(length=64), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("org_id", "event_id", name="uq_continuous_ml_org_event"),
    )
    op.create_index("ix_continuous_ml_org_id", "continuous_ml_decisions", ["org_id"])
    op.create_index(
        "ix_continuous_ml_org_created",
        "continuous_ml_decisions",
        ["org_id", "created_at"],
    )
    op.create_index(
        "ix_continuous_ml_org_status",
        "continuous_ml_decisions",
        ["org_id", "status"],
    )
    op.create_index("ix_continuous_ml_status", "continuous_ml_decisions", ["status"])


def downgrade() -> None:
    op.drop_index("ix_continuous_ml_status", table_name="continuous_ml_decisions")
    op.drop_index("ix_continuous_ml_org_status", table_name="continuous_ml_decisions")
    op.drop_index("ix_continuous_ml_org_created", table_name="continuous_ml_decisions")
    op.drop_index("ix_continuous_ml_org_id", table_name="continuous_ml_decisions")
    op.drop_table("continuous_ml_decisions")
