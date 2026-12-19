"""Phase 4 Neo4j durable account/device/beneficiary graph projection.

The graph is a **derived, disposable projection** of ``transaction.ingested``
events (and the snapshot backfill): the SQL ``transactions`` table remains the
source of truth and the existing in-process ``FinancialGraphEngine`` remains the
default detector. Neo4j is only consulted when both
``NEO4J_PROJECTION_ENABLED`` and ``NEO4J_GRAPH_READS_ENABLED`` are true.

Projection rules
----------------
* Every node and relationship stores ``org_id``. Keys are namespaced
  ``{org_id}|{Label}|{quoted_id}`` and constrained unique, so the same account id
  in two tenants is two nodes and every read/query filters on one tenant.
* Accounts, devices, beneficiaries and transactions are materialised:
  ``(:Account)-[:SENT]->(:Transaction)-[:RECEIVED_BY]->(:Account)``,
  ``(:Transaction)-[:TO_BENEFICIARY]->(:Beneficiary)``,
  ``(:Account)-[:HAS_BENEFICIARY]->(:Beneficiary)``,
  ``(:Account)-[:USES_DEVICE]->(:Device)`` and one
  ``(:Account)-[:TRANSFERRED_TO {transaction_id}]->(:Account)`` edge per
  transaction for degree/cycle queries.
* Writes use idempotent ``MERGE`` on tenant-scoped natural keys
  (``transaction_id``, ``account_id``, ``device_id``, ``beneficiary_id``) with
  no incrementing counters, so redelivery, ``rebuild_projection`` replay and a
  repeated snapshot backfill produce the same graph.
* A Neo4j failure propagates from the projection (so the outbox consumer rolls
  back ``event_processed`` and retries); read helpers catch connection failures
  at the API boundary and the endpoint falls back to the in-process detector.
"""
from __future__ import annotations

import asyncio
import logging
import time
import urllib.parse
import uuid
import weakref
from datetime import datetime, timezone
from typing import Any, Callable
from decimal import Decimal, InvalidOperation

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.envelope import EventEnvelope
from app.events.policy import deterministic_event_id

logger = logging.getLogger(__name__)

PROJECTION_SCHEMA_VERSION = 2
FAN_IN_MIN_IN = 4
FAN_IN_MAX_OUT = 2
FAN_OUT_MIN_OUT = 4
FAN_OUT_MAX_IN = 2
CONDUIT_MIN_IN = 3
CONDUIT_MIN_OUT = 3
CYCLE_MIN_LENGTH = 2
CYCLE_MAX_LENGTH = 5
CYCLE_MAX_PER_ACCOUNT = 3

_EMPTY_DEVICE_VALUES = frozenset({"", "nan", "none", "null", "unknown"})

# Unique constraints use a single canonical ``key`` property because composite
# uniqueness constraints differ across Neo4j editions; tenant indexes support
# the tenant-scoped reads.
SCHEMA_STATEMENTS: tuple[str, ...] = (
    "CREATE CONSTRAINT aegis_account_key IF NOT EXISTS "
    "FOR (n:Account) REQUIRE n.key IS UNIQUE",
    "CREATE CONSTRAINT aegis_device_key IF NOT EXISTS "
    "FOR (n:Device) REQUIRE n.key IS UNIQUE",
    "CREATE CONSTRAINT aegis_beneficiary_key IF NOT EXISTS "
    "FOR (n:Beneficiary) REQUIRE n.key IS UNIQUE",
    "CREATE CONSTRAINT aegis_transaction_key IF NOT EXISTS "
    "FOR (n:Transaction) REQUIRE n.key IS UNIQUE",
    "CREATE INDEX aegis_account_org IF NOT EXISTS "
    "FOR (n:Account) ON (n.org_id)",
    "CREATE INDEX aegis_device_org IF NOT EXISTS "
    "FOR (n:Device) ON (n.org_id)",
    "CREATE INDEX aegis_beneficiary_org IF NOT EXISTS "
    "FOR (n:Beneficiary) ON (n.org_id)",
    "CREATE INDEX aegis_transaction_org IF NOT EXISTS "
    "FOR (n:Transaction) ON (n.org_id)",
    "CREATE INDEX aegis_checkpoint_org IF NOT EXISTS "
    "FOR (n:ProjectionCheckpoint) ON (n.org_id)",
    "CREATE INDEX aegis_transaction_org_occurred IF NOT EXISTS "
    "FOR (n:Transaction) ON (n.org_id, n.occurred_ms)",
)

