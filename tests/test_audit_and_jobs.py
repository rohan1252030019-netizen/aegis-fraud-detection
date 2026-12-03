"""Tamper-evident audit chain and durable investigation job tests."""
from __future__ import annotations

import asyncio
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402  register all models
from app.db.base import Base  # noqa: E402
from app.models.audit_log import AuditEvent  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services.audit_log import (  # noqa: E402
    GENESIS_HASH,
    append_event,
    list_events,
    verify_chain,
)
from app.services.job_store import (  # noqa: E402
    load_job_record,
    mark_cancelled,
    persist_job_snapshot,
    record_to_dict,
    recover_interrupted_jobs,
    status_counts,
)


def _session_factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'audit.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        return async_sessionmaker(engine, expire_on_commit=False)

    factory = asyncio.run(setup())
    return engine, factory


def _snapshot(job_id: str, status: str, **overrides):
    now = datetime.now(timezone.utc).isoformat()
    snapshot = {
        "job_id": job_id,
        "case_id": "CASE-TEST",
        "account_id": "ACC_TEST",
        "status": status,
        "current_stage": "DATA_INGESTION",
        "current_stage_label": "Ingesting...",
        "started_at": now,
        "completed_at": now if status in {"COMPLETED", "FAILED", "CANCELLED"} else None,
        "elapsed_ms": 12.5,
        "stages": [{"stage": "DATA_INGESTION", "status": "COMPLETED"}],
        "error": None,
        "failed_stage": None,
        "result": None,
    }
    snapshot.update(overrides)
    return snapshot


