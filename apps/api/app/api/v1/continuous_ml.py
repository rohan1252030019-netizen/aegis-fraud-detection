"""AEGIS v3 - Continuous fast-path ML status and decision APIs."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentAuth, require_org
from app.db.database import get_db
from app.services.continuous_ml import (
    continuous_ml_status,
    decision_to_dict,
    list_decisions,
)

router = APIRouter()


@router.get("/continuous/status")
async def get_continuous_ml_status(
    auth: CurrentAuth, db: AsyncSession = Depends(get_db)
):
    org_id = require_org(auth)
    return await continuous_ml_status(db, org_id)


@router.get("/continuous/decisions")
async def get_continuous_ml_decisions(
    auth: CurrentAuth,
    status: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    rows = await list_decisions(db, org_id, status=status, limit=limit)
    return {
        "org_id": str(org_id),
        "items": [decision_to_dict(row) for row in rows],
    }
