"""AEGIS - Cryptographically verifiable tamper-evident audit trail service.

Guarantees & honest security boundaries:
1. Canonical JSON serialization (with explicit ``schema_version``: v1 legacy
   compatibility + v2 signed/correlation-aware schema).
2. Automatic recursive redaction of credentials, tokens, secrets, and sensitive
   fields before hashing and persistence.
3. Concurrency-safe sequence allocation: PostgreSQL transaction-scoped advisory
   locks (``pg_advisory_xact_lock``) prevent concurrent race failures; SQLite
   combines per-chain async locks with savepoint retries.
4. Optional Ed25519 cryptographic signing and multi-key rotation verification
   (keys loaded strictly outside the database / repo).
5. Periodic signed checkpoints anchored externally via pluggable anchor adapters.
"""
from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.outbox import emit_event
from app.models.audit_log import AuditCheckpoint, AuditEvent
from app.services.audit_anchor import LocalFileAnchorBackend, get_anchor_backend
from app.services.audit_crypto import (
    export_public_keyring_pem,
    load_public_keyring,
    sign_checkpoint_hash,
    sign_entry_hash,
    signing_status,
    verify_checkpoint_signature,
    verify_entry_signature,
)
from ml.features.privacy import mask_device_for_log, mask_ip_for_log, mask_location_for_log

GENESIS_HASH = "0" * 64
SYSTEM_CHAIN = "SYSTEM"
CURRENT_SCHEMA_VERSION = 2

_SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "secret",
    "private_key",
    "access_token",
    "refresh_token",
    "api_key",
    "authorization",
    "bearer",
    "credential",
    "cvv",
    "card_number",
    "ssn",
    "aadhaar",
    "pan_number",
)

_SQLITE_CHAIN_LOCKS: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


def chain_id_for(org_id: UUID | str | None) -> str:
    return str(org_id) if org_id else SYSTEM_CHAIN


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _utc_iso(dt: datetime) -> str:
    return (
        dt.replace(tzinfo=timezone.utc)
        if dt.tzinfo is None
        else dt.astimezone(timezone.utc)
    ).isoformat()


def redact_sensitive_payload(payload: Any) -> Any:
    """Recursively mask sensitive credential/PII fields before hashing & storage."""
    if payload is None:
        return None
    if isinstance(payload, dict):
        cleaned: dict[str, Any] = {}
        for k, v in payload.items():
            key_lower = str(k).lower()
            if any(tok in key_lower for tok in _SENSITIVE_KEY_TOKENS) or key_lower == "token":
                cleaned[k] = "[REDACTED]"
            elif key_lower == "ip_address":
                cleaned[k] = mask_ip_for_log(str(v) if v is not None else "")
            elif key_lower == "device_id":
                cleaned[k] = mask_device_for_log(str(v) if v is not None else "")
            elif key_lower == "location":
                cleaned[k] = mask_location_for_log(str(v) if v is not None else "")
            else:
                cleaned[k] = redact_sensitive_payload(v)
        return cleaned
    if isinstance(payload, list):
        return [redact_sensitive_payload(item) for item in payload]
    return payload


def compute_entry_hash(
    *,
    prev_hash: str,
    chain_id: str,
    seq: int,
    actor_id: str | None,
    actor_email: str | None,
    action: str,
    entity_type: str,
    entity_id: str | None,
    outcome: str,
    payload: dict[str, Any] | None,
    created_at: datetime,
    schema_version: int = CURRENT_SCHEMA_VERSION,
    correlation_id: str | None = None,
) -> str:
    """Compute canonical SHA-256 entry hash supporting v1 legacy and v2 versioned events."""
    base_doc: dict[str, Any] = {
        "prev_hash": prev_hash,
        "chain_id": chain_id,
        "seq": seq,
        "actor_id": actor_id,
        "actor_email": actor_email,
        "action": action,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "outcome": outcome,
        "payload": payload or {},
        "created_at": _utc_iso(created_at),
    }
    if schema_version >= 2:
        base_doc["schema_version"] = schema_version
        base_doc["correlation_id"] = correlation_id
    return hashlib.sha256(_canonical(base_doc).encode("utf-8")).hexdigest()


