"""Regression tests for multi-tenant /upload uniqueness & CORS-safe 500 exception responses."""
from __future__ import annotations

import asyncio
import io
from pathlib import Path
import sqlite3
import sys
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.main as main_mod  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.database import build_async_engine, get_db  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.user import Organization, User  # noqa: E402


def test_legacy_sqlite_migration_allows_cross_org_upload_and_preserves_cors_on_500(
    tmp_path: Path, monkeypatch
):
    db_file = tmp_path / f"legacy_{uuid.uuid4().hex[:8]}.db"

    # Seed a legacy pre-0005 SQLite database with global UNIQUE on account_id & transaction_id
    # stamped at 0004_xrpl_cursors so 0005 rebuilds them into tenant-scoped composite constraints.
    alembic_cfg = Config(str(ROOT / "apps" / "api" / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(ROOT / "apps" / "api" / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file.as_posix()}")
    command.upgrade(alembic_cfg, "0004_xrpl_cursors")

    con = sqlite3.connect(db_file)
    con.execute("DROP TABLE transactions")
    con.execute("DROP TABLE accounts")
    con.execute(
        """
        CREATE TABLE accounts (
            id TEXT PRIMARY KEY,
            org_id TEXT,
            account_id TEXT UNIQUE,
            account_type TEXT,
            classification TEXT,
            risk_level TEXT,
            individual_risk_score REAL,
            network_risk_score REAL,
            composite_risk_score REAL,
            total_transactions INTEGER,
            total_sent REAL,
            total_received REAL,
            first_seen TEXT,
            last_seen TEXT,
            is_watchlisted INTEGER DEFAULT 0,
            watchlist_reason TEXT,
            is_false_positive INTEGER DEFAULT 0,
            created_at TEXT,
            updated_at TEXT
        )
        """
    )
    con.execute(
        """
        CREATE TABLE transactions (
            id TEXT PRIMARY KEY,
            org_id TEXT,
            transaction_id TEXT UNIQUE,
            sender_account_id TEXT,
            receiver_account_id TEXT,
            amount REAL,
            currency TEXT,
            transaction_type TEXT,
            timestamp TEXT,
            is_flagged INTEGER DEFAULT 0,
            risk_score REAL,
            risk_level TEXT,
            metadata_json TEXT,
            created_at TEXT
        )
        """
    )
    con.commit()
    con.close()

    # Run upgrade head -> triggers 0005_tenant_unique_accounts_transactions
    command.upgrade(alembic_cfg, "head")

    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setattr(main_mod, "AsyncSessionLocal", factory)
    monkeypatch.setattr("app.db.database.engine", eng)
    monkeypatch.setattr("app.db.database.AsyncSessionLocal", factory)

    app = main_mod.create_app()
    app.dependency_overrides[get_db] = _override_get_db

    # Register a test route raising an unexpected RuntimeError to verify CORS headers on HTTP 500
    @app.get("/_test/boom")
    async def _boom():
        raise RuntimeError("simulated internal failure")

    client = TestClient(app, raise_server_exceptions=False)
    try:
        async def _seed():
            async with factory() as db:
                org1 = Organization(name="OrgOne", slug=f"o1-{uuid.uuid4().hex[:6]}")
                org2 = Organization(name="OrgTwo", slug=f"o2-{uuid.uuid4().hex[:6]}")
                db.add_all([org1, org2])
                await db.flush()
                u1 = User(
                    org_id=org1.id,
                    email="u1@org1.test",
                    hashed_password=get_password_hash("AdminPass!123"),
                    full_name="User One",
                    role=UserRole.ADMIN.value,
                )
                u2 = User(
                    org_id=org2.id,
                    email="u2@org2.test",
                    hashed_password=get_password_hash("AdminPass!123"),
                    full_name="User Two",
                    role=UserRole.ADMIN.value,
                )
                db.add_all([u1, u2])
                await db.commit()
                return (org1.id, u1.id), (org2.id, u2.id)

        (o1, u1), (o2, u2) = asyncio.run(_seed())
        tok1 = create_access_token({"sub": str(u1), "org_id": str(o1), "role": UserRole.ADMIN.value})
        tok2 = create_access_token({"sub": str(u2), "org_id": str(o2), "role": UserRole.ADMIN.value})

        csv_bytes = (
            b"transaction_id,sender_account_id,receiver_account_id,amount,currency,timestamp\n"
            b"TXN_SHARED_001,ACC_SHARED_A,ACC_SHARED_B,5000.00,INR,2026-01-01T00:00:00Z\n"
            b"TXN_SHARED_002,ACC_SHARED_B,ACC_SHARED_C,4900.00,INR,2026-01-01T00:05:00Z\n"
        )

        with client:
            r1 = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {tok1}", "Origin": "http://localhost:3000"},
                files={"file": ("batch.csv", io.BytesIO(csv_bytes), "text/csv")},
            )
            assert r1.status_code == 200, r1.text
            assert r1.json()["ingestion"]["inserted"] == 2

            # Same transaction_ids and account_ids uploaded under OrgTwo must succeed cleanly!
            r2 = client.post(
                "/api/v1/upload",
                headers={"Authorization": f"Bearer {tok2}", "Origin": "http://localhost:3000"},
                files={"file": ("batch.csv", io.BytesIO(csv_bytes), "text/csv")},
            )
            assert r2.status_code == 200, r2.text
            assert r2.json()["ingestion"]["inserted"] == 2

            # Unhandled 500 error must retain CORS header so browser does not misreport unreachable API
            boom = client.get("/_test/boom", headers={"Origin": "http://localhost:3000"})
            assert boom.status_code == 500
            assert boom.headers.get("access-control-allow-origin") == "http://localhost:3000"
    finally:
        asyncio.run(eng.dispose())
