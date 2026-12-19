"""AEGIS - Stateful Mule Monitoring & Evidence Timeline API (Phase 6)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import AdminAuth, CurrentAuth, WriteAuth, require_org
from app.db.database import get_db
from app.models.audit import Case
from app.services.audit_log import append_event
from app.services.mule_monitoring import (
    ALLOWED_TRANSITIONS,
    MONITORING_STATES,
    append_evidence,
    assess_entity_state,
    evidence_to_dict,
    get_entity_state,
    link_case_to_entity,
    list_entity_evidence,
    list_entity_states,
    list_recent_evidence,
    monitoring_status,
    normalize_entity_type,
    state_to_dict,
    transition_entity_state,
)

router = APIRouter()


class EvidenceCreatePayload(BaseModel):
    evidence_type: Literal["ANALYST_NOTE", "RISK_SIGNAL"] = "ANALYST_NOTE"
    summary: str = Field(min_length=1, max_length=1000)
    payload: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime | None = None
    case_id: uuid.UUID | None = None


class TransitionPayload(BaseModel):
    to_state: str = Field(min_length=1, max_length=32)
    reason: str = Field(min_length=1, max_length=1000)
    correlation_id: str | None = Field(default=None, max_length=64)


class LinkCasePayload(BaseModel):
    case_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=1000)
    correlation_id: str | None = Field(default=None, max_length=64)


def _require_enabled() -> None:
    if not settings.MULE_MONITORING_ENABLED:
        raise HTTPException(
            status_code=503,
            detail="Mule monitoring is disabled (MULE_MONITORING_ENABLED=false).",
        )


def _entity_type_or_400(value: str) -> str:
    try:
        return normalize_entity_type(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/monitoring/status")
async def get_monitoring_status(
    auth: CurrentAuth, db: AsyncSession = Depends(get_db)
):
    _require_enabled()
    org_id = require_org(auth)
    return await monitoring_status(db, org_id)


@router.get("/monitoring/entities")
async def list_monitoring_entities(
    auth: CurrentAuth,
    state: str | None = Query(default=None),
    entity_type: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    normalized_state = None
    if state:
        normalized_state = state.strip().upper()
        if normalized_state not in MONITORING_STATES:
            raise HTTPException(status_code=400, detail="Unknown monitoring state")
    normalized_type = _entity_type_or_400(entity_type) if entity_type else None
    rows = await list_entity_states(
        db,
        org_id,
        state=normalized_state,
        entity_type=normalized_type,
        limit=limit,
    )
    return {
        "org_id": str(org_id),
        "states": list(MONITORING_STATES),
        "allowed_transitions": {
            key: sorted(value) for key, value in ALLOWED_TRANSITIONS.items()
        },
        "items": [state_to_dict(row) for row in rows],
    }


@router.get("/monitoring/evidence/recent")
async def recent_monitoring_evidence(
    auth: CurrentAuth,
    limit: int = Query(default=100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    rows = await list_recent_evidence(db, org_id, limit=limit)
    return {"org_id": str(org_id), "items": [evidence_to_dict(row) for row in rows]}


@router.get("/monitoring/entities/{entity_type}/{entity_id}")
async def get_monitoring_entity(
    entity_type: str,
    entity_id: str,
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    normalized_type = _entity_type_or_400(entity_type)
    state = await get_entity_state(db, org_id, normalized_type, entity_id)
    if state is None:
        raise HTTPException(status_code=404, detail="No monitoring record for entity")
    evidence = await list_entity_evidence(
        db, org_id, normalized_type, entity_id, limit=200
    )
    linked_case = None
    if state.case_id:
        case = (
            await db.execute(
                select(Case).where(
                    Case.id == state.case_id, Case.org_id == state.org_id
                )
            )
        ).scalar_one_or_none()
        if case is not None:
            linked_case = {
                "id": str(case.id),
                "case_number": case.case_number,
                "title": case.title,
                "status": case.status,
                "priority": case.priority,
            }
    return {
        "org_id": str(org_id),
        "entity": state_to_dict(state),
        "linked_case": linked_case,
        "timeline": [evidence_to_dict(row) for row in evidence],
    }


@router.post("/monitoring/entities/{entity_type}/{entity_id}/evidence")
async def add_monitoring_evidence(
    entity_type: str,
    entity_id: str,
    payload: EvidenceCreatePayload,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    normalized_type = _entity_type_or_400(entity_type)
    actor_id = str(auth.user.id)
    audit_event = await append_event(
        db,
        org_id=org_id,
        actor_id=actor_id,
        actor_email=getattr(auth.user, "email", None),
        action="MULE_EVIDENCE_ADDED",
        entity_type="MULE_ENTITY",
        entity_id=f"{normalized_type}:{entity_id}",
        payload={
            "entity_type": normalized_type,
            "entity_id": entity_id,
            "evidence_type": payload.evidence_type,
            "summary": payload.summary[:250],
        },
        description=f"Analyst evidence added to {normalized_type}:{entity_id}.",
    )
    result = await append_evidence(
        db,
        org_id=org_id,
        entity_type=normalized_type,
        entity_id=entity_id,
        evidence_type=payload.evidence_type,
        source="analyst",
        summary=payload.summary,
        payload={**payload.payload, "audit_event_id": str(audit_event.id)},
        occurred_at=payload.occurred_at,
        event_id=str(audit_event.id),
        case_id=payload.case_id,
        created_by=actor_id,
    )
    await db.commit()
    state = await get_entity_state(db, org_id, normalized_type, entity_id)
    return {
        "appended": bool(result.get("appended")),
        "evidence_id": result.get("evidence_id"),
        "entity": state_to_dict(state) if state else None,
    }


@router.post("/monitoring/entities/{entity_type}/{entity_id}/transition")
async def transition_monitoring_entity(
    entity_type: str,
    entity_id: str,
    payload: TransitionPayload,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    normalized_type = _entity_type_or_400(entity_type)
    state = await get_entity_state(db, org_id, normalized_type, entity_id)
    if state is None:
        raise HTTPException(status_code=404, detail="No monitoring record for entity")
    try:
        result = await transition_entity_state(
            db,
            state,
            to_state=payload.to_state,
            actor_id=str(auth.user.id),
            actor_email=getattr(auth.user, "email", None),
            reason=payload.reason,
            correlation_id=payload.correlation_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await db.commit()
    return {
        "result": result,
        "entity": state_to_dict(state),
    }


@router.post("/monitoring/entities/{entity_type}/{entity_id}/assess")
async def run_policy_assessment(
    entity_type: str,
    entity_id: str,
    auth: AdminAuth,
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    normalized_type = _entity_type_or_400(entity_type)
    state = await get_entity_state(db, org_id, normalized_type, entity_id)
    if state is None:
        raise HTTPException(status_code=404, detail="No monitoring record for entity")
    result = await assess_entity_state(
        db, state, actor_id=str(auth.user.id), correlation_id=None
    )
    await db.commit()
    return {"result": result, "entity": state_to_dict(state)}


@router.post("/monitoring/entities/{entity_type}/{entity_id}/link-case")
async def link_monitoring_case(
    entity_type: str,
    entity_id: str,
    payload: LinkCasePayload,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    _require_enabled()
    org_id = require_org(auth)
    normalized_type = _entity_type_or_400(entity_type)
    state = await get_entity_state(db, org_id, normalized_type, entity_id)
    if state is None:
        raise HTTPException(status_code=404, detail="No monitoring record for entity")
    try:
        result = await link_case_to_entity(
            db,
            state,
            case_id=payload.case_id,
            actor_id=str(auth.user.id),
            actor_email=getattr(auth.user, "email", None),
            reason=payload.reason,
            correlation_id=payload.correlation_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    return {"result": result, "entity": state_to_dict(state)}
