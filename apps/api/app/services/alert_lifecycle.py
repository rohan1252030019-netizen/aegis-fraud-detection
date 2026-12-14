"""Alert lifecycle mutations with same-transaction event emission.

Alerts were previously append-only: ingestion created rows and the API only read
them. This module is the sole write path for acknowledgement, resolution,
dismissal and analyst risk re-assessment, so the state change, its audit entry
and its outbox event share one database transaction.

Every call appends exactly one audit event; that audit row id is the event
discriminator. A repeated request therefore produces a second, auditable state
change and a distinct event, while a retry of one request reuses the same audit
id and is deduplicated by the outbox primary key.
"""
from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.events.lifecycle import emit_alert_risk_updated, emit_alert_status_changed
from app.models.audit import Alert
from app.models.enums import AlertStatus
from app.services.audit_log import append_event

ALLOWED_TRANSITIONS = {
    AlertStatus.ACKNOWLEDGED.value,
    AlertStatus.RESOLVED.value,
    AlertStatus.DISMISSED.value,
}

_AUDIT_ACTIONS = {
    AlertStatus.ACKNOWLEDGED.value: "ALERT_ACKNOWLEDGED",
    AlertStatus.RESOLVED.value: "ALERT_RESOLVED",
    AlertStatus.DISMISSED.value: "ALERT_DISMISSED",
}


async def load_alert_for_org(
    db: AsyncSession, alert_id: str, org_id: UUID | str
) -> Alert | None:
    try:
        alert_uuid = UUID(str(alert_id))
    except (TypeError, ValueError):
        return None
    return (
        await db.execute(
            select(Alert).where(Alert.id == alert_uuid, Alert.org_id == UUID(str(org_id)))
        )
    ).scalar_one_or_none()


async def transition_alert(
    db: AsyncSession,
    alert: Alert,
    *,
    to_status: str,
    actor_id: str | None,
    actor_email: str | None = None,
    reason: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Apply one alert status change, its audit row and its event atomically.

    The caller owns the commit. Returns a small result describing whether the
    row actually moved.
    """
    target = str(to_status).strip().upper()
    if target not in ALLOWED_TRANSITIONS:
        raise ValueError(f"Unsupported alert status: {to_status}")
    previous = str(alert.status or "")
    if previous == target:
        return {"changed": False, "from_status": previous, "to_status": target}

    alert.status = target
    audit_event = await append_event(
        db,
        org_id=alert.org_id,
        actor_id=actor_id,
        actor_email=actor_email,
        action=_AUDIT_ACTIONS[target],
        entity_type="ALERT",
        entity_id=str(alert.id),
        payload={
            "alert_id": str(alert.id),
            "from_status": previous,
            "to_status": target,
            "reason": reason,
            "account_id": str(alert.entity_id),
        },
        correlation_id=correlation_id,
        description=f"Alert {alert.id} moved from {previous} to {target}.",
    )
    await emit_alert_status_changed(
        db,
        alert,
        from_status=previous,
        to_status=target,
        actor_id=actor_id,
        audit_event=audit_event,
        correlation_id=correlation_id,
        reason=reason,
    )
    return {
        "changed": True,
        "from_status": previous,
        "to_status": target,
        "audit_event_id": str(audit_event.id),
    }


async def reassess_alert_risk(
    db: AsyncSession,
    alert: Alert,
    *,
    risk_score: float,
    risk_level: str,
    actor_id: str | None,
    actor_email: str | None = None,
    reason: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Record an analyst risk re-assessment without overwriting history silently."""
    previous_score = alert.risk_score
    previous_level = alert.risk_level
    new_score = float(risk_score)
    new_level = str(risk_level).strip().upper()
    if previous_score == new_score and (previous_level or "").upper() == new_level:
        return {"changed": False}

    alert.risk_score = new_score
    alert.risk_level = new_level
    audit_event = await append_event(
        db,
        org_id=alert.org_id,
        actor_id=actor_id,
        actor_email=actor_email,
        action="ALERT_RISK_REASSESSED",
        entity_type="ALERT",
        entity_id=str(alert.id),
        payload={
            "alert_id": str(alert.id),
            "previous_risk_score": previous_score,
            "risk_score": new_score,
            "previous_risk_level": previous_level,
            "risk_level": new_level,
            "reason": reason,
        },
        correlation_id=correlation_id,
        description=f"Alert {alert.id} risk re-assessed to {new_score}.",
    )
    await emit_alert_risk_updated(
        db,
        alert,
        previous_risk_score=previous_score,
        previous_risk_level=previous_level,
        actor_id=actor_id,
        audit_event=audit_event,
        correlation_id=correlation_id,
    )
    return {
        "changed": True,
        "previous_risk_score": previous_score,
        "risk_score": new_score,
        "audit_event_id": str(audit_event.id),
    }


__all__ = [
    "ALLOWED_TRANSITIONS",
    "load_alert_for_org",
    "reassess_alert_risk",
    "transition_alert",
]