_PROJECT_TRANSACTION_CYPHER = """
MERGE (s:Account {key: $sender_key})
ON CREATE SET
  s.org_id = $org_id,
  s.account_id = $sender_id,
  s.schema_version = $schema_version,
  s.first_seen_ms = $occurred_ms,
  s.last_seen_ms = $occurred_ms,
  s.last_event_id = $event_id
ON MATCH SET
  s.first_seen_ms = CASE
    WHEN $occurred_ms < coalesce(s.first_seen_ms, $occurred_ms)
    THEN $occurred_ms ELSE s.first_seen_ms END,
  s.last_seen_ms = CASE
    WHEN $occurred_ms > coalesce(s.last_seen_ms, $occurred_ms)
    THEN $occurred_ms ELSE s.last_seen_ms END,
  s.last_event_id = $event_id
MERGE (r:Account {key: $receiver_key})
ON CREATE SET
  r.org_id = $org_id,
  r.account_id = $receiver_id,
  r.schema_version = $schema_version,
  r.first_seen_ms = $occurred_ms,
  r.last_seen_ms = $occurred_ms,
  r.last_event_id = $event_id
ON MATCH SET
  r.first_seen_ms = CASE
    WHEN $occurred_ms < coalesce(r.first_seen_ms, $occurred_ms)
    THEN $occurred_ms ELSE r.first_seen_ms END,
  r.last_seen_ms = CASE
    WHEN $occurred_ms > coalesce(r.last_seen_ms, $occurred_ms)
    THEN $occurred_ms ELSE r.last_seen_ms END,
  r.last_event_id = $event_id
MERGE (b:Beneficiary {key: $beneficiary_key})
ON CREATE SET
  b.org_id = $org_id,
  b.beneficiary_id = $beneficiary_id,
  b.account_id = $receiver_id,
  b.schema_version = $schema_version,
  b.first_seen_ms = $occurred_ms,
  b.last_seen_ms = $occurred_ms,
  b.last_event_id = $event_id
ON MATCH SET
  b.first_seen_ms = CASE
    WHEN $occurred_ms < coalesce(b.first_seen_ms, $occurred_ms)
    THEN $occurred_ms ELSE b.first_seen_ms END,
  b.last_seen_ms = CASE
    WHEN $occurred_ms > coalesce(b.last_seen_ms, $occurred_ms)
    THEN $occurred_ms ELSE b.last_seen_ms END,
  b.last_event_id = $event_id
MERGE (tx:Transaction {key: $transaction_key})
ON CREATE SET
  tx.org_id = $org_id,
  tx.transaction_id = $transaction_id,
  tx.schema_version = $schema_version,
  tx.first_event_id = $event_id
SET
  tx.event_id = $event_id,
  tx.sender_account_id = $sender_id,
  tx.receiver_account_id = $receiver_id,
  tx.beneficiary_id = $beneficiary_id,
  tx.amount = $amount,
  tx.currency = $currency,
  tx.occurred_ms = $occurred_ms,
  tx.transaction_type = $transaction_type,
  tx.channel = $channel,
  tx.source = $source
MERGE (s)-[sent:SENT {org_id: $org_id, transaction_id: $transaction_id}]->(tx)
SET sent.event_id = $event_id, sent.amount = $amount, sent.occurred_ms = $occurred_ms
MERGE (tx)-[recv:RECEIVED_BY {org_id: $org_id, transaction_id: $transaction_id}]->(r)
SET recv.event_id = $event_id
MERGE (tx)-[tob:TO_BENEFICIARY {org_id: $org_id, transaction_id: $transaction_id}]->(b)
SET tob.event_id = $event_id
MERGE (s)-[hb:HAS_BENEFICIARY {org_id: $org_id, beneficiary_id: $beneficiary_id}]->(b)
SET hb.last_event_id = $event_id
MERGE (s)-[edge:TRANSFERRED_TO {org_id: $org_id, transaction_id: $transaction_id}]->(r)
SET edge.event_id = $event_id, edge.amount = $amount, edge.occurred_ms = $occurred_ms
WITH s, tx, $device_id AS device_id, $device_key AS device_key
FOREACH (_ IN CASE WHEN device_id IS NULL THEN [] ELSE [1] END |
  MERGE (d:Device {key: device_key})
  ON CREATE SET
    d.org_id = $org_id,
    d.device_id = device_id,
    d.schema_version = $schema_version,
    d.first_seen_ms = $occurred_ms,
    d.last_seen_ms = $occurred_ms,
    d.last_event_id = $event_id
  ON MATCH SET
    d.first_seen_ms = CASE
      WHEN $occurred_ms < coalesce(d.first_seen_ms, $occurred_ms)
      THEN $occurred_ms ELSE d.first_seen_ms END,
    d.last_seen_ms = CASE
      WHEN $occurred_ms > coalesce(d.last_seen_ms, $occurred_ms)
      THEN $occurred_ms ELSE d.last_seen_ms END,
    d.last_event_id = $event_id
  MERGE (s)-[uses:USES_DEVICE {org_id: $org_id, device_id: device_id}]->(d)
  SET uses.last_event_id = $event_id
)
RETURN tx.transaction_id AS transaction_id, tx.event_id AS event_id
"""

_FAN_IN_CYPHER = """
MATCH (a:Account {org_id: $org_id})
OPTIONAL MATCH (s:Account {org_id: $org_id})-[:SENT]->(t:Transaction {org_id: $org_id})
  -[:RECEIVED_BY]->(a)
WITH a, count(DISTINCT s) AS in_degree
OPTIONAL MATCH (a)-[:SENT]->(o:Transaction {org_id: $org_id})
  -[:RECEIVED_BY]->(r:Account {org_id: $org_id})
WITH a, in_degree, count(DISTINCT r) AS out_degree
WHERE in_degree >= $min_in AND out_degree <= $max_out
RETURN a.account_id AS account_id, in_degree, out_degree
ORDER BY account_id ASC
"""

_FAN_OUT_CYPHER = """
MATCH (a:Account {org_id: $org_id})
OPTIONAL MATCH (a)-[:SENT]->(o:Transaction {org_id: $org_id})
  -[:RECEIVED_BY]->(r:Account {org_id: $org_id})
WITH a, count(DISTINCT r) AS out_degree
OPTIONAL MATCH (s:Account {org_id: $org_id})-[:SENT]->(t:Transaction {org_id: $org_id})
  -[:RECEIVED_BY]->(a)
WITH a, out_degree, count(DISTINCT s) AS in_degree
WHERE out_degree >= $min_out AND in_degree <= $max_in
RETURN a.account_id AS account_id, in_degree, out_degree
ORDER BY account_id ASC
"""

_ACCOUNT_DEGREES_CYPHER = """
MATCH (a:Account {org_id: $org_id, account_id: $account_id})
OPTIONAL MATCH (s:Account {org_id: $org_id})-[:SENT]->(t:Transaction {org_id: $org_id})
  -[:RECEIVED_BY]->(a)
WITH a, count(DISTINCT s) AS in_degree
OPTIONAL MATCH (a)-[:SENT]->(o:Transaction {org_id: $org_id})
  -[:RECEIVED_BY]->(r:Account {org_id: $org_id})
RETURN a.account_id AS account_id, in_degree, count(DISTINCT r) AS out_degree
"""

_CYCLES_CYPHER = """
MATCH (a:Account {org_id: $org_id})
WHERE $account_id IS NULL OR a.account_id = $account_id
MATCH p = (a)-[rels:TRANSFERRED_TO*2..5]->(a)
WHERE all(rel IN rels WHERE rel.org_id = $org_id
          AND ($since_ms IS NULL OR rel.occurred_ms >= $since_ms)
          AND ($until_ms IS NULL OR rel.occurred_ms <= $until_ms))
  AND all(node IN nodes(p) WHERE node.org_id = $org_id)
  AND size(rels) >= $min_hops AND size(rels) <= $max_hops
WITH a, nodes(p) AS path_nodes, length(p) AS hops
WITH a, path_nodes, hops, path_nodes[0..size(path_nodes) - 1] AS open_path
WHERE all(i IN range(0, size(open_path) - 1) WHERE
        NOT open_path[i] IN open_path[i + 1..])
RETURN DISTINCT a.account_id AS account_id,
       [node IN open_path | node.account_id] AS account_path,
       hops
ORDER BY account_id ASC, hops ASC, account_path ASC
"""

