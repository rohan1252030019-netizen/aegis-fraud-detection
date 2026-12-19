"""Feature-flagged producers for alert, case and investigation lifecycles.

Identity model
--------------

An event id must be **stable for one real transition** and **different for the
next one**. Two cases have to be told apart:

- a *valid successive transition* (a case is closed, then reopened, then closed
  again) must produce a new event each time;
- a *retry* of the same transition (a duplicated call, a worker that crashed
  after committing, a replayed request) must produce nothing new.

Actor-driven transitions are therefore keyed on the audit entry that records
them: every supported alert/case mutation already appends exactly one audit row,
so the audit row id is a natural, unique, replay-safe discriminator. Machine
transitions are keyed on the job's lease/attempt state, which is itself guarded
by an atomic conditional ``UPDATE`` that can only succeed once per attempt.

Events are always written into the caller's session, so they commit or roll back
with the state change they describe.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.outbox import emit_event, utcnow
from app.events.policy import deterministic_event_id

SYSTEM_ACTOR = "system"

_ALERT_RECONCILE_EVENTS = {
    "ACKNOWLEDGED": "alert.acknowledged",
    "RESOLVED": "alert.resolved",
    "DISMISSED": "alert.dismissed",
}


def _occurred(value: Any) -> datetime:
    """Normalize a database timestamp to an aware UTC instant.

    SQLite returns naive datetimes for ``DateTime(timezone=True)``; the envelope
    validator rejects naive timestamps, so a naive value is read as UTC.
    """
    if isinstance(value, datetime):
        return (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
    return utcnow()


def alerts_enabled() -> bool:
    return bool(settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_ALERT_ENABLED)


def cases_enabled() -> bool:
    return bool(settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_CASE_ENABLED)


def investigations_enabled() -> bool:
    return bool(
        settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_INVESTIGATION_ENABLED
    )


def monitoring_enabled() -> bool:
    return bool(
        settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_MONITORING_ENABLED
    )


def transition_event_id(
    *,
    domain: str,
    event_type: str,
    aggregate_id: str,
    discriminator: str | int,
) -> str:
    """Deterministic id for one lifecycle transition.

    ``discriminator`` is the audit-row id for actor-driven transitions and the
    attempt/transition key for machine-driven ones.
    """
    return deterministic_event_id(
        "lifecycle", domain, event_type, str(aggregate_id), str(discriminator)
    )


def _actor(value: str | None) -> str:
    return value or SYSTEM_ACTOR


def _audit_id(audit_event: Any | None) -> str | None:
    if audit_event is None:
        return None
    metadata = getattr(audit_event, "id", None)
    return str(metadata) if metadata else None


# --------------------------------------------------------------------- alerts


async def emit_alert_raised(
    db: AsyncSession,
    alert: Any,
    *,
    source: str,
    actor_id: str | None = None,
    correlation_id: str | None = None,
    audit_event: Any | None = None,
) -> bool:
    """Emit ``alert.raised`` for a newly persisted alert row."""
    if not alerts_enabled():
        return False
    if alert.id is None:
        # The primary key is minted at flush time; same transaction, no commit.
        await db.flush()
    alert_id = str(alert.id)
    await emit_event(
        db,
        event_type="alert.raised",
        org_id=alert.org_id,
        aggregate_type="alert",
        aggregate_id=alert_id,
        event_id=transition_event_id(
            domain="alert",
            event_type="alert.raised",
            aggregate_id=alert_id,
            discriminator=_audit_id(audit_event) or alert_id,
        ),
        payload={
            "alert_id": alert_id,
            "account_id": str(alert.entity_id),
            "severity": str(alert.severity),
            "risk_score": float(alert.risk_score or 0.0),
            "source": source,
            "summary": str(alert.title)[:500],
            "alert_type": str(alert.alert_type),
            "actor_id": _actor(actor_id),
        },
        correlation_id=correlation_id,
        occurred_at=_occurred(getattr(alert, "created_at", None)),
    )
    return True


async def emit_alert_status_changed(
    db: AsyncSession,
    alert: Any,
    *,
    from_status: str,
    to_status: str,
    actor_id: str | None,
    audit_event: Any | None = None,
    correlation_id: str | None = None,
    reason: str | None = None,
) -> bool:
    """Emit the transition event for an acknowledgement, resolution or dismissal."""
    if not alerts_enabled():
        return False
    event_type = _ALERT_RECONCILE_EVENTS.get(to_status.upper())
    if event_type is None:
        # No supported event for this target state: do not invent one.
        return False
    alert_id = str(alert.id)
    discriminator = _audit_id(audit_event) or f"{from_status}->{to_status}"
    await emit_event(
        db,
        event_type=event_type,
        org_id=alert.org_id,
        aggregate_type="alert",
        aggregate_id=alert_id,
        event_id=transition_event_id(
            domain="alert",
            event_type=event_type,
            aggregate_id=alert_id,
            discriminator=discriminator,
        ),
        payload={
            "alert_id": alert_id,
            "from_status": from_status,
            "to_status": to_status,
            "actor_id": _actor(actor_id),
            "reason": reason,
            "severity": str(alert.severity),
        },
        correlation_id=correlation_id,
    )
    return True


async def emit_alert_risk_updated(
    db: AsyncSession,
    alert: Any,
    *,
    previous_risk_score: float | None,
    previous_risk_level: str | None,
    actor_id: str | None,
    audit_event: Any | None = None,
    correlation_id: str | None = None,
) -> bool:
    """Emit ``alert.risk_updated`` when an alert's risk assessment changes."""
    if not alerts_enabled():
        return False
    alert_id = str(alert.id)
    discriminator = _audit_id(audit_event) or (
        f"risk:{previous_risk_score}->{alert.risk_score}"
    )
    await emit_event(
        db,
        event_type="alert.risk_updated",
        org_id=alert.org_id,
        aggregate_type="alert",
        aggregate_id=alert_id,
        event_id=transition_event_id(
            domain="alert",
            event_type="alert.risk_updated",
            aggregate_id=alert_id,
            discriminator=discriminator,
        ),
        payload={
            "alert_id": alert_id,
            "previous_risk_score": (
                float(previous_risk_score) if previous_risk_score is not None else None
            ),
            "risk_score": float(alert.risk_score or 0.0),
            "previous_risk_level": previous_risk_level,
            "risk_level": str(alert.risk_level or ""),
            "actor_id": _actor(actor_id),
        },
        correlation_id=correlation_id,
    )
    return True


