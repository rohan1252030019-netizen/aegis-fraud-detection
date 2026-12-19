"""Add the Phase 2 TimescaleDB shadow time-series store.

Revision ID: 0010_timescale_timeseries
Revises: 0009_event_outbox
Create Date: 2026-12-17

The migration is deliberately guarded:

* on SQLite it is a no-op (the revision is stamped, no objects are created);
* on plain PostgreSQL without the ``timescaledb`` extension available it is a
  no-op, so the existing ``pgvector/pgvector:pg16`` Compose profile keeps
  working unchanged;
* on a PostgreSQL server where TimescaleDB is installed (the optional
  ``timescale`` Compose override) it creates the extension if needed and adds a
  shadow hypertable, resumable-backfill tables, compression and retention
  policies and a daily continuous aggregate.

The v2 ``transactions`` table is never altered and remains the source of truth.
The TimescaleDB DDL (hypertable, continuous aggregate, compression/retention
policies) runs inside Alembic's PostgreSQL transaction; verified on TimescaleDB
2.32 / PostgreSQL 16.16.
"""
from __future__ import annotations

from alembic import op
from sqlalchemy import text

revision: str = "0010_timescale_timeseries"
down_revision: str | None = "0009_event_outbox"
branch_labels: str | tuple[str, ...] | None = None
depends_on: str | tuple[str, ...] | None = None

_JOB_KEY = "transactions:all"

_COMPRESSION_AFTER = "7 days"
_RETENTION_AFTER = "365 days"
_CAGG_START_OFFSET = "30 days"
_CAGG_END_OFFSET = "1 hour"
_CAGG_SCHEDULE = "1 hour"


def _has_timescale_extension(bind) -> bool:
    row = bind.execute(
        text(
            "SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'"
        )
    ).scalar()
    return bool(row)


def _timescale_available(bind) -> bool:
    if bind.dialect.name != "postgresql":
        return False
    row = bind.execute(
        text("SELECT 1 FROM pg_available_extensions WHERE name = 'timescaledb'")
    ).scalar()
    return bool(row)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        # SQLite dev/tests: keep the revision but create no Timescale objects.
        return
    if not _timescale_available(bind):
        # Plain PostgreSQL (core pgvector profile): guarded no-op.
        return

    # The Timescale image preloads the library and creates the extension during
    # init; this is a no-op there and lets a plain PostgreSQL superuser install
    # it when the control file is available.
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb CASCADE")

    if not _has_timescale_extension(op.get_bind()):
        return

    op.execute(
        """
        CREATE TABLE timeseries_transactions (
            org_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            transaction_id VARCHAR(255) NOT NULL,
            sender_account_id VARCHAR(255) NOT NULL,
            receiver_account_id VARCHAR(255) NOT NULL,
            amount NUMERIC(20, 4) NOT NULL,
            currency VARCHAR(10) NOT NULL DEFAULT 'INR',
            transaction_type VARCHAR(50),
            "timestamp" TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ,
            PRIMARY KEY (org_id, transaction_id, "timestamp")
        )
        """
    )
    op.execute(
        "SELECT create_hypertable("
        "'timeseries_transactions', by_range('timestamp'), if_not_exists => TRUE"
        ")"
    )
    op.execute(
        'CREATE INDEX ix_timeseries_transactions_org_time '
        'ON timeseries_transactions (org_id, "timestamp" DESC)'
    )
    op.execute(
        'CREATE INDEX ix_timeseries_transactions_org_sender_time '
        'ON timeseries_transactions (org_id, sender_account_id, "timestamp" DESC)'
    )
    op.execute(
        """
        CREATE TABLE timeseries_backfill_state (
            job_key VARCHAR(128) PRIMARY KEY,
            org_id UUID,
            last_timestamp TIMESTAMPTZ,
            last_org_id UUID,
            last_transaction_id VARCHAR(255),
            rows_copied BIGINT NOT NULL DEFAULT 0,
            last_chunk_rows INTEGER NOT NULL DEFAULT 0,
            last_chunk_checksum VARCHAR(64),
            status VARCHAR(24) NOT NULL DEFAULT 'PENDING',
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE timeseries_backfill_chunks (
            job_key VARCHAR(128) NOT NULL,
            chunk_no INTEGER NOT NULL,
            first_timestamp TIMESTAMPTZ,
            last_timestamp TIMESTAMPTZ,
            last_org_id UUID,
            last_transaction_id VARCHAR(255),
            rows_copied INTEGER NOT NULL,
            checksum VARCHAR(64) NOT NULL,
            copied_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (job_key, chunk_no)
        )
        """
    )
    op.execute(
        f"""
        INSERT INTO timeseries_backfill_state (job_key, status)
        VALUES ('{_JOB_KEY}', 'PENDING')
        ON CONFLICT (job_key) DO NOTHING
        """
    )

    op.execute(
        """
        ALTER TABLE timeseries_transactions SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'org_id',
            timescaledb.compress_orderby = '"timestamp" DESC'
        )
        """
    )
    op.execute(
        "SELECT add_compression_policy("
        "'timeseries_transactions', "
        f"INTERVAL '{_COMPRESSION_AFTER}')"
    )
    op.execute(
        "SELECT add_retention_policy("
        "'timeseries_transactions', "
        f"INTERVAL '{_RETENTION_AFTER}')"
    )
    op.execute(
        """
        CREATE MATERIALIZED VIEW timeseries_daily_entity_features
        WITH (timescaledb.continuous) AS
        SELECT
            org_id,
            sender_account_id AS entity_id,
            time_bucket('1 day', "timestamp") AS bucket,
            count(*) AS tx_count,
            sum(amount) AS total_amount,
            avg(amount) AS avg_amount,
            max(amount) AS max_amount,
            min(amount) AS min_amount
        FROM timeseries_transactions
        GROUP BY org_id, sender_account_id, bucket
        WITH NO DATA
        """
    )
    op.execute(
        "SELECT add_continuous_aggregate_policy("
        "'timeseries_daily_entity_features', "
        f"start_offset => INTERVAL '{_CAGG_START_OFFSET}', "
        f"end_offset => INTERVAL '{_CAGG_END_OFFSET}', "
        f"schedule_interval => INTERVAL '{_CAGG_SCHEDULE}')"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    if not _has_timescale_extension(bind):
        return

    # Tolerate objects that are already absent so the downgrade is safe after a
    # partial cleanup.
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('public.timeseries_daily_entity_features') IS NOT NULL THEN
                BEGIN
                    PERFORM remove_continuous_aggregate_policy(
                        'timeseries_daily_entity_features'
                    );
                EXCEPTION WHEN others THEN
                    NULL;
                END;
                EXECUTE 'DROP MATERIALIZED VIEW timeseries_daily_entity_features';
            END IF;
            IF to_regclass('public.timeseries_transactions') IS NOT NULL THEN
                BEGIN
                    PERFORM remove_compression_policy('timeseries_transactions');
                EXCEPTION WHEN others THEN
                    NULL;
                END;
                BEGIN
                    PERFORM remove_retention_policy('timeseries_transactions');
                EXCEPTION WHEN others THEN
                    NULL;
                END;
                EXECUTE 'DROP TABLE timeseries_transactions';
            END IF;
        END $$;
        """
    )

    op.execute("DROP TABLE IF EXISTS timeseries_backfill_chunks")
    op.execute("DROP TABLE IF EXISTS timeseries_backfill_state")
