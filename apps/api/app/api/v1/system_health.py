"""AEGIS - Operational System Health, Model Registry, Lifecycle & Drift API."""
from __future__ import annotations

import asyncio
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
import pandas as pd
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import DOSSIER_ROLES, AdminAuth, CurrentAuth, DossierAuth, SuperAdminAuth, require_org
from app.db.database import AsyncSessionLocal, check_database, get_db
from app.events.outbox import outbox_stats
from app.models.transaction import Transaction
from app.services.audit_crypto import signing_status
from app.services.audit_log import append_event, list_checkpoints, verify_chain
from app.services.clickhouse_analytics import clickhouse_status
from app.services.feature_store import feature_store_status, get_entity_features
from app.services.kafka_transport import kafka_status
from app.services.investigation_manager import investigation_manager
from app.services.neo4j_graph import graph_status
from app.services.pipeline_orchestrator import pipeline_orchestrator
from ml.behavioral.detector import BEHAVIORAL_FEATURES
from ml.drift import assess_feature_drift, assess_v21_feature_drift_from_transactions
from ml.lifecycle import (
    activate_model_version,
    approve_model_version,
    lifecycle_to_dict,
    rollback_model_version,
    sync_registry_records,
)
from ml.registry import ModelRegistry

router = APIRouter()
model_registry = ModelRegistry()
ollama_client = pipeline_orchestrator.ollama_client
threat_store = pipeline_orchestrator.threat_memory
behavioral_detector = pipeline_orchestrator.behavioral_detector
transformer_engine = pipeline_orchestrator.temporal_engine.transformer_engine


class ModelActionPayload(BaseModel):
    version: str | None = None
    notes: str = ""


