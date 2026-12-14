"""AEGIS - Service for promoting ML alerts & mule clusters to Cases, plus briefing & claim verification."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.lifecycle import emit_case_opened
from app.models.audit import Case
from app.models.ml_scored_event import MlScoredEvent
from app.services.audit_log import append_event

SYNTHETIC_DATASETS = {"paysim", "ibm_aml"}


def _synthetic_notice_for(dataset: str) -> str | None:
    if dataset == "paysim":
        return (
            "Synthetic benchmark notice: PaySim is a synthetic mobile-money simulator; "
            "scores are dominated by a simulator artifact (full_drain_flag) and are NOT live customer evidence."
        )
    if dataset == "ibm_aml":
        return (
            "Synthetic benchmark notice: IBM AML Small is a synthetic anti-money-laundering benchmark; "
            "scores are for research/evaluation and are NOT live customer evidence."
        )
    return (
        "Public benchmark notice: Model trained on public benchmark data; "
        "requires institution-specific validation before production decisions."
    )


def _priority_for_band(risk_band: str) -> str:
    band = (risk_band or "MEDIUM").upper()
    if band in {"CRITICAL", "HIGH"}:
        return "HIGH"
    if band == "MEDIUM":
        return "MEDIUM"
    return "LOW"


def _build_ml_evidence(event: MlScoredEvent) -> dict[str, Any]:
    is_synthetic = event.dataset in SYNTHETIC_DATASETS
    is_replay = event.mode == "replay"
    return {
        "kind": "ml_score",
        "event_id": str(event.id),
        "dataset": event.dataset,
        "mode": event.mode,
        "model_name": event.model_name,
        "model_version": event.model_version,
        "score": round(float(event.score), 6),
        "threshold": round(float(event.threshold), 6),
        "risk_band": event.risk_band,
        "flagged": bool(event.flagged),
        "top_reasons": list(event.top_reasons_json or []),
        "record_summary": dict(event.record_summary_json or {}),
        "is_synthetic": is_synthetic,
        "is_replay": is_replay,
        "synthetic_notice": _synthetic_notice_for(event.dataset),
        "replay_notice": (
            "Replay/Demo sample from held-out test split (not a live customer transaction)."
            if is_replay
            else "Single-record realtime inference payload."
        ),
        "scored_at": event.created_at.isoformat() if event.created_at else None,
    }


async def create_case_from_ml_event(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    event: MlScoredEvent,
    actor_id: str | None,
    actor_email: str | None,
    correlation_id: str | None = None,
    auto_created: bool = False,
) -> tuple[Case, bool]:
    """Create (or return existing) Case for a flagged MlScoredEvent. Idempotent per (org_id, event_id)."""
    if not event.flagged:
        raise ValueError("Only flagged ML scored events can be promoted to a case.")

    existing = (
        await db.execute(
            select(Case).where(Case.org_id == org_id, Case.ml_scored_event_id == event.id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False

    severity = (event.risk_band or "MEDIUM").upper()
    evidence = _build_ml_evidence(event)
    case = Case(
        org_id=org_id,
        case_number=f"CASE-ML-{event.dataset.upper()}-{str(event.id)[:8].upper()}",
        title=f"ML {severity} Alert ({event.dataset}): score {event.score:.4f}",
        description=(
            f"Promoted from ML scored event {event.id} "
            f"(dataset={event.dataset}, mode={event.mode}, model={event.model_version}, "
            f"score={event.score:.4f} vs threshold={event.threshold:.4f})."
        ),
        status="OPEN",
        priority=_priority_for_band(severity),
        source="ml_score",
        severity=severity,
        ml_scored_event_id=event.id,
        evidence_json=evidence,
        notes_json=[],
    )
    try:
        async with db.begin_nested():
            db.add(case)
            await db.flush()
    except IntegrityError:
        existing_after = (
            await db.execute(
                select(Case).where(Case.org_id == org_id, Case.ml_scored_event_id == event.id)
            )
        ).scalar_one_or_none()
        if existing_after is not None:
            return existing_after, False
        raise

    audit_event = await append_event(
        db,
        org_id=org_id,
        actor_id=actor_id,
        actor_email=actor_email,
        action="CASE_AUTO_CREATED_FROM_ML_ALERT" if auto_created else "CASE_CREATED_FROM_ML_ALERT",
        entity_type="CASE",
        entity_id=case.case_number,
        payload={
            "case_id": str(case.id),
            "event_id": str(event.id),
            "dataset": event.dataset,
            "mode": event.mode,
            "score": event.score,
            "threshold": event.threshold,
            "risk_band": severity,
            "model_version": event.model_version,
        },
        correlation_id=correlation_id,
        description=f"Case {case.case_number} created from ML alert {event.id}.",
    )
    await emit_case_opened(
        db,
        case,
        actor_id=actor_id or "system:ml",
        account_ids=[str(event.account_id)] if getattr(event, "account_id", None) else None,
        reason="ML scored event above threshold",
        audit_event=audit_event,
        correlation_id=correlation_id,
    )
    return case, True


def derive_cluster_id(cluster: dict[str, Any]) -> str:
    """Return cluster_id if present, otherwise derive a deterministic ID from sorted node IDs."""
    raw_id = str(cluster.get("cluster_id") or "").strip()
    if raw_id:
        return raw_id
    node_ids = sorted(str(n.get("id", "")) for n in cluster.get("nodes", []))
    digest = hashlib.sha256(json.dumps(node_ids).encode("utf-8")).hexdigest()[:12]
    return f"cluster-{digest}"


async def create_case_from_cluster(
    db: AsyncSession,
    *,
    org_id: uuid.UUID,
    cluster_id: str,
    cluster_payload: dict[str, Any],
    actor_id: str | None,
    actor_email: str | None,
    correlation_id: str | None = None,
) -> tuple[Case, bool]:
    """Create (or return existing) Case for a flagged mule cluster. Idempotent per (org_id, cluster_id)."""
    existing = (
        await db.execute(
            select(Case).where(Case.org_id == org_id, Case.cluster_id == cluster_id)
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing, False

    nodes = list(cluster_payload.get("nodes") or [])
    edges = list(cluster_payload.get("edges") or [])
    severity = str(cluster_payload.get("risk_band") or "HIGH").upper()
    pattern = str(cluster_payload.get("pattern") or "Mule Cluster")
    total_tx = int(cluster_payload.get("total_laundering_tx") or len(edges))

    evidence = {
        "kind": "ml_cluster",
        "cluster_id": cluster_id,
        "dataset": "ibm_aml",
        "mode": "graph_artifact",
        "pattern": pattern,
        "risk_band": severity,
        "total_laundering_tx": total_tx,
        "nodes": nodes,
        "edges": edges,
        "is_synthetic": True,
        "is_replay": True,
        "synthetic_notice": _synthetic_notice_for("ibm_aml"),
        "replay_notice": "Derived from cached IBM AML Small test-split graph artifacts.",
    }

    short_hash = hashlib.sha256(cluster_id.encode("utf-8")).hexdigest()[:8].upper()
    case = Case(
        org_id=org_id,
        case_number=f"CASE-CL-{short_hash}",
        title=f"Mule Cluster {cluster_id}: {pattern} ({len(nodes)} entities)",
        description=(
            f"Promoted from cached mule cluster {cluster_id} "
            f"(pattern={pattern}, laundering_tx={total_tx}, entities={len(nodes)})."
        ),
        status="OPEN",
        priority=_priority_for_band(severity),
        source="ml_cluster",
        severity=severity,
        cluster_id=cluster_id,
        evidence_json=evidence,
        notes_json=[],
    )
    try:
        async with db.begin_nested():
            db.add(case)
            await db.flush()
    except IntegrityError:
        existing_after = (
            await db.execute(
                select(Case).where(Case.org_id == org_id, Case.cluster_id == cluster_id)
            )
        ).scalar_one_or_none()
        if existing_after is not None:
            return existing_after, False
        raise

    audit_event = await append_event(
        db,
        org_id=org_id,
        actor_id=actor_id,
        actor_email=actor_email,
        action="CASE_CREATED_FROM_ML_CLUSTER",
        entity_type="CASE",
        entity_id=case.case_number,
        payload={
            "case_id": str(case.id),
            "cluster_id": cluster_id,
            "pattern": pattern,
            "node_count": len(nodes),
            "edge_count": len(edges),
            "risk_band": severity,
        },
        correlation_id=correlation_id,
        description=f"Case {case.case_number} created from mule cluster {cluster_id}.",
    )
    await emit_case_opened(
        db,
        case,
        actor_id=actor_id or "system:ml",
        account_ids=[str(n.get("id")) for n in nodes if n.get("id")],
        reason="Mule cluster promoted to case",
        audit_event=audit_event,
        correlation_id=correlation_id,
    )
    return case, True


def _deterministic_briefing_text(case: Case, evidence: dict[str, Any]) -> str:
    kind = evidence.get("kind", "ml_score")
    if kind == "ml_cluster":
        node_ids = [str(n.get("id")) for n in evidence.get("nodes", [])[:6] if n.get("id")]
        return (
            f"AEGIS Cluster Investigation Briefing for {case.case_number}.\n"
            f"Cluster ID: {evidence.get('cluster_id')} | Pattern: {evidence.get('pattern')} | "
            f"Risk Band: {evidence.get('risk_band')} | Laundering Tx: {evidence.get('total_laundering_tx')}.\n"
            f"Dataset: {evidence.get('dataset', 'ibm_aml')} (mode: {evidence.get('mode', 'graph_artifact')}).\n"
            f"Member entities: {', '.join(node_ids) if node_ids else 'none'}.\n"
            f"Caveat: {evidence.get('synthetic_notice', '')}"
        )

    reasons = evidence.get("top_reasons") or []
    reason_parts = [
        f"{r.get('feature')} (shap_impact={float(r.get('shap_impact', 0.0)):+.4f})"
        for r in reasons[:5]
        if r.get("feature")
    ]
    reasons_str = ", ".join(reason_parts) if reason_parts else "none recorded"
    mode_label = "replay/demo test-split sample" if evidence.get("is_replay") else "realtime single-record payload"
    return (
        f"AEGIS ML Investigation Briefing for {case.case_number}.\n"
        f"Dataset: {evidence.get('dataset')} | Mode: {evidence.get('mode')} ({mode_label}) | "
        f"Model Version: {evidence.get('model_version')}.\n"
        f"Score: {float(evidence.get('score', 0.0)):.4f} vs Threshold: {float(evidence.get('threshold', 0.0)):.4f} "
        f"(Risk Band: {evidence.get('risk_band')}).\n"
        f"Top SHAP Drivers: {reasons_str}.\n"
        f"Caveat: {evidence.get('synthetic_notice', '')}"
    )


def _try_ollama_briefing(case: Case, evidence: dict[str, Any]) -> tuple[str | None, str]:
    if str(settings.LLM_PROVIDER).lower() != "ollama":
        return None, "deterministic_fallback"
    try:
        import httpx

        prompt = (
            "Write a concise factual AML/fraud investigation briefing using ONLY these exact JSON facts. "
            "Do not invent any numbers, features, or entity IDs.\n"
            f"Facts: {json.dumps(evidence, default=str)}"
        )
        resp = httpx.post(
            f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/generate",
            json={
                "model": settings.LLM_MODEL, "prompt": prompt, "stream": False,
                "options": {"num_predict": 160},
            },
            timeout=httpx.Timeout(settings.OLLAMA_GENERATION_TIMEOUT_SECONDS, connect=1.5),
        )
        if resp.status_code == 200:
            text = str(resp.json().get("response") or "").strip()
            if text:
                return text, f"ollama:{settings.LLM_MODEL}"
    except Exception:
        pass
    return None, "deterministic_fallback"


def verify_ml_case_briefing(briefing_text: str, evidence: dict[str, Any]) -> dict[str, Any]:
    """Verify every numeric, dataset, model_version, SHAP feature, and entity claim against stored evidence."""
    claims: list[dict[str, Any]] = []
    kind = evidence.get("kind", "ml_score")

    # 1. Dataset check (any known dataset mentioned must match stored dataset)
    stored_ds = str(evidence.get("dataset") or "").lower()
    for ds in ("baf", "ieee_cis", "paysim", "ibm_aml"):
        if re.search(rf"\b{re.escape(ds)}\b", briefing_text, flags=re.IGNORECASE):
            ok = ds == stored_ds
            claims.append({
                "claim": f"dataset={ds}",
                "status": "VERIFIED" if ok else "REJECTED",
                "reason": "Matches stored dataset." if ok else f"Mismatch: stored dataset is '{stored_ds}'.",
            })

    if kind == "ml_score":
        # 2. Score & Threshold check
        stored_score = float(evidence.get("score", 0.0))
        stored_thr = float(evidence.get("threshold", 0.0))
        score_match = re.search(r"score\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)", briefing_text, flags=re.IGNORECASE)
        if score_match:
            cited = float(score_match.group(1))
            ok = abs(cited - stored_score) <= 1e-3
            claims.append({
                "claim": f"score={cited:.4f}",
                "status": "VERIFIED" if ok else "REJECTED",
                "reason": "Matches stored ML score." if ok else f"Mismatch: stored score is {stored_score:.4f}.",
            })
        thr_match = re.search(r"threshold\s*[:=]\s*([0-9]+(?:\.[0-9]+)?)", briefing_text, flags=re.IGNORECASE)
        if thr_match:
            cited_thr = float(thr_match.group(1))
            ok = abs(cited_thr - stored_thr) <= 1e-3
            claims.append({
                "claim": f"threshold={cited_thr:.4f}",
                "status": "VERIFIED" if ok else "REJECTED",
                "reason": "Matches stored threshold." if ok else f"Mismatch: stored threshold is {stored_thr:.4f}.",
            })

        # 3. Model version check
        stored_mv = str(evidence.get("model_version") or "")
        mv_match = re.search(r"model\s*version\s*[:=]\s*([^\s|,\n]+)", briefing_text, flags=re.IGNORECASE)
        if mv_match:
            cited_mv = mv_match.group(1).rstrip(".")
            ok = cited_mv == stored_mv
            claims.append({
                "claim": f"model_version={cited_mv}",
                "status": "VERIFIED" if ok else "REJECTED",
                "reason": "Matches stored model_version." if ok else f"Mismatch: stored model_version is '{stored_mv}'.",
            })

        # 4. SHAP reason features check
        allowed_features = {str(r.get("feature")) for r in (evidence.get("top_reasons") or []) if r.get("feature")}
        for m in re.finditer(r"([A-Za-z0-9_.\-]+)\s*\(shap_impact\s*=", briefing_text):
            feat = m.group(1)
            ok = feat in allowed_features
            claims.append({
                "claim": f"reason={feat}",
                "status": "VERIFIED" if ok else "REJECTED",
                "reason": "Feature present in stored SHAP top_reasons." if ok else f"Fabricated/unknown feature '{feat}' not in stored top_reasons.",
            })
    elif kind == "ml_cluster":
        allowed_nodes = {str(n.get("id")) for n in (evidence.get("nodes") or []) if n.get("id")}
        for m in re.finditer(r"\b(ACC_[A-Za-z0-9_]+|IBM_[A-Za-z0-9_]+)\b", briefing_text):
            ent = m.group(1)
            ok = ent in allowed_nodes
            claims.append({
                "claim": f"entity={ent}",
                "status": "VERIFIED" if ok else "REJECTED",
                "reason": "Entity present in cluster nodes." if ok else f"Entity '{ent}' not found in stored cluster nodes.",
            })

    rejected = [c for c in claims if c["status"] == "REJECTED"]
    is_grounded = len(claims) > 0 and len(rejected) == 0
    return {
        "is_grounded": is_grounded,
        "overall_status": "VERIFIED" if is_grounded else "REJECTED",
        "verified_count": len(claims) - len(rejected),
        "rejected_count": len(rejected),
        "claims": claims,
    }


def generate_and_verify_ml_case_briefing(
    case: Case,
    *,
    custom_briefing_text: str | None = None,
) -> dict[str, Any]:
    """Generate (via Ollama or deterministic fallback) and verify an ML/cluster case briefing."""
    evidence = dict(case.evidence_json or {})
    if not evidence:
        evidence = {
            "kind": "ingestion",
            "case_number": case.case_number,
            "synthetic_notice": "Legacy ingestion case (no ML score payload attached).",
        }

    if custom_briefing_text is not None:
        text = custom_briefing_text
        provider = "custom_supplied"
    else:
        ollama_text, provider = _try_ollama_briefing(case, evidence)
        text = ollama_text or _deterministic_briefing_text(case, evidence)

    verification = verify_ml_case_briefing(text, evidence)
    return {
        "briefing": text,
        "provider": provider,
        "generated_at": datetime.now(UTC).isoformat(),
        "verification": verification,
    }