_CHECKPOINT_CYPHER = """
MERGE (c:ProjectionCheckpoint {key: $checkpoint_key})
ON CREATE SET
  c.org_id = $org_id,
  c.projection = 'neo4j_graph',
  c.schema_version = $schema_version,
  c.first_occurred_ms = $occurred_ms,
  c.last_occurred_ms = $occurred_ms,
  c.last_event_occurred_ms = $occurred_ms,
  c.last_event_id = $event_id,
  c.updated_at_ms = $updated_at_ms,
  c.corrections = 0
ON MATCH SET
  c.first_occurred_ms = CASE
    WHEN $occurred_ms < coalesce(c.first_occurred_ms, $occurred_ms)
    THEN $occurred_ms ELSE c.first_occurred_ms END,
  c.last_occurred_ms = CASE
    WHEN $occurred_ms > coalesce(c.last_occurred_ms, $occurred_ms)
    THEN $occurred_ms ELSE c.last_occurred_ms END,
  c.last_event_occurred_ms = CASE
    WHEN $occurred_ms >= coalesce(c.last_event_occurred_ms, $occurred_ms)
    THEN $occurred_ms ELSE c.last_event_occurred_ms END,
  c.last_event_id = CASE
    WHEN $occurred_ms >= coalesce(c.last_event_occurred_ms, $occurred_ms)
    THEN $event_id ELSE c.last_event_id END,
  c.schema_version = $schema_version,
  c.updated_at_ms = $updated_at_ms
RETURN c.last_occurred_ms AS last_occurred_ms, c.updated_at_ms AS updated_at_ms
"""

_DELETE_TRANSACTION_CYPHER = """
MATCH (t:Transaction {org_id: $org_id, transaction_id: $transaction_id})
DETACH DELETE t
RETURN count(t) AS deleted
"""

_CHECKPOINT_READ_CYPHER = """
MATCH (c:ProjectionCheckpoint {key: $checkpoint_key})
RETURN c.schema_version AS schema_version,
       c.first_occurred_ms AS first_occurred_ms,
       c.last_occurred_ms AS last_occurred_ms,
       c.last_event_occurred_ms AS last_event_occurred_ms,
       c.last_event_id AS last_event_id,
       c.updated_at_ms AS updated_at_ms,
       c.corrections AS corrections
"""

_MARK_CORRECTION_CYPHER = """
MERGE (c:ProjectionCheckpoint {key: $checkpoint_key})
ON CREATE SET
  c.org_id = $org_id,
  c.projection = 'neo4j_graph',
  c.schema_version = $schema_version,
  c.corrections = 1,
  c.updated_at_ms = $updated_at_ms
ON MATCH SET
  c.corrections = coalesce(c.corrections, 0) + 1,
  c.updated_at_ms = $updated_at_ms
RETURN c.corrections AS corrections
"""

_ACCOUNT_SUBGRAPH_CYPHER = """
MATCH (t:Transaction {org_id: $org_id})
WHERE (t.sender_account_id = $account_id
   OR t.receiver_account_id = $account_id)
  AND ($since_ms IS NULL OR t.occurred_ms >= $since_ms)
  AND ($until_ms IS NULL OR t.occurred_ms <= $until_ms)
RETURN t.transaction_id AS transaction_id,
       t.sender_account_id AS source,
       t.receiver_account_id AS target,
       t.amount AS amount,
       t.occurred_ms AS occurred_ms
ORDER BY t.occurred_ms DESC, t.transaction_id ASC
LIMIT $limit
"""

_CLEAR_TENANT_CYPHER = """
MATCH (n {org_id: $org_id})
WITH collect(n) AS nodes
FOREACH (node IN nodes | DETACH DELETE node)
RETURN size(nodes) AS deleted_nodes
"""


class GraphStoreUnavailable(RuntimeError):
    """Neo4j is disabled, the driver is missing, or the server is unreachable."""


# Driver cache is keyed by event loop and connection settings. Neo4j async
# drivers own loop-bound socket state, and tests call asyncio.run repeatedly;
# the weak maps drop closed-loop entries once the loop is collected.
_driver_cache: "weakref.WeakKeyDictionary[Any, dict[tuple[Any, ...], Any]]" = (
    weakref.WeakKeyDictionary()
)
_schema_ready: "weakref.WeakKeyDictionary[Any, set[tuple[Any, ...]]]" = (
    weakref.WeakKeyDictionary()
)


def projection_enabled() -> bool:
    return bool(settings.NEO4J_PROJECTION_ENABLED)


def graph_reads_enabled() -> bool:
    return bool(
        settings.NEO4J_PROJECTION_ENABLED and settings.NEO4J_GRAPH_READS_ENABLED
    )


def _safe_uri() -> str:
    """Never expose embedded credentials from a configured Neo4j URI."""
    try:
        parsed = urllib.parse.urlsplit(str(settings.NEO4J_URI))
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://{host}{port}{parsed.path}"
    except Exception:  # noqa: BLE001 - best-effort redaction
        return "neo4j://[redacted]"


def _as_epoch_ms(value: Any) -> int | None:
    parsed = _as_utc(value)
    return _to_ms(parsed) if parsed is not None else None


def _checkpoint_key(org_id: Any) -> str:
    return _node_key(org_id, "ProjectionCheckpoint", "neo4j_graph")


def _current_loop() -> Any:
    return asyncio.get_running_loop()


def _settings_key() -> tuple[Any, ...]:
    return (
        settings.NEO4J_URI,
        settings.NEO4J_USER,
        settings.NEO4J_PASSWORD,
        settings.NEO4J_DATABASE,
        float(settings.NEO4J_CONNECTION_TIMEOUT_SECONDS),
    )


async def _get_driver():
    if not projection_enabled():
        raise GraphStoreUnavailable("NEO4J_PROJECTION_ENABLED is off")
    try:
        from neo4j import AsyncGraphDatabase
    except Exception as exc:  # pragma: no cover - pinned dependency normally present
        raise GraphStoreUnavailable(
            "neo4j Python driver is not installed"
        ) from exc

    loop = _current_loop()
    key = _settings_key()
    loop_cache = _driver_cache.setdefault(loop, {})
    existing = loop_cache.get(key)
    if existing is not None:
        return existing

    timeout = max(0.1, float(settings.NEO4J_CONNECTION_TIMEOUT_SECONDS))
    driver = AsyncGraphDatabase.driver(
        settings.NEO4J_URI,
        auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
        connection_timeout=timeout,
        connection_acquisition_timeout=timeout,
        max_transaction_retry_time=timeout,
    )
    try:
        await asyncio.wait_for(driver.verify_connectivity(), timeout=timeout + 1.0)
    except Exception as exc:
        try:
            await driver.close()
        except Exception:
            pass
        raise GraphStoreUnavailable(
            f"Neo4j is unreachable at {_safe_uri()}: {type(exc).__name__}"
        ) from exc
    loop_cache[key] = driver
    return driver