@router.get("/system/pipeline-health")
async def get_pipeline_health(auth: CurrentAuth):
    """Return live database, distributed queue, audit, model & ML engine health."""
    database = await check_database()
    models = model_registry.get_all()
    registry_health = model_registry.health()
    ollama_online = ollama_client.is_available()
    queue_diag = await investigation_manager.diagnostics(auth.org_id)
    job_counts = await investigation_manager.list_jobs(auth.org_id, limit=5) if auth.org_id else []
    sig_info = signing_status()

    if auth.org_id is not None and auth.role in DOSSIER_ROLES:
        async with AsyncSessionLocal() as db:
            audit_chain = await verify_chain(db, auth.org_id)
            checkpoints = await list_checkpoints(db, auth.org_id, limit=10)
    else:
        audit_chain = {
            "status": "NOT_APPLICABLE",
            "reason": "Audit-chain verification requires a tenant and audit access.",
        }
        checkpoints = []

    try:
        async with AsyncSessionLocal() as db:
            event_outbox = await outbox_stats(
                db, org_id=str(auth.org_id) if auth.org_id else None
            )
        event_outbox["status"] = (
            "DEGRADED"
            if event_outbox["dead_letter"] > 0
            or event_outbox["oldest_pending_age_seconds"] > 300
            else "OPERATIONAL"
        )
    except Exception as exc:  # noqa: BLE001 - health must never crash on metrics
        event_outbox = {
            "status": "UNAVAILABLE",
            "reason": type(exc).__name__,
        }
    event_outbox.update(
        {
            "consumer_enabled": bool(
                settings.EVENT_OUTBOX_ENABLED and settings.EVENT_OUTBOX_WORKER_ENABLED
            ),
            "transaction_producer_enabled": bool(
                settings.EVENT_OUTBOX_ENABLED
                and settings.EVENT_OUTBOX_TRANSACTION_ENABLED
            ),
            "poll_interval_seconds": float(settings.EVENT_OUTBOX_POLL_INTERVAL_SECONDS),
            "batch_size": int(settings.EVENT_OUTBOX_WORKER_BATCH_SIZE),
            "delivery_semantics": "at-least-once; idempotent apply per event id",
        }
    )

    try:
        feature_store = await feature_store_status(
            org_id=str(auth.org_id) if auth.org_id else None
        )
    except Exception as exc:  # noqa: BLE001 - health must never crash on metrics
        feature_store = {
            "status": "UNAVAILABLE",
            "enabled": bool(settings.REDIS_FEATURES_ENABLED),
            "reads_enabled": False,
            "reason": type(exc).__name__,
        }

    try:
        neo4j_graph = await graph_status(
            org_id=auth.org_id
        )
    except Exception as exc:  # noqa: BLE001 - health must never crash on metrics
        neo4j_graph = {
            "status": "UNAVAILABLE",
            "enabled": bool(settings.NEO4J_PROJECTION_ENABLED),
            "reads_enabled": False,
            "reason": type(exc).__name__,
        }

    try:
        clickhouse = await clickhouse_status()
    except Exception as exc:  # noqa: BLE001 - health must never crash on metrics
        clickhouse = {
            "status": "UNAVAILABLE",
            "enabled": bool(settings.CLICKHOUSE_ENABLED),
            "reads_enabled": bool(settings.CLICKHOUSE_READS_ENABLED),
            "reason": type(exc).__name__,
        }

    try:
        kafka = await kafka_status(probe=False)
    except Exception as exc:  # noqa: BLE001 - health must never crash on metrics
        kafka = {
            "status": "UNAVAILABLE",
            "enabled": bool(settings.KAFKA_ENABLED),
            "reason": type(exc).__name__,
        }

    is_celery = queue_diag.get("active_backend") == "celery"
    services = {
        "temporal_engine": {
            "status": "DEGRADED" if transformer_engine.is_degraded else "OPERATIONAL",
            "rules": "deterministic",
            "transformer": {
                "model": "TemporalSequenceTransformer",
                "status": transformer_engine.model_status,
                "experimental": True,
                "degraded_reason": transformer_engine.degraded_reason,
                "used_in_score": False,
            },
        },
        "behavioral_engine": {
            "status": "OPERATIONAL" if not behavioral_detector.degraded else "DEGRADED",
            "model": "IsolationForest",
            "model_status": behavioral_detector.model_status,
            "degraded_reason": behavioral_detector.degraded_reason,
            "probability_calibrated": False,
        },
        "graph_engine": {
            "status": "OPERATIONAL",
            "engine": "NetworkX",
            "algorithms": ["CycleDetection", "FanInFanOut", "ConduitBridges"],
            "experimental_for_performance_claims": True,
        },
        "threat_memory": {
            "status": "DEGRADED" if threat_store.degraded else "OPERATIONAL",
            "signatures_stored": len(threat_store.records),
            "similarity_metric": "CosineVectorSimilarity",
            "store": threat_store.status(),
        },
        "formal_verification": {
            "status": "OPERATIONAL",
            "mode": "RuleBasedLedgerGrounded",
            "immutable_ledger": False,
            "fail_closed": True,
        },
        "ollama_intelligence": {
            "status": "OPERATIONAL" if ollama_online else "DETERMINISTIC_FALLBACK",
            "online": ollama_online,
            "provider": settings.LLM_PROVIDER,
            "model": ollama_client.model,
            "endpoint": ollama_client.base_url,
            "advisory_only": True,
        },
        "database": {
            **database,
            "engine": database.get("dialect", "unknown"),
        },
        "job_queue": {
            "status": (
                "DEGRADED"
                if (settings.EXECUTION_BACKEND == "celery" and queue_diag["broker_probe"].get("status") != "CONNECTED")
                else "OPERATIONAL"
            ),
            "execution": (
                "Celery + Redis (PostgreSQL authoritative + outbox)"
                if is_celery
                else "Leased local async worker (PostgreSQL/SQLite authoritative)"
            ),
            "active_backend": queue_diag.get("active_backend"),
            "broker": queue_diag.get("broker_probe"),
            "persistence": "investigation_jobs + job_outbox tables",
            "restart_recovery": "Outbox dispatch & expired lease recovery",
            "multi_worker_safe": is_celery,
            "counts": queue_diag.get("counts", {}),
            "outbox_pending": queue_diag.get("outbox_pending", 0),
            "active_leases": queue_diag.get("active_leases", 0),
            "expired_leases": queue_diag.get("expired_leases", 0),
            "dead_lettered": queue_diag.get("dead_lettered", 0),
            "recent_jobs_preview": len(job_counts),
        },
        "event_outbox": event_outbox,
        "kafka": kafka,
        "feature_store": feature_store,
        "neo4j_graph": neo4j_graph,
        "clickhouse": clickhouse,
        "audit_trail": {
            "status": "DEGRADED" if audit_chain.get("status") == "BROKEN" else "OPERATIONAL",
            "mode": (
                "SHA-256 hash chain + Ed25519 signatures"
                if sig_info.get("signing_configured")
                else "SHA-256 hash chain (tamper-evident, unsigned)"
            ),
            "signing": sig_info,
            "checkpoints_count": len(checkpoints),
            "anchor_backend": settings.AUDIT_ANCHOR_BACKEND,
            "externally_anchored": len(checkpoints) > 0,
            "chain": audit_chain,
        },
    }

    degraded_services = [
        name
        for name, service in services.items()
        if service.get("status") in {"DEGRADED", "UNAVAILABLE"}
    ]
    overall = (
        "DEGRADED"
        if degraded_services or registry_health["status"] == "DEGRADED"
        else "HEALTHY"
    )

    champ = pipeline_orchestrator.champion_detector
    champ_meta = champ.meta or {}
    champ_deploy = champ_meta.get("deployment") or {}
    champ_train = champ_meta.get("training") or {}
    excluded_layers = []
    if not transformer_engine.fusion_eligible:
        excluded_layers.append("temporal_transformer")

    intelligence_v2_status = {
        "active_primary_model": (
            champ.bundle.get("model_name", "champion_supervised_v2")
            if not champ.degraded and champ.bundle
            else "BehavioralAnomalyDetector_Fallback"
        ),
        "model_version": str(champ_meta.get("version", "2.0.0")) if not champ.degraded else behavioral_detector.version,
        "validation_status": str(champ_deploy.get("status", "UNVERIFIED")) if not champ.degraded else "FALLBACK",
        "dataset_provenance": str(champ_train.get("dataset_name", "synthetic_v4_chronological")),
        "calibration_status": "SYNTHETIC_VALIDATION_CALIBRATED" if not champ.degraded else "UNAVAILABLE",
        "score_type": "SUPERVISED_V2_INDEX" if not champ.degraded else "UNVALIDATED_RISK_INDEX",
        "excluded_layers": excluded_layers,
        "feature_schema_version": str(champ_train.get("feature_schema_version", "2.0.0")),
        "real_world_banking_validated": False,
    }

    return {
        "status": overall,
        "system": "AEGIS Multi-Layer Fraud Investigation Platform",
        "services": services,
        "degraded_services": degraded_services,
        "model_registry_health": registry_health,
        "model_registry": models,
        "intelligence_v2_status": intelligence_v2_status,
    }


