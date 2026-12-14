"""AEGIS - Investigation Cases & Decision Management API"""
from __future__ import annotations

import asyncio
import re
import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
import pandas as pd
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import (
    CurrentAuth,
    DossierAuth,
    WriteAuth,
    require_org,
)
from app.db.database import get_db
from app.events.lifecycle import (
    emit_case_assigned,
    emit_case_decision,
    emit_case_status_changed,
)
from app.models.audit import Case
from app.models.transaction import Transaction
from app.services.audit_log import append_event
from app.services.ingestion import apply_investigation_risk_to_account
from app.services.investigation_manager import investigation_manager
from app.services.investigation_store import (
    list_investigations,
    persist_investigation,
    to_timeline_entry,
)
from app.services.ml_case_service import generate_and_verify_ml_case_briefing
from app.services.pipeline_orchestrator import pipeline_orchestrator
from app.services.transaction_loader import load_account_subgraph_transactions
from ml.behavioral.detector import BEHAVIORAL_FEATURES
from ml.threat_memory.store import ThreatPatternRecord

router = APIRouter()
# One process-wide orchestrator (and therefore one threat store, detector,
# transformer and LLM client). No endpoint or script may build its own copy.
orchestrator = pipeline_orchestrator
threat_store = orchestrator.threat_memory

_ACCOUNT_RE = re.compile(r"(ACC_[A-Za-z0-9_]+)")


class FeedbackPayload(BaseModel):
    decision: Literal["TRUE_POSITIVE", "FALSE_POSITIVE", "NEEDS_REVIEW"]
    notes: str = ""
    analyst_name: str = "Senior AML Investigator"
    account_id: str | None = None


class WhatIfPayload(BaseModel):
    ablations: list[str]  # e.g., ["TEMPORAL", "BEHAVIORAL", "GRAPH", "THREAT_MEMORY"]


class CaseUpdatePayload(BaseModel):
    status: str | None = None
    priority: str | None = None
    assigned_to: str | None = None
    note: str | None = None


class BriefingPayload(BaseModel):
    custom_briefing_text: str | None = None


def _case_to_dict(c: Case) -> dict:
    return {
        "id": str(c.id),
        "case_number": c.case_number,
        "title": c.title,
        "description": c.description,
        "status": c.status,
        "priority": c.priority,
        "final_decision": c.final_decision,
        "source": getattr(c, "source", "ingestion") or "ingestion",
        "severity": getattr(c, "severity", None),
        "assigned_to": getattr(c, "assigned_to", None),
        "ml_scored_event_id": str(c.ml_scored_event_id) if getattr(c, "ml_scored_event_id", None) else None,
        "cluster_id": getattr(c, "cluster_id", None),
        "evidence_json": getattr(c, "evidence_json", None),
        "notes_json": list(getattr(c, "notes_json", None) or []),
        "briefing_json": getattr(c, "briefing_json", None),
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if getattr(c, "updated_at", None) else None,
    }


async def _load_case_for_org(db: AsyncSession, case_id: str, org_id) -> Case:
    """Load a case only inside the caller's tenant. 404 avoids tenant enumeration."""
    try:
        val_uuid = uuid.UUID(case_id)
        q = select(Case).where((Case.case_number == case_id) | (Case.id == val_uuid))
    except (ValueError, AttributeError):
        q = select(Case).where(Case.case_number == case_id)
    q = q.where(Case.org_id == org_id)
    case = (await db.execute(q)).scalar_one_or_none()
    if not case:
        raise HTTPException(404, f"Case {case_id} not found")
    return case


async def _require_account_in_tenant(db: AsyncSession, account_id: str, org_id) -> None:
    """Refuse to investigate an account whose transactions belong to another tenant."""
    ownership = (await db.execute(
        select(Transaction.id).where(
            Transaction.org_id == org_id,
            (Transaction.sender_account_id == account_id)
            | (Transaction.receiver_account_id == account_id),
        ).limit(1)
    )).first()
    if ownership is None:
        raise HTTPException(404, f"Account {account_id} not found")


def _resolve_case_account(case: Case, explicit: str | None) -> str | None:
    """Find the account a case is about, without inventing an identifier."""
    if explicit:
        return explicit
    for text in (case.title, case.description):
        if not text:
            continue
        match = _ACCOUNT_RE.search(text)
        if match:
            return match.group(1)
    return None


