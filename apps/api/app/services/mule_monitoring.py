"""Phase 6 stateful mule monitoring and append-only investigation evidence.

The monitoring state is an **analyst-review indicator**. It never freezes an
account, closes a case, authorises a payment or moves money. State changes are
explicit: an analyst transition carries an actor, the deterministic policy path
carries a policy id, and both append an audit entry, a monitoring outbox event
(when enabled) and a ``STATE_TRANSITION`` evidence row. Policy assessment never
overrides ``UNDER_INVESTIGATION`` or ``REVIEWED`` (analyst-held states).
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.envelope import EventEnvelope
from app.events.lifecycle import emit_monitoring_state_changed
from app.models.audit import Case
from app.models.monitoring import MuleEntityState, MuleEvidence
from app.services.audit_log import append_event

logger = logging.getLogger(__name__)

MONITORING_STATES: tuple[str, ...] = (
    "UNASSESSED",
    "NORMAL",
    "MONITORED",
    "SUSPICIOUS",
    "HIGH_RISK",
    "UNDER_INVESTIGATION",
    "REVIEWED",
)
ANALYST_HOLD_STATES = frozenset({"UNDER_INVESTIGATION", "REVIEWED"})
POLICY_ID = "evidence_risk_thresholds_v1"

# Explicit, reversible transition graph. Every edge has a path back, and no
# edge freezes an account or performs an operational banking action.
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "UNASSESSED": frozenset({"NORMAL", "MONITORED", "SUSPICIOUS", "HIGH_RISK"}),
    "NORMAL": frozenset({"UNASSESSED", "MONITORED", "SUSPICIOUS"}),
    "MONITORED": frozenset({"UNASSESSED", "NORMAL", "SUSPICIOUS", "HIGH_RISK"}),
    "SUSPICIOUS": frozenset(
        {"NORMAL", "MONITORED", "HIGH_RISK", "UNDER_INVESTIGATION", "REVIEWED"}
    ),
    "HIGH_RISK": frozenset(
        {"MONITORED", "SUSPICIOUS", "UNDER_INVESTIGATION", "REVIEWED"}
    ),
    "UNDER_INVESTIGATION": frozenset({"SUSPICIOUS", "HIGH_RISK", "REVIEWED"}),
    "REVIEWED": frozenset(
        {"NORMAL", "MONITORED", "SUSPICIOUS", "HIGH_RISK", "UNDER_INVESTIGATION"}
    ),
}

_ALLOWED_ENTITY_TYPES = frozenset({"ACCOUNT", "DEVICE", "BENEFICIARY"})
_NON_SIGNAL_EVIDENCE = frozenset({"STATE_TRANSITION", "CASE_LINK"})
_EVIDENCE_TYPES = frozenset(
    {
        "TRANSACTION",
        "ML_SCORE",
        "ALERT",
        "RISK_SIGNAL",
        "ANALYST_NOTE",
        "STATE_TRANSITION",
        "CASE_LINK",
    }
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def normalize_entity_type(value: str | None) -> str:
    entity_type = str(value or "ACCOUNT").strip().upper()
    if entity_type not in _ALLOWED_ENTITY_TYPES:
        raise ValueError(f"Unsupported entity_type: {value}")
    return entity_type


def _org_uuid(org_id: Any) -> uuid.UUID:
    return org_id if isinstance(org_id, uuid.UUID) else uuid.UUID(str(org_id))


def _clean_entity_id(entity_id: Any) -> str:
    text = str(entity_id or "").strip()
    if not text or len(text) > 255:
        raise ValueError("entity_id must be 1..255 characters")
    return text


def _json_safe(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


async def get_entity_state(
    db: AsyncSession, org_id: Any, entity_type: str, entity_id: str
) -> MuleEntityState | None:
    return (
        await db.execute(
            select(MuleEntityState).where(
                MuleEntityState.org_id == _org_uuid(org_id),
                MuleEntityState.entity_type == normalize_entity_type(entity_type),
                MuleEntityState.entity_id == _clean_entity_id(entity_id),
            )
        )
    ).scalar_one_or_none()


async def get_or_create_entity_state(
    db: AsyncSession, org_id: Any, entity_type: str, entity_id: str
) -> MuleEntityState:
    org = _org_uuid(org_id)
    etype = normalize_entity_type(entity_type)
    eid = _clean_entity_id(entity_id)
    existing = (
        await db.execute(
            select(MuleEntityState).where(
                MuleEntityState.org_id == org,
                MuleEntityState.entity_type == etype,
                MuleEntityState.entity_id == eid,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    state = MuleEntityState(
        org_id=org,
        entity_type=etype,
        entity_id=eid,
        monitoring_state="UNASSESSED",
        evidence_count=0,
        composite_score=0.0,
        risk_level="LOW",
    )
    try:
        async with db.begin_nested():
            db.add(state)
            await db.flush()
    except IntegrityError:
        existing = (
            await db.execute(
                select(MuleEntityState).where(
                    MuleEntityState.org_id == org,
                    MuleEntityState.entity_type == etype,
                    MuleEntityState.entity_id == eid,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            raise
        return existing
    return state


# --------------------------------------------------------------------- leases


async def claim_entity_lease(
    db: AsyncSession,
    org_id: Any,
    entity_type: str,
    entity_id: str,
    *,
    owner: str,
    lease_seconds: int | None = None,
) -> bool:
    """Atomically claim one entity row's lease, ignoring unexpired leases."""
    if not str(owner or "").strip():
        raise ValueError("lease owner must not be empty")
    state = await get_or_create_entity_state(db, org_id, entity_type, entity_id)
    now = utcnow()
    seconds = max(
        1,
        int(
            lease_seconds
            if lease_seconds is not None
            else settings.MULE_MONITORING_LEASE_SECONDS
        ),
    )
    result = await db.execute(
        update(MuleEntityState)
        .where(
            MuleEntityState.id == state.id,
            or_(
                MuleEntityState.lease_owner.is_(None),
                MuleEntityState.lease_expires_at.is_(None),
                MuleEntityState.lease_expires_at <= now,
            ),
        )
        .values(lease_owner=str(owner), lease_expires_at=now + timedelta(seconds=seconds))
        # SQLite returns naive datetimes; skip the ORM's in-memory evaluator so
        # the lease predicate is decided by the database, not by Python objects.
        .execution_options(synchronize_session=False)
    )
    await db.flush()
    await db.refresh(state)
    return (result.rowcount or 0) > 0


