"""AEGIS - Persisted investigation history for grounded timelines."""
from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.audit import Investigation


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def build_evidence_snapshot(result: dict[str, Any]) -> dict[str, Any]:
    """Compact, JSON-safe snapshot of the actual engine outputs."""
    risk = result.get("risk_profile", {}) or {}
    explainability = result.get("explainability", {}) or {}
    temporal = result.get("temporal_evidence", {}) or {}
    behavioral = result.get("behavioral_evidence", {}) or {}
    graph = result.get("graph_evidence", {}) or {}
    verification = result.get("formal_verification", {}) or {}
    narrative = result.get("narrative_verification", {}) or {}
    provenance = result.get("model_provenance", {}) or {}
    return _json_safe(
        {
            "layer_scores": risk.get("layer_scores", {}),
            "confidence": risk.get("confidence"),
            "confidence_factors": risk.get("confidence_factors"),
            "evidence_items": risk.get("evidence_items", []),
            "temporal": {
                "score": temporal.get("score"),
                "transformer_score": temporal.get("transformer_score"),
                "transformer_status": temporal.get("transformer_status"),
                "patterns": temporal.get("patterns", []),
            },
            "behavioral": {
                "score": behavioral.get("score"),
                "model_status": behavioral.get("model_status"),
                "degraded": behavioral.get("degraded"),
                "features": behavioral.get("features", {}),
            },
            "graph": {
                "score": graph.get("score"),
                "patterns": graph.get("patterns", []),
                "fan_in": graph.get("fan_in"),
                "fan_out": graph.get("fan_out"),
                "cycles": graph.get("cycles", []),
            },
            "explainability": {
                "model_used": explainability.get("model_used"),
                "explanation_status": explainability.get("explanation_status"),
                "additivity_verified": explainability.get("additivity_verified"),
                "top_risk_drivers": explainability.get("top_risk_drivers", []),
            },
            "verification": {
                "status": verification.get("overall_status"),
                "passed_checks": verification.get("passed_checks"),
                "failed_checks": verification.get("failed_checks"),
            },
            "narrative_verification": {
                "status": narrative.get("verification_status"),
                "is_grounded": narrative.get("is_grounded"),
            },
            "dossier_status": result.get("dossier_status"),
            "model_provenance": {
                "behavioral_status": (provenance.get("behavioral") or {}).get("status"),
                "transformer_status": (provenance.get("transformer") or {}).get("status"),
                "gnn_status": (provenance.get("gnn") or {}).get("status"),
            },
            "gnn": result.get("gnn_evidence"),
            "pipeline_trace": [
                {
                    "stage": stage.get("stage"),
                    "status": stage.get("status"),
                    "duration_ms": stage.get("duration_ms"),
                }
                for stage in result.get("pipeline_trace", [])
            ],
        }
    )


async def persist_investigation(
    db: AsyncSession,
    org_id,
    result: dict[str, Any],
    *,
    case_id: str | None = None,
    investigation_id: str | None = None,
) -> Investigation:
    """Persist one real pipeline result. Caller owns the transaction/commit."""
    risk = result.get("risk_profile", {}) or {}
    temporal = result.get("temporal_evidence", {}) or {}
    behavioral = result.get("behavioral_evidence", {}) or {}
    graph = result.get("graph_evidence", {}) or {}
    provenance = result.get("model_provenance", {}) or {}

    record = Investigation(
        org_id=org_id,
        case_id=case_id,
        investigation_id=investigation_id or str(uuid.uuid4()),
        account_id=str(result.get("account_id", risk.get("account_id", ""))),
        composite_score=float(risk.get("composite_score", 0.0) or 0.0),
        risk_level=str(risk.get("risk_level", "LOW")),
        classification=str(risk.get("classification", "NORMAL")),
        temporal_score=float(temporal.get("score", 0.0) or 0.0),
        behavioral_score=float(behavioral.get("score", 0.0) or 0.0),
        graph_score=float(graph.get("score", 0.0) or 0.0),
        historical_score=float(
            ((risk.get("layer_scores") or {}).get("threat_memory") or {}).get("score", 0.0)
            or 0.0
        ),
        transformer_score=float(temporal.get("transformer_score", 0.0) or 0.0),
        model_versions=_json_safe(
            {
                "behavioral": (provenance.get("behavioral") or {}).get("status"),
                "transformer": (provenance.get("transformer") or {}).get("status"),
                "gnn": result.get("gnn_version"),
                "explainability": (result.get("explainability") or {}).get("model_used"),
                "fusion": (result.get("intelligence_v2") or {}).get("fusion_strategy") or "weighted_evidence_fusion_v1.0",
            }
        ),
        evidence=build_evidence_snapshot(result),
    )
    db.add(record)
    await db.flush()
    return record


async def list_investigations(
    db: AsyncSession,
    org_id,
    account_id: str,
    *,
    limit: int = 100,
) -> list[Investigation]:
    rows = (
        await db.execute(
            select(Investigation)
            .where(
                Investigation.org_id == org_id,
                Investigation.account_id == account_id,
            )
            .order_by(Investigation.created_at.asc())
            .limit(max(1, min(limit, 1000)))
        )
    ).scalars().all()
    return list(rows)


def to_timeline_entry(record: Investigation, previous_score: float | None) -> dict[str, Any]:
    delta = (
        round(record.composite_score - previous_score, 2)
        if previous_score is not None
        else None
    )
    return {
        "timestamp": record.created_at.isoformat() if record.created_at else None,
        "investigation_id": record.investigation_id,
        "case_id": record.case_id,
        "account_id": record.account_id,
        "composite_score": record.composite_score,
        "risk_level": record.risk_level,
        "classification": record.classification,
        "risk_delta": delta,
        "engine_scores": {
            "temporal": record.temporal_score,
            "behavioral": record.behavioral_score,
            "graph": record.graph_score,
            "historical": record.historical_score,
            "transformer": record.transformer_score,
        },
        "model_versions": record.model_versions or {},
        "evidence": record.evidence or {},
    }
