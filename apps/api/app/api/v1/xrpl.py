"""AEGIS — XRPL International Payment Connector Control API."""
from __future__ import annotations

from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentAuth, WriteAuth, require_org
from app.db.database import get_db
from app.services.audit_log import append_event
from app.services.xrpl_ingestor import xrpl_ingestor

router = APIRouter()

# Each watched account costs at least one upstream JSON-RPC round-trip per poll page.
MAX_XRPL_ACCOUNTS_PER_CONNECTOR = 50
XrplAccountAddress = Annotated[str, Field(min_length=1, max_length=128)]


class XrplStartRequest(BaseModel):
    network: Optional[Literal["testnet", "mainnet"]] = None
    mode: Optional[Literal["poll", "subscribe"]] = None
    accounts: Optional[list[XrplAccountAddress]] = Field(
        default=None, max_length=MAX_XRPL_ACCOUNTS_PER_CONNECTOR
    )
    currency_mode: Optional[Literal["xrp_only", "convert"]] = None
    reference_currency: Optional[str] = None
    poll_interval_seconds: Optional[float] = Field(default=None, ge=1.0, le=3600.0)
    alert_risk_threshold: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    case_risk_threshold: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    account_country_map: Optional[dict[str, str]] = None


@router.post("/start")
async def start_xrpl_ingestion(
    body: Optional[XrplStartRequest] = None,
    auth: WriteAuth = ...,
    db: AsyncSession = Depends(get_db),
):
    """Start XRPL transaction polling or WebSocket subscription for configured accounts."""
    org_id = require_org(auth)
    overrides = body.model_dump(exclude_none=True) if body is not None else {}
    cfg = xrpl_ingestor.build_config(overrides)
    if not cfg.accounts:
        raise HTTPException(
            status_code=400,
            detail="No XRPL accounts configured. Pass 'accounts' in request body or set XRPL_WATCH_ACCOUNTS.",
        )

    status_payload = await xrpl_ingestor.start(org_id, overrides=overrides)
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
        action="XRPL_INGESTION_START",
        entity_type="XRPL_CONNECTOR",
        entity_id=cfg.network,
        payload={
            "network": cfg.network,
            "mode": cfg.mode,
            "accounts_count": len(cfg.accounts),
            "currency_mode": cfg.currency_mode,
        },
        description=f"Started XRPL ({cfg.network}/{cfg.mode}) ingestion for {len(cfg.accounts)} account(s).",
    )
    await db.commit()
    return status_payload


@router.post("/stop")
async def stop_xrpl_ingestion(
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    """Stop active XRPL background polling or WebSocket subscription cleanly."""
    org_id = require_org(auth)
    status_payload = await xrpl_ingestor.stop(org_id=org_id)
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
        action="XRPL_INGESTION_STOP",
        entity_type="XRPL_CONNECTOR",
        entity_id=status_payload.get("network", "testnet"),
        payload={"txs_persisted": status_payload.get("txs_persisted", 0)},
        description="Stopped XRPL ingestion connector.",
    )
    await db.commit()
    return status_payload


@router.get("/status")
async def get_xrpl_ingestion_status(
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
):
    """Inspect XRPL ingestion state, persisted cursors, counters, and thresholds."""
    org_id = require_org(auth)
    return await xrpl_ingestor.get_status(db=db, org_id=org_id)
