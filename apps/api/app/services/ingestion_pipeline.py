"""AEGIS - shared ingestion + detection execution.

The upload route uses this for small batches (synchronous 200 response) and the
background job runner uses it for large batches (durable job + polling). Keeping
one implementation means both paths report exactly the same metrics, warnings
and truncation behaviour.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.audit import Alert, Case, IngestionJob
from app.services.ingestion import (
    apply_investigation_risk_to_account,
    persist_transactions,
    select_analysis_accounts,
    upsert_accounts,
)
from app.services.investigation_store import persist_investigation
from app.services.pipeline_orchestrator import pipeline_orchestrator
from ml.preprocessing.pipeline import DataQualityPipeline

ProgressCallback = Callable[[str, int, str], None]


class IngestionDatasetError(Exception):
    """A schema/data-quality failure that should be reported, not retried."""

    def __init__(self, message: str, detail: dict[str, Any]):
        self.message = message
        self.detail = detail
        super().__init__(message)


def effective_analysis_limit() -> int:
    """Smallest explicit analysis cap, or 0 for "no limit".

    ``MAX_ANALYZED_ACCOUNTS`` is the operator-wide setting; the bulk-ingestion
    guard exists so a 250 MB upload cannot silently schedule tens of thousands
    of per-account investigations. Either can be set to 0 to defer to the other.
    """
    limits = [
        value
        for value in (
            int(settings.MAX_ANALYZED_ACCOUNTS or 0),
            int(settings.INGESTION_ANALYSIS_MAX_ACCOUNTS or 0),
        )
        if value > 0
    ]
    return min(limits) if limits else 0


def _notify(callback: ProgressCallback | None, stage: str, percent: int, label: str) -> None:
    if callback is None:
        return
    try:
        callback(stage, max(0, min(100, int(percent))), label)
    except Exception:
        # Progress reporting must never fail an ingestion.
        pass


async def run_ingestion_pipeline(
    db: AsyncSession,
    *,
    job: IngestionJob,
    org_id: Any,
    filename: str,
    total_bytes: int,
    df: pd.DataFrame,
    progress: ProgressCallback | None = None,
    actor_id: str | None = None,
    actor_email: str | None = None,
    commit_every_accounts: int = 5,
) -> dict[str, Any]:
    """Validate, persist and run the bounded multi-layer analysis.

    Raises :class:`IngestionDatasetError` when the dataset is structurally
    invalid. Any other exception is a genuine execution error and is surfaced
    to the caller as-is.
    """
    _notify(progress, "VALIDATING", 5, "Validating schema and data quality...")
    preprocessor = DataQualityPipeline()
    clean_df, report = await asyncio.to_thread(
        preprocessor.process, df, file_size_bytes=total_bytes
    )

    job.total_records = int(report.records_received or 0)
    job.valid_records = int(report.records_valid or 0)
    job.quality_score = report.quality_score

    if clean_df.empty or not report.schema_findings.get("valid", False):
        raise IngestionDatasetError(
            f"Dataset validation failed: {report.summary}",
            {
                "message": f"Dataset validation failed: {report.summary}",
                "error_code": "SCHEMA_VALIDATION_FAILED",
                "validation": report.schema_findings,
                "rejection_reasons": report.rejection_reasons,
                "rejection_reason_counts": report.rejection_reason_counts,
                "sample_errors": report.sample_errors,
                "records_processed": report.records_received,
                "records_valid": report.records_valid,
                "records_rejected": report.records_rejected,
                "quality_score": report.quality_score,
                "quality_grade": report.quality_grade,
                "filename": filename,
                "file_size_bytes": total_bytes,
            },
        )

    def _persist_progress(done: int, total: int) -> None:
        share = (done / total) if total else 1.0
        _notify(
            progress,
            "PERSISTING",
            15 + int(20 * share),
            f"Persisting transactions ({done:,} of {total:,})...",
        )

    _notify(progress, "PERSISTING", 15, f"Persisting {len(clean_df):,} transactions...")
    persist_meta = await persist_transactions(
        db,
        org_id,
        clean_df,
        batch_size=max(1, settings.INGESTION_BATCH_SIZE),
        max_rows=settings.MAX_INGEST_ROWS,
        progress_callback=_persist_progress,
    )
    account_meta = await upsert_accounts(
        db,
        org_id,
        persist_meta["activity"],
        batch_size=max(1, settings.INGESTION_BATCH_SIZE),
    )
    # Commit the data write before the long analysis phase so the rows are
    # visible to the rest of the console while detection is still running.
    await db.commit()

    accounts_set = set(clean_df["sender_account_id"]).union(
        set(clean_df["receiver_account_id"])
    )
    analysis_limit = effective_analysis_limit()
    analysis_accounts, analysis_truncated = select_analysis_accounts(
        accounts_set, analysis_limit
    )

    anomalies_count = 0
    networks_count = 0
    alerts_count = 0
    cases_count = 0
    analysis_errors: list[dict[str, str]] = []

    batch_ctx = None
    if analysis_accounts:
        _notify(progress, "CONTEXT", 38, "Building batch detection context...")
        batch_ctx = await asyncio.to_thread(
            pipeline_orchestrator.build_context,
            clean_df,
            clean_df=clean_df,
            quality_report=report,
            include_feature_context=True,
        )

    total_accounts = len(analysis_accounts)
    for index, acc_id in enumerate(analysis_accounts, start=1):
        _notify(
            progress,
            "ANALYSIS",
            40 + int(55 * (index - 1) / max(1, total_accounts)),
            f"Analyzing account {index} of {total_accounts} (risk, graph, evidence)...",
        )
        try:
            inv = await asyncio.to_thread(
                pipeline_orchestrator.run_account_investigation,
                acc_id,
                clean_df,
                None,
                None,
                batch_ctx,
            )
            profile = inv.get("risk_profile", {})
            score = profile.get("composite_score", 0.0)
            risk_lvl = profile.get("risk_level", "LOW")

            await persist_investigation(db, org_id, inv)
            await apply_investigation_risk_to_account(db, org_id, acc_id, inv)

            if score >= 40.0:
                anomalies_count += 1
            if inv.get("graph_evidence", {}).get("score", 0.0) >= 35.0:
                networks_count += 1
            if risk_lvl in ["CRITICAL", "HIGH"]:
                alerts_count += 1
                alert = Alert(
                    org_id=org_id,
                    alert_type="MULTI_LAYER_MULE_RISK",
                    severity=risk_lvl,
                    status="NEW",
                    title=f"AEGIS Multi-Layer Alert: High Risk Account {acc_id}",
                    description=f"Composite risk {score}/100. Observed across Temporal and Graph layers.",
                    entity_type="ACCOUNT",
                    entity_id=acc_id,
                    risk_score=score,
                    risk_level=risk_lvl,
                )
                db.add(alert)

                if risk_lvl == "CRITICAL":
                    cases_count += 1
                    c = Case(
                        org_id=org_id,
                        case_number=(
                            f"CASE-{datetime.now(timezone.utc).strftime('%Y%m%d')}-"
                            f"{acc_id[-4:]}-{uuid.uuid4().hex[:6].upper()}"
                        ),
                        title=f"Coordinated Laundering Ring Investigation: {acc_id}",
                        description=f"Critical risk {score}/100 verified across Temporal, Behavioral, and Graph layers.",
                        status="OPEN",
                        priority="HIGH",
                    )
                    db.add(c)
        except Exception as exc:  # noqa: BLE001 - one bad account must not abort the batch
            analysis_errors.append(
                {"account_id": acc_id, "error": f"{type(exc).__name__}: {exc}"}
            )
        if commit_every_accounts and index % commit_every_accounts == 0:
            await db.commit()

    await db.commit()
    _notify(progress, "FINALIZING", 97, "Recording ingestion audit event...")

    warnings: list[str] = []
    if persist_meta["truncated"]:
        warnings.append(
            f"{persist_meta['truncated']} rows were not persisted because "
            f"MAX_INGEST_ROWS={persist_meta['max_rows']}."
        )
    if analysis_truncated:
        warnings.append(
            f"Only {len(analysis_accounts)} of {len(accounts_set)} accounts were "
            f"analyzed because MAX_ANALYZED_ACCOUNTS="
            f"{settings.MAX_ANALYZED_ACCOUNTS} and "
            f"INGESTION_ANALYSIS_MAX_ACCOUNTS="
            f"{settings.INGESTION_ANALYSIS_MAX_ACCOUNTS} "
            f"(effective limit {analysis_limit})."
        )
    if analysis_errors:
        warnings.append(
            f"{len(analysis_errors)} account(s) failed analysis; see analysis_errors."
        )

    from app.services.audit_log import append_event

    if actor_id and actor_email:
        await append_event(
            db,
            org_id=org_id,
            actor_id=actor_id,
            actor_email=actor_email,
            action="DATA_INGESTION",
            entity_type="INGESTION_JOB",
            entity_id=str(job.id),
            payload={
                "filename": filename,
                "file_size_bytes": total_bytes,
                "transactions_inserted": persist_meta["inserted"],
                "transactions_truncated": persist_meta["truncated"],
                "accounts_analyzed": len(analysis_accounts),
                "accounts_analysis_truncated": analysis_truncated,
                "analysis_errors": len(analysis_errors),
                "quality_grade": report.quality_grade,
            },
            description=f"Ingested {filename} and ran multi-layer analysis.",
        )
        await db.commit()

    return {
        "status": "success",
        "filename": filename,
        "summary": f"Successfully processed \"{filename}\". Ingestion and multi-layer analysis executed.",
        "metrics": {
            "transactions_processed": len(clean_df),
            "transactions_inserted": persist_meta["inserted"],
            "transactions_skipped_existing": persist_meta["skipped_existing"],
            "transactions_skipped_duplicate_in_file": persist_meta[
                "skipped_duplicate_in_file"
            ],
            "transactions_truncated": persist_meta["truncated"],
            "accounts_created": account_meta["created"],
            "accounts_updated": account_meta["updated"],
            "accounts_analyzed": len(analysis_accounts),
            "accounts_analysis_truncated": analysis_truncated,
            "anomalies_detected": anomalies_count,
            "suspicious_networks": networks_count,
            "verified_alerts": alerts_count,
            "cases_generated": cases_count,
        },
        "ingestion": {
            "requested": persist_meta["requested"],
            "eligible": persist_meta["eligible"],
            "inserted": persist_meta["inserted"],
            "skipped_existing": persist_meta["skipped_existing"],
            "skipped_duplicate_in_file": persist_meta["skipped_duplicate_in_file"],
            "truncated": persist_meta["truncated"],
            "batch_size": persist_meta["batch_size"],
        },
        "analysis": {
            "accounts_selected": len(analysis_accounts),
            "accounts_total": len(accounts_set),
            "truncated": analysis_truncated,
            "errors": analysis_errors,
        },
        "warnings": warnings,
        "data_quality": report.to_dict(),
        "rejection_reason_counts": report.rejection_reason_counts,
        "sample_errors": report.sample_errors,
    }