# ---------------------------------------------------------------------- cases


async def emit_case_opened(
    db: AsyncSession,
    case: Any,
    *,
    actor_id: str | None,
    account_ids: Iterable[str] | None = None,
    reason: str | None = None,
    audit_event: Any | None = None,
    correlation_id: str | None = None,
) -> bool:
    """Emit ``case.opened`` in the transaction that created the case row."""
    if not cases_enabled():
        return False
    if case.id is None:
        await db.flush()
    case_id = str(case.id)
    accounts = [str(a) for a in (account_ids or []) if a]
    evidence = case.evidence_json if isinstance(case.evidence_json, dict) else {}
    if not accounts:
        derived = evidence.get("account_id") or evidence.get("account_ids")
        if isinstance(derived, str):
            accounts = [derived]
        elif isinstance(derived, (list, tuple)):
            accounts = [str(a) for a in derived]
    await emit_event(
        db,
        event_type="case.opened",
        org_id=case.org_id,
        aggregate_type="case",
        aggregate_id=case_id,
        event_id=transition_event_id(
            domain="case",
            event_type="case.opened",
            aggregate_id=case_id,
            discriminator=_audit_id(audit_event) or case_id,
        ),
        payload={
            "case_id": case_id,
            "case_number": str(case.case_number),
            "account_ids": accounts,
            "opened_by": _actor(actor_id),
            "priority": str(case.priority),
            "reason": reason or str(case.source),
            "status": str(case.status),
            "source": str(case.source),
        },
        correlation_id=correlation_id,
        occurred_at=_occurred(getattr(case, "created_at", None)),
    )
    return True


async def emit_case_assigned(
    db: AsyncSession,
    case: Any,
    *,
    previous_assignee: str | None,
    actor_id: str | None,
    audit_event: Any | None = None,
    correlation_id: str | None = None,
) -> bool:
    if not cases_enabled():
        return False
    case_id = str(case.id)
    await emit_event(
        db,
        event_type="case.assigned",
        org_id=case.org_id,
        aggregate_type="case",
        aggregate_id=case_id,
        event_id=transition_event_id(
            domain="case",
            event_type="case.assigned",
            aggregate_id=case_id,
            discriminator=_audit_id(audit_event) or f"{previous_assignee}->{case.assigned_to}",
        ),
        payload={
            "case_id": case_id,
            "case_number": str(case.case_number),
            "assigned_to": case.assigned_to,
            "previous_assignee": previous_assignee,
            "actor_id": _actor(actor_id),
        },
        correlation_id=correlation_id,
    )
    return True


