"""Database configuration tests: URL normalisation, pooling and health."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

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


def test_database_health_round_trip():
    health = asyncio.run(database.check_database())
    assert health["status"] == "CONNECTED", health
    assert health["latency_ms"] >= 0
    assert health["dialect"] in {"sqlite", "postgresql"}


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
