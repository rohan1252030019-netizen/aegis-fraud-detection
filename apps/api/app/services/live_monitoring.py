"""AEGIS v3 - Live monitoring read model and entity event timeline (Phase 7).

Counts and rows come from the tenant's real outbox/monitoring tables. Nothing
is synthesized. When the feature is disabled or the database query fails, the
response says so explicitly; the UI never renders fake live telemetry.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.outbox import outbox_stats, utcnow
from app.models.event import EventOutbox
from app.models.monitoring import MuleEvidence
from app.services.mule_monitoring import (
    evidence_to_dict,
    list_entity_evidence,
    monitoring_status,
    normalize_entity_type,
)


def _as_utc(value):
    if value is None:
        return None
    from datetime import timezone

    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _org_uuid(org_id: Any) -> uuid.UUID:
    return org_id if isinstance(org_id, uuid.UUID) else uuid.UUID(str(org_id))


def _safe_event(row: EventOutbox) -> dict[str, Any]:
    """Whitelisted event summary; never return raw payload or secrets."""
    payload = row.payload or {}
    summary: dict[str, Any] = {}
    for key in (
        "transaction_id",
        "sender_account_id",
        "receiver_account_id",
        "account_id",
        "alert_id",
        "case_id",
        "amount",
        "currency",
        "source",
        "risk_band",
        "scenario",
    ):
        value = payload.get(key)
        if value not in (None, ""):
            summary[key] = value if isinstance(value, (int, float, bool)) else str(value)[:128]
    return {
        "event_id": str(row.event_id),
        "event_type": row.event_type,
        "event_version": int(row.event_version or 0),
        "aggregate_type": row.aggregate_type,
        "aggregate_id": row.aggregate_id,
        "producer": row.producer,
        "status": row.status,
        "occurred_at": _as_utc(row.occurred_at).isoformat() if row.occurred_at else None,
        "created_at": _as_utc(row.created_at).isoformat() if row.created_at else None,
        "published_at": _as_utc(row.published_at).isoformat() if row.published_at else None,
        "attempts": int(row.attempts or 0),
        "summary": summary,
    }


def _event_matches_entity(row: EventOutbox, entity_id: str) -> bool:
    target = str(entity_id).strip()
    if not target:
        return False
    if str(row.aggregate_id) == target:
        return True
    payload = row.payload or {}
    for key in (
        "sender_account_id",
        "receiver_account_id",
        "account_id",
        "entity_id",
        "alert_id",
        "case_id",
        "transaction_id",
    ):
        value = payload.get(key)
        if value is not None and str(value) == target:
            return True
    return False


async def live_snapshot(
    db: AsyncSession, org_id: Any, *, limit: int | None = None
) -> dict[str, Any]:
    org = _org_uuid(org_id)
    generated = utcnow()
    enabled = bool(settings.LIVE_MONITORING_ENABLED)
    if not enabled:
        return {
            "enabled": False,
            "status": "DISABLED",
            "reason": "LIVE_MONITORING_ENABLED=false",
            "org_id": str(org),
            "generated_at": generated.isoformat(),
            "stale_after_seconds": max(2.0, float(settings.LIVE_MONITORING_POLL_SECONDS) * 3),
            "monitoring": {"status": "DISABLED", "counts": {}, "active_leases": 0},
            "outbox": {"status": "DISABLED"},
            "last_event_at": None,
            "consumer_lag_seconds": 0.0,
            "events": [],
            "evidence": [],
            "empty": True,
        }

    max_events = int(limit if limit is not None else settings.LIVE_MONITORING_MAX_EVENTS)
    max_events = max(1, min(max_events, 200))

    outbox = await outbox_stats(db, org_id=str(org))
    outbox["status"] = (
        "DEGRADED"
        if outbox.get("dead_letter", 0) > 0
        or outbox.get("failed", 0) > 0
        or outbox.get("oldest_pending_age_seconds", 0.0) > 300
        else "OPERATIONAL"
    )
    outbox.update(
        {
            "consumer_enabled": bool(
                settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_WORKER_ENABLED
            ),
            "dead_letter": int(outbox.get("dead_letter", 0)),
            "delivery_semantics": "at-least-once; idempotent apply per event id",
        }
    )

    last_event_at = (
        await db.execute(
            select(func.max(EventOutbox.occurred_at)).where(EventOutbox.org_id == org)
        )
    ).scalar_one_or_none()
    last_published_at = (
        await db.execute(
            select(func.max(EventOutbox.published_at)).where(
                EventOutbox.org_id == org, EventOutbox.published_at.is_not(None)
            )
        )
    ).scalar_one_or_none()
    rows = list(
        (
            await db.execute(
                select(EventOutbox)
                .where(EventOutbox.org_id == org)
                .order_by(desc(EventOutbox.occurred_at), desc(EventOutbox.created_at))
                .limit(max_events)
            )
        )
        .scalars()
        .all()
    )
    monitoring = await monitoring_status(db, org)
    evidence = await recent_evidence_for_org(db, org, limit=min(20, max_events))
    consumer_lag_seconds = float(outbox.get("oldest_pending_age_seconds", 0.0) or 0.0)
    status = "DEGRADED" if outbox["status"] == "DEGRADED" or consumer_lag_seconds > 300 else "OPERATIONAL"
    return {
        "enabled": True,
        "status": status,
        "org_id": str(org),
        "generated_at": generated.isoformat(),
        "stale_after_seconds": max(2.0, float(settings.LIVE_MONITORING_POLL_SECONDS) * 3),
        "last_event_at": _as_utc(last_event_at).isoformat() if last_event_at else None,
        "last_published_at": _as_utc(last_published_at).isoformat() if last_published_at else None,
        "consumer_lag_seconds": round(consumer_lag_seconds, 3),
        "outbox": outbox,
        "monitoring": monitoring,
        "events": [_safe_event(row) for row in rows],
        "evidence": evidence,
        "empty": not rows and not evidence,
    }


async def entity_timeline(
    db: AsyncSession,
    org_id: Any,
    entity_id: str,
    *,
    limit: int = 50,
) -> dict[str, Any]:
    org = _org_uuid(org_id)
    target = str(entity_id or "").strip()
    if not target:
        raise ValueError("entity_id must not be empty")
    max_items = max(1, min(int(limit), 200))
    # Bounded scan of the tenant's recent outbox events, filtered by exact
    # entity references in the validated payload/aggregate. No cross-tenant read.
    candidates = list(
        (
            await db.execute(
                select(EventOutbox)
                .where(EventOutbox.org_id == org)
                .order_by(desc(EventOutbox.occurred_at), desc(EventOutbox.created_at))
                .limit(2000)
            )
        )
        .scalars()
        .all()
    )
    events = [_safe_event(row) for row in candidates if _event_matches_entity(row, target)][:max_items]
    evidence: list[dict[str, Any]] = []
    for raw_type in ("account", "device", "counterparty", "case"):
        try:
            rows = await list_entity_evidence(
                db, org, normalize_entity_type(raw_type), target, limit=max_items
            )
            evidence.extend(evidence_to_dict(row) for row in rows)
        except ValueError:
            continue
    evidence.sort(key=lambda item: item.get("occurred_at") or item.get("created_at") or "")
    return {
        "org_id": str(org),
        "entity_id": target,
        "generated_at": utcnow().isoformat(),
        "events": events,
        "evidence": evidence[:max_items],
        "empty": not events and not evidence,
    }


async def recent_evidence_for_org(
    db: AsyncSession, org_id: Any, *, limit: int = 50
) -> list[dict[str, Any]]:
    org = _org_uuid(org_id)
    rows = (
        await db.execute(
            select(MuleEvidence)
            .where(MuleEvidence.org_id == org)
            .order_by(desc(MuleEvidence.occurred_at), desc(MuleEvidence.created_at))
            .limit(max(1, min(int(limit), 200)))
        )
    ).scalars().all()
    return [evidence_to_dict(row) for row in rows]