async def _load_account_frame(db: AsyncSession, org_id, account_id: str) -> pd.DataFrame:
    """Load the tenant-owned transactions that define this account's behaviour."""
    rows = (await db.execute(
        select(Transaction).where(
            Transaction.org_id == org_id,
            (Transaction.sender_account_id == account_id)
            | (Transaction.receiver_account_id == account_id),
        )
    )).scalars().all()
    return pd.DataFrame([
        {
            "transaction_id": t.transaction_id,
            "sender_account_id": t.sender_account_id,
            "receiver_account_id": t.receiver_account_id,
            "amount": float(t.amount),
            "currency": t.currency,
            "transaction_type": t.transaction_type,
            "timestamp": t.timestamp.isoformat() if t.timestamp else "",
        }
        for t in rows
    ])


def build_feedback_record(
    case: Case,
    account_id: str,
    df: pd.DataFrame,
    decision: str,
    notes: str,
    analyst_name: str,
) -> ThreatPatternRecord:
    """Build a threat-memory record from the account's real extracted features.

    The signature is never a constant: it is whatever the behavioural detector
    computes from this tenant's transactions, so similarity matching stays
    meaningful after analyst feedback.
    """
    feature_map = orchestrator.behavioral_detector.extract_features(account_id, df)
    signature = [float(feature_map.get(name, 0.0)) for name in BEHAVIORAL_FEATURES]
    risk = {"TRUE_POSITIVE": 90.0, "FALSE_POSITIVE": 20.0}.get(decision, 55.0)

    return ThreatPatternRecord(
        pattern_id=f"TP_CASE_{case.case_number}_{uuid.uuid4().hex[:8]}",
        pattern_type="INVESTIGATOR_VALIDATED",
        account_id=account_id,
        risk_score=risk,
        confirmed_status=decision,
        feature_signature=signature,
        topology_description=(
            f"Analyst validated outcome for {case.case_number}: {notes or 'no notes'}"
        ),
        analyst_notes=f"{analyst_name}: {notes}".strip(": "),
        origin="INVESTIGATOR_FEEDBACK",
        source_case=case.case_number,
        org_id=str(case.org_id) if case.org_id is not None else None,
    )


