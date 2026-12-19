"""AEGIS - Structured logging, correlation ID context & Prometheus metrics."""
from __future__ import annotations

from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

correlation_id_ctx: ContextVar[str | None] = ContextVar("aegis_correlation_id", default=None)

HTTP_REQUESTS_TOTAL = Counter(
    "aegis_http_requests_total",
    "Total HTTP requests served by AEGIS API",
    ["method", "path", "status_code"],
)
HTTP_REQUEST_LATENCY_SECONDS = Histogram(
    "aegis_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)
HTTP_ERRORS_TOTAL = Counter(
    "aegis_http_errors_total",
    "Total HTTP 4xx/5xx error responses",
    ["status_code", "path"],
)
DB_CONNECTED_GAUGE = Gauge(
    "aegis_database_connected",
    "1 when primary database health check succeeds, 0 otherwise",
)
QUEUE_DEPTH_GAUGE = Gauge(
    "aegis_investigation_queue_depth",
    "Count of investigation jobs grouped by lifecycle status",
    ["status"],
)
ACTIVE_LEASES_GAUGE = Gauge(
    "aegis_worker_active_leases",
    "Active leased distributed investigation jobs",
)
OUTBOX_PENDING_GAUGE = Gauge(
    "aegis_job_outbox_pending",
    "Pending outbox records awaiting broker dispatch",
)
AUDIT_VERIFY_FAILURES_TOTAL = Counter(
    "aegis_audit_verify_failures_total",
    "Count of broken audit chain detections during verification",
)
# Phase 9 event-plane / derived-store observability gauges. All are computed
# from live SQL/status reads inside /metrics; optional stores report 0/available=0
# when disabled or unreachable rather than stale values.
EVENT_INGEST_RATE_PER_MINUTE_GAUGE = Gauge(
    "aegis_event_ingest_rate_per_minute",
    "Outbox events created in the last 60 seconds (all tenants)",
)
EVENT_OUTBOX_PENDING_GAUGE = Gauge(
    "aegis_event_outbox_pending",
    "Event outbox rows in PENDING state (all tenants)",
)
EVENT_OUTBOX_FAILED_GAUGE = Gauge(
    "aegis_event_outbox_failed",
    "Event outbox rows retrying after a failed apply (all tenants)",
)
EVENT_OUTBOX_DEAD_LETTER_GAUGE = Gauge(
    "aegis_event_outbox_dead_letter",
    "Event outbox rows in DEAD_LETTER state (all tenants)",
)
EVENT_CONSUMER_LAG_SECONDS_GAUGE = Gauge(
    "aegis_event_consumer_lag_seconds",
    "Age of the oldest pending event outbox row in seconds",
)
EVENT_ERROR_RATE_GAUGE = Gauge(
    "aegis_event_error_rate",
    "Ratio of retrying or dead-lettered outbox events to all outbox events",
)
FEATURE_STORE_AVAILABLE_GAUGE = Gauge(
    "aegis_feature_store_available",
    "1 when the Redis feature store is OPERATIONAL or DEGRADED, else 0",
)
FEATURE_STORE_FRESH_KEYS_GAUGE = Gauge(
    "aegis_feature_store_fresh_entities",
    "Sampled Redis feature entity keys inside the freshness window",
)
FEATURE_STORE_STALE_KEYS_GAUGE = Gauge(
    "aegis_feature_store_stale_entities",
    "Sampled Redis feature entity keys older than the freshness window",
)
FEATURE_STORE_FRESHNESS_AGE_SECONDS_GAUGE = Gauge(
    "aegis_feature_store_max_freshness_age_seconds",
    "Maximum sampled Redis feature freshness age in seconds",
)
FEATURE_STORE_EVENT_LAG_SECONDS_GAUGE = Gauge(
    "aegis_feature_store_max_event_lag_seconds",
    "Maximum sampled Redis feature event lag in seconds",
)
NEO4J_AVAILABLE_GAUGE = Gauge(
    "aegis_neo4j_available",
    "1 when the Neo4j projection is OPERATIONAL or DEGRADED, else 0",
)
NEO4J_PROJECTION_LAG_SECONDS_GAUGE = Gauge(
    "aegis_neo4j_projection_lag_seconds",
    "Latest projected transaction lag in Neo4j in seconds",
)
NEO4J_PROJECTED_TRANSACTIONS_GAUGE = Gauge(
    "aegis_neo4j_projected_transactions",
    "Transaction nodes currently projected in Neo4j (all tenants)",
)
CLICKHOUSE_AVAILABLE_GAUGE = Gauge(
    "aegis_clickhouse_available",
    "1 when the ClickHouse analytics projection is OPERATIONAL, else 0",
)
KAFKA_CONSUMER_LAG_GAUGE = Gauge(
    "aegis_kafka_consumer_lag_messages",
    "Last observed Kafka application consumer-group lag in messages",
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": correlation_id_ctx.get(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_structured_logging(log_format: str = "json") -> None:
    root = logging.getLogger()
    if getattr(root, "_aegis_logging_configured", False):
        return
    handler = logging.StreamHandler()
    if (log_format or "json").lower() == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
        )
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    root._aegis_logging_configured = True


def render_prometheus_metrics() -> tuple[bytes, str]:
    return generate_latest(), CONTENT_TYPE_LATEST
