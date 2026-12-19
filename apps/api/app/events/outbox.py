"""Transactional outbox producer and idempotent consumer.

Producers call :func:`emit_event` inside the same session/transaction as the
domain write. Consumers call :func:`consume_outbox`, which applies each event at
most once per projection and moves poison events to ``event_dead_letter``.
Nothing here requires Kafka: the outbox is the transport on the default profile.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.envelope import EventEnvelope, UnknownEventError
from app.models.event import (
    EventDeadLetter,
    EventOutbox,
    EventProcessed,
    EventProjection,
)

logger = logging.getLogger(__name__)

_UTC = timezone.utc
LEASE_SECONDS = 300
_PENDING = "PENDING"
_PROCESSING = "PROCESSING"
_PUBLISHED = "PUBLISHED"
_DEAD_LETTER = "DEAD_LETTER"


def utcnow() -> datetime:
    return datetime.now(_UTC)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=_UTC) if value.tzinfo is None else value.astimezone(_UTC)


def _row_values(envelope: EventEnvelope, *, available_at: datetime | None = None) -> dict[str, Any]:
    return {
        "event_id": envelope.event_uuid,
        "org_id": uuid.UUID(envelope.org_id),
        "event_type": envelope.event_type,
        "event_version": envelope.event_version,
        "aggregate_type": envelope.aggregate_type,
        "aggregate_id": envelope.aggregate_id,
        "correlation_id": envelope.correlation_id,
        "causation_id": envelope.causation_id,
        "producer": envelope.producer,
        "occurred_at": envelope.occurred_at,
        "payload": envelope.payload,
        "status": _PENDING,
        "attempts": 0,
        "available_at": available_at or envelope.occurred_at,
    }


def envelope_from_row(row: EventOutbox) -> EventEnvelope:
    return EventEnvelope(
        event_id=str(row.event_id),
        event_type=row.event_type,
        event_version=row.event_version,
        occurred_at=_as_utc(row.occurred_at) or utcnow(),
        org_id=str(row.org_id),
        aggregate_type=row.aggregate_type,
        aggregate_id=row.aggregate_id,
        correlation_id=row.correlation_id,
        causation_id=row.causation_id,
        producer=row.producer,
        payload=row.payload or {},
    )


def _insert_factory(db: AsyncSession):
    dialect = _dialect_name(db)
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert as dialect_insert

        return dialect_insert
    if dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert as dialect_insert

        return dialect_insert
    return None


async def _insert_ignore(
    db: AsyncSession,
    model,
    values: dict[str, Any],
    *,
    key: str,
) -> bool:
    """INSERT ... ON CONFLICT DO NOTHING. Returns True only when inserted."""
    insert_fn = _insert_factory(db)
    if insert_fn is None:  # pragma: no cover - only SQLite/PostgreSQL are supported
        existing = await db.get(model, values[key])
        if existing is not None:
            return False
        db.add(model(**values))
        await db.flush()
        return True
    stmt = (
        insert_fn(model)
        .values(**values)
        .on_conflict_do_nothing(index_elements=[key])
    )
    result = await db.execute(stmt)
    return (result.rowcount or 0) > 0


async def enqueue_event(
    db: AsyncSession, envelope: EventEnvelope
) -> EventOutbox | None:
    """Append the event to the caller's transaction.

    A duplicate ``event_id`` is a no-op: retries must not create two events. The
    caller owns the commit, so a domain rollback also removes this row.
    """
    inserted = await _insert_ignore(
        db, EventOutbox, _row_values(envelope), key="event_id"
    )
    if not inserted:
        return None
    return await db.get(EventOutbox, envelope.event_uuid)


async def emit_event(
    db: AsyncSession,
    *,
    event_type: str,
    org_id: uuid.UUID | str,
    aggregate_type: str,
    aggregate_id: str,
    payload: dict[str, Any],
    correlation_id: str | None = None,
    causation_id: str | None = None,
    producer: str = "aegis-api",
    occurred_at: datetime | None = None,
    event_id: str | None = None,
) -> EventOutbox | None:
    """Build, validate, and enqueue an event when the outbox flag is on.

    ``event_id`` is for producers with a natural key: passing the same value on a
    retry makes the insert a no-op instead of a second event.
    """
    if not settings.EVENT_OUTBOX_ENABLED:
        return None
    envelope = EventEnvelope(
        event_type=event_type,
        event_id=event_id or str(uuid.uuid4()),
        org_id=str(org_id),
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload=payload,
        correlation_id=correlation_id,
        causation_id=causation_id,
        producer=producer,
        occurred_at=occurred_at or utcnow(),
    )
    return await enqueue_event(db, envelope)


@dataclass
class ConsumeResult:
    claimed: int = 0
    published: int = 0
    duplicates: int = 0
    dead_lettered: int = 0
    failed: int = 0
    retries_scheduled: int = 0
    processing_ms_total: float = 0.0
    processing_ms_max: float = 0.0
    stopped_early: bool = False
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "claimed": self.claimed,
            "published": self.published,
            "duplicates": self.duplicates,
            "dead_lettered": self.dead_lettered,
            "failed": self.failed,
            "retries_scheduled": self.retries_scheduled,
            "processing_ms_total": round(self.processing_ms_total, 3),
            "processing_ms_max": round(self.processing_ms_max, 3),
            "stopped_early": self.stopped_early,
            "errors": self.errors,
        }


def _dialect_name(db: AsyncSession) -> str:
    try:
        return db.get_bind().dialect.name
    except Exception:  # pragma: no cover - defensive, bind always exists in tests
        return "sqlite"


async def _claim_batch(
    db: AsyncSession, *, limit: int, lease_seconds: int, org_id: str | None
) -> list[uuid.UUID]:
    now = utcnow()
    stale = now - timedelta(seconds=lease_seconds)
    stmt = select(EventOutbox.event_id).where(
        or_(
            and_(
                EventOutbox.status == _PENDING,
                EventOutbox.available_at <= now,
            ),
            and_(
                EventOutbox.status == _PROCESSING,
                EventOutbox.claimed_at < stale,
            ),
        )
    )
    if org_id is not None:
        stmt = stmt.where(EventOutbox.org_id == uuid.UUID(org_id))
    stmt = stmt.order_by(EventOutbox.occurred_at.asc()).limit(limit)
    if _dialect_name(db) == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)
        ids = list((await db.execute(stmt)).scalars().all())
        if ids:
            await db.execute(
                update(EventOutbox)
                .where(EventOutbox.event_id.in_(ids))
                .values(
                    status=_PROCESSING,
                    claimed_at=now,
                    attempts=EventOutbox.attempts + 1,
                )
            )
        await db.commit()
        return ids

    # SQLite has no FOR UPDATE SKIP LOCKED. Claiming must therefore be a single
    # atomic UPDATE ... RETURNING: a SELECT-then-UPDATE pair lets two workers
    # pick the same rows and leaves the remainder unclaimed for that batch.
    claim = (
        update(EventOutbox)
        .where(EventOutbox.event_id.in_(stmt))
        .values(
            status=_PROCESSING,
            claimed_at=now,
            attempts=EventOutbox.attempts + 1,
        )
        .returning(EventOutbox.event_id, EventOutbox.occurred_at)
    )
    rows = (await db.execute(claim)).all()
    # RETURNING does not preserve the subquery's ORDER BY; sort explicitly so
    # the consumer still drains oldest-first.
    ids = [row[0] for row in sorted(rows, key=lambda row: (row[1], str(row[0])))]
    await db.commit()
    return ids


async def _mark_processed(db: AsyncSession, envelope: EventEnvelope) -> bool:
    """Insert the idempotency row. Returns False when it already existed."""
    return await _insert_ignore(
        db,
        EventProcessed,
        {
            "event_id": envelope.event_uuid,
            "org_id": uuid.UUID(envelope.org_id),
            "event_type": envelope.event_type,
            "occurred_at": envelope.occurred_at,
            "processed_at": utcnow(),
        },
        key="event_id",
    )


async def _increment_projection(db: AsyncSession, envelope: EventEnvelope) -> None:
    """Atomically increment the tenant projection.

    A read-modify-write here loses increments as soon as two consumers claim
    different events for the same tenant and event type: both read ``n`` and
    both write ``n + 1``. PostgreSQL's ``SKIP LOCKED`` claiming makes that the
    normal case under load, so the increment and the first-insert race are both
    resolved in a single upsert instead.
    """
    org_uuid = uuid.UUID(envelope.org_id)
    insert_fn = _insert_factory(db)
    values = {
        "id": uuid.uuid4(),
        "org_id": org_uuid,
        "event_type": envelope.event_type,
        "event_count": 1,
        "first_event_at": envelope.occurred_at,
        "last_event_at": envelope.occurred_at,
    }
    if insert_fn is None:  # pragma: no cover - only SQLite/PostgreSQL are supported
        row = (
            await db.execute(
                select(EventProjection).where(
                    EventProjection.org_id == org_uuid,
                    EventProjection.event_type == envelope.event_type,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            db.add(EventProjection(**values))
            return
        row.event_count = (row.event_count or 0) + 1
        if row.first_event_at is None:
            row.first_event_at = envelope.occurred_at
        row.last_event_at = envelope.occurred_at
        return

    stmt = insert_fn(EventProjection).values(**values)
    if _dialect_name(db) == "postgresql":
        first_at = func.least(EventProjection.first_event_at, stmt.excluded.first_event_at)
        last_at = func.greatest(EventProjection.last_event_at, stmt.excluded.last_event_at)
    else:
        # SQLite has scalar min()/max() rather than LEAST/GREATEST, and they
        # propagate NULL, so coalesce keeps a pre-existing first timestamp.
        first_at = func.coalesce(
            func.min(EventProjection.first_event_at, stmt.excluded.first_event_at),
            EventProjection.first_event_at,
            stmt.excluded.first_event_at,
        )
        last_at = func.coalesce(
            func.max(EventProjection.last_event_at, stmt.excluded.last_event_at),
            EventProjection.last_event_at,
            stmt.excluded.last_event_at,
        )
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["org_id", "event_type"],
            set_={
                "event_count": EventProjection.event_count + 1,
                "first_event_at": first_at,
                "last_event_at": last_at,
            },
        )
    )


async def _apply_event(db: AsyncSession, envelope: EventEnvelope) -> bool:
    if not await _mark_processed(db, envelope):
        return False
    await _increment_projection(db, envelope)
    # Phase 3 opt-in projection: transaction events also update the Redis online
    # feature store. A Redis failure propagates so consume_outbox rolls back the
    # idempotency row and retries with backoff; the Lua idempotency marker makes
    # a redelivery after a partial DB commit safe (no double-count).
    if (
        envelope.event_type == "transaction.ingested"
        and settings.REDIS_FEATURES_ENABLED
    ):
        from app.services.feature_store import apply_transaction_event_from_envelope

        await apply_transaction_event_from_envelope(envelope)
    # Phase 4 opt-in projection: transaction events also upsert the Neo4j graph
    # (tenant-scoped MERGE on natural keys). A Neo4j failure propagates so the
    # outbox consumer rolls back event_processed and retries; replay is
    # idempotent because the write contains no incrementing counters.
    if (
        envelope.event_type == "transaction.ingested"
        and settings.NEO4J_PROJECTION_ENABLED
    ):
        from app.services.neo4j_graph import project_transaction_event_from_envelope

        await project_transaction_event_from_envelope(envelope)
    # Phase 5 opt-in projection: every validated outbox event is appended to the
    # ClickHouse analytics tables (plus derived score rows). A ClickHouse failure
    # propagates so the consumer retries; event-id filtering makes replay safe.
    if settings.CLICKHOUSE_ENABLED:
        from app.services.clickhouse_analytics import project_event_to_clickhouse

        await project_event_to_clickhouse(envelope)
    # Phase 6 opt-in projection: supported events append to the tenant's
    # monitoring evidence timeline and optionally trigger the explicit policy.
    if settings.MULE_MONITORING_ENABLED:
        from app.services.mule_monitoring import record_monitoring_from_envelope

        await record_monitoring_from_envelope(db, envelope)
    # Continuous ML fast path: consumes validated transaction events and writes
    # an idempotent decision. Transient ML outages are recorded as UNAVAILABLE
    # decisions rather than dead-lettering the underlying transaction.
    if (
        envelope.event_type == "transaction.ingested"
        and settings.CONTINUOUS_ML_ENABLED
    ):
        from app.services.continuous_ml import score_transaction_event_from_envelope

        await score_transaction_event_from_envelope(db, envelope)
    # Optional Kafka sink: only active when explicitly enabled. Failures
    # propagate so the outbox consumer retries instead of claiming delivery.
    if settings.KAFKA_ENABLED:
        from app.services.kafka_transport import publish_envelope

        await publish_envelope(envelope)
    return True


async def _record_dead_letter(
    db: AsyncSession, row: EventOutbox, error: str, *, sha256: str
) -> None:
    now = utcnow()
    db.add(
        EventDeadLetter(
            event_id=row.event_id,
            org_id=row.org_id,
            event_type=row.event_type,
            event_version=row.event_version,
            received_at=now,
            error=error[:4000],
            payload_sha256=sha256,
        )
    )
    row.status = _DEAD_LETTER
    row.last_error = error[:4000]


async def consume_outbox(
    session_factory: Callable[[], AsyncSession],
    *,
    limit: int = 100,
    lease_seconds: int = LEASE_SECONDS,
    org_id: str | None = None,
    max_attempts: int | None = None,
    retry_base_seconds: float | None = None,
    retry_max_seconds: float | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> ConsumeResult:
    """Apply pending events at least once, at most once per projection.

    Delivery is at-least-once. A transient apply failure is retried with
    exponential backoff until ``max_attempts`` is reached, then the event is
    dead-lettered so a poison payload cannot block the queue forever.
    """
    from time import monotonic

    ceiling = max(1, int(max_attempts or settings.EVENT_OUTBOX_CONSUMER_MAX_ATTEMPTS))
    base = float(
        retry_base_seconds
        if retry_base_seconds is not None
        else settings.EVENT_OUTBOX_RETRY_BASE_SECONDS
    )
    cap = float(
        retry_max_seconds
        if retry_max_seconds is not None
        else settings.EVENT_OUTBOX_RETRY_MAX_SECONDS
    )

    result = ConsumeResult()
    async with session_factory() as db:
        claimed = await _claim_batch(
            db, limit=limit, lease_seconds=lease_seconds, org_id=org_id
        )
    result.claimed = len(claimed)

    for event_id in claimed:
        if should_stop is not None and should_stop():
            # Releasing unprocessed rows to PENDING is safe: the apply step is
            # idempotent, so a redelivery cannot double-count a projection.
            result.stopped_early = True
            async with session_factory() as db:
                row = await db.get(EventOutbox, event_id)
                if row is not None and row.status == _PROCESSING:
                    row.status = _PENDING
                    row.claimed_at = None
                    row.available_at = utcnow()
                    # Releasing a claim is not a failed attempt: give the attempt
                    # budget back so repeated graceful restarts cannot dead-letter
                    # an event that was never actually applied.
                    row.attempts = max(0, int(row.attempts or 0) - 1)
                    await db.commit()
            continue
        started = monotonic()
        async with session_factory() as db:
            row = await db.get(EventOutbox, event_id)
            if row is None or row.status not in {_PROCESSING, _PENDING}:
                continue
            envelope: EventEnvelope | None = None
            try:
                envelope = envelope_from_row(row)
                envelope.validate_against_registry()
            except (UnknownEventError, ValueError) as exc:
                sha = envelope.payload_sha256() if envelope else "0" * 64
                await _record_dead_letter(db, row, str(exc), sha256=sha)
                await db.commit()
                result.dead_lettered += 1
                result.errors.append(f"{row.event_type} v{row.event_version}: {exc}")
                _record_latency(result, monotonic() - started)
                continue
            except Exception as exc:  # pragma: no cover - unexpected schema error
                row.status = _PENDING
                row.last_error = str(exc)[:4000]
                row.available_at = utcnow() + timedelta(seconds=30)
                await db.commit()
                result.failed += 1
                result.errors.append(str(exc))
                _record_latency(result, monotonic() - started)
                continue

            try:
                applied = await _apply_event(db, envelope)
                row.status = _PUBLISHED
                row.published_at = utcnow()
                row.last_error = None
                await db.commit()
            except Exception as exc:  # transient failure: retry with backoff
                await db.rollback()
                row = await db.get(EventOutbox, event_id)
                attempted = int(getattr(row, "attempts", 0) or 0) if row is not None else ceiling
                if row is not None and attempted >= ceiling:
                    error_text = (
                        f"{type(exc).__name__}: {exc} after {attempted} attempts"
                    )
                    await _record_dead_letter(
                        db, row, error_text, sha256=envelope.payload_sha256()
                    )
                    await db.commit()
                    result.dead_lettered += 1
                    result.errors.append(error_text)
                elif row is not None:
                    delay = min(cap, base * (2 ** max(0, attempted - 1)))
                    row.status = _PENDING
                    row.last_error = str(exc)[:4000]
                    row.available_at = utcnow() + timedelta(seconds=delay)
                    await db.commit()
                    result.failed += 1
                    result.retries_scheduled += 1
                    result.errors.append(str(exc))
                _record_latency(result, monotonic() - started)
                continue

            _record_latency(result, monotonic() - started)
            if applied:
                result.published += 1
            else:
                result.duplicates += 1

    return result


def _record_latency(result: ConsumeResult, elapsed_seconds: float) -> None:
    elapsed_ms = max(0.0, elapsed_seconds * 1000.0)
    result.processing_ms_total += elapsed_ms
    if elapsed_ms > result.processing_ms_max:
        result.processing_ms_max = elapsed_ms


async def rebuild_projection(
    session_factory: Callable[[], AsyncSession],
    org_id: str,
    *,
    limit: int | None = None,
    actor_id: str | None = None,
) -> dict[str, int]:
    """Drop and replay one tenant's projection from the outbox.

    Safe to run twice: the idempotency ledger is cleared with the projection, so
    the rebuilt state depends only on the stored events.
    """
    org_uuid = uuid.UUID(org_id)
    async with session_factory() as db:
        await db.execute(delete(EventProjection).where(EventProjection.org_id == org_uuid))
        await db.execute(delete(EventProcessed).where(EventProcessed.org_id == org_uuid))
        await db.commit()
        stmt = (
            select(EventOutbox.event_id)
            .where(
                EventOutbox.org_id == org_uuid,
                EventOutbox.status.in_([_PUBLISHED, _PROCESSING, _PENDING]),
            )
            .order_by(EventOutbox.occurred_at.asc())
        )
        if limit:
            stmt = stmt.limit(limit)
        event_ids = list((await db.execute(stmt)).scalars().all())

    replayed = 0
    skipped = 0
    for event_id in event_ids:
        async with session_factory() as db:
            row = await db.get(EventOutbox, event_id)
            if row is None:
                continue
            try:
                envelope = envelope_from_row(row)
                envelope.validate_against_registry()
            except (UnknownEventError, ValueError):
                skipped += 1
                continue
            if await _apply_event(db, envelope):
                replayed += 1
            else:
                skipped += 1
            await db.commit()

    async with session_factory() as db:
        await db.execute(
            update(EventProjection)
            .where(EventProjection.org_id == org_uuid)
            .values(rebuilt_at=utcnow())
        )
        await db.commit()

    # Phase 8: a projection rebuild is an audited administrative action.
    from app.services.audit_log import append_event

    async with session_factory() as db:
        await append_event(
            db,
            org_id=org_uuid,
            actor_id=actor_id or "system",
            action="PROJECTION_REBUILT",
            entity_type="EVENT_PROJECTION",
            entity_id=str(org_uuid),
            payload={
                "replayed": replayed,
                "skipped": skipped,
                "limit": limit,
            },
            description=(
                f"Rebuilt event projection for tenant {org_uuid}: "
                f"{replayed} replayed, {skipped} skipped."
            ),
        )
        await db.commit()

    return {"replayed": replayed, "skipped": skipped}


async def outbox_stats(
    db: AsyncSession, *, org_id: str | None = None, latency_sample: int = 500
) -> dict[str, Any]:
    """Aggregate outbox health without exposing payload contents.

    ``failed`` counts rows that are waiting for a retry after an apply failure,
    so it is a live pressure signal rather than a historical total.
    """
    org_uuid = uuid.UUID(org_id) if org_id is not None else None
    stmt = select(EventOutbox.status, func.count()).group_by(EventOutbox.status)
    if org_uuid is not None:
        stmt = stmt.where(EventOutbox.org_id == org_uuid)
    rows = (await db.execute(stmt)).all()
    counts = {status: int(count) for status, count in rows}

    scope = [EventOutbox.org_id == org_uuid] if org_uuid is not None else []

    oldest_stmt = select(func.min(EventOutbox.occurred_at)).where(
        EventOutbox.status == _PENDING, *scope
    )
    oldest = _as_utc((await db.execute(oldest_stmt)).scalar_one_or_none())

    oldest_processing = _as_utc(
        (
            await db.execute(
                select(func.min(EventOutbox.claimed_at)).where(
                    EventOutbox.status == _PROCESSING, *scope
                )
            )
        ).scalar_one_or_none()
    )

    attempts_total = int(
        (
            await db.execute(
                select(func.coalesce(func.sum(EventOutbox.attempts), 0)).where(*scope)
            )
        ).scalar_one()
        or 0
    )
    retrying = int(
        (
            await db.execute(
                select(func.count())
                .select_from(EventOutbox)
                .where(
                    EventOutbox.status == _PENDING,
                    EventOutbox.attempts > 0,
                    EventOutbox.last_error.is_not(None),
                    *scope,
                )
            )
        ).scalar_one()
    )
    attempted_rows = int(
        (
            await db.execute(
                select(func.count())
                .select_from(EventOutbox)
                .where(EventOutbox.attempts > 0, *scope)
            )
        ).scalar_one()
    )

    latency_rows = (
        await db.execute(
            select(EventOutbox.claimed_at, EventOutbox.published_at)
            .where(
                EventOutbox.status == _PUBLISHED,
                EventOutbox.claimed_at.is_not(None),
                EventOutbox.published_at.is_not(None),
                *scope,
            )
            .order_by(EventOutbox.published_at.desc())
            .limit(max(1, min(latency_sample, 5000)))
        )
    ).all()
    latencies: list[float] = []
    for claimed_at, published_at in latency_rows:
        claimed_utc = _as_utc(claimed_at)
        published_utc = _as_utc(published_at)
        if claimed_utc is None or published_utc is None:
            continue
        delta = (published_utc - claimed_utc).total_seconds() * 1000.0
        if delta >= 0:
            latencies.append(delta)

    now = utcnow()
    return {
        "counts": counts,
        "pending": counts.get(_PENDING, 0),
        "processing": counts.get(_PROCESSING, 0),
        "published": counts.get(_PUBLISHED, 0),
        "failed": retrying,
        "dead_letter": counts.get(_DEAD_LETTER, 0),
        "attempts_total": attempts_total,
        "retry_attempts": max(0, attempts_total - attempted_rows),
        "oldest_pending_age_seconds": (
            round((now - oldest).total_seconds(), 3) if oldest else 0.0
        ),
        "oldest_processing_age_seconds": (
            round((now - oldest_processing).total_seconds(), 3)
            if oldest_processing
            else 0.0
        ),
        "processing_latency_ms": {
            "samples": len(latencies),
            "avg": round(sum(latencies) / len(latencies), 3) if latencies else 0.0,
            "max": round(max(latencies), 3) if latencies else 0.0,
        },
    }
