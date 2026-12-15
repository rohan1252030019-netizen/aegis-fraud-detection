"""Celery-driven consumer for the transactional event outbox.

Delivery model: **at-least-once**. The projection apply is idempotent per event
id, so a redelivery after a worker crash cannot double-count. Exactly-once
delivery is explicitly not claimed.

Scheduling: Celery beat enqueues ``aegis.consume_event_outbox`` every
``EVENT_OUTBOX_POLL_INTERVAL_SECONDS`` when ``EVENT_OUTBOX_WORKER_ENABLED`` is
on. The task drains at most ``EVENT_OUTBOX_WORKER_BATCH_SIZE`` events and exits;
beat provides the polling loop, so no worker blocks forever. Claiming is a
short transaction with ``FOR UPDATE SKIP LOCKED`` on PostgreSQL, and a stale
``PROCESSING`` lease is re-claimed after ``LEASE_SECONDS``.

Graceful shutdown: a ``worker_shutdown`` signal sets a module flag that the
drain loop checks between events, releasing already-claimed rows back to
``PENDING`` instead of losing them.
"""
from __future__ import annotations

import asyncio
import sys
from typing import Any

from celery.signals import worker_shutdown

from app.core.config import settings
from app.db.database import AsyncSessionLocal, engine
from app.events.outbox import LEASE_SECONDS, consume_outbox
from app.worker.celery_app import celery_app

_shutdown_requested = False


@worker_shutdown.connect
def _mark_shutdown(**_kwargs: Any) -> None:
    global _shutdown_requested
    _shutdown_requested = True


def reset_shutdown_flag() -> None:
    """Test/worker-restart helper: clear the process-wide shutdown marker."""
    global _shutdown_requested
    _shutdown_requested = False


def shutdown_requested() -> bool:
    return _shutdown_requested


def consumer_enabled() -> bool:
    return bool(settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_WORKER_ENABLED)


async def consume_event_outbox(
    *,
    limit: int | None = None,
    org_id: str | None = None,
    session_factory=None,
    should_stop=None,
) -> dict[str, Any]:
    """Drain one bounded batch of the outbox and return its metrics."""
    if not settings.EVENT_OUTBOX_ENABLED:
        return {"skipped": True, "reason": "EVENT_OUTBOX_ENABLED is off"}
    if not settings.EVENT_OUTBOX_WORKER_ENABLED and should_stop is None:
        return {"skipped": True, "reason": "EVENT_OUTBOX_WORKER_ENABLED is off"}

    batch = int(limit or settings.EVENT_OUTBOX_WORKER_BATCH_SIZE)
    batch = max(1, min(batch, 1000))
    tenant = org_id or (settings.EVENT_OUTBOX_WORKER_ORG_ID.strip() or None)
    result = await consume_outbox(
        session_factory or AsyncSessionLocal,
        limit=batch,
        lease_seconds=LEASE_SECONDS,
        org_id=tenant,
        max_attempts=settings.EVENT_OUTBOX_CONSUMER_MAX_ATTEMPTS,
        retry_base_seconds=settings.EVENT_OUTBOX_RETRY_BASE_SECONDS,
        retry_max_seconds=settings.EVENT_OUTBOX_RETRY_MAX_SECONDS,
        should_stop=should_stop or shutdown_requested,
    )
    payload = result.as_dict()
    payload.update(
        {
            "skipped": False,
            "batch_size": batch,
            "org_id": tenant,
            "poll_interval_seconds": float(settings.EVENT_OUTBOX_POLL_INTERVAL_SECONDS),
            "shutdown_requested": shutdown_requested(),
        }
    )
    return payload


def _run_batch(**kwargs: Any) -> dict[str, Any]:
    async def _runner() -> dict[str, Any]:
        try:
            return await consume_event_outbox(**kwargs)
        finally:
            # Close pooled async connections before asyncio.run() ends this loop.
            await engine.dispose()

    # The Windows Proactor loop creates an internal socketpair per loop and has
    # been observed to reset it (WinError 64) after several solo-pool tasks,
    # which stops the worker consuming. The selector loop has no such self-pipe.
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    return asyncio.run(_runner())


@celery_app.task(name="aegis.consume_event_outbox", bind=True, acks_late=True)
def consume_event_outbox_task(self, limit: int | None = None) -> dict[str, Any]:
    if not consumer_enabled():
        return {"skipped": True, "reason": "event outbox consumer disabled"}
    return _run_batch()


__all__ = [
    "consume_event_outbox",
    "consume_event_outbox_task",
    "consumer_enabled",
    "reset_shutdown_flag",
    "shutdown_requested",
]