@router.get("/system/feature-store/entities/{entity_id}")
async def get_online_entity_features(
    entity_id: str, response: Response, auth: CurrentAuth
):
    """Tenant-scoped read of one entity's online features with freshness.

    Diagnostic/shadow read: never called by the batch scoring path. Returns
    explicit ``FRESH`` / ``STALE`` / ``MISSING`` / ``SCHEMA_MISMATCH`` status
    and ``usable_for_scoring=false`` unless the store is enabled, the read flag
    is on, and the key is inside the freshness window. ``UNAVAILABLE`` maps to
    HTTP 503 so callers cannot mistake a disabled or unreachable store for an
    empty entity.
    """
    org_id = require_org(auth)
    result = await get_entity_features(org_id, entity_id)
    if result.get("status") == "UNAVAILABLE":
        response.status_code = 503
    return result


@router.get("/models")
async def list_registered_models(
    auth: AdminAuth, db: AsyncSession = Depends(get_db)
):
    """Return live SHA-256 verified models merged with DB lifecycle governance."""
    lifecycle_rows = await sync_registry_records(db, model_registry)
    await db.commit()
    lc_by_key = {row["model_key"]: row for row in lifecycle_rows if row.get("is_active")}
    for row in lifecycle_rows:
        lc_by_key.setdefault(row["model_key"], row)

    enriched = []
    for item in model_registry.get_all():
        lc = lc_by_key.get(item["key"])
        enriched.append({**item, "lifecycle": lc})
    return enriched


