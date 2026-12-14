"""AEGIS - Distributed Investigation Job Manager.

Submits investigations durably into PostgreSQL (with an outbox record committed
in the same transaction) and dispatches execution to Celery + Redis when active,
or to a leased local worker runner when ``EXECUTION_BACKEND=local`` (or ``auto``
with no Redis broker available in lightweight single-node dev).

PostgreSQL remains the authoritative job state store in all modes.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import uuid

from app.core.config import settings
from app.db.database import AsyncSessionLocal
from app.services.job_store import (
    TERMINAL_STATUSES,
    create_job_with_outbox,
    dispatch_pending_outbox,
    list_job_records,
    load_job_record,
    mark_cancelled,
    persist_job_snapshot,
    queue_diagnostics,
    record_to_dict,
    recover_interrupted_jobs,
)
from app.worker.celery_app import celery_app, check_redis_broker
from app.worker.tasks import _enqueue_celery_task, execute_claimed_job
from ml.pipeline_stages import PIPELINE_STAGES

STAGE_DEFINITIONS = PIPELINE_STAGES


def _build_initial_stages() -> List[Dict[str, Any]]:
    return [
        {
            "stage": s["stage"],
            "label": s["label"],
            "status": "PENDING",
            "started_at": None,
            "completed_at": None,
            "duration_ms": None,
            "input_count": None,
            "output_count": None,
            "error": None,
        }
        for s in STAGE_DEFINITIONS
    ]


class InvestigationJob:
    """In-memory handle used by local dev/unit tests while DB stays authoritative."""

    def __init__(self, case_id: str, account_id: str, org_id: Any):
        self.job_id = str(uuid.uuid4())
        self.case_id = case_id
        self.account_id = account_id
        self.org_id = org_id
        self.status = "PENDING"
        self.current_stage = "DATA_INGESTION"
        self.current_stage_label = "Initializing investigation pipeline..."
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.completed_at: Optional[str] = None
        self.elapsed_ms: float = 0.0
        self.stages: List[Dict[str, Any]] = _build_initial_stages()
        self.result: Optional[Dict[str, Any]] = None
        self.error: Optional[str] = None
        self.failed_stage: Optional[str] = None
        self.execution_backend: str = "local"
        self.is_cancelled: bool = False
        self.persistence_error: Optional[str] = None
        self._task: Optional[asyncio.Task] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "case_id": self.case_id,
            "account_id": self.account_id,
            "status": self.status,
            "current_stage": self.current_stage,
            "current_stage_label": self.current_stage_label,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "elapsed_ms": self.elapsed_ms,
            "stages": self.stages,
            "error": self.error,
            "failed_stage": self.failed_stage,
            "result": self.result,
            "live": self.status not in TERMINAL_STATUSES,
            "source": "database" if self.execution_backend == "celery" else "memory",
            "execution_backend": self.execution_backend,
            "recovered": False,
            "persistence_error": self.persistence_error,
        }


class PersistedJobView:
    """Read-only view backed directly by ``investigation_jobs``."""

    def __init__(self, record):
        self._record = record
        self.job_id = record.job_id
        self.org_id = record.org_id
        self.case_id = record.case_id
        self.account_id = record.account_id
        self.status = record.status

    def to_dict(self) -> Dict[str, Any]:
        return record_to_dict(self._record)


class InvestigationJobManager:
    def __init__(self):
        self._local_tasks: Dict[str, asyncio.Task] = {}

    def resolve_execution_backend(self) -> tuple[str, dict[str, Any]]:
        mode = (settings.EXECUTION_BACKEND or "auto").strip().lower()
        if mode == "local":
            return "local", {"mode": "local", "reason": "Configured EXECUTION_BACKEND=local"}
        broker = check_redis_broker()
        if mode == "celery":
            return "celery", {"mode": "celery", "broker": broker}
        # Auto: only route to Celery when Redis broker responds cleanly.
        if broker.get("status") == "CONNECTED":
            return "celery", {"mode": "celery", "broker": broker}
        return "local", {
            "mode": "local",
            "reason": "Redis broker unavailable in auto mode; using leased local worker.",
            "broker": broker,
        }

    async def submit_job(
        self,
        *,
        db,
        case_id: str,
        account_id: str,
        org_id: Any,
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist job + outbox atomically inside caller DB transaction and dispatch."""
        backend, _info = self.resolve_execution_backend()
        job_id = str(uuid.uuid4())
        stages = _build_initial_stages()

        record, created = await create_job_with_outbox(
            db,
            job_id=job_id,
            org_id=org_id,
            case_id=case_id,
            account_id=account_id,
            stages=stages,
            execution_backend=backend,
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
            actor_id=actor_id,
        )
        await db.commit()
        await db.refresh(record)

        if created:
            if backend == "celery":
                # Best-effort immediate flush; if broker is down, outbox retains PENDING.
                await dispatch_pending_outbox(_enqueue_celery_task)
                refreshed = await load_job_record(record.job_id)
                if refreshed is not None:
                    record = refreshed
            else:
                task = asyncio.create_task(self._run_local_with_retries(record.job_id))
                self._local_tasks[record.job_id] = task
        return record_to_dict(record)

    async def _run_local_with_retries(self, job_id: str) -> None:
        try:
            while True:
                outcome = await execute_claimed_job(job_id)
                if outcome.get("outcome") != "RETRY_SCHEDULED":
                    break
                delay = float(outcome.get("retry_delay_seconds") or 1.0)
                await asyncio.sleep(min(delay, 30.0))
        finally:
            self._local_tasks.pop(job_id, None)

    def create_and_start_job(
        self,
        case_id: str,
        account_id: str,
        org_id: Any,
    ) -> InvestigationJob:
        """Backward-compatible helper persisting before spawning local leased worker."""
        job = InvestigationJob(case_id, account_id, org_id)

        async def _boot() -> None:
            async with AsyncSessionLocal() as db:
                await persist_job_snapshot(db, job.to_dict(), org_id)
                await db.commit()
            await self._run_local_with_retries(job.job_id)

        job._task = asyncio.create_task(_boot())
        self._local_tasks[job.job_id] = job._task
        return job

    async def get_job(self, job_id: str):
        record = await load_job_record(job_id)
        return PersistedJobView(record) if record is not None else None

    async def list_jobs(self, org_id: Any, *, limit: int = 25, status: str | None = None) -> list[dict[str, Any]]:
        rows = await list_job_records(org_id, limit=limit, status=status)
        return [record_to_dict(r) for r in rows]

    async def cancel_job(self, job_id: str, *, actor_id: str | None = None) -> bool:
        record = await load_job_record(job_id)
        if record is None:
            return False
        # Cooperative cancellation only: persist ``cancel_requested`` and let the
        # worker stop at its next checkpoint. Calling ``task.cancel()`` here can
        # interrupt an in-flight ``aiosqlite`` commit, leaving the connection
        # back in the pool with an open write transaction and locking the whole
        # SQLite database for subsequent requests.
        if record.celery_task_id and record.execution_backend == "celery":
            try:
                celery_app.control.revoke(record.celery_task_id, terminate=False)
            except Exception:  # noqa: BLE001 - cooperative DB flag still enforces cancel
                pass
        if actor_id:
            return await mark_cancelled(
                job_id, "Investigation cancelled by investigator.", actor_id=actor_id
            )
        return await mark_cancelled(
            job_id, "Investigation cancelled by investigator."
        )

    async def recover_interrupted_jobs(self) -> Dict[str, Any]:
        return await recover_interrupted_jobs()

    async def diagnostics(self, org_id: uuid.UUID | None = None) -> Dict[str, Any]:
        backend, info = await asyncio.to_thread(self.resolve_execution_backend)
        q = await queue_diagnostics(org_id=org_id) if org_id is not None else {}
        return {
            "active_backend": backend,
            "broker_probe": info.get("broker") or await asyncio.to_thread(check_redis_broker),
            **q,
        }


investigation_manager = InvestigationJobManager()
