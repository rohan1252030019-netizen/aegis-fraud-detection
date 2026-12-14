"""AEGIS - Durable distributed investigation job state, leases, outbox, and retry policy.

PostgreSQL (or SQLite in lightweight local development) is the single authoritative
source of truth for every investigation job: lifecycle transitions, worker leases,
heartbeats, idempotency keys, cancellation requests, retries, and dead-letter state.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import socket
from typing import Any
import uuid
from uuid import UUID

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.database import AsyncSessionLocal
from app.events.lifecycle import (
    emit_investigation_cancelled,
    emit_investigation_completed,
    emit_investigation_failed,
    emit_investigation_interrupted,
    emit_investigation_requested,
    emit_investigation_started,
)
from app.models.job import InvestigationJobRecord, JobOutbox

# Authoritative job lifecycle states (Section 6)
JOB_STATUS_PENDING = "PENDING"
JOB_STATUS_QUEUED = "QUEUED"
JOB_STATUS_RUNNING = "RUNNING"
JOB_STATUS_RETRYING = "RETRYING"
JOB_STATUS_COMPLETED = "COMPLETED"
JOB_STATUS_FAILED = "FAILED"
JOB_STATUS_CANCEL_REQUESTED = "CANCEL_REQUESTED"
JOB_STATUS_CANCELLED = "CANCELLED"
JOB_STATUS_INTERRUPTED = "INTERRUPTED"

TERMINAL_STATUSES = frozenset({
    JOB_STATUS_COMPLETED,
    JOB_STATUS_FAILED,
    JOB_STATUS_CANCELLED,
    JOB_STATUS_INTERRUPTED,
})
ACTIVE_STATUSES = frozenset({
    JOB_STATUS_PENDING,
    JOB_STATUS_QUEUED,
    JOB_STATUS_RUNNING,
    JOB_STATUS_RETRYING,
    JOB_STATUS_CANCEL_REQUESTED,
})
LOCAL_ORPHAN_STATUSES = frozenset({JOB_STATUS_PENDING, JOB_STATUS_QUEUED, JOB_STATUS_RUNNING})

# Explicit finite state machine transitions
VALID_TRANSITIONS: dict[str, frozenset[str]] = {
    JOB_STATUS_PENDING: frozenset({
        JOB_STATUS_QUEUED,
        JOB_STATUS_RUNNING,
        JOB_STATUS_RETRYING,
        JOB_STATUS_CANCEL_REQUESTED,
        JOB_STATUS_CANCELLED,
        JOB_STATUS_FAILED,
        JOB_STATUS_INTERRUPTED,
    }),
    JOB_STATUS_QUEUED: frozenset({
        JOB_STATUS_RUNNING,
        JOB_STATUS_RETRYING,
        JOB_STATUS_CANCEL_REQUESTED,
        JOB_STATUS_CANCELLED,
        JOB_STATUS_FAILED,
        JOB_STATUS_INTERRUPTED,
    }),
    JOB_STATUS_RUNNING: frozenset({
        JOB_STATUS_COMPLETED,
        JOB_STATUS_RETRYING,
        JOB_STATUS_FAILED,
        JOB_STATUS_CANCEL_REQUESTED,
        JOB_STATUS_CANCELLED,
        JOB_STATUS_INTERRUPTED,
    }),
    JOB_STATUS_RETRYING: frozenset({
        JOB_STATUS_QUEUED,
        JOB_STATUS_RUNNING,
        JOB_STATUS_CANCEL_REQUESTED,
        JOB_STATUS_CANCELLED,
        JOB_STATUS_FAILED,
        JOB_STATUS_INTERRUPTED,
    }),
    JOB_STATUS_CANCEL_REQUESTED: frozenset({
        JOB_STATUS_CANCELLED,
    }),
    JOB_STATUS_COMPLETED: frozenset(),
    JOB_STATUS_FAILED: frozenset(),
    JOB_STATUS_CANCELLED: frozenset(),
    JOB_STATUS_INTERRUPTED: frozenset(),
}


def is_valid_transition(current: str, target: str) -> bool:
    if current == target:
        return True
    return target in VALID_TRANSITIONS.get(current, frozenset())


class TransientJobError(RuntimeError):
    """Error eligible for bounded exponential-backoff retry."""


class PermanentJobError(RuntimeError):
    """Error that must fail immediately without retries (dead-lettered)."""


def classify_failure(exc: BaseException) -> str:
    """Classify runtime exceptions into TRANSIENT, TIMEOUT, or PERMANENT."""
    if isinstance(exc, (TransientJobError, TimeoutError, ConnectionError, OSError)):
        return "TRANSIENT"
    if isinstance(exc, (PermanentJobError, ValueError, KeyError, TypeError)):
        return "PERMANENT"
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if "timeout" in name or "timelimit" in name or "softtimelimitexceeded" in name:
        return "TIMEOUT"
    transient_hints = (
        "connection",
        "temporarily unavailable",
        "deadlock",
        "locked",
        "pool",
        "timeout",
        "broken pipe",
        "reset by peer",
        "redis",
    )
    if any(hint in msg for hint in transient_hints):
        return "TRANSIENT"
    return "PERMANENT"


def compute_retry_delay_seconds(attempt_count: int, base_seconds: float | None = None) -> float:
    base = float(base_seconds if base_seconds is not None else settings.INVESTIGATION_RETRY_BASE_SECONDS)
    exp = max(0, int(attempt_count) - 1)
    return min(300.0, round(base * (2 ** exp), 2))


def default_worker_id() -> str:
    return f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except (TypeError, ValueError):
        return None


def _ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


async def create_job_with_outbox(
    db: AsyncSession,
    *,
    job_id: str,
    org_id: UUID | str,
    case_id: str,
    account_id: str,
    stages: list[dict[str, Any]],
    execution_backend: str,
    idempotency_key: str | None = None,
    max_retries: int | None = None,
    correlation_id: str | None = None,
    actor_id: str | None = None,
) -> tuple[InvestigationJobRecord, bool]:
    """Persist an investigation job + outbox record in one atomic DB transaction.

    Returns ``(record, created)``. When ``idempotency_key`` already exists for the
    same tenant, returns ``(existing_record, False)`` cleanly without duplicating work.
    """
    org_uuid = UUID(str(org_id))
    if idempotency_key:
        existing = (
            await db.execute(
                select(InvestigationJobRecord).where(
                    InvestigationJobRecord.org_id == org_uuid,
                    InvestigationJobRecord.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return existing, False

    now = datetime.now(timezone.utc)
    record = InvestigationJobRecord(
        job_id=job_id,
        org_id=org_uuid,
        case_id=str(case_id),
        account_id=str(account_id),
        status=JOB_STATUS_PENDING,
        current_stage="DATA_INGESTION",
        current_stage_label="Queued for investigation execution...",
        progress_pct=0.0,
        stages=stages,
        idempotency_key=idempotency_key,
        execution_backend=execution_backend,
        max_retries=int(
            settings.INVESTIGATION_MAX_RETRIES if max_retries is None else max_retries
        ),
        correlation_id=correlation_id,
        created_at=now,
        updated_at=now,
    )
    outbox = JobOutbox(
        org_id=org_uuid,
        job_id=job_id,
        task_name="aegis.run_investigation",
        payload={
            "job_id": job_id,
            "org_id": str(org_uuid),
            "case_id": str(case_id),
            "account_id": str(account_id),
            "correlation_id": correlation_id,
        },
        status="PENDING" if execution_backend == "celery" else "DISPATCHED",
        attempts=0,
        available_at=now,
        created_at=now,
        dispatched_at=None if execution_backend == "celery" else now,
    )
    try:
        async with db.begin_nested():
            db.add(record)
            db.add(outbox)
            await db.flush()
        await emit_investigation_requested(
            db,
            record,
            actor_id=actor_id,
            idempotency_key=idempotency_key,
            correlation_id=correlation_id,
        )
        return record, True
    except IntegrityError:
        if idempotency_key:
            existing = (
                await db.execute(
                    select(InvestigationJobRecord).where(
                        InvestigationJobRecord.org_id == org_uuid,
                        InvestigationJobRecord.idempotency_key == idempotency_key,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing, False
        raise


async def mark_job_queued(
    job_id: str,
    *,
    celery_task_id: str | None = None,
    session_factory=None,
) -> bool:
    factory = session_factory or AsyncSessionLocal
    now = datetime.now(timezone.utc)
    async with factory() as db:
        res = await db.execute(
            update(InvestigationJobRecord)
            .where(
                InvestigationJobRecord.job_id == job_id,
                InvestigationJobRecord.status.in_((JOB_STATUS_PENDING, JOB_STATUS_RETRYING)),
                InvestigationJobRecord.cancel_requested.is_(False),
            )
            .values(
                status=JOB_STATUS_QUEUED,
                celery_task_id=celery_task_id,
                updated_at=now,
            )
        )
        if res.rowcount:
            await db.execute(
                update(JobOutbox)
                .where(JobOutbox.job_id == job_id)
                .values(status="DISPATCHED", dispatched_at=now)
            )
        await db.commit()
        return bool(res.rowcount)


async def claim_job_lease(
    job_id: str,
    worker_id: str,
    *,
    lease_seconds: int | None = None,
    session_factory=None,
) -> str | None:
    """Atomically claim ownership of a job for execution.

    Returns the minted ``lease_token`` if claimed, or ``None`` if another live
    worker already owns the job, the job is cancelled/terminal, or its retry
    backoff window has not elapsed yet.
    """
    factory = session_factory or AsyncSessionLocal
    ttl = max(5, int(lease_seconds or settings.INVESTIGATION_LEASE_SECONDS))
    now = datetime.now(timezone.utc)
    lease_expires_at = now + timedelta(seconds=ttl)
    lease_token = uuid.uuid4().hex

    async with factory() as db:
        row = (
            await db.execute(
                select(InvestigationJobRecord).where(
                    InvestigationJobRecord.job_id == job_id
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return None
        if row.cancel_requested or row.status in TERMINAL_STATUSES or row.status == JOB_STATUS_CANCEL_REQUESTED:
            if row.cancel_requested and row.status != JOB_STATUS_CANCELLED:
                await db.execute(
                    update(InvestigationJobRecord)
                    .where(InvestigationJobRecord.job_id == job_id)
                    .values(
                        status=JOB_STATUS_CANCELLED,
                        completed_at=now,
                        updated_at=now,
                        error=row.error or "Investigation cancelled before execution started.",
                    )
                )
                await emit_investigation_cancelled(
                    db,
                    row,
                    reason=row.error or "Investigation cancelled before execution started.",
                    actor_id=None,
                    correlation_id=row.correlation_id,
                )
                await db.commit()
            return None

        if row.status == JOB_STATUS_RETRYING:
            next_at = _ensure_utc(row.next_retry_at)
            if next_at is not None and next_at > now:
                return None

        # Atomic conditional update ensures at most one competing worker wins.
        claimable_filter = or_(
            InvestigationJobRecord.status.in_(
                (JOB_STATUS_PENDING, JOB_STATUS_QUEUED, JOB_STATUS_RETRYING)
            ),
            (InvestigationJobRecord.status == JOB_STATUS_RUNNING)
            & (
                or_(
                    InvestigationJobRecord.lease_expires_at.is_(None),
                    InvestigationJobRecord.lease_expires_at < now,
                )
            ),
        )
        res = await db.execute(
            update(InvestigationJobRecord)
            .where(
                InvestigationJobRecord.job_id == job_id,
                InvestigationJobRecord.cancel_requested.is_(False),
                claimable_filter,
            )
            # The session closes after this update. Let SQL compare lease
            # timestamps, including SQLite dates loaded without timezone info.
            .execution_options(synchronize_session=False)
            .values(
                status=JOB_STATUS_RUNNING,
                worker_id=worker_id,
                lease_token=lease_token,
                lease_expires_at=lease_expires_at,
                heartbeat_at=now,
                attempt_count=InvestigationJobRecord.attempt_count + 1,
                updated_at=now,
            )
        )
        if res.rowcount:
            await emit_investigation_started(
                db,
                row,
                attempt=int(row.attempt_count or 0) + 1,
                worker_id=worker_id,
                correlation_id=row.correlation_id,
            )
        await db.commit()
        return lease_token if res.rowcount else None


async def renew_job_lease(
    job_id: str,
    lease_token: str,
    worker_id: str,
    *,
    lease_seconds: int | None = None,
    current_stage: str | None = None,
    current_stage_label: str | None = None,
    progress_pct: float | None = None,
    stages: list[dict[str, Any]] | None = None,
    session_factory=None,
) -> bool:
    """Extend an active worker lease and report stage progress atomically.

    Returns ``False`` immediately if ownership was lost or cancellation was requested.
    """
    factory = session_factory or AsyncSessionLocal
    ttl = max(5, int(lease_seconds or settings.INVESTIGATION_LEASE_SECONDS))
    now = datetime.now(timezone.utc)
    values: dict[str, Any] = {
        "heartbeat_at": now,
        "lease_expires_at": now + timedelta(seconds=ttl),
        "updated_at": now,
    }
    if current_stage is not None:
        values["current_stage"] = current_stage
    if current_stage_label is not None:
        values["current_stage_label"] = current_stage_label
    if progress_pct is not None:
        values["progress_pct"] = round(float(progress_pct), 2)
    if stages is not None:
        values["stages"] = stages

    async with factory() as db:
        res = await db.execute(
            update(InvestigationJobRecord)
            .where(
                InvestigationJobRecord.job_id == job_id,
                InvestigationJobRecord.lease_token == lease_token,
                InvestigationJobRecord.worker_id == worker_id,
                InvestigationJobRecord.status == JOB_STATUS_RUNNING,
                InvestigationJobRecord.cancel_requested.is_(False),
            )
            .values(**values)
        )
        await db.commit()
        return bool(res.rowcount)


async def finalize_job_with_lease(
    job_id: str,
    lease_token: str,
    *,
    status: str,
    result: dict[str, Any] | None = None,
    error: str | None = None,
    failed_stage: str | None = None,
    failure_type: str | None = None,
    stages: list[dict[str, Any]] | None = None,
    elapsed_ms: float | None = None,
    next_retry_at: datetime | None = None,
    dead_lettered: bool = False,
    dead_letter_reason: str | None = None,
    session_factory=None,
) -> bool:
    """Finalize or schedule retry ONLY if the worker still owns the active lease.

    If ``cancel_requested`` was set concurrently while the worker finished,
    transitions to ``CANCELLED`` instead of resurrecting a cancelled job.
    """
    factory = session_factory or AsyncSessionLocal
    now = datetime.now(timezone.utc)
    async with factory() as db:
        record = (
            await db.execute(
                select(InvestigationJobRecord).where(
                    InvestigationJobRecord.job_id == job_id
                )
            )
        ).scalar_one_or_none()
        if record is None or record.lease_token != lease_token:
            return False
        if record.status == JOB_STATUS_CANCELLED:
            return False

        # Never resurrect a job that received a cancel signal during execution.
        if record.cancel_requested or record.status == JOB_STATUS_CANCEL_REQUESTED:
            res = await db.execute(
                update(InvestigationJobRecord)
                .where(
                    InvestigationJobRecord.job_id == job_id,
                    InvestigationJobRecord.lease_token == lease_token,
                )
                .values(
                    status=JOB_STATUS_CANCELLED,
                    lease_token=None,
                    lease_expires_at=None,
                    completed_at=now,
                    updated_at=now,
                    error=record.error or "Investigation was cancelled during execution.",
                    elapsed_ms=elapsed_ms,
                )
            )
            if res.rowcount:
                await emit_investigation_cancelled(
                    db,
                    record,
                    reason=record.error or "Investigation was cancelled during execution.",
                    actor_id=None,
                    correlation_id=record.correlation_id,
                )
            await db.commit()
            return bool(res.rowcount)

        values: dict[str, Any] = {
            "status": status,
            "lease_token": None,
            "lease_expires_at": None,
            "updated_at": now,
            "failure_type": failure_type,
            "dead_lettered": dead_lettered,
            "dead_letter_reason": dead_letter_reason,
            "next_retry_at": next_retry_at,
        }
        if stages is not None:
            values["stages"] = stages
        if result is not None:
            values["result"] = result
        if error is not None:
            values["error"] = error
        if failed_stage is not None:
            values["failed_stage"] = failed_stage
        if elapsed_ms is not None:
            values["elapsed_ms"] = elapsed_ms
        if status == JOB_STATUS_COMPLETED:
            values["progress_pct"] = 100.0
            values["completed_at"] = now
        elif status in TERMINAL_STATUSES:
            values["completed_at"] = now

        res = await db.execute(
            update(InvestigationJobRecord)
            .where(
                InvestigationJobRecord.job_id == job_id,
                InvestigationJobRecord.lease_token == lease_token,
                InvestigationJobRecord.status.in_(
                    (JOB_STATUS_RUNNING, JOB_STATUS_RETRYING)
                ),
            )
            .values(**values)
        )
        if res.rowcount:
            attempt = int(record.attempt_count or 0)
            if status == JOB_STATUS_COMPLETED:
                await emit_investigation_completed(
                    db,
                    record,
                    attempt=attempt,
                    elapsed_ms=elapsed_ms,
                    correlation_id=record.correlation_id,
                )
            elif status == JOB_STATUS_CANCELLED:
                await emit_investigation_cancelled(
                    db,
                    record,
                    reason=error or "Investigation cancelled.",
                    actor_id=None,
                    correlation_id=record.correlation_id,
                )
            elif status in {JOB_STATUS_FAILED, JOB_STATUS_RETRYING}:
                await emit_investigation_failed(
                    db,
                    record,
                    attempt=attempt,
                    failure_type=failure_type,
                    dead_lettered=bool(dead_lettered),
                    correlation_id=record.correlation_id,
                )
        await db.commit()
        return bool(res.rowcount)


async def persist_job_snapshot(
    db: AsyncSession,
    snapshot: dict[str, Any],
    org_id: UUID | str,
) -> InvestigationJobRecord:
    """Insert or update the durable row for one job snapshot (API/compat helper)."""
    record = (
        await db.execute(
            select(InvestigationJobRecord).where(
                InvestigationJobRecord.job_id == snapshot["job_id"]
            )
        )
    ).scalar_one_or_none()

    status = str(snapshot.get("status") or JOB_STATUS_PENDING)
    if record is None:
        record = InvestigationJobRecord(
            job_id=snapshot["job_id"],
            org_id=UUID(str(org_id)),
            case_id=str(snapshot.get("case_id") or ""),
            account_id=str(snapshot.get("account_id") or ""),
            status=status,
            current_stage=snapshot.get("current_stage"),
            current_stage_label=snapshot.get("current_stage_label"),
            progress_pct=float(snapshot.get("progress_pct") or 0.0),
            stages=snapshot.get("stages"),
            result=snapshot.get("result"),
            error=snapshot.get("error"),
            failed_stage=snapshot.get("failed_stage"),
            failure_type=snapshot.get("failure_type"),
            execution_backend=snapshot.get("execution_backend") or "local",
            elapsed_ms=snapshot.get("elapsed_ms"),
            created_at=_parse_dt(snapshot.get("started_at")) or datetime.now(timezone.utc),
            completed_at=_parse_dt(snapshot.get("completed_at")),
        )
        db.add(record)
        await db.flush()
        return record

    # Never resurrect a cancelled, cancel-requested, or interrupted job from an
    # in-flight worker snapshot.
    if record.status in {JOB_STATUS_CANCELLED, JOB_STATUS_CANCEL_REQUESTED} and status in ACTIVE_STATUSES:
        return record
    if record.status == JOB_STATUS_INTERRUPTED and status in ACTIVE_STATUSES:
        return record
    if record.cancel_requested and status in {JOB_STATUS_PENDING, JOB_STATUS_QUEUED, JOB_STATUS_RUNNING, JOB_STATUS_RETRYING, JOB_STATUS_COMPLETED}:
        return record

    record.status = status
    record.current_stage = snapshot.get("current_stage")
    record.current_stage_label = snapshot.get("current_stage_label")
    if snapshot.get("progress_pct") is not None:
        record.progress_pct = float(snapshot.get("progress_pct"))
    record.stages = snapshot.get("stages")
    record.result = snapshot.get("result")
    record.error = snapshot.get("error")
    record.failed_stage = snapshot.get("failed_stage")
    if snapshot.get("failure_type") is not None:
        record.failure_type = snapshot.get("failure_type")
    record.elapsed_ms = snapshot.get("elapsed_ms")
    record.completed_at = _parse_dt(snapshot.get("completed_at"))
    record.updated_at = datetime.now(timezone.utc)
    await db.flush()
    return record


async def load_job_record(job_id: str, session_factory=None) -> InvestigationJobRecord | None:
    factory = session_factory or AsyncSessionLocal
    async with factory() as db:
        return (
            await db.execute(
                select(InvestigationJobRecord).where(
                    InvestigationJobRecord.job_id == job_id
                )
            )
        ).scalar_one_or_none()


async def list_job_records(
    org_id: UUID | str,
    *,
    limit: int = 25,
    status: str | None = None,
    session_factory=None,
) -> list[InvestigationJobRecord]:
    factory = session_factory or AsyncSessionLocal
    async with factory() as db:
        stmt = select(InvestigationJobRecord).where(
            InvestigationJobRecord.org_id == UUID(str(org_id))
        )
        if status:
            stmt = stmt.where(InvestigationJobRecord.status == status)
        stmt = stmt.order_by(InvestigationJobRecord.created_at.desc()).limit(max(1, min(limit, 200)))
        return list((await db.execute(stmt)).scalars().all())


async def mark_cancelled(
    job_id: str,
    reason: str,
    session_factory=None,
    *,
    actor_id: str | None = None,
) -> bool:
    """Cancel or request cancellation atomically on a persisted job.

    Queued/pending/retrying/local jobs transition immediately to ``CANCELLED``.
    Running distributed jobs with an active worker lease transition to
    ``CANCEL_REQUESTED`` with ``cancel_requested=True`` so the worker halts
    cooperatively and never overwrites cancellation with completion.
    """
    factory = session_factory or AsyncSessionLocal
    now = datetime.now(timezone.utc)
    async with factory() as db:
        record = (
            await db.execute(
                select(InvestigationJobRecord).where(
                    InvestigationJobRecord.job_id == job_id
                )
            )
        ).scalar_one_or_none()
        if record is None or record.status in TERMINAL_STATUSES:
            return False

        is_distributed_running = (
            record.status == JOB_STATUS_RUNNING
            and record.execution_backend == "celery"
            and record.lease_token is not None
        )
        target_status = (
            JOB_STATUS_CANCEL_REQUESTED if is_distributed_running else JOB_STATUS_CANCELLED
        )
        values: dict[str, Any] = {
            "status": target_status,
            "cancel_requested": True,
            "error": reason,
            "updated_at": now,
        }
        if target_status == JOB_STATUS_CANCELLED:
            values["completed_at"] = now
            values["lease_token"] = None
            values["lease_expires_at"] = None

        res = await db.execute(
            update(InvestigationJobRecord)
            .where(
                InvestigationJobRecord.job_id == job_id,
                InvestigationJobRecord.status.notin_(tuple(TERMINAL_STATUSES)),
            )
            .values(**values)
        )
        if res.rowcount and target_status == JOB_STATUS_CANCELLED:
            await emit_investigation_cancelled(
                db,
                record,
                reason=reason,
                actor_id=actor_id,
                correlation_id=record.correlation_id,
            )
        await db.commit()
        return bool(res.rowcount)


async def recover_interrupted_jobs(session_factory=None) -> dict[str, Any]:
    """Recover local in-process orphans AND expired distributed worker leases.

    - Legacy / local jobs (``execution_backend`` in ``{None, 'local'}``) left in
      ``PENDING``/``QUEUED``/``RUNNING`` cannot still be running inside a freshly
      booted API process, so they are marked ``INTERRUPTED``.
    - Distributed Celery jobs (``execution_backend == 'celery'``) are left alone
      while their worker lease is still valid; only expired leases are recovered
      via ``recover_stale_distributed_jobs``.
    """
    factory = session_factory or AsyncSessionLocal
    now = datetime.now(timezone.utc)
    async with factory() as db:
        rows = (
            await db.execute(
                select(InvestigationJobRecord).where(
                    InvestigationJobRecord.status.in_(tuple(LOCAL_ORPHAN_STATUSES)),
                    or_(
                        InvestigationJobRecord.execution_backend.is_(None),
                        InvestigationJobRecord.execution_backend == "local",
                    ),
                )
            )
        ).scalars().all()

        for record in rows:
            record.status = JOB_STATUS_INTERRUPTED
            record.failure_type = "WORKER_LOST"
            record.error = (
                "The API restarted before this investigation completed. "
                "No dossier was produced. Re-run the investigation."
            )
            record.completed_at = now
            record.recovered_at = now
            record.updated_at = now
            await emit_investigation_interrupted(
                db,
                record,
                reason="API restarted before the local job completed.",
                recovery_action="marked_interrupted",
                attempt=int(record.attempt_count or 0),
                correlation_id=record.correlation_id,
            )

        await db.commit()
        stale = await _recover_stale_leases_in_session(db, now=now)
        await db.commit()
        return {
            "interrupted": len(rows),
            "job_ids": [record.job_id for record in rows],
            "stale_leases_recovered": stale,
        }


async def _recover_stale_leases_in_session(
    db: AsyncSession, *, now: datetime | None = None
) -> dict[str, list[str]]:
    current = now or datetime.now(timezone.utc)
    rows = (
        await db.execute(
            select(InvestigationJobRecord).where(
                InvestigationJobRecord.status == JOB_STATUS_RUNNING,
                InvestigationJobRecord.execution_backend == "celery",
                InvestigationJobRecord.lease_expires_at.is_not(None),
                InvestigationJobRecord.lease_expires_at < current,
            )
        )
    ).scalars().all()

    requeued: list[str] = []
    dead_lettered: list[str] = []
    cancelled: list[str] = []

    for record in rows:
        record.recovered_at = current
        record.updated_at = current
        record.lease_token = None
        record.lease_expires_at = None
        if record.cancel_requested:
            record.status = JOB_STATUS_CANCELLED
            record.completed_at = current
            cancelled.append(record.job_id)
            await emit_investigation_interrupted(
                db,
                record,
                reason="Worker lease expired while a cancellation was pending.",
                recovery_action="cancelled",
                attempt=int(record.attempt_count or 0),
                correlation_id=record.correlation_id,
            )
        elif record.attempt_count < record.max_retries:
            delay = compute_retry_delay_seconds(record.attempt_count + 1)
            record.status = JOB_STATUS_RETRYING
            record.failure_type = "WORKER_LOST"
            record.next_retry_at = current + timedelta(seconds=delay)
            record.error = f"Worker lease expired on attempt {record.attempt_count}; scheduled retry."
            await db.execute(
                update(JobOutbox)
                .where(JobOutbox.job_id == record.job_id)
                .values(status="PENDING", available_at=record.next_retry_at)
            )
            requeued.append(record.job_id)
            await emit_investigation_interrupted(
                db,
                record,
                reason="Worker lease expired; job requeued for retry.",
                recovery_action="requeued",
                attempt=int(record.attempt_count or 0),
                correlation_id=record.correlation_id,
            )
        else:
            record.status = JOB_STATUS_FAILED
            record.failure_type = "WORKER_LOST"
            record.dead_lettered = True
            record.dead_letter_reason = "WORKER_LEASE_EXPIRED_RETRIES_EXHAUSTED"
            record.error = (
                f"Worker lease expired after {record.attempt_count} attempts; dead-lettered."
            )
            record.completed_at = current
            dead_lettered.append(record.job_id)
            await emit_investigation_interrupted(
                db,
                record,
                reason="Worker lease expired and the retry budget is exhausted.",
                recovery_action="dead_lettered",
                attempt=int(record.attempt_count or 0),
                correlation_id=record.correlation_id,
            )

    return {"requeued": requeued, "dead_lettered": dead_lettered, "cancelled": cancelled}


async def recover_stale_distributed_jobs(session_factory=None) -> dict[str, list[str]]:
    """Sweep expired distributed worker leases cleanly."""
    factory = session_factory or AsyncSessionLocal
    async with factory() as db:
        summary = await _recover_stale_leases_in_session(db)
        await db.commit()
        return summary


async def dispatch_pending_outbox(
    enqueue_fn,
    *,
    batch_size: int = 25,
    session_factory=None,
) -> dict[str, Any]:
    """Flush PENDING outbox items via ``enqueue_fn(job_id, payload)``.

    On broker unavailability, preserves outbox rows as ``PENDING`` with bounded
    backoff so jobs are never silently lost.
    """
    factory = session_factory or AsyncSessionLocal
    now = datetime.now(timezone.utc)
    dispatched = 0
    failed = 0

    async with factory() as db:
        entries = (
            await db.execute(
                select(JobOutbox)
                .where(
                    JobOutbox.status == "PENDING",
                    JobOutbox.available_at <= now,
                )
                .order_by(JobOutbox.created_at.asc())
                .limit(batch_size)
            )
        ).scalars().all()

        for item in entries:
            item.attempts += 1
            try:
                task_id = enqueue_fn(item.job_id, item.payload or {})
                item.status = "DISPATCHED"
                item.dispatched_at = now
                item.last_error = None
                await db.execute(
                    update(InvestigationJobRecord)
                    .where(
                        InvestigationJobRecord.job_id == item.job_id,
                        InvestigationJobRecord.status.in_(
                            (JOB_STATUS_PENDING, JOB_STATUS_RETRYING)
                        ),
                        InvestigationJobRecord.cancel_requested.is_(False),
                    )
                    .values(
                        status=JOB_STATUS_QUEUED,
                        celery_task_id=str(task_id) if task_id else None,
                        updated_at=now,
                    )
                )
                dispatched += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                delay = compute_retry_delay_seconds(item.attempts, base_seconds=5.0)
                item.last_error = f"{type(exc).__name__}: {exc}"[:500]
                item.available_at = now + timedelta(seconds=delay)
        await db.commit()
    return {"dispatched": dispatched, "deferred": failed}


async def status_counts(org_id: UUID | str | None = None, session_factory=None) -> dict[str, int]:
    factory = session_factory or AsyncSessionLocal
    async with factory() as db:
        query = select(
            InvestigationJobRecord.status,
            func.count(InvestigationJobRecord.id),
        ).group_by(InvestigationJobRecord.status)
        if org_id is not None:
            query = query.where(InvestigationJobRecord.org_id == UUID(str(org_id)))
        rows = (await db.execute(query)).all()
        return {str(status): int(count) for status, count in rows}


async def queue_diagnostics(session_factory=None, *, org_id: UUID | None = None) -> dict[str, Any]:
    """Return real database-authoritative queue, lease, outbox, and DLQ counts."""
    factory = session_factory or AsyncSessionLocal
    now = datetime.now(timezone.utc)
    async with factory() as db:
        all_counts = await status_counts(org_id, session_factory=factory)
        jobs_scope = [] if org_id is None else [InvestigationJobRecord.org_id == org_id]
        outbox_scope = [] if org_id is None else [JobOutbox.org_id == org_id]
        pending_outbox = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(JobOutbox)
                    .where(JobOutbox.status == "PENDING", *outbox_scope)
                )
            ).scalar_one()
        )
        active_leases = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(InvestigationJobRecord)
                    .where(
                        InvestigationJobRecord.status == JOB_STATUS_RUNNING,
                        InvestigationJobRecord.lease_expires_at.is_not(None),
                        InvestigationJobRecord.lease_expires_at >= now,
                        *jobs_scope,
                    )
                )
            ).scalar_one()
        )
        expired_leases = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(InvestigationJobRecord)
                    .where(
                        InvestigationJobRecord.status == JOB_STATUS_RUNNING,
                        InvestigationJobRecord.lease_expires_at.is_not(None),
                        InvestigationJobRecord.lease_expires_at < now,
                        *jobs_scope,
                    )
                )
            ).scalar_one()
        )
        dead_lettered = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(InvestigationJobRecord)
                    .where(InvestigationJobRecord.dead_lettered.is_(True), *jobs_scope)
                )
            ).scalar_one()
        )
    return {
        "counts": all_counts,
        "outbox_pending": pending_outbox,
        "active_leases": active_leases,
        "expired_leases": expired_leases,
        "dead_lettered": dead_lettered,
    }


def record_to_dict(record: InvestigationJobRecord) -> dict[str, Any]:
    return {
        "job_id": record.job_id,
        "case_id": record.case_id,
        "account_id": record.account_id,
        "status": record.status,
        "current_stage": record.current_stage,
        "current_stage_label": record.current_stage_label,
        "progress_pct": record.progress_pct,
        "started_at": record.created_at.isoformat() if record.created_at else None,
        "updated_at": record.updated_at.isoformat() if record.updated_at else None,
        "completed_at": record.completed_at.isoformat() if record.completed_at else None,
        "elapsed_ms": record.elapsed_ms,
        "stages": record.stages or [],
        "error": record.error,
        "failed_stage": record.failed_stage,
        "failure_type": record.failure_type,
        "execution_backend": record.execution_backend or "local",
        "celery_task_id": record.celery_task_id,
        "worker_id": record.worker_id,
        "lease_expires_at": record.lease_expires_at.isoformat() if record.lease_expires_at else None,
        "heartbeat_at": record.heartbeat_at.isoformat() if record.heartbeat_at else None,
        "attempt_count": record.attempt_count,
        "max_retries": record.max_retries,
        "next_retry_at": record.next_retry_at.isoformat() if record.next_retry_at else None,
        "dead_lettered": bool(record.dead_lettered),
        "dead_letter_reason": record.dead_letter_reason,
        "idempotency_key": record.idempotency_key,
        "correlation_id": record.correlation_id,
        "result": record.result,
        "live": False,
        "source": "database",
        "recovered": record.recovered_at is not None,
        "persistence_error": None,
    }