@router.post("/models/{model_key}/approve")
async def approve_registered_model(
    model_key: str,
    payload: ModelActionPayload,
    auth: SuperAdminAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = auth.org_id
    version = payload.version or (model_registry.get(model_key) or {}).get("version", "1.0.0")
    try:
        rec = await approve_model_version(
            db,
            model_key,
            version,
            actor_email=auth.user.email if auth.user else "admin",
            notes=payload.notes,
            registry=model_registry,
        )
    except ValueError as exc:
        await append_event(
            db,
            org_id=org_id,
            actor_id=str(auth.user.id) if auth.user else None,
            actor_email=auth.user.email if auth.user else None,
            action="MODEL_INTEGRITY_REJECTED",
            entity_type="MODEL",
            entity_id=f"{model_key}@{version}",
            outcome="DENIED",
            payload={"reason": str(exc)},
            description="Rejected model approval due to artifact integrity or validation failure.",
        )
        await db.commit()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id) if auth.user else None,
        actor_email=auth.user.email if auth.user else None,
        action="MODEL_APPROVED",
        entity_type="MODEL",
        entity_id=f"{model_key}@{version}",
        payload={"sha256": rec.artifact_sha256, "notes": payload.notes},
        description="Administrator approved verified model version.",
    )
    await db.commit()
    await db.refresh(rec)
    return lifecycle_to_dict(rec)


@router.post("/models/{model_key}/activate")
async def activate_registered_model(
    model_key: str,
    payload: ModelActionPayload,
    auth: SuperAdminAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = auth.org_id
    version = payload.version or (model_registry.get(model_key) or {}).get("version", "1.0.0")
    try:
        rec = await activate_model_version(
            db,
            model_key,
            version,
            actor_email=auth.user.email if auth.user else "admin",
            registry=model_registry,
        )
    except ValueError as exc:
        await append_event(
            db,
            org_id=org_id,
            actor_id=str(auth.user.id) if auth.user else None,
            actor_email=auth.user.email if auth.user else None,
            action="MODEL_ACTIVATION_REJECTED",
            entity_type="MODEL",
            entity_id=f"{model_key}@{version}",
            outcome="DENIED",
            payload={"reason": str(exc)},
        )
        await db.commit()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id) if auth.user else None,
        actor_email=auth.user.email if auth.user else None,
        action="MODEL_ACTIVATED",
        entity_type="MODEL",
        entity_id=f"{model_key}@{version}",
        payload={"sha256": rec.artifact_sha256},
        description="Administrator activated verified model version.",
    )
    await db.commit()
    await db.refresh(rec)
    return lifecycle_to_dict(rec)


