"""Threat memory table with tenant isolation and vector dimensions.

Revision ID: 0003_threat_memory_table
Revises: 0002_production_hardening
Create Date: 2026-12-01
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0003_threat_memory_table"
down_revision: Union[str, Sequence[str], None] = "0002_production_hardening"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "threat_pattern_records" not in tables:
        op.create_table(
            "threat_pattern_records",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "org_id",
                sa.Uuid(as_uuid=True),
                sa.ForeignKey("organizations.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("pattern_id", sa.String(100), nullable=False),
            sa.Column("pattern_type", sa.String(64), nullable=False),
            sa.Column("account_id", sa.String(128), nullable=False),
            sa.Column("risk_score", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("confirmed_status", sa.String(32), nullable=False, server_default="UNDER_REVIEW"),
            sa.Column("feature_signature", _json_type(), nullable=False),
            sa.Column("embedding_dim", sa.Integer(), nullable=False, server_default="8"),
            sa.Column("topology_description", sa.Text(), nullable=False, server_default=""),
            sa.Column("analyst_notes", sa.Text(), nullable=True),
            sa.Column("origin", sa.String(64), nullable=False, server_default="INVESTIGATOR_FEEDBACK"),
            sa.Column("source_case", sa.String(128), nullable=True),
            sa.Column("verification_status", sa.String(32), nullable=False, server_default="VERIFIED"),
            sa.Column("retention_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("org_id", "pattern_id", name="uq_threat_pattern_org_id_pattern_id"),
        )
        op.create_index(
            "ix_threat_pattern_records_org_id",
            "threat_pattern_records",
            ["org_id"],
        )
        op.create_index(
            "ix_threat_pattern_org_status",
            "threat_pattern_records",
            ["org_id", "verification_status"],
        )
        op.create_index(
            "ix_threat_pattern_account",
            "threat_pattern_records",
            ["org_id", "account_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "threat_pattern_records" in tables:
        op.drop_table("threat_pattern_records")
