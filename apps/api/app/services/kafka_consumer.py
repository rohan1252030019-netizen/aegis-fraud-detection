"""Optional application-level Kafka consumer groups for AEGIS business events.

The transactional outbox + Celery consumer remains the default lightweight transport.
When ``KAFKA_CONSUMER_ENABLED=true`` this module can run a durable Kafka consumer
group (``aiokafka`` lazy import) that consumes validated event envelopes from the
versioned topic, validates tenant/headers/schema, and idempotently applies business
effects (authoritative Transaction/Account persistence plus optional Redis/Neo4j/
ClickHouse/monitoring/continuous ML projections).

Design guarantees:
* Manual offset commit only AFTER business processing or explicit dead-lettering;
  at-least-once delivery; exactly-once is not claimed.
* Every business effect is idempotent on natural keys / event ids / deterministic
  alert+job ids, so redelivery/rebalance/crash replay cannot create duplicate
  financial rows, features, alerts, graph edges or investigation jobs.
* Bounded retries then dead-letter (DB dead-letter when tenant exists + sanitized
  Kafka DLQ message with SHA-256 only; never raw payload or secrets). A DLQ publish
  failure prevents offset commit so the message is retried after restart.
* Rebalance listener and graceful shutdown stop; partition lag snapshot exposed for
  health/Prometheus metrics.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.envelope import EventEnvelope, UnknownEventError
from app.events.outbox import consume_outbox  # noqa: F401 - keep import surface explicit
from app.models.event import EventDeadLetter
from app.models.transaction import Transaction
from app.models.user import Organization
from app.services.ingestion import _accumulate, upsert_accounts

logger = logging.getLogger("aegis.kafka.consumer")

# Module-level last snapshot for /metrics and health without creating a consumer.
_last_lag: dict[str, Any] = {
    "lag_messages": 0,
    "partitions": {},
    "last_poll_at": None,
    "processed_total": 0,
    "dead_lettered_total": 0,
    "last_error_type": None,
}


class KafkaConsumerValidationError(ValueError):
    """A message failed envelope/header/tenant validation."""


def _utc() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _consumer_topic() -> str:
    return (settings.KAFKA_CONSUMER_TOPIC or settings.KAFKA_TOPIC_EVENTS).strip()


def _dlq_topic() -> str:
    return _consumer_topic() + (settings.KAFKA_CONSUMER_DEAD_LETTER_SUFFIX or ".dlq")


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw or b"").hexdigest()


def _parse_headers(raw_headers: Any) -> dict[str, str]:
    headers: dict[str, str] = {}
    for item in raw_headers or []:
        try:
            key, value = item
        except Exception:  # noqa: BLE001
            continue
        if isinstance(value, (bytes, bytearray)):
            text = bytes(value).decode("utf-8", errors="replace")
        else:
            text = str(value)
        headers[str(key)] = text[:256]
    return headers


def validate_kafka_record(record: Any) -> tuple[EventEnvelope, bytes]:
    """Parse/validate one Kafka record; returns envelope and raw bytes for hashing."""
    raw = getattr(record, "value", None)
    if isinstance(raw, (bytes, bytearray)):
        raw_bytes = bytes(raw)
    elif isinstance(raw, str):
        raw_bytes = raw.encode("utf-8")
    else:
        raise KafkaConsumerValidationError("message value must be bytes/string")
    try:
        body = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise KafkaConsumerValidationError("invalid JSON payload") from exc
    if not isinstance(body, dict):
        raise KafkaConsumerValidationError("envelope must be a JSON object")
    try:
        envelope = EventEnvelope.model_validate(body)
    except (ValidationError, ValueError, TypeError) as exc:
        raise KafkaConsumerValidationError("invalid event envelope") from exc
    try:
        envelope.validate_against_registry()
    except (UnknownEventError, ValueError, TypeError) as exc:
        error = KafkaConsumerValidationError("invalid event envelope/version")
        error.envelope = envelope  # type: ignore[attr-defined]
        raise error from exc
    headers = _parse_headers(getattr(record, "headers", None))
    expected = {
        "aegis-event-id": str(envelope.event_id),
        "aegis-org-id": str(envelope.org_id),
        "aegis-event-type": str(envelope.event_type),
        "aegis-event-version": str(envelope.event_version),
    }
    for key, value in expected.items():
        if headers.get(key) != value:
            error = KafkaConsumerValidationError(f"header mismatch: {key}")
            error.envelope = envelope  # type: ignore[attr-defined]
            raise error
    try:
        org_uuid = uuid.UUID(str(envelope.org_id))
    except (TypeError, ValueError) as exc:
        error = KafkaConsumerValidationError("org_id must be a UUID")
        error.envelope = envelope  # type: ignore[attr-defined]
        raise error from exc
    configured_org = (settings.KAFKA_CONSUMER_ORG_ID or "").strip()
    if configured_org and str(org_uuid) != configured_org:
        error = KafkaConsumerValidationError("tenant not allowed for this consumer")
        error.envelope = envelope  # type: ignore[attr-defined]
        raise error
    return envelope, raw_bytes


async def _persist_transaction_from_envelope(
    db: AsyncSession, org_uuid: uuid.UUID, envelope: EventEnvelope
) -> bool:
    """Insert authoritative Transaction/Account rows idempotently from an event."""
    payload = envelope.payload or {}
    tx_id = str(payload.get("transaction_id") or "").strip()
    if not tx_id:
        raise KafkaConsumerValidationError("transaction_id is required")
    existing = (
        await db.execute(
            select(Transaction.id).where(
                Transaction.org_id == org_uuid,
                Transaction.transaction_id == tx_id,
            )
        )
    ).first()
    if existing is not None:
        return False
    try:
        amount = Decimal(str(payload.get("amount")))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise KafkaConsumerValidationError("transaction amount must be numeric") from exc
    if not amount.is_finite():
        raise KafkaConsumerValidationError("transaction amount must be finite")
    occurred_raw = payload.get("occurred_at")
    if isinstance(occurred_raw, datetime):
        occurred = _as_utc(occurred_raw) or _utc()
    else:
        try:
            occurred = _as_utc(
                datetime.fromisoformat(str(occurred_raw).replace("Z", "+00:00"))
            ) or _utc()
        except (TypeError, ValueError):
            occurred = _as_utc(envelope.occurred_at) or _utc()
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
        value = payload.get(key)
        if value not in (None, ""):
            text = str(value).strip()
            if text and text.lower() not in {"nan", "none", "null"}:
                metadata[key] = text[:255]
    try:
        ja3_raw = payload.get("ja3_hash")
        ja3 = None
        if ja3_raw not in (None, ""):
            from ml.features.p0_signals import normalize_valid_ja3

            ja3 = normalize_valid_ja3(str(ja3_raw))
            if ja3:
                metadata["ja3_hash"] = ja3
    except Exception:  # noqa: BLE001 - optional telemetry
        ja3 = None
    sender = str(payload.get("sender_account_id") or "").strip()
    receiver = str(payload.get("receiver_account_id") or "").strip()
    if not sender or not receiver:
        raise KafkaConsumerValidationError("sender/receiver account are required")
    db.add(
        Transaction(
            org_id=org_uuid,
            transaction_id=tx_id,
            sender_account_id=sender,
            receiver_account_id=receiver,
            amount=amount,
            currency=str(payload.get("currency") or "INR")[:10],
            transaction_type=str(payload.get("transaction_type") or "TRANSFER")[:50],
            timestamp=occurred,
            ja3_hash=ja3 or None,
            metadata_json=metadata or None,
        )
    )
    activity: dict[str, dict[str, Any]] = {}
    _accumulate(activity, sender, amount, occurred, "sent")
    _accumulate(activity, receiver, amount, occurred, "received")
    await upsert_accounts(db, org_uuid, activity)
    return True


async def process_kafka_envelope(
    session_factory: Callable[[], AsyncSession], envelope: EventEnvelope
) -> dict[str, Any]:
    """Apply one validated Kafka envelope to business stores idempotently."""
    org_uuid = uuid.UUID(str(envelope.org_id))
    effects: list[str] = []
    async with session_factory() as db:
        org = (
            await db.execute(select(Organization.id).where(Organization.id == org_uuid))
        ).first()
        if org is None:
            raise KafkaConsumerValidationError("unknown tenant organization")
        if envelope.event_type == "transaction.ingested":
            created = await _persist_transaction_from_envelope(db, org_uuid, envelope)
            effects.append("transaction_created" if created else "transaction_duplicate")
            if settings.REDIS_FEATURES_ENABLED:
                from app.services.feature_store import apply_transaction_event_from_envelope

                result = await apply_transaction_event_from_envelope(envelope)
                effects.append(f"redis:{result.get('status') or result.get('reason')}")
            if settings.NEO4J_PROJECTION_ENABLED:
                from app.services.neo4j_graph import project_transaction_event_from_envelope

                result = await project_transaction_event_from_envelope(envelope)
                effects.append(f"neo4j:{result.get('projected')}")
            if settings.CLICKHOUSE_ENABLED:
                from app.services.clickhouse_analytics import project_event_to_clickhouse

                await project_event_to_clickhouse(envelope)
                effects.append("clickhouse")
            if settings.MULE_MONITORING_ENABLED:
                from app.services.mule_monitoring import record_monitoring_from_envelope

                await record_monitoring_from_envelope(db, envelope)
                effects.append("monitoring")
            if settings.CONTINUOUS_ML_ENABLED:
                from app.services.continuous_ml import score_transaction_event_from_envelope

                decision = await score_transaction_event_from_envelope(db, envelope)
                effects.append(f"ml:{decision.status if decision is not None else 'none'}")
        else:
            if settings.CLICKHOUSE_ENABLED:
                from app.services.clickhouse_analytics import project_event_to_clickhouse

                await project_event_to_clickhouse(envelope)
                effects.append("clickhouse")
            if settings.MULE_MONITORING_ENABLED:
                from app.services.mule_monitoring import record_monitoring_from_envelope

                await record_monitoring_from_envelope(db, envelope)
                effects.append("monitoring")
        await db.commit()
    return {
        "event_id": str(envelope.event_id),
        "event_type": envelope.event_type,
        "org_id": str(org_uuid),
        "effects": effects,
    }


async def _publish_dead_letter(
    *,
    envelope: EventEnvelope | None,
    record: Any,
    error_type: str,
    raw_bytes: bytes,
    producer: Any | None = None,
) -> dict[str, Any]:
    from app.services.kafka_transport import KafkaUnavailable, _get_producer

    payload = {
        "event_id": str(envelope.event_id) if envelope is not None else None,
        "event_type": str(envelope.event_type) if envelope is not None else None,
        "event_version": int(envelope.event_version) if envelope is not None else None,
        "org_id": str(envelope.org_id) if envelope is not None else None,
        "error_type": error_type[:64],
        "payload_sha256": _sha256_bytes(raw_bytes),
        "dead_lettered_at": _utc().isoformat(),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    key = str(envelope.org_id).encode("utf-8") if envelope is not None else b""
    topic = _dlq_topic()
    try:
        active = producer or await _get_producer()
        result = await asyncio.wait_for(
            active.send_and_wait(
                topic,
                value=raw,
                key=key,
                headers=[
                    ("aegis-dlq", b"1"),
                    ("aegis-error-type", error_type[:64].encode("utf-8")),
                ],
            ),
            timeout=max(0.1, float(settings.KAFKA_PUBLISH_TIMEOUT_SECONDS)),
        )
    except Exception as exc:  # noqa: BLE001
        raise KafkaUnavailable(f"DLQ publish failed: {type(exc).__name__}") from exc
    return {
        "topic": topic,
        "partition": getattr(result, "partition", None),
        "offset": getattr(result, "offset", None),
    }


async def _record_db_dead_letter(
    session_factory: Callable[[], AsyncSession],
    envelope: EventEnvelope | None,
    error_type: str,
    raw_bytes: bytes,
) -> None:
    if envelope is None:
        return
    try:
        org_uuid = uuid.UUID(str(envelope.org_id))
        event_uuid = uuid.UUID(str(envelope.event_id))
    except (TypeError, ValueError):
        return
    try:
        async with session_factory() as db:
            org = (
                await db.execute(select(Organization.id).where(Organization.id == org_uuid))
            ).first()
            if org is None:
                return
            db.add(
                EventDeadLetter(
                    event_id=event_uuid,
                    org_id=org_uuid,
                    event_type=str(envelope.event_type)[:96],
                    event_version=int(envelope.event_version or 0),
                    received_at=_utc(),
                    error=f"{error_type[:120]}",
                    payload_sha256=_sha256_bytes(raw_bytes),
                )
            )
            await db.commit()
    except Exception:  # noqa: BLE001 - best effort; Kafka DLQ still held
        logger.debug("Kafka consumer DB dead-letter write failed", exc_info=True)


class KafkaBusinessConsumer:
    """Durable consumer-group worker with manual commit and DLQ handling."""

    def __init__(
        self,
        session_factory: Callable[[], AsyncSession],
        *,
        topic: str | None = None,
        group_id: str | None = None,
        consumer_factory: Callable[..., Any] | None = None,
        producer: Any | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.topic = (topic or _consumer_topic()).strip()
        self.group_id = (group_id or settings.KAFKA_CONSUMER_GROUP_ID).strip()
        self._consumer_factory = consumer_factory
        self._consumer: Any | None = None
        self._producer = producer
        self._started = False
        self.rebalance_events = 0
        self.processed_total = 0
        self.dead_lettered_total = 0

    async def _default_consumer(self):
        from aiokafka import AIOKafkaConsumer

        return AIOKafkaConsumer(
            bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
            group_id=self.group_id,
            enable_auto_commit=False,
            auto_offset_reset=settings.KAFKA_CONSUMER_AUTO_OFFSET_RESET or "earliest",
            client_id=f"{settings.KAFKA_CLIENT_ID}-consumer",
            session_timeout_ms=10000,
            request_timeout_ms=max(5000, int(settings.KAFKA_PUBLISH_TIMEOUT_SECONDS * 1000)),
        )

    def _listener(self):
        consumer_self = self
        try:
            from aiokafka.abc import ConsumerRebalanceListener as _BaseListener
        except Exception:  # noqa: BLE001 - unit fakes without aiokafka
            class _BaseListener:  # type: ignore[no-redef]
                pass

        class _RebalanceListener(_BaseListener):
            async def on_partitions_revoked(self, revoked):  # noqa: D401
                consumer_self.rebalance_events += 1
                logger.info("Kafka consumer partitions revoked: %d", len(revoked or []))
                await asyncio.sleep(0)

            async def on_partitions_assigned(self, assigned):  # noqa: D401
                consumer_self.rebalance_events += 1
                logger.info("Kafka consumer partitions assigned: %d", len(assigned or []))
                await asyncio.sleep(0)

        return _RebalanceListener()

    async def start(self) -> None:
        if self._started:
            return
        if not settings.KAFKA_ENABLED and self._consumer_factory is None:
            # Still allow direct worker invocation for isolated tests; production
            # callers check kafka_consumer_status/feature flag before starting.
            pass
        if self._consumer_factory is not None:
            self._consumer = self._consumer_factory(
                topic=self.topic,
                group_id=self.group_id,
            )
        else:
            self._consumer = await self._default_consumer()
        subscribe = getattr(self._consumer, "subscribe", None)
        if subscribe is not None:
            try:
                result = subscribe([self.topic], listener=self._listener())
            except TypeError:
                result = subscribe([self.topic])
            if asyncio.iscoroutine(result):
                await result
        start = getattr(self._consumer, "start", None)
        if start is not None:
            result = start()
            if asyncio.iscoroutine(result):
                await result
        self._started = True

    async def stop(self) -> None:
        consumer = self._consumer
        self._consumer = None
        self._started = False
        if consumer is not None:
            stop = getattr(consumer, "stop", None)
            if stop is not None:
                try:
                    result = stop()
                    if asyncio.iscoroutine(result):
                        await result
                except Exception:  # noqa: BLE001
                    logger.debug("Kafka consumer stop failed", exc_info=True)

    async def _handle_record(self, record: Any) -> dict[str, Any]:
        raw_preview = getattr(record, "value", b"")
        raw_bytes = bytes(raw_preview) if isinstance(raw_preview, (bytes, bytearray)) else str(raw_preview).encode()
        envelope: EventEnvelope | None = None
        try:
            envelope, raw_bytes = validate_kafka_record(record)
        except KafkaConsumerValidationError as exc:
            error_type = "KafkaConsumerValidationError"
            await self._dead_letter(
                getattr(exc, "envelope", None), record, error_type, raw_bytes
            )
            return {"outcome": "DEAD_LETTERED", "error_type": error_type}
        except Exception as exc:  # noqa: BLE001
            error_type = type(exc).__name__
            await self._dead_letter(envelope, record, error_type, raw_bytes)
            return {"outcome": "DEAD_LETTERED", "error_type": error_type}

        attempts = max(1, int(settings.KAFKA_CONSUMER_MAX_ATTEMPTS))
        last_error = "UnknownError"
        for attempt in range(1, attempts + 1):
            try:
                result = await process_kafka_envelope(self.session_factory, envelope)
                self.processed_total += 1
                return {"outcome": "PROCESSED", "attempts": attempt, **result}
            except KafkaConsumerValidationError:
                last_error = "KafkaConsumerValidationError"
                # Non-retryable validation/tenant failure -> explicit dead letter.
                await self._dead_letter(envelope, record, last_error, raw_bytes)
                return {"outcome": "DEAD_LETTERED", "error_type": last_error}
            except Exception as exc:  # noqa: BLE001 - transient failure retry path
                last_error = type(exc).__name__
                if attempt < attempts:
                    await asyncio.sleep(
                        max(0.0, float(settings.KAFKA_CONSUMER_RETRY_BACKOFF_SECONDS))
                    )
                    continue
        await self._dead_letter(envelope, record, last_error, raw_bytes)
        return {"outcome": "DEAD_LETTERED", "error_type": last_error, "attempts": attempts}

    async def _dead_letter(
        self,
        envelope: EventEnvelope | None,
        record: Any,
        error_type: str,
        raw_bytes: bytes,
    ) -> None:
        await _record_db_dead_letter(
            self.session_factory, envelope, error_type, raw_bytes
        )
        await _publish_dead_letter(
            envelope=envelope,
            record=record,
            error_type=error_type,
            raw_bytes=raw_bytes,
            producer=self._producer,
        )
        self.dead_lettered_total += 1
        _last_lag["dead_lettered_total"] = int(_last_lag.get("dead_lettered_total") or 0) + 1
        _last_lag["last_error_type"] = error_type

    async def _commit(self, tp: Any, next_offset: int) -> None:
        if self._consumer is None:
            return
        commit = getattr(self._consumer, "commit", None)
        if commit is None:
            return
        result = commit({tp: next_offset})
        if asyncio.iscoroutine(result):
            await result

    async def _lag_snapshot(self) -> dict[str, Any]:
        consumer = self._consumer
        if consumer is None:
            return {"lag_messages": 0, "partitions": {}}
        assignment = getattr(consumer, "assignment", None)
        if assignment is None:
            return {"lag_messages": 0, "partitions": {}}
        try:
            assigned = assignment()
            if asyncio.iscoroutine(assigned):
                assigned = await assigned
            assigned = list(assigned or [])
            if not assigned:
                return {"lag_messages": 0, "partitions": {}}
            end_offsets = await consumer.end_offsets(assigned)
            total = 0
            detail: dict[str, int] = {}
            committed_fn = getattr(consumer, "committed", None)
            for tp in assigned:
                position = await consumer.position(tp)
                if asyncio.iscoroutine(position):
                    position = await position
                committed_offset = position
                if committed_fn is not None:
                    try:
                        committed_value = committed_fn(tp)
                        if asyncio.iscoroutine(committed_value):
                            committed_value = await committed_value
                        if committed_value is not None:
                            committed_offset = committed_value
                    except Exception:  # noqa: BLE001
                        committed_offset = position
                end = int((end_offsets or {}).get(tp, committed_offset or 0))
                lag = max(0, end - int(committed_offset or 0))
                name = f"{getattr(tp, 'topic', self.topic)}:{getattr(tp, 'partition', 0)}"
                detail[name] = lag
                total += lag
            return {"lag_messages": total, "partitions": detail}
        except Exception as exc:  # noqa: BLE001 - lag is diagnostic
            return {"lag_messages": 0, "partitions": {}, "error_type": type(exc).__name__}

    async def consume_once(
        self,
        *,
        max_messages: int | None = None,
        timeout_ms: int | None = None,
        stop_event: asyncio.Event | None = None,
    ) -> dict[str, Any]:
        """Poll once, process bounded messages, commit after each; return summary."""
        await self.start()
        if self._consumer is None:
            raise RuntimeError("Kafka consumer has not been started")
        limit = max(
            1,
            int(max_messages if max_messages is not None else settings.KAFKA_CONSUMER_MAX_MESSAGES),
        )
        timeout = max(
            1,
            int(timeout_ms if timeout_ms is not None else settings.KAFKA_CONSUMER_POLL_TIMEOUT_MS),
        )
        getmany = getattr(self._consumer, "getmany", None)
        if getmany is None:
            raise RuntimeError("consumer does not support getmany")
        try:
            batch = await getmany(timeout_ms=timeout, max_records=limit)
        except TypeError:
            batch = await getmany(timeout_ms=timeout)
        if asyncio.iscoroutine(batch):
            batch = await batch
        processed = dead_lettered = failed = 0
        handled = 0
        stopped_early = False
        for tp, messages in (batch or {}).items():
            for record in messages or []:
                if stop_event is not None and stop_event.is_set():
                    stopped_early = True
                    break
                if handled >= limit:
                    break
                handled += 1
                try:
                    outcome = await self._handle_record(record)
                except Exception as exc:  # noqa: BLE001 - DLQ failure leaves offset uncommitted
                    failed += 1
                    _last_lag["last_error_type"] = type(exc).__name__
                    logger.warning("Kafka consumer record handling failed before ack: %s", type(exc).__name__)
                    stopped_early = True
                    break
                if outcome.get("outcome") == "PROCESSED":
                    processed += 1
                else:
                    dead_lettered += 1
                try:
                    await self._commit(tp, int(getattr(record, "offset", 0)) + 1)
                except Exception as exc:  # noqa: BLE001 - do not claim ack
                    failed += 1
                    _last_lag["last_error_type"] = type(exc).__name__
                    stopped_early = True
                    break
            if stopped_early:
                break
        lag = await self._lag_snapshot()
        _last_lag.update(
            {
                "lag_messages": int(lag.get("lag_messages") or 0),
                "partitions": lag.get("partitions") or {},
                "last_poll_at": _utc().isoformat(),
                "processed_total": int(_last_lag.get("processed_total") or 0) + processed,
            }
        )
        return {
            "topic": self.topic,
            "group_id": self.group_id,
            "batch_messages": handled,
            "processed": processed,
            "dead_lettered": dead_lettered,
            "failed": failed,
            "stopped_early": stopped_early,
            "rebalance_events": self.rebalance_events,
            "lag_messages": int(lag.get("lag_messages") or 0),
            "lag_partitions": lag.get("partitions") or {},
        }

    async def run(self, stop_event: asyncio.Event | None = None) -> None:
        try:
            await self.start()
            while stop_event is None or not stop_event.is_set():
                summary = await self.consume_once(stop_event=stop_event)
                if (stop_event is not None and stop_event.is_set()) or (
                    summary["batch_messages"] == 0 and summary["stopped_early"]
                ):
                    break
                if summary["batch_messages"] == 0:
                    await asyncio.sleep(0.2)
        finally:
            await self.stop()


def kafka_consumer_status() -> dict[str, Any]:
    """Non-raising configuration + last lag snapshot for health/metrics."""
    enabled = bool(settings.KAFKA_CONSUMER_ENABLED)
    topic = _consumer_topic()
    return {
        "enabled": enabled,
        "status": "ENABLED" if enabled else "DISABLED",
        "topic": topic,
        "dead_letter_topic": _dlq_topic(),
        "group_id": settings.KAFKA_CONSUMER_GROUP_ID,
        "auto_offset_reset": settings.KAFKA_CONSUMER_AUTO_OFFSET_RESET,
        "max_attempts": int(settings.KAFKA_CONSUMER_MAX_ATTEMPTS),
        "tenant_restriction": bool((settings.KAFKA_CONSUMER_ORG_ID or "").strip()),
        "delivery_semantics": "at-least-once; manual commit after idempotent apply or DLQ",
        "lag_messages": int(_last_lag.get("lag_messages") or 0),
        "lag_partitions": dict(_last_lag.get("partitions") or {}),
        "last_poll_at": _last_lag.get("last_poll_at"),
        "processed_total": int(_last_lag.get("processed_total") or 0),
        "dead_lettered_total": int(_last_lag.get("dead_lettered_total") or 0),
        "last_error_type": _last_lag.get("last_error_type"),
    }


async def run_consumer_once(
    session_factory: Callable[[], AsyncSession],
    *,
    max_messages: int | None = None,
) -> dict[str, Any]:
    consumer = KafkaBusinessConsumer(session_factory)
    try:
        return await consumer.consume_once(max_messages=max_messages)
    finally:
        await consumer.stop()
