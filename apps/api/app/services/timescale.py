"""Phase 2 TimescaleDB shadow time-series store helpers.

The v2 ``transactions`` table remains the source of truth. When the optional
TimescaleDB extension and migration ``0010_timescale_timeseries`` are present,
this module provides:

* a chunked, resumable and idempotent backfill from ``transactions`` into the
  ``timeseries_transactions`` hypertable, with a cursor and per-chunk checksums;
* read-only parity queries comparing totals, hourly sender velocity and daily
  entity features between the OLTP table and the hypertable;
* a continuous-aggregate refresh and comparison helper for
  ``timeseries_daily_entity_features``.

Every function fails closed with :class:`TimescaleUnavailable` (or returns an
explicit ``available=False`` status) on SQLite or plain PostgreSQL. Nothing here
is called by the v2 request path while the feature flags remain off.
"""
from __future__ import annotations

import hashlib
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings

TRANSACTION_FIELDS = (
    "org_id",
    "transaction_id",
    "sender_account_id",
    "receiver_account_id",
    "amount",
    "currency",
    "transaction_type",
    "timestamp",
    "created_at",
)


class TimescaleUnavailable(RuntimeError):
    """TimescaleDB shadow store is not configured or not migrated."""


def _dialect_name(db: AsyncSession) -> str:
    return db.get_bind().dialect.name