async def close_graph_driver() -> None:
    """Close any cached async driver for the current event loop."""
    try:
        loop = _current_loop()
    except RuntimeError:
        return
    loop_cache = _driver_cache.pop(loop, None) or {}
    _schema_ready.pop(loop, None)
    for driver in loop_cache.values():
        try:
            await driver.close()
        except Exception:  # pragma: no cover - best-effort cleanup
            pass


async def _run_tx(work: Callable, *, mode: str):
    driver = await _get_driver()
    timeout = max(0.1, float(settings.NEO4J_QUERY_TIMEOUT_SECONDS))
    try:
        async with driver.session(database=settings.NEO4J_DATABASE) as session:
            tx = await session.begin_transaction(timeout=timeout)
            try:
                result = await work(tx)
            except BaseException:
                await tx.rollback()
                raise
            await tx.commit()
            return result
    except GraphStoreUnavailable:
        raise
    except Exception as exc:
        raise GraphStoreUnavailable(
            f"Neo4j {mode} failed: {type(exc).__name__}: {exc}"
        ) from exc


async def _write(work: Callable):
    return await _run_tx(work, mode="write")


async def _read(work: Callable):
    return await _run_tx(work, mode="read")


async def ensure_schema() -> dict[str, Any]:
    """Create the idempotent constraints and tenant indexes when missing."""
    driver = await _get_driver()
    loop = _current_loop()
    key = _settings_key()
    ready = _schema_ready.setdefault(loop, set())
    if key in ready:
        return {"ready": True, "statements": 0, "cached": True}
    try:
        async with driver.session(database=settings.NEO4J_DATABASE) as session:
            for statement in SCHEMA_STATEMENTS:
                result = await session.run(statement)
                await result.consume()
    except Exception as exc:
        ready.discard(key)
        raise GraphStoreUnavailable(
            f"Neo4j schema setup failed: {type(exc).__name__}: {exc}"
        ) from exc
    ready.add(key)
    return {
        "ready": True,
        "statements": len(SCHEMA_STATEMENTS),
        "cached": False,
    }


def _safe_component(value: Any) -> str:
    return urllib.parse.quote(str(value), safe="")


def _node_key(org_id: Any, label: str, entity_id: Any) -> str:
    return f"{_safe_component(org_id)}|{label}|{_safe_component(entity_id)}"


def _clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "null"}:
        return None
    return text


def _clean_device(value: Any) -> str | None:
    text = _clean_text(value)
    if text is None or text.lower() in _EMPTY_DEVICE_VALUES:
        return None
    return text


def _as_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    if parsed.tzinfo is None or parsed.tzinfo.utcoffset(parsed) is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _to_ms(value: datetime) -> int:
    return int(round(value.timestamp() * 1000))


def _to_float(value: Any) -> float:
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return 0.0


def _record_from_envelope(envelope: EventEnvelope) -> dict[str, Any]:
    payload = envelope.payload or {}
    transaction_id = _clean_text(payload.get("transaction_id"))
    sender = _clean_text(payload.get("sender_account_id"))
    receiver = _clean_text(payload.get("receiver_account_id"))
    if not transaction_id or not sender or not receiver:
        raise ValueError(
            "transaction.ingested payload requires transaction_id, "
            "sender_account_id and receiver_account_id"
        )
    occurred = _as_utc(payload.get("occurred_at")) or _as_utc(envelope.occurred_at)
    if occurred is None:  # envelope validation guarantees aware occurred_at
        occurred = datetime.now(timezone.utc)
    beneficiary_id = _clean_text(payload.get("beneficiary_id")) or receiver
    return {
        "org_id": str(envelope.org_id),
        "event_id": str(envelope.event_id),
        "transaction_id": transaction_id,
        "sender_account_id": sender,
        "receiver_account_id": receiver,
        "amount": _to_float(payload.get("amount")),
        "currency": _clean_text(payload.get("currency")) or "INR",
        "occurred_at": occurred,
        "transaction_type": _clean_text(payload.get("transaction_type")),
        "channel": _clean_text(payload.get("channel")),
        "source": _clean_text(payload.get("source")),
        "device_id": _clean_device(payload.get("device_id")),
        "beneficiary_id": beneficiary_id,
    }


def _record_from_sql(tx: Any, org_id: Any) -> dict[str, Any]:
    metadata = tx.metadata_json or {}
    occurred = _as_utc(tx.timestamp) or datetime.now(timezone.utc)
    receiver = str(tx.receiver_account_id)
    beneficiary_id = _clean_text(metadata.get("beneficiary_id")) or receiver
    tx_id = str(tx.transaction_id)
    return {
        "org_id": str(org_id),
        "event_id": deterministic_event_id(
            "transaction", "ingested", str(org_id), tx_id
        ),
        "transaction_id": tx_id,
        "sender_account_id": str(tx.sender_account_id),
        "receiver_account_id": receiver,
        "amount": _to_float(tx.amount),
        "currency": _clean_text(tx.currency) or "INR",
        "occurred_at": occurred,
        "transaction_type": _clean_text(tx.transaction_type),
        "channel": _clean_text(metadata.get("channel")),
        "source": _clean_text(metadata.get("source")) or "backfill",
        "device_id": _clean_device(metadata.get("device_id")),
        "beneficiary_id": beneficiary_id,
    }


