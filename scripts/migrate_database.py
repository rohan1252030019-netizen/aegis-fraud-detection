"""Run versioned, reversible Alembic database migrations safely.

Supports both PostgreSQL and optional lightweight SQLite development databases.
If an existing pre-Alembic database already contains the 11 baseline tables
without ``alembic_version``, it is stamped at ``0001_baseline`` before running
subsequent upgrades so existing user and transaction data is preserved.

Usage:
    python scripts/migrate_database.py
    python scripts/migrate_database.py --target head
    python scripts/migrate_database.py --downgrade -1
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_DIR = (ROOT / "apps" / "api") if (ROOT / "apps" / "api" / "alembic").exists() else ROOT
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(API_DIR))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import inspect  # noqa: E402

import app.models  # noqa: F401,E402
from app.db.database import (  # noqa: E402
    build_async_engine,
    check_database,
    describe_database_url,
)
from app.core.config import settings  # noqa: E402

BASELINE_TABLES = {"organizations", "users", "investigation_jobs", "audit_events"}


def _alembic_config(database_url: str | None = None) -> Config:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "alembic"))
    if database_url:
        cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


async def _inspect_schema(database_url: str) -> tuple[set[str], bool]:
    eng = build_async_engine(database_url)
    try:
        async with eng.connect() as conn:
            tables = set(await conn.run_sync(lambda s: inspect(s).get_table_names()))
            has_alembic = "alembic_version" in tables
        return tables, has_alembic
    finally:
        await eng.dispose()


async def _health_check(database_url: str) -> dict:
    eng = build_async_engine(database_url)
    try:
        return await check_database(eng)
    finally:
        await eng.dispose()


def run_migration(
    *,
    database_url: str | None = None,
    target: str = "head",
    downgrade: str | None = None,
) -> int:
    effective_url = database_url or settings.DATABASE_URL
    cfg = _alembic_config(effective_url)
    tables, has_alembic = asyncio.run(_inspect_schema(effective_url))

    print(f"Database: {describe_database_url(effective_url)}")
    print(f"Tables before: {len(tables)}")

    if not has_alembic and BASELINE_TABLES.issubset(tables):
        print("Detected pre-Alembic baseline schema; stamping 0001_baseline safely.")
        command.stamp(cfg, "0001_baseline")

    if downgrade:
        print(f"Running alembic downgrade {downgrade}...")
        command.downgrade(cfg, downgrade)
    else:
        print(f"Running alembic upgrade {target}...")
        command.upgrade(cfg, target)

    after_tables, _ = asyncio.run(_inspect_schema(effective_url))
    health = asyncio.run(_health_check(effective_url))
    print(f"Tables after:  {len(after_tables)} ({sorted(after_tables)})")
    print(f"Health: {health['status']} ({health.get('latency_ms')} ms)")
    return 0 if health["status"] == "CONNECTED" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="AEGIS Alembic database migration runner")
    parser.add_argument("--database-url", default=None, help="Override DATABASE_URL")
    parser.add_argument("--target", default="head", help="Alembic upgrade target revision")
    parser.add_argument("--downgrade", default=None, help="Optional Alembic downgrade target")
    args = parser.parse_args()
    return run_migration(
        database_url=args.database_url,
        target=args.target,
        downgrade=args.downgrade,
    )


if __name__ == "__main__":
    raise SystemExit(main())
