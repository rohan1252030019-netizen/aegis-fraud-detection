"""Distributed investigation engine tests (Phase 2 failure matrix & leases)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import sys
from pathlib import Path
import uuid

import pandas as pd
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine  # noqa: E402
from app.models.job import InvestigationJobRecord, JobOutbox  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services.job_store import (  # noqa: E402
    JOB_STATUS_CANCELLED,
    JOB_STATUS_COMPLETED,
    JOB_STATUS_FAILED,
    JOB_STATUS_INTERRUPTED,
    JOB_STATUS_QUEUED,
    JOB_STATUS_RETRYING,
    JOB_STATUS_RUNNING,
    PermanentJobError,
    TransientJobError,
    claim_job_lease,
    create_job_with_outbox,
    dispatch_pending_outbox,
    finalize_job_with_lease,
    load_job_record,
    mark_cancelled,
    persist_job_snapshot,
    recover_interrupted_jobs,
    recover_stale_distributed_jobs,
)
from app.services.transaction_loader import load_account_subgraph_transactions  # noqa: E402
from app.worker.tasks import execute_claimed_job  # noqa: E402
from ml.pipeline_stages import PIPELINE_STAGES  # noqa: E402


def _factory(tmp_path: Path):
    db_file = tmp_path / f"dist_{uuid.uuid4().hex[:8]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def _init():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init())
    return eng, async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)


def _dummy_stages():
    return [{"stage": s["stage"], "label": s["label"], "status": "PENDING"} for s in PIPELINE_STAGES]


def _fake_pipeline(account_id: str, df: pd.DataFrame, *, progress_callback=None, cancellation_check=None):
    for s in PIPELINE_STAGES[1:-1]:
        if cancellation_check and cancellation_check():
            raise RuntimeError("cancelled cooperatively")
        if progress_callback:
            progress_callback(s["stage"], "RUNNING", {"label": s["label"]})
            progress_callback(s["stage"], "COMPLETED", {"duration_ms": 1.0})
    return {
        "investigation_id": f"INV_{uuid.uuid4().hex[:8]}",
        "account_id": account_id,
        "risk_profile": {
            "composite_score": 42.0,
            "risk_level": "MODERATE",
            "classification": "UNUSUAL",
            "temporal_score": 40.0,
            "behavioral_score": 35.0,
            "graph_score": 25.0,
            "historical_score": 0.0,
            "transformer_score": 0.0,
        },
        "temporal_evidence": {"score": 40.0},
        "behavioral_evidence": {"score": 35.0},
        "graph_evidence": {"score": 25.0},
        "model_versions": {"isolation_forest": "1.0.0"},
        "pipeline_trace": [
            {"stage": s["stage"], "status": "COMPLETED", "duration_ms": 1.0}
            for s in PIPELINE_STAGES[1:-1]
        ],
    }


def _empty_loader(db, org_id, account_id):
    async def _inner():
        return pd.DataFrame(), {"total_org_transactions": 0, "loaded_transactions": 0, "truncated": False}
    return _inner()


def test_idempotency_and_outbox_survives_redis_outage(tmp_path: Path):
    """Covers: API crash before broker send, Redis unavailable, recovery when broker returns, idempotency key."""
    eng, factory = _factory(tmp_path)

    async def _run():
        async with factory() as db:
            org = Organization(name="DistBank1", slug=f"db1-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            r1, c1 = await create_job_with_outbox(
                db,
                job_id="job-outbox-1",
                org_id=org.id,
                case_id="C1",
                account_id="ACC_1",
                stages=_dummy_stages(),
                execution_backend="celery",
                idempotency_key="req-key-123",
            )
            r2, c2 = await create_job_with_outbox(
                db,
                job_id="job-outbox-2",
                org_id=org.id,
                case_id="C1",
                account_id="ACC_1",
                stages=_dummy_stages(),
                execution_backend="celery",
                idempotency_key="req-key-123",
            )
            await db.commit()
            assert c1 is True and c2 is False
            assert r1.job_id == r2.job_id == "job-outbox-1"

        # Simulate Redis outage: enqueue raises ConnectionError; outbox preserves row cleanly
        def _broken_broker(job_id, payload):
            raise ConnectionError("Redis unreachable")

        res1 = await dispatch_pending_outbox(_broken_broker, session_factory=factory)
        assert res1["deferred"] == 1
        assert res1["dispatched"] == 0

        # Fast-forward available_at as if retry window elapsed & Redis recovers
        async with factory() as db:
            await db.execute(
                update(JobOutbox).values(available_at=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
            await db.commit()

        sent: list[str] = []

        def _healthy_broker(job_id, payload):
            sent.append(job_id)
            return "celery-task-abc"

        res2 = await dispatch_pending_outbox(_healthy_broker, session_factory=factory)
        assert res2["dispatched"] == 1
        assert sent == ["job-outbox-1"]
        rec = await load_job_record("job-outbox-1", session_factory=factory)
        assert rec is not None and rec.status == JOB_STATUS_QUEUED
        assert rec.celery_task_id == "celery-task-abc"

    asyncio.run(_run())
    asyncio.run(eng.dispose())


def test_competing_workers_and_duplicate_delivery_single_winner(tmp_path: Path):
    """Covers: duplicate task delivery & multiple workers attempting to claim the same job."""
    eng, factory = _factory(tmp_path)

    async def _run():
        async with factory() as db:
            org = Organization(name="DistBank2", slug=f"db2-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            await create_job_with_outbox(
                db,
                job_id="job-race-1",
                org_id=org.id,
                case_id="C2",
                account_id="ACC_2",
                stages=_dummy_stages(),
                execution_backend="celery",
            )
            await db.commit()

        tokens = await asyncio.gather(
            *[
                claim_job_lease("job-race-1", f"worker-{i}", session_factory=factory)
                for i in range(6)
            ]
        )
        winners = [t for t in tokens if t is not None]
        assert len(winners) == 1

        # Stale/other worker attempting to finalize with wrong lease_token must be rejected
        assert (
            await finalize_job_with_lease(
                "job-race-1",
                "forged-token",
                status=JOB_STATUS_COMPLETED,
                session_factory=factory,
            )
            is False
        )
        # Valid owner completes cleanly
        assert (
            await finalize_job_with_lease(
                "job-race-1",
                winners[0],
                status=JOB_STATUS_COMPLETED,
                result={"ok": True},
                session_factory=factory,
            )
            is True
        )

    asyncio.run(_run())
    asyncio.run(eng.dispose())


def test_worker_crash_lease_expiry_and_api_restart_separation(tmp_path: Path):
    """Covers: worker crash/lease expiry recovery, AND API restart leaves active distributed lease alone."""
    eng, factory = _factory(tmp_path)

    async def _run():
        async with factory() as db:
            org = Organization(name="DistBank3", slug=f"db3-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            # 1. Distributed job with expired lease (crashed worker)
            await create_job_with_outbox(
                db,
                job_id="job-expired",
                org_id=org.id,
                case_id="C3",
                account_id="ACC_3",
                stages=_dummy_stages(),
                execution_backend="celery",
                max_retries=2,
            )
            # 2. Healthy active distributed job on live remote worker
            await create_job_with_outbox(
                db,
                job_id="job-healthy-celery",
                org_id=org.id,
                case_id="C3",
                account_id="ACC_3B",
                stages=_dummy_stages(),
                execution_backend="celery",
            )
            # 3. Local in-process job orphaned when API restarts
            await persist_job_snapshot(
                db,
                {
                    "job_id": "job-local-orphan",
                    "case_id": "C3",
                    "account_id": "ACC_3C",
                    "status": JOB_STATUS_RUNNING,
                    "execution_backend": "local",
                },
                org.id,
            )
            await db.commit()

        await claim_job_lease("job-expired", "dead-worker", lease_seconds=5, session_factory=factory)
        await claim_job_lease("job-healthy-celery", "live-worker", lease_seconds=120, session_factory=factory)

        # Backdate expired lease
        async with factory() as db:
            await db.execute(
                update(InvestigationJobRecord)
                .where(InvestigationJobRecord.job_id == "job-expired")
                .values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=30))
            )
            await db.commit()

        recovery = await recover_interrupted_jobs(session_factory=factory)
        assert "job-local-orphan" in recovery["job_ids"]
        assert "job-expired" in recovery["stale_leases_recovered"]["requeued"]
        assert (await load_job_record("job-local-orphan", factory)).status == JOB_STATUS_INTERRUPTED
        assert (await load_job_record("job-healthy-celery", factory)).status == JOB_STATUS_RUNNING
        assert (await load_job_record("job-expired", factory)).status == JOB_STATUS_RETRYING

        # Simulate exhausting remaining retries -> dead-lettered
        async with factory() as db:
            await db.execute(
                update(InvestigationJobRecord)
                .where(InvestigationJobRecord.job_id == "job-expired")
                .values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1))
            )
            await db.commit()
        t2 = await claim_job_lease("job-expired", "worker-retry", lease_seconds=5, session_factory=factory)
        assert t2 is not None
        async with factory() as db:
            await db.execute(
                update(InvestigationJobRecord)
                .where(InvestigationJobRecord.job_id == "job-expired")
                .values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=10))
            )
            await db.commit()
        stale2 = await recover_stale_distributed_jobs(factory)
        assert "job-expired" in stale2["dead_lettered"]
        rec_dlq = await load_job_record("job-expired", factory)
        assert rec_dlq.status == JOB_STATUS_FAILED and rec_dlq.dead_lettered is True

    asyncio.run(_run())
    asyncio.run(eng.dispose())


def test_transient_retry_permanent_dlq_and_cancel_during_execution_or_retry(tmp_path: Path):
    """Covers: transient DB/network backoff, permanent failure DLQ, cancel during execution, cancel during retry."""
    eng, factory = _factory(tmp_path)

    async def _run():
        async with factory() as db:
            org = Organization(name="DistBank4", slug=f"db4-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            for jid in ("job-transient", "job-permanent", "job-cancel-exec", "job-cancel-retry"):
                await create_job_with_outbox(
                    db,
                    job_id=jid,
                    org_id=org.id,
                    case_id="C4",
                    account_id="ACC_4",
                    stages=_dummy_stages(),
                    execution_backend="celery",
                    max_retries=2,
                )
            await db.commit()

        # 1. Transient failure -> RETRYING -> cancel during retry prevents execution
        def _transient_fail(acc, df, **kwargs):
            raise TransientJobError("Temporary DB pool reset")

        out1 = await execute_claimed_job(
            "job-transient",
            worker_id="w-t",
            session_factory=factory,
            pipeline_fn=_transient_fail,
            tx_loader_fn=_empty_loader,
        )
        assert out1["outcome"] == "RETRY_SCHEDULED"
        rec_t = await load_job_record("job-transient", factory)
        assert rec_t.status == JOB_STATUS_RETRYING and rec_t.next_retry_at is not None

        # Cancel while RETRYING -> must move to CANCELLED and resist claiming
        await execute_claimed_job(
            "job-cancel-retry",
            worker_id="w-cr",
            session_factory=factory,
            pipeline_fn=_transient_fail,
            tx_loader_fn=_empty_loader,
        )
        assert await mark_cancelled("job-cancel-retry", "Cancelled during retry", factory)
        assert (await load_job_record("job-cancel-retry", factory)).status == JOB_STATUS_CANCELLED
        assert await claim_job_lease("job-cancel-retry", "w-late", session_factory=factory) is None

        # 2. Permanent failure -> immediate FAILED + dead_lettered
        def _perm_fail(acc, df, **kwargs):
            raise PermanentJobError("Invalid feature schema")

        out2 = await execute_claimed_job(
            "job-permanent",
            worker_id="w-p",
            session_factory=factory,
            pipeline_fn=_perm_fail,
            tx_loader_fn=_empty_loader,
        )
        assert out2["outcome"] == "DEAD_LETTERED"
        rec_p = await load_job_record("job-permanent", factory)
        assert rec_p.status == JOB_STATUS_FAILED and rec_p.dead_lettered is True

        # 3. Cancel requested while RUNNING -> worker cannot finalize as COMPLETED
        async def _cancel_mid_run():
            await asyncio.sleep(0.05)
            await mark_cancelled("job-cancel-exec", "User clicked cancel", factory)

        def _slow_pipeline(acc, df, **kwargs):
            import time as _t
            _t.sleep(0.15)
            return _fake_pipeline(acc, df, **kwargs)

        await asyncio.gather(
            execute_claimed_job(
                "job-cancel-exec",
                worker_id="w-ce",
                session_factory=factory,
                pipeline_fn=_slow_pipeline,
                tx_loader_fn=_empty_loader,
            ),
            _cancel_mid_run(),
        )
        rec_ce = await load_job_record("job-cancel-exec", factory)
        assert rec_ce.status == JOB_STATUS_CANCELLED

    asyncio.run(_run())
    asyncio.run(eng.dispose())


def test_bounded_subgraph_loader_prevents_unbounded_org_scan(tmp_path: Path):
    """Covers AUD-002 fix: subgraph query loads target account + neighbors up to ceiling cleanly."""
    eng, factory = _factory(tmp_path)

    async def _run():
        async with factory() as db:
            org = Organization(name="DistBank5", slug=f"db5-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            now = datetime.now(timezone.utc)
            # 15 unrelated noise txs + 3 target/neighbor txs
            for i in range(15):
                db.add(
                    Transaction(
                        org_id=org.id,
                        transaction_id=f"NOISE_{i}",
                        sender_account_id=f"OTHER_A_{i}",
                        receiver_account_id=f"OTHER_B_{i}",
                        amount=Decimal("100.00"),
                        timestamp=now - timedelta(minutes=i),
                    )
                )
            db.add(
                Transaction(
                    org_id=org.id,
                    transaction_id="TARGET_1",
                    sender_account_id="SUSPECT_X",
                    receiver_account_id="HOP_1",
                    amount=Decimal("9000.00"),
                    timestamp=now,
                )
            )
            db.add(
                Transaction(
                    org_id=org.id,
                    transaction_id="HOP_TX_1",
                    sender_account_id="HOP_1",
                    receiver_account_id="MULE_EXIT",
                    amount=Decimal("8800.00"),
                    timestamp=now + timedelta(seconds=10),
                )
            )
            await db.commit()

            df, meta = await load_account_subgraph_transactions(
                db, org.id, "SUSPECT_X", max_rows=5
            )
            assert meta["total_org_transactions"] == 17
            assert meta["direct_transactions"] == 1
            assert set(df["transaction_id"]) == {"TARGET_1", "HOP_TX_1"}
            assert meta["truncated"] is True

    asyncio.run(_run())
    asyncio.run(eng.dispose())
