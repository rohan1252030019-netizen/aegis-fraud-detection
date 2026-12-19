"""v3 Phase 2: TimescaleDB shadow time-series store.

Covers the SQLite-safe guards and reversible ``0010_timescale_timeseries``
migration unconditionally. The live hypertable, backfill and query-parity
checks run only when ``AEGIS_TEST_TIMESCALE_URL`` points at a migrated
PostgreSQL/TimescaleDB database (set by ``docs/v3/evidence/harness/
timescale_phase2.py``); otherwise they are skipped so normal SQLite dev/CI is
unaffected.
"""
from __future__ import annotations

import asyncio
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sqlite3
import uuid

import pytest

from app.core.config import settings
from app.db.database import build_async_engine
from app.models.transaction import Transaction
from app.models.user import Organization
from app.services.timescale import (
    TimescaleUnavailable,
    backfill_transactions,
    continuous_aggregate_snapshot,
    parity_snapshot,
    refresh_daily_entity_features,
    timescale_status,
)


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _alembic_cfg(url: str | None = None):
    from alembic.config import Config

    cfg = Config(str(_repo_root() / "apps" / "api" / "alembic.ini"))
    cfg.set_main_option(
        "script_location", str(_repo_root() / "apps" / "api" / "alembic")
    )
    if url:
        cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def test_migration_0010_is_guarded_noop_and_reversible_on_sqlite(tmp_path: Path):
    from alembic import command

    db_file = tmp_path / f"timescale_migration_{uuid.uuid4().hex[:8]}.db"
    cfg = _alembic_cfg(f"sqlite:///{db_file.as_posix()}")

    command.upgrade(cfg, "0010_timescale_timeseries")
    con = sqlite3.connect(db_file)
    version = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    tables_up = {
        row[0]
        for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    con.close()
    assert version == "0010_timescale_timeseries"
    assert not {t for t in tables_up if t.startswith("timeseries_")}
    # v2 tables still exist untouched.
    assert {"transactions", "organizations", "audit_events"}.issubset(tables_up)

    command.downgrade(cfg, "0009_event_outbox")
    con = sqlite3.connect(db_file)
    version_down = con.execute(
        "SELECT version_num FROM alembic_version"
    ).fetchone()[0]
    tables_down = {
        row[0]
        for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    con.close()
    assert version_down == "0009_event_outbox"
    assert "transactions" in tables_down

    command.upgrade(cfg, "0010_timescale_timeseries")
    con = sqlite3.connect(db_file)
    version_again = con.execute(
        "SELECT version_num FROM alembic_version"
    ).fetchone()[0]
    con.close()
    assert version_again == "0010_timescale_timeseries"


def test_timescale_helpers_fail_closed_on_sqlite(tmp_path: Path):
    assert settings.TIMESCALE_ENABLED is False
    assert settings.TIMESCALE_READS_ENABLED is False

    db_file = tmp_path / "timescale_guard.db"
    engine = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def run():
        from sqlalchemy.ext.asyncio import AsyncSession

        async with AsyncSession(engine) as db:
            status = await timescale_status(db)
            assert status["available"] is False
            assert status["reason"] == "not_postgresql"
            assert status["hypertable"] is False

            with pytest.raises(TimescaleUnavailable):
                await backfill_transactions(db, chunk_size=10)
            with pytest.raises(TimescaleUnavailable):
                await parity_snapshot(db, uuid.uuid4())
            with pytest.raises(TimescaleUnavailable):
                await refresh_daily_entity_features(db)

    try:
        asyncio.run(run())
    finally:
        asyncio.run(engine.dispose())


LIVE_URL = os.environ.get("AEGIS_TEST_TIMESCALE_URL")


@pytest.mark.skipif(not LIVE_URL, reason="AEGIS_TEST_TIMESCALE_URL not set")
def test_timescale_live_migration_backfill_and_parity():
    """Live TimescaleDB: chunked resumable backfill, idempotency, parity, CAGG."""
    live_url = LIVE_URL
    assert live_url is not None

    from alembic import command
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    # Migration is idempotent at head on an already-migrated database.
    command.upgrade(_alembic_cfg(live_url), "head")

    engine = build_async_engine(live_url)
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
    )
    org_a = uuid.uuid4()
    org_b = uuid.uuid4()
    base = datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc)
    rows = [
        ("tx-1", "acct-a", "acct-x", Decimal("100.0000"), base),
        ("tx-2", "acct-a", "acct-y", Decimal("250.5000"), base + timedelta(minutes=10)),
        ("tx-3", "acct-b", "acct-x", Decimal("50.0000"), base + timedelta(hours=1)),
        ("tx-4", "acct-a", "acct-z", Decimal("75.2500"), base + timedelta(hours=26)),
        ("tx-5", "acct-a", "acct-y", Decimal("10.0000"), base + timedelta(hours=27)),
        ("tx-6", "acct-b", "acct-z", Decimal("999.9900"), base + timedelta(hours=49)),
        ("tx-7", "acct-c", "acct-x", Decimal("1.0000"), base + timedelta(hours=50)),
    ]
    expected_total = sum((r[3] for r in rows), Decimal("0"))

    async def seed() -> None:
        async with session_factory() as db:
            db.add_all(
                [
                    Organization(id=org_a, name="Timescale Test A", slug=f"ts-a-{org_a.hex[:8]}"),
                    Organization(id=org_b, name="Timescale Test B", slug=f"ts-b-{org_b.hex[:8]}"),
                ]
            )
            await db.flush()
            for tx_id, sender, receiver, amount, ts in rows:
                db.add(
                    Transaction(
                        org_id=org_a,
                        transaction_id=tx_id,
                        sender_account_id=sender,
                        receiver_account_id=receiver,
                        amount=amount,
                        currency="INR",
                        transaction_type="TRANSFER",
                        timestamp=ts,
                    )
                )
            # Other tenant must not leak into org A's backfill or parity.
            db.add(
                Transaction(
                    org_id=org_b,
                    transaction_id="tx-b-1",
                    sender_account_id="acct-a",
                    receiver_account_id="acct-x",
                    amount=Decimal("7777.0000"),
                    currency="INR",
                    transaction_type="TRANSFER",
                    timestamp=base + timedelta(hours=2),
                )
            )
            await db.commit()

    async def cleanup(sf) -> None:
        async with sf() as db:
            for org in (org_a, org_b):
                job_key = f"transactions:{org}"
                for table, column in (
                    ("timeseries_backfill_chunks", "job_key"),
                    ("timeseries_backfill_state", "job_key"),
                ):
                    exists = (
                        await db.execute(
                            text("SELECT to_regclass(:t) IS NOT NULL"), {"t": f"public.{table}"}
                        )
                    ).scalar()
                    if exists:
                        await db.execute(
                            text(f"DELETE FROM {table} WHERE {column} = :k"),
                            {"k": job_key},
                        )
                ts_exists = (
                    await db.execute(
                        text(
                            "SELECT to_regclass('public.timeseries_transactions') IS NOT NULL"
                        )
                    )
                ).scalar()
                if ts_exists:
                    await db.execute(
                        text("DELETE FROM timeseries_transactions WHERE org_id = :o"),
                        {"o": org},
                    )
                await db.execute(
                    text("DELETE FROM transactions WHERE org_id = :o"), {"o": org}
                )
                await db.execute(
                    text("DELETE FROM organizations WHERE id = :o"), {"o": org}
                )
            await db.commit()

    async def run() -> None:
        async with session_factory() as db:
            status = await timescale_status(db)
        assert status["available"] is True, status
        assert status["extension_version"]
        assert status["hypertable"] is True
        assert status["compression_policy"] is True
        assert status["retention_policy"] is True
        assert status["continuous_aggregate"] is True

        # Partial run: 4 of 7 rows copied; cursor persisted, status IN_PROGRESS.
        async with session_factory() as db:
            first = await backfill_transactions(
                db, org_id=org_a, chunk_size=2, max_chunks=2, restart=True
            )
        assert first["status"] == "IN_PROGRESS"
        assert first["rows_copied"] == 4
        assert first["chunks_processed"] == 2
        assert [c["rows"] for c in first["chunks"]] == [2, 2]
        assert all(len(c["checksum"]) == 64 for c in first["chunks"])

        async with session_factory() as db:
            in_flight = (
                await db.execute(
                    text(
                        "SELECT count(*) FROM timeseries_transactions WHERE org_id = :o"
                    ),
                    {"o": org_a},
                )
            ).scalar_one()
        assert in_flight == 4

        # Resume from the committed cursor without restarting.
        async with session_factory() as db:
            resumed = await backfill_transactions(
                db, org_id=org_a, chunk_size=2, max_chunks=None
            )
        assert resumed["status"] == "COMPLETED"
        assert resumed["chunks_processed"] == 2
        assert resumed["rows_copied"] == 7
        assert resumed["last_chunk_checksum"] == resumed["chunks"][-1]["checksum"]

        # Re-running is idempotent: no extra chunks or duplicate rows.
        async with session_factory() as db:
            again = await backfill_transactions(db, org_id=org_a, chunk_size=2)
        assert again["status"] == "COMPLETED"
        assert again["chunks_processed"] == 0

        async with session_factory() as db:
            counts = (
                await db.execute(
                    text(
                        "SELECT "
                        "(SELECT count(*) FROM timeseries_transactions WHERE org_id = :a), "
                        "(SELECT count(*) FROM timeseries_transactions WHERE org_id = :b), "
                        "(SELECT count(DISTINCT chunk_no) FROM timeseries_backfill_chunks "
                        " WHERE job_key = :k)"
                    ),
                    {"a": org_a, "b": org_b, "k": f"transactions:{org_a}"},
                )
            ).one()
        assert tuple(counts) == (7, 0, 4)

        # Query parity: totals, hourly velocity and daily entity features.
        async with session_factory() as db:
            parity = await parity_snapshot(db, org_a)
        assert parity["match"] is True, parity["checks"]
        assert parity["checks"]["totals_match"] is True
        assert parity["checks"]["hourly_velocity_match"] is True
        assert parity["checks"]["daily_entity_features_match"] is True
        assert parity["totals"]["transactions"]["tx_count"] == 7
        assert Decimal(parity["totals"]["transactions"]["total_amount"]) == expected_total
        assert parity["totals"]["transactions"] == parity["totals"]["timeseries_transactions"]

        # Daily continuous aggregate matches the OLTP-derived features once refreshed.
        async with session_factory() as db:
            await refresh_daily_entity_features(db)
        async with session_factory() as db:
            cagg = await continuous_aggregate_snapshot(db, org_a)
        assert cagg["match"] is True, (cagg["source"], cagg["aggregate"])
        assert cagg["aggregate_rows"] == 5

    async def phase_one() -> None:
        await seed()
        try:
            await run()
        except BaseException:
            await cleanup(session_factory)
            raise
        finally:
            await engine.dispose()

    asyncio.run(phase_one())

    # Alembic runs its own asyncio loop, so migration/verify steps stay outside.
    # Downgrade drops only the Phase 2 objects; v2 transactions survive.
    command.downgrade(_alembic_cfg(live_url), "0009_event_outbox")

    async def verify_downgrade() -> None:
        eng = build_async_engine(live_url)
        sf = async_sessionmaker(
            eng, class_=AsyncSession, expire_on_commit=False, autoflush=False
        )
        try:
            async with sf() as db:
                after_down = (
                    await db.execute(
                        text(
                            "SELECT (SELECT count(*) FROM transactions WHERE org_id = :a), "
                            "to_regclass('public.timeseries_transactions'), "
                            "to_regclass('public.timeseries_daily_entity_features')"
                        ),
                        {"a": org_a},
                    )
                ).one()
            assert after_down[0] == 7
            assert after_down[1] is None
            assert after_down[2] is None
        finally:
            await cleanup(sf)
            await eng.dispose()

    asyncio.run(verify_downgrade())

    command.upgrade(_alembic_cfg(live_url), "head")

    async def verify_upgrade() -> None:
        eng = build_async_engine(live_url)
        try:
            async with AsyncSession(eng) as db:
                after_up = (
                    await db.execute(
                        text(
                            "SELECT to_regclass('public.timeseries_transactions'), "
                            "to_regclass('public.timeseries_daily_entity_features')"
                        )
                    )
                ).one()
            assert after_up[0] is not None
            assert after_up[1] is not None
        finally:
            await eng.dispose()

    asyncio.run(verify_upgrade())
