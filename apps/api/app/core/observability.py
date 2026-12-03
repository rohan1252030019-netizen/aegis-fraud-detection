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