def _record_params(record: dict[str, Any]) -> dict[str, Any]:
    org_id = str(record["org_id"])
    occurred = _as_utc(record.get("occurred_at")) or datetime.now(timezone.utc)
    sender_id = str(record["sender_account_id"])
    receiver_id = str(record["receiver_account_id"])
    tx_id = str(record["transaction_id"])
    event_id = str(record["event_id"])
    device_id = _clean_device(record.get("device_id"))
    beneficiary_id = _clean_text(record.get("beneficiary_id")) or receiver_id
    return {
        "org_id": org_id,
        "schema_version": PROJECTION_SCHEMA_VERSION,
        "event_id": event_id,
        "transaction_id": tx_id,
        "sender_id": sender_id,
        "receiver_id": receiver_id,
        "beneficiary_id": beneficiary_id,
        "amount": float(record.get("amount") or 0.0),
        "currency": _clean_text(record.get("currency")) or "INR",
        "occurred_ms": _to_ms(occurred),
        "transaction_type": _clean_text(record.get("transaction_type")),
        "channel": _clean_text(record.get("channel")),
        "source": _clean_text(record.get("source")),
        "device_id": device_id,
        "sender_key": _node_key(org_id, "Account", sender_id),
        "receiver_key": _node_key(org_id, "Account", receiver_id),
        "beneficiary_key": _node_key(org_id, "Beneficiary", beneficiary_id),
        "transaction_key": _node_key(org_id, "Transaction", tx_id),
        "device_key": (
            _node_key(org_id, "Device", device_id) if device_id else None
        ),
    }


async def project_transaction_records(
    records: list[dict[str, Any]],
    *,
    replace_existing: bool = False,
) -> dict[str, Any]:
    """Idempotently apply one or more transaction records in one Neo4j write.

    ``replace_existing=True`` first removes the prior projection for each
    transaction id so a corrected payload cannot leave stale SENT/RECEIVED_BY/
    beneficiary edges behind. Normal event replay uses the MERGE-only path.
    """
    if not projection_enabled():
        raise GraphStoreUnavailable("NEO4J_PROJECTION_ENABLED is off")
    if not records:
        return {"projected": 0, "transaction_ids": [], "corrected": 0}
    await ensure_schema()
    params_list = [_record_params(record) for record in records]
    now_ms = int(time.time() * 1000)

    async def _work(tx):
        applied: list[dict[str, Any]] = []
        for params in params_list:
            if replace_existing:
                await tx.run(
                    _DELETE_TRANSACTION_CYPHER,
                    org_id=params["org_id"],
                    transaction_id=params["transaction_id"],
                )
            result = await tx.run(
                _PROJECT_TRANSACTION_CYPHER, **params
            )
            row = await result.single()
            if row is not None:
                applied.append(
                    {
                        "transaction_id": row["transaction_id"],
                        "event_id": row["event_id"],
                    }
                )
            await tx.run(
                _CHECKPOINT_CYPHER,
                checkpoint_key=_checkpoint_key(params["org_id"]),
                org_id=params["org_id"],
                schema_version=PROJECTION_SCHEMA_VERSION,
                occurred_ms=params["occurred_ms"],
                event_id=params["event_id"],
                updated_at_ms=now_ms,
            )
            if replace_existing:
                await tx.run(
                    _MARK_CORRECTION_CYPHER,
                    checkpoint_key=_checkpoint_key(params["org_id"]),
                    org_id=params["org_id"],
                    schema_version=PROJECTION_SCHEMA_VERSION,
                    updated_at_ms=now_ms,
                )
        return applied

    applied = await _write(_work)
    return {
        "projected": len(applied),
        "transaction_ids": [item["transaction_id"] for item in applied],
        "corrected": len(applied) if replace_existing else 0,
    }


async def project_transaction_event(
    *,
    org_id: Any,
    transaction_id: str,
    sender_account_id: str,
    receiver_account_id: str,
    amount: Any,
    occurred_at: datetime | str,
    event_id: str | None = None,
    currency: str = "INR",
    transaction_type: str | None = None,
    channel: str | None = None,
    source: str | None = None,
    device_id: str | None = None,
    beneficiary_id: str | None = None,
) -> dict[str, Any]:
    """Direct projection helper used by tests, scripts and the snapshot backfill."""
    if not projection_enabled():
        raise GraphStoreUnavailable("NEO4J_PROJECTION_ENABLED is off")
    occurred = _as_utc(occurred_at)
    if occurred is None:
        raise ValueError("occurred_at must be an ISO timestamp or datetime")
    org_text = str(org_id)
    tx_text = str(transaction_id)
    record = {
        "org_id": org_text,
        "event_id": str(
            event_id
            or deterministic_event_id(
                "transaction", "ingested", org_text, tx_text
            )
        ),
        "transaction_id": tx_text,
        "sender_account_id": str(sender_account_id),
        "receiver_account_id": str(receiver_account_id),
        "amount": amount,
        "currency": currency,
        "occurred_at": occurred,
        "transaction_type": transaction_type,
        "channel": channel,
        "source": source or "test",
        "device_id": device_id,
        "beneficiary_id": beneficiary_id,
    }
    return await project_transaction_records([record])


async def project_transaction_event_from_envelope(
    envelope: EventEnvelope,
) -> dict[str, Any]:
    """Outbox-consumer entry point for ``transaction.ingested`` events."""
    if envelope.event_type != "transaction.ingested":
        return {"projected": False, "reason": "unsupported_event_type"}
    if not projection_enabled():
        return {"projected": False, "reason": "disabled"}
    envelope.validate_against_registry()
    return await project_transaction_records([_record_from_envelope(envelope)])


async def query_fan_in(org_id: Any) -> list[dict[str, Any]]:
    """Accounts with >= 4 distinct senders and <= 2 distinct receivers."""
    async def _work(tx):
        result = await tx.run(
            _FAN_IN_CYPHER,
            org_id=str(org_id),
            min_in=FAN_IN_MIN_IN,
            max_out=FAN_IN_MAX_OUT,
        )
        return [dict(row) async for row in result]

    rows = await _read(_work)
    return [
        {
            "account_id": str(row["account_id"]),
            "in_degree": int(row["in_degree"]),
            "out_degree": int(row["out_degree"]),
        }
        for row in rows
    ]


async def query_fan_out(org_id: Any) -> list[dict[str, Any]]:
    """Accounts with >= 4 distinct receivers and <= 2 distinct senders."""
    async def _work(tx):
        result = await tx.run(
            _FAN_OUT_CYPHER,
            org_id=str(org_id),
            min_out=FAN_OUT_MIN_OUT,
            max_in=FAN_OUT_MAX_IN,
        )
        return [dict(row) async for row in result]

    rows = await _read(_work)
    return [
        {
            "account_id": str(row["account_id"]),
            "in_degree": int(row["in_degree"]),
            "out_degree": int(row["out_degree"]),
        }
        for row in rows
    ]


