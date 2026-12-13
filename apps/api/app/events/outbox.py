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

from sqlalchemy import delete, func, or_, select, update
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
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "claimed": self.claimed,
            "published": self.published,
            "duplicates": self.duplicates,
            "dead_lettered": self.dead_lettered,
            "failed": self.failed,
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
            EventOutbox.status == _PENDING,
            (EventOutbox.status == _PROCESSING)
            & (EventOutbox.claimed_at < stale),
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
    org_uuid = uuid.UUID(envelope.org_id)
    row = (
        await db.execute(
            select(EventProjection).where(
                EventProjection.org_id == org_uuid,
                EventProjection.event_type == envelope.event_type,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        db.add(
            EventProjection(
                org_id=org_uuid,
                event_type=envelope.event_type,
                event_count=1,
                first_event_at=envelope.occurred_at,
                last_event_at=envelope.occurred_at,
            )
        )
        return
    row.event_count = (row.event_count or 0) + 1
    if row.first_event_at is None:
        row.first_event_at = envelope.occurred_at
    row.last_event_at = envelope.occurred_at


async def _apply_event(db: AsyncSession, envelope: EventEnvelope) -> bool:
    if not await _mark_processed(db, envelope):
        return False
    await _increment_projection(db, envelope)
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
) -> ConsumeResult:
    """Apply pending events at least once, at most once per projection."""
    result = ConsumeResult()
    async with session_factory() as db:
        claimed = await _claim_batch(
            db, limit=limit, lease_seconds=lease_seconds, org_id=org_id
        )
    result.claimed = len(claimed)

    for event_id in claimed:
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
                continue
            except Exception as exc:  # pragma: no cover - unexpected schema error
                row.status = _PENDING
                row.last_error = str(exc)[:4000]
                row.available_at = utcnow() + timedelta(seconds=30)
                await db.commit()
                result.failed += 1
                result.errors.append(str(exc))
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
                if row is not None:
                    row.status = _PENDING
                    row.last_error = str(exc)[:4000]
                    row.available_at = utcnow() + timedelta(
                        seconds=min(300, 5 * max(1, row.attempts))
                    )
                    await db.commit()
                result.failed += 1
                result.errors.append(str(exc))
                continue

            if applied:
                result.published += 1
            else:
                result.duplicates += 1

    return result


async def rebuild_projection(
    session_factory: Callable[[], AsyncSession], org_id: str, *, limit: int | None = None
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

    return {"replayed": replayed, "skipped": skipped}


async def outbox_stats(db: AsyncSession, *, org_id: str | None = None) -> dict[str, Any]:
    stmt = select(EventOutbox.status, func.count()).group_by(EventOutbox.status)
    if org_id is not None:
        stmt = stmt.where(EventOutbox.org_id == uuid.UUID(org_id))
    rows = (await db.execute(stmt)).all()
    counts = {status: int(count) for status, count in rows}

    oldest_stmt = select(func.min(EventOutbox.occurred_at)).where(
        EventOutbox.status == _PENDING
    )
    if org_id is not None:
        oldest_stmt = oldest_stmt.where(EventOutbox.org_id == uuid.UUID(org_id))
    oldest = (await db.execute(oldest_stmt)).scalar_one_or_none()
    oldest_utc = _as_utc(oldest)
    return {
        "counts": counts,
        "pending": counts.get(_PENDING, 0),
        "dead_letter": counts.get(_DEAD_LETTER, 0),
        "oldest_pending_age_seconds": (
            round((utcnow() - oldest_utc).total_seconds(), 3) if oldest_utc else 0.0
        ),
    }
