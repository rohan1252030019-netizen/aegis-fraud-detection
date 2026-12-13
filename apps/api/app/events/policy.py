"""Bounded batch-event policy for high-volume producers.

The local ledger holds ~1.36M transactions. One outbox row per transaction would
amplify every ingestion by the row count, so ingestion emits a bounded number of
**batch** events plus one job-completion event, regardless of file size.

Policy, measured rather than assumed:

- one event per persisted batch (``INGESTION_BATCH_SIZE`` rows by default),
- at most ``EVENT_OUTBOX_MAX_EVENTS_PER_JOB`` batch events per job (default 100),
- exactly one ``ingestion.job.completed`` summary event per job,
- deterministic ids, so a retried producer or a replayed job inserts nothing new.

For a 1.36M-row file at a 1,000-row batch size that is 101 events instead of
1,360,000 — 0.0074% of the row count, and the cap keeps it bounded if the batch
size is lowered.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

# Namespace is stable forever: changing it would change every derived event id
# and break retry de-duplication across versions.
EVENT_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "https://aegis.local/events/v3")


def deterministic_event_id(*parts: str | int) -> str:
    """Derive a stable UUID-v5 event id from the producer's natural key."""
    return str(uuid.uuid5(EVENT_NAMESPACE, ":".join(str(part) for part in parts)))


@dataclass
class BatchEventContext:
    """One ingestion job's batch-event budget and counters.

    Mutable on purpose: a streaming CSV ingestion calls the persistence layer
    many times, and the cap must hold across all of those calls.
    """

    org_id: str
    job_id: str
    source: str
    actor_id: str | None = None
    filename: str | None = None
    correlation_id: str | None = None
    max_events: int = 100
    next_batch_index: int = 0
    emitted: int = 0
    suppressed: int = 0
    rows_seen: int = 0

    def take_batch(self, *, rows: int) -> int | None:
        """Register one persisted batch; return its index when it may emit."""
        index = self.next_batch_index
        self.next_batch_index += 1
        self.rows_seen += max(0, int(rows))
        if self.emitted >= max(0, int(self.max_events)):
            self.suppressed += 1
            return None
        self.emitted += 1
        return index

    @property
    def batches_total(self) -> int:
        return self.next_batch_index

    def event_id(self, kind: str, key: str | int) -> str:
        return deterministic_event_id(
            "ingestion", kind, self.org_id, self.job_id, key
        )


__all__ = [
    "BatchEventContext",
    "EVENT_NAMESPACE",
    "deterministic_event_id",
]
