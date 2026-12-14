"""AEGIS - shared ingestion + detection execution.

The upload route uses this for small batches (synchronous 200 response) and the
background job runner uses it for large batches (durable job + polling). Keeping
one implementation means both paths report exactly the same metrics, warnings
and truncation behaviour.
"""
from __future__ import annotations

import asyncio
import sqlite3
import uuid
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Callable

import pandas as pd
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.events.lifecycle import emit_alert_raised, emit_case_opened
from app.events.producers import emit_ingestion_completed, new_ingestion_context
from app.models.audit import Alert, Case, IngestionJob
from app.services.ingestion import (
    apply_investigation_risk_to_account,
    persist_transactions,
    select_analysis_accounts,
    upsert_accounts,
)
from app.services.investigation_store import persist_investigation
from app.services.pipeline_orchestrator import pipeline_orchestrator
from ml.preprocessing.csv_parser import iter_csv_chunks
from ml.preprocessing.pipeline import DataQualityPipeline, PreprocessingReport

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


async def _stream_csv(
    db: AsyncSession,
    job: IngestionJob,
    org_id: Any,
    path: str,
    total_bytes: int,
    proxy_ja3: str | None,
    progress: ProgressCallback | None,
    event_context: Any = None,
) -> tuple[pd.DataFrame, PreprocessingReport, dict[str, Any], dict[str, int], list[str], int]:
    """Persist chunks and screen the entire file for accounts to investigate."""
    report = PreprocessingReport()
    context = pd.DataFrame()
    candidates: list[str] = []
    accounts_total = 0
    chunk_size = max(1, settings.INGESTION_CSV_CHUNK_ROWS)
    batch_size = max(1, settings.INGESTION_BATCH_SIZE)
    max_rows = settings.MAX_INGEST_ROWS
    context_limit = max(1, settings.INGESTION_DETECTION_CONTEXT_ROWS)
    totals: Counter[str] = Counter({key: 0 for key in (
        "requested", "eligible", "inserted", "skipped_existing",
        "skipped_duplicate_in_file", "truncated",
    )})
    accounts = {"created": 0, "updated": 0}
    quality_points = 0.0
    bytes_read = 0
    preprocessor = DataQualityPipeline()

    def record_bytes(position: int) -> None:
        nonlocal bytes_read
        bytes_read = position

    def read_clean_chunk(chunks):
        raw = next(chunks, None)
        if raw is None:
            return None
        if proxy_ja3 and "ja3_hash" not in raw.columns:
            raw["ja3_hash"] = proxy_ja3
        return preprocessor.process(raw, file_size_bytes=total_bytes)

    def count_activity(signals: sqlite3.Connection, clean: pd.DataFrame) -> None:
        outbound = clean["sender_account_id"].value_counts()
        inbound = clean["receiver_account_id"].value_counts()
        signals.executemany(
            """INSERT INTO account_activity VALUES (?, ?, ?)
               ON CONFLICT(account) DO UPDATE SET
                 outbound = outbound + excluded.outbound,
                 inbound = inbound + excluded.inbound""",
            ((str(account), int(count), 0) for account, count in outbound.items()),
        )
        signals.executemany(
            """INSERT INTO account_activity VALUES (?, 0, ?)
               ON CONFLICT(account) DO UPDATE SET inbound = inbound + excluded.inbound""",
            ((str(account), int(count)) for account, count in inbound.items()),
        )

    def unique_transactions(
        signals: sqlite3.Connection, clean: pd.DataFrame, chunk_number: int
    ) -> pd.DataFrame:
        cursor = signals.cursor()
        keep = []
        for tx_id in clean["transaction_id"]:
            cursor.execute(
                "INSERT OR IGNORE INTO seen_transactions VALUES (?, ?)", (str(tx_id), chunk_number)
            )
            keep.append(bool(cursor.rowcount))
        return clean.loc[keep]

    def retain_rows(current: pd.DataFrame, clean: pd.DataFrame, limit: int) -> pd.DataFrame:
        if clean.empty:
            return current
        keys = pd.util.hash_pandas_object(clean["transaction_id"], index=False)
        return (
            pd.concat([current, clean.assign(_sample_key=keys.to_numpy())], ignore_index=True)
            .drop_duplicates("transaction_id")
            .nsmallest(limit, "_sample_key")
        )

    # An unnamed SQLite database spills to a temporary file and is removed on
    # close. Account screening does not keep every identifier in API memory.
    with closing(sqlite3.connect("", check_same_thread=False)) as signals, closing(iter_csv_chunks(path, chunk_size, record_bytes)) as chunks:
        signals.execute("CREATE TABLE account_activity (account TEXT PRIMARY KEY, outbound INTEGER, inbound INTEGER)")
        signals.execute("CREATE TABLE seen_transactions (id TEXT PRIMARY KEY, chunk_number INTEGER)")
        chunk_number = 0
        while (result := await asyncio.to_thread(read_clean_chunk, chunks)) is not None:
            chunk_number += 1
            clean, part = result
            if not part.schema_findings.get("valid", False):
                report = part
                context = pd.DataFrame()
                break
            if not report.schema_findings:
                report.schema_findings = part.schema_findings
            if not clean.empty:
                unique = await asyncio.to_thread(unique_transactions, signals, clean, chunk_number)
                repeated = len(clean) - len(unique)
                clean = unique
                part.duplicates_detected += repeated
                part.records_valid -= repeated
                part.records_rejected += repeated
                part.rejection_reason_counts["duplicate_transaction_id"] += repeated
            else:
                repeated = 0
            for field in (
                "records_received", "records_valid", "records_rejected",
                "duplicates_detected", "missing_values_detected", "invalid_amounts",
                "timestamp_format_errors", "unknown_entities",
            ):
                setattr(report, field, getattr(report, field) + getattr(part, field))
            for reason, count in part.rejection_reason_counts.items():
                report.rejection_reason_counts[reason] += count
            report.sample_errors.extend(part.sample_errors[: max(0, 5 - len(report.sample_errors))])
            report.rejection_reasons.extend(part.rejection_reasons[: max(0, 20 - len(report.rejection_reasons))])
            quality_points += max(0.0, part.quality_score * part.records_received - repeated * 110)
            eligible = clean if max_rows <= 0 else clean.head(max(0, max_rows - totals["eligible"]))
            written = await persist_transactions(
                db,
                org_id,
                eligible,
                batch_size=batch_size,
                event_context=event_context,
            )
            totals.update({key: written[key] for key in totals})
            omitted = len(clean) - len(eligible)
            totals.update(requested=omitted, truncated=omitted)
            changed = await upsert_accounts(db, org_id, written["activity"], batch_size=batch_size)
            for key in accounts:
                accounts[key] += changed[key]

            percent = 15 + int(14 * min(1.0, bytes_read / max(1, total_bytes)))
            _notify(
                progress, "PERSISTING", percent,
                f"Validated {report.records_received:,} CSV rows; wrote {totals['inserted']:,} new transactions...",
            )

            if not clean.empty:
                await asyncio.to_thread(count_activity, signals, clean)
                context = await asyncio.to_thread(retain_rows, context, clean, context_limit)

        accounts_total = signals.execute("SELECT count(*) FROM account_activity").fetchone()[0]
        if report.records_received and report.schema_findings.get("valid", False):
            report.schema_findings["row_count"] = report.records_received
            report.quality_score = round(quality_points / report.records_received, 1)
            report.quality_grade = next(
                grade for minimum, grade in ((90, "EXCELLENT"), (75, "GOOD"), (50, "MARGINAL"), (0, "POOR"))
                if report.quality_score >= minimum
            )
            report.summary = (
                f"Processed {report.records_received} records: {report.records_valid} valid, "
                f"{report.records_rejected} rejected. Data Quality Score: {report.quality_score}% ({report.quality_grade})."
            )
        if not context.empty and report.schema_findings.get("valid", False):
            # The CSV write is atomic through the first pass. Release the
            # writer before rescanning the file for investigation evidence.
            job.total_records = report.records_received
            job.valid_records = report.records_valid
            job.quality_score = report.quality_score
            await db.commit()
        if len(context) < report.records_valid and effective_analysis_limit():
            _notify(progress, "SCREENING", 30, "Ranking accounts by incoming and outgoing CSV activity...")

            def rank_accounts() -> list[str]:
                rows = signals.execute(
                    """SELECT account FROM account_activity
                       WHERE inbound > 0 AND outbound > 0
                       ORDER BY min(inbound, outbound) DESC, account
                       LIMIT ?""",
                    (effective_analysis_limit(),),
                )
                return [account for (account,) in rows]

            candidates = await asyncio.to_thread(rank_accounts)
            if candidates:
                _notify(progress, "SCREENING", 32, "Collecting transactions for shortlisted accounts...")
                targeted = pd.DataFrame()
                bytes_read = 0

                def collect_history(clean: pd.DataFrame, chunk_number: int) -> pd.DataFrame:
                    matching = clean["sender_account_id"].isin(candidates) | clean["receiver_account_id"].isin(candidates)
                    incident = clean.loc[matching]
                    if report.duplicates_detected:
                        cursor = signals.cursor()
                        keep = [
                            cursor.execute(
                                "SELECT chunk_number FROM seen_transactions WHERE id = ?", (str(tx_id),)
                            ).fetchone() == (chunk_number,)
                            for tx_id in incident["transaction_id"]
                        ]
                        incident = incident.loc[keep]
                    return retain_rows(targeted, incident, context_limit)

                with closing(iter_csv_chunks(path, chunk_size, record_bytes)) as history:
                    chunk_number = 0
                    while (result := await asyncio.to_thread(read_clean_chunk, history)) is not None:
                        chunk_number += 1
                        clean, _ = result
                        if not clean.empty:
                            targeted = await asyncio.to_thread(collect_history, clean, chunk_number)
                        percent = 32 + int(5 * min(1.0, bytes_read / max(1, total_bytes)))
                        _notify(progress, "SCREENING", percent, "Collecting transactions for shortlisted accounts...")
                context = pd.concat([targeted, context], ignore_index=True).drop_duplicates("transaction_id").head(context_limit)

    if not context.empty:
        context = context.drop(columns="_sample_key").sort_values("timestamp").reset_index(drop=True)
    return context, report, {**totals, "max_rows": max_rows, "batch_size": batch_size}, accounts, candidates, accounts_total


