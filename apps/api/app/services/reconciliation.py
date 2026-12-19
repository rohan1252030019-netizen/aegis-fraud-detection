"""Phase 9 tenant-scoped reconciliation between SQL and derived v3 stores.

The SQL outbox/transactions tables are authoritative. These optional stores are
derived projections that can drift when a consumer is disabled, a backend is
unreachable, or a backfill has not yet run:

* ClickHouse analytics: compare projected event ids with SQL outbox rows.
* Neo4j graph: compare projected transaction count with SQL transactions
  (count-only comparison, explicitly labelled).
* Redis feature store: compare sampled entity-key count with distinct SQL
  transaction accounts and surface schema mismatches / freshness.

The report never includes payload bodies, credentials or raw backend exception
messages. Unavailable stores are reported explicitly rather than treated as
zero/healthy. Disabled stores are neutral unless the caller requires them.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.outbox import outbox_stats
from app.models.event import EventOutbox
from app.models.monitoring import MuleEvidence
from app.models.transaction import Transaction
from app.services import clickhouse_analytics, feature_store, mule_monitoring, neo4j_graph

_SAMPLE_LIMIT = 20
_PUBLISHED = "PUBLISHED"


def _as_org_uuid(org_id: Any) -> uuid.UUID:
    if isinstance(org_id, uuid.UUID):
        return org_id
    try:
        return uuid.UUID(str(org_id))
    except (TypeError, ValueError) as exc:
        raise ValueError("org_id must be a valid UUID") from exc


def _safe_reason(reason: Any, *, keep_type: bool = False) -> str:
    """Sanitize an upstream reason so no DSN/credential/raw error leaks."""
    if not reason:
        return "unavailable"
    text = str(reason).strip()
    if keep_type and ":" in text:
        # Health blocks often use "<ExceptionType>: <message>"; keep only the
        # leading exception type token.
        text = text.split(":", 1)[0].strip()
    return text[:160]


def _issue(store: str, kind: str, **details: Any) -> dict[str, Any]:
    return {"store": store, "kind": kind, **details}


async def _sql_snapshot(
    session_factory: Callable[[], AsyncSession],
    org_uuid: uuid.UUID,
    *,
    max_ids: int,
) -> dict[str, Any]:
    cap = max(1, int(max_ids))
    async with session_factory() as db:
        stats = await outbox_stats(db, org_id=str(org_uuid))
        rows = (
            await db.execute(
                select(EventOutbox.event_id, EventOutbox.status)
                .where(EventOutbox.org_id == org_uuid)
                .order_by(EventOutbox.occurred_at.asc(), EventOutbox.event_id.asc())
                .limit(cap + 1)
            )
        ).all()
        type_rows = (
            await db.execute(
                select(EventOutbox.event_type, func.count())
                .where(EventOutbox.org_id == org_uuid)
                .group_by(EventOutbox.event_type)
                .order_by(EventOutbox.event_type.asc())
            )
        ).all()
        transaction_count = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(Transaction)
                    .where(Transaction.org_id == org_uuid)
                )
            ).scalar_one()
            or 0
        )
        senders = (
            await db.execute(
                select(Transaction.sender_account_id)
                .where(Transaction.org_id == org_uuid)
                .distinct()
                .limit(cap + 1)
            )
        ).scalars().all()
        receivers = (
            await db.execute(
                select(Transaction.receiver_account_id)
                .where(Transaction.org_id == org_uuid)
                .distinct()
                .limit(cap + 1)
            )
        ).scalars().all()
        evidence_count = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(MuleEvidence)
                    .where(MuleEvidence.org_id == org_uuid)
                )
            ).scalar_one()
            or 0
        )
        try:
            monitoring = await mule_monitoring.monitoring_status(db, org_id=org_uuid)
        except Exception as exc:  # noqa: BLE001 - report summary only
            monitoring = {"status": "UNAVAILABLE", "reason": type(exc).__name__}

    ids_truncated = len(rows) > cap
    limited = rows[:cap]
    all_ids = {str(row.event_id) for row in limited}
    published_ids = {
        str(row.event_id) for row in limited if str(row.status) == _PUBLISHED
    }
    accounts = {
        str(value)
        for value in list(senders) + list(receivers)
        if value is not None and str(value).strip()
    }
    return {
        "stats": stats,
        "all_ids": all_ids,
        "published_ids": published_ids,
        "ids_truncated": ids_truncated,
        "by_event_type": {str(etype): int(count) for etype, count in type_rows},
        "transaction_count": transaction_count,
        "account_entities": accounts,
        "accounts_truncated": len(senders) > cap
        or len(receivers) > cap
        or len(accounts) > cap,
        "evidence_count": evidence_count,
        "monitoring": monitoring,
    }


async def _reconcile_clickhouse(
    org_uuid: uuid.UUID,
    snapshot: dict[str, Any],
    *,
    max_ids: int,
    backend: Any | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    base: dict[str, Any] = {
        "status": "DISABLED",
        "enabled": bool(settings.CLICKHOUSE_ENABLED),
        "reads_enabled": bool(settings.CLICKHOUSE_READS_ENABLED),
        "comparison": "event_id_set",
    }
    if not settings.CLICKHOUSE_ENABLED:
        return {**base, "reason": "CLICKHOUSE_ENABLED is off"}, issues

    try:
        health = await clickhouse_analytics.clickhouse_status()
    except Exception as exc:  # noqa: BLE001 - report only
        health = {"status": "UNAVAILABLE", "reason": type(exc).__name__}
    if health.get("status") == "UNAVAILABLE":
        return {
            **base,
            "status": "UNAVAILABLE",
            "health": "UNAVAILABLE",
            "reason": _safe_reason(health.get("reason"), keep_type=True),
        }, issues

    try:
        listed = await clickhouse_analytics.list_event_ids_for_org(
            org_uuid, backend=backend, limit=max_ids
        )
    except clickhouse_analytics.ClickHouseUnavailable as exc:
        return {
            **base,
            "status": "UNAVAILABLE",
            "health": health.get("status"),
            "reason": _safe_reason(str(exc), keep_type=True),
        }, issues
    except Exception as exc:  # noqa: BLE001 - never crash CLI/health
        return {
            **base,
            "status": "UNAVAILABLE",
            "health": health.get("status"),
            "reason": type(exc).__name__,
        }, issues

    projected_ids = {str(item) for item in listed.get("event_ids", [])}
    ch_truncated = bool(listed.get("truncated"))
    truncated = ch_truncated or bool(snapshot["ids_truncated"])
    sql_published = set(snapshot["published_ids"])
    missing = sorted(sql_published - projected_ids)
    orphan = sorted(projected_ids - set(snapshot["all_ids"]))
    result = {
        **base,
        "health": health.get("status"),
        "sql_events_scanned": len(snapshot["all_ids"]),
        "sql_published_scanned": len(sql_published),
        "projected_events_scanned": len(projected_ids),
        "sql_truncated": bool(snapshot["ids_truncated"]),
        "projected_truncated": ch_truncated,
        "missing_count": len(missing),
        "orphan_count": len(orphan),
        "missing_event_ids_sample": missing[:_SAMPLE_LIMIT],
        "orphan_event_ids_sample": orphan[:_SAMPLE_LIMIT],
    }
    if truncated:
        result["status"] = "INCOMPLETE"
        result["reason"] = (
            "event-id comparison truncated at max_ids; increase max_ids for full parity"
        )
        return result, issues
    if missing or orphan:
        result["status"] = "MISMATCH"
        if missing:
            issues.append(
                _issue(
                    "clickhouse",
                    "missing_projected_events",
                    count=len(missing),
                    event_ids=missing[:_SAMPLE_LIMIT],
                )
            )
        if orphan:
            issues.append(
                _issue(
                    "clickhouse",
                    "orphan_projected_events",
                    count=len(orphan),
                    event_ids=orphan[:_SAMPLE_LIMIT],
                )
            )
        return result, issues
    result["status"] = "OK"
    return result, issues


async def _reconcile_neo4j(
    org_uuid: uuid.UUID, snapshot: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    base: dict[str, Any] = {
        "status": "DISABLED",
        "enabled": bool(settings.NEO4J_PROJECTION_ENABLED),
        "reads_enabled": bool(settings.NEO4J_GRAPH_READS_ENABLED),
        "comparison": "count_only",
    }
    if not settings.NEO4J_PROJECTION_ENABLED:
        return {**base, "reason": "NEO4J_PROJECTION_ENABLED is off"}, issues
    try:
        health = await neo4j_graph.graph_status(org_id=str(org_uuid))
    except Exception as exc:  # noqa: BLE001 - report only
        return {**base, "status": "UNAVAILABLE", "reason": type(exc).__name__}, issues
    if health.get("status") == "DISABLED":
        return {**base, "status": "DISABLED", "reason": "NEO4J_PROJECTION_ENABLED is off"}, issues
    if health.get("status") == "UNAVAILABLE":
        return {
            **base,
            "status": "UNAVAILABLE",
            "health": "UNAVAILABLE",
            "reason": _safe_reason(health.get("reason"), keep_type=True),
        }, issues

    nodes = health.get("nodes") if isinstance(health.get("nodes"), dict) else {}
    projected = int(nodes.get("transactions") or 0)
    sql_count = int(snapshot["transaction_count"])
    result = {
        **base,
        "health": health.get("status"),
        "sql_transactions": sql_count,
        "projected_transactions": projected,
        "delta": sql_count - projected,
        "projection_lag_seconds": health.get("projection_lag_seconds"),
        "checkpoint": health.get("checkpoint"),
    }
    if projected != sql_count:
        result["status"] = "MISMATCH"
        issues.append(
            _issue(
                "neo4j",
                "transaction_count_mismatch",
                sql_transactions=sql_count,
                projected_transactions=projected,
                delta=sql_count - projected,
                note="count-only comparison; run scripts/neo4j_graph.py findings/backfill to inspect",
            )
        )
        return result, issues
    result["status"] = "OK"
    return result, issues


async def _reconcile_feature_store(
    org_uuid: uuid.UUID,
    snapshot: dict[str, Any],
    *,
    redis_client: Any | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    base: dict[str, Any] = {
        "status": "DISABLED",
        "enabled": bool(settings.REDIS_FEATURES_ENABLED),
        "reads_enabled": bool(settings.REDIS_FEATURES_READS_ENABLED),
        "comparison": "entity_key_count",
    }
    if not settings.REDIS_FEATURES_ENABLED:
        return {**base, "reason": "REDIS_FEATURES_ENABLED is off"}, issues
    try:
        if redis_client is not None:
            status = await feature_store.feature_store_status(
                org_id=str(org_uuid), client=redis_client
            )
        else:
            status = await feature_store.feature_store_status(org_id=str(org_uuid))
    except Exception as exc:  # noqa: BLE001 - report only
        return {**base, "status": "UNAVAILABLE", "reason": type(exc).__name__}, issues
    if status.get("status") == "DISABLED":
        return {**base, "status": "DISABLED", "reason": "REDIS_FEATURES_ENABLED is off"}, issues
    if status.get("status") == "UNAVAILABLE":
        return {
            **base,
            "status": "UNAVAILABLE",
            "health": "UNAVAILABLE",
            "reason": _safe_reason(status.get("reason"), keep_type=True),
        }, issues

    sql_entities = len(snapshot["account_entities"])
    sampled = int(status.get("sampled_entity_keys") or 0)
    scan_limit = bool(status.get("scan_limit_reached"))
    truncated = scan_limit or bool(snapshot["accounts_truncated"])
    schema_mismatch = int(status.get("schema_mismatch") or 0)
    stale = int(status.get("stale") or 0)
    result = {
        **base,
        "health": status.get("status"),
        "sql_account_entities_scanned": sql_entities,
        "sampled_entity_keys": sampled,
        "delta": sql_entities - sampled,
        "fresh": int(status.get("fresh") or 0),
        "stale": stale,
        "schema_mismatch": schema_mismatch,
        "scan_limit_reached": scan_limit,
        "sql_truncated": bool(snapshot["accounts_truncated"]),
        "max_freshness_age_seconds": status.get("max_freshness_age_seconds"),
        "max_event_lag_seconds": status.get("max_event_lag_seconds"),
    }
    if schema_mismatch > 0:
        issues.append(
            _issue(
                "feature_store",
                "schema_mismatch",
                count=schema_mismatch,
                expected_schema_version=status.get("schema_version"),
            )
        )
    if truncated:
        if schema_mismatch > 0:
            result["status"] = "MISMATCH"
        else:
            result["status"] = "INCOMPLETE"
            result["reason"] = (
                "entity-key comparison truncated (scan limit or max_ids reached)"
            )
        return result, issues
    if sampled != sql_entities:
        issues.append(
            _issue(
                "feature_store",
                "entity_key_count_mismatch",
                sql_account_entities=sql_entities,
                sampled_entity_keys=sampled,
                delta=sql_entities - sampled,
            )
        )
    if issues:
        result["status"] = "MISMATCH"
        return result, issues
    result["status"] = "OK"
    return result, issues


async def reconcile_tenant(
    session_factory: Callable[[], AsyncSession],
    org_id: Any,
    *,
    max_ids: int = 5000,
    check_clickhouse: bool = True,
    check_neo4j: bool = True,
    check_feature_store: bool = True,
    clickhouse_backend: Any | None = None,
    redis_client: Any | None = None,
) -> dict[str, Any]:
    """Build an honest tenant reconciliation report across derived stores."""
    org_uuid = _as_org_uuid(org_id)
    cap = max(1, min(int(max_ids), 50_000))
    snapshot = await _sql_snapshot(session_factory, org_uuid, max_ids=cap)
    stats = snapshot["stats"]

    stores: dict[str, Any] = {}
    mismatches: list[dict[str, Any]] = []
    if check_clickhouse:
        store, issues = await _reconcile_clickhouse(
            org_uuid, snapshot, max_ids=cap, backend=clickhouse_backend
        )
        stores["clickhouse"] = store
        mismatches.extend(issues)
    else:
        stores["clickhouse"] = {"status": "SKIPPED"}
    if check_neo4j:
        store, issues = await _reconcile_neo4j(org_uuid, snapshot)
        stores["neo4j"] = store
        mismatches.extend(issues)
    else:
        stores["neo4j"] = {"status": "SKIPPED"}
    if check_feature_store:
        store, issues = await _reconcile_feature_store(
            org_uuid, snapshot, redis_client=redis_client
        )
        stores["feature_store"] = store
        mismatches.extend(issues)
    else:
        stores["feature_store"] = {"status": "SKIPPED"}

    if any(item["status"] == "MISMATCH" for item in stores.values()):
        overall = "MISMATCH"
    elif any(
        item["status"] in {"UNAVAILABLE", "INCOMPLETE"} for item in stores.values()
    ):
        overall = "INCOMPLETE"
    else:
        overall = "OK"

    return {
        "status": overall,
        "org_id": str(org_uuid),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "max_ids": cap,
        "authoritative": {
            "store": "sql_outbox+transactions",
            "outbox_counts": stats.get("counts", {}),
            "pending": int(stats.get("pending") or 0),
            "processing": int(stats.get("processing") or 0),
            "published": int(stats.get("published") or 0),
            "failed": int(stats.get("failed") or 0),
            "dead_letter": int(stats.get("dead_letter") or 0),
            "attempts_total": int(stats.get("attempts_total") or 0),
            "oldest_pending_age_seconds": stats.get("oldest_pending_age_seconds", 0.0),
            "by_event_type": snapshot["by_event_type"],
            "transactions": int(snapshot["transaction_count"]),
            "account_entities_scanned": len(snapshot["account_entities"]),
            "ids_truncated": bool(snapshot["ids_truncated"]),
        },
        "stores": stores,
        "mismatches": mismatches,
        "monitoring": {
            "evidence_rows": int(snapshot["evidence_count"]),
            "summary": snapshot["monitoring"],
        },
    }
