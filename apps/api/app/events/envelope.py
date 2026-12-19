"""Versioned event envelope shared by every AEGIS producer and consumer.

The envelope is the stable contract between the existing batch/replay gateway and
the optional streaming components. It is validated when an event is produced and
again when it is consumed: an unknown ``(event_type, event_version)`` pair is a
dead letter, never coerced into the current schema.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

EVENT_TYPE_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){1,2}$")
MAX_PAYLOAD_BYTES = 256 * 1024
MAX_STRING_LENGTH = 128
_FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "api_key",
        "apikey",
        "authorization",
        "access_token",
        "refresh_token",
        "private_key",
        "client_secret",
        "credentials",
    }
)

# v1 registry: required payload keys per (event_type, event_version).
# Additive payload fields are allowed; renames/removals require a new version.
EVENT_REGISTRY: dict[tuple[str, int], frozenset[str]] = {
    ("transaction.ingested", 1): frozenset(
        {
            "transaction_id",
            "sender_account_id",
            "receiver_account_id",
            "amount",
            "currency",
            "occurred_at",
            "source",
        }
    ),
    ("ingestion.batch.persisted", 1): frozenset(
        {
            "job_id",
            "batch_index",
            "rows_inserted",
            "rows_skipped_existing",
            "rows_skipped_duplicate_in_file",
            "source",
            "actor_id",
        }
    ),
    ("ingestion.job.completed", 1): frozenset(
        {
            "job_id",
            "transactions_inserted",
            "accounts_created",
            "accounts_analyzed",
            "batches_total",
            "events_emitted",
            "events_suppressed",
            "source",
            "actor_id",
        }
    ),
    ("scoring.event.persisted", 1): frozenset(
        {
            "scored_event_id",
            "dataset",
            "mode",
            "score",
            "risk_band",
            "model_name",
        }
    ),
    ("scoring.batch.completed", 1): frozenset(
        {
            "batch_key",
            "dataset",
            "row_count",
            "flagged_count",
            "model_name",
            "model_version",
        }
    ),
    ("alert.acknowledged", 1): frozenset(
        {"alert_id", "from_status", "to_status", "actor_id"}
    ),
    ("alert.resolved", 1): frozenset(
        {"alert_id", "from_status", "to_status", "actor_id"}
    ),
    ("alert.dismissed", 1): frozenset(
        {"alert_id", "from_status", "to_status", "actor_id"}
    ),
    ("alert.risk_updated", 1): frozenset(
        {"alert_id", "risk_score", "risk_level", "actor_id"}
    ),
    ("case.assigned", 1): frozenset(
        {"case_id", "assigned_to", "previous_assignee", "actor_id"}
    ),
    ("case.status_changed", 1): frozenset(
        {"case_id", "from_status", "to_status", "actor_id"}
    ),
    ("case.reopened", 1): frozenset(
        {"case_id", "from_status", "to_status", "actor_id"}
    ),
    ("case.decision_recorded", 1): frozenset(
        {"case_id", "decision", "from_status", "to_status", "actor_id"}
    ),
    ("investigation.requested", 1): frozenset(
        {"job_id", "case_id", "account_id", "execution_backend", "requested_by"}
    ),
    ("investigation.started", 1): frozenset(
        {"job_id", "case_id", "account_id", "attempt", "worker_id"}
    ),
    ("investigation.completed", 1): frozenset(
        {"job_id", "case_id", "account_id", "attempt", "elapsed_ms"}
    ),
    ("investigation.failed", 1): frozenset(
        {"job_id", "case_id", "account_id", "attempt", "failure_type"}
    ),
    ("investigation.cancelled", 1): frozenset(
        {"job_id", "case_id", "account_id", "reason"}
    ),
    ("investigation.interrupted", 1): frozenset(
        {"job_id", "case_id", "account_id", "reason", "recovery_action", "attempt"}
    ),
    ("transaction.scored", 1): frozenset(
        {"transaction_id", "dataset", "mode", "score", "risk_band", "model_name"}
    ),
    ("alert.raised", 1): frozenset(
        {"alert_id", "account_id", "severity", "risk_score", "source"}
    ),
    ("case.opened", 1): frozenset(
        {"case_id", "case_number", "account_ids", "opened_by", "priority"}
    ),
    ("case.evidence.added", 1): frozenset(
        {"case_id", "evidence_id", "kind", "summary", "verified"}
    ),
    ("investigation.state_changed", 1): frozenset(
        {"investigation_id", "case_id", "from_state", "to_state", "actor"}
    ),
    ("monitoring.state_changed", 1): frozenset(
        {
            "entity_type",
            "entity_id",
            "from_state",
            "to_state",
            "policy_id",
            "actor",
        }
    ),
    ("audit.event.appended", 1): frozenset(
        {"audit_event_id", "action", "entity_type", "outcome", "chain_seq"}
    ),
    ("projection.rebuild.requested", 1): frozenset(
        {"projection", "org_id", "requested_by"}
    ),
}


class UnknownEventError(ValueError):
    """Raised when a consumer receives a type/version it does not understand."""


def is_known_event(event_type: str, event_version: int) -> bool:
    return (event_type, int(event_version)) in EVENT_REGISTRY


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class EventEnvelope(BaseModel):
    """The only shape a state change may travel in."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    event_type: str
    event_version: int = 1
    occurred_at: datetime = Field(default_factory=_utc_now)
    org_id: str
    aggregate_type: str
    aggregate_id: str
    correlation_id: str | None = None
    causation_id: str | None = None
    producer: str = "aegis-api"
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("event_id")
    @classmethod
    def _validate_event_id(cls, value: str) -> str:
        try:
            return str(uuid.UUID(str(value)))
        except (TypeError, ValueError) as exc:
            raise ValueError("event_id must be a UUID string") from exc

    @field_validator("causation_id")
    @classmethod
    def _validate_causation(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return str(uuid.UUID(str(value)))
        except (TypeError, ValueError) as exc:
            raise ValueError("causation_id must be a UUID string") from exc

    @field_validator("event_type")
    @classmethod
    def _validate_event_type(cls, value: str) -> str:
        if not EVENT_TYPE_PATTERN.match(value or ""):
            raise ValueError(
                "event_type must look like 'entity.action' (lowercase, dot separated)"
            )
        return value

    @field_validator("event_version")
    @classmethod
    def _validate_version(cls, value: int) -> int:
        if int(value) < 1:
            raise ValueError("event_version must be >= 1")
        return int(value)

    @field_validator("occurred_at")
    @classmethod
    def _require_aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise ValueError("occurred_at must be timezone-aware")
        return value.astimezone(timezone.utc)

    @field_validator("org_id", "aggregate_type", "aggregate_id", "producer")
    @classmethod
    def _require_non_empty(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("field must not be empty")
        return text

    @field_validator("org_id")
    @classmethod
    def _validate_org_id(cls, value: str) -> str:
        text = (value or "").strip()
        if not text:
            raise ValueError("org_id must not be empty")
        try:
            return str(uuid.UUID(text))
        except (TypeError, ValueError) as exc:
            raise ValueError("org_id must be a UUID string") from exc

    @field_validator("payload")
    @classmethod
    def _validate_payload(cls, value: dict[str, Any]) -> dict[str, Any]:
        _reject_secret_keys(value, path="payload")
        try:
            encoded = json.dumps(value, sort_keys=True, default=str)
        except (TypeError, ValueError) as exc:
            raise ValueError("payload must be JSON serializable") from exc
        if len(encoded.encode("utf-8")) > MAX_PAYLOAD_BYTES:
            raise ValueError(f"payload exceeds {MAX_PAYLOAD_BYTES} bytes")
        return value

    def validate_against_registry(self) -> None:
        """Reject unknown versions and missing required fields (consumer-side)."""
        required = EVENT_REGISTRY.get((self.event_type, self.event_version))
        if required is None:
            raise UnknownEventError(
                f"Unknown event_version {self.event_version} for {self.event_type}"
            )
        missing = sorted(key for key in required if key not in self.payload)
        if missing:
            raise UnknownEventError(
                f"{self.event_type} v{self.event_version} payload missing {missing}"
            )

    @property
    def event_uuid(self) -> uuid.UUID:
        return uuid.UUID(self.event_id)

    def payload_sha256(self) -> str:
        canonical = json.dumps(self.payload, sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _reject_secret_keys(value: Any, *, path: str, depth: int = 0) -> None:
    if depth > 8:
        raise ValueError("payload nesting is too deep")
    if isinstance(value, dict):
        for key, nested in value.items():
            if str(key).strip().lower() in _FORBIDDEN_PAYLOAD_KEYS:
                raise ValueError(f"payload contains a secret-bearing key at {path}.{key}")
            _reject_secret_keys(nested, path=f"{path}.{key}", depth=depth + 1)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _reject_secret_keys(item, path=f"{path}[{index}]", depth=depth + 1)


__all__ = [
    "EVENT_REGISTRY",
    "EventEnvelope",
    "MAX_PAYLOAD_BYTES",
    "UnknownEventError",
    "is_known_event",
]
