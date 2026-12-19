"""Add Phase 8 service_clients credentials table.

Revision ID: 0012_service_clients
Revises: 0011_mule_monitoring
Create Date: 2026-12-18

Additive and reversible. Secrets are stored only as salted HMAC digests.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0012_service_clients"
down_revision: str | None = "0011_mule_monitoring"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None


def upgrade() -> None:
    op.create_table(
        "service_clients",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("secret_hash", sa.String(length=128), nullable=False),
        sa.Column("secret_salt", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.UniqueConstraint("org_id", "name", name="uq_service_client_org_name"),
    )
    op.create_index(
        "ix_service_clients_org_id", "service_clients", ["org_id"]
    )
    op.create_index(
        "ix_service_clients_org_active",
        "service_clients",
        ["org_id", "is_active"],
    )


def downgrade() -> None:
    op.drop_index("ix_service_clients_org_active", table_name="service_clients")
    op.drop_index("ix_service_clients_org_id", table_name="service_clients")
    op.drop_table("service_clients")