async def query_account_degrees(
    org_id: Any, account_id: str
) -> dict[str, int]:
    """Distinct-counterparty in/out degree for one tenant-scoped account."""
    async def _work(tx):
        result = await tx.run(
            _ACCOUNT_DEGREES_CYPHER,
            org_id=str(org_id),
            account_id=str(account_id),
        )
        return await result.single()

    row = await _read(_work)
    if row is None:
        return {"in_degree": 0, "out_degree": 0}
    return {
        "in_degree": int(row["in_degree"]),
        "out_degree": int(row["out_degree"]),
    }


async def query_cycles(
    org_id: Any,
    *,
    account_id: str | None = None,
    max_per_account: int = CYCLE_MAX_PER_ACCOUNT,
    since: datetime | str | None = None,
    until: datetime | str | None = None,
    min_hops: int = CYCLE_MIN_LENGTH,
    max_hops: int = CYCLE_MAX_LENGTH,
) -> dict[str, list[list[str]]]:
    """Bounded directed simple cycles, grouped by starting account.

    Traversal is explicitly bounded to 2..5 hops (Cypher cannot parameterize
    relationship-length bounds safely) and can be restricted by transaction
    occurrence time. Callers never get an unbounded ``*`` traversal.
    """
    lo = max(CYCLE_MIN_LENGTH, min(int(min_hops), CYCLE_MAX_LENGTH))
    hi = max(lo, min(int(max_hops), CYCLE_MAX_LENGTH))

    async def _work(tx):
        result = await tx.run(
            _CYCLES_CYPHER,
            org_id=str(org_id),
            account_id=str(account_id) if account_id is not None else None,
            since_ms=_as_epoch_ms(since),
            until_ms=_as_epoch_ms(until),
            min_hops=lo,
            max_hops=hi,
        )
        return [dict(row) async for row in result]

    rows = await _read(_work)
    grouped: dict[str, list[list[str]]] = {}
    for row in rows:
        account = str(row["account_id"])
        path = [str(node) for node in (row["account_path"] or [])]
        if not path:
            continue
        grouped.setdefault(account, [])
        if len(grouped[account]) < max(0, int(max_per_account)):
            grouped[account].append(path)
    return grouped


def _patterns_from_degrees(
    account_id: str,
    in_degree: int,
    out_degree: int,
    cycles: list[list[str]],
) -> list[dict[str, Any]]:
    patterns: list[dict[str, Any]] = []
    if in_degree >= FAN_IN_MIN_IN and out_degree <= FAN_IN_MAX_OUT:
        patterns.append(
            {
                "pattern": "FAN_IN",
                "description": (
                    f"Fan-in pattern: {in_degree} accounts converging funds "
                    "into account"
                ),
                "severity": 0.75,
            }
        )
    if out_degree >= FAN_OUT_MIN_OUT and in_degree <= FAN_OUT_MAX_IN:
        patterns.append(
            {
                "pattern": "FAN_OUT",
                "description": (
                    f"Fan-out pattern: Single source dispersing to {out_degree} "
                    "beneficiary accounts"
                ),
                "severity": 0.75,
            }
        )
    if in_degree >= CONDUIT_MIN_IN and out_degree >= CONDUIT_MIN_OUT:
        patterns.append(
            {
                "pattern": "RAPID_PASSTHROUGH_CONDUIT",
                "description": (
                    f"Intermediate conduit mule node (In: {in_degree}, "
                    f"Out: {out_degree})"
                ),
                "severity": 0.90,
            }
        )
    if cycles:
        patterns.append(
            {
                "pattern": "CIRCULAR_FUND_ROUTING",
                "description": (
                    f"Detected {len(cycles)} closed transaction loops / "
                    "wash-trading cycles"
                ),
                "severity": 0.85,
            }
        )
    return patterns


async def query_findings(
    org_id: Any,
    account_id: str,
    *,
    since: datetime | str | None = None,
    until: datetime | str | None = None,
    max_cycles: int = CYCLE_MAX_PER_ACCOUNT,
) -> dict[str, Any]:
    """Neo4j fan-in/fan-out/conduit/cycle findings for one account."""
    degrees = await query_account_degrees(org_id, account_id)
    cycles_map = await query_cycles(
        org_id,
        account_id=account_id,
        max_per_account=max_cycles,
        since=since,
        until=until,
    )
    cycles = cycles_map.get(str(account_id), [])
    patterns = _patterns_from_degrees(
        str(account_id),
        degrees["in_degree"],
        degrees["out_degree"],
        cycles,
    )
    return {
        "org_id": str(org_id),
        "account_id": str(account_id),
        "source": "neo4j",
        "degraded": False,
        "fallback_reason": None,
        "in_degree": degrees["in_degree"],
        "out_degree": degrees["out_degree"],
        "cycles": cycles,
        "patterns": patterns,
        "network_risk_score": None,
        "window": {
            "since": _as_utc(since).isoformat() if _as_utc(since) else None,
            "until": _as_utc(until).isoformat() if _as_utc(until) else None,
        },
        "bounds": {
            "min_cycle_hops": CYCLE_MIN_LENGTH,
            "max_cycle_hops": CYCLE_MAX_LENGTH,
            "max_cycles_per_account": max(0, int(max_cycles)),
        },
    }


async def query_account_subgraph(
    org_id: Any,
    account_id: str,
    *,
    limit: int = 100,
    since: datetime | str | None = None,
    until: datetime | str | None = None,
) -> dict[str, Any]:
    """Bounded direct-transaction edges for one tenant-scoped account.

    Returns the transactions ordered newest-first like the SQL loader; the API
    layer merges in SQL account risk metadata and falls back to SQL if this
    raises.
    """
    page = max(1, int(limit))

    async def _work(tx):
        result = await tx.run(
            _ACCOUNT_SUBGRAPH_CYPHER,
            org_id=str(org_id),
            account_id=str(account_id),
            limit=page,
            since_ms=_as_epoch_ms(since),
            until_ms=_as_epoch_ms(until),
        )
        return [dict(row) async for row in result]

    rows = await _read(_work)
    edges = [
        {
            "source": str(row["source"]),
            "target": str(row["target"]),
            "amount": float(row["amount"] or 0.0),
            "transaction_id": str(row["transaction_id"]),
        }
        for row in rows
    ]
    return {"edges": edges, "total_returned_txs": len(edges)}