async def run_ingestion_pipeline(
    db: AsyncSession,
    *,
    job: IngestionJob,
    org_id: Any,
    filename: str,
    total_bytes: int,
    df: pd.DataFrame | None = None,
    csv_path: str | None = None,
    proxy_ja3: str | None = None,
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
    # Off by default: with the flags off this returns None and every event branch
    # below is skipped, so the v2 behaviour and timings are unchanged.
    event_context = new_ingestion_context(
        org_id=org_id,
        job_id=job.id,
        actor_id=actor_id,
        filename=filename,
        source="csv_stream" if csv_path is not None else "dataframe",
    )
    candidates: list[str] = []
    accounts_total = 0
    if csv_path is not None:
        clean_df, report, persist_meta, account_meta, candidates, accounts_total = await _stream_csv(
            db, job, org_id, csv_path, total_bytes, proxy_ja3, progress, event_context
        )
    else:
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

    if csv_path is None:
        _notify(progress, "PERSISTING", 15, f"Persisting {len(clean_df):,} transactions...")
        persist_meta = await persist_transactions(
            db,
            org_id,
            clean_df,
            batch_size=max(1, settings.INGESTION_BATCH_SIZE),
            max_rows=settings.MAX_INGEST_ROWS,
            progress_callback=_persist_progress,
            event_context=event_context,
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
    if csv_path is None:
        accounts_total = len(accounts_set)
    analysis_limit = effective_analysis_limit()
    context_sampled = csv_path is not None and len(clean_df) < report.records_valid
    analysis_accounts, analysis_truncated = select_analysis_accounts(
        accounts_set, analysis_limit
    )
    if candidates:
        preferred = [account for account in candidates if account in accounts_set]
        remaining = sorted(accounts_set.difference(preferred))
        analysis_accounts = (preferred + remaining)[:analysis_limit]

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
                org_id=str(org_id),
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
                    await emit_case_opened(
                        db,
                        c,
                        actor_id=actor_id,
                        account_ids=[acc_id],
                        reason="CRITICAL multi-layer risk during ingestion",
                        correlation_id=getattr(job, "correlation_id", None),
                    )
                await emit_alert_raised(
                    db,
                    alert,
                    source="ingestion_pipeline",
                    actor_id=actor_id,
                    correlation_id=getattr(job, "correlation_id", None),
                )
        except Exception as exc:  # noqa: BLE001 - one bad account must not abort the batch
            analysis_errors.append(
                {"account_id": acc_id, "error": f"{type(exc).__name__}: {exc}"}
            )
        if commit_every_accounts and index % commit_every_accounts == 0:
            await db.commit()

    await db.commit()
    _notify(progress, "FINALIZING", 97, "Recording ingestion audit event...")

    warnings: list[str] = []
    if context_sampled:
        warnings.append(
            f"Detailed detection used a context of {len(clean_df):,} transaction rows. "
            "Accounts and links outside that context may require a separate investigation."
        )
    if persist_meta["truncated"]:
        warnings.append(
            f"{persist_meta['truncated']} rows were not persisted because "
            f"MAX_INGEST_ROWS={persist_meta['max_rows']}."
        )
    if len(analysis_accounts) < accounts_total:
        warnings.append(
            f"Only {len(analysis_accounts)} of {accounts_total} accounts received detailed analysis "
            f"(effective account limit: {analysis_limit or 'unlimited'})."
        )
    if analysis_errors:
        warnings.append(
            f"{len(analysis_errors)} account(s) failed analysis; see analysis_errors."
        )

    from app.services.audit_log import append_event

    completed_event = await emit_ingestion_completed(
        db,
        event_context,
        totals=persist_meta,
        accounts_created=account_meta["created"],
        accounts_updated=account_meta["updated"],
        accounts_analyzed=len(analysis_accounts),
        analysis_errors=len(analysis_errors),
        quality_grade=report.quality_grade,
    )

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
                "accounts_analysis_truncated": analysis_truncated or context_sampled,
                "detection_context_rows": len(clean_df),
                "analysis_errors": len(analysis_errors),
                "quality_grade": report.quality_grade,
            },
            description=f"Ingested {filename} and ran multi-layer analysis.",
        )
        await db.commit()
    elif completed_event:
        # No audit actor (internal caller): commit just the completion event.
        await db.commit()

    # New transactions change the baseline/recent windows, so drop the cached
    # tenant drift result rather than serving it for the full TTL.
    from app.api.v1.system_health import invalidate_drift_cache

    invalidate_drift_cache(org_id)

    return {
        "status": "success",
        "filename": filename,
        "summary": f"Successfully processed \"{filename}\". Ingestion and multi-layer analysis executed.",
        "metrics": {
            "transactions_processed": report.records_valid,
            "transactions_inserted": persist_meta["inserted"],
            "transactions_skipped_existing": persist_meta["skipped_existing"],
            "transactions_skipped_duplicate_in_file": persist_meta[
                "skipped_duplicate_in_file"
            ],
            "transactions_truncated": persist_meta["truncated"],
            "accounts_created": account_meta["created"],
            "accounts_updated": account_meta["updated"],
            "accounts_analyzed": len(analysis_accounts),
            "accounts_analysis_truncated": analysis_truncated or context_sampled,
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
            "accounts_total": accounts_total,
            "context_rows": len(clean_df),
            "context_sampled": context_sampled,
            "truncated": analysis_truncated or context_sampled,
            "errors": analysis_errors,
        },
        "warnings": warnings,
        "data_quality": report.to_dict(),
        "rejection_reason_counts": report.rejection_reason_counts,
        "sample_errors": report.sample_errors,
    }
