"""Celery entry point for advancing simulator runs."""
from __future__ import annotations

import asyncio
from typing import Any

from app.db.database import engine
from app.worker.celery_app import celery_app


async def _tick_and_dispose(limit: int = 20) -> dict[str, Any]:
    try:
        from app.services.simulator import tick_active_runs

        return await tick_active_runs(limit=limit)
    finally:
        await engine.dispose()


@celery_app.task(name="aegis.tick_simulators")
def tick_simulators_task(limit: int = 20) -> dict[str, Any]:
    return asyncio.run(_tick_and_dispose(limit=limit))
