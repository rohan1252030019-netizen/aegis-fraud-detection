"""Enforce tenant-scoped uniqueness (org_id, account_id) and (org_id, transaction_id).

Replaces legacy SQLite single-column UNIQUE constraints on accounts.account_id and
transactions.transaction_id so multiple organizations can ingest overlapping IDs safely.

Revision ID: 0005_tenant_unique_accounts_transactions
Revises: 0004_xrpl_cursors
Create Date: 2026-12-08
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_tenant_unique_accounts_transactions"
down_revision: Union[str, Sequence[str], None] = "0004_xrpl_cursors"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_single_col_unique(bind: sa.Connection, table_name: str, col_name: str) -> bool:
    insp = sa.inspect(bind)
    for uq in insp.get_unique_constraints(table_name):
        if uq.get("column_names") == [col_name]:
            return True
    for idx in insp.get_indexes(table_name):
        if idx.get("unique") and idx.get("column_names") == [col_name]:
            return True
    if bind.dialect.name == "sqlite":
        rows = bind.execute(sa.text(f"PRAGMA index_list('{table_name}')")).fetchall()
        for row in rows:
            idx_name = row[1]
            is_unique = bool(row[2])
            if not is_unique:
                continue
            cols = [r[2] for r in bind.execute(sa.text(f"PRAGMA index_info('{idx_name}')")).fetchall()]
            if cols == [col_name]:
                return True
    return False


def _has_composite_unique(bind: sa.Connection, table_name: str, cols: list[str]) -> bool:
    insp = sa.inspect(bind)
    for uq in insp.get_unique_constraints(table_name):
        if uq.get("column_names") == cols:
            return True
    if bind.dialect.name == "sqlite":
        rows = bind.execute(sa.text(f"PRAGMA index_list('{table_name}')")).fetchall()
        for row in rows:
            idx_name = row[1]
            is_unique = bool(row[2])
            if not is_unique:
                continue
            idx_cols = [r[2] for r in bind.execute(sa.text(f"PRAGMA index_info('{idx_name}')")).fetchall()]
            if idx_cols == cols:
                return True
    return False


def _rebuild_sqlite_accounts(bind: sa.Connection) -> None:
    bind.execute(sa.text("PRAGMA foreign_keys=OFF"))
    bind.execute(
        sa.text(
            """
            CREATE TABLE _accounts_v5 (
                id CHAR(32) NOT NULL PRIMARY KEY,
                org_id CHAR(32) NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                account_id VARCHAR(255) NOT NULL,
                account_type VARCHAR(50),
                classification VARCHAR(50) NOT NULL DEFAULT 'NORMAL',
                risk_level VARCHAR(50) NOT NULL DEFAULT 'LOW',
                individual_risk_score FLOAT NOT NULL DEFAULT 0.0,
                network_risk_score FLOAT NOT NULL DEFAULT 0.0,
                composite_risk_score FLOAT NOT NULL DEFAULT 0.0,
                total_transactions INTEGER NOT NULL DEFAULT 0,
                total_sent NUMERIC(20, 4) NOT NULL DEFAULT 0,
                total_received NUMERIC(20, 4) NOT NULL DEFAULT 0,
                first_seen DATETIME,
                last_seen DATETIME,
                is_watchlisted BOOLEAN NOT NULL DEFAULT 0,
                watchlist_reason TEXT,
                is_false_positive BOOLEAN NOT NULL DEFAULT 0,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_account_org_id UNIQUE (org_id, account_id)
            )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            INSERT OR IGNORE INTO _accounts_v5 (
                id, org_id, account_id, account_type, classification, risk_level,
                individual_risk_score, network_risk_score, composite_risk_score,
                total_transactions, total_sent, total_received, first_seen, last_seen,
                is_watchlisted, watchlist_reason, is_false_positive, created_at, updated_at
            )
            SELECT
                id,
                COALESCE(org_id, '00000000000000000000000000000000'),
                account_id,
                account_type,
                COALESCE(classification, 'NORMAL'),
                COALESCE(risk_level, 'LOW'),
                COALESCE(individual_risk_score, 0.0),
                COALESCE(network_risk_score, 0.0),
                COALESCE(composite_risk_score, 0.0),
                COALESCE(total_transactions, 0),
                COALESCE(total_sent, 0),
                COALESCE(total_received, 0),
                first_seen,
                last_seen,
                COALESCE(is_watchlisted, 0),
                watchlist_reason,
                COALESCE(is_false_positive, 0),
                created_at,
                updated_at
            FROM accounts
            """
        )
    )
    bind.execute(sa.text("DROP TABLE accounts"))
    bind.execute(sa.text("ALTER TABLE _accounts_v5 RENAME TO accounts"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_accounts_org_id ON accounts (org_id)"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_accounts_account_id ON accounts (account_id)"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_accounts_risk_level ON accounts (risk_level)"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_accounts_composite_risk_score ON accounts (composite_risk_score)"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_accounts_org_risk_score ON accounts (org_id, composite_risk_score)"))
    bind.execute(sa.text("PRAGMA foreign_keys=ON"))


def _rebuild_sqlite_transactions(bind: sa.Connection) -> None:
    bind.execute(sa.text("PRAGMA foreign_keys=OFF"))
    bind.execute(
        sa.text(
            """
            CREATE TABLE _transactions_v5 (
                id CHAR(32) NOT NULL PRIMARY KEY,
                org_id CHAR(32) NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                transaction_id VARCHAR(255) NOT NULL,
                sender_account_id VARCHAR(255) NOT NULL,
                receiver_account_id VARCHAR(255) NOT NULL,
                amount NUMERIC(20, 4) NOT NULL,
                currency VARCHAR(10) NOT NULL DEFAULT 'INR',
                transaction_type VARCHAR(50),
                timestamp DATETIME NOT NULL,
                is_flagged BOOLEAN NOT NULL DEFAULT 0,
                risk_score FLOAT,
                risk_level VARCHAR(50),
                metadata_json JSON,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT uq_transaction_org_id UNIQUE (org_id, transaction_id)
            )
            """
        )
    )
    bind.execute(
        sa.text(
            """
            INSERT OR IGNORE INTO _transactions_v5 (
                id, org_id, transaction_id, sender_account_id, receiver_account_id,
                amount, currency, transaction_type, timestamp,
                is_flagged, risk_score, risk_level, metadata_json, created_at
            )
            SELECT
                id,
                COALESCE(org_id, '00000000000000000000000000000000'),
                transaction_id,
                sender_account_id,
                receiver_account_id,
                amount,
                COALESCE(currency, 'INR'),
                transaction_type,
                timestamp,
                COALESCE(is_flagged, 0),
                risk_score,
                risk_level,
                metadata_json,
                created_at
            FROM transactions
            """
        )
    )
    bind.execute(sa.text("DROP TABLE transactions"))
    bind.execute(sa.text("ALTER TABLE _transactions_v5 RENAME TO transactions"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_transactions_org_id ON transactions (org_id)"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_transactions_sender_account_id ON transactions (sender_account_id)"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_transactions_receiver_account_id ON transactions (receiver_account_id)"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_transactions_timestamp ON transactions (timestamp)"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_transactions_is_flagged ON transactions (is_flagged)"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_transactions_org_sender_ts ON transactions (org_id, sender_account_id, timestamp)"))
    bind.execute(sa.text("CREATE INDEX IF NOT EXISTS ix_transactions_org_receiver_ts ON transactions (org_id, receiver_account_id, timestamp)"))
    bind.execute(sa.text("PRAGMA foreign_keys=ON"))


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        if _has_single_col_unique(bind, "accounts", "account_id") or not _has_composite_unique(
            bind, "accounts", ["org_id", "account_id"]
        ):
            _rebuild_sqlite_accounts(bind)
        if _has_single_col_unique(bind, "transactions", "transaction_id") or not _has_composite_unique(
            bind, "transactions", ["org_id", "transaction_id"]
        ):
            _rebuild_sqlite_transactions(bind)
        return

    insp = sa.inspect(bind)
    for tbl, col, uq_name in [
        ("accounts", "account_id", "uq_account_org_id"),
        ("transactions", "transaction_id", "uq_transaction_org_id"),
    ]:
        for uq in insp.get_unique_constraints(tbl):
            if uq.get("column_names") == [col] and uq.get("name"):
                op.drop_constraint(uq["name"], tbl, type_="unique")
        if not _has_composite_unique(bind, tbl, ["org_id", col]):
            op.create_unique_constraint(uq_name, tbl, ["org_id", col])


def downgrade() -> None:
    # Tenant-scoped uniqueness is strictly safer; no destructive downgrade needed.
    pass
