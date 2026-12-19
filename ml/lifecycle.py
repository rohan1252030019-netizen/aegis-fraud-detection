"""AEGIS - Lightweight Model Lifecycle Management (MLOps).

Synchronizes on-disk SHA-256 verified artifacts with database-backed governance
records supporting explicit approval, active deployment switching, rollback, and
integrity rejection on unverified or tampered checkpoints.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mlops import ModelLifecycleRecord
from ml.registry import ModelRegistry

VALID_STAGES = ("CANDIDATE", "STAGING", "APPROVED", "ACTIVE", "ROLLED_BACK", "REJECTED")


def _trigger_live_inference_reload() -> None:
    try:
        from app.services.pipeline_orchestrator import pipeline_orchestrator
        pipeline_orchestrator.reload_active_models()
    except Exception:
        pass


async def sync_registry_records(
    db: AsyncSession, registry: ModelRegistry | None = None
) -> list[dict[str, Any]]:
    """Ensure every verified/known model snapshot has a governance record in DB."""
    reg = registry or ModelRegistry()
    snap = reg.snapshot()
    rows_out: list[dict[str, Any]] = []

    for key, model in snap.items():
        rec = (
            await db.execute(
                select(ModelLifecycleRecord).where(
                    ModelLifecycleRecord.model_key == key,
                    ModelLifecycleRecord.version == model.version,
                )
            )
        ).scalar_one_or_none()
        art = model.artifact or {}
        ver_status = art.get("verification_status")
        is_verified_artifact = ver_status == "VERIFIED" or art.get("kind") in {
            "deterministic_rules",
            "deterministic_formula",
        }
        default_stage = "ACTIVE" if (model.deployment_status == "SERVING" and is_verified_artifact) else (
            "REJECTED" if not is_verified_artifact else "CANDIDATE"
        )
        cal = model.calibration or {}
        cal_status = "CALIBRATED" if cal.get("probability_calibrated") else "UNAVAILABLE"

        if rec is None:
            rec = ModelLifecycleRecord(
                model_key=key,
                version=model.version,
                stage=default_stage,
                is_active=default_stage == "ACTIVE",
                artifact_path=art.get("path"),
                artifact_sha256=art.get("sha256"),
                dataset_lineage_sha256=(model.training or {}).get("feature_matrix_sha256"),
                calibration_status=cal_status,
                metrics_json=model.metrics,
                approval_notes=model.notes,
            )
            db.add(rec)
            await db.flush()
        else:
            rec.artifact_path = art.get("path")
            rec.artifact_sha256 = art.get("sha256")
            rec.calibration_status = cal_status
            rec.metrics_json = model.metrics
            if not is_verified_artifact and rec.is_active:
                # Fail closed if artifact integrity degraded on disk.
                rec.is_active = False
                rec.stage = "REJECTED"
                rec.approval_notes = f"Auto-deactivated: artifact verification={ver_status}."
                await db.flush()

        # Server-defaulted/onupdate columns are expired after flush; reload them
        # in the async context before serialising (avoids MissingGreenlet on lazy load).
        await db.refresh(rec)
        rows_out.append(lifecycle_to_dict(rec))
    return rows_out


def _assert_artifact_integrity(reg: ModelRegistry, model_key: str) -> Any:
    snap = reg.snapshot()
    model = snap.get(model_key)
    if model is None:
        raise ValueError(f"Unknown model_key '{model_key}'.")
    art = model.artifact or {}
    if art.get("kind") in {"deterministic_rules", "deterministic_formula"}:
        return model
    if art.get("verification_status") != "VERIFIED":
        raise ValueError(
            f"Refusing lifecycle promotion for '{model_key}': artifact integrity is "
            f"{art.get('verification_status')} ({art.get('reason')})."
        )
    if model.deployment_status == "NOT_PROMOTED":
        raise ValueError(
            f"Refusing lifecycle promotion for '{model_key}': artifact integrity gate failed; "
            f"model has not passed empirical promotion criteria (status={model.deployment_status})."
        )
    return model


async def approve_model_version(
    db: AsyncSession,
    model_key: str,
    version: str,
    *,
    actor_email: str,
    notes: str = "",
    registry: ModelRegistry | None = None,
) -> ModelLifecycleRecord:
    reg = registry or ModelRegistry()
    await sync_registry_records(db, reg)
    model = _assert_artifact_integrity(reg, model_key)

    rec = (
        await db.execute(
            select(ModelLifecycleRecord).where(
                ModelLifecycleRecord.model_key == model_key,
                ModelLifecycleRecord.version == version,
            )
        )
    ).scalar_one_or_none()
    if rec is None:
        raise ValueError(f"Version {version} not registered for {model_key}.")

    now = datetime.now(timezone.utc)
    rec.stage = "APPROVED" if not rec.is_active else "ACTIVE"
    rec.artifact_sha256 = (model.artifact or {}).get("sha256")
    rec.approved_by = actor_email
    rec.approved_at = now
    if notes:
        rec.approval_notes = notes
    await db.flush()
    return rec


async def activate_model_version(
    db: AsyncSession,
    model_key: str,
    version: str,
    *,
    actor_email: str,
    registry: ModelRegistry | None = None,
) -> ModelLifecycleRecord:
    reg = registry or ModelRegistry()
    await sync_registry_records(db, reg)
    _assert_artifact_integrity(reg, model_key)

    rec = (
        await db.execute(
            select(ModelLifecycleRecord).where(
                ModelLifecycleRecord.model_key == model_key,
                ModelLifecycleRecord.version == version,
            )
        )
    ).scalar_one_or_none()
    if rec is None:
        raise ValueError(f"Version {version} not registered for {model_key}.")
    if rec.stage not in {"APPROVED", "ACTIVE", "ROLLED_BACK"}:
        raise ValueError(
            f"Model {model_key}@{version} must be APPROVED before activation (current stage={rec.stage})."
        )

    await db.execute(
        update(ModelLifecycleRecord)
        .where(
            ModelLifecycleRecord.model_key == model_key,
            ModelLifecycleRecord.is_active.is_(True),
        )
        .values(is_active=False, stage="ROLLED_BACK")
    )
    rec.is_active = True
    rec.stage = "ACTIVE"
    if not rec.approved_by:
        rec.approved_by = actor_email
        rec.approved_at = datetime.now(timezone.utc)
    await db.flush()
    _trigger_live_inference_reload()
    return rec


async def rollback_model_version(
    db: AsyncSession,
    model_key: str,
    *,
    actor_email: str,
    target_version: str | None = None,
    registry: ModelRegistry | None = None,
) -> ModelLifecycleRecord:
    reg = registry or ModelRegistry()
    await sync_registry_records(db, reg)
    _assert_artifact_integrity(reg, model_key)

    rows = list(
        (
            await db.execute(
                select(ModelLifecycleRecord)
                .where(ModelLifecycleRecord.model_key == model_key)
                .order_by(ModelLifecycleRecord.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    current_active = next((r for r in rows if r.is_active), None)
    candidate = None
    if target_version:
        candidate = next((r for r in rows if r.version == target_version), None)
    else:
        candidate = next(
            (r for r in rows if not r.is_active and r.stage in {"APPROVED", "ROLLED_BACK"}),
            None,
        )
    if candidate is None:
        raise ValueError(f"No prior approved/rollback target version exists for {model_key}.")

    if current_active is not None:
        current_active.is_active = False
        current_active.stage = "ROLLED_BACK"
    candidate.is_active = True
    candidate.stage = "ACTIVE"
    candidate.approval_notes = f"Rolled back to {candidate.version} by {actor_email}."
    await db.flush()
    _trigger_live_inference_reload()
    return candidate


def lifecycle_to_dict(rec: ModelLifecycleRecord) -> dict[str, Any]:
    return {
        "id": str(rec.id),
        "model_key": rec.model_key,
        "version": rec.version,
        "stage": rec.stage,
        "is_active": rec.is_active,
        "artifact_path": rec.artifact_path,
        "artifact_sha256": rec.artifact_sha256,
        "dataset_lineage_sha256": rec.dataset_lineage_sha256,
        "calibration_status": rec.calibration_status,
        "metrics": rec.metrics_json or {},
        "approval_notes": rec.approval_notes,
        "approved_by": rec.approved_by,
        "approved_at": rec.approved_at.isoformat() if rec.approved_at else None,
        "updated_at": rec.updated_at.isoformat() if rec.updated_at else None,
    }
