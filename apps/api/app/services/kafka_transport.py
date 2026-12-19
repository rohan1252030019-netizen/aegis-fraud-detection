"""Optional Kafka event sink for the AEGIS outbox (Phase 7 streaming profile).

The transactional outbox remains the authoritative transport. When
``KAFKA_ENABLED=true`` is explicitly configured, the outbox consumer also
publishes each validated envelope to a versioned topic after idempotent apply.
The ``aiokafka`` package is imported lazily so the base laptop profile has no
new mandatory dependency. Publication failures propagate to the consumer,
which retries with backoff; no event is silently reported as delivered.
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import logging
from typing import Any

from app.core.config import settings

logger = logging.getLogger("aegis.kafka")

_producer: Any = None
_producer_lock: asyncio.Lock | None = None
_producer_loop_id: int | None = None


class KafkaUnavailable(RuntimeError):
    """Kafka is enabled but the client dependency or broker is unavailable."""


def aiokafka_available() -> bool:
    return importlib.util.find_spec("aiokafka") is not None


def _headers(envelope: Any) -> list[tuple[str, bytes]]:
    return [
        ("aegis-event-id", str(envelope.event_id).encode("utf-8")),
        ("aegis-org-id", str(envelope.org_id).encode("utf-8")),
        ("aegis-event-type", str(envelope.event_type).encode("utf-8")),
        ("aegis-event-version", str(envelope.event_version).encode("utf-8")),
    ]


def envelope_to_kafka_bytes(envelope: Any) -> bytes:
    payload = envelope.model_dump(mode="json")
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _reset_if_loop_changed() -> None:
    global _producer, _producer_lock, _producer_loop_id
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        loop_id = None
    if _producer_loop_id != loop_id:
        _producer = None
        _producer_lock = None
        _producer_loop_id = loop_id


async def _get_producer():
    global _producer, _producer_lock
    _reset_if_loop_changed()
    if not aiokafka_available():
        raise KafkaUnavailable("aiokafka package is not installed")
    if _producer_lock is None:
        _producer_lock = asyncio.Lock()
    async with _producer_lock:
        if _producer is not None:
            return _producer
        try:
            from aiokafka import AIOKafkaProducer  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001
            raise KafkaUnavailable(f"aiokafka import failed: {type(exc).__name__}") from exc
        timeout_ms = max(100, int(float(settings.KAFKA_PUBLISH_TIMEOUT_SECONDS) * 1000))
        producer = AIOKafkaProducer(
            bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
            client_id=settings.KAFKA_CLIENT_ID,
            acks="all",
            enable_idempotence=True,
            request_timeout_ms=timeout_ms,
        )
        try:
            await asyncio.wait_for(
                producer.start(), timeout=max(0.1, float(settings.KAFKA_PUBLISH_TIMEOUT_SECONDS))
            )
        except Exception as exc:  # noqa: BLE001
            try:
                await producer.stop()
            except Exception:  # noqa: BLE001
                pass
            raise KafkaUnavailable(
                f"Kafka broker connection failed: {type(exc).__name__}"
            ) from exc
        _producer = producer
        return producer


async def close_producer() -> None:
    global _producer, _producer_lock
    producer = _producer
    _producer = None
    if producer is not None:
        try:
            await producer.stop()
        except Exception:  # noqa: BLE001
            logger.debug("Kafka producer stop failed", exc_info=True)


async def publish_envelope(envelope: Any, *, producer: Any | None = None) -> dict[str, Any]:
    """Publish one envelope; raises KafkaUnavailable or broker errors."""
    active = producer or await _get_producer()
    topic = settings.KAFKA_TOPIC_EVENTS
    try:
        result = await asyncio.wait_for(
            active.send_and_wait(
                topic,
                value=envelope_to_kafka_bytes(envelope),
                key=str(envelope.org_id).encode("utf-8"),
                headers=_headers(envelope),
            ),
            timeout=max(0.1, float(settings.KAFKA_PUBLISH_TIMEOUT_SECONDS)),
        )
    except Exception as exc:  # noqa: BLE001
        raise KafkaUnavailable(f"Kafka publish failed: {type(exc).__name__}") from exc
    return {
        "topic": topic,
        "partition": getattr(result, "partition", None),
        "offset": getattr(result, "offset", None),
        "event_id": str(envelope.event_id),
    }


async def kafka_status(*, probe: bool = False) -> dict[str, Any]:
    enabled = bool(settings.KAFKA_ENABLED)
    dependency = aiokafka_available()
    try:
        from app.services.kafka_consumer import kafka_consumer_status

        consumer_block = kafka_consumer_status()
    except Exception:  # noqa: BLE001 - health must not crash
        consumer_block = {"enabled": bool(settings.KAFKA_CONSUMER_ENABLED), "status": "UNAVAILABLE"}
    base: dict[str, Any] = {
        "enabled": enabled,
        "dependency_installed": dependency,
        "topic": settings.KAFKA_TOPIC_EVENTS,
        "bootstrap_servers": settings.KAFKA_BOOTSTRAP_SERVERS,
        "delivery_semantics": "at-least-once (outbox retries); idempotent producer enabled",
        "role": "optional sink; outbox remains authoritative",
        "consumer": consumer_block,
    }
    if not enabled:
        return {**base, "status": "DISABLED", "reason": "KAFKA_ENABLED=false"}
    if not dependency:
        return {**base, "status": "UNAVAILABLE", "reason": "aiokafka_not_installed"}
    if not probe:
        return {**base, "status": "CONFIGURED", "reason": "broker_not_probed"}
    try:
        producer = await _get_producer()
        partitions = producer.partitions_for(settings.KAFKA_TOPIC_EVENTS)
        if inspect.isawaitable(partitions):
            partitions = await partitions
        return {
            **base,
            "status": "CONNECTED",
            "topic_partitions_known": len(partitions) if partitions is not None else None,
        }
    except Exception as exc:  # noqa: BLE001
        return {**base, "status": "UNAVAILABLE", "reason": type(exc).__name__}
