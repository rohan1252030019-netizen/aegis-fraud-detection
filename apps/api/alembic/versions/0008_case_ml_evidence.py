"""Add ML evidence, source, assignment, notes, and briefing fields to cases.

Revision ID: 0008_case_ml_evidence
Revises: 0007_ml_scored_events
Create Date: 2026-12-11
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0008_case_ml_evidence"
down_revision: str | None = "0007_ml_scored_events"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.add_column("cases", sa.Column("source", sa.String(length=32), nullable=False, server_default="ingestion"))
    op.add_column("cases", sa.Column("severity", sa.String(length=32), nullable=True))
    op.add_column("cases", sa.Column("assigned_to", sa.String(length=128), nullable=True))
    op.add_column("cases", sa.Column("ml_scored_event_id", sa.Uuid(as_uuid=True), nullable=True))
    op.add_column("cases", sa.Column("cluster_id", sa.String(length=128), nullable=True))
    op.add_column("cases", sa.Column("evidence_json", sa.JSON(), nullable=True))
    op.add_column("cases", sa.Column("notes_json", sa.JSON(), nullable=True))
    op.add_column("cases", sa.Column("briefing_json", sa.JSON(), nullable=True))
    op.create_index("ix_cases_org_ml_event", "cases", ["org_id", "ml_scored_event_id"], unique=False)
    op.create_index("ix_cases_org_cluster", "cases", ["org_id", "cluster_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_cases_org_cluster", table_name="cases")
    op.drop_index("ix_cases_org_ml_event", table_name="cases")
    op.drop_column("cases", "briefing_json")
    op.drop_column("cases", "notes_json")
    op.drop_column("cases", "evidence_json")
    op.drop_column("cases", "cluster_id")
    op.drop_column("cases", "ml_scored_event_id")
    op.drop_column("cases", "assigned_to")
    op.drop_column("cases", "severity")
    op.drop_column("cases", "source")
