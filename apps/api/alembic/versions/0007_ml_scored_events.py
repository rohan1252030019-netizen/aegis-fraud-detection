"""Add ml_scored_events table for live ML scoring persistence.

Revision ID: 0007_ml_scored_events
Revises: 0006_ja3_signal_column
Create Date: 2026-12-11
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0007_ml_scored_events"
down_revision: str | None = "0006_ja3_signal_column"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "ml_scored_events",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("dataset", sa.String(length=32), nullable=False),
        sa.Column("mode", sa.String(length=32), nullable=False, server_default="realtime"),
        sa.Column("model_name", sa.String(length=64), nullable=False),
        sa.Column("model_version", sa.String(length=128), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("flagged", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("risk_band", sa.String(length=16), nullable=False),
        sa.Column("latency_ms", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("top_reasons_json", sa.JSON(), nullable=False),
        sa.Column("record_summary_json", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_ml_scored_events_org_id", "ml_scored_events", ["org_id"])
    op.create_index("ix_ml_scored_events_dataset", "ml_scored_events", ["dataset"])
    op.create_index("ix_ml_scored_events_risk_band", "ml_scored_events", ["risk_band"])
    op.create_index(
        "ix_ml_scored_events_org_created", "ml_scored_events", ["org_id", "created_at"]
    )
    op.create_index(
        "ix_ml_scored_events_org_dataset_band",
        "ml_scored_events",
        ["org_id", "dataset", "risk_band"],
    )
    op.create_index(
        "ix_ml_scored_events_org_flagged", "ml_scored_events", ["org_id", "flagged"]
    )


def downgrade() -> None:
    op.drop_index("ix_ml_scored_events_org_flagged", table_name="ml_scored_events")
    op.drop_index("ix_ml_scored_events_org_dataset_band", table_name="ml_scored_events")
    op.drop_index("ix_ml_scored_events_org_created", table_name="ml_scored_events")
    op.drop_index("ix_ml_scored_events_risk_band", table_name="ml_scored_events")
    op.drop_index("ix_ml_scored_events_dataset", table_name="ml_scored_events")
    op.drop_index("ix_ml_scored_events_org_id", table_name="ml_scored_events")
    op.drop_table("ml_scored_events")