async def clear_tenant_graph(org_id: Any) -> dict[str, Any]:
    """Delete one tenant's projected nodes and relationships (bounded to org)."""
    if not projection_enabled():
        raise GraphStoreUnavailable("NEO4J_PROJECTION_ENABLED is off")
    await ensure_schema()

    async def _work(tx):
        result = await tx.run(_CLEAR_TENANT_CYPHER, org_id=str(org_id))
        row = await result.single()
        return int(row["deleted_nodes"]) if row else 0

    deleted = await _write(_work)
    return {"org_id": str(org_id), "deleted_nodes": deleted}


async def backfill_transactions(
    session_factory: Callable[[], AsyncSession],
    org_id: Any,
    *,
    batch_size: int = 500,
    limit: int | None = None,
) -> dict[str, Any]:
    """Bounded, keyset-paginated snapshot backfill from SQL ``transactions``.

    Idempotent with the outbox consumer (same deterministic event ids and MERGE
    keys), tenant-scoped, and resumable by passing a higher offset-style limit
    or replaying the full tenant. No checkpoint table is introduced; rerunning
    the snapshot is always safe.
    """
    if not projection_enabled():
        raise GraphStoreUnavailable("NEO4J_PROJECTION_ENABLED is off")
    from app.models.transaction import Transaction

    org_uuid = uuid.UUID(str(org_id))
    page_size = max(1, int(batch_size))
    remaining = int(limit) if limit is not None and int(limit) > 0 else None
    scanned = 0
    projected = 0
    pages = 0
    cursor_ts: datetime | None = None
    cursor_id: Any = None

    await ensure_schema()
    while True:
        take = page_size if remaining is None else min(page_size, remaining)
        if take <= 0:
            break
        async with session_factory() as db:
            stmt = select(Transaction).where(Transaction.org_id == org_uuid)
            if cursor_ts is not None and cursor_id is not None:
                stmt = stmt.where(
                    tuple_(Transaction.timestamp, Transaction.id)
                    > (cursor_ts, cursor_id)
                )
            stmt = (
                stmt.order_by(Transaction.timestamp.asc(), Transaction.id.asc())
                .limit(take)
            )
            rows = list((await db.execute(stmt)).scalars().all())
        if not rows:
            break
        pages += 1
        records = [_record_from_sql(row, org_uuid) for row in rows]
        await project_transaction_records(records)
        scanned += len(rows)
        projected += len(rows)
        if remaining is not None:
            remaining -= len(rows)
        last = rows[-1]
        cursor_ts = _as_utc(last.timestamp)
        cursor_id = last.id
        if len(rows) < take:
            break
    return {
        "org_id": str(org_uuid),
        "transactions_scanned": scanned,
        "transactions_projected": projected,
        "pages": pages,
        "batch_size": page_size,
        "limit": limit,
        "replace_existing": False,
    }


