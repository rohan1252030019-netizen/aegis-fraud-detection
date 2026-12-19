"""AEGIS v3 Phase 8 - secure unified event ingestion.

All records are bound to the authenticated service client's tenant. A record
carrying another tenant's ``org_id`` is rejected as a dead letter. Every
accepted record becomes a validated :class:`EventEnvelope` delivered to the
transactional outbox, so the existing idempotent projections (Redis features,
Neo4j graph, ClickHouse analytics, monitoring evidence) consume it uniformly.

Unknown event types/versions and malformed payloads never reach the outbox:
they are recorded in ``event_dead_letter`` with a payload SHA-256 (never the
payload or any secret) and the batch summary is audited.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.envelope import EVENT_REGISTRY, EventEnvelope, UnknownEventError
from app.events.outbox import enqueue_event
from app.models.event import EventDeadLetter, EventOutbox
from app.models.transaction import Transaction
from app.services.audit_log import append_event
from app.services.ingestion import _accumulate, upsert_accounts


class UnifiedIngestionDisabled(RuntimeError):
    """Raised when ``UNIFIED_INGESTION_ENABLED`` is off."""


_TRANSACTION_PAYLOAD_KEYS = frozenset(
    {
        "transaction_id",
        "sender_account_id",
        "receiver_account_id",
        "amount",
        "currency",
        "occurred_at",
        "source",
        "transaction_type",
        "channel",
        "country",
        "location",
        "ip_address",
        "device_id",
        "ja3_hash",
        "beneficiary_id",
        "account_balance",
        # Optional dataset-specific ML fields passed through unchanged so
        # continuous scoring can use the real inference service without lossy
        # payload rewriting (validation still applies to the canonical keys).
        "step",
        "type",
        "nameOrig",
        "nameDest",
        "oldbalanceOrg",
        "newbalanceOrig",
        "oldbalanceDest",
        "newbalanceDest",
    }
)
_TRANSACTION_IDENTITY_KEYS = (
    "idempotency_key",
    "record_id",
    "transaction_id",
    "alert_id",
    "case_id",
)


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _sha256(value: Any) -> str:
    canonical = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_occurred_at(value: Any) -> datetime:
    if value is None or value == "":
        return _utc()
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None or parsed.tzinfo.utcoffset(parsed) is None:
        raise ValueError("occurred_at must be timezone-aware")
    return parsed.astimezone(timezone.utc)


def _candidate_event_id(
    *,
    org_id: uuid.UUID,
    source: str,
    event_type: str,
    record: dict[str, Any],
    index: int,
    idempotency_key: str | None,
) -> str:
    raw = record.get("event_id")
    if raw not in (None, ""):
        return str(raw)
    identity: str | None = None
    for key in _TRANSACTION_IDENTITY_KEYS:
        value = record.get(key)
        if value not in (None, ""):
            identity = f"{key}:{value}"
            break
    if idempotency_key:
        identity = f"idem:{idempotency_key}:{identity or index}"
    if identity is not None:
        return str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"aegis:{org_id}:{source}:{event_type}:{identity}",
            )
        )
    return str(uuid.uuid4())


def _validation_error_text(exc: ValidationError) -> str:
    parts: list[str] = []
    for item in exc.errors():
        loc = ".".join(str(part) for part in item.get("loc", ()))
        msg = str(item.get("msg") or "invalid value")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) or "validation error"


def _build_transaction_envelope(
    record: dict[str, Any],
    *,
    org_id: uuid.UUID,
    source: str,
    producer: str,
    event_id: str,
) -> EventEnvelope:
    payload = {
        key: record[key]
        for key in _TRANSACTION_PAYLOAD_KEYS
        if key in record and record[key] is not None
    }
    for required in (
        "transaction_id",
        "sender_account_id",
        "receiver_account_id",
        "amount",
        "currency",
    ):
        if payload.get(required) in (None, ""):
            raise ValueError(
                f"transaction record missing required field '{required}'"
            )
    try:
        amount = Decimal(str(payload.get("amount")))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("transaction amount must be numeric") from exc
    if not amount.is_finite():
        raise ValueError("transaction amount must be finite")
    occurred = _parse_occurred_at(record.get("occurred_at"))
    payload["occurred_at"] = occurred.isoformat()
    payload.setdefault("source", source)
    return EventEnvelope(
        event_id=event_id,
        event_type="transaction.ingested",
        event_version=1,
        occurred_at=occurred,
        org_id=str(org_id),
        aggregate_type="account",
        aggregate_id=str(payload["sender_account_id"]),
        correlation_id=record.get("correlation_id") or None,
        causation_id=record.get("causation_id") or None,
        producer=producer,
        payload=payload,
    )


def _build_envelope_record(
    record: dict[str, Any],
    *,
    org_id: uuid.UUID,
    producer: str,
    event_id: str,
) -> EventEnvelope:
    event_type = str(record.get("event_type") or "").strip()
    if not event_type:
        raise ValueError("record is missing event_type")
    payload = record.get("payload")
    if not isinstance(payload, dict):
        raise ValueError("record payload must be a JSON object")
    raw_version = record.get("event_version", 1)
    try:
        event_version = int(raw_version)
    except (TypeError, ValueError) as exc:
        raise ValueError("event_version must be an integer") from exc
    occurred = _parse_occurred_at(record.get("occurred_at"))
    aggregate_type = str(
        record.get("aggregate_type")
        or ("transaction" if event_type.startswith("transaction.") else "event")
    )
    aggregate_id = str(
        record.get("aggregate_id")
        or payload.get("transaction_id")
        or payload.get("alert_id")
        or payload.get("case_id")
        or event_id
    )
    return EventEnvelope(
        event_id=event_id,
        event_type=event_type,
        event_version=event_version,
        occurred_at=occurred,
        org_id=str(org_id),
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        correlation_id=record.get("correlation_id") or None,
        causation_id=record.get("causation_id") or None,
        producer=str(record.get("producer") or producer)[:64],
        payload=payload,
    )


async def _record_dead_letter(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    event_id: str,
    event_type: str,
    event_version: int,
    error: str,
    raw_record: Any,
) -> dict[str, Any]:
    try:
        dead_id = uuid.UUID(str(event_id))
    except (TypeError, ValueError):
        dead_id = uuid.uuid5(
            uuid.NAMESPACE_URL, f"aegis:dead:{org_id}:{_sha256(raw_record)}"
        )
    error_text = str(error)[:4000] or "unknown validation error"
    existing = (
        await db.execute(
            select(EventDeadLetter.id).where(
                EventDeadLetter.org_id == org_id,
                EventDeadLetter.event_id == dead_id,
                EventDeadLetter.error == error_text,
            )
        )
    ).first()
    if existing is not None:
        return {"event_id": str(dead_id), "created": False}
    db.add(
        EventDeadLetter(
            event_id=dead_id,
            org_id=org_id,
            event_type=(str(event_type or "unknown.event"))[:96],
            event_version=max(0, int(event_version or 0)),
            received_at=_utc(),
            error=error_text,
            payload_sha256=_sha256(raw_record),
        )
    )
    await db.flush()
    return {"event_id": str(dead_id), "created": True}


async def ingest_records(
    db: AsyncSession,
    *,
    org_id: Any,
    records: list[Any],
    source: str = "events",
    producer: str = "service-client",
    actor_id: str,
    actor_email: str | None = None,
    correlation_id: str | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Validate and enqueue one tenant-bound batch; returns counts only."""
    if not settings.UNIFIED_INGESTION_ENABLED:
        raise UnifiedIngestionDisabled("UNIFIED_INGESTION_ENABLED is off")
    org = org_id if isinstance(org_id, uuid.UUID) else uuid.UUID(str(org_id))
    items = list(records or [])
    max_batch = max(1, int(settings.UNIFIED_INGESTION_MAX_BATCH))
    if len(items) > max_batch:
        raise ValueError(f"batch exceeds maximum of {max_batch} records")

    accepted = 0
    duplicates = 0
    dead_lettered = 0
    accepted_event_ids: list[str] = []
    dead_letters: list[dict[str, Any]] = []
    account_activity: dict[str, dict[str, Any]] = {}
    seen_transaction_ids: set[str] = set()

    for index, record in enumerate(items):
        if not isinstance(record, dict):
            result = await _record_dead_letter(
                db,
                org_id=org,
                event_id="",
                event_type="unknown.event",
                event_version=0,
                error="record must be a JSON object",
                raw_record=record,
            )
            dead_lettered += 1
            if result["created"] and len(dead_letters) < 50:
                dead_letters.append(
                    {
                        "event_id": result["event_id"],
                        "event_type": "unknown.event",
                        "error": "record must be a JSON object",
                    }
                )
            continue

        explicit_type = record.get("event_type")
        transaction_mode = (
            "payload" not in record
            and explicit_type in (None, "", "transaction.ingested")
        )
        event_type_hint = (
            "transaction.ingested"
            if transaction_mode
            else str(explicit_type or "unknown.event")
        )
        candidate_id = _candidate_event_id(
            org_id=org,
            source=source,
            event_type=event_type_hint,
            record=record,
            index=index,
            idempotency_key=idempotency_key,
        )
        try:
            provided_org = record.get("org_id")
            if (
                provided_org not in (None, "")
                and str(provided_org).strip() != str(org)
            ):
                raise ValueError("cross-tenant org_id mismatch")
            if transaction_mode:
                envelope = _build_transaction_envelope(
                    record,
                    org_id=org,
                    source=source,
                    producer=producer,
                    event_id=candidate_id,
                )
            else:
                envelope = _build_envelope_record(
                    record,
                    org_id=org,
                    producer=producer,
                    event_id=candidate_id,
                )
            envelope.validate_against_registry()
        except ValidationError as exc:
            error = _validation_error_text(exc)
            try:
                version_int = int(record.get("event_version", 1))
            except (TypeError, ValueError):
                version_int = 0
            result = await _record_dead_letter(
                db,
                org_id=org,
                event_id=candidate_id,
                event_type=event_type_hint,
                event_version=version_int,
                error=error,
                raw_record=record,
            )
            dead_lettered += 1
            if result["created"] and len(dead_letters) < 50:
                dead_letters.append(
                    {
                        "event_id": result["event_id"],
                        "event_type": event_type_hint,
                        "error": error[:500],
                    }
                )
            continue
        except (UnknownEventError, ValueError, TypeError) as exc:
            error = f"{type(exc).__name__}: {exc}"
            try:
                version_int = int(record.get("event_version", 1))
            except (TypeError, ValueError):
                version_int = 0
            result = await _record_dead_letter(
                db,
                org_id=org,
                event_id=candidate_id,
                event_type=event_type_hint,
                event_version=version_int,
                error=error,
                raw_record=record,
            )
            dead_lettered += 1
            if result["created"] and len(dead_letters) < 50:
                dead_letters.append(
                    {
                        "event_id": result["event_id"],
                        "event_type": event_type_hint,
                        "error": error[:500],
                    }
                )
            continue

        tx_id_value = str(envelope.payload.get("transaction_id") or "") if transaction_mode else ""
        if transaction_mode:
            if tx_id_value in seen_transaction_ids:
                duplicates += 1
                continue
            existing_tx = (
                await db.execute(
                    select(Transaction.id).where(
                        Transaction.org_id == org,
                        Transaction.transaction_id == tx_id_value,
                    )
                )
            ).first()
            if existing_tx is not None:
                duplicates += 1
                continue

        enqueued = await enqueue_event(db, envelope)
        if enqueued is None:
            duplicates += 1
        else:
            if transaction_mode:
                payload = envelope.payload
                tx_occurred = _parse_occurred_at(payload.get("occurred_at"))
                tx_amount = Decimal(str(payload.get("amount")))
                sender_id = str(payload.get("sender_account_id"))
                receiver_id = str(payload.get("receiver_account_id"))
                metadata: dict[str, Any] = {}
                for key in (
                    "device_id",
                    "ip_address",
                    "location",
                    "country",
                    "channel",
                    "source",
                    "beneficiary_id",
                ):
                    raw = record.get(key)
                    if raw is None:
                        raw = payload.get(key)
                    if raw is None:
                        continue
                    text = str(raw).strip()
                    if text and text.lower() not in {"nan", "none", "null"}:
                        metadata[key] = text[:255]
                balance = record.get("account_balance", payload.get("account_balance"))
                if balance not in (None, ""):
                    try:
                        metadata["account_balance"] = float(balance)
                    except (TypeError, ValueError):
                        pass
                ja3_raw = record.get("ja3_hash", payload.get("ja3_hash"))
                ja3_value = None
                if ja3_raw not in (None, ""):
                    try:
                        from ml.features.p0_signals import normalize_valid_ja3

                        ja3_value = normalize_valid_ja3(str(ja3_raw))
                    except Exception:  # noqa: BLE001 - optional telemetry
                        ja3_value = None
                    if ja3_value:
                        metadata["ja3_hash"] = ja3_value
                db.add(
                    Transaction(
                        org_id=org,
                        transaction_id=tx_id_value,
                        sender_account_id=sender_id,
                        receiver_account_id=receiver_id,
                        amount=tx_amount,
                        currency=str(payload.get("currency") or "INR")[:10],
                        transaction_type=str(payload.get("transaction_type") or "TRANSFER")[:50],
                        timestamp=tx_occurred,
                        ja3_hash=ja3_value or None,
                        metadata_json=metadata or None,
                    )
                )
                _accumulate(account_activity, sender_id, tx_amount, tx_occurred, "sent")
                _accumulate(account_activity, receiver_id, tx_amount, tx_occurred, "received")
                seen_transaction_ids.add(tx_id_value)
            accepted += 1
            if len(accepted_event_ids) < 100:
                accepted_event_ids.append(str(envelope.event_id))

    if account_activity:
        await upsert_accounts(db, org, account_activity)
    outcome = (
        "SUCCESS"
        if dead_lettered == 0
        else ("PARTIAL" if (accepted or duplicates) else "FAILED")
    )
    await append_event(
        db,
        org_id=org,
        actor_id=str(actor_id),
        actor_email=actor_email,
        action=(
            "UNIFIED_INGESTION_COMPLETED"
            if dead_lettered == 0
            else "UNIFIED_INGESTION_REJECTED"
        ),
        entity_type="INGESTION_BATCH",
        entity_id=correlation_id or str(uuid.uuid4()),
        outcome=outcome,
        payload={
            "source": source,
            "producer": producer,
            "total": len(items),
            "accepted": accepted,
            "duplicates": duplicates,
            "dead_lettered": dead_lettered,
            "idempotency_key_used": bool(idempotency_key),
        },
        correlation_id=correlation_id,
        description=(
            f"Unified ingestion batch from {source}: {accepted} accepted, "
            f"{duplicates} duplicate, {dead_lettered} dead-lettered."
        ),
    )
    await db.flush()
    return {
        "org_id": str(org),
        "source": source,
        "producer": producer,
        "total": len(items),
        "accepted": accepted,
        "duplicates": duplicates,
        "dead_lettered": dead_lettered,
        "outcome": outcome,
        "accepted_event_ids": accepted_event_ids,
        "dead_letters": dead_letters,
    }


