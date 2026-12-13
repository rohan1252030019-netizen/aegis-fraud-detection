"""Add the v3 event plane: outbox, dead letters, processed ledger, projection.

Revision ID: 0009_event_outbox
Revises: 0008_case_ml_evidence
Create Date: 2026-12-13

Additive and reversible: no existing table or column is altered.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0009_event_outbox"
down_revision: str | None = "0008_case_ml_evidence"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "event_outbox",
        sa.Column("event_id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_type", sa.String(length=96), nullable=False),
        sa.Column("event_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("aggregate_type", sa.String(length=48), nullable=False),
        sa.Column("aggregate_id", sa.String(length=160), nullable=False),
        sa.Column("correlation_id", sa.String(length=160), nullable=True),
        sa.Column("causation_id", sa.String(length=160), nullable=True),
        sa.Column("producer", sa.String(length=64), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_event_outbox_org_id", "event_outbox", ["org_id"])
    op.create_index("ix_event_outbox_event_type", "event_outbox", ["event_type"])
    op.create_index("ix_event_outbox_occurred_at", "event_outbox", ["occurred_at"])
    op.create_index("ix_event_outbox_status", "event_outbox", ["status"])
    op.create_index(
        "ix_event_outbox_status_available", "event_outbox", ["status", "available_at"]
    )
    op.create_index(
        "ix_event_outbox_org_occurred", "event_outbox", ["org_id", "occurred_at"]
    )

    op.create_table(
        "event_processed",
        sa.Column("event_id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=96), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "processed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_event_processed_org_id", "event_processed", ["org_id"])

    op.create_table(
        "event_projection",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=96), nullable=False),
        sa.Column("event_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("first_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rebuilt_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "org_id", "event_type", name="uq_event_projection_org_type"
        ),
    )
    op.create_index("ix_event_projection_org_id", "event_projection", ["org_id"])

    op.create_table(
        "event_dead_letter",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("event_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=96), nullable=False),
        sa.Column("event_version", sa.Integer(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error", sa.Text(), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_event_dead_letter_event_id", "event_dead_letter", ["event_id"])
    op.create_index("ix_event_dead_letter_org_id", "event_dead_letter", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_event_dead_letter_org_id", table_name="event_dead_letter")
    op.drop_index("ix_event_dead_letter_event_id", table_name="event_dead_letter")
    op.drop_table("event_dead_letter")

    op.drop_index("ix_event_projection_org_id", table_name="event_projection")
    op.drop_table("event_projection")

    op.drop_index("ix_event_processed_org_id", table_name="event_processed")
    op.drop_table("event_processed")

    op.drop_index("ix_event_outbox_org_occurred", table_name="event_outbox")
    op.drop_index("ix_event_outbox_status_available", table_name="event_outbox")
    op.drop_index("ix_event_outbox_status", table_name="event_outbox")
    op.drop_index("ix_event_outbox_occurred_at", table_name="event_outbox")
    op.drop_index("ix_event_outbox_event_type", table_name="event_outbox")
    op.drop_index("ix_event_outbox_org_id", table_name="event_outbox")
    op.drop_table("event_outbox")
