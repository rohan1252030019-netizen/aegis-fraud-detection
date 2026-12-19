"""AEGIS - Analytics, Alerts & Graph API"""
from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentAuth, WriteAuth, require_org
from app.db.database import get_db
from app.models.audit import Alert, Case
from app.models.enums import AlertStatus, RiskLevel
from app.models.transaction import Account, Transaction
from app.services.alert_lifecycle import (
    load_alert_for_org,
    reassess_alert_risk,
    transition_alert,
)
from app.services.neo4j_graph import (
    graph_reads_enabled,
    query_account_subgraph,
)
from app.services.transaction_loader import load_direct_transactions

logger = logging.getLogger(__name__)

router = APIRouter()


class AlertUpdatePayload(BaseModel):
    """Analyst alert reconciliation. At least one field must be supplied."""

    status: str | None = None
    risk_score: float | None = None
    risk_level: str | None = None
    reason: str | None = None


@router.get("/analytics/overview")
async def get_overview(auth: CurrentAuth, db: AsyncSession = Depends(get_db)):
    org_id = require_org(auth)
    q_acc = select(func.count(Account.id)).where(Account.org_id == org_id)
    q_tx = select(func.count(Transaction.id)).where(Transaction.org_id == org_id)
    q_high = select(func.count(Account.id)).where(
        Account.org_id == org_id,
        Account.risk_level.in_([RiskLevel.HIGH, RiskLevel.CRITICAL]),
    )
    q_flagged = select(func.count(Account.id)).where(
        Account.org_id == org_id,
        Account.risk_level.in_([RiskLevel.ELEVATED, RiskLevel.HIGH, RiskLevel.CRITICAL]),
    )
    q_alert = select(func.count(Alert.id)).where(
        Alert.org_id == org_id,
        Alert.status.in_([AlertStatus.NEW, AlertStatus.ACKNOWLEDGED]),
    )
    q_case = select(func.count(Case.id)).where(Case.org_id == org_id, Case.status == "OPEN")
    q_breakdown = (
        select(Account.risk_level, func.count(Account.id))
        .where(Account.org_id == org_id)
        .group_by(Account.risk_level)
    )

    total_accounts = (await db.execute(q_acc)).scalar_one() or 0
    total_transactions = (await db.execute(q_tx)).scalar_one() or 0
    high_risk_accounts = (await db.execute(q_high)).scalar_one() or 0
    flagged_entities = (await db.execute(q_flagged)).scalar_one() or 0
    active_alerts = (await db.execute(q_alert)).scalar_one() or 0
    open_cases = (await db.execute(q_case)).scalar_one() or 0
    tier_rows = (await db.execute(q_breakdown)).all()
    risk_breakdown = {tier.value: 0 for tier in RiskLevel}
    for level, cnt in tier_rows:
        if level:
            risk_breakdown[str(level)] = int(cnt)

    return {
        "total_accounts": total_accounts,
        "total_transactions": total_transactions,
        "high_risk_accounts": high_risk_accounts,
        "flagged_entities": flagged_entities,
        "active_alerts": active_alerts,
        "open_cases": open_cases,
        "risk_breakdown": risk_breakdown,
    }


