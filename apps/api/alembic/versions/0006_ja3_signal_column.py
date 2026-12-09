"""Add nullable indexed ja3_hash column on transactions for trusted-proxy JA3 signal persistence.

Revision ID: 0006_ja3_signal_column
Revises: 0005_tenant_unique_accounts_transactions
Create Date: 2026-12-09
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_ja3_signal_column"
down_revision: Union[str, Sequence[str], None] = "0005_tenant_unique_accounts_transactions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = {c["name"] for c in insp.get_columns("transactions")}
    if "ja3_hash" not in cols:
        op.add_column("transactions", sa.Column("ja3_hash", sa.String(length=32), nullable=True))
    idxs = {i["name"] for i in insp.get_indexes("transactions") if i.get("name")}
    if "ix_transactions_org_ja3" not in idxs:
        op.create_index("ix_transactions_org_ja3", "transactions", ["org_id", "ja3_hash"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    idxs = {i["name"] for i in insp.get_indexes("transactions") if i.get("name")}
    if "ix_transactions_org_ja3" in idxs:
        op.drop_index("ix_transactions_org_ja3", table_name="transactions")
    cols = {c["name"] for c in insp.get_columns("transactions")}
    if "ja3_hash" in cols:
        op.drop_column("transactions", "ja3_hash")