@router.get("/cases")
async def list_cases(
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    status: str | None = None,
):
    q = select(Case).where(Case.org_id == require_org(auth))
    if status:
        q = q.where(Case.status == status)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    items = (await db.execute(q.order_by(Case.created_at.desc()).offset((page - 1) * page_size).limit(page_size))).scalars().all()

    return {
        "items": [_case_to_dict(c) for c in items],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/cases/investigations")
async def list_investigation_jobs(
    auth: DossierAuth,
    limit: int = Query(25, ge=1, le=200),
    status: str | None = None,
):
    """List durable investigation jobs for the caller's tenant."""
    org_id = require_org(auth)
    items = await investigation_manager.list_jobs(org_id, limit=limit, status=status)
    return {"items": items, "total": len(items)}


@router.get("/cases/{case_id}")
async def get_case(case_id: str, auth: CurrentAuth, db: AsyncSession = Depends(get_db)):
    case = await _load_case_for_org(db, case_id, require_org(auth))
    return _case_to_dict(case)


@router.patch("/cases/{case_id}")
async def update_case(
    case_id: str,
    payload: CaseUpdatePayload,
    request: Request,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    """Update status, priority, assignee, or append an investigation note (audit-logged)."""
    org_id = require_org(auth)
    case = await _load_case_for_org(db, case_id, org_id)
    previous_status = str(case.status or "")
    previous_assignee = case.assigned_to

    changes: dict = {}
    if payload.status is not None and payload.status.strip():
        norm_status = payload.status.strip().upper()
        if norm_status not in {"OPEN", "INVESTIGATING", "ESCALATED", "RESOLVED", "CLOSED"}:
            raise HTTPException(422, f"Unsupported case status: {payload.status}")
        case.status = norm_status
        changes["status"] = norm_status
    if payload.priority is not None and payload.priority.strip():
        norm_prio = payload.priority.strip().upper()
        if norm_prio not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
            raise HTTPException(422, f"Unsupported case priority: {payload.priority}")
        case.priority = norm_prio
        changes["priority"] = norm_prio
    if payload.assigned_to is not None:
        assignee = payload.assigned_to.strip() or None
        case.assigned_to = assignee
        changes["assigned_to"] = assignee
    if payload.note is not None and payload.note.strip():
        notes = list(case.notes_json or [])
        notes.append({
            "text": payload.note.strip(),
            "author": auth.user.email,
            "created_at": datetime.now(UTC).isoformat(),
        })
        case.notes_json = notes
        changes["note_added"] = True

    if changes:
        audit_event = await append_event(
            db,
            org_id=org_id,
            actor_id=str(auth.user.id),
            actor_email=auth.user.email,
            action="CASE_UPDATED",
            entity_type="CASE",
            entity_id=case.case_number,
            payload=changes,
            correlation_id=getattr(request.state, "correlation_id", None),
            description=f"Investigator updated case {case.case_number}.",
        )
        correlation_id = getattr(request.state, "correlation_id", None)
        actor_id = str(auth.user.id)
        if "status" in changes:
            await emit_case_status_changed(
                db,
                case,
                from_status=previous_status,
                to_status=str(case.status),
                actor_id=actor_id,
                audit_event=audit_event,
                correlation_id=correlation_id,
            )
        if "assigned_to" in changes and changes["assigned_to"] != previous_assignee:
            await emit_case_assigned(
                db,
                case,
                previous_assignee=previous_assignee,
                actor_id=actor_id,
                audit_event=audit_event,
                correlation_id=correlation_id,
            )
        await db.commit()
        await db.refresh(case)

    return _case_to_dict(case)


@router.post("/cases/{case_id}/briefing")
async def generate_case_briefing(
    case_id: str,
    request: Request,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
    payload: BriefingPayload | None = Body(default=None),
):
    """Generate and verify an investigation briefing for a case (Ollama or deterministic fallback)."""
    org_id = require_org(auth)
    case = await _load_case_for_org(db, case_id, org_id)

    custom_text = payload.custom_briefing_text if payload else None
    briefing_result = await asyncio.to_thread(
        generate_and_verify_ml_case_briefing, case, custom_briefing_text=custom_text
    )
    case.briefing_json = briefing_result

    ver = briefing_result.get("verification", {})
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
        action="CASE_BRIEFING_GENERATED",
        entity_type="CASE",
        entity_id=case.case_number,
        payload={
            "provider": briefing_result.get("provider"),
            "overall_status": ver.get("overall_status"),
            "verified_count": ver.get("verified_count"),
            "rejected_count": ver.get("rejected_count"),
        },
        correlation_id=getattr(request.state, "correlation_id", None),
        description=f"Generated and verified briefing for {case.case_number}.",
    )
    await db.commit()
    return briefing_result


@router.post("/cases/{case_id}/investigate/{account_id}")
async def start_investigation_job(
    case_id: str,
    account_id: str,
    request: Request,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """
    Initiates a durable asynchronous AEGIS multi-layer investigation job.
    Returns immediately with job_id, execution backend, and initial stage states.
    """
    org_id = require_org(auth)
    await _load_case_for_org(db, case_id, org_id)
    await _require_account_in_tenant(db, account_id, org_id)
    correlation_id = getattr(request.state, "correlation_id", None)
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
        action="INVESTIGATION_STARTED",
        entity_type="INVESTIGATION",
        entity_id=f"{case_id}:{account_id}",
        payload={
            "case_id": case_id,
            "account_id": account_id,
            "idempotency_key": idempotency_key,
        },
        correlation_id=correlation_id,
        description="Investigator submitted a background investigation job.",
    )
    job_dict = await investigation_manager.submit_job(
        db=db,
        case_id=case_id,
        account_id=account_id,
        org_id=org_id,
        idempotency_key=idempotency_key,
        correlation_id=correlation_id,
        actor_id=str(auth.user.id),
    )
    return job_dict


@router.get("/cases/investigations/{job_id}")
async def get_investigation_job(
    job_id: str,
    auth: DossierAuth,
):
    """Returns the real-time stage progress, timings, and result of an investigation job.

    Jobs are also persisted, so a job started before a restart is returned from
    the database with ``live: false`` and an explicit terminal status instead
    of a misleading 404.
    """
    job = await investigation_manager.get_job(job_id)
    if not job or job.org_id != require_org(auth):
        raise HTTPException(404, f"Investigation job {job_id} not found")
    return job.to_dict()


@router.post("/cases/investigations/{job_id}/cancel")
async def cancel_investigation_job(
    job_id: str,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    """Safely cancels an in-flight investigation job."""
    org_id = require_org(auth)
    job = await investigation_manager.get_job(job_id)
    if not job or job.org_id != org_id:
        raise HTTPException(404, f"Investigation job {job_id} not found")
    cancelled = await investigation_manager.cancel_job(
        job_id, actor_id=str(auth.user.id)
    )
    if not cancelled:
        raise HTTPException(
            409,
            f"Investigation job {job_id} is already {job.status} and cannot be cancelled.",
        )
    refreshed = await investigation_manager.get_job(job_id)
    final_status = refreshed.status if refreshed else "CANCELLED"
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
        action="INVESTIGATION_CANCELLED",
        entity_type="INVESTIGATION",
        entity_id=job_id,
        payload={"case_id": job.case_id, "account_id": job.account_id, "status": final_status},
        description="Investigator cancelled a background investigation.",
    )
    await db.commit()
    return {
        "job_id": job_id,
        "status": final_status,
        "message": "Investigation cancellation recorded.",
    }


@router.get("/cases/{case_id}/investigate/{account_id}")
async def run_investigation(
    case_id: str,
    account_id: str,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    """
    Executes bounded-subgraph AEGIS pipeline investigation off the event loop (sync endpoint fallback).
    """
    org_id = require_org(auth)
    await _load_case_for_org(db, case_id, org_id)
    await _require_account_in_tenant(db, account_id, org_id)

    df, subgraph_meta = await load_account_subgraph_transactions(
        db, org_id, account_id, max_rows=settings.INVESTIGATION_MAX_TX_ROWS
    )

    results = await asyncio.to_thread(orchestrator.run_account_investigation, account_id, df, org_id=str(org_id))
    results["case_id"] = case_id
    results["subgraph_scope"] = subgraph_meta
    record = await persist_investigation(db, org_id, results, case_id=case_id)
    await apply_investigation_risk_to_account(db, org_id, account_id, results)
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
        action="INVESTIGATION_COMPLETED",
        entity_type="INVESTIGATION",
        entity_id=record.investigation_id,
        payload={
            "case_id": case_id,
            "account_id": account_id,
            "composite_score": results.get("risk_profile", {}).get("composite_score"),
            "risk_level": results.get("risk_profile", {}).get("risk_level"),
            "mode": "synchronous",
        },
        description="Synchronous investigation completed.",
    )
    await db.commit()
    results["investigation_id"] = record.investigation_id
    return results


@router.post("/cases/{case_id}/feedback")
async def submit_case_feedback(
    case_id: str,
    payload: FeedbackPayload,
    request: Request,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    """
    Records human investigator feedback (TRUE_POSITIVE, FALSE_POSITIVE, NEEDS_REVIEW)
    and updates the persistent Threat Memory store for active learning.
    """
    org_id = require_org(auth)
    case = await _load_case_for_org(db, case_id, org_id)

    account_id = _resolve_case_account(case, payload.account_id)
    if not account_id:
        raise HTTPException(
            422,
            "Cannot derive a feature signature: the case has no account_id "
            "and no ACC_ identifier in its title or description.",
        )
    await _require_account_in_tenant(db, account_id, org_id)
    df = await _load_account_frame(db, org_id, account_id)
    if df.empty:
        raise HTTPException(
            422,
            f"No tenant-owned transactions exist for {account_id}; "
            "refusing to store a fabricated feature signature.",
        )

    previous_status = str(case.status or "")
    case.final_decision = payload.decision
    new_status = "RESOLVED" if payload.decision in ["TRUE_POSITIVE", "FALSE_POSITIVE"] else "ESCALATED"
    case.status = new_status

    # Record into the shared Threat Memory store using this account's real features.
    record = build_feedback_record(
        case=case,
        account_id=account_id,
        df=df,
        decision=payload.decision,
        notes=payload.notes,
        analyst_name=payload.analyst_name,
    )

    correlation_id = getattr(request.state, "correlation_id", None)
    audit_event = await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
        action="CASE_DECISION",
        entity_type="CASE",
        entity_id=case.case_number,
        payload={
            "decision": payload.decision,
            "account_id": account_id,
            "pattern_id": record.pattern_id,
            "analyst_name": payload.analyst_name,
            "notes_present": bool(payload.notes),
        },
        description="Investigator recorded a case decision.",
        correlation_id=correlation_id,
    )
    await emit_case_decision(
        db,
        case,
        decision=payload.decision,
        from_status=previous_status,
        to_status=new_status,
        actor_id=str(auth.user.id),
        account_id=account_id,
        audit_event=audit_event,
        correlation_id=correlation_id,
    )
    if previous_status != new_status:
        await emit_case_status_changed(
            db,
            case,
            from_status=previous_status,
            to_status=new_status,
            actor_id=str(auth.user.id),
            audit_event=audit_event,
            correlation_id=correlation_id,
        )
    await db.commit()
    threat_store.add_threat_pattern(record)

    return {
        "case_id": case_id,
        "account_id": account_id,
        "decision": payload.decision,
        "status": case.status,
        "threat_memory_updated": True,
        "threat_memory_status": record.verification_status,
        "pattern_id": record.pattern_id,
        "feature_signature": record.feature_signature,
        "message": "Analyst feedback was stored in quarantine for review.",
    }


@router.post("/cases/{case_id}/what-if")
async def run_what_if_analysis(
    case_id: str,
    account_id: str,
    payload: WhatIfPayload,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    """
    Simulates: 'What happens to the risk score if specific evidence layers are ablated?'
    """
    org_id = require_org(auth)
    await _load_case_for_org(db, case_id, org_id)
    await _require_account_in_tenant(db, account_id, org_id)

    df, subgraph_meta = await load_account_subgraph_transactions(
        db, org_id, account_id, max_rows=settings.WHATIF_MAX_TX_ROWS
    )

    base = await asyncio.to_thread(orchestrator.run_account_investigation, account_id, df, org_id=str(org_id))
    base_score = base["risk_profile"]["composite_score"]

    # Compute counterfactual score by zeroing out ablated components
    t_val = 0.0 if "TEMPORAL" in payload.ablations else base["temporal_evidence"]["score"]
    a_val = 0.0 if "BEHAVIORAL" in payload.ablations else base["behavioral_evidence"]["score"]
    g_val = 0.0 if "GRAPH" in payload.ablations else base["graph_evidence"]["score"]

    fused_counterfactual = await asyncio.to_thread(
        orchestrator.fusion_engine.fuse,
        account_id=account_id,
        temporal_score=t_val,
        behavioral_score=a_val,
        graph_score=g_val,
    )

    delta = round(fused_counterfactual.composite_score - base_score, 1)

    return {
        "account_id": account_id,
        "baseline_composite_score": base_score,
        "counterfactual_composite_score": fused_counterfactual.composite_score,
        "delta": delta,
        "ablations_applied": payload.ablations,
        "subgraph_scope": subgraph_meta,
        "analysis": (
            f"Ablating {', '.join(payload.ablations)} changes composite risk from {base_score} "
            f"to {fused_counterfactual.composite_score} ({delta:+0.1f} pts)."
        ),
    }


@router.get("/cases/{case_id}/timeline")
async def get_risk_timeline(
    case_id: str,
    account_id: str,
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
):
    """
    Chronological progression of risk scores, transactions, and alert events.
    """
    org_id = require_org(auth)
    await _load_case_for_org(db, case_id, org_id)

    records = await list_investigations(db, org_id, account_id, limit=200)
    if not records:
        return {
            "account_id": account_id,
            "insufficient_data": True,
            "reason": (
                "No persisted investigation history exists for this account. "
                "Run an investigation to create a real risk timeline."
            ),
            "timeline_events": [],
            "initial_risk": None,
            "final_risk": None,
        }

    timeline = []
    previous: float | None = None
    for record in records:
        timeline.append(to_timeline_entry(record, previous))
        previous = record.composite_score

    return {
        "account_id": account_id,
        "insufficient_data": False,
        "timeline_events": timeline,
        "initial_risk": records[0].composite_score,
        "final_risk": records[-1].composite_score,
    }
