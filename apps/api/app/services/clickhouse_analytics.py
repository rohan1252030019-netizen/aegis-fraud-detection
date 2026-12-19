"""Phase 5 ClickHouse analytics projection.

This module is an **optional, flag-gated projection** of the SQL outbox event
plane. It never becomes the source of truth: PostgreSQL/SQLite keeps the
authoritative events, alerts, cases and transactions.

Design
------
* HTTP interface (port 8123 by default) via ``httpx``; no ClickHouse Python
  package is required, so the light laptop profile stays dependency-free.
* Two append-only ``ReplacingMergeTree`` tables:
  ``aegis_events`` keyed by ``(org_id, event_type, occurred_at, event_id)`` and
  ``aegis_scores`` keyed by ``(org_id, dataset, occurred_at, score_id)``.
  Queries use ``FINAL`` so redelivered rows never change aggregates.
* The projection filters already-present ids **before** each insert, so
  replay/backfill is idempotent even before a ClickHouse background merge runs.
* Reads are separately gated by ``CLICKHOUSE_READS_ENABLED`` and fail closed
  with :class:`ClickHouseUnavailable`; API routes translate that to HTTP 503
  instead of returning empty charts that look like zero activity.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.envelope import EventEnvelope

logger = logging.getLogger(__name__)

EVENTS_TABLE = "aegis_events"
SCORES_TABLE = "aegis_scores"
_DB_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

_schema_ready: set[str] = set()
_MAX_INSERT_ROWS = 5000
_BACKFILL_BATCH = 500


class ClickHouseUnavailable(RuntimeError):
    """ClickHouse is disabled, unreachable, or the analytics schema is absent."""


def clickhouse_enabled() -> bool:
    return bool(settings.CLICKHOUSE_ENABLED)


def clickhouse_reads_enabled() -> bool:
    return bool(settings.CLICKHOUSE_ENABLED and settings.CLICKHOUSE_READS_ENABLED)


def _database() -> str:
    name = (settings.CLICKHOUSE_DATABASE or "").strip()
    if not _DB_RE.match(name):
        raise ClickHouseUnavailable("CLICKHOUSE_DATABASE must be a simple identifier")
    return name


def _redacted_url() -> str:
    raw = (settings.CLICKHOUSE_URL or "").strip()
    if "@" not in raw:
        return raw
    # Never echo credentials embedded in a URL. Split on the authority section.
    scheme, _, rest = raw.partition("://")
    if not rest:
        return "***"
    authority, _, path = rest.partition("/")
    host = authority.rsplit("@", 1)[-1]
    return f"{scheme}://***@{host}" + (f"/{path}" if path else "")


def _sql_str(value: Any) -> str:
    """Escape a value for a single-quoted ClickHouse SQL string literal."""
    text = "" if value is None else str(value)
    return "'" + text.replace("\\", "\\\\").replace("'", "''") + "'"


def _safe_org(org_id: Any) -> str:
    text = str(org_id)
    try:
        return str(uuid.UUID(text))
    except (TypeError, ValueError) as exc:
        raise ClickHouseUnavailable("org_id must be a UUID") from exc


class ClickHouseHTTPBackend:
    """Minimal ClickHouse HTTP client using ``query``/``insert`` semantics."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        database: str | None = None,
        user: str | None = None,
        password: str | None = None,
        timeout: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or settings.CLICKHOUSE_URL).rstrip("/")
        self.database = database or _database()
        self._auth = (
            (user if user is not None else settings.CLICKHOUSE_USER),
            (password if password is not None else settings.CLICKHOUSE_PASSWORD),
        )
        self.timeout = float(
            timeout if timeout is not None else settings.CLICKHOUSE_TIMEOUT_SECONDS
        )
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        auth = self._auth if self._auth[0] else None
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=self.timeout,
            auth=auth,
            transport=self._transport,
        )

    async def command(self, sql: str) -> str:
        async with self._client() as client:
            response = await client.post(
                "/",
                params={"database": self.database},
                content=sql.encode("utf-8"),
                headers={"Content-Type": "text/plain; charset=utf-8"},
            )
            response.raise_for_status()
            return response.text

    async def query(self, sql: str) -> list[dict[str, Any]]:
        statement = sql.rstrip().rstrip(";")
        if "FORMAT " not in statement.upper():
            statement = f"{statement} FORMAT JSONEachRow"
        raw = await self.command(statement)
        rows: list[dict[str, Any]] = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                rows.append(parsed)
        return rows

    async def insert(self, table: str, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        name = table if _DB_RE.match(table) else ""
        if not name:
            raise ClickHouseUnavailable("invalid ClickHouse table name")
        body = "\n".join(
            json.dumps(row, separators=(",", ":"), default=str) for row in rows
        )
        async with self._client() as client:
            response = await client.post(
                "/",
                params={
                    "database": self.database,
                    "query": f"INSERT INTO {name} FORMAT JSONEachRow",
                },
                content=body.encode("utf-8"),
                headers={"Content-Type": "text/plain; charset=utf-8"},
            )
            response.raise_for_status()


_backend_override: Any | None = None


def set_backend_for_tests(backend: Any | None) -> None:
    """Test hook: pass a fake backend or ``None`` to restore the HTTP client."""
    global _backend_override
    _backend_override = backend
    _schema_ready.clear()


def _get_backend() -> ClickHouseHTTPBackend:
    if _backend_override is not None:
        return _backend_override
    return ClickHouseHTTPBackend()


def _events_ddl(database: str) -> str:
    return f"""
CREATE TABLE IF NOT EXISTS {database}.{EVENTS_TABLE} (
    org_id String,
    event_id String,
    event_type LowCardinality(String),
    event_version UInt16,
    aggregate_type LowCardinality(String),
    aggregate_id String,
    occurred_at DateTime64(3, 'UTC'),
    producer LowCardinality(String),
    correlation_id String,
    causation_id String,
    payload_json String,
    ingested_at DateTime64(3, 'UTC') DEFAULT now64(3)
) ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(occurred_at)
ORDER BY (org_id, event_type, occurred_at, event_id)
""".strip()


def _scores_ddl(database: str) -> str:
    return f"""
CREATE TABLE IF NOT EXISTS {database}.{SCORES_TABLE} (
    org_id String,
    score_id String,
    event_id String,
    transaction_id String,
    account_id String,
    dataset LowCardinality(String),
    mode LowCardinality(String),
    score Float64,
    risk_band LowCardinality(String),
    model_name LowCardinality(String),
    occurred_at DateTime64(3, 'UTC'),
    ingested_at DateTime64(3, 'UTC') DEFAULT now64(3)
) ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(occurred_at)
ORDER BY (org_id, dataset, occurred_at, score_id)
""".strip()


async def ensure_schema(backend: Any | None = None) -> dict[str, Any]:
    if not clickhouse_enabled():
        raise ClickHouseUnavailable("CLICKHOUSE_ENABLED is off")
    client = backend or _get_backend()
    database = _database()
    cache_key = f"{getattr(client, 'base_url', 'fake')}:{database}"
    if cache_key not in _schema_ready:
        try:
            await client.command(f"CREATE DATABASE IF NOT EXISTS {database}")
            await client.command(_events_ddl(database))
            await client.command(_scores_ddl(database))
        except ClickHouseUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - surface a stable, safe reason
            raise ClickHouseUnavailable(
                f"ClickHouse schema setup failed: {type(exc).__name__}"
            ) from exc
        _schema_ready.add(cache_key)
    return {"database": database, "tables": [EVENTS_TABLE, SCORES_TABLE]}


async def clickhouse_status() -> dict[str, Any]:
    """Never-raising status block for ``/system/pipeline-health``."""
    status: dict[str, Any] = {
        "status": "DISABLED",
        "enabled": bool(settings.CLICKHOUSE_ENABLED),
        "reads_enabled": bool(settings.CLICKHOUSE_READS_ENABLED),
        "available": False,
        "database": settings.CLICKHOUSE_DATABASE,
        "url": _redacted_url(),
        "tables": [],
        "reason": None,
    }
    if not settings.CLICKHOUSE_ENABLED:
        status["reason"] = "disabled"
        return status
    try:
        database = _database()
        client = _get_backend()
        await client.query("SELECT 1 AS ok")
        rows = await client.query(
            "SELECT name FROM system.tables "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
            f"WHERE database = {_sql_str(database)} "
            f"AND name IN ({_sql_str(EVENTS_TABLE)}, {_sql_str(SCORES_TABLE)})"
        )
        tables = sorted(str(row.get("name")) for row in rows)
        status["tables"] = tables
        status["available"] = True
        if len(tables) == 2:
            status["status"] = "OPERATIONAL"
        else:
            status["status"] = "DEGRADED"
            status["reason"] = "analytics tables missing; run schema/backfill"
    except ClickHouseUnavailable as exc:
        status["reason"] = str(exc)
        status["status"] = "UNAVAILABLE"
    except Exception as exc:  # noqa: BLE001 - health must never crash
        status["reason"] = f"ClickHouse query failed: {type(exc).__name__}"
        status["status"] = "UNAVAILABLE"
    return status


async def require_clickhouse_reads() -> None:
    if not settings.CLICKHOUSE_ENABLED:
        raise ClickHouseUnavailable("CLICKHOUSE_ENABLED is off")
    if not settings.CLICKHOUSE_READS_ENABLED:
        raise ClickHouseUnavailable("CLICKHOUSE_READS_ENABLED is off")


def _ingested_at() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def event_row(envelope: EventEnvelope) -> dict[str, Any]:
    return {
        "org_id": str(envelope.org_id),
        "event_id": str(envelope.event_id),
        "event_type": envelope.event_type,
        "event_version": int(envelope.event_version),
        "aggregate_type": envelope.aggregate_type,
        "aggregate_id": envelope.aggregate_id,
        "occurred_at": envelope.occurred_at.astimezone(timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S.%f"
        )[:-3],
        "producer": envelope.producer,
        "correlation_id": envelope.correlation_id or "",
        "causation_id": envelope.causation_id or "",
        "payload_json": json.dumps(
            envelope.payload, sort_keys=True, separators=(",", ":"), default=str
        ),
        "ingested_at": _ingested_at(),
    }


def _score_row_from_envelope(envelope: EventEnvelope) -> dict[str, Any] | None:
    if envelope.event_type not in {"scoring.event.persisted", "transaction.scored"}:
        return None
    payload = envelope.payload
    raw_score = payload.get("score")
    try:
        score = float(raw_score)
    except (TypeError, ValueError):
        return None
    dataset = str(payload.get("dataset") or "unknown")[:64]
    score_id = hashlib.sha256(
        f"{envelope.org_id}|{envelope.event_id}|{dataset}".encode("utf-8")
    ).hexdigest()[:32]
    transaction_id = str(
        payload.get("transaction_id") or payload.get("scored_event_id") or ""
    )
    return {
        "org_id": str(envelope.org_id),
        "score_id": score_id,
        "event_id": str(envelope.event_id),
        "transaction_id": transaction_id,
        "account_id": str(payload.get("account_id") or payload.get("sender_account_id") or ""),
        "dataset": dataset,
        "mode": str(payload.get("mode") or "realtime")[:32],
        "score": score,
        "risk_band": str(payload.get("risk_band") or "UNKNOWN")[:32],
        "model_name": str(payload.get("model_name") or "unknown")[:128],
        "occurred_at": envelope.occurred_at.astimezone(timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S.%f"
        )[:-3],
        "ingested_at": _ingested_at(),
    }


async def _existing_ids(
    client: Any, table: str, id_column: str, org_id: str, ids: list[str]
) -> set[str]:
    if not ids:
        return set()
    quoted = ", ".join(_sql_str(value) for value in ids)
    rows = await client.query(
        f"SELECT DISTINCT {id_column} AS id FROM {table} FINAL "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        f"WHERE org_id = {_sql_str(org_id)} AND {id_column} IN ({quoted})"
    )
    return {str(row.get("id")) for row in rows if row.get("id") is not None}


async def project_envelopes(
    envelopes: Iterable[EventEnvelope],
    *,
    backend: Any | None = None,
) -> dict[str, Any]:
    """Idempotently append envelopes and any score rows to ClickHouse."""
    if not clickhouse_enabled():
        return {"projected": False, "reason": "disabled"}
    items = list(envelopes)
    if not items:
        return {"projected": 0, "events_inserted": 0, "scores_inserted": 0, "skipped": 0}
    client = backend or _get_backend()
    await ensure_schema(client)

    by_org: dict[str, list[EventEnvelope]] = {}
    for envelope in items:
        envelope.validate_against_registry()
        org = _safe_org(envelope.org_id)
        by_org.setdefault(org, []).append(envelope)

    events_inserted = 0
    scores_inserted = 0
    skipped = 0
    for org, group in by_org.items():
        all_rows = [event_row(env) for env in group]
        all_scores = [
            row
            for row in (_score_row_from_envelope(env) for env in group)
            if row is not None
        ]
        for offset in range(0, len(all_rows), _MAX_INSERT_ROWS):
            chunk = all_rows[offset : offset + _MAX_INSERT_ROWS]
            existing = await _existing_ids(
                client,
                EVENTS_TABLE,
                "event_id",
                org,
                [str(row["event_id"]) for row in chunk],
            )
            fresh = [row for row in chunk if str(row["event_id"]) not in existing]
            skipped += len(chunk) - len(fresh)
            if fresh:
                await client.insert(EVENTS_TABLE, fresh)
                events_inserted += len(fresh)
        for offset in range(0, len(all_scores), _MAX_INSERT_ROWS):
            chunk_scores = all_scores[offset : offset + _MAX_INSERT_ROWS]
            existing_scores = await _existing_ids(
                client,
                SCORES_TABLE,
                "score_id",
                org,
                [str(row["score_id"]) for row in chunk_scores],
            )
            fresh_scores = [
                row
                for row in chunk_scores
                if str(row["score_id"]) not in existing_scores
            ]
            if fresh_scores:
                await client.insert(SCORES_TABLE, fresh_scores)
                scores_inserted += len(fresh_scores)

    return {
        "projected": events_inserted,
        "events_inserted": events_inserted,
        "scores_inserted": scores_inserted,
        "skipped": skipped,
    }


async def project_event_to_clickhouse(envelope: EventEnvelope) -> dict[str, Any]:
    """Outbox-consumer hook: append one validated event to the analytics store."""
    return await project_envelopes([envelope])


async def _read_rows(sql: str, backend: Any | None = None) -> list[dict[str, Any]]:
    await require_clickhouse_reads()
    client = backend or _get_backend()
    await ensure_schema(client)
    try:
        return await client.query(sql)
    except ClickHouseUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ClickHouseUnavailable(
            f"ClickHouse query failed: {type(exc).__name__}"
        ) from exc


async def list_event_ids_for_org(
    org_id: Any,
    *,
    backend: Any | None = None,
    limit: int = 5000,
) -> dict[str, Any]:
    """Return bounded distinct projected event ids for one tenant.

    Used by reconciliation tooling only; requires ClickHouse reads to be enabled
    and never raises a backend exception other than :class:`ClickHouseUnavailable`.
    """
    org = _safe_org(org_id)
    cap = max(1, min(int(limit), 50_000))
    rows = await _read_rows(
        "SELECT DISTINCT event_id "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        f"FROM {EVENTS_TABLE} FINAL "
        f"WHERE org_id = {_sql_str(org)} "
        "ORDER BY event_id ASC "
        f"LIMIT {cap + 1}",
        backend,
    )
    ids = [str(row.get("event_id")) for row in rows if row.get("event_id")]
    return {
        "event_ids": ids[:cap],
        "truncated": len(ids) > cap,
    }


async def daily_event_counts(
    org_id: Any,
    *,
    days: int = 30,
    backend: Any | None = None,
) -> list[dict[str, Any]]:
    org = _safe_org(org_id)
    window = max(1, min(int(days), 365))
    rows = await _read_rows(
        "SELECT toString(toDate(occurred_at)) AS day, event_type, count() AS event_count "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        f"FROM {EVENTS_TABLE} FINAL "
        f"WHERE org_id = {_sql_str(org)} "
        f"AND occurred_at >= now() - INTERVAL {window} DAY "
        "GROUP BY day, event_type ORDER BY day ASC, event_type ASC",
        backend,
    )
    return [
        {
            "day": str(row.get("day")),
            "event_type": str(row.get("event_type")),
            "event_count": int(row.get("event_count") or 0),
        }
        for row in rows
    ]


async def score_band_summary(
    org_id: Any,
    *,
    days: int = 30,
    backend: Any | None = None,
) -> list[dict[str, Any]]:
    org = _safe_org(org_id)
    window = max(1, min(int(days), 365))
    rows = await _read_rows(
        "SELECT risk_band, count() AS score_count, avg(score) AS avg_score "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        f"FROM {SCORES_TABLE} FINAL "
        f"WHERE org_id = {_sql_str(org)} "
        f"AND occurred_at >= now() - INTERVAL {window} DAY "
        "GROUP BY risk_band ORDER BY risk_band ASC",
        backend,
    )
    return [
        {
            "risk_band": str(row.get("risk_band")),
            "score_count": int(row.get("score_count") or 0),
            "avg_score": round(float(row.get("avg_score") or 0.0), 4),
        }
        for row in rows
    ]


_ALERT_FUNNEL_TYPES = (
    "alert.raised",
    "alert.acknowledged",
    "alert.resolved",
    "alert.dismissed",
    "case.opened",
)


async def alert_funnel(
    org_id: Any,
    *,
    days: int = 30,
    backend: Any | None = None,
) -> list[dict[str, Any]]:
    org = _safe_org(org_id)
    window = max(1, min(int(days), 365))
    allowed = ", ".join(_sql_str(value) for value in _ALERT_FUNNEL_TYPES)
    rows = await _read_rows(
        "SELECT event_type, count() AS event_count "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        f"FROM {EVENTS_TABLE} FINAL "
        f"WHERE org_id = {_sql_str(org)} "
        f"AND occurred_at >= now() - INTERVAL {window} DAY "
        f"AND event_type IN ({allowed}) "
        "GROUP BY event_type ORDER BY event_type ASC",
        backend,
    )
    return [
        {"event_type": str(row.get("event_type")), "event_count": int(row.get("event_count") or 0)}
        for row in rows
    ]


_MAX_ANALYTICS_ROWS = 5000
_ALERT_TREND_TYPES = (
    "alert.raised",
    "alert.acknowledged",
    "alert.resolved",
    "alert.dismissed",
    "alert.risk_updated",
)
_INVESTIGATION_TYPES = (
    "investigation.requested",
    "investigation.started",
    "investigation.completed",
    "investigation.failed",
    "investigation.cancelled",
    "investigation.interrupted",
    "investigation.state_changed",
    "case.opened",
    "case.status_changed",
    "case.assigned",
    "case.decision_recorded",
)


async def transaction_throughput(
    org_id: Any,
    *,
    days: int = 30,
    backend: Any | None = None,
) -> list[dict[str, Any]]:
    org = _safe_org(org_id)
    window = max(1, min(int(days), 365))
    rows = await _read_rows(
        "SELECT toString(toStartOfHour(occurred_at)) AS bucket, "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        "count() AS tx_count, "
        "sum(JSONExtractFloat(payload_json, 'amount')) AS total_amount "
        f"FROM {EVENTS_TABLE} FINAL "
        f"WHERE org_id = {_sql_str(org)} "
        f"AND occurred_at >= now() - INTERVAL {window} DAY "
        "AND event_type = 'transaction.ingested' "
        "GROUP BY bucket ORDER BY bucket ASC "
        f"LIMIT {_MAX_ANALYTICS_ROWS}",
        backend,
    )
    return [
        {
            "bucket": str(row.get("bucket")),
            "tx_count": int(row.get("tx_count") or 0),
            "total_amount": round(float(row.get("total_amount") or 0.0), 4),
        }
        for row in rows
    ]


async def transaction_volume(
    org_id: Any,
    *,
    days: int = 30,
    backend: Any | None = None,
) -> list[dict[str, Any]]:
    org = _safe_org(org_id)
    window = max(1, min(int(days), 365))
    rows = await _read_rows(
        "SELECT toString(toDate(occurred_at)) AS day, "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        "count() AS tx_count, "
        "sum(JSONExtractFloat(payload_json, 'amount')) AS total_amount, "
        "avg(JSONExtractFloat(payload_json, 'amount')) AS avg_amount "
        f"FROM {EVENTS_TABLE} FINAL "
        f"WHERE org_id = {_sql_str(org)} "
        f"AND occurred_at >= now() - INTERVAL {window} DAY "
        "AND event_type = 'transaction.ingested' "
        "GROUP BY day ORDER BY day ASC "
        f"LIMIT {_MAX_ANALYTICS_ROWS}",
        backend,
    )
    return [
        {
            "day": str(row.get("day")),
            "tx_count": int(row.get("tx_count") or 0),
            "total_amount": round(float(row.get("total_amount") or 0.0), 4),
            "avg_amount": round(float(row.get("avg_amount") or 0.0), 4),
        }
        for row in rows
    ]


async def account_risk_distribution(
    org_id: Any,
    *,
    days: int = 30,
    backend: Any | None = None,
) -> list[dict[str, Any]]:
    org = _safe_org(org_id)
    window = max(1, min(int(days), 365))
    rows = await _read_rows(
        "SELECT risk_band, uniqExact(account_id) AS account_count, "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        "count() AS score_count, avg(score) AS avg_score "
        f"FROM {SCORES_TABLE} FINAL "
        f"WHERE org_id = {_sql_str(org)} "
        f"AND occurred_at >= now() - INTERVAL {window} DAY "
        "GROUP BY risk_band ORDER BY risk_band ASC "
        f"LIMIT {_MAX_ANALYTICS_ROWS}",
        backend,
    )
    return [
        {
            "risk_band": str(row.get("risk_band")),
            "account_count": int(row.get("account_count") or 0),
            "score_count": int(row.get("score_count") or 0),
            "avg_score": round(float(row.get("avg_score") or 0.0), 4),
        }
        for row in rows
    ]


async def alert_trends(
    org_id: Any,
    *,
    days: int = 30,
    backend: Any | None = None,
) -> list[dict[str, Any]]:
    org = _safe_org(org_id)
    window = max(1, min(int(days), 365))
    allowed = ", ".join(_sql_str(value) for value in _ALERT_TREND_TYPES)
    rows = await _read_rows(
        "SELECT toString(toDate(occurred_at)) AS day, event_type, count() AS event_count "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        f"FROM {EVENTS_TABLE} FINAL "
        f"WHERE org_id = {_sql_str(org)} "
        f"AND occurred_at >= now() - INTERVAL {window} DAY "
        f"AND event_type IN ({allowed}) "
        "GROUP BY day, event_type ORDER BY day ASC, event_type ASC "
        f"LIMIT {_MAX_ANALYTICS_ROWS}",
        backend,
    )
    return [
        {
            "day": str(row.get("day")),
            "event_type": str(row.get("event_type")),
            "event_count": int(row.get("event_count") or 0),
        }
        for row in rows
    ]


async def investigation_statistics(
    org_id: Any,
    *,
    days: int = 30,
    backend: Any | None = None,
) -> list[dict[str, Any]]:
    org = _safe_org(org_id)
    window = max(1, min(int(days), 365))
    allowed = ", ".join(_sql_str(value) for value in _INVESTIGATION_TYPES)
    rows = await _read_rows(
        "SELECT event_type, count() AS event_count "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        f"FROM {EVENTS_TABLE} FINAL "
        f"WHERE org_id = {_sql_str(org)} "
        f"AND occurred_at >= now() - INTERVAL {window} DAY "
        f"AND event_type IN ({allowed}) "
        "GROUP BY event_type ORDER BY event_type ASC "
        f"LIMIT {_MAX_ANALYTICS_ROWS}",
        backend,
    )
    return [
        {
            "event_type": str(row.get("event_type")),
            "event_count": int(row.get("event_count") or 0),
        }
        for row in rows
    ]


async def projection_health(
    org_id: Any,
    *,
    backend: Any | None = None,
) -> dict[str, Any]:
    org = _safe_org(org_id)
    event_rows = await _read_rows(
        "SELECT count() AS event_count, "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        "countIf(event_type = 'transaction.ingested') AS transaction_events, "
        "max(occurred_at) AS latest_occurred_at, "
        "max(ingested_at) AS latest_ingested_at, "
        "dateDiff('second', max(ingested_at), now()) AS lag_seconds "
        f"FROM {EVENTS_TABLE} FINAL "
        f"WHERE org_id = {_sql_str(org)} "
        "LIMIT 1",
        backend,
    )
    score_rows = await _read_rows(
        f"SELECT count() AS score_rows FROM {SCORES_TABLE} FINAL "  # noqa: S608  # nosec B608 - identifiers are constants; org_id is UUID-normalized; days int-clamped
        f"WHERE org_id = {_sql_str(org)} LIMIT 1",
        backend,
    )
    data = event_rows[0] if event_rows else {}
    score_data = score_rows[0] if score_rows else {}
    event_count = int(data.get("event_count") or 0)
    lag_raw = data.get("lag_seconds")
    lag_seconds = max(0, int(lag_raw)) if lag_raw is not None else None
    status = "EMPTY" if event_count == 0 else "OPERATIONAL"
    if event_count and lag_seconds is not None and lag_seconds > 3600:
        status = "DEGRADED"
    return {
        "org_id": org,
        "status": status,
        "event_count": event_count,
        "transaction_events": int(data.get("transaction_events") or 0),
        "score_rows": int(score_data.get("score_rows") or 0),
        "latest_occurred_at": str(data.get("latest_occurred_at")) if data.get("latest_occurred_at") else None,
        "latest_ingested_at": str(data.get("latest_ingested_at")) if data.get("latest_ingested_at") else None,
        "projection_lag_seconds": lag_seconds,
        "row_limit": _MAX_ANALYTICS_ROWS,
    }


async def backfill_outbox_events(
    session_factory: Callable[[], AsyncSession],
    *,
    org_id: Any | None = None,
    batch_size: int = _BACKFILL_BATCH,
    limit: int | None = None,
    backend: Any | None = None,
    actor_id: str | None = None,
) -> dict[str, Any]:
    """Replay committed SQL outbox rows into ClickHouse in bounded pages.

    The cursor is ``(occurred_at, event_id)`` and no checkpoint table is
    required: replaying the same row is filtered by ``event_id``. Tenant scope
    is applied when ``org_id`` is provided and rows retain their own org id.
    """
    if not clickhouse_enabled():
        raise ClickHouseUnavailable("CLICKHOUSE_ENABLED is off")
    from app.events.outbox import envelope_from_row
    from app.models.event import EventOutbox

    page_size = max(1, int(batch_size))
    remaining = int(limit) if limit is not None and int(limit) > 0 else None
    org_text = _safe_org(org_id) if org_id is not None else None
    client = backend or _get_backend()
    await ensure_schema(client)

    scanned = 0
    inserted = 0
    scores_inserted = 0
    skipped = 0
    pages = 0
    cursor_ts: datetime | None = None
    cursor_id: Any = None

    while True:
        take = page_size if remaining is None else min(page_size, remaining)
        if take <= 0:
            break
        async with session_factory() as db:
            stmt = select(EventOutbox)
            if org_text is not None:
                stmt = stmt.where(EventOutbox.org_id == uuid.UUID(org_text))
            if cursor_ts is not None and cursor_id is not None:
                from sqlalchemy import tuple_

                stmt = stmt.where(
                    tuple_(EventOutbox.occurred_at, EventOutbox.event_id)
                    > (cursor_ts, cursor_id)
                )
            stmt = stmt.order_by(
                EventOutbox.occurred_at.asc(), EventOutbox.event_id.asc()
            ).limit(take)
            rows = list((await db.execute(stmt)).scalars().all())
        if not rows:
            break
        pages += 1
        envelopes = [envelope_from_row(row) for row in rows]
        result = await project_envelopes(envelopes, backend=client)
        scanned += len(rows)
        inserted += int(result.get("events_inserted") or 0)
        scores_inserted += int(result.get("scores_inserted") or 0)
        skipped += int(result.get("skipped") or 0)
        if remaining is not None:
            remaining -= len(rows)
        last = rows[-1]
        cursor_ts = last.occurred_at
        cursor_id = last.event_id
        if len(rows) < take:
            break

    # Phase 8: replay/backfill is an audited administrative action. Auditing
    # after the replay keeps the audit row out of the scanned cursor.
    if org_text is not None:
        from app.services.audit_log import append_event

        async with session_factory() as audit_db:
            await append_event(
                audit_db,
                org_id=org_text,
                actor_id=actor_id or "system",
                action="ANALYTICS_BACKFILL_REPLAYED",
                entity_type="CLICKHOUSE_ANALYTICS",
                entity_id=str(org_text),
                payload={
                    "events_scanned": scanned,
                    "events_inserted": inserted,
                    "scores_inserted": scores_inserted,
                    "skipped_existing": skipped,
                    "pages": pages,
                    "batch_size": page_size,
                },
                description=(
                    f"Replayed {scanned} SQL outbox events into ClickHouse "
                    f"analytics for tenant {org_text}."
                ),
            )
            await audit_db.commit()

    return {
        "org_id": org_text,
        "events_scanned": scanned,
        "events_inserted": inserted,
        "scores_inserted": scores_inserted,
        "skipped_existing": skipped,
        "pages": pages,
        "batch_size": page_size,
    }
