"""AEGIS - durable-ish background runner for large dataset ingestion.

Small uploads are processed synchronously by the route so the response can
carry the full result (and so existing API clients/tests are unaffected).
Uploads above ``INGEST_ASYNC_THRESHOLD_BYTES`` are written to disk, recorded as
an ``IngestionJob`` and processed by an asyncio background task. The client
polls ``GET /upload/jobs/{job_id}`` for real progress instead of a fake 90%
animation that never advances.

Live progress lives in this process; the database row remains the durable
record. After a restart the status endpoint reports the persisted terminal
status with ``live: false`` rather than inventing progress.
"""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.config import settings
from app.db import database
from app.models.audit import IngestionJob
from app.services.ingestion_pipeline import (
    IngestionDatasetError,
    run_ingestion_pipeline,
)

TERMINAL_STATUSES = {"COMPLETED", "FAILED", "CANCELLED"}
logger = logging.getLogger(__name__)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def job_dir() -> Path:
    path = Path(settings.INGESTION_JOB_DIR)
    if not path.is_absolute():
        path = Path(settings.UPLOAD_DIR) / path
    path.mkdir(parents=True, exist_ok=True)
    return path


class IngestionJobManager:
    def __init__(self) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._reservations: dict[str, int] = {}
        # One heavy ingestion at a time keeps RAM and CPU bounded on a single
        # API node. Additional jobs stay QUEUED and report that state honestly.
        # The lock is created per event loop so tests and multi-loop hosts can
        # reuse the singleton safely.
        self._run_lock: asyncio.Lock | None = None
        self._run_lock_loop: asyncio.AbstractEventLoop | None = None

    def _lock_for_current_loop(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._run_lock is None or self._run_lock_loop is not loop:
            self._run_lock = asyncio.Lock()
            self._run_lock_loop = loop
        return self._run_lock

    @contextmanager
    def reserve_slot(self, org_id: Any):
        org = str(org_id)
        active_orgs = [state["org_id"] for state in self._jobs.values() if state["status"] not in TERMINAL_STATUSES]
        available = (
            len(active_orgs) + sum(self._reservations.values()) < settings.INGESTION_MAX_ACTIVE_JOBS
            and active_orgs.count(org) + self._reservations.get(org, 0) < settings.INGESTION_MAX_ACTIVE_JOBS_PER_ORG
        )
        if not available:
            yield False
            return
        self._reservations[org] = self._reservations.get(org, 0) + 1
        try:
            yield True
        finally:
            self._reservations[org] -= 1
            if self._reservations[org] == 0:
                del self._reservations[org]

    def register(
        self,
        *,
        job_id: str,
        org_id: Any,
        filename: str,
        file_size_bytes: int,
        source_path: str,
        extension: str,
        actor_id: str | None,
        actor_email: str | None,
        proxy_ja3: str | None = None,
    ) -> dict[str, Any]:
        state = {
            "job_id": job_id,
            "org_id": str(org_id),
            "filename": filename,
            "file_size_bytes": file_size_bytes,
            "source_path": source_path,
            "extension": extension,
            "actor_id": actor_id,
            "actor_email": actor_email,
            "proxy_ja3": proxy_ja3,
            "status": "QUEUED",
            "stage": "QUEUED",
            "stage_label": "Queued behind another ingestion job...",
            "progress": 0,
            "metrics": None,
            "data_quality": None,
            "warnings": [],
            "analysis": None,
            "error": None,
            "detail": None,
            "created_at": _utc_now(),
            "completed_at": None,
        }
        self._jobs[job_id] = state
        task = asyncio.create_task(self._run(job_id))
        self._tasks[job_id] = task
        return self.snapshot(job_id)

    def snapshot(self, job_id: str) -> dict[str, Any] | None:
        state = self._jobs.get(job_id)
        if state is None:
            return None
        payload = dict(state)
        payload.pop("source_path", None)
        payload.pop("actor_id", None)
        payload.pop("actor_email", None)
        payload.pop("proxy_ja3", None)
        payload.pop("extension", None)
        payload.pop("org_id", None)
        payload["live"] = state["status"] not in TERMINAL_STATUSES
        return payload

    async def get(self, job_id: str, org_id: Any) -> dict[str, Any] | None:
        state = self._jobs.get(job_id)
        if state is not None:
            if state["org_id"] != str(org_id):
                return None
            return self.snapshot(job_id)
        return await self._load_persisted(job_id, org_id)

    async def _load_persisted(self, job_id: str, org_id: Any) -> dict[str, Any] | None:
        try:
            job_uuid = uuid.UUID(str(job_id))
        except (TypeError, ValueError):
            return None
        async with database.AsyncSessionLocal() as db:
            job = (
                await db.execute(
                    select(IngestionJob).where(
                        IngestionJob.id == job_uuid,
                        IngestionJob.org_id == org_id,
                    )
                )
            ).scalar_one_or_none()
        if job is None:
            return None
        # A job that is still QUEUED/RUNNING in the database but absent from
        # this process was cut off by a restart. Report that honestly instead
        # of leaving the client polling a job that can never progress.
        if job.status not in TERMINAL_STATUSES:
            async with database.AsyncSessionLocal() as db:
                stale = (
                    await db.execute(
                        select(IngestionJob).where(IngestionJob.id == job_uuid)
                    )
                ).scalar_one_or_none()
                if stale is not None and stale.status not in TERMINAL_STATUSES:
                    stale.status = "FAILED"
                    await db.commit()
            return {
                "job_id": str(job.id),
                "filename": job.filename,
                "file_size_bytes": job.file_size_bytes,
                "status": "FAILED",
                "stage": "FAILED",
                "stage_label": (
                    "This job was interrupted by an API restart. Re-upload the "
                    "dataset to run it again."
                ),
                "progress": 0,
                "metrics": None,
                "data_quality": None,
                "warnings": [],
                "analysis": None,
                "error": (
                    "The API restarted while this ingestion job was running, so "
                    "it did not complete. Please re-upload the dataset."
                ),
                "detail": None,
                "created_at": job.created_at.isoformat() if job.created_at else None,
                "completed_at": None,
                "live": False,
                "recovered": True,
            }
        return {
            "job_id": str(job.id),
            "filename": job.filename,
            "file_size_bytes": job.file_size_bytes,
            "status": job.status,
            "stage": job.status,
            "stage_label": (
                "Persisted job record (live progress is only available in the "
                "API process that ran the job)."
            ),
            "progress": 100 if job.status == "COMPLETED" else 0,
            "metrics": None,
            "data_quality": None,
            "warnings": [],
            "analysis": None,
            "error": None,
            "detail": None,
            "created_at": job.created_at.isoformat() if job.created_at else None,
            "completed_at": None,
            "live": False,
            "recovered": True,
        }

    def _set(
        self,
        job_id: str,
        *,
        status: str | None = None,
        stage: str | None = None,
        stage_label: str | None = None,
        progress: int | None = None,
    ) -> None:
        state = self._jobs.get(job_id)
        if state is None:
            return
        if status is not None:
            state["status"] = status
        if stage is not None:
            state["stage"] = stage
        if stage_label is not None:
            state["stage_label"] = stage_label
        if progress is not None:
            state["progress"] = max(0, min(100, int(progress)))

    def _progress_callback(self, job_id: str):
        def _update(stage: str, percent: int, label: str) -> None:
            self._set(
                job_id,
                status="RUNNING",
                stage=stage,
                stage_label=label,
                progress=percent,
            )

        return _update

    async def _run(self, job_id: str) -> None:
        state = self._jobs.get(job_id)
        if state is None:
            return
        source = Path(state["source_path"])
        job_uuid = uuid.UUID(job_id)
        try:
            async with self._lock_for_current_loop():
                self._set(
                    job_id,
                    status="RUNNING",
                    stage="STARTING",
                    stage_label="Starting ingestion worker...",
                    progress=2,
                )
                async with database.AsyncSessionLocal() as db:
                    job = (
                        await db.execute(
                            select(IngestionJob).where(IngestionJob.id == job_uuid)
                        )
                    ).scalar_one()
                    job.status = "RUNNING"
                    await db.commit()

                    self._set(job_id, stage_label="Parsing uploaded dataset...", progress=3)
                    csv_path = str(source) if state["extension"] == "csv" else None
                    df = None
                    if csv_path is None:
                        raw = await asyncio.to_thread(source.read_bytes)
                        data = json.loads(raw.decode("utf-8"))
                        if isinstance(data, dict) and "transactions" in data:
                            data = data["transactions"]
                        import pandas as pd

                        df = pd.DataFrame(data)
                        if state.get("proxy_ja3") and "ja3_hash" not in df.columns:
                            df["ja3_hash"] = state["proxy_ja3"]

                    result = await run_ingestion_pipeline(
                        db,
                        job=job,
                        org_id=job.org_id,
                        filename=state["filename"],
                        total_bytes=state["file_size_bytes"],
                        df=df,
                        csv_path=csv_path,
                        proxy_ja3=state.get("proxy_ja3"),
                        progress=self._progress_callback(job_id),
                        actor_id=state.get("actor_id"),
                        actor_email=state.get("actor_email"),
                    )
                    job.status = "COMPLETED"
                    await db.commit()

                state.update(
                    {
                        "status": "COMPLETED",
                        "stage": "COMPLETED",
                        "stage_label": "Ingestion and detection pipeline completed.",
                        "progress": 100,
                        "metrics": result.get("metrics"),
                        "data_quality": result.get("data_quality"),
                        "warnings": result.get("warnings") or [],
                        "analysis": result.get("analysis"),
                        "completed_at": _utc_now(),
                    }
                )
        except IngestionDatasetError as exc:
            await self._fail(job_uuid, state, exc.message, exc.detail)
        except asyncio.CancelledError:
            await self._fail(job_uuid, state, "Ingestion job cancelled.", None)
            raise
        except Exception:  # noqa: BLE001 - surfaced to the poller and DB
            logger.exception("Ingestion job %s failed", job_id)
            message = "Ingestion failed during processing. Check the gateway logs for this job."
            await self._fail(
                job_uuid,
                state,
                message,
                {"message": message, "error_code": "INGESTION_FAILED"},
            )
        finally:
            self._tasks.pop(job_id, None)
            finished = [
                key for key, job_state in self._jobs.items()
                if key not in self._tasks and job_state["status"] in TERMINAL_STATUSES
            ]
            for key in finished[:-128]:
                self._jobs.pop(key, None)
            try:
                source.unlink(missing_ok=True)
            except OSError:
                pass

    async def _fail(
        self,
        job_uuid: uuid.UUID,
        state: dict[str, Any],
        message: str,
        detail: dict[str, Any] | None,
    ) -> None:
        state.update(
            {
                "status": "FAILED",
                "stage": "FAILED",
                "stage_label": message,
                "error": message,
                "detail": detail,
                "completed_at": _utc_now(),
            }
        )
        try:
            async with database.AsyncSessionLocal() as db:
                job = (
                    await db.execute(
                        select(IngestionJob).where(IngestionJob.id == job_uuid)
                    )
                ).scalar_one_or_none()
                if job is not None:
                    job.status = "FAILED"
                    await db.commit()
        except Exception:  # noqa: BLE001 - the in-memory state already has the error
            pass


ingestion_job_manager = IngestionJobManager()