async def release_entity_lease(
    db: AsyncSession,
    org_id: Any,
    entity_type: str,
    entity_id: str,
    *,
    owner: str,
) -> bool:
    result = await db.execute(
        update(MuleEntityState)
        .where(
            MuleEntityState.org_id == _org_uuid(org_id),
            MuleEntityState.entity_type == normalize_entity_type(entity_type),
            MuleEntityState.entity_id == _clean_entity_id(entity_id),
            MuleEntityState.lease_owner == str(owner),
        )
        .values(lease_owner=None, lease_expires_at=None)
        .execution_options(synchronize_session=False)
    )
    await db.flush()
    return (result.rowcount or 0) > 0


# ------------------------------------------------------------------- evidence


async def append_evidence(
    db: AsyncSession,
    *,
    org_id: Any,
    entity_type: str,
    entity_id: str,
    evidence_type: str,
    source: str,
    summary: str,
    payload: dict[str, Any] | None = None,
    occurred_at: datetime | None = None,
    event_id: str | None = None,
    case_id: uuid.UUID | str | None = None,
    created_by: str | None = None,
) -> dict[str, Any]:
    """Append one idempotent evidence row; never updates an existing row."""
    if not settings.MULE_MONITORING_ENABLED:
        return {"appended": False, "duplicate": False, "reason": "disabled"}
    org = _org_uuid(org_id)
    etype = normalize_entity_type(entity_type)
    eid = _clean_entity_id(entity_id)
    etype_evidence = str(evidence_type or "").strip().upper()
    if etype_evidence not in _EVIDENCE_TYPES:
        raise ValueError(f"Unsupported evidence_type: {evidence_type}")
    occurred = _as_utc(occurred_at) or utcnow()
    event_text = str(event_id) if event_id else None
    case_uuid: uuid.UUID | None = None
    if case_id:
        case_uuid = case_id if isinstance(case_id, uuid.UUID) else uuid.UUID(str(case_id))

    state = await get_or_create_entity_state(db, org, etype, eid)
    if event_text is not None:
        existing = (
            await db.execute(
                select(MuleEvidence).where(
                    MuleEvidence.org_id == org,
                    MuleEvidence.entity_type == etype,
                    MuleEvidence.entity_id == eid,
                    MuleEvidence.event_id == event_text,
                    MuleEvidence.evidence_type == etype_evidence,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {
                "appended": False,
                "duplicate": True,
                "evidence_id": str(existing.id),
                "entity_state_id": str(state.id),
            }

    row = MuleEvidence(
        org_id=org,
        entity_type=etype,
        entity_id=eid,
        case_id=case_uuid or state.case_id,
        event_id=event_text,
        evidence_type=etype_evidence,
        source=str(source or "system")[:64],
        summary=str(summary or "")[:1000],
        payload=_json_safe(payload or {}),
        occurred_at=occurred,
        created_by=str(created_by)[:128] if created_by else None,
    )
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        existing = (
            await db.execute(
                select(MuleEvidence).where(
                    MuleEvidence.org_id == org,
                    MuleEvidence.entity_type == etype,
                    MuleEvidence.entity_id == eid,
                    MuleEvidence.event_id == event_text,
                    MuleEvidence.evidence_type == etype_evidence,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            raise
        return {
            "appended": False,
            "duplicate": True,
            "evidence_id": str(existing.id),
            "entity_state_id": str(state.id),
        }

    state.evidence_count = int(state.evidence_count or 0) + 1
    state.last_event_id = event_text or state.last_event_id
    last_at = _as_utc(state.last_event_at)
    if last_at is None or occurred >= last_at:
        state.last_event_at = occurred
    await db.flush()
    return {
        "appended": True,
        "duplicate": False,
        "evidence_id": str(row.id),
        "entity_state_id": str(state.id),
    }


# ----------------------------------------------------------------- transitions


def _validate_transition(current: str, target: str) -> None:
    current_state = current if current in MONITORING_STATES else "UNASSESSED"
    if target not in MONITORING_STATES:
        raise ValueError(f"Unsupported monitoring state: {target}")
    if current_state == target:
        return
    if target not in ALLOWED_TRANSITIONS.get(current_state, frozenset()):
        raise ValueError(
            f"Transition {current_state} -> {target} is not permitted; "
            "use an explicit reversible path"
        )


async def transition_entity_state(
    db: AsyncSession,
    state: MuleEntityState,
    *,
    to_state: str,
    actor_id: str | None = None,
    actor_email: str | None = None,
    reason: str | None = None,
    policy_id: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Apply one explicit state transition with audit/event/evidence rows."""
    target = str(to_state or "").strip().upper()
    if not target:
        raise ValueError("to_state is required")
    if not actor_id and not policy_id:
        raise ValueError("A transition requires an explicit actor_id or policy_id")
    previous = str(state.monitoring_state or "UNASSESSED")
    _validate_transition(previous, target)
    if previous == target:
        return {
            "changed": False,
            "reason": "already_in_state",
            "from_state": previous,
            "to_state": target,
        }
    if policy_id and previous in ANALYST_HOLD_STATES:
        raise ValueError(
            f"Policy {policy_id} cannot override analyst-held state {previous}"
        )

    actor = str(actor_id) if actor_id else f"policy:{policy_id}"
    state.previous_state = previous
    state.monitoring_state = target
    state.state_changed_at = utcnow()
    state.policy_id = str(policy_id) if policy_id else None

    audit_event = await append_event(
        db,
        org_id=state.org_id,
        actor_id=actor,
        actor_email=actor_email,
        action="MULE_STATE_CHANGED",
        entity_type="MULE_ENTITY",
        entity_id=f"{state.entity_type}:{state.entity_id}",
        payload={
            "entity_type": state.entity_type,
            "entity_id": state.entity_id,
            "from_state": previous,
            "to_state": target,
            "case_id": str(state.case_id) if state.case_id else None,
            "reason": reason,
            "policy_id": policy_id,
        },
        correlation_id=correlation_id,
        description=(
            f"Monitoring state for {state.entity_type}:{state.entity_id} "
            f"changed from {previous} to {target}."
        ),
    )
    monitoring_event_id = await emit_monitoring_state_changed(
        db,
        state,
        from_state=previous,
        to_state=target,
        actor_id=actor,
        policy_id=policy_id,
        reason=reason,
        audit_event=audit_event,
        correlation_id=correlation_id,
    )
    evidence = await append_evidence(
        db,
        org_id=state.org_id,
        entity_type=state.entity_type,
        entity_id=state.entity_id,
        evidence_type="STATE_TRANSITION",
        source="policy" if policy_id else "analyst",
        summary=f"State changed from {previous} to {target}"
        + (f" by policy {policy_id}" if policy_id else ""),
        payload={
            "from_state": previous,
            "to_state": target,
            "reason": reason,
            "policy_id": policy_id,
            "audit_event_id": str(audit_event.id),
            "monitoring_event_id": monitoring_event_id,
        },
        occurred_at=state.state_changed_at,
        event_id=monitoring_event_id,
        created_by=actor,
    )
    await db.flush()
    return {
        "changed": True,
        "from_state": previous,
        "to_state": target,
        "audit_event_id": str(audit_event.id),
        "monitoring_event_id": monitoring_event_id,
        "evidence_id": evidence.get("evidence_id"),
        "policy_id": policy_id,
    }


def _evidence_risk(payload: dict[str, Any] | None) -> float | None:
    if not isinstance(payload, dict):
        return None
    for key in ("risk_score", "score", "max_risk_score"):
        value = payload.get(key)
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        return number * 100.0 if key == "score" and number <= 1.0 else number
    return None


async def assess_entity_state(
    db: AsyncSession,
    state: MuleEntityState,
    *,
    policy_id: str = POLICY_ID,
    actor_id: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Policy-driven assessment from persisted evidence; never overrides holds."""
    if not settings.MULE_MONITORING_POLICY_ENABLED:
        return {"changed": False, "reason": "policy_disabled"}
    if state.monitoring_state in ANALYST_HOLD_STATES:
        return {
            "changed": False,
            "reason": "analyst_held_state",
            "state": state.monitoring_state,
        }

    now = utcnow()
    window_days = max(1, int(settings.MULE_MONITORING_WINDOW_DAYS))
    since = now - timedelta(days=window_days)
    rows = (
        await db.execute(
            select(MuleEvidence)
            .where(
                MuleEvidence.org_id == state.org_id,
                MuleEvidence.entity_type == state.entity_type,
                MuleEvidence.entity_id == state.entity_id,
                MuleEvidence.occurred_at >= since,
            )
            .order_by(MuleEvidence.occurred_at.asc(), MuleEvidence.created_at.asc())
        )
    ).scalars().all()
    signal_rows = [row for row in rows if row.evidence_type not in _NON_SIGNAL_EVIDENCE]

    high_threshold = float(settings.MULE_MONITORING_RISK_HIGH)
    suspicious_threshold = float(settings.MULE_MONITORING_RISK_SUSPICIOUS)
    risk_scores = [
        score
        for score in (_evidence_risk(row.payload) for row in signal_rows)
        if score is not None
    ]
    max_risk = max(risk_scores) if risk_scores else 0.0

    high_alerts = 0
    suspicious_signals = 0
    for row in signal_rows:
        payload = row.payload if isinstance(row.payload, dict) else {}
        severity = str(payload.get("severity") or "").upper()
        risk = _evidence_risk(payload)
        if row.evidence_type == "ALERT" and (
            severity in {"HIGH", "CRITICAL"}
            or (risk is not None and risk >= high_threshold)
        ):
            high_alerts += 1
        if (
            row.evidence_type in {"ALERT", "ML_SCORE", "RISK_SIGNAL"}
            and (
                severity in {"HIGH", "CRITICAL"}
                or (risk is not None and risk >= suspicious_threshold)
            )
        ):
            suspicious_signals += 1

    if max_risk >= high_threshold or high_alerts >= 1:
        target = "HIGH_RISK"
    elif max_risk >= suspicious_threshold or suspicious_signals >= 2:
        target = "SUSPICIOUS"
    elif suspicious_signals >= 1 or max_risk > 0:
        target = "MONITORED"
    elif signal_rows:
        target = "NORMAL"
    else:
        target = "UNASSESSED"

    if max_risk >= high_threshold:
        risk_level = "HIGH"
    elif max_risk >= suspicious_threshold:
        risk_level = "ELEVATED"
    elif max_risk > 0:
        risk_level = "MODERATE"
    else:
        risk_level = "LOW"
    state.composite_score = round(max_risk, 4)
    state.risk_level = risk_level

    if target == state.monitoring_state:
        await db.flush()
        return {
            "changed": False,
            "state": target,
            "reason": "no_state_change",
            "max_risk_score": max_risk,
            "signal_count": len(signal_rows),
        }
    result = await transition_entity_state(
        db,
        state,
        to_state=target,
        actor_id=actor_id,
        reason=(
            f"policy {policy_id}: max_risk={max_risk:.2f}, "
            f"high_alerts={high_alerts}, signals={len(signal_rows)}"
        ),
        policy_id=policy_id,
        correlation_id=correlation_id,
    )
    result.update(
        {
            "max_risk_score": max_risk,
            "signal_count": len(signal_rows),
            "high_alerts": high_alerts,
            "suspicious_signals": suspicious_signals,
        }
    )
    return result


# ------------------------------------------------------------ event ingestion


def _envelope_evidence_targets(envelope: EventEnvelope) -> list[dict[str, Any]]:
    payload = envelope.payload or {}
    if envelope.event_type == "transaction.ingested":
        targets: list[dict[str, Any]] = []
        tx_id = str(payload.get("transaction_id") or "")
        for role, key in (("sender", "sender_account_id"), ("receiver", "receiver_account_id")):
            account = str(payload.get(key) or "").strip()
            if not account:
                continue
            subset = {
                "transaction_id": tx_id,
                "role": role,
                "source": payload.get("source"),
                "channel": payload.get("channel"),
                "currency": payload.get("currency"),
            }
            if payload.get("device_id"):
                subset["device_id"] = str(payload["device_id"])
            targets.append(
                {
                    "entity_type": "ACCOUNT",
                    "entity_id": account,
                    "evidence_type": "TRANSACTION",
                    "source": str(payload.get("source") or "stream"),
                    "summary": f"Transaction {tx_id} observed as {role}",
                    "payload": subset,
                }
            )
        return targets
    if envelope.event_type in {"scoring.event.persisted", "transaction.scored"}:
        account = str(
            payload.get("account_id")
            or payload.get("sender_account_id")
            or ""
        ).strip()
        if not account:
            return []
        subset = {
            "transaction_id": payload.get("transaction_id"),
            "scored_event_id": payload.get("scored_event_id"),
            "dataset": payload.get("dataset"),
            "score": payload.get("score"),
            "risk_band": payload.get("risk_band"),
            "model_name": payload.get("model_name"),
        }
        return [
            {
                "entity_type": "ACCOUNT",
                "entity_id": account,
                "evidence_type": "ML_SCORE",
                "source": "ml_scoring",
                "summary": f"Risk score {payload.get('score')} ({payload.get('risk_band')})",
                "payload": subset,
            }
        ]
    if envelope.event_type == "alert.raised":
        account = str(payload.get("account_id") or "").strip()
        if not account:
            return []
        return [
            {
                "entity_type": "ACCOUNT",
                "entity_id": account,
                "evidence_type": "ALERT",
                "source": str(payload.get("source") or "alerting"),
                "summary": (
                    f"Alert {payload.get('alert_id')} raised "
                    f"({payload.get('severity')})"
                ),
                "payload": {
                    "alert_id": payload.get("alert_id"),
                    "severity": payload.get("severity"),
                    "risk_score": payload.get("risk_score"),
                    "source": payload.get("source"),
                },
            }
        ]
    return []


async def record_monitoring_from_envelope(
    db: AsyncSession,
    envelope: EventEnvelope,
    *,
    owner: str = "outbox-consumer",
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Project supported outbox events into evidence + optional policy state.

    Each entity row is claimed with a short lease so concurrent consumers do not
    double-process the same entity. A lease miss skips without error; an expired
    lease is reclaimable, which is what makes restart recovery deterministic.
    """
    if not settings.MULE_MONITORING_ENABLED:
        return {"processed": False, "reason": "disabled"}
    targets = _envelope_evidence_targets(envelope)
    if not targets:
        return {"processed": False, "reason": "unsupported_event_type"}

    appended = 0
    duplicates = 0
    skipped_leases = 0
    assessed: list[dict[str, Any]] = []
    for target in targets:
        etype, eid = target["entity_type"], target["entity_id"]
        state = await get_or_create_entity_state(db, envelope.org_id, etype, eid)
        claimed = await claim_entity_lease(
            db, envelope.org_id, etype, eid, owner=f"{owner}:{envelope.event_id}"
        )
        if not claimed:
            skipped_leases += 1
            continue
        try:
            result = await append_evidence(
                db,
                org_id=envelope.org_id,
                entity_type=etype,
                entity_id=eid,
                evidence_type=target["evidence_type"],
                source=target["source"],
                summary=target["summary"],
                payload=target["payload"],
                occurred_at=envelope.occurred_at,
                event_id=str(envelope.event_id),
                created_by=envelope.producer,
            )
            if result.get("appended"):
                appended += 1
            elif result.get("duplicate"):
                duplicates += 1
            if settings.MULE_MONITORING_POLICY_ENABLED:
                assessment = await assess_entity_state(
                    db,
                    state,
                    policy_id=POLICY_ID,
                    correlation_id=correlation_id or envelope.correlation_id,
                )
                assessed.append(
                    {
                        "entity_type": etype,
                        "entity_id": eid,
                        "changed": bool(assessment.get("changed")),
                        "state": assessment.get("to_state") or assessment.get("state"),
                        "reason": assessment.get("reason"),
                    }
                )
        finally:
            # Release our own lease; expired leases from a crashed worker remain
            # reclaimable after lease expiry instead of blocking forever.
            await release_entity_lease(
                db, envelope.org_id, etype, eid, owner=f"{owner}:{envelope.event_id}"
            )
    return {
        "processed": True,
        "appended": appended,
        "duplicates": duplicates,
        "skipped_leases": skipped_leases,
        "assessed": assessed,
    }


# ---------------------------------------------------------------- case linkage


async def link_case_to_entity(
    db: AsyncSession,
    state: MuleEntityState,
    *,
    case_id: uuid.UUID | str,
    actor_id: str | None,
    actor_email: str | None = None,
    reason: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Persist a tenant-validated link to an existing case (no auto-close)."""
    try:
        case_uuid = case_id if isinstance(case_id, uuid.UUID) else uuid.UUID(str(case_id))
    except (TypeError, ValueError) as exc:
        raise ValueError("case_id must be a UUID") from exc
    case = (
        await db.execute(
            select(Case).where(Case.id == case_uuid, Case.org_id == state.org_id)
        )
    ).scalar_one_or_none()
    if case is None:
        raise LookupError("Case not found in this tenant")
    previous = state.case_id
    if previous == case_uuid:
        return {"changed": False, "case_id": str(case_uuid), "reason": "already_linked"}
    if not actor_id:
        raise ValueError("Linking a case requires an explicit actor_id")
    state.case_id = case_uuid
    audit_event = await append_event(
        db,
        org_id=state.org_id,
        actor_id=str(actor_id),
        actor_email=actor_email,
        action="MULE_CASE_LINKED",
        entity_type="MULE_ENTITY",
        entity_id=f"{state.entity_type}:{state.entity_id}",
        payload={
            "entity_type": state.entity_type,
            "entity_id": state.entity_id,
            "case_id": str(case_uuid),
            "previous_case_id": str(previous) if previous else None,
            "reason": reason,
        },
        correlation_id=correlation_id,
        description=(
            f"Linked monitoring entity {state.entity_type}:{state.entity_id} "
            f"to case {case_uuid}."
        ),
    )
    evidence = await append_evidence(
        db,
        org_id=state.org_id,
        entity_type=state.entity_type,
        entity_id=state.entity_id,
        evidence_type="CASE_LINK",
        source="analyst",
        summary=f"Linked to case {case.number if hasattr(case, 'number') else getattr(case, 'case_number', case_uuid)}",
        payload={
            "case_id": str(case_uuid),
            "previous_case_id": str(previous) if previous else None,
            "audit_event_id": str(audit_event.id),
            "reason": reason,
        },
        event_id=str(audit_event.id),
        case_id=case_uuid,
        created_by=str(actor_id),
    )
    await db.flush()
    return {
        "changed": True,
        "case_id": str(case_uuid),
        "previous_case_id": str(previous) if previous else None,
        "audit_event_id": str(audit_event.id),
        "evidence_id": evidence.get("evidence_id"),
    }


# -------------------------------------------------------------------- queries


def state_to_dict(state: MuleEntityState) -> dict[str, Any]:
    return {
        "id": str(state.id),
        "org_id": str(state.org_id),
        "entity_type": state.entity_type,
        "entity_id": state.entity_id,
        "monitoring_state": state.monitoring_state,
        "previous_state": state.previous_state,
        "case_id": str(state.case_id) if state.case_id else None,
        "composite_score": float(state.composite_score or 0.0),
        "risk_level": state.risk_level,
        "evidence_count": int(state.evidence_count or 0),
        "last_event_id": state.last_event_id,
        "last_event_at": _as_utc(state.last_event_at).isoformat()
        if state.last_event_at
        else None,
        "state_changed_at": _as_utc(state.state_changed_at).isoformat()
        if state.state_changed_at
        else None,
        "policy_id": state.policy_id,
        "lease_active": bool(
            state.lease_owner
            and state.lease_expires_at
            and _as_utc(state.lease_expires_at) > utcnow()
        ),
        "lease_owner": state.lease_owner if state.lease_owner else None,
        "lease_expires_at": _as_utc(state.lease_expires_at).isoformat()
        if state.lease_expires_at
        else None,
        "created_at": _as_utc(state.created_at).isoformat() if state.created_at else None,
        "updated_at": _as_utc(state.updated_at).isoformat() if state.updated_at else None,
    }


def evidence_to_dict(row: MuleEvidence) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "org_id": str(row.org_id),
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "case_id": str(row.case_id) if row.case_id else None,
        "event_id": row.event_id,
        "evidence_type": row.evidence_type,
        "source": row.source,
        "summary": row.summary,
        "payload": row.payload or {},
        "occurred_at": _as_utc(row.occurred_at).isoformat()
        if row.occurred_at
        else None,
        "created_by": row.created_by,
        "created_at": _as_utc(row.created_at).isoformat() if row.created_at else None,
    }


async def list_entity_states(
    db: AsyncSession,
    org_id: Any,
    *,
    state: str | None = None,
    entity_type: str | None = None,
    limit: int = 100,
) -> list[MuleEntityState]:
    stmt = select(MuleEntityState).where(MuleEntityState.org_id == _org_uuid(org_id))
    if state:
        stmt = stmt.where(MuleEntityState.monitoring_state == state.strip().upper())
    if entity_type:
        stmt = stmt.where(
            MuleEntityState.entity_type == normalize_entity_type(entity_type)
        )
    stmt = stmt.order_by(
        MuleEntityState.updated_at.desc(), MuleEntityState.id.asc()
    ).limit(max(1, min(int(limit), 500)))
    return list((await db.execute(stmt)).scalars().all())


async def list_entity_evidence(
    db: AsyncSession,
    org_id: Any,
    entity_type: str,
    entity_id: str,
    *,
    limit: int = 200,
) -> list[MuleEvidence]:
    stmt = (
        select(MuleEvidence)
        .where(
            MuleEvidence.org_id == _org_uuid(org_id),
            MuleEvidence.entity_type == normalize_entity_type(entity_type),
            MuleEvidence.entity_id == _clean_entity_id(entity_id),
        )
        .order_by(MuleEvidence.occurred_at.asc(), MuleEvidence.created_at.asc(), MuleEvidence.id.asc())
        .limit(max(1, min(int(limit), 1000)))
    )
    return list((await db.execute(stmt)).scalars().all())


async def list_recent_evidence(
    db: AsyncSession,
    org_id: Any,
    *,
    limit: int = 100,
) -> list[MuleEvidence]:
    stmt = (
        select(MuleEvidence)
        .where(MuleEvidence.org_id == _org_uuid(org_id))
        .order_by(MuleEvidence.created_at.desc(), MuleEvidence.id.desc())
        .limit(max(1, min(int(limit), 500)))
    )
    return list((await db.execute(stmt)).scalars().all())


async def monitoring_status(db: AsyncSession, org_id: Any | None = None) -> dict[str, Any]:
    stmt = select(
        MuleEntityState.monitoring_state, func.count(MuleEntityState.id)
    ).group_by(MuleEntityState.monitoring_state)
    if org_id is not None:
        stmt = stmt.where(MuleEntityState.org_id == _org_uuid(org_id))
    rows = (await db.execute(stmt)).all()
    counts = {str(state): int(count) for state, count in rows}
    active_leases = (
        await db.execute(
            select(func.count(MuleEntityState.id)).where(
                MuleEntityState.lease_expires_at > utcnow()
            )
        )
    ).scalar_one()
    return {
        "status": "OPERATIONAL" if settings.MULE_MONITORING_ENABLED else "DISABLED",
        "enabled": bool(settings.MULE_MONITORING_ENABLED),
        "policy_enabled": bool(settings.MULE_MONITORING_POLICY_ENABLED),
        "counts": counts,
        "active_leases": int(active_leases or 0),
        "states": list(MONITORING_STATES),
    }
