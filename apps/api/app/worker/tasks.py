"""AEGIS Celery tasks and distributed investigation runner.

Shared runner logic powers both live Celery workers and optional lightweight
local dev workers, guaranteeing uniform lease claims, periodic heartbeats,
cooperative cancellation, transient vs permanent failure classification,
exponential backoff retries, and dead-letter handling.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import time
from typing import Any

from app.core.config import settings
from app.db.database import AsyncSessionLocal, engine
from app.services.audit_log import append_event
from app.services.ingestion import apply_investigation_risk_to_account
from app.services.investigation_store import persist_investigation
from app.services.job_store import (
    JOB_STATUS_CANCELLED,
    JOB_STATUS_COMPLETED,
    JOB_STATUS_FAILED,
    JOB_STATUS_RETRYING,
    TransientJobError,
    claim_job_lease,
    classify_failure,
    compute_retry_delay_seconds,
    default_worker_id,
    dispatch_pending_outbox,
    finalize_job_with_lease,
    load_job_record,
    recover_stale_distributed_jobs,
    renew_job_lease,
)
from app.services.pipeline_orchestrator import pipeline_orchestrator
from app.services.transaction_loader import load_account_subgraph_transactions
from app.worker.celery_app import celery_app
from ml.pipeline_stages import PIPELINE_STAGES, validate_stage_order


def _compute_progress(stages: list[dict[str, Any]]) -> float:
    if not stages:
        return 0.0
    done = sum(1 for s in stages if s.get("status") == "COMPLETED")
    return round((done / len(stages)) * 100.0, 1)


async def execute_claimed_job(
    job_id: str,
    *,
    worker_id: str | None = None,
    session_factory=None,
    pipeline_fn=None,
    tx_loader_fn=None,
) -> dict[str, Any]:
    """Claim and run an investigation job under a lease + heartbeat loop.

    Can be awaited directly inside async tests or executed inside Celery workers.
    """
    factory = session_factory or AsyncSessionLocal
    active_worker = worker_id or default_worker_id()
    lease_token = await claim_job_lease(
        job_id,
        active_worker,
        lease_seconds=settings.INVESTIGATION_LEASE_SECONDS,
        session_factory=factory,
    )
    if not lease_token:
        return {"job_id": job_id, "outcome": "SKIPPED_OR_UNCLAIMABLE", "worker_id": active_worker}

    record = await load_job_record(job_id, session_factory=factory)
    if record is None:
        return {"job_id": job_id, "outcome": "NOT_FOUND", "worker_id": active_worker}

    stages: list[dict[str, Any]] = list(
        record.stages
        or [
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
            for s in PIPELINE_STAGES
        ]
    )
    current_stage = "DATA_INGESTION"
    current_label = "Initializing distributed investigation pipeline..."
    start_mono = time.monotonic()
    cancel_flag = False
    heartbeat_stop = asyncio.Event()

    def _start_stage(stage_name: str, label: str) -> None:
        nonlocal current_stage, current_label
        current_stage = stage_name
        current_label = label
        now_iso = datetime.now(timezone.utc).isoformat()
        for s in stages:
            if s["stage"] == stage_name:
                s["status"] = "RUNNING"
                s["started_at"] = now_iso
                break

    def _complete_stage(
        stage_name: str,
        duration_ms: float,
        input_count: int | None = None,
        output_count: int | None = None,
    ) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        for s in stages:
            if s["stage"] == stage_name:
                s["status"] = "COMPLETED"
                s["completed_at"] = now_iso
                s["duration_ms"] = duration_ms
                if input_count is not None:
                    s["input_count"] = input_count
                if output_count is not None:
                    s["output_count"] = output_count
                break

    def _fail_stage(stage_name: str, err: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        for s in stages:
            if s["stage"] == stage_name:
                s["status"] = "FAILED"
                s["completed_at"] = now_iso
                s["error"] = err
                break

    async def _heartbeat_loop() -> None:
        nonlocal cancel_flag
        interval = max(1.0, float(settings.INVESTIGATION_HEARTBEAT_SECONDS))
        while not heartbeat_stop.is_set():
            try:
                await asyncio.wait_for(heartbeat_stop.wait(), timeout=interval)
                break
            except asyncio.TimeoutError:
                ok = await renew_job_lease(
                    job_id,
                    lease_token,
                    active_worker,
                    lease_seconds=settings.INVESTIGATION_LEASE_SECONDS,
                    current_stage=current_stage,
                    current_stage_label=current_label,
                    progress_pct=_compute_progress(stages),
                    stages=stages,
                    session_factory=factory,
                )
                if not ok:
                    cancel_flag = True
                    break

    hb_task = asyncio.create_task(_heartbeat_loop())

    try:
        # Stage 1: Bounded subgraph load
        _start_stage("DATA_INGESTION", "Loading bounded account transaction subgraph...")
        ok = await renew_job_lease(
            job_id,
            lease_token,
            active_worker,
            current_stage=current_stage,
            current_stage_label=current_label,
            progress_pct=_compute_progress(stages),
            stages=stages,
            session_factory=factory,
        )
        if not ok:
            cancel_flag = True
            await finalize_job_with_lease(
                job_id,
                lease_token,
                status=JOB_STATUS_CANCELLED,
                stages=stages,
                elapsed_ms=round((time.monotonic() - start_mono) * 1000, 2),
                session_factory=factory,
            )
            return {"job_id": job_id, "outcome": "CANCELLED_OR_LEASE_LOST"}

        t0 = time.monotonic()
        loader = tx_loader_fn or load_account_subgraph_transactions
        async with factory() as db:
            await pipeline_orchestrator.sync_with_lifecycle_db(db)
            df, subgraph_meta = await loader(db, record.org_id, record.account_id)
        dur_ingest = round((time.monotonic() - t0) * 1000, 2)
        _complete_stage("DATA_INGESTION", dur_ingest, input_count=len(df), output_count=len(df))

        def stage_callback(stage_name: str, status: str, meta: dict[str, Any]) -> None:
            if status == "RUNNING":
                _start_stage(stage_name, meta.get("label", f"Running {stage_name}..."))
            elif status == "COMPLETED":
                _complete_stage(
                    stage_name,
                    meta.get("duration_ms", 0.0),
                    input_count=meta.get("input_count"),
                    output_count=meta.get("output_count"),
                )
            elif status == "FAILED":
                _fail_stage(stage_name, meta.get("error", "Stage failed"))

        runner = pipeline_fn or pipeline_orchestrator.run_account_investigation
        tenant_context = {"org_id": str(record.org_id)} if pipeline_fn is None else {}
        result = await asyncio.to_thread(
            runner,
            record.account_id,
            df,
            progress_callback=stage_callback,
            cancellation_check=lambda: cancel_flag,
            **tenant_context,
        )

        # Refresh ownership & cancel state right after heavy compute
        still_owner = await renew_job_lease(
            job_id,
            lease_token,
            active_worker,
            current_stage="FINAL_DOSSIER",
            current_stage_label="Packaging final compliance audit dossier...",
            progress_pct=_compute_progress(stages),
            stages=stages,
            session_factory=factory,
        )
        if cancel_flag or not still_owner:
            await finalize_job_with_lease(
                job_id,
                lease_token,
                status=JOB_STATUS_CANCELLED,
                stages=stages,
                elapsed_ms=round((time.monotonic() - start_mono) * 1000, 2),
                session_factory=factory,
            )
            return {"job_id": job_id, "outcome": "CANCELLED_OR_LEASE_LOST"}

        # Stage 12: FINAL_DOSSIER
        _start_stage("FINAL_DOSSIER", "Packaging final compliance audit dossier...")
        t_dos = time.monotonic()
        result["case_id"] = record.case_id
        result["job_id"] = record.job_id
        result["subgraph_scope"] = subgraph_meta

        ingest_meta = {
            "stage": "DATA_INGESTION",
            "status": "COMPLETED",
            "duration_ms": dur_ingest,
            "input_count": len(df),
            "output_count": len(df),
            "error": None,
        }
        final_trace = [ingest_meta] + result.get("pipeline_trace", [])
        dur_dossier = round((time.monotonic() - t_dos) * 1000, 2)
        dossier_meta = {
            "stage": "FINAL_DOSSIER",
            "status": "COMPLETED",
            "duration_ms": dur_dossier,
            "input_count": 1,
            "output_count": 1,
            "error": None,
        }
        final_trace.append(dossier_meta)
        validate_stage_order([s["stage"] for s in final_trace])
        _complete_stage("FINAL_DOSSIER", dur_dossier, input_count=1, output_count=1)

        result["pipeline_trace"] = final_trace
        dur_total = round((time.monotonic() - start_mono) * 1000, 2)
        result["total_execution_ms"] = dur_total

        async with factory() as db:
            inv_row = await persist_investigation(
                db,
                record.org_id,
                result,
                case_id=record.case_id,
                investigation_id=record.job_id,
            )
            await apply_investigation_risk_to_account(db, record.org_id, record.account_id, result)
            await append_event(
                db,
                org_id=record.org_id,
                actor_id=f"worker:{active_worker}",
                action="INVESTIGATION_COMPLETED",
                entity_type="INVESTIGATION",
                entity_id=record.job_id,
                payload={
                    "case_id": record.case_id,
                    "account_id": record.account_id,
                    "attempt_count": record.attempt_count,
                    "composite_score": result.get("risk_profile", {}).get("composite_score"),
                    "risk_level": result.get("risk_profile", {}).get("risk_level"),
                    "gnn_score": result.get("gnn_score"),
                    "gnn_version": result.get("gnn_version"),
                    "ja3_flags": (result.get("intelligence_v2") or {}).get("ja3_flags", []),
                    "fusion_strategy": (result.get("intelligence_v2") or {}).get("fusion_strategy"),
                },
                correlation_id=record.correlation_id,
                description="Distributed investigation worker completed job.",
            )
            await db.commit()
            result["investigation_id"] = inv_row.investigation_id
            result["history_persisted"] = True

        finalized = await finalize_job_with_lease(
            job_id,
            lease_token,
            status=JOB_STATUS_COMPLETED,
            result=result,
            stages=stages,
            elapsed_ms=dur_total,
            session_factory=factory,
        )
        return {
            "job_id": job_id,
            "outcome": "COMPLETED" if finalized else "LOST_OWNERSHIP_OR_CANCELLED",
            "worker_id": active_worker,
        }

    except asyncio.CancelledError:
        await finalize_job_with_lease(
            job_id,
            lease_token,
            status=JOB_STATUS_CANCELLED,
            error="Investigation cancelled.",
            stages=stages,
            elapsed_ms=round((time.monotonic() - start_mono) * 1000, 2),
            session_factory=factory,
        )
        return {"job_id": job_id, "outcome": "CANCELLED"}
    except Exception as exc:  # noqa: BLE001
        failure_kind = classify_failure(exc)
        _fail_stage(current_stage, f"{type(exc).__name__}: {exc}")
        elapsed_ms = round((time.monotonic() - start_mono) * 1000, 2)
        can_retry = failure_kind in {"TRANSIENT", "TIMEOUT"} and record.attempt_count < record.max_retries

        if can_retry:
            delay = compute_retry_delay_seconds(record.attempt_count)
            next_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
            await finalize_job_with_lease(
                job_id,
                lease_token,
                status=JOB_STATUS_RETRYING,
                error=f"{type(exc).__name__}: {exc}",
                failed_stage=current_stage,
                failure_type=failure_kind,
                stages=stages,
                elapsed_ms=elapsed_ms,
                next_retry_at=next_at,
                session_factory=factory,
            )
            return {
                "job_id": job_id,
                "outcome": "RETRY_SCHEDULED",
                "failure_type": failure_kind,
                "retry_delay_seconds": delay,
            }

        dlq_reason = (
            "RETRY_BUDGET_EXHAUSTED"
            if failure_kind in {"TRANSIENT", "TIMEOUT"}
            else "PERMANENT_FAILURE"
        )
        await finalize_job_with_lease(
            job_id,
            lease_token,
            status=JOB_STATUS_FAILED,
            error=f"{type(exc).__name__}: {exc}",
            failed_stage=current_stage,
            failure_type=failure_kind,
            stages=stages,
            elapsed_ms=elapsed_ms,
            dead_lettered=True,
            dead_letter_reason=dlq_reason,
            session_factory=factory,
        )
        try:
            async with factory() as db:
                await append_event(
                    db,
                    org_id=record.org_id,
                    actor_id=f"worker:{active_worker}",
                    action="INVESTIGATION_FAILED",
                    entity_type="INVESTIGATION",
                    entity_id=record.job_id,
                    outcome="FAILURE",
                    payload={
                        "case_id": record.case_id,
                        "account_id": record.account_id,
                        "failed_stage": current_stage,
                        "failure_type": failure_kind,
                        "dead_letter_reason": dlq_reason,
                        "error": str(exc)[:400],
                    },
                    correlation_id=record.correlation_id,
                    description="Investigation job failed and moved to dead-letter state.",
                )
                await db.commit()
        except Exception:  # noqa: BLE001
            pass
        return {
            "job_id": job_id,
            "outcome": "DEAD_LETTERED",
            "failure_type": failure_kind,
            "dead_letter_reason": dlq_reason,
        }
    finally:
        heartbeat_stop.set()
        hb_task.cancel()
        try:
            await hb_task
        except asyncio.CancelledError:
            pass


def _enqueue_celery_task(job_id: str, payload: dict[str, Any]) -> str:
    async_res = celery_app.send_task(
        "aegis.run_investigation",
        args=[job_id],
        kwargs={"correlation_id": payload.get("correlation_id")},
    )
    return str(async_res.id)


async def _run_and_dispose(coro):
    try:
        return await coro
    finally:
        # Close asyncpg pooled connections before asyncio.run() closes this task's event loop.
        await engine.dispose()


async def _sweep_async() -> dict[str, Any]:
    try:
        stale = await recover_stale_distributed_jobs()
        outbox = await dispatch_pending_outbox(_enqueue_celery_task)
        return {"stale": stale, "outbox": outbox}
    finally:
        await engine.dispose()


@celery_app.task(name="aegis.run_investigation", bind=True, acks_late=True)
def run_investigation_task(self, job_id: str, correlation_id: str | None = None) -> dict[str, Any]:
    worker_id = getattr(self.request, "hostname", None) or default_worker_id()
    outcome = asyncio.run(_run_and_dispose(execute_claimed_job(job_id, worker_id=worker_id)))
    if outcome.get("outcome") == "RETRY_SCHEDULED":
        delay = float(outcome.get("retry_delay_seconds") or 2.0)
        raise self.retry(countdown=delay, exc=TransientJobError("Scheduled exponential backoff retry"))
    return outcome


async def execute_batch_scoring(
    org_id: str,
    account_ids: list[str],
    *,
    session_factory=None,
) -> dict[str, Any]:
    """Batch-score tenant accounts inside bounded org subgraphs (Celery batch scoring)."""
    from uuid import UUID
    from app.services.ingestion import select_analysis_accounts

    factory = session_factory or AsyncSessionLocal
    org_uuid = UUID(str(org_id))
    selected, _ = select_analysis_accounts(account_ids, settings.MAX_ANALYZED_ACCOUNTS)

    results: list[dict[str, Any]] = []
    async with factory() as db:
        await pipeline_orchestrator.sync_with_lifecycle_db(db)
        for acc_id in selected:
            df, _ = await load_account_subgraph_transactions(db, org_uuid, acc_id)
            inv = await asyncio.to_thread(pipeline_orchestrator.run_account_investigation, acc_id, df, org_id=org_id)
            await persist_investigation(db, org_uuid, inv)
            await apply_investigation_risk_to_account(db, org_uuid, acc_id, inv)
            results.append({
                "account_id": acc_id,
                "composite_score": inv.get("risk_profile", {}).get("composite_score"),
                "gnn_score": inv.get("gnn_score"),
                "gnn_version": inv.get("gnn_version"),
            })
        await append_event(
            db,
            org_id=org_uuid,
            actor_id="worker:batch_scorer",
            action="BATCH_SCORING_COMPLETED",
            entity_type="ORGANIZATION",
            entity_id=str(org_uuid),
            payload={"accounts_scored": len(results), "gnn_enabled": bool(settings.ENABLE_LIVE_GNN)},
            description=f"Batch scored {len(results)} tenant account(s).",
        )
        await db.commit()
    return {"org_id": str(org_uuid), "accounts_scored": len(results), "results": results}


@celery_app.task(name="aegis.batch_score_accounts", bind=True)
def batch_score_accounts_task(self, org_id: str, account_ids: list[str]) -> dict[str, Any]:
    return asyncio.run(_run_and_dispose(execute_batch_scoring(org_id, account_ids)))


@celery_app.task(name="aegis.sweep_outbox_and_leases")
def sweep_outbox_and_leases_task() -> dict[str, Any]:
    return asyncio.run(_sweep_async())
