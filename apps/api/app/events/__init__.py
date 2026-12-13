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

__all__ = [
    "EVENT_REGISTRY",
    "ConsumeResult",
    "EventEnvelope",
    "UnknownEventError",
    "consume_outbox",
    "emit_event",
    "enqueue_event",
    "is_known_event",
    "outbox_stats",
    "rebuild_projection",
]
