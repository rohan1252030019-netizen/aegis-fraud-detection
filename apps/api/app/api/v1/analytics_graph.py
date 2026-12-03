"""AEGIS - Analytics, Alerts & Graph API"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import CurrentAuth, require_org
from app.db.database import get_db
from app.models.audit import Alert, Case
from app.models.enums import AlertStatus, RiskLevel
from app.models.transaction import Account, Transaction

router = APIRouter()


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


@router.get("/graph/subgraph/{account_id}")
async def get_subgraph(
    account_id: str,
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
    limit: int = Query(100, ge=1, le=500),
):
    q = select(Transaction).where(
        Transaction.org_id == require_org(auth),
        or_(
            Transaction.sender_account_id == account_id,
            Transaction.receiver_account_id == account_id,
        ),
    ).order_by(Transaction.timestamp.desc())

    # Fetch limit + 1 to detect bounded truncation
    fetched = (await db.execute(q.limit(limit + 1))).scalars().all()
    truncated = len(fetched) > limit
    txs = fetched[:limit]

    accounts_set = {account_id}
    edges = []

    for t in txs:
        accounts_set.add(t.sender_account_id)
        accounts_set.add(t.receiver_account_id)
        edges.append({
            "source": t.sender_account_id,
            "target": t.receiver_account_id,
            "amount": float(t.amount),
        })

    acc_q = select(Account).where(
        Account.org_id == require_org(auth),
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
        "total_returned_txs": len(txs),
    }
