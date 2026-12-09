"""XRPL per-account ledger cursor tracking table.

Revision ID: 0004_xrpl_cursors
Revises: 0003_threat_memory_table
Create Date: 2026-12-07
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_xrpl_cursors"
down_revision: Union[str, Sequence[str], None] = "0003_threat_memory_table"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "xrpl_account_cursors" not in tables:
        op.create_table(
            "xrpl_account_cursors",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column(
                "org_id",
                sa.Uuid(as_uuid=True),
                sa.ForeignKey("organizations.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("network", sa.String(32), nullable=False, server_default="testnet"),
            sa.Column("xrpl_account", sa.String(128), nullable=False),
            sa.Column("last_ledger_index", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("marker_json", sa.Text(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("org_id", "network", "xrpl_account", name="uq_xrpl_cursor_org_net_acc"),
        )
        op.create_index("ix_xrpl_account_cursors_org_id", "xrpl_account_cursors", ["org_id"])
        op.create_index("ix_xrpl_account_cursors_xrpl_account", "xrpl_account_cursors", ["xrpl_account"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "xrpl_account_cursors" in set(inspector.get_table_names()):
        op.drop_table("xrpl_account_cursors")
