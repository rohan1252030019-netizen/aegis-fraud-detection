"""AEGIS - Database engine setup.

Supported configurations:
- ``sqlite+aiosqlite:///./aegis.db`` for optional lightweight local development
  (relative paths are resolved against ``apps/api``).
- ``postgresql+asyncpg://user:pass@host:5432/db`` for production, with async
  connection pooling, connect/command timeouts, explicit transaction boundaries,
  and pool pre-ping health checks.
"""
from __future__ import annotations

import re
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings

API_DIR = Path(__file__).resolve().parents[2]


def normalize_database_url(url: str) -> str:
    """Return a SQLAlchemy async URL without changing the caller's intent."""
    value = (url or "").strip()
    if not value:
        raise ValueError("DATABASE_URL must not be empty")
    if value.startswith("postgres://"):
        value = "postgresql+asyncpg://" + value[len("postgres://") :]
    elif value.startswith("postgresql://"):
        value = "postgresql+asyncpg://" + value[len("postgresql://") :]
    elif value.startswith("sqlite:///") and not value.startswith("sqlite+aiosqlite:///"):
        value = "sqlite+aiosqlite:///" + value[len("sqlite:///") :]
    return value


def is_sqlite_url(url: str) -> bool:
    return normalize_database_url(url).startswith("sqlite")


def resolve_sqlite_url(url: str) -> str:
    """Resolve a relative SQLite path against ``apps/api``."""
    normalized = normalize_database_url(url)
    if not normalized.startswith("sqlite+aiosqlite:///"):
        return normalized
    raw = normalized[len("sqlite+aiosqlite:///") :]
    if raw in {"", ":memory:"}:
        return normalized
    path = Path(raw)
    if path.is_absolute():
        return normalized
    absolute = (API_DIR / path).resolve()
    return "sqlite+aiosqlite:///" + str(absolute).replace("\\", "/")


def engine_options(url: str) -> dict[str, Any]:
    """Connection-pool options appropriate to the database dialect."""
    if is_sqlite_url(url):
        return {
            "connect_args": {"check_same_thread": False, "timeout": 30},
            "pool_pre_ping": True,
        }
    return {
        "pool_size": settings.DB_POOL_SIZE,
        "max_overflow": settings.DB_MAX_OVERFLOW,
        "pool_recycle": settings.DB_POOL_RECYCLE_SECONDS,
        "pool_timeout": settings.DB_POOL_TIMEOUT_SECONDS,
        "pool_pre_ping": True,
    }


def build_async_engine(url: str, *, echo: bool | None = None) -> AsyncEngine:
    """Create a configured AsyncEngine with dialect-safe pool and timeouts."""
    resolved = resolve_sqlite_url(url)
    opts = dict(engine_options(resolved))
    if not is_sqlite_url(resolved):
        opts["connect_args"] = {
            "timeout": settings.DB_CONNECT_TIMEOUT_SECONDS,
            "command_timeout": settings.DB_COMMAND_TIMEOUT_SECONDS,
        }
    async_engine = create_async_engine(
        resolved,
        echo=settings.DB_ECHO if echo is None else echo,
        **opts,
    )
    if (
        is_sqlite_url(resolved)
        and async_engine.url.database not in {None, "", ":memory:"}
        and async_engine.url.query.get("mode") != "memory"
    ):
        event.listen(async_engine.sync_engine, "connect", _enable_sqlite_wal)
    return async_engine


def _enable_sqlite_wal(connection: Any, _record: Any) -> None:
    """Keep status and authentication reads available during bulk writes."""
    cursor = connection.cursor()
    try:
        cursor.execute("PRAGMA journal_mode")
        if cursor.fetchone()[0].lower() != "wal":
            cursor.execute("PRAGMA journal_mode=WAL")
            if cursor.fetchone()[0].lower() != "wal":
                raise RuntimeError("Could not enable SQLite WAL for the local database")
    finally:
        cursor.close()


DATABASE_URL = resolve_sqlite_url(settings.DATABASE_URL)

engine = build_async_engine(DATABASE_URL)

AsyncSessionLocal = async_sessionmaker(
    engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
)


def describe_database_url(url: str | None = None) -> str:
    """Return a credential-free description of the configured database."""
    value = url or DATABASE_URL
    if is_sqlite_url(value):
        return value
    return re.sub(r"//[^/@]+@", "//***@", value)


async def init_db(target_engine: AsyncEngine | None = None) -> None:
    """Create missing tables. Idempotent; used by dev startup and test fixtures."""
    from app.db.base import Base
    import app.models  # noqa: F401  register all models

    active_engine = target_engine or engine
    async with active_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def check_database(target_engine: AsyncEngine | None = None) -> dict[str, Any]:
    """Execute a real database round-trip and return honest health and pool info."""
    active_engine = target_engine or engine
    target_url = str(active_engine.url)
    started = time.monotonic()
    try:
        async with active_engine.connect() as conn:
            result = await conn.execute(text("SELECT 1"))
            result.scalar_one()
            server_version: str | None = None
            if active_engine.dialect.name == "postgresql":
                ver_res = await conn.execute(text("SELECT current_setting('server_version')"))
                server_version = str(ver_res.scalar_one())
            else:
                ver_res = await conn.execute(text("SELECT sqlite_version()"))
                server_version = str(ver_res.scalar_one())

        pool_info: dict[str, Any] = {}
        pool = active_engine.sync_engine.pool
        if hasattr(pool, "size"):
            try:
                pool_info = {
                    "size": pool.size(),
                    "checked_in": pool.checkedin(),
                    "checked_out": pool.checkedout(),
                    "overflow": pool.overflow(),
                }
            except Exception:
                pool_info = {}

        return {
            "status": "CONNECTED",
            "dialect": active_engine.dialect.name,
            "server_version": server_version,
            "url": describe_database_url(target_url),
            "latency_ms": round((time.monotonic() - started) * 1000, 2),
            "persistent": not is_sqlite_url(target_url),
            "pool": pool_info,
        }
    except Exception as exc:
        return {
            "status": "UNAVAILABLE",
            "dialect": active_engine.dialect.name,
            "url": describe_database_url(target_url),
            "latency_ms": round((time.monotonic() - started) * 1000, 2),
            "error": f"{type(exc).__name__}: {exc}",
            "persistent": not is_sqlite_url(target_url),
        }


@asynccontextmanager
async def transaction_scope(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> AsyncGenerator[AsyncSession, None]:
    """Explicit transaction boundary guaranteeing rollback on error."""
    factory = session_factory or AsyncSessionLocal
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with transaction_scope() as session:
        yield session