async def ingestion_status(db: AsyncSession, org_id: Any) -> dict[str, Any]:
    org = org_id if isinstance(org_id, uuid.UUID) else uuid.UUID(str(org_id))
    rows = (
        await db.execute(
            select(EventOutbox.status, func.count(EventOutbox.event_id))
            .where(EventOutbox.org_id == org)
            .group_by(EventOutbox.status)
        )
    ).all()
    outbox_counts = {str(status): int(count) for status, count in rows}
    dead_count = (
        await db.execute(
            select(func.count(EventDeadLetter.id)).where(
                EventDeadLetter.org_id == org
            )
        )
    ).scalar_one()
    return {
        "org_id": str(org),
        "status": "OPERATIONAL" if settings.UNIFIED_INGESTION_ENABLED else "DISABLED",
        "enabled": bool(settings.UNIFIED_INGESTION_ENABLED),
        "max_batch": int(settings.UNIFIED_INGESTION_MAX_BATCH),
        "rate_limit_per_minute": int(settings.SERVICE_INGEST_RATE_LIMIT_PER_MINUTE),
        "outbox_counts": outbox_counts,
        "dead_letter_count": int(dead_count or 0),
        "registry": sorted(
            f"{event_type}@v{version}"
            for event_type, version in EVENT_REGISTRY
        ),
    }


async def list_dead_letters(
    db: AsyncSession, org_id: Any, *, limit: int = 100
) -> list[EventDeadLetter]:
    org = org_id if isinstance(org_id, uuid.UUID) else uuid.UUID(str(org_id))
    return list(
        (
            await db.execute(
                select(EventDeadLetter)
                .where(EventDeadLetter.org_id == org)
                .order_by(EventDeadLetter.created_at.desc())
                .limit(max(1, min(int(limit), 500)))
            )
        )
        .scalars()
        .all()
    )