async def emit_case_status_changed(
    db: AsyncSession,
    case: Any,
    *,
    from_status: str,
    to_status: str,
    actor_id: str | None,
    audit_event: Any | None = None,
    correlation_id: str | None = None,
) -> bool:
    """Emit ``case.status_changed`` and, for a closed case that reopens, ``case.reopened``."""
    if not cases_enabled() or from_status == to_status:
        return False
    case_id = str(case.id)
    audit_key = _audit_id(audit_event) or f"{from_status}->{to_status}"
    await emit_event(
        db,
        event_type="case.status_changed",
        org_id=case.org_id,
        aggregate_type="case",
        aggregate_id=case_id,
        event_id=transition_event_id(
            domain="case",
            event_type="case.status_changed",
            aggregate_id=case_id,
            discriminator=audit_key,
        ),
        payload={
            "case_id": case_id,
            "case_number": str(case.case_number),
            "from_status": from_status,
            "to_status": to_status,
            "actor_id": _actor(actor_id),
        },
        correlation_id=correlation_id,
    )
    if from_status.upper() == "CLOSED" and to_status.upper() != "CLOSED":
        await emit_event(
            db,
            event_type="case.reopened",
            org_id=case.org_id,
            aggregate_type="case",
            aggregate_id=case_id,
            event_id=transition_event_id(
                domain="case",
                event_type="case.reopened",
                aggregate_id=case_id,
                discriminator=audit_key,
            ),
            payload={
                "case_id": case_id,
                "case_number": str(case.case_number),
                "from_status": from_status,
                "to_status": to_status,
                "actor_id": _actor(actor_id),
            },
            correlation_id=correlation_id,
        )
    return True


async def emit_case_decision(
    db: AsyncSession,
    case: Any,
    *,
    decision: str,
    from_status: str,
    to_status: str,
    actor_id: str | None,
    account_id: str | None = None,
    audit_event: Any | None = None,
    correlation_id: str | None = None,
) -> bool:
    """Emit ``case.decision_recorded`` for an analyst decision (true/false positive)."""
    if not cases_enabled():
        return False
    case_id = str(case.id)
    discriminator = _audit_id(audit_event) or f"decision:{decision}"
    await emit_event(
        db,
        event_type="case.decision_recorded",
        org_id=case.org_id,
        aggregate_type="case",
        aggregate_id=case_id,
        event_id=transition_event_id(
            domain="case",
            event_type="case.decision_recorded",
            aggregate_id=case_id,
            discriminator=discriminator,
        ),
        payload={
            "case_id": case_id,
            "case_number": str(case.case_number),
            "decision": decision,
            "from_status": from_status,
            "to_status": to_status,
            "account_id": account_id,
            "actor_id": _actor(actor_id),
        },
        correlation_id=correlation_id,
    )
    return True


# -------------------------------------------------------------- investigations


def _job_payload(record: Any) -> dict[str, Any]:
    return {
        "job_id": str(record.job_id),
        "case_id": str(record.case_id),
        "account_id": str(record.account_id),
        "execution_backend": str(record.execution_backend or "local"),
    }


async def emit_investigation_requested(
    db: AsyncSession,
    record: Any,
    *,
    actor_id: str | None,
    idempotency_key: str | None = None,
    correlation_id: str | None = None,
) -> bool:
    if not investigations_enabled():
        return False
    return await _emit_investigation(
        db,
        record,
        event_type="investigation.requested",
        discriminator="requested",
        payload={
            **_job_payload(record),
            "requested_by": _actor(actor_id),
            "idempotency_key": idempotency_key,
        },
        correlation_id=correlation_id,
    )


async def emit_investigation_started(
    db: AsyncSession,
    record: Any,
    *,
    attempt: int,
    worker_id: str | None,
    correlation_id: str | None = None,
) -> bool:
    if not investigations_enabled():
        return False
    return await _emit_investigation(
        db,
        record,
        event_type="investigation.started",
        discriminator=f"started:{attempt}",
        payload={
            **_job_payload(record),
            "attempt": int(attempt),
            "worker_id": worker_id or SYSTEM_ACTOR,
        },
        correlation_id=correlation_id,
    )


async def emit_investigation_completed(
    db: AsyncSession,
    record: Any,
    *,
    attempt: int,
    elapsed_ms: float | None,
    correlation_id: str | None = None,
) -> bool:
    if not investigations_enabled():
        return False
    return await _emit_investigation(
        db,
        record,
        event_type="investigation.completed",
        discriminator=f"completed:{attempt}",
        payload={
            **_job_payload(record),
            "attempt": int(attempt),
            "elapsed_ms": float(elapsed_ms or 0.0),
        },
        correlation_id=correlation_id,
    )


