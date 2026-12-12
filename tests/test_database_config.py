"""Database configuration tests: URL normalisation, pooling and health."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.db import database  # noqa: E402


def test_postgres_scheme_is_normalised_to_asyncpg():
    assert (
        database.normalize_database_url("postgres://u:p@localhost:5432/aegis")
        == "postgresql+asyncpg://u:p@localhost:5432/aegis"
    )
    assert (
        database.normalize_database_url("postgresql://u:p@localhost:5432/aegis")
        == "postgresql+asyncpg://u:p@localhost:5432/aegis"
    )
    # Already-normalised URLs are left alone.
    url = "postgresql+asyncpg://u:p@localhost:5432/aegis"
    assert database.normalize_database_url(url) == url


def test_sqlite_scheme_is_normalised_to_aiosqlite():
    assert (
        database.normalize_database_url("sqlite:///./aegis.db")
        == "sqlite+aiosqlite:///./aegis.db"
    )
    assert database.is_sqlite_url("sqlite+aiosqlite:///./aegis.db")
    assert not database.is_sqlite_url("postgresql+asyncpg://u:p@h/db")


def test_relative_sqlite_path_is_resolved_against_apps_api():
    resolved = database.resolve_sqlite_url("sqlite+aiosqlite:///./aegis.db")
    assert resolved.startswith("sqlite+aiosqlite:///")
    assert "apps/api/aegis.db" in resolved.replace("\\", "/")


def test_engine_options_are_dialect_specific():
    sqlite_options = database.engine_options("sqlite+aiosqlite:///./aegis.db")
    assert sqlite_options["connect_args"]["check_same_thread"] is False
    assert "pool_size" not in sqlite_options

    pg_options = database.engine_options("postgresql+asyncpg://u:p@localhost/db")
    assert pg_options["pool_pre_ping"] is True
    assert "pool_size" in pg_options
    assert "max_overflow" in pg_options
    assert "connect_args" not in pg_options


def test_database_description_does_not_leak_credentials():
    description = database.describe_database_url(
        "postgresql+asyncpg://alice:secret@db.example:5432/aegis"
    )
    assert "secret" not in description
    assert "alice" not in description
    assert "db.example" in description


def test_sqlite_read_remains_available_during_large_uncommitted_write(tmp_path):
    async def check_concurrency():
        engine = database.build_async_engine(f"sqlite+aiosqlite:///{tmp_path.as_posix()}/ingest.db")
        try:
            async with engine.begin() as setup:
                await setup.execute(text("CREATE TABLE upload_rows (body BLOB NOT NULL)"))
            async with engine.begin() as writer:
                assert await writer.scalar(text("PRAGMA journal_mode")) == "wal"
                await writer.execute(text("PRAGMA cache_size = 10"))
                await writer.execute(text("BEGIN"))
                await writer.execute(text(
                    "WITH RECURSIVE rows(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM rows WHERE n<256) "
                    "INSERT INTO upload_rows SELECT zeroblob(4096) FROM rows"
                ))
                async with engine.connect() as reader:
                    count = await asyncio.wait_for(
                        reader.scalar(text("SELECT count(*) FROM upload_rows")), timeout=2
                    )
                    assert count == 0
            async with engine.connect() as reader:
                assert await reader.scalar(text("SELECT count(*) FROM upload_rows")) == 256
        finally:
            await engine.dispose()

    asyncio.run(check_concurrency())


def test_database_health_round_trip(tmp_path):
    async def check_health():
        engine = database.build_async_engine(f"sqlite+aiosqlite:///{tmp_path.as_posix()}/health.db")
        try:
            return await database.check_database(engine)
        finally:
            await engine.dispose()

    health = asyncio.run(check_health())
    assert health["status"] == "CONNECTED", health
    assert health["latency_ms"] >= 0
    assert health["dialect"] == "sqlite"


def test_every_table_compiles_on_both_dialects():
    """Portable types must render on SQLite and PostgreSQL without a server."""
    import app.models  # noqa: F401  (registers every model)
    from sqlalchemy.dialects import postgresql, sqlite
    from sqlalchemy.schema import CreateTable

    from app.db.base import Base

    tables = list(Base.metadata.sorted_tables)
    assert tables, "no tables registered"

    for dialect in (sqlite.dialect(), postgresql.dialect()):
        for table in tables:
            ddl = str(CreateTable(table).compile(dialect=dialect))
            assert f"CREATE TABLE {table.name}" in ddl
            if dialect.name == "sqlite":
                # JSONB is PostgreSQL-only; the portable variant must degrade.
                assert "JSONB" not in ddl