@router.post("/models/{model_key}/rollback")
async def rollback_registered_model(
    model_key: str,
    payload: ModelActionPayload,
    auth: SuperAdminAuth,
    db: AsyncSession = Depends(get_db),
):
    try:
        rec = await rollback_model_version(
            db,
            model_key,
            actor_email=auth.user.email if auth.user else "admin",
            target_version=payload.version,
            registry=model_registry,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    await append_event(
        db,
        org_id=auth.org_id,
        actor_id=str(auth.user.id) if auth.user else None,
        actor_email=auth.user.email if auth.user else None,
        action="MODEL_ROLLED_BACK",
        entity_type="MODEL",
        entity_id=f"{model_key}@{rec.version}",
        payload={"target_version": rec.version},
        description="Administrator rolled back active model version.",
    )
    await db.commit()
    await db.refresh(rec)
    return lifecycle_to_dict(rec)


_DRIFT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_DRIFT_CACHE_TTL_SECONDS = 600.0


def invalidate_drift_cache(org_id: Any) -> None:
    """Drop a tenant's cached drift result (called after ingestion adds rows)."""
    _DRIFT_CACHE.pop(str(org_id), None)


def _compute_drift_payload(rows: list[tuple[Any, ...]]) -> dict[str, Any]:
    df = pd.DataFrame(
        [
            {
                "transaction_id": tx_id,
                "sender_account_id": sender,
                "receiver_account_id": receiver,
                "amount": float(amount),
                "timestamp": ts.isoformat() if ts else "",
            }
            for tx_id, sender, receiver, amount, ts in rows
        ]
    )
    mid = len(df) // 2
    base_slice, cur_slice = df.iloc[:mid], df.iloc[mid:]
    base_accs = sorted(set(base_slice["sender_account_id"].astype(str)))[:50]
    cur_accs = sorted(set(cur_slice["sender_account_id"].astype(str)))[:50]

    base_feats = pd.DataFrame([behavioral_detector.extract_features(a, base_slice) for a in base_accs])
    cur_feats = pd.DataFrame([behavioral_detector.extract_features(a, cur_slice) for a in cur_accs])
    if base_feats.empty or cur_feats.empty:
        return {"status": "INSUFFICIENT_DATA", "features": {}, "alerts": []}

    payload = assess_feature_drift(base_feats[BEHAVIORAL_FEATURES], cur_feats[BEHAVIORAL_FEATURES])
    try:
        payload["v21"] = assess_v21_feature_drift_from_transactions(base_slice, cur_slice)
        payload["feature_set"] = "BEHAVIORAL_PLUS_V2_1"
    except Exception as exc:  # pragma: no cover - defensive: drift must not break health API
        payload["v21"] = {
            "status": "UNAVAILABLE",
            "features": {},
            "alerts": [],
            "reason": type(exc).__name__,
        }
        payload["feature_set"] = "BEHAVIORAL_ONLY"
    return payload


@router.get("/models/drift")
async def get_model_drift(auth: DossierAuth, db: AsyncSession = Depends(get_db)):
    """Compute live behavioral feature drift (PSI + KS) between older and recent tenant activity."""
    org_id = require_org(auth)
    cache_key = str(org_id)
    now = time.monotonic()
    cached = _DRIFT_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _DRIFT_CACHE_TTL_SECONDS:
        return {
            **cached[1],
            "cached": True,
            "cache_age_seconds": round(now - cached[0], 1),
        }

    rows = (
        await db.execute(
            select(
                Transaction.transaction_id,
                Transaction.sender_account_id,
                Transaction.receiver_account_id,
                Transaction.amount,
                Transaction.timestamp,
            )
            .where(Transaction.org_id == org_id)
            .order_by(Transaction.timestamp.asc())
            .limit(4000)
        )
    ).all()
    if len(rows) < 40:
        return {
            "status": "INSUFFICIENT_DATA",
            "transactions_evaluated": len(rows),
            "features": {},
            "alerts": [],
            "reason": "Need at least 40 tenant transactions to split baseline vs recent windows.",
        }

    payload = await asyncio.to_thread(_compute_drift_payload, rows)
    payload["cached"] = False
    _DRIFT_CACHE[cache_key] = (time.monotonic(), payload)
    return payload
