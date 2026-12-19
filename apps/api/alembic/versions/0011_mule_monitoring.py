"""Add Phase 6 mule-monitoring entity state and append-only evidence tables.

Revision ID: 0011_mule_monitoring
Revises: 0010_timescale_timeseries
Create Date: 2026-12-18

Additive and reversible: existing tables are untouched. Monitoring states are
analyst-review indicators only; no operational banking action is taken here.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0011_mule_monitoring"
down_revision: str | None = "0010_timescale_timeseries"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "mule_entity_states",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=255), nullable=False),
        sa.Column("monitoring_state", sa.String(length=32), nullable=False),
        sa.Column("previous_state", sa.String(length=32), nullable=True),
        sa.Column(
            "case_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("cases.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("composite_score", sa.Float(), nullable=False),
        sa.Column("risk_level", sa.String(length=32), nullable=False),
        sa.Column("evidence_count", sa.Integer(), nullable=False),
        sa.Column("last_event_id", sa.String(length=64), nullable=True),
        sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("state_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("policy_id", sa.String(length=64), nullable=True),
        sa.Column("lease_owner", sa.String(length=128), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.UniqueConstraint(
            "org_id", "entity_type", "entity_id", name="uq_mule_entity_identity"
        ),
    )
    op.create_index("ix_mule_entity_states_org_id", "mule_entity_states", ["org_id"])
    op.create_index(
        "ix_mule_entity_states_entity_id", "mule_entity_states", ["entity_id"]
    )
    op.create_index(
        "ix_mule_entity_states_monitoring_state",
        "mule_entity_states",
        ["monitoring_state"],
    )
    op.create_index(
        "ix_mule_entity_states_case_id", "mule_entity_states", ["case_id"]
    )
    op.create_index(
        "ix_mule_entity_org_state",
        "mule_entity_states",
        ["org_id", "monitoring_state"],
    )
    op.create_index(
        "ix_mule_entity_org_updated",
        "mule_entity_states",
        ["org_id", "updated_at"],
    )

    op.create_table(
        "mule_evidence",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=255), nullable=False),
        sa.Column(
            "case_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("cases.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("event_id", sa.String(length=64), nullable=True),
        sa.Column("evidence_type", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.String(length=1000), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint(
            "org_id",
            "entity_type",
            "entity_id",
            "event_id",
            "evidence_type",
            name="uq_mule_evidence_event",
        ),
    )
    op.create_index("ix_mule_evidence_org_id", "mule_evidence", ["org_id"])
    op.create_index("ix_mule_evidence_entity_id", "mule_evidence", ["entity_id"])
    op.create_index("ix_mule_evidence_event_id", "mule_evidence", ["event_id"])
    op.create_index("ix_mule_evidence_occurred_at", "mule_evidence", ["occurred_at"])
    op.create_index(
        "ix_mule_evidence_org_entity_time",
        "mule_evidence",
        ["org_id", "entity_type", "entity_id", "occurred_at"],
    )
    op.create_index(
        "ix_mule_evidence_org_event",
        "mule_evidence",
        ["org_id", "event_id"],
    )
    op.create_index(
        "ix_mule_evidence_org_case",
        "mule_evidence",
        ["org_id", "case_id"],
    )


def downgrade() -> None:
    for index_name in (
        "ix_mule_evidence_org_case",
        "ix_mule_evidence_org_event",
        "ix_mule_evidence_org_entity_time",
        "ix_mule_evidence_occurred_at",
        "ix_mule_evidence_event_id",
        "ix_mule_evidence_entity_id",
        "ix_mule_evidence_org_id",
    ):
        op.drop_index(index_name, table_name="mule_evidence")
    op.drop_table("mule_evidence")

    for index_name in (
        "ix_mule_entity_org_updated",
        "ix_mule_entity_org_state",
        "ix_mule_entity_states_case_id",
        "ix_mule_entity_states_monitoring_state",
        "ix_mule_entity_states_entity_id",
        "ix_mule_entity_states_org_id",
    ):
        op.drop_index(index_name, table_name="mule_entity_states")
    op.drop_table("mule_entity_states")