def compute_checkpoint_hash(
    *,
    chain_id: str,
    from_seq: int,
    to_seq: int,
    entry_count: int,
    head_hash: str,
) -> str:
    return hashlib.sha256(
        _canonical(
            {
                "version": 1,
                "chain_id": chain_id,
                "from_seq": from_seq,
                "to_seq": to_seq,
                "entry_count": entry_count,
                "head_hash": head_hash,
            }
        ).encode("utf-8")
    ).hexdigest()


async def _acquire_pg_chain_lock(db: AsyncSession, chain_id: str) -> bool:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:chain_id))"),
            {"chain_id": chain_id},
        )
        return True
    return False


async def _append_once(
    db: AsyncSession,
    *,
    chain_id: str,
    org_uuid: UUID | None,
    actor_id: str | None,
    actor_email: str | None,
    action: str,
    entity_type: str,
    entity_id: str | None,
    outcome: str,
    sanitized_payload: dict[str, Any],
    description: str | None,
    correlation_id: str | None,
) -> AuditEvent:
    last = (
        await db.execute(
            select(AuditEvent)
            .where(AuditEvent.chain_id == chain_id)
            .order_by(AuditEvent.seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    seq = (last.seq + 1) if last else 1
    prev_hash = last.entry_hash if last else GENESIS_HASH
    created_at = datetime.now(timezone.utc)
    entry_hash = compute_entry_hash(
        prev_hash=prev_hash,
        chain_id=chain_id,
        seq=seq,
        actor_id=actor_id,
        actor_email=actor_email,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        outcome=outcome,
        payload=sanitized_payload,
        created_at=created_at,
        schema_version=CURRENT_SCHEMA_VERSION,
        correlation_id=correlation_id,
    )
    key_id, signature = sign_entry_hash(
        schema_version=CURRENT_SCHEMA_VERSION,
        chain_id=chain_id,
        seq=seq,
        entry_hash=entry_hash,
    )

    event = AuditEvent(
        org_id=org_uuid,
        chain_id=chain_id,
        seq=seq,
        schema_version=CURRENT_SCHEMA_VERSION,
        actor_id=actor_id,
        actor_email=actor_email,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        outcome=outcome,
        payload=sanitized_payload,
        prev_hash=prev_hash,
        entry_hash=entry_hash,
        key_id=key_id,
        signature=signature,
        correlation_id=correlation_id,
        created_at=created_at,
        description=description,
    )
    async with db.begin_nested():
        db.add(event)
        await db.flush()

    # Dual-write: the audit row and its event share one transaction, so a
    # rollback never leaves an event describing an audit entry that vanished.
    if org_uuid is not None:
        await emit_event(
            db,
            event_type="audit.event.appended",
            org_id=org_uuid,
            aggregate_type="audit_event",
            aggregate_id=str(event.id),
            payload={
                "audit_event_id": str(event.id),
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "outcome": outcome,
                "chain_seq": seq,
            },
            correlation_id=correlation_id,
            occurred_at=created_at,
        )
    return event


async def append_event(
    db: AsyncSession,
    *,
    action: str,
    entity_type: str,
    org_id: UUID | str | None = None,
    actor_id: str | None = None,
    actor_email: str | None = None,
    entity_id: str | None = None,
    outcome: str = "SUCCESS",
    payload: dict[str, Any] | None = None,
    description: str | None = None,
    correlation_id: str | None = None,
    max_retries: int = 16,
) -> AuditEvent:
    """Append one tamper-evident event to the tenant's hash chain."""
    chain_id = chain_id_for(org_id)
    org_uuid = UUID(str(org_id)) if org_id else None
    sanitized_payload = redact_sensitive_payload(payload or {})

    is_pg = await _acquire_pg_chain_lock(db, chain_id)
    if is_pg:
        return await _append_once(
            db,
            chain_id=chain_id,
            org_uuid=org_uuid,
            actor_id=actor_id,
            actor_email=actor_email,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            outcome=outcome,
            sanitized_payload=sanitized_payload,
            description=description,
            correlation_id=correlation_id,
        )

    lock = _SQLITE_CHAIN_LOCKS[chain_id]
    for attempt in range(1, max_retries + 1):
        try:
            async with lock:
                return await _append_once(
                    db,
                    chain_id=chain_id,
                    org_uuid=org_uuid,
                    actor_id=actor_id,
                    actor_email=actor_email,
                    action=action,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    outcome=outcome,
                    sanitized_payload=sanitized_payload,
                    description=description,
                    correlation_id=correlation_id,
                )
        except (IntegrityError, OperationalError):
            if attempt >= max_retries:
                raise
            await asyncio.sleep(0.01 * attempt)

    raise RuntimeError("unreachable: audit append retry loop exhausted")


async def verify_chain(
    db: AsyncSession,
    org_id: UUID | str | None = None,
    *,
    verify_signatures: bool = True,
    verify_checkpoints: bool = True,
    require_signatures: bool = False,
) -> dict[str, Any]:
    """Recompute every entry hash, sequence continuity, Ed25519 signature, and checkpoints."""
    chain_id = chain_id_for(org_id)
    events = list(
        (
            await db.execute(
                select(AuditEvent)
                .where(AuditEvent.chain_id == chain_id)
                .order_by(AuditEvent.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    checkpoints = list(
        (
            await db.execute(
                select(AuditCheckpoint)
                .where(AuditCheckpoint.chain_id == chain_id)
                .order_by(AuditCheckpoint.to_seq.asc())
            )
        )
        .scalars()
        .all()
    )

    anchor_backend = get_anchor_backend() if verify_checkpoints else None
    external_anchors = (
        anchor_backend.list_anchors(chain_id)
        if anchor_backend is not None and hasattr(anchor_backend, "list_anchors")
        else []
    )

    if not events:
        if checkpoints or external_anchors:
            first_seq = checkpoints[0].to_seq if checkpoints else int(external_anchors[0]["to_seq"])
            return {
                "chain_id": chain_id,
                "status": "BROKEN",
                "events": 0,
                "first_seq": None,
                "last_seq": None,
                "head_hash": None,
                "first_broken_seq": first_seq,
                "reason": "Audit events table is empty while external checkpoint history exists (chain truncation).",
                "signing": signing_status(),
            }
        return {
            "chain_id": chain_id,
            "status": "EMPTY",
            "events": 0,
            "first_seq": None,
            "last_seq": None,
            "head_hash": None,
            "first_broken_seq": None,
            "reason": "No audit events have been recorded for this chain yet.",
            "signing": signing_status(),
            "checkpoints_verified": 0,
        }

    keyring = load_public_keyring()
    previous_hash = GENESIS_HASH
    expected_seq = 1
    signed_count = 0
    by_seq: dict[int, AuditEvent] = {}

    for event in events:
        if event.seq != expected_seq:
            return _broken(
                chain_id,
                events,
                event.seq,
                f"Sequence gap: expected {expected_seq}, found {event.seq}.",
            )
        if event.prev_hash != previous_hash:
            return _broken(
                chain_id,
                events,
                event.seq,
                "Previous-hash link does not match the preceding entry.",
            )
        schema_ver = int(getattr(event, "schema_version", 1) or 1)
        recomputed = compute_entry_hash(
            prev_hash=event.prev_hash,
            chain_id=event.chain_id,
            seq=event.seq,
            actor_id=event.actor_id,
            actor_email=event.actor_email,
            action=event.action,
            entity_type=event.entity_type,
            entity_id=event.entity_id,
            outcome=event.outcome,
            payload=event.payload,
            created_at=event.created_at,
            schema_version=schema_ver,
            correlation_id=getattr(event, "correlation_id", None),
        )
        if recomputed != event.entry_hash:
            return _broken(
                chain_id,
                events,
                event.seq,
                "Entry hash does not match the stored content.",
            )

        sig = getattr(event, "signature", None)
        kid = getattr(event, "key_id", None)
        if sig or kid:
            signed_count += 1
        elif require_signatures:
            return _broken(
                chain_id,
                events,
                event.seq,
                f"Unsigned audit entry at seq {event.seq} while signatures are required.",
            )
        if verify_signatures and (sig or kid):
            ok_sig, reason_sig = verify_entry_signature(
                schema_version=schema_ver,
                chain_id=event.chain_id,
                seq=event.seq,
                entry_hash=event.entry_hash,
                key_id=kid,
                signature=sig,
                keyring=keyring,
                signed_at=event.created_at,
            )
            if not ok_sig:
                return _broken(chain_id, events, event.seq, reason_sig)

        by_seq[event.seq] = event
        previous_hash = event.entry_hash
        expected_seq += 1

    # Verify stored checkpoints against live events AND external anchor files.
    checkpoints_verified = 0
    if verify_checkpoints and checkpoints:
        anchor_backend = get_anchor_backend()
        for cp in checkpoints:
            anchor_event = by_seq.get(cp.to_seq)
            if anchor_event is None:
                return _broken(
                    chain_id,
                    events,
                    cp.to_seq,
                    f"Checkpoint tail seq {cp.to_seq} missing from database (chain truncated).",
                )
            if anchor_event.entry_hash != cp.head_hash:
                return _broken(
                    chain_id,
                    events,
                    cp.to_seq,
                    f"Checkpoint head hash mismatch at seq {cp.to_seq}.",
                )
            recomputed_cp = compute_checkpoint_hash(
                chain_id=cp.chain_id,
                from_seq=cp.from_seq,
                to_seq=cp.to_seq,
                entry_count=cp.entry_count,
                head_hash=cp.head_hash,
            )
            if recomputed_cp != cp.checkpoint_hash:
                return _broken(
                    chain_id,
                    events,
                    cp.to_seq,
                    f"Checkpoint hash tampered at seq {cp.to_seq}.",
                )
            ok_cp_sig, reason_cp_sig = verify_checkpoint_signature(
                chain_id=cp.chain_id,
                from_seq=cp.from_seq,
                to_seq=cp.to_seq,
                head_hash=cp.head_hash,
                checkpoint_hash=cp.checkpoint_hash,
                key_id=cp.key_id,
                signature=cp.signature,
                keyring=keyring,
                signed_at=getattr(cp, "anchored_at", None),
            )
            if not ok_cp_sig:
                return _broken(chain_id, events, cp.to_seq, reason_cp_sig)
            if cp.anchor_reference and anchor_backend is not None and cp.anchor_backend == anchor_backend.name:
                ok_anc, reason_anc = anchor_backend.verify_anchor(
                    checkpoint_to_dict(cp), cp.anchor_reference
                )
                if not ok_anc:
                    return _broken(chain_id, events, cp.to_seq, reason_anc)
            checkpoints_verified += 1

    # Independently verify every external anchor proof even if matching DB checkpoint rows were deleted.
    if verify_checkpoints and external_anchors:
        db_cp_seqs = {int(c.to_seq): c for c in checkpoints}
        for ext_cp in external_anchors:
            ext_seq = int(ext_cp["to_seq"])
            anchor_event = by_seq.get(ext_seq)
            if anchor_event is None:
                return _broken(
                    chain_id,
                    events,
                    ext_seq,
                    f"External anchor seq {ext_seq} missing from database (chain truncated).",
                )
            if anchor_event.entry_hash != ext_cp.get("head_hash"):
                return _broken(
                    chain_id,
                    events,
                    ext_seq,
                    f"External anchor head hash mismatch at seq {ext_seq}.",
                )
            if ext_seq not in db_cp_seqs:
                return _broken(
                    chain_id,
                    events,
                    ext_seq,
                    f"Database checkpoint row for external anchor seq {ext_seq} was silently removed.",
                )

    return {
        "chain_id": chain_id,
        "status": "VERIFIED",
        "events": len(events),
        "signed_events": signed_count,
        "first_seq": events[0].seq,
        "last_seq": events[-1].seq,
        "head_hash": events[-1].entry_hash,
        "first_broken_seq": None,
        "checkpoints_verified": checkpoints_verified,
        "signing": signing_status(),
        "reason": "Every entry hash, sequence link, signature, and checkpoint verifies cleanly.",
    }


def _broken(chain_id: str, events, seq: int, reason: str) -> dict[str, Any]:
    return {
        "chain_id": chain_id,
        "status": "BROKEN",
        "events": len(events),
        "first_seq": events[0].seq if events else None,
        "last_seq": events[-1].seq if events else None,
        "head_hash": events[-1].entry_hash if events else None,
        "first_broken_seq": seq,
        "signing": signing_status(),
        "reason": reason,
    }


async def create_and_anchor_checkpoint(
    db: AsyncSession,
    org_id: UUID | str | None = None,
    *,
    anchor_backend_override=None,
) -> AuditCheckpoint:
    """Create a signed periodic chain checkpoint over the verified chain tail and anchor externally."""
    verification = await verify_chain(db, org_id)
    if verification["status"] == "EMPTY":
        raise ValueError("Cannot create an audit checkpoint for an empty chain.")
    if verification["status"] != "VERIFIED":
        raise ValueError(f"Refusing to checkpoint a broken audit chain: {verification['reason']}")

    chain_id = verification["chain_id"]
    org_uuid = UUID(str(org_id)) if org_id else None
    to_seq = int(verification["last_seq"])
    head_hash = str(verification["head_hash"])

    existing = (
        await db.execute(
            select(AuditCheckpoint).where(
                AuditCheckpoint.chain_id == chain_id,
                AuditCheckpoint.to_seq == to_seq,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    prev_cp = (
        await db.execute(
            select(AuditCheckpoint)
            .where(AuditCheckpoint.chain_id == chain_id)
            .order_by(AuditCheckpoint.to_seq.desc())
            .limit(1)
        )
    ).scalar_one_or_none()

    from_seq = (prev_cp.to_seq + 1) if prev_cp else 1
    entry_count = to_seq - from_seq + 1
    cp_hash = compute_checkpoint_hash(
        chain_id=chain_id,
        from_seq=from_seq,
        to_seq=to_seq,
        entry_count=entry_count,
        head_hash=head_hash,
    )
    key_id, signature = sign_checkpoint_hash(
        chain_id=chain_id,
        from_seq=from_seq,
        to_seq=to_seq,
        head_hash=head_hash,
        checkpoint_hash=cp_hash,
    )

    backend = anchor_backend_override or get_anchor_backend() or LocalFileAnchorBackend()
    now = datetime.now(timezone.utc)
    payload_for_anchor = {
        "chain_id": chain_id,
        "from_seq": from_seq,
        "to_seq": to_seq,
        "entry_count": entry_count,
        "head_hash": head_hash,
        "checkpoint_hash": cp_hash,
        "key_id": key_id,
        "signature": signature,
        "anchored_at": now.isoformat(),
    }
    anchor_ref = backend.anchor_checkpoint(payload_for_anchor)

    record = AuditCheckpoint(
        org_id=org_uuid,
        chain_id=chain_id,
        from_seq=from_seq,
        to_seq=to_seq,
        entry_count=entry_count,
        head_hash=head_hash,
        checkpoint_hash=cp_hash,
        key_id=key_id,
        signature=signature,
        anchor_backend=backend.name,
        anchor_reference=anchor_ref,
        anchored_at=now,
    )
    db.add(record)
    await db.flush()
    return record


async def list_checkpoints(
    db: AsyncSession,
    org_id: UUID | str | None,
    *,
    limit: int = 50,
) -> list[AuditCheckpoint]:
    chain_id = chain_id_for(org_id)
    return list(
        (
            await db.execute(
                select(AuditCheckpoint)
                .where(AuditCheckpoint.chain_id == chain_id)
                .order_by(AuditCheckpoint.to_seq.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )


async def export_verification_manifest(
    db: AsyncSession,
    org_id: UUID | str | None,
) -> dict[str, Any]:
    """Export an offline-verifiable audit manifest including events, checkpoints, and public keys."""
    chain_id = chain_id_for(org_id)
    events = list(
        (
            await db.execute(
                select(AuditEvent)
                .where(AuditEvent.chain_id == chain_id)
                .order_by(AuditEvent.seq.asc())
            )
        )
        .scalars()
        .all()
    )
    checkpoints = await list_checkpoints(db, org_id, limit=500)
    verification = await verify_chain(db, org_id)
    return {
        "manifest_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "chain_id": chain_id,
        "retention_policy_days": settings.AUDIT_RETENTION_DAYS,
        "verification": verification,
        "public_keys": export_public_keyring_pem(),
        "checkpoints": [checkpoint_to_dict(c) for c in reversed(checkpoints)],
        "events": [event_to_dict(e) for e in events],
    }


async def list_events(
    db: AsyncSession,
    org_id: UUID | str | None,
    *,
    page: int = 1,
    page_size: int = 50,
    action: str | None = None,
    entity_type: str | None = None,
) -> tuple[list[AuditEvent], int]:
    chain_id = chain_id_for(org_id)
    query = select(AuditEvent).where(AuditEvent.chain_id == chain_id)
    count_query = select(func.count()).select_from(AuditEvent).where(
        AuditEvent.chain_id == chain_id
    )
    if action:
        query = query.where(AuditEvent.action == action)
        count_query = count_query.where(AuditEvent.action == action)
    if entity_type:
        query = query.where(AuditEvent.entity_type == entity_type)
        count_query = count_query.where(AuditEvent.entity_type == entity_type)

    total = (await db.execute(count_query)).scalar_one()
    rows = list(
        (
            await db.execute(
                query.order_by(AuditEvent.seq.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )
    return rows, total


def event_to_dict(event: AuditEvent) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "seq": event.seq,
        "schema_version": int(getattr(event, "schema_version", 1) or 1),
        "chain_id": event.chain_id,
        "actor_id": event.actor_id,
        "actor_email": event.actor_email,
        "action": event.action,
        "entity_type": event.entity_type,
        "entity_id": event.entity_id,
        "outcome": event.outcome,
        "payload": event.payload or {},
        "description": event.description,
        "prev_hash": event.prev_hash,
        "entry_hash": event.entry_hash,
        "key_id": getattr(event, "key_id", None),
        "signature": getattr(event, "signature", None),
        "correlation_id": getattr(event, "correlation_id", None),
        "created_at": _utc_iso(event.created_at) if event.created_at else None,
    }


def checkpoint_to_dict(cp: AuditCheckpoint) -> dict[str, Any]:
    return {
        "id": str(cp.id),
        "chain_id": cp.chain_id,
        "from_seq": cp.from_seq,
        "to_seq": cp.to_seq,
        "entry_count": cp.entry_count,
        "head_hash": cp.head_hash,
        "checkpoint_hash": cp.checkpoint_hash,
        "key_id": cp.key_id,
        "signature": cp.signature,
        "signed": bool(cp.signature and cp.key_id),
        "anchor_backend": cp.anchor_backend,
        "anchor_reference": cp.anchor_reference,
        "anchored_at": _utc_iso(cp.anchored_at) if cp.anchored_at else None,
    }
