"""AEGIS v3 - Continuous fast-path ML from validated transaction events.

Consumes ``transaction.ingested`` events inside the outbox projection, calls the
existing ML inference client, persists an idempotent decision record and the
existing ``MlScoredEvent`` row, and optionally raises an analyst-review alert
or queues an asynchronous deep investigation job. Scores are advisory review
indicators; nothing here freezes accounts or moves money.

Transient ML outages are recorded as ``UNAVAILABLE`` decisions without
dead-lettering the underlying transaction event. The event projection remains
intact and manual/backfill scoring can retry later.
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.envelope import EventEnvelope
from app.events.lifecycle import emit_alert_raised
from app.models.audit import Alert
from app.models.continuous_ml import ContinuousMlDecision
from app.models.ml_scored_event import MlScoredEvent
from app.services.audit_log import append_event
from app.services.ml_case_service import SYNTHETIC_DATASETS
from app.services.ml_client import (
    MLServiceUnavailableError,
    MLServiceValidationError,
    get_ml_client,
)

KNOWN_DATASETS = {"baf", "ieee_cis", "paysim", "ibm_aml"}
_DECISION_FIELDS = (
    "id",
    "org_id",
    "event_id",
    "transaction_id",
    "account_id",
    "dataset",
    "status",
    "score",
    "threshold",
    "risk_band",
    "flagged",
    "ml_scored_event_id",
    "alert_id",
    "deep_job_id",
    "latency_ms",
    "error",
    "created_at",
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _dataset() -> str:
    value = str(settings.CONTINUOUS_ML_DATASET or "paysim").strip().lower()
    return value if value in KNOWN_DATASETS else "paysim"


def _record_summary(payload: dict[str, Any]) -> dict[str, Any]:
    """Minimal operational summary; never copy arbitrary payload fields."""
    out: dict[str, Any] = {}
    for key in (
        "transaction_id",
        "sender_account_id",
        "receiver_account_id",
        "currency",
        "source",
        "transaction_type",
        "channel",
    ):
        value = payload.get(key)
        if value not in (None, ""):
            out[key] = str(value)[:128]
    for key in ("amount",):
        value = payload.get(key)
        if value is not None:
            try:
                out[key] = float(value)
            except (TypeError, ValueError):
                pass
    if payload.get("occurred_at"):
        out["occurred_at"] = str(payload["occurred_at"])[:64]
    return out


def decision_to_dict(row: ContinuousMlDecision) -> dict[str, Any]:
    if row is None:
        return {}
    return {
        "id": str(row.id),
        "org_id": str(row.org_id),
        "event_id": row.event_id,
        "transaction_id": row.transaction_id,
        "account_id": row.account_id,
        "dataset": row.dataset,
        "status": row.status,
        "score": float(row.score) if row.score is not None else None,
        "threshold": float(row.threshold) if row.threshold is not None else None,
        "risk_band": row.risk_band,
        "flagged": bool(row.flagged),
        "ml_scored_event_id": str(row.ml_scored_event_id) if row.ml_scored_event_id else None,
        "alert_id": str(row.alert_id) if row.alert_id else None,
        "deep_job_id": row.deep_job_id,
        "latency_ms": float(row.latency_ms or 0.0),
        "error": row.error,
        "created_at": _as_utc(row.created_at).isoformat() if row.created_at else None,
    }


async def _create_review_alert(
    db: AsyncSession,
    *,
    decision: ContinuousMlDecision,
    envelope: EventEnvelope,
    payload: dict[str, Any],
    actor_id: str,
) -> uuid.UUID:
    org_uuid = uuid.UUID(str(envelope.org_id))
    alert_id = uuid.uuid5(
        uuid.NAMESPACE_URL, f"aegis:continuous-ml-alert:{org_uuid}:{envelope.event_id}"
    )
    existing = await db.get(Alert, alert_id)
    if existing is not None:
        return existing.id
    band = str(decision.risk_band or "MEDIUM").upper()
    severity = band if band in {"LOW", "MEDIUM", "HIGH", "CRITICAL"} else "MEDIUM"
    alert = Alert(
        id=alert_id,
        org_id=org_uuid,
        alert_type="CONTINUOUS_ML_TRANSACTION_RISK",
        severity=severity,
        status="NEW",
        title=f"Continuous ML review ({decision.dataset}): {decision.account_id or decision.transaction_id}",
        description=(
            f"Fast-path model score {float(decision.score or 0.0):.4f} "
            f"vs threshold {float(decision.threshold or 0.0):.4f} on transaction event "
            f"{decision.transaction_id or decision.event_id}. Analyst review indicator only."
        ),
        entity_type="ACCOUNT",
        entity_id=str(decision.account_id or decision.transaction_id or "unknown"),
        risk_score=float(decision.score or 0.0),
        risk_level=band,
    )
    db.add(alert)
    await db.flush()
    await emit_alert_raised(
        db,
        alert,
        source="continuous_ml",
        actor_id=actor_id,
        correlation_id=str(envelope.event_id),
    )
    await append_event(
        db,
        org_id=org_uuid,
        actor_id=actor_id,
        action="CONTINUOUS_ML_ALERT_RAISED",
        entity_type="ALERT",
        entity_id=str(alert.id),
        payload={
            "alert_id": str(alert.id),
            "decision_id": str(decision.id),
            "event_id": str(envelope.event_id),
            "dataset": decision.dataset,
            "score": float(decision.score or 0.0),
            "risk_band": band,
        },
        description="Raised an analyst-review alert from continuous ML scoring.",
    )
    return alert.id


def _dataset_record(payload: dict[str, Any], dataset: str) -> dict[str, Any]:
    """Map canonical transaction fields to the ML service's dataset schema.

    Extra fields already present in the payload (for example ``type`` and
    ``oldbalanceOrg``) pass through; missing fields are mapped from canonical
    transaction fields so single-record scoring can run without fabrication.
    The ML response explicitly reports low feature completeness when history
    features are defaulted.
    """
    record = dict(payload)
    amount_raw = payload.get("amount", 0.0)
    try:
        amount = float(amount_raw)
    except (TypeError, ValueError):
        amount = 0.0
    occurred = payload.get("occurred_at")
    step = payload.get("step")
    if step is None:
        try:
            parsed = _as_utc(datetime.fromisoformat(str(occurred).replace("Z", "+00:00")))
            step = int((parsed.timestamp() if parsed else utcnow().timestamp()) // 3600) % 744 + 1
        except Exception:  # noqa: BLE001 - deterministic fallback bucket
            step = 1
    sender = str(payload.get("sender_account_id") or payload.get("account_id") or "")
    receiver = str(payload.get("receiver_account_id") or "")
    tx_type = str(
        payload.get("type") or payload.get("transaction_type") or "TRANSFER"
    ).upper()
    if dataset == "paysim":
        old_org = payload.get("oldbalanceOrg")
        if old_org is None:
            old_org = payload.get("account_balance", amount)
        record.update(
            {
                "step": int(step),
                "type": tx_type,
                "amount": amount,
                "nameOrig": str(payload.get("nameOrig") or sender),
                "nameDest": str(payload.get("nameDest") or receiver),
                "oldbalanceOrg": float(old_org or 0.0),
                "newbalanceOrig": float(
                    payload.get("newbalanceOrig", max(0.0, float(old_org or 0.0) - amount))
                ),
                "oldbalanceDest": float(payload.get("oldbalanceDest", 0.0)),
                "newbalanceDest": float(payload.get("newbalanceDest", amount)),
            }
        )
    elif dataset == "ibm_aml":
        record.update(
            {
                "from_account": str(payload.get("from_account") or sender),
                "to_account": str(payload.get("to_account") or receiver),
                "amount_paid": float(payload.get("amount_paid", amount)),
                "amount_received": float(payload.get("amount_received", amount)),
                "timestamp_sec": float(payload.get("timestamp_sec", step) or step),
                "currency": str(payload.get("currency") or "USD"),
            }
        )
    elif dataset == "ieee_cis":
        record.update(
            {
                "TransactionAmt": float(payload.get("TransactionAmt", amount)),
                "TransactionDT": float(payload.get("TransactionDT", step) or step),
                "card1": payload.get("card1", sender),
                "DeviceInfo": payload.get("DeviceInfo", payload.get("device_id") or "unknown"),
            }
        )
    elif dataset == "baf":
        record.update(
            {
                "income": float(payload.get("income", payload.get("account_balance", amount)) or amount),
                "name_email_similarity": float(payload.get("name_email_similarity", 0.5)),
                "prev_address_months_count": float(payload.get("prev_address_months_count", -1)),
                "current_address_months_count": float(payload.get("current_address_months_count", 0)),
                "customer_age": float(payload.get("customer_age", 35)),
                "velocity_6h": float(payload.get("velocity_6h", amount)),
            }
        )
    return record


def _initial_stages() -> list[dict[str, Any]]:
    try:
        from ml.pipeline_stages import PIPELINE_STAGES

        return [
            {
                "stage": item["stage"],
                "label": item["label"],
                "status": "PENDING",
                "started_at": None,
                "completed_at": None,
                "duration_ms": None,
                "input_count": None,
                "output_count": None,
                "error": None,
            }
            for item in PIPELINE_STAGES
        ]
    except Exception:  # pragma: no cover - fallback if stage metadata unavailable
        return []


async def _enqueue_deep_job(
    db: AsyncSession,
    *,
    decision: ContinuousMlDecision,
    envelope: EventEnvelope,
    payload: dict[str, Any],
    actor_id: str,
) -> str | None:
    from app.services.job_store import create_job_with_outbox

    account_id = str(
        payload.get("sender_account_id")
        or payload.get("account_id")
        or decision.account_id
        or ""
    ).strip()
    if not account_id:
        return None
    job_uuid = uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"aegis:continuous-ml-deep:{envelope.org_id}:{envelope.event_id}",
    )
    job_id = f"ml-{job_uuid.hex[:24]}"
    backend = str(settings.EXECUTION_BACKEND or "local").strip().lower()
    if backend not in {"celery", "local"}:
        backend = "local"
    transaction_id = str(payload.get("transaction_id") or envelope.event_id)
    record, _created = await create_job_with_outbox(
        db,
        job_id=job_id,
        org_id=envelope.org_id,
        case_id=f"continuous-ml:{transaction_id}"[:100],
        account_id=account_id,
        stages=_initial_stages(),
        execution_backend=backend,
        idempotency_key=f"continuous-ml:{envelope.event_id}",
        correlation_id=str(envelope.event_id),
        actor_id=actor_id,
    )
    return record.job_id


async def score_transaction_event_from_envelope(
    db: AsyncSession, envelope: EventEnvelope
) -> ContinuousMlDecision | None:
    """Idempotently fast-path score one validated transaction event."""
    if envelope.event_type != "transaction.ingested":
        return None
    if not settings.CONTINUOUS_ML_ENABLED:
        return None
    org_uuid = uuid.UUID(str(envelope.org_id))
    event_id = str(envelope.event_id)
    existing = (
        await db.execute(
            select(ContinuousMlDecision).where(
                ContinuousMlDecision.org_id == org_uuid,
                ContinuousMlDecision.event_id == event_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing

    payload = dict(envelope.payload or {})
    dataset = _dataset()
    transaction_id = str(payload.get("transaction_id") or event_id)
    account_id = str(payload.get("sender_account_id") or payload.get("account_id") or "") or None
    actor_id = "system:continuous_ml"
    decision = ContinuousMlDecision(
        id=uuid.uuid4(),
        org_id=org_uuid,
        event_id=event_id,
        transaction_id=transaction_id,
        account_id=account_id,
        dataset=dataset,
        status="PENDING",
        flagged=False,
        latency_ms=0.0,
    )

    t0 = time.perf_counter()
    try:
        client = get_ml_client()
        result = await client.score_transaction(
            record=_dataset_record(payload, dataset),
            dataset=dataset,
            mode="realtime",
            explain=True,
        )
    except MLServiceUnavailableError as exc:
        decision.status = "UNAVAILABLE"
        decision.error = f"{type(exc).__name__}: {str(exc)[:200]}"
    except MLServiceValidationError as exc:
        decision.status = "REJECTED"
        decision.error = f"{type(exc).__name__}: {str(exc)[:200]}"
    except Exception as exc:  # noqa: BLE001 - never dead-letter a valid transaction
        decision.status = "ERROR"
        decision.error = type(exc).__name__
    else:
        score = float(result.get("fraud_score", 0.0))
        threshold = float(result.get("threshold", 0.5))
        flagged = bool(result.get("flagged", score >= threshold))
        risk_band = str(result.get("risk_band", "LOW"))[:16]
        model_name = str(result.get("model_name", "unknown"))[:64]
        model_version = str(result.get("model_version", f"{dataset}:{model_name}"))[:128]
        latency = round((time.perf_counter() - t0) * 1000.0, 2)
        now = utcnow()
        scored = MlScoredEvent(
            org_id=str(org_uuid),
            dataset=dataset,
            mode="stream",
            model_name=model_name,
            model_version=model_version,
            score=score,
            threshold=threshold,
            flagged=flagged,
            risk_band=risk_band,
            latency_ms=latency,
            top_reasons_json=list(result.get("top_reasons", []))[:20],
            record_summary_json=_record_summary(payload),
            created_by=actor_id,
            created_at=now,
        )
        db.add(scored)
        await db.flush()
        try:
            from app.events.producers import emit_scoring_event_persisted

            async with db.begin_nested():
                await emit_scoring_event_persisted(
                    db,
                    org_id=org_uuid,
                    actor_id=actor_id,
                    scored_event_id=scored.id,
                    dataset=dataset,
                    mode="stream",
                    score=score,
                    risk_band=risk_band,
                    model_name=model_name,
                    model_version=model_version,
                    flagged=flagged,
                    threshold=threshold,
                    occurred_at=now,
                )
        except Exception as exc:  # noqa: BLE001 - scoring row is still valid
            note = f"scoring_event_failed:{type(exc).__name__}"
            decision.error = f"{decision.error}; {note}" if decision.error else note
        decision.status = "SCORED"
        decision.score = score
        decision.threshold = threshold
        decision.risk_band = risk_band
        decision.flagged = flagged
        decision.ml_scored_event_id = scored.id
        decision.latency_ms = latency

        # Model fraud_score is a 0-1 probability; alert/deep thresholds are
        # configured on a 0-100 scale (e.g. 60.0 == 60%).
        score_pct = score * 100.0
        if (
            flagged
            and settings.CONTINUOUS_ML_ALERT_ENABLED
            and score_pct >= float(settings.CONTINUOUS_ML_ALERT_THRESHOLD)
        ):
            try:
                async with db.begin_nested():
                    decision.alert_id = await _create_review_alert(
                        db,
                        decision=decision,
                        envelope=envelope,
                        payload=payload,
                        actor_id=actor_id,
                    )
            except Exception as exc:  # noqa: BLE001 - alert failure must not hide the score
                decision.error = f"alert_failed:{type(exc).__name__}"

        if (
            settings.CONTINUOUS_ML_DEEP_ENABLED
            and score_pct >= float(settings.CONTINUOUS_ML_DEEP_THRESHOLD)
        ):
            try:
                async with db.begin_nested():
                    decision.deep_job_id = await _enqueue_deep_job(
                        db,
                        decision=decision,
                        envelope=envelope,
                        payload=payload,
                        actor_id=actor_id,
                    )
            except Exception as exc:  # noqa: BLE001
                note = f"deep_job_failed:{type(exc).__name__}"
                decision.error = f"{decision.error}; {note}" if decision.error else note

    if not decision.latency_ms:
        decision.latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    db.add(decision)
    await db.flush()
    return decision


async def continuous_ml_status(db: AsyncSession, org_id: Any) -> dict[str, Any]:
    org = org_id if isinstance(org_id, uuid.UUID) else uuid.UUID(str(org_id))
    rows = (
        await db.execute(
            select(ContinuousMlDecision.status, func.count(ContinuousMlDecision.id))
            .where(ContinuousMlDecision.org_id == org)
            .group_by(ContinuousMlDecision.status)
        )
    ).all()
    counts = {str(status): int(count) for status, count in rows}
    totals = (
        await db.execute(
            select(
                func.count(ContinuousMlDecision.id),
                func.coalesce(func.sum(cast(ContinuousMlDecision.flagged, Integer)), 0),
                func.count(ContinuousMlDecision.alert_id),
                func.count(ContinuousMlDecision.deep_job_id),
            ).where(ContinuousMlDecision.org_id == org)
        )
    ).one()
    dataset = _dataset()
    return {
        "org_id": str(org),
        "status": "OPERATIONAL" if settings.CONTINUOUS_ML_ENABLED else "DISABLED",
        "enabled": bool(settings.CONTINUOUS_ML_ENABLED),
        "dataset": dataset,
        "synthetic_dataset": dataset in SYNTHETIC_DATASETS,
        "alert_policy_enabled": bool(settings.CONTINUOUS_ML_ALERT_ENABLED),
        "alert_threshold": float(settings.CONTINUOUS_ML_ALERT_THRESHOLD),
        "deep_trigger_enabled": bool(settings.CONTINUOUS_ML_DEEP_ENABLED),
        "deep_trigger_threshold": float(settings.CONTINUOUS_ML_DEEP_THRESHOLD),
        "counts": counts,
        "total_decisions": int(totals[0] or 0),
        "flagged": int(totals[1] or 0),
        "alerts_created": int(totals[2] or 0),
        "deep_jobs_triggered": int(totals[3] or 0),
        "review_notice": "Continuous ML outputs are analyst-review indicators, not automated decisions.",
    }


async def list_decisions(
    db: AsyncSession,
    org_id: Any,
    *,
    status: str | None = None,
    limit: int = 100,
) -> list[ContinuousMlDecision]:
    org = org_id if isinstance(org_id, uuid.UUID) else uuid.UUID(str(org_id))
    stmt = select(ContinuousMlDecision).where(ContinuousMlDecision.org_id == org)
    if status:
        stmt = stmt.where(ContinuousMlDecision.status == status.strip().upper())
    stmt = stmt.order_by(ContinuousMlDecision.created_at.desc(), ContinuousMlDecision.id.asc()).limit(
        max(1, min(int(limit), 500))
    )
    return list((await db.execute(stmt)).scalars().all())
