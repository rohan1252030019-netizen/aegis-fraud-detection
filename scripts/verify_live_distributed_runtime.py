"""Live Docker Compose Distributed Runtime Probe for AEGIS (Task 5 Verification).

Runs INSIDE the running Compose network (executed via `docker compose exec -T api python -`)
to test real Redis 7 + real PostgreSQL 16 + live Celery Worker + live Celery Beat:
1. Enqueues a real investigation job via transactional outbox -> live Celery worker executes & completes it.
2. Tests duplicate Celery task delivery idempotency (second execution causes no duplicate DB rows).
3. Tests expired RUNNING lease recovery (`recover_stale_distributed_jobs`) & stale worker fencing.
4. Tests CANCEL_REQUESTED cooperative cancellation protection (returns False on finalize, status CANCELLED).
5. Tests concurrent organization-isolated audit writes & checkpoint verification.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import uuid

from sqlalchemy import select, update

from app.core.security import get_password_hash
from app.db.database import AsyncSessionLocal
from app.models.audit import Investigation
from app.models.enums import UserRole
from app.models.job import InvestigationJobRecord
from app.models.transaction import Transaction
from app.models.user import Organization, User
from app.services.audit_log import append_event, verify_chain
from app.services.job_store import (
    JOB_STATUS_CANCELLED,
    JOB_STATUS_COMPLETED,
    claim_job_lease,
    create_job_with_outbox,
    dispatch_pending_outbox,
    finalize_job_with_lease,
    load_job_record,
    mark_cancelled,
    recover_stale_distributed_jobs,
)
from app.worker.tasks import _enqueue_celery_task, run_investigation_task
from ml.pipeline_stages import PIPELINE_STAGES


def _stages():
    return [{"stage": s["stage"], "label": s["label"], "status": "PENDING"} for s in PIPELINE_STAGES]


async def _setup_org_and_transactions() -> tuple[str, str, str]:
    slug = f"compose-verify-{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as db:
        org = Organization(name=f"Compose Bank {slug}", slug=slug)
        db.add(org)
        await db.flush()
        user = User(
            org_id=org.id,
            email=f"ops+{slug}@aegis.local",
            full_name="Compose Verify Ops",
            hashed_password=get_password_hash("ComposeVerify!2026"),
            role=UserRole.ADMIN,
            is_active=True,
        )
        db.add(user)
        await db.flush()

        acc = f"ACC_COMP_{uuid.uuid4().hex[:6]}"
        base_t = datetime.now(timezone.utc) - timedelta(hours=4)
        for i in range(8):
            db.add(
                Transaction(
                    org_id=org.id,
                    transaction_id=f"TX_{slug}_{i}",
                    sender_account_id=acc if i % 2 == 0 else f"SRC_{i}",
                    receiver_account_id=f"DST_{i}" if i % 2 == 0 else acc,
                    amount=float(1200 + i * 250),
                    timestamp=base_t + timedelta(minutes=i * 15),
                    is_flagged=False,
                )
            )
        await db.commit()
        return str(org.id), str(user.id), acc


async def _verify() -> dict:
    org_id, user_id, acc = await _setup_org_and_transactions()
    report: dict = {"org_id": org_id, "account_id": acc, "checks": {}}

    # 1. Transactional Outbox -> Live Redis Broker -> Live Celery Worker Completion
    job1 = f"job_live_{uuid.uuid4().hex[:10]}"
    case1 = f"CASE_LIVE_{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as db:
        await create_job_with_outbox(
            db,
            job_id=job1,
            org_id=org_id,
            case_id=case1,
            account_id=acc,
            stages=_stages(),
            execution_backend="celery",
        )
        await db.commit()
    dispatched = await dispatch_pending_outbox(_enqueue_celery_task, batch_size=10)
    assert dispatched["dispatched"] >= 1

    final_status = None
    for _ in range(90):
        rec = await load_job_record(job1)
        if rec and rec.status == JOB_STATUS_COMPLETED:
            final_status = rec.status
            break
        await asyncio.sleep(0.5)
    assert final_status == JOB_STATUS_COMPLETED, f"Live worker did not complete {job1}"

    async with AsyncSessionLocal() as db:
        invs = (await db.execute(select(Investigation).where(Investigation.account_id == acc))).scalars().all()
        assert len(invs) == 1, f"Expected 1 investigation row, found {len(invs)}"
    report["checks"]["1_live_celery_worker_outbox_completion"] = "PASS"

    # 2. Duplicate delivery idempotency (second task delivery for completed job)
    dup_res = run_investigation_task.apply_async(args=[job1, "dup-check"]).get(timeout=30)
    async with AsyncSessionLocal() as db:
        invs_after = (await db.execute(select(Investigation).where(Investigation.account_id == acc))).scalars().all()
        assert len(invs_after) == 1, f"Duplicate delivery altered count: {len(invs_after)}"
    report["checks"]["2_duplicate_delivery_no_duplicate_side_effects"] = {
        "status": "PASS",
        "worker_reply": dup_res,
    }

    # 3. Stale lease fencing + expired lease recovery against PostgreSQL
    job3 = f"job_lease_{uuid.uuid4().hex[:10]}"
    case3 = f"CASE_LEASE_{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as db:
        await create_job_with_outbox(
            db,
            job_id=job3,
            org_id=org_id,
            case_id=case3,
            account_id=acc,
            stages=_stages(),
            execution_backend="celery",
        )
        await db.commit()
    stale_token = await claim_job_lease(job3, "worker-old")
    assert stale_token is not None

    async with AsyncSessionLocal() as db:
        await db.execute(
            update(InvestigationJobRecord)
            .where(InvestigationJobRecord.job_id == job3)
            .values(lease_expires_at=datetime.now(timezone.utc) - timedelta(seconds=60))
        )
        await db.commit()

    rec_summary = await recover_stale_distributed_jobs()
    assert job3 in rec_summary["requeued"] or job3 in rec_summary["dead_lettered"]

    fenced = await finalize_job_with_lease(
        job3, stale_token, status=JOB_STATUS_COMPLETED, result={"stale": True}
    )
    assert fenced is False

    # Clear retry backoff window cleanly and reclaim with new worker
    async with AsyncSessionLocal() as db:
        await db.execute(
            update(InvestigationJobRecord)
            .where(InvestigationJobRecord.job_id == job3)
            .values(next_retry_at=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        await db.commit()

    reclaimed_token = await claim_job_lease(job3, "worker-new")
    assert reclaimed_token is not None and reclaimed_token != stale_token
    report["checks"]["3_lease_expiry_and_stale_worker_fencing"] = "PASS"

    # 4. Cancellation race protection (CANCEL_REQUESTED blocks completion -> transitions to CANCELLED)
    job4 = f"job_cancel_{uuid.uuid4().hex[:10]}"
    case4 = f"CASE_CANCEL_{uuid.uuid4().hex[:8]}"
    async with AsyncSessionLocal() as db:
        await create_job_with_outbox(
            db,
            job_id=job4,
            org_id=org_id,
            case_id=case4,
            account_id=acc,
            stages=_stages(),
            execution_backend="celery",
        )
        await db.commit()
    c_token = await claim_job_lease(job4, "worker-c")
    assert c_token is not None
    await mark_cancelled(job4, "Operator cancellation test")
    await finalize_job_with_lease(
        job4, c_token, status=JOB_STATUS_COMPLETED, result={"x": 1}
    )
    rec4 = await load_job_record(job4)
    assert rec4 is not None and rec4.status == JOB_STATUS_CANCELLED and rec4.result is None
    report["checks"]["4_cancellation_race_protection"] = "PASS"

    # 5. Concurrent tenant-isolated audit writes in Compose PG
    async def _write_audit(i: int):
        async with AsyncSessionLocal() as db:
            await append_event(
                db, org_id=org_id, action="COMPOSE_AUDIT", entity_type="JOB", entity_id=f"J_{i}"
            )
            await db.commit()

    await asyncio.gather(*[_write_audit(i) for i in range(8)])
    async with AsyncSessionLocal() as db:
        chain_res = await verify_chain(db, org_id)
        assert chain_res["status"] == "VERIFIED", chain_res
    report["checks"]["5_concurrent_audit_hash_chain_integrity"] = {
        "status": "PASS",
        "events": chain_res["events"],
    }

    return report


def main() -> int:
    res = asyncio.run(_verify())
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