def test_audit_chain_appends_and_verifies(tmp_path):
    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org = Organization(name="Bank A", slug=f"a-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()

            first = await append_event(
                db,
                org_id=org.id,
                actor_id="user-1",
                actor_email="analyst@bank-a.test",
                action="AUTH_LOGIN",
                entity_type="USER",
                entity_id="user-1",
                payload={"role": "ANALYST"},
            )
            second = await append_event(
                db,
                org_id=org.id,
                action="CASE_DECISION",
                entity_type="CASE",
                entity_id="CASE-1",
                payload={"decision": "TRUE_POSITIVE"},
            )
            third = await append_event(
                db,
                org_id=org.id,
                action="INVESTIGATION_COMPLETED",
                entity_type="INVESTIGATION",
                entity_id="job-1",
                outcome="SUCCESS",
                payload={"score": 71.5},
            )
            await db.commit()

            assert first.seq == 1
            assert first.prev_hash == GENESIS_HASH
            assert second.seq == 2
            assert second.prev_hash == first.entry_hash
            assert third.seq == 3
            assert third.prev_hash == second.entry_hash
            assert len({first.entry_hash, second.entry_hash, third.entry_hash}) == 3

            chain = await verify_chain(db, org.id)
            assert chain["status"] == "VERIFIED", chain
            assert chain["events"] == 3
            assert chain["head_hash"] == third.entry_hash

            rows, total = await list_events(db, org.id, page=1, page_size=2)
            assert total == 3
            assert [row.seq for row in rows] == [3, 2]

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_audit_chain_detects_content_tampering(tmp_path):
    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org = Organization(name="Bank B", slug=f"b-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()
            await append_event(
                db, org_id=org.id, action="AUTH_LOGIN", entity_type="USER"
            )
            await append_event(
                db, org_id=org.id, action="CASE_DECISION", entity_type="CASE"
            )
            await db.commit()

            # Rewrite the stored action without recomputing the hash.
            await db.execute(
                update(AuditEvent)
                .where(AuditEvent.chain_id == str(org.id), AuditEvent.seq == 1)
                .values(action="TAMPERED")
            )
            await db.commit()

            chain = await verify_chain(db, org.id)
            assert chain["status"] == "BROKEN", chain
            assert chain["first_broken_seq"] == 1
            assert "hash" in chain["reason"].lower()

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_audit_chain_detects_deleted_entry(tmp_path):
    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org = Organization(name="Bank C", slug=f"c-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()
            for index in range(3):
                await append_event(
                    db,
                    org_id=org.id,
                    action=f"ACTION_{index}",
                    entity_type="TEST",
                )
            await db.commit()

            await db.execute(
                delete(AuditEvent).where(
                    AuditEvent.chain_id == str(org.id), AuditEvent.seq == 2
                )
            )
            await db.commit()

            chain = await verify_chain(db, org.id)
            assert chain["status"] == "BROKEN", chain
            assert chain["first_broken_seq"] == 3
            assert "gap" in chain["reason"].lower()

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_audit_chains_are_tenant_isolated(tmp_path):
    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org_a = Organization(name="Bank A", slug=f"a-{uuid.uuid4().hex[:8]}")
            org_b = Organization(name="Bank B", slug=f"b-{uuid.uuid4().hex[:8]}")
            db.add_all([org_a, org_b])
            await db.flush()

            await append_event(
                db, org_id=org_a.id, action="AUTH_LOGIN", entity_type="USER"
            )
            await append_event(
                db, org_id=org_b.id, action="AUTH_LOGIN", entity_type="USER"
            )
            await append_event(
                db, org_id=org_b.id, action="AUTH_LOGOUT", entity_type="USER"
            )
            await db.commit()

            chain_a = await verify_chain(db, org_a.id)
            chain_b = await verify_chain(db, org_b.id)
            assert chain_a["events"] == 1
            assert chain_b["events"] == 2

            rows_a, total_a = await list_events(db, org_a.id)
            assert total_a == 1
            assert all(row.chain_id == str(org_a.id) for row in rows_a)

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_empty_chain_is_reported_explicitly(tmp_path):
    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org = Organization(name="Bank D", slug=f"d-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()
            await db.commit()

            chain = await verify_chain(db, org.id)
            assert chain["status"] == "EMPTY"
            assert chain["events"] == 0
            assert chain["head_hash"] is None

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_job_snapshot_persists_and_reloads(tmp_path):
    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org = Organization(name="Bank E", slug=f"e-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()

            job_id = str(uuid.uuid4())
            await persist_job_snapshot(
                db, _snapshot(job_id, "PENDING"), org.id
            )
            await db.commit()

        async with factory() as db:
            await persist_job_snapshot(
                db,
                _snapshot(
                    job_id,
                    "COMPLETED",
                    result={"risk_profile": {"composite_score": 63.8}},
                    elapsed_ms=812.0,
                ),
                org.id,
            )
            await db.commit()

        record = await load_job_record(job_id, factory)
        assert record is not None
        assert record.status == "COMPLETED"
        assert record.result["risk_profile"]["composite_score"] == 63.8

        payload = record_to_dict(record)
        assert payload["live"] is False
        assert payload["source"] == "database"
        assert payload["recovered"] is False
        assert payload["elapsed_ms"] == 812.0

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_cancellation_cannot_be_overwritten_by_a_worker(tmp_path):
    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org = Organization(name="Bank F", slug=f"f-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()
            job_id = str(uuid.uuid4())
            await persist_job_snapshot(db, _snapshot(job_id, "CANCELLED"), org.id)
            await db.commit()

        async with factory() as db:
            # A worker that had not noticed the cancel tries to publish progress.
            await persist_job_snapshot(db, _snapshot(job_id, "RUNNING"), org.id)
            await db.commit()

        record = await load_job_record(job_id, factory)
        assert record is not None
        assert record.status == "CANCELLED"

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_restart_recovery_marks_orphans_interrupted(tmp_path):
    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org = Organization(name="Bank G", slug=f"g-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()
            running_id = str(uuid.uuid4())
            pending_id = str(uuid.uuid4())
            done_id = str(uuid.uuid4())
            await persist_job_snapshot(db, _snapshot(running_id, "RUNNING"), org.id)
            await persist_job_snapshot(db, _snapshot(pending_id, "PENDING"), org.id)
            await persist_job_snapshot(
                db, _snapshot(done_id, "COMPLETED", result={"ok": True}), org.id
            )
            await db.commit()

        recovery = await recover_interrupted_jobs(factory)
        assert recovery["interrupted"] == 2
        assert set(recovery["job_ids"]) == {running_id, pending_id}

        running = await load_job_record(running_id, factory)
        done = await load_job_record(done_id, factory)
        assert running is not None and running.status == "INTERRUPTED"
        assert running.recovered_at is not None
        assert "restarted" in (running.error or "").lower()
        assert done is not None and done.status == "COMPLETED"
        assert done.recovered_at is None

        counts = await status_counts(org.id, factory)
        assert counts["INTERRUPTED"] == 2
        assert counts["COMPLETED"] == 1

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_terminal_job_cannot_be_cancelled(tmp_path):
    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org = Organization(name="Bank H", slug=f"h-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()
            job_id = str(uuid.uuid4())
            await persist_job_snapshot(db, _snapshot(job_id, "COMPLETED"), org.id)
            await db.commit()

        assert await mark_cancelled(job_id, "cancel", factory) is False
        record = await load_job_record(job_id, factory)
        assert record is not None and record.status == "COMPLETED"

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_audit_api_is_tenant_scoped(tmp_path):
    from app.api.v1.audit import get_audit_events, verify_audit_chain
    from app.core.dependencies import AuthContext

    engine, factory = _session_factory(tmp_path)

    async def run():
        async with factory() as db:
            org = Organization(name="Bank I", slug=f"i-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()
            await append_event(
                db,
                org_id=org.id,
                actor_email="analyst@bank-i.test",
                action="AUTH_LOGIN",
                entity_type="USER",
            )
            await append_event(
                db, org_id=org.id, action="CASE_DECISION", entity_type="CASE"
            )
            await db.commit()

            auth = AuthContext(user=None, org_id=org.id, role="ANALYST")
            page = await get_audit_events(
                auth, db, page=1, page_size=50, action=None, entity_type=None
            )
            assert page["total"] == 2
            assert page["chain_id"] == str(org.id)
            assert page["items"][0]["seq"] == 2
            assert page["items"][0]["entry_hash"]

            filtered = await get_audit_events(
                auth, db, page=1, page_size=50, action="AUTH_LOGIN", entity_type=None
            )
            assert filtered["total"] == 1
            assert filtered["items"][0]["action"] == "AUTH_LOGIN"

            chain = await verify_audit_chain(auth, db)
            assert chain["status"] == "VERIFIED"
            assert chain["events"] == 2

    asyncio.run(run())
    asyncio.run(engine.dispose())