async def correct_transaction_projection(
    session_factory: Callable[[], AsyncSession],
    org_id: Any,
    transaction_id: str,
    *,
    actor_id: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Re-project one transaction from authoritative SQL, replacing stale edges.

    This is the correction path for an amended transaction payload (for example
    a changed beneficiary/device/sender). It is derived-store-only: the SQL
    transaction is never modified. Returns ``status="NOT_FOUND"`` when the
    transaction does not exist in the caller's tenant.
    """
    if not projection_enabled():
        raise GraphStoreUnavailable("NEO4J_PROJECTION_ENABLED is off")
    from app.models.transaction import Transaction

    org_uuid = uuid.UUID(str(org_id))
    async with session_factory() as db:
        row = (
            await db.execute(
                select(Transaction).where(
                    Transaction.org_id == org_uuid,
                    Transaction.transaction_id == str(transaction_id),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            return {
                "status": "NOT_FOUND",
                "org_id": str(org_uuid),
                "transaction_id": str(transaction_id),
                "corrected": 0,
            }
        record = _record_from_sql(row, org_uuid)

    result = await project_transaction_records([record], replace_existing=True)
    result.update(
        {
            "status": "CORRECTED",
            "org_id": str(org_uuid),
            "transaction_id": str(transaction_id),
        }
    )
    try:
        from app.services.audit_log import append_event

        async with session_factory() as db:
            await append_event(
                db,
                action="GRAPH_PROJECTION_CORRECTED",
                entity_type="neo4j_projection",
                entity_id=str(transaction_id),
                org_id=org_uuid,
                actor_id=actor_id or "system:neo4j",
                outcome="SUCCESS",
                payload={
                    "transaction_id": str(transaction_id),
                    "corrected": int(result.get("corrected", 0)),
                },
                correlation_id=correlation_id,
            )
            await db.commit()
    except Exception:  # noqa: BLE001 - audit failure must not hide projection result
        logger.warning("Failed to audit Neo4j correction", exc_info=True)
    return result


async def rebuild_tenant_graph(
    session_factory: Callable[[], AsyncSession],
    org_id: Any,
    *,
    batch_size: int = 500,
    limit: int | None = None,
    actor_id: str | None = None,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    """Clear one tenant's derived graph and rebuild it from SQL ``transactions``.

    The operation is tenant-scoped and idempotent: the graph is a derived
    projection, so a crash between clear and backfill leaves an incomplete
    graph (never corrupted source data) and rerunning rebuild converges.
    """
    if not projection_enabled():
        raise GraphStoreUnavailable("NEO4J_PROJECTION_ENABLED is off")
    org_uuid = uuid.UUID(str(org_id))
    cleared = await clear_tenant_graph(org_uuid)
    result = await backfill_transactions(
        session_factory,
        org_uuid,
        batch_size=batch_size,
        limit=limit,
    )
    result.update(
        {
            "status": "REBUILT",
            "deleted_nodes": int(cleared.get("deleted_nodes", 0)),
            "actor_id": actor_id or "system:neo4j",
        }
    )
    try:
        from app.services.audit_log import append_event

        async with session_factory() as db:
            await append_event(
                db,
                action="GRAPH_PROJECTION_REBUILT",
                entity_type="neo4j_projection",
                entity_id=str(org_uuid),
                org_id=org_uuid,
                actor_id=actor_id or "system:neo4j",
                outcome="SUCCESS",
                payload={
                    "deleted_nodes": int(cleared.get("deleted_nodes", 0)),
                    "transactions_projected": int(result.get("transactions_projected", 0)),
                    "pages": int(result.get("pages", 0)),
                },
                correlation_id=correlation_id,
            )
            await db.commit()
    except Exception:  # noqa: BLE001 - projection result remains valid
        logger.warning("Failed to audit Neo4j rebuild", exc_info=True)
    return result


async def _scalar_int(tx, statement: str, org_id: str | None) -> int:
    result = await tx.run(statement, org_id=org_id)
    row = await result.single()
    if row is None or row[0] is None:
        return 0
    return int(row[0])


async def graph_status(org_id: Any | None = None) -> dict[str, Any]:
    """Counts and projection lag; never raises into health or CLI callers."""
    base = {
        "enabled": projection_enabled(),
        "reads_enabled": graph_reads_enabled(),
        "schema_version": PROJECTION_SCHEMA_VERSION,
        "org_scoped": org_id is not None,
    }
    if not projection_enabled():
        return {
            **base,
            "status": "DISABLED",
            "reason": "NEO4J_PROJECTION_ENABLED is off",
        }
    org_text = str(org_id) if org_id is not None else None

    async def _work(tx):
        counts = {
            "accounts": await _scalar_int(
                tx,
                "MATCH (n:Account) WHERE ($org_id IS NULL OR n.org_id = $org_id) "
                "RETURN count(n)",
                org_text,
            ),
            "devices": await _scalar_int(
                tx,
                "MATCH (n:Device) WHERE ($org_id IS NULL OR n.org_id = $org_id) "
                "RETURN count(n)",
                org_text,
            ),
            "beneficiaries": await _scalar_int(
                tx,
                "MATCH (n:Beneficiary) WHERE ($org_id IS NULL OR n.org_id = $org_id) "
                "RETURN count(n)",
                org_text,
            ),
            "transactions": await _scalar_int(
                tx,
                "MATCH (n:Transaction) WHERE ($org_id IS NULL OR n.org_id = $org_id) "
                "RETURN count(n)",
                org_text,
            ),
        }
        relationships = await _scalar_int(
            tx,
            "MATCH (a)-[r]->(b) "
            "WHERE ($org_id IS NULL OR a.org_id = $org_id) "
            "AND a.org_id = b.org_id RETURN count(r)",
            org_text,
        )
        result = await tx.run(
            (
                "MATCH (t:Transaction) "
                "WHERE ($org_id IS NULL OR t.org_id = $org_id) "
                "RETURN max(t.occurred_ms) AS latest_ms"
            ),
            org_id=org_text,
        )
        row = await result.single()
        latest_ms = row["latest_ms"] if row is not None else None

        checkpoint_result = await tx.run(
            _CHECKPOINT_READ_CYPHER,
            checkpoint_key=_checkpoint_key(org_text) if org_text else None,
        )
        checkpoint_row = (
            await checkpoint_result.single()
            if org_text is not None
            else None
        )
        checkpoint = dict(checkpoint_row) if checkpoint_row is not None else None
        return counts, relationships, latest_ms, checkpoint

    try:
        counts, relationships, latest_ms, checkpoint = await _read(_work)
    except Exception as exc:  # noqa: BLE001 - health reports unavailable
        return {
            **base,
            "status": "UNAVAILABLE",
            "reason": f"{type(exc).__name__}: {exc}",
        }

    now_seconds = time.time()
    lag_seconds: float | None = None
    latest_at: str | None = None
    if latest_ms is not None:
        latest_dt = datetime.fromtimestamp(float(latest_ms) / 1000.0, tz=timezone.utc)
        latest_at = latest_dt.isoformat()
        lag_seconds = round(max(0.0, now_seconds - float(latest_ms) / 1000.0), 3)
    checkpoint_lag_seconds: float | None = None
    checkpoint_age_seconds: float | None = None
    checkpoint_payload: dict[str, Any] | None = None
    if checkpoint is not None:
        cp_updated = checkpoint.get("updated_at_ms")
        if cp_updated is not None:
            checkpoint_age_seconds = round(
                max(0.0, now_seconds - float(cp_updated) / 1000.0), 3
            )
        cp_last = checkpoint.get("last_occurred_ms")
        if cp_last is not None:
            checkpoint_lag_seconds = round(
                max(0.0, now_seconds - float(cp_last) / 1000.0), 3
            )
        checkpoint_payload = {
            "schema_version": checkpoint.get("schema_version"),
            "last_occurred_at": (
                datetime.fromtimestamp(
                    float(cp_last) / 1000.0, tz=timezone.utc
                ).isoformat()
                if cp_last is not None
                else None
            ),
            "last_event_id": checkpoint.get("last_event_id"),
            "last_projection_write_at": (
                datetime.fromtimestamp(
                    float(cp_updated) / 1000.0, tz=timezone.utc
                ).isoformat()
                if cp_updated is not None
                else None
            ),
            "projection_write_age_seconds": checkpoint_age_seconds,
            "corrections": int(checkpoint.get("corrections") or 0),
        }
    warn = float(settings.NEO4J_PROJECTION_LAG_WARN_SECONDS)
    degraded = (
        (lag_seconds is not None and lag_seconds > warn)
        or (checkpoint_age_seconds is not None and checkpoint_age_seconds > warn)
    )
    return {
        **base,
        "status": "DEGRADED" if degraded else "OPERATIONAL",
        "nodes": counts,
        "relationships": relationships,
        "latest_transaction_at": latest_at,
        "projection_lag_seconds": lag_seconds,
        "checkpoint_event_age_seconds": checkpoint_lag_seconds,
        "checkpoint": checkpoint_payload,
        "checkpoint_missing": checkpoint_payload is None,
        "projection_lag_warn_seconds": warn,
        "database": settings.NEO4J_DATABASE,
        "uri": _safe_uri(),
    }


__all__ = [
    "CYCLE_MAX_LENGTH",
    "CYCLE_MAX_PER_ACCOUNT",
    "FAN_IN_MAX_OUT",
    "FAN_IN_MIN_IN",
    "FAN_OUT_MAX_IN",
    "FAN_OUT_MIN_OUT",
    "GraphStoreUnavailable",
    "PROJECTION_SCHEMA_VERSION",
    "backfill_transactions",
    "clear_tenant_graph",
    "close_graph_driver",
    "correct_transaction_projection",
    "ensure_schema",
    "graph_reads_enabled",
    "graph_status",
    "project_transaction_event",
    "project_transaction_event_from_envelope",
    "project_transaction_records",
    "projection_enabled",
    "query_account_degrees",
    "query_account_subgraph",
    "query_cycles",
    "query_fan_in",
    "query_fan_out",
    "query_findings",
    "rebuild_tenant_graph",
]
