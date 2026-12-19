"""AEGIS v3 - Live monitoring snapshot, SSE stream and entity timeline API."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import CurrentAuth, require_org
from app.db.database import get_db
from app.services.live_monitoring import entity_timeline, live_snapshot

router = APIRouter()


def _require_enabled() -> None:
    if not settings.LIVE_MONITORING_ENABLED:
        raise HTTPException(
            status_code=503,
            detail="Live monitoring is disabled (LIVE_MONITORING_ENABLED=false).",
        )


@router.get("/live/snapshot")
async def get_live_snapshot(
    auth: CurrentAuth,
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    return await live_snapshot(db, org_id, limit=limit)


@router.get("/live/entities/{entity_id}/timeline")
async def get_live_entity_timeline(
    entity_id: str,
    auth: CurrentAuth,
    limit: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    try:
        return await entity_timeline(db, org_id, entity_id, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/live/stream")
async def stream_live_snapshot(
    request: Request,
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
):
    """Server-sent snapshots for the live monitoring page.

    The client uses fetch + ReadableStream so the JWT stays in the Authorization
    header (never in a query string). The stream is bounded in duration and
    emits an explicit error event before closing if a snapshot query fails.
    """
    _require_enabled()
    org_id = require_org(auth)
    poll = max(0.25, min(float(settings.LIVE_MONITORING_POLL_SECONDS), 10.0))
    duration = max(poll, min(float(settings.LIVE_MONITORING_SSE_SECONDS), 120.0))

    async def event_stream():
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration
        while loop.time() < deadline:
            if await request.is_disconnected():
                break
            try:
                snapshot = await live_snapshot(db, org_id)
                yield f"event: snapshot\ndata: {json.dumps(snapshot, default=str)}\n\n"
            except Exception as exc:  # noqa: BLE001
                payload = {"error": type(exc).__name__, "generated_at": _now_iso()}
                yield f"event: error\ndata: {json.dumps(payload)}\n\n"
                break
            await asyncio.sleep(poll)
        yield "event: end\ndata: {\"reason\":\"stream_duration_elapsed\"}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


def _now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()