@router.get("/alerts")
async def list_alerts(
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    q = select(Alert).where(Alert.org_id == require_org(auth))

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    q = q.order_by(Alert.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    items = (await db.execute(q)).scalars().all()

    return {
        "items": [
            {
                "id": str(a.id),
                "title": a.title,
                "severity": a.severity,
                "status": a.status,
                "alert_type": a.alert_type,
                "entity_id": a.entity_id,
                "risk_score": a.risk_score,
                "risk_level": a.risk_level,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in items
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.patch("/alerts/{alert_id}")
async def update_alert(
    alert_id: str,
    payload: AlertUpdatePayload,
    request: Request,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
):
    """Acknowledge, resolve or dismiss an alert, and optionally re-assess its risk.

    The status change, the audit entry and the outbox event commit together.
    """
    org_id = require_org(auth)
    alert = await load_alert_for_org(db, alert_id, org_id)
    if alert is None:
        raise HTTPException(404, f"Alert {alert_id} not found")
    if payload.status is None and payload.risk_score is None:
        raise HTTPException(422, "Supply a status, a risk_score, or both.")

    correlation_id = getattr(request.state, "correlation_id", None)
    actor_id = str(auth.user.id)
    result: dict = {}
    if payload.status is not None:
        try:
            result["status"] = await transition_alert(
                db,
                alert,
                to_status=payload.status,
                actor_id=actor_id,
                actor_email=auth.user.email,
                reason=payload.reason,
                correlation_id=correlation_id,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    if payload.risk_score is not None:
        level = (payload.risk_level or alert.risk_level or "").strip().upper()
        if level not in {item.value for item in RiskLevel}:
            raise HTTPException(
                422,
                "risk_level must be one of "
                + ", ".join(item.value for item in RiskLevel)
                + " when a risk score is supplied.",
            )
        if not 0.0 <= float(payload.risk_score) <= 100.0:
            raise HTTPException(422, "risk_score must be between 0 and 100.")
        result["risk"] = await reassess_alert_risk(
            db,
            alert,
            risk_score=payload.risk_score,
            risk_level=level,
            actor_id=actor_id,
            actor_email=auth.user.email,
            reason=payload.reason,
            correlation_id=correlation_id,
        )

    await db.commit()
    await db.refresh(alert)
    return {
        "id": str(alert.id),
        "status": alert.status,
        "risk_score": alert.risk_score,
        "risk_level": alert.risk_level,
        "changes": result,
    }


@router.get("/graph/subgraph/{account_id}")
async def get_subgraph(
    account_id: str,
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
    limit: int = Query(100, ge=1, le=500),
    since: datetime | None = Query(None),
    until: datetime | None = Query(None),
):
    org_id = require_org(auth)
    source = "sql"
    degraded = False
    fallback_reason: str | None = None
    accounts_set: set[str] = {account_id}
    edges: list[dict] = []
    truncated = False
    returned_txs = 0

    # Phase 4 opt-in: prefer the durable Neo4j projection when reads are enabled.
    # Any failure (driver missing, server down, auth error, timeout) degrades to
    # the existing SQL path instead of surfacing a 500.
    if graph_reads_enabled():
        try:
            projected = await query_account_subgraph(
                org_id,
                account_id,
                limit=limit + 1,
                since=since,
                until=until,
            )
            projected_edges = projected["edges"]
            truncated = len(projected_edges) > limit
            for edge in projected_edges[:limit]:
                accounts_set.add(edge["source"])
                accounts_set.add(edge["target"])
                edges.append({
                    "source": edge["source"],
                    "target": edge["target"],
                    "amount": float(edge["amount"]),
                })
            returned_txs = len(edges)
            source = "neo4j"
        except Exception as exc:  # noqa: BLE001 - fall back, never 500
            degraded = True
            fallback_reason = type(exc).__name__
            logger.warning(
                "Neo4j graph read failed; falling back to SQL subgraph: %s",
                type(exc).__name__,
            )

    if source != "neo4j":
        # Fetch limit + 1 to detect bounded truncation.
        fetched = await load_direct_transactions(db, org_id, account_id, limit + 1)
        truncated = len(fetched) > limit
        txs = fetched[:limit]
        if since is not None or until is not None:
            # Apply the same optional occurrence window on the fallback path.
            def _in_window(t) -> bool:
                ts = t.timestamp
                if ts is None or ts.tzinfo is None:
                    ts = ts.replace(tzinfo=since.tzinfo) if since is not None and since.tzinfo else ts
                if ts is None:
                    return False
                if since is not None and ts < since:
                    return False
                if until is not None and ts > until:
                    return False
                return True

            txs = [t for t in txs if _in_window(t)]
            truncated = truncated or len(fetched) > limit
        for t in txs:
            accounts_set.add(t.sender_account_id)
            accounts_set.add(t.receiver_account_id)
            edges.append({
                "source": t.sender_account_id,
                "target": t.receiver_account_id,
                "amount": float(t.amount),
            })
        returned_txs = len(txs)

    acc_q = select(Account).where(
        Account.org_id == org_id,
        Account.account_id.in_(list(accounts_set)),
    )

    accs = {a.account_id: a for a in (await db.execute(acc_q)).scalars().all()}

    nodes = [
        {
            "id": aid,
            "risk_level": accs[aid].risk_level if aid in accs else "LOW",
            "risk_score": accs[aid].composite_risk_score if aid in accs else 0.0,
        }
        for aid in accounts_set
    ]

    return {
        "nodes": nodes,
        "edges": edges,
        "center_account_id": account_id,
        "truncated": truncated,
        "warning": (
            f"Subgraph display truncated to {limit} transactions to prevent memory/UI exhaustion."
            if truncated
            else None
        ),
        "total_returned_txs": returned_txs,
        "source": source,
        "degraded": degraded,
        "fallback_reason": fallback_reason,
    }
