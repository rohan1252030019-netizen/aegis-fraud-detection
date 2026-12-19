"""AEGIS v3 event plane package."""
from __future__ import annotations

from app.events.envelope import (
    EVENT_REGISTRY,
    EventEnvelope,
    UnknownEventError,
    is_known_event,
)
from app.events.outbox import (
    ConsumeResult,
    consume_outbox,
    emit_event,
    enqueue_event,
    outbox_stats,
    rebuild_projection,
)
from app.events.policy import (
    BatchEventContext,
    deterministic_event_id,
)
from app.events.lifecycle import emit_monitoring_state_changed
from app.events.producers import (
    emit_ingestion_batch,
    emit_ingestion_completed,
    emit_scoring_batch_completed,
    emit_scoring_event_persisted,
    emit_transaction_ingested,
    ingestion_events_enabled,
    new_ingestion_context,
    scoring_events_enabled,
    transaction_events_enabled,
)

__all__ = [
    "EVENT_REGISTRY",
    "BatchEventContext",
    "ConsumeResult",
    "EventEnvelope",
    "UnknownEventError",
    "emit_monitoring_state_changed",
    "consume_outbox",
    "deterministic_event_id",
    "emit_event",
    "emit_ingestion_batch",
    "emit_ingestion_completed",
    "emit_scoring_batch_completed",
    "emit_scoring_event_persisted",
    "emit_transaction_ingested",
    "enqueue_event",
    "ingestion_events_enabled",
    "is_known_event",
    "new_ingestion_context",
    "outbox_stats",
    "rebuild_projection",
    "scoring_events_enabled",
    "transaction_events_enabled",
]
