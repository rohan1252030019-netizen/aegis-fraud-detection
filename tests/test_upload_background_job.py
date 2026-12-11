"""Regression tests for background ingestion of large uploads.

The original upload route held the request open for the whole pipeline. On a
100 MB dataset that exceeded the browser timeout while the progress bar sat at
90%. This test forces the async path and verifies that the job id is returned
immediately, that progress is real, and that the final metrics/warnings are
reported rather than fabricated.
"""
from __future__ import annotations

import asyncio
import io
import sys
import time
import uuid
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402  register all models
import app.main as main_mod  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.security import create_access_token, get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine, get_db  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.audit import IngestionJob  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization, User  # noqa: E402


def test_large_upload_returns_job_and_completes_with_real_progress(
    tmp_path: Path, monkeypatch
):
    db_file = tmp_path / f"bg_{uuid.uuid4().hex[:8]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def _setup():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_setup())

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
    # Force every non-empty upload through the background path and cap analysis.
    monkeypatch.setattr(settings, "INGEST_ASYNC_THRESHOLD_BYTES", 0)
    monkeypatch.setattr(settings, "INGESTION_ANALYSIS_MAX_ACCOUNTS", 1)
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "INGESTION_JOB_DIR", "jobs")

    app = main_mod.create_app()
    app.dependency_overrides[get_db] = _override_get_db
    client = TestClient(app)
    try:
        async def _seed():
            async with factory() as db:
                org = Organization(name="BG Bank", slug=f"bg-{uuid.uuid4().hex[:6]}")
                db.add(org)
                await db.flush()
                user = User(
                    org_id=org.id,
                    email=f"bg-{uuid.uuid4().hex[:6]}@test.local",
                    hashed_password=get_password_hash("AdminPass!123"),
                    full_name="BG Tester",
                    role=UserRole.ADMIN.value,
                )
                db.add(user)
                await db.commit()
                return org.id, user.id

        org_id, user_id = asyncio.run(_seed())
        token = create_access_token(
            {"sub": str(user_id), "org_id": str(org_id), "role": UserRole.ADMIN.value}
        )
        headers = {"Authorization": f"Bearer {token}"}

        csv_bytes = (
            "transaction_id,sender_account_id,receiver_account_id,amount,currency,timestamp\n"
            "BG_TX_1,ACC_A,ACC_B,5000.00,INR,2026-01-01T00:00:00Z\n"
            "BG_TX_2,ACC_B,ACC_C,4900.00,INR,2026-01-01T00:05:00Z\n"
            "BG_TX_3,ACC_C,ACC_A,4800.00,INR,2026-01-01T00:10:00Z\n"
            "BG_TX_4,ACC_A,ACC_D,4700.00,INR,2026-01-01T00:15:00Z\n"
        ).encode("utf-8")

        with client:
            response = client.post(
                "/api/v1/upload",
                headers=headers,
                files={"file": ("large_batch.csv", io.BytesIO(csv_bytes), "text/csv")},
            )
            assert response.status_code == 202, response.text
            body = response.json()
            assert body["status"] == "QUEUED"
            job_id = body["job_id"]

            final = None
            statuses = set()
            for _ in range(600):
                polled = client.get(f"/api/v1/upload/jobs/{job_id}", headers=headers)
                assert polled.status_code == 200, polled.text
                final = polled.json()
                statuses.add(final["status"])
                if final["status"] in {"COMPLETED", "FAILED"}:
                    break
                time.sleep(0.1)

            assert final is not None
            assert final["status"] == "COMPLETED", final
            assert final["progress"] == 100
            assert final["live"] is False
            assert final["metrics"]["transactions_inserted"] == 4
            assert final["metrics"]["accounts_analyzed"] == 1
            assert final["analysis"]["accounts_total"] == 4
            assert final["analysis"]["truncated"] is True
            assert any("Only 1 of 4 accounts" in warning for warning in final["warnings"])
            assert final["data_quality"]["records_received"] == 4
            assert "RUNNING" in statuses or "QUEUED" in statuses

            missing = client.get(
                f"/api/v1/upload/jobs/{uuid.uuid4()}", headers=headers
            )
            assert missing.status_code == 404

        async def _count():
            async with factory() as db:
                return (
                    await db.execute(
                        select(func.count())
                        .select_from(Transaction)
                        .where(Transaction.org_id == org_id)
                    )
                ).scalar_one()

        assert asyncio.run(_count()) == 4
    finally:
        asyncio.run(eng.dispose())


def test_persisted_running_job_is_reported_as_interrupted_after_restart(
    tmp_path: Path, monkeypatch
):
    """A job still RUNNING in the DB with no live state did not survive a restart."""
    db_file = tmp_path / f"stale_{uuid.uuid4().hex[:8]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

    async def _setup():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_setup())
    monkeypatch.setattr("app.db.database.AsyncSessionLocal", factory)
    monkeypatch.setattr("app.db.database.engine", eng)

    async def _seed():
        async with factory() as db:
            org = Organization(name="Stale Bank", slug=f"stale-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            stale = IngestionJob(
                org_id=org.id,
                filename="interrupted.csv",
                file_type="CSV",
                file_size_bytes=123,
                status="RUNNING",
            )
            db.add(stale)
            await db.commit()
            return org.id, stale.id

    org_id, job_id = asyncio.run(_seed())

    # A fresh manager has no in-memory state, exactly like a restarted process.
    from app.services.ingestion_jobs import IngestionJobManager

    payload = asyncio.run(IngestionJobManager().get(str(job_id), org_id))
    assert payload is not None
    assert payload["status"] == "FAILED"
    assert payload["live"] is False
    assert payload["recovered"] is True
    assert "restart" in payload["error"].lower()

    async def _status():
        async with factory() as db:
            return (
                await db.execute(
                    select(IngestionJob.status).where(IngestionJob.id == job_id)
                )
            ).scalar_one()

    assert asyncio.run(_status()) == "FAILED"
    asyncio.run(eng.dispose())
