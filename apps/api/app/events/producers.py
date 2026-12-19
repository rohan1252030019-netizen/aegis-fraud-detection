"""Feature-flagged producers for ingestion and scoring.

Every function here is a no-op unless **both** the event plane master flag and
its own producer flag are on, so enabling the outbox for one producer never
turns on another. All writes participate in the caller's transaction: a domain
rollback removes the event, and an event is never published for a write that
did not commit.

Why batch events instead of row events:

- ingestion persists rows in bounded batches, so a batch event is proportional
  to the work actually committed;
- a batch event carries counts, not transaction contents, so no PII is copied
  into the event log;
- the per-job cap in :mod:`app.events.policy` keeps event volume bounded even
  if an operator lowers the batch size.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.outbox import emit_event, utcnow
from app.events.policy import BatchEventContext, deterministic_event_id

SYSTEM_ACTOR = "system"


def ingestion_events_enabled() -> bool:
    return bool(settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_INGESTION_ENABLED)


def scoring_events_enabled() -> bool:
    return bool(settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_SCORING_ENABLED)


def transaction_events_enabled() -> bool:
    """Per-transaction streaming emission (Phase 3). Off unless explicitly on."""
    return bool(
        settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_TRANSACTION_ENABLED
    )


def _decimal_text(value: Any) -> str:
    try:
        return format(Decimal(str(value)), "f")
    except (InvalidOperation, TypeError, ValueError):
        return "0"


def _clean_telemetry(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return None
    return text


async def emit_transaction_ingested(
    db: AsyncSession,
    *,
    org_id: uuid.UUID | str,
    transaction_id: str,
    sender_account_id: str,
    receiver_account_id: str,
    amount: Any,
    currency: str = "INR",
    occurred_at: datetime,
    source: str = "ingestion",
    transaction_type: str | None = None,
    device_id: str | None = None,
    ip_address: str | None = None,
    location: str | None = None,
    country: str | None = None,
    channel: str | None = None,
    account_balance: float | None = None,
    ja3_hash: str | None = None,
    producer: str = "aegis-api",
    emit_enabled: bool | None = None,
) -> bool:
    """Emit one ``transaction.ingested`` event in the caller's transaction.

    Phase 3 opt-in: the deterministic event id is derived from
    ``(org_id, transaction_id)``, so re-ingesting a duplicate transaction or
    retrying a producer never creates a second event or double-counts an entity's
    online features.
    """
    if emit_enabled is None:
        emit_enabled = transaction_events_enabled()
    if not (emit_enabled and settings.EVENT_OUTBOX_ENABLED):
        return False
    if occurred_at.tzinfo is None or occurred_at.tzinfo.utcoffset(occurred_at) is None:
        occurred_utc = occurred_at.replace(tzinfo=timezone.utc)
    else:
        occurred_utc = occurred_at.astimezone(timezone.utc)

    payload: dict[str, Any] = {
        "transaction_id": str(transaction_id),
        "sender_account_id": str(sender_account_id),
        "receiver_account_id": str(receiver_account_id),
        "amount": _decimal_text(amount),
        "currency": str(currency or "INR"),
        "occurred_at": occurred_utc.isoformat(),
        "source": str(source or "ingestion"),
    }
    for key, value in (
        ("transaction_type", transaction_type),
        ("device_id", device_id),
        ("ip_address", ip_address),
        ("location", location),
        ("country", country),
        ("channel", channel),
        ("ja3_hash", ja3_hash),
    ):
        cleaned = _clean_telemetry(value)
        if cleaned is not None:
            payload[key] = cleaned
    if account_balance is not None:
        try:
            payload["account_balance"] = float(account_balance)
        except (TypeError, ValueError):
            pass

    row = await emit_event(
        db,
        event_type="transaction.ingested",
        org_id=str(org_id),
        aggregate_type="account",
        aggregate_id=str(sender_account_id),
        event_id=deterministic_event_id(
            "transaction", "ingested", str(org_id), str(transaction_id)
        ),
        payload=payload,
        correlation_id=str(transaction_id),
        producer=producer,
        occurred_at=occurred_utc,
    )
    return row is not None


def new_ingestion_context(
    *,
    org_id: uuid.UUID | str,
    job_id: uuid.UUID | str,
    actor_id: str | None,
    filename: str | None,
    source: str,
    correlation_id: str | None = None,
    max_events: int | None = None,
) -> BatchEventContext | None:
    """Build the job's batch policy, or ``None`` when the producer is off.

    Returning ``None`` is the backward-compatible path: the persistence layer
    skips every event branch and behaves exactly as it did before v3.
    """
    if not ingestion_events_enabled():
        return None
    # A job that has not been flushed yet has no primary key; there is no stable
    # aggregate id to key events on, so stay silent rather than emit "None".
    if not job_id:
        return None
    return BatchEventContext(
        org_id=str(org_id),
        job_id=str(job_id),
        source=source,
        actor_id=actor_id,
        filename=filename,
        correlation_id=correlation_id,
        max_events=(
            int(max_events)
            if max_events is not None
            else max(0, int(settings.EVENT_OUTBOX_MAX_EVENTS_PER_JOB))
        ),
    )


async def emit_ingestion_batch(
    db: AsyncSession,
    context: BatchEventContext | None,
    *,
    rows_inserted: int,
    rows_skipped_existing: int = 0,
    rows_skipped_duplicate_in_file: int = 0,
    rows_truncated: int = 0,
    batch_size: int = 0,
) -> bool:
    """Emit one ``ingestion.batch.persisted`` event for a committed batch."""
    if context is None or not ingestion_events_enabled():
        return False
    rows = (
        int(rows_inserted)
        + int(rows_skipped_existing)
        + int(rows_skipped_duplicate_in_file)
        + int(rows_truncated)
    )
    index = context.take_batch(rows=rows)
    if index is None:
        return False
    await emit_event(
        db,
        event_type="ingestion.batch.persisted",
        org_id=context.org_id,
        aggregate_type="ingestion_job",
        aggregate_id=context.job_id,
        event_id=context.event_id("batch", index),
        payload={
            "job_id": context.job_id,
            "batch_index": index,
            "rows_inserted": int(rows_inserted),
            "rows_skipped_existing": int(rows_skipped_existing),
            "rows_skipped_duplicate_in_file": int(
                rows_skipped_duplicate_in_file
            ),
            "rows_truncated": int(rows_truncated),
            "batch_size": int(batch_size),
            "source": context.source,
            "actor_id": context.actor_id or SYSTEM_ACTOR,
            "filename": context.filename,
        },
        correlation_id=context.correlation_id,
    )
    return True


async def emit_ingestion_completed(
    db: AsyncSession,
    context: BatchEventContext | None,
    *,
    totals: dict[str, Any],
    accounts_created: int = 0,
    accounts_updated: int = 0,
    accounts_analyzed: int = 0,
    analysis_errors: int = 0,
    quality_grade: str | None = None,
) -> bool:
    """Emit the single per-job summary event (idempotent by job id)."""
    if context is None or not ingestion_events_enabled():
        return False
    await emit_event(
        db,
        event_type="ingestion.job.completed",
        org_id=context.org_id,
        aggregate_type="ingestion_job",
        aggregate_id=context.job_id,
        event_id=context.event_id("completed", "job"),
        payload={
            "job_id": context.job_id,
            "transactions_inserted": int(totals.get("inserted", 0)),
            "transactions_skipped_existing": int(
                totals.get("skipped_existing", 0)
            ),
            "transactions_skipped_duplicate_in_file": int(
                totals.get("skipped_duplicate_in_file", 0)
            ),
            "transactions_truncated": int(totals.get("truncated", 0)),
            "accounts_created": int(accounts_created),
            "accounts_updated": int(accounts_updated),
            "accounts_analyzed": int(accounts_analyzed),
            "analysis_errors": int(analysis_errors),
            "batches_total": context.batches_total,
            "events_emitted": context.emitted,
            "events_suppressed": context.suppressed,
            "source": context.source,
            "actor_id": context.actor_id or SYSTEM_ACTOR,
            "quality_grade": quality_grade,
            "filename": context.filename,
        },
        correlation_id=context.correlation_id,
    )
    return True


async def emit_scoring_event_persisted(
    db: AsyncSession,
    *,
    org_id: uuid.UUID | str,
    actor_id: str | None,
    scored_event_id: uuid.UUID | str,
    dataset: str,
    mode: str,
    score: float,
    risk_band: str,
    model_name: str,
    model_version: str,
    flagged: bool,
    threshold: float,
    occurred_at: datetime | None = None,
) -> bool:
    """Emit one ``scoring.event.persisted`` event in the score's transaction."""
    if not scoring_events_enabled():
        return False
    scored_id = str(scored_event_id)
    await emit_event(
        db,
        event_type="scoring.event.persisted",
        org_id=str(org_id),
        aggregate_type="ml_scored_event",
        aggregate_id=scored_id,
        event_id=deterministic_event_id("scoring", "event", str(org_id), scored_id),
        payload={
            "scored_event_id": scored_id,
            "dataset": dataset,
            "mode": mode,
            "score": float(score),
            "risk_band": risk_band,
            "model_name": model_name,
            "model_version": model_version,
            "flagged": bool(flagged),
            "threshold": float(threshold),
            "actor_id": actor_id or SYSTEM_ACTOR,
        },
        occurred_at=occurred_at or utcnow(),
        correlation_id=scored_id,
    )
    return True


