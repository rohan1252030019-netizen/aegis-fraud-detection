"""AEGIS - Cryptographically Verifiable Audit Log API.

Access is restricted by explicit RBAC roles:
- ``VIEWER`` cannot read, verify, checkpoint, or export audit trails.
- ``ANALYST`` / ``INVESTIGATOR`` / ``ADMIN`` may inspect and verify their tenant chain.
- ``ADMIN`` / ``SUPER_ADMIN`` may create external checkpoints and export signed manifests.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import AdminAuth, DossierAuth, require_org
from app.db.database import get_db
from app.services.audit_crypto import signing_status
from app.services.audit_log import (
    append_event,
    checkpoint_to_dict,
    create_and_anchor_checkpoint,
    event_to_dict,
    export_verification_manifest,
    list_checkpoints,
    list_events,
    verify_chain,
)

router = APIRouter()


@router.get("/audit/events")
async def get_audit_events(
    auth: DossierAuth,
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    action: str | None = None,
    entity_type: str | None = None,
):
    """Paginated, newest-first audit trail for the caller's organization."""
    org_id = require_org(auth)
    rows, total = await list_events(
        db,
        org_id,
        page=page,
        page_size=page_size,
        action=action,
        entity_type=entity_type,
    )
    return {
        "items": [event_to_dict(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "chain_id": str(org_id),
        "signing": signing_status(),
    }


@router.get("/audit/verify")
async def verify_audit_chain(
    auth: DossierAuth,
    db: AsyncSession = Depends(get_db),
):
    """Recompute every hash, sequence link, Ed25519 signature, and anchor checkpoint."""
    return await verify_chain(db, require_org(auth))


@router.get("/audit/checkpoints")
async def get_audit_checkpoints(
    auth: DossierAuth,
    db: AsyncSession = Depends(get_db),
    limit: int = Query(50, ge=1, le=200),
):
    """List anchored audit checkpoints for the caller's tenant."""
    org_id = require_org(auth)
    rows = await list_checkpoints(db, org_id, limit=limit)
    return {"items": [checkpoint_to_dict(r) for r in rows], "chain_id": str(org_id)}


@router.post("/audit/checkpoints")
async def anchor_audit_checkpoint(
    auth: AdminAuth,
    db: AsyncSession = Depends(get_db),
):
    """Seal and externally anchor a checkpoint over the verified chain tail.

    The checkpoint is cryptographically signed only when an Ed25519 key is
    configured; otherwise it is anchored but reported as unsigned.
    """
    org_id = require_org(auth)
    try:
        cp = await create_and_anchor_checkpoint(db, org_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
        action="AUDIT_CHECKPOINT_CREATED",
        entity_type="AUDIT_CHECKPOINT",
        entity_id=str(cp.id),
        payload={"to_seq": cp.to_seq, "anchor_backend": cp.anchor_backend},
        description="Administrator anchored an external audit chain checkpoint.",
    )
    await db.commit()
    return checkpoint_to_dict(cp)


@router.get("/audit/export")
async def export_audit_manifest(
    auth: AdminAuth,
    db: AsyncSession = Depends(get_db),
):
    """Export an offline-verifiable audit manifest with events, checkpoints, and public keys."""
    org_id = require_org(auth)
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
        action="AUDIT_EXPORTED",
        entity_type="AUDIT_CHAIN",
        entity_id=str(org_id),
        description="Administrator exported full verifiable audit manifest.",
    )
    await db.commit()
    return await export_verification_manifest(db, org_id)
