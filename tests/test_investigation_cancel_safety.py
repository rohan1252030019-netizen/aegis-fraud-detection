"""Regression: cancelling an investigation must not abort in-flight DB work.

Forcibly cancelling the local worker task can interrupt an ``aiosqlite``
commit halfway through. The interrupted connection can be returned to the
pool with an open write transaction, which then locks the whole SQLite
database for every later request (observed as repeated HTTP 500
``database is locked``). Cancellation must therefore be cooperative: persist
``cancel_requested`` and let the worker stop at its next checkpoint.
"""
from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.services import investigation_manager as inv_mod  # noqa: E402


class _FakeRecord:
    celery_task_id = None
    execution_backend = "local"


async def test_cancel_job_leaves_in_flight_task_running(monkeypatch):
    async def _fake_load(job_id: str):
        return _FakeRecord()

    async def _fake_mark(job_id: str, reason: str):
        return True

    monkeypatch.setattr(inv_mod, "load_job_record", _fake_load)
    monkeypatch.setattr(inv_mod, "mark_cancelled", _fake_mark)

    manager = inv_mod.InvestigationJobManager()
    started = asyncio.Event()

    async def _worker() -> None:
        started.set()
        await asyncio.sleep(60)

    task = asyncio.create_task(_worker())
    manager._local_tasks["job-cancel-safety"] = task
    await started.wait()

    try:
        assert await manager.cancel_job("job-cancel-safety") is True
        # Give an abrupt ``task.cancel()`` a chance to be delivered.
        await asyncio.sleep(0.05)
        assert not task.cancelled(), (
            "cancel_job() forcibly cancelled the in-flight worker task; this can "
            "interrupt a SQLite commit and leave the database locked"
        )
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