async def emit_scoring_batch_completed(
    db: AsyncSession,
    *,
    org_id: uuid.UUID | str,
    actor_id: str | None,
    batch_key: str,
    dataset: str,
    row_count: int,
    flagged_count: int,
    model_name: str,
    model_version: str,
    threshold: float,
) -> bool:
    """Emit one aggregate event per batch upload, keyed by the file digest.

    ``batch_key`` is the upload's SHA-256, so a byte-identical retry maps to the
    same event id and the duplicate is dropped instead of double-counted.
    """
    if not scoring_events_enabled():
        return False
    await emit_event(
        db,
        event_type="scoring.batch.completed",
        org_id=str(org_id),
        aggregate_type="scoring_batch",
        aggregate_id=batch_key,
        event_id=deterministic_event_id(
            "scoring", "batch", str(org_id), batch_key
        ),
        payload={
            "batch_key": batch_key,
            "dataset": dataset,
            "row_count": int(row_count),
            "flagged_count": int(flagged_count),
            "model_name": model_name,
            "model_version": model_version,
            "threshold": float(threshold),
            "actor_id": actor_id or SYSTEM_ACTOR,
        },
    )
    return True


__all__ = [
    "SYSTEM_ACTOR",
    "emit_ingestion_batch",
    "emit_ingestion_completed",
    "emit_scoring_batch_completed",
    "emit_scoring_event_persisted",
    "emit_transaction_ingested",
    "ingestion_events_enabled",
    "new_ingestion_context",
    "scoring_events_enabled",
    "transaction_events_enabled",
]