def _norm(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return format(value, "f")
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _chunk_checksum(records: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for record in records:
        line = "|".join(_norm(record.get(field)) for field in TRANSACTION_FIELDS)
        digest.update(line.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def _decimal_text(value: Any) -> str | None:
    if value is None:
        return None
    return f"{Decimal(value):.6f}"


async def timescale_status(db: AsyncSession) -> dict[str, Any]:
    """Return an honest, non-throwing status of the Timescale shadow store."""
    status: dict[str, Any] = {
        "enabled": bool(settings.TIMESCALE_ENABLED),
        "reads_enabled": bool(settings.TIMESCALE_READS_ENABLED),
        "available": False,
        "extension_version": None,
        "hypertable": False,
        "compression_policy": False,
        "retention_policy": False,
        "continuous_aggregate": False,
        "reason": None,
    }
    if _dialect_name(db) != "postgresql":
        status["reason"] = "not_postgresql"
        return status
    try:
        version = (
            await db.execute(
                text(
                    "SELECT extversion FROM pg_extension "
                    "WHERE extname = 'timescaledb'"
                )
            )
        ).scalar_one_or_none()
    except Exception as exc:  # noqa: BLE001 - health/status must never crash
        status["reason"] = type(exc).__name__
        return status
    if not version:
        status["reason"] = "timescaledb_extension_absent"
        return status

    status["available"] = True
    status["extension_version"] = str(version)
    try:
        status["hypertable"] = bool(
            (
                await db.execute(
                    text(
                        "SELECT to_regclass('public.timeseries_transactions') "
                        "IS NOT NULL"
                    )
                )
            ).scalar()
        )
        if status["hypertable"]:
            jobs = {
                str(row[0])
                for row in (
                    await db.execute(
                        text(
                            "SELECT proc_name FROM timescaledb_information.jobs "
                            "WHERE hypertable_name = 'timeseries_transactions'"
                        )
                    )
                ).all()
            }
            status["compression_policy"] = "policy_compression" in jobs
            status["retention_policy"] = "policy_retention" in jobs
        status["continuous_aggregate"] = bool(
            (
                await db.execute(
                    text(
                        "SELECT count(*) FROM "
                        "timescaledb_information.continuous_aggregates "
                        "WHERE view_name = 'timeseries_daily_entity_features'"
                    )
                )
            ).scalar()
        )
    except Exception as exc:  # noqa: BLE001
        status["reason"] = type(exc).__name__
    return status


async def _require_timescale(db: AsyncSession) -> None:
    if _dialect_name(db) != "postgresql":
        raise TimescaleUnavailable("TimescaleDB requires a PostgreSQL database")
    version = (
        await db.execute(
            text("SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'")
        )
    ).scalar_one_or_none()
    if not version:
        raise TimescaleUnavailable("timescaledb extension is not installed")
    table = (
        await db.execute(
            text("SELECT to_regclass('public.timeseries_transactions') IS NOT NULL")
        )
    ).scalar()
    if not table:
        raise TimescaleUnavailable(
            "timeseries_transactions is missing; run alembic upgrade head "
            "against a Timescale-enabled database"
        )


async def backfill_transactions(
    db: AsyncSession,
    *,
    org_id: uuid.UUID | str | None = None,
    chunk_size: int = 5000,
    max_chunks: int | None = None,
    restart: bool = False,
) -> dict[str, Any]:
    """Copy ``transactions`` into the hypertable in resumable chunks.

    A cursor row in ``timeseries_backfill_state`` is updated in the same
    transaction as each chunk's rows and chunk checksum, so a crash between
    chunks resumes from the last committed cursor. Re-running the copy is
    idempotent (``ON CONFLICT DO NOTHING``). The service commits per chunk.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if max_chunks is not None and max_chunks < 0:
        raise ValueError("max_chunks must be >= 0")
    await _require_timescale(db)

    org_uuid = uuid.UUID(str(org_id)) if org_id is not None else None
    job_key = f"transactions:{org_uuid}" if org_uuid else "transactions:all"
    if restart:
        await db.execute(
            text("DELETE FROM timeseries_backfill_chunks WHERE job_key = :k"),
            {"k": job_key},
        )
        await db.execute(
            text("DELETE FROM timeseries_backfill_state WHERE job_key = :k"),
            {"k": job_key},
        )
        await db.commit()
    await db.execute(
        text(
            "INSERT INTO timeseries_backfill_state (job_key, org_id, status) "
            "VALUES (:k, :o, 'PENDING') ON CONFLICT (job_key) DO NOTHING"
        ),
        {"k": job_key, "o": org_uuid},
    )
    await db.commit()

    chunks_processed = 0
    chunk_log: list[dict[str, Any]] = []
    while max_chunks is None or chunks_processed < max_chunks:
        state = (
            await db.execute(
                text(
                    "SELECT last_timestamp, last_org_id, last_transaction_id, "
                    "rows_copied, status FROM timeseries_backfill_state "
                    "WHERE job_key = :k FOR UPDATE"
                ),
                {"k": job_key},
            )
        ).mappings().one()
        if state["status"] == "COMPLETED":
            await db.commit()
            break

        params: dict[str, Any] = {"chunk_size": chunk_size}
        where = []
        if org_uuid is not None:
            where.append("org_id = :org_id")
            params["org_id"] = org_uuid
        if state["last_timestamp"] is not None:
            where.append(
                '("timestamp", org_id, transaction_id) > '
                "(:last_ts, :last_org, :last_tx)"
            )
            params.update(
                last_ts=state["last_timestamp"],
                last_org=state["last_org_id"],
                last_tx=state["last_transaction_id"],
            )
        where_sql = " AND ".join(where) if where else "TRUE"
        rows = (
            await db.execute(
                text(
                    "SELECT org_id, transaction_id, sender_account_id, "  # noqa: S608  # nosec B608 - table name comes from an internal constant whitelist; values are bound params
                    "receiver_account_id, amount, currency, transaction_type, "
                    '"timestamp", created_at '
                    f"FROM transactions WHERE {where_sql} "
                    'ORDER BY "timestamp", org_id, transaction_id LIMIT :chunk_size'
                ),
                params,
            )
        ).mappings().all()

        if not rows:
            await db.execute(
                text(
                    "UPDATE timeseries_backfill_state SET status = 'COMPLETED', "
                    "updated_at = now() WHERE job_key = :k"
                ),
                {"k": job_key},
            )
            await db.commit()
            break

        records = [dict(row) for row in rows]
        checksum = _chunk_checksum(records)
        await db.execute(
            text(
                "INSERT INTO timeseries_transactions ("
                "org_id, transaction_id, sender_account_id, receiver_account_id, "
                'amount, currency, transaction_type, "timestamp", created_at'
                ") VALUES ("
                ":org_id, :transaction_id, :sender_account_id, :receiver_account_id, "
                ":amount, :currency, :transaction_type, :timestamp, :created_at"
                ') ON CONFLICT (org_id, transaction_id, "timestamp") DO NOTHING'
            ),
            records,
        )
        chunk_no = int(
            (
                await db.execute(
                    text(
                        "SELECT COALESCE(MAX(chunk_no), 0) "
                        "FROM timeseries_backfill_chunks WHERE job_key = :k"
                    ),
                    {"k": job_key},
                )
            ).scalar_one()
        ) + 1
        first, last = records[0], records[-1]
        await db.execute(
            text(
                "INSERT INTO timeseries_backfill_chunks ("
                "job_key, chunk_no, first_timestamp, last_timestamp, "
                "last_org_id, last_transaction_id, rows_copied, checksum"
                ") VALUES ("
                ":job_key, :chunk_no, :first_ts, :last_ts, "
                ":last_org, :last_tx, :rows, :checksum)"
            ),
            {
                "job_key": job_key,
                "chunk_no": chunk_no,
                "first_ts": first["timestamp"],
                "last_ts": last["timestamp"],
                "last_org": last["org_id"],
                "last_tx": last["transaction_id"],
                "rows": len(records),
                "checksum": checksum,
            },
        )
        new_status = "COMPLETED" if len(records) < chunk_size else "IN_PROGRESS"
        await db.execute(
            text(
                "UPDATE timeseries_backfill_state SET "
                "last_timestamp = :last_ts, last_org_id = :last_org, "
                "last_transaction_id = :last_tx, rows_copied = :total, "
                "last_chunk_rows = :rows, last_chunk_checksum = :checksum, "
                "status = :status, updated_at = now() WHERE job_key = :k"
            ),
            {
                "k": job_key,
                "last_ts": last["timestamp"],
                "last_org": last["org_id"],
                "last_tx": last["transaction_id"],
                "total": int(state["rows_copied"]) + len(records),
                "rows": len(records),
                "checksum": checksum,
                "status": new_status,
            },
        )
        await db.commit()
        chunks_processed += 1
        chunk_log.append({"chunk_no": chunk_no, "rows": len(records), "checksum": checksum})
        if new_status == "COMPLETED":
            break

    final = (
        await db.execute(
            text(
                "SELECT rows_copied, status, last_timestamp, last_org_id, "
                "last_transaction_id, last_chunk_checksum "
                "FROM timeseries_backfill_state WHERE job_key = :k"
            ),
            {"k": job_key},
        )
    ).mappings().one()
    return {
        "job_key": job_key,
        "org_id": str(org_uuid) if org_uuid else None,
        "chunks_processed": chunks_processed,
        "chunks": chunk_log,
        "rows_copied": int(final["rows_copied"]),
        "status": final["status"],
        "last_timestamp": _norm(final["last_timestamp"]) or None,
        "last_transaction_id": final["last_transaction_id"],
        "last_chunk_checksum": final["last_chunk_checksum"],
    }


async def _totals(db: AsyncSession, table: str, org_id: uuid.UUID) -> dict[str, Any]:
    row = (
        await db.execute(
            text(
                "SELECT count(*) AS tx_count, "  # noqa: S608  # nosec B608 - table name comes from an internal constant whitelist; values are bound params
                "COALESCE(sum(amount), 0) AS total_amount, "
                "COALESCE(avg(amount), 0) AS avg_amount, "
                "COALESCE(max(amount), 0) AS max_amount, "
                "COALESCE(min(amount), 0) AS min_amount "
                f"FROM {table} WHERE org_id = :org"
            ),
            {"org": org_id},
        )
    ).mappings().one()
    return {
        "tx_count": int(row["tx_count"]),
        "total_amount": _decimal_text(row["total_amount"]),
        "avg_amount": _decimal_text(row["avg_amount"]),
        "max_amount": _decimal_text(row["max_amount"]),
        "min_amount": _decimal_text(row["min_amount"]),
    }


async def _hourly_velocity(
    db: AsyncSession, table: str, org_id: uuid.UUID
) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            text(
                "SELECT sender_account_id AS entity_id, "  # noqa: S608  # nosec B608 - table name comes from an internal constant whitelist; values are bound params
                'date_trunc(\'hour\', "timestamp") AS bucket, '
                "count(*) AS tx_count, sum(amount) AS total_amount "
                f"FROM {table} WHERE org_id = :org "
                "GROUP BY sender_account_id, bucket "
                "ORDER BY sender_account_id, bucket"
            ),
            {"org": org_id},
        )
    ).mappings().all()
    return [
        {
            "entity_id": row["entity_id"],
            "bucket": _norm(row["bucket"]),
            "tx_count": int(row["tx_count"]),
            "total_amount": _decimal_text(row["total_amount"]),
        }
        for row in rows
    ]


async def _daily_entity_features(
    db: AsyncSession, table: str, org_id: uuid.UUID
) -> list[dict[str, Any]]:
    rows = (
        await db.execute(
            text(
                "SELECT sender_account_id AS entity_id, "  # noqa: S608  # nosec B608 - table name comes from an internal constant whitelist; values are bound params
                'date_trunc(\'day\', "timestamp") AS bucket, '
                "count(*) AS tx_count, sum(amount) AS total_amount, "
                "avg(amount) AS avg_amount, max(amount) AS max_amount, "
                "min(amount) AS min_amount "
                f"FROM {table} WHERE org_id = :org "
                "GROUP BY sender_account_id, bucket "
                "ORDER BY sender_account_id, bucket"
            ),
            {"org": org_id},
        )
    ).mappings().all()
    return [
        {
            "entity_id": row["entity_id"],
            "bucket": _norm(row["bucket"]),
            "tx_count": int(row["tx_count"]),
            "total_amount": _decimal_text(row["total_amount"]),
            "avg_amount": _decimal_text(row["avg_amount"]),
            "max_amount": _decimal_text(row["max_amount"]),
            "min_amount": _decimal_text(row["min_amount"]),
        }
        for row in rows
    ]


async def parity_snapshot(db: AsyncSession, org_id: uuid.UUID | str) -> dict[str, Any]:
    """Compare totals, hourly velocity and daily features old vs hypertable."""
    await _require_timescale(db)
    org_uuid = uuid.UUID(str(org_id))
    # time_bucket uses UTC; pin date_trunc to UTC so bucket labels are comparable.
    await db.execute(text("SET TIME ZONE 'UTC'"))

    old_totals = await _totals(db, "transactions", org_uuid)
    new_totals = await _totals(db, "timeseries_transactions", org_uuid)
    old_velocity = await _hourly_velocity(db, "transactions", org_uuid)
    new_velocity = await _hourly_velocity(db, "timeseries_transactions", org_uuid)
    old_daily = await _daily_entity_features(db, "transactions", org_uuid)
    new_daily = await _daily_entity_features(db, "timeseries_transactions", org_uuid)
    await db.commit()

    checks = {
        "totals_match": old_totals == new_totals,
        "hourly_velocity_match": old_velocity == new_velocity,
        "daily_entity_features_match": old_daily == new_daily,
    }
    return {
        "match": all(checks.values()),
        "checks": checks,
        "totals": {"transactions": old_totals, "timeseries_transactions": new_totals},
        "hourly_velocity_rows": len(old_velocity),
        "daily_entity_feature_rows": len(old_daily),
        "hourly_velocity": old_velocity,
        "daily_entity_features": old_daily,
    }


async def refresh_daily_entity_features(db: AsyncSession) -> None:
    """Materialize the full daily continuous aggregate (test/verification use).

    TimescaleDB requires ``CALL refresh_continuous_aggregate`` to run outside a
    transaction block, so the session's connection is temporarily switched to
    AUTOCOMMIT after committing any pending work.
    """
    await _require_timescale(db)
    await db.commit()
    engine = db.bind
    if engine is None or not hasattr(engine, "connect"):
        raise TimescaleUnavailable(
            "refresh requires a session bound to an AsyncEngine"
        )
    async with engine.connect() as raw_conn:
        conn = await raw_conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.execute(
            text(
                "CALL refresh_continuous_aggregate("
                "'timeseries_daily_entity_features', NULL, NULL)"
            )
        )


async def continuous_aggregate_snapshot(
    db: AsyncSession, org_id: uuid.UUID | str
) -> dict[str, Any]:
    """Compare daily entity features in the continuous aggregate with OLTP."""
    await _require_timescale(db)
    org_uuid = uuid.UUID(str(org_id))
    await db.execute(text("SET TIME ZONE 'UTC'"))
    source = await _daily_entity_features(db, "transactions", org_uuid)
    rows = (
        await db.execute(
            text(
                "SELECT entity_id, bucket, tx_count, total_amount, avg_amount, "
                "max_amount, min_amount FROM timeseries_daily_entity_features "
                "WHERE org_id = :org ORDER BY entity_id, bucket"
            ),
            {"org": org_uuid},
        )
    ).mappings().all()
    await db.commit()
    aggregate = [
        {
            "entity_id": row["entity_id"],
            "bucket": _norm(row["bucket"]),
            "tx_count": int(row["tx_count"]),
            "total_amount": _decimal_text(row["total_amount"]),
            "avg_amount": _decimal_text(row["avg_amount"]),
            "max_amount": _decimal_text(row["max_amount"]),
            "min_amount": _decimal_text(row["min_amount"]),
        }
        for row in rows
    ]
    return {
        "match": source == aggregate,
        "source_rows": len(source),
        "aggregate_rows": len(aggregate),
        "source": source,
        "aggregate": aggregate,
    }
