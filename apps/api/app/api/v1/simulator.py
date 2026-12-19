"""AEGIS v3 - Durable streaming simulator API."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentAuth, WriteAuth, require_org
from app.db.database import get_db
from app.services.simulator import (
    FAILED,
    SimulatorDisabled,
    create_run,
    get_run,
    list_runs,
    pause_run,
    resume_run,
    run_to_dict,
    simulator_status,
    stop_run,
    tick_run,
    update_run_controls,
)

router = APIRouter()


class SimulatorRunCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    mode: Literal["historical", "accelerated", "synthetic", "continuous"] = "synthetic"
    tps: float | None = Field(default=None, gt=0, le=100_000)
    speed: float | None = Field(default=None, gt=0, le=10_000)
    batch_size: int | None = Field(default=None, ge=1, le=10_000)
    total_events: int | None = Field(default=None, ge=0)
    fixture_records: list[dict[str, Any]] | None = Field(default=None, max_length=5000)


def _require_enabled() -> None:
    from app.core.config import settings

    if not settings.SIMULATOR_ENABLED:
        raise HTTPException(
            status_code=503,
            detail="Simulator is disabled (SIMULATOR_ENABLED=false).",
        )
    if not settings.UNIFIED_INGESTION_ENABLED:
        raise HTTPException(
            status_code=503,
            detail="Simulator requires unified ingestion (UNIFIED_INGESTION_ENABLED=true).",
        )


@router.get("/simulator/status")
async def get_simulator_status(
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    return await simulator_status(db, org_id)


@router.post("/simulator/runs", status_code=201)
async def start_simulator_run(
    payload: SimulatorRunCreate,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    try:
        run = await create_run(
            db,
            org_id=org_id,
            actor_id=str(auth.user.id),
            actor_email=getattr(auth.user, "email", None),
            name=payload.name,
            mode=payload.mode,
            tps=payload.tps,
            speed=payload.speed,
            batch_size=payload.batch_size,
            total_events=payload.total_events,
            fixture_records=payload.fixture_records,
        )
    except SimulatorDisabled as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    return {"run": run_to_dict(run)}


@router.get("/simulator/runs")
async def get_simulator_runs(
    auth: CurrentAuth,
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    rows = await list_runs(db, org_id, limit=limit)
    return {"org_id": str(org_id), "items": [run_to_dict(row) for row in rows]}


@router.get("/simulator/runs/{run_id}")
async def get_simulator_run(
    run_id: str,
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    run = await get_run(db, org_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Simulator run not found")
    return {"run": run_to_dict(run)}


@router.post("/simulator/runs/{run_id}/tick")
async def tick_simulator_run(
    run_id: str,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    run = await get_run(db, org_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Simulator run not found")
    try:
        result = await tick_run(db, run, actor_id=str(auth.user.id))
    except SimulatorDisabled as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    if result.get("status") == FAILED and result.get("error"):
        raise HTTPException(
            status_code=502,
            detail=(
                "Simulator tick failed; run marked FAILED with checkpoint preserved "
                f"({result.get('error')})."
            ),
        )
    return result


async def _transition(run_id: str, auth, db: AsyncSession, action: str) -> dict[str, Any]:
    _require_enabled()
    org_id = require_org(auth)
    run = await get_run(db, org_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Simulator run not found")
    fn = {"pause": pause_run, "resume": resume_run, "stop": stop_run}[action]
    try:
        updated = await fn(
            db,
            run,
            actor_id=str(auth.user.id),
            actor_email=getattr(auth.user, "email", None),
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await db.commit()
    return {"run": run_to_dict(updated)}


@router.post("/simulator/runs/{run_id}/pause")
async def pause_simulator_run(
    run_id: str, auth: WriteAuth, db: AsyncSession = Depends(get_db)
):
    return await _transition(run_id, auth, db, "pause")


@router.post("/simulator/runs/{run_id}/resume")
async def resume_simulator_run(
    run_id: str, auth: WriteAuth, db: AsyncSession = Depends(get_db)
):
    return await _transition(run_id, auth, db, "resume")


@router.post("/simulator/runs/{run_id}/stop")
async def stop_simulator_run(
    run_id: str, auth: WriteAuth, db: AsyncSession = Depends(get_db)
):
    return await _transition(run_id, auth, db, "stop")


class SimulatorControlsPayload(BaseModel):
    tps: float | None = Field(default=None, gt=0, le=100_000)
    speed: float | None = Field(default=None, gt=0, le=10_000)
    batch_size: int | None = Field(default=None, ge=1, le=10_000)


@router.post("/simulator/runs/{run_id}/controls")
async def update_simulator_run_controls(
    run_id: str,
    payload: SimulatorControlsPayload,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    run = await get_run(db, org_id, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Simulator run not found")
    try:
        updated = await update_run_controls(
            db,
            run,
            actor_id=str(auth.user.id),
            actor_email=getattr(auth.user, "email", None),
            tps=payload.tps,
            speed=payload.speed,
            batch_size=payload.batch_size,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await db.commit()
    return {"run": run_to_dict(updated)}