async def emit_investigation_failed(
    db: AsyncSession,
    record: Any,
    *,
    attempt: int,
    failure_type: str | None,
    dead_lettered: bool,
    correlation_id: str | None = None,
) -> bool:
    if not investigations_enabled():
        return False
    return await _emit_investigation(
        db,
        record,
        event_type="investigation.failed",
        discriminator=f"failed:{attempt}",
        payload={
            **_job_payload(record),
            "attempt": int(attempt),
            "failure_type": failure_type or "UNKNOWN",
            "dead_lettered": bool(dead_lettered),
        },
        correlation_id=correlation_id,
    )


async def emit_investigation_cancelled(
    db: AsyncSession,
    record: Any,
    *,
    reason: str | None,
    actor_id: str | None = None,
    correlation_id: str | None = None,
) -> bool:
    if not investigations_enabled():
        return False
    return await _emit_investigation(
        db,
        record,
        event_type="investigation.cancelled",
        discriminator="cancelled",
        payload={
            **_job_payload(record),
            "reason": reason,
            "actor_id": _actor(actor_id),
        },
        correlation_id=correlation_id,
    )


async def emit_investigation_interrupted(
    db: AsyncSession,
    record: Any,
    *,
    reason: str,
    recovery_action: str,
    attempt: int,
    correlation_id: str | None = None,
) -> bool:
    """Emit when a worker is lost: orphaned, requeued, dead-lettered or cancelled."""
    if not investigations_enabled():
        return False
    return await _emit_investigation(
        db,
        record,
        event_type="investigation.interrupted",
        discriminator=f"interrupted:{attempt}:{recovery_action}",
        payload={
            **_job_payload(record),
            "reason": reason,
            "recovery_action": recovery_action,
            "attempt": int(attempt),
        },
        correlation_id=correlation_id,
    )


async def emit_monitoring_state_changed(
    db: AsyncSession,
    state: Any,
    *,
    from_state: str | None,
    to_state: str,
    actor_id: str | None,
    policy_id: str | None = None,
    reason: str | None = None,
    audit_event: Any | None = None,
    correlation_id: str | None = None,
) -> str | None:
    """Emit ``monitoring.state_changed`` for one explicit state transition.

    Returns the deterministic event id when the monitoring producer is enabled
    (even if a retry dedupes the outbox insert), otherwise ``None``.
    """
    if not monitoring_enabled():
        return None
    entity_type = str(state.entity_type)
    entity_id = str(state.entity_id)
    event_id = transition_event_id(
        domain="monitoring",
        event_type="monitoring.state_changed",
        aggregate_id=f"{state.org_id}:{entity_type}:{entity_id}",
        discriminator=_audit_id(audit_event)
        or f"{from_state or 'NONE'}->{to_state}:{getattr(state, 'state_changed_at', '')}",
    )
    await emit_event(
        db,
        event_type="monitoring.state_changed",
        org_id=state.org_id,
        aggregate_type="mule_entity",
        aggregate_id=f"{entity_type}:{entity_id}",
        event_id=event_id,
        payload={
            "entity_type": entity_type,
            "entity_id": entity_id,
            "from_state": from_state or "UNASSESSED",
            "to_state": to_state,
            "policy_id": policy_id,
            "reason": reason,
            "actor_id": _actor(actor_id),
        },
        correlation_id=correlation_id,
        occurred_at=_occurred(getattr(state, "state_changed_at", None)),
    )
    return event_id


async def _emit_investigation(
    db: AsyncSession,
    record: Any,
    *,
    event_type: str,
    discriminator: str,
    payload: dict[str, Any],
    correlation_id: str | None = None,
) -> bool:
    await emit_event(
        db,
        event_type=event_type,
        org_id=record.org_id,
        aggregate_type="investigation_job",
        aggregate_id=str(record.job_id),
        event_id=transition_event_id(
            domain="investigation",
            event_type=event_type,
            aggregate_id=str(record.job_id),
            discriminator=discriminator,
        ),
        payload=payload,
        correlation_id=correlation_id or getattr(record, "correlation_id", None),
    )
    return True


__all__ = [
    "alerts_enabled",
    "cases_enabled",
    "emit_alert_raised",
    "emit_alert_risk_updated",
    "emit_alert_status_changed",
    "emit_case_assigned",
    "emit_case_decision",
    "emit_case_opened",
    "emit_case_status_changed",
    "emit_investigation_cancelled",
    "emit_investigation_completed",
    "emit_investigation_failed",
    "emit_investigation_interrupted",
    "emit_investigation_requested",
    "emit_investigation_started",
    "emit_monitoring_state_changed",
    "investigations_enabled",
    "monitoring_enabled",
    "transition_event_id",
]
