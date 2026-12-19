"""AEGIS v3 Phase 8 - tenant-scoped service client administration.

Admin-only routes create, list, rotate and revoke service credentials. The
plaintext secret is returned exactly once at creation/rotation; list responses
never include secret material or hashes.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import AdminAuth, require_org
from app.db.database import get_db
from app.services.service_auth import (
    create_service_client,
    list_service_clients,
    revoke_service_client,
    rotate_service_secret,
    service_client_to_dict,
)

router = APIRouter()


class ServiceClientCreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    scopes: list[str] = Field(min_length=1, max_length=8)
    ttl_days: int | None = Field(default=None, ge=0, le=3650)


@router.get("/service-clients")
async def list_service_client_credentials(
    auth: AdminAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    rows = await list_service_clients(db, org_id)
    return {"org_id": str(org_id), "items": [service_client_to_dict(row) for row in rows]}


@router.post("/service-clients", status_code=201)
async def create_service_client_credential(
    payload: ServiceClientCreatePayload,
    auth: AdminAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    try:
        client, secret = await create_service_client(
            db,
            org_id=org_id,
            name=payload.name,
            scopes=payload.scopes,
            actor_id=str(auth.user.id),
            actor_email=getattr(auth.user, "email", None),
            ttl_days=payload.ttl_days,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await db.commit()
    return {
        "client": service_client_to_dict(client),
        "secret": secret,
        "secret_notice": "Store this secret now; it is never shown again.",
    }


@router.post("/service-clients/{client_id}/rotate")
async def rotate_service_client_credential(
    client_id: str,
    auth: AdminAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    try:
        client, secret = await rotate_service_secret(
            db,
            org_id=org_id,
            client_id=client_id,
            actor_id=str(auth.user.id),
            actor_email=getattr(auth.user, "email", None),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await db.commit()
    return {
        "client": service_client_to_dict(client),
        "secret": secret,
        "secret_notice": "Store this secret now; it is never shown again.",
    }


@router.post("/service-clients/{client_id}/revoke")
async def revoke_service_client_credential(
    client_id: str,
    auth: AdminAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    try:
        client = await revoke_service_client(
            db,
            org_id=org_id,
            client_id=client_id,
            actor_id=str(auth.user.id),
            actor_email=getattr(auth.user, "email", None),
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    await db.commit()
    return {"client": service_client_to_dict(client)}
