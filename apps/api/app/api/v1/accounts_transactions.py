"""AEGIS - Accounts and Transactions API"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Optional
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import PlainTextResponse
import pandas as pd
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import (
    CurrentAuth,
    WriteAuth,
    require_org,
)
from app.db.database import get_db
from app.models.transaction import Account, Transaction
from app.services.ingestion import validate_upload_filename
from ml.preprocessing.schema_adapter import (
    CANONICAL_REQUIRED_COLUMNS,
    DatasetSchemaAdapter,
    MAX_FILE_SIZE_BYTES,
)

router = APIRouter()


@router.get("/accounts")
async def list_accounts(
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    risk_level: Optional[str] = None,
    classification: Optional[str] = None,
    search: Optional[str] = None,
):
    q = select(Account)
    q = q.where(Account.org_id == require_org(auth))
    if risk_level:
        q = q.where(Account.risk_level == risk_level)
    if classification:
        q = q.where(Account.classification == classification)
    if search:
        q = q.where(Account.account_id.ilike(f"%{search}%"))

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    q = q.order_by(Account.composite_risk_score.desc()).offset((page - 1) * page_size).limit(page_size)
    items = (await db.execute(q)).scalars().all()

    return {
        "items": [
            {
                "id": str(a.id),
                "account_id": a.account_id,
                "classification": a.classification,
                "risk_level": a.risk_level,
                "composite_risk_score": a.composite_risk_score,
                "total_transactions": a.total_transactions,
                "total_sent": float(a.total_sent),
                "total_received": float(a.total_received),
                "is_watchlisted": a.is_watchlisted,
            }
            for a in items
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/accounts/{account_id}")
async def get_account(account_id: str, auth: CurrentAuth, db: AsyncSession = Depends(get_db)):
    q = select(Account).where(Account.account_id == account_id)
    q = q.where(Account.org_id == require_org(auth))
    acc = (await db.execute(q)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found")

    return {
        "id": str(acc.id),
        "account_id": acc.account_id,
        "classification": acc.classification,
        "risk_level": acc.risk_level,
        "individual_risk_score": acc.individual_risk_score,
        "network_risk_score": acc.network_risk_score,
        "composite_risk_score": acc.composite_risk_score,
        "total_transactions": acc.total_transactions,
        "total_sent": float(acc.total_sent),
        "total_received": float(acc.total_received),
        "first_seen": acc.first_seen.isoformat() if acc.first_seen else None,
        "last_seen": acc.last_seen.isoformat() if acc.last_seen else None,
        "is_watchlisted": acc.is_watchlisted,
    }


@router.get("/transactions")
async def list_transactions(
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    account_id: Optional[str] = None,
    is_flagged: Optional[bool] = None,
):
    q = select(Transaction)
    q = q.where(Transaction.org_id == require_org(auth))
    if account_id:
        q = q.where(
            or_(
                Transaction.sender_account_id == account_id,
                Transaction.receiver_account_id == account_id,
            )
        )
    if is_flagged is not None:
        q = q.where(Transaction.is_flagged == is_flagged)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    q = q.order_by(Transaction.timestamp.desc()).offset((page - 1) * page_size).limit(page_size)
    items = (await db.execute(q)).scalars().all()

    return {
        "items": [
            {
                "id": str(t.id),
                "transaction_id": t.transaction_id,
                "sender_account_id": t.sender_account_id,
                "receiver_account_id": t.receiver_account_id,
                "amount": float(t.amount),
                "currency": t.currency,
                "timestamp": t.timestamp.isoformat() if t.timestamp else None,
                "is_flagged": t.is_flagged,
                "risk_score": t.risk_score,
                "risk_level": t.risk_level,
            }
            for t in items
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


@router.get("/upload/sample", response_class=PlainTextResponse)
async def get_sample_csv(auth: CurrentAuth):
    """Returns a production-grade synthetic AEGIS canonical transaction CSV dataset."""
    sample_csv = (
        "transaction_id,sender_account_id,receiver_account_id,amount,currency,timestamp,transaction_type,beneficiary_id,merchant_id,device_id,ip_address,location,channel,account_balance\n"
        "TX_SMP_1001,ACC_1025,ACC_1001,48500.00,INR,2026-09-14T09:15:22Z,TRANSFER,BEN_901,MERCH_01,DEV_ANDROID_991,192.168.1.45,Mumbai,MOBILE_BANKING,150000.00\n"
        "TX_SMP_1002,ACC_1025,ACC_1002,49200.00,INR,2026-09-14T09:18:45Z,TRANSFER,BEN_902,MERCH_01,DEV_ANDROID_991,192.168.1.45,Mumbai,MOBILE_BANKING,101500.00\n"
        "TX_SMP_1003,ACC_1025,ACC_1003,49800.00,INR,2026-09-14T09:22:10Z,TRANSFER,BEN_903,MERCH_01,DEV_ANDROID_991,192.168.1.45,Mumbai,MOBILE_BANKING,52300.00\n"
        "TX_SMP_1004,ACC_1001,ACC_1035,48000.00,INR,2026-09-14T10:05:00Z,TRANSFER,BEN_904,MERCH_02,DEV_IOS_332,192.168.1.78,Pune,ONLINE_NETBANKING,48500.00\n"
        "TX_SMP_1005,ACC_1002,ACC_1035,48800.00,INR,2026-09-14T10:12:30Z,TRANSFER,BEN_904,MERCH_02,DEV_IOS_334,192.168.1.80,Pune,ONLINE_NETBANKING,49200.00\n"
        "TX_SMP_1006,ACC_1003,ACC_1035,49400.00,INR,2026-09-14T10:18:15Z,TRANSFER,BEN_904,MERCH_02,DEV_IOS_338,192.168.1.85,Pune,ONLINE_NETBANKING,49800.00\n"
        "TX_SMP_1007,ACC_1035,ACC_1025,145000.00,INR,2026-09-14T11:45:00Z,TRANSFER,BEN_999,MERCH_03,DEV_DESKTOP_11,10.0.0.12,Delhi,CORPORATE_API,146200.00\n"
    )
    return PlainTextResponse(
        content=sample_csv,
        headers={"Content-Disposition": 'attachment; filename="aegis_canonical_sample_transactions.csv"'},
    )


@router.post("/upload/validate")
async def pre_validate_dataset(
    auth: WriteAuth,
    file: UploadFile = File(...),
):
    """
    Lightweight, streaming schema inspector. Validates file size (250MB limit) and
    detects dataset schema format, missing canonical fields, and column mappings
    without loading entire dataset into memory or mutating the database.
    """
    filename = file.filename if file.filename is not None else "upload.csv"
    ok_name, ext, name_error = validate_upload_filename(filename)
    if not ok_name:
        return {
            "valid": False,
            "errors": [name_error],
            "detected_format": "UNSUPPORTED_EXTENSION" if ext else "INVALID_FILENAME",
            "detected_columns": [],
            "missing_required_columns": list(CANONICAL_REQUIRED_COLUMNS),
            "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
        }

    # Stream first chunk (up to 1MB) for inspection while tracking file size
    chunk_size = 1024 * 1024  # 1MB
    first_chunk = bytearray()
    total_bytes = 0

    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total_bytes += len(chunk)
        if len(first_chunk) < chunk_size:
            remaining = chunk_size - len(first_chunk)
            first_chunk.extend(chunk[:remaining])
        if total_bytes > MAX_FILE_SIZE_BYTES:
            # File too large, abort immediately!
            return {
                "valid": False,
                "file_size_bytes": total_bytes,
                "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
                "detected_format": "UNKNOWN",
                "detected_columns": [],
                "missing_required_columns": list(CANONICAL_REQUIRED_COLUMNS),
                "errors": [
                    f"File exceeds the 250 MB AEGIS ingestion limit. "
                    f"Uploaded size: {total_bytes / (1024 * 1024):.2f} MB, Maximum allowed: 250.00 MB."
                ],
                "warnings": [],
            }

    if total_bytes == 0:
        return {
            "valid": False,
            "file_size_bytes": 0,
            "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
            "detected_format": "EMPTY_FILE",
            "detected_columns": [],
            "missing_required_columns": list(CANONICAL_REQUIRED_COLUMNS),
            "errors": ["Uploaded file is completely empty (0 bytes)."],
            "warnings": [],
        }

    try:
        if ext == "csv":
            from ml.preprocessing.csv_parser import robust_read_csv
            sample_df = robust_read_csv(first_chunk, nrows=50)
        else:
            import json
            data = json.loads(first_chunk.decode("utf-8", errors="ignore"))
            if isinstance(data, dict) and "transactions" in data:
                data = data["transactions"]
            sample_df = pd.DataFrame(data[:50] if isinstance(data, list) else data)
    except Exception as parse_err:
        return {
            "valid": False,
            "file_size_bytes": total_bytes,
            "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
            "detected_format": "CORRUPTED_OR_MALFORMED",
            "detected_columns": [],
            "missing_required_columns": list(CANONICAL_REQUIRED_COLUMNS),
            "errors": [f"Failed to parse {ext.upper()} header structure: {str(parse_err)}"],
            "warnings": [],
        }

    inspection = DatasetSchemaAdapter.inspect_schema(
        columns=list(sample_df.columns),
        sample_df=sample_df,
        file_size_bytes=total_bytes,
    )
    res_dict = inspection.to_dict()
    res_dict["file_size_bytes"] = total_bytes
    return res_dict


@router.post("/upload")
async def upload_transactions(
    request: Request,
    auth: WriteAuth,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
):
    filename = file.filename if file.filename is not None else "upload.csv"
    ok_name, ext, name_error = validate_upload_filename(filename)
    if not ok_name:
        raise HTTPException(
            status_code=400,
            detail={
                "message": name_error,
                "error_code": "INVALID_FILE_TYPE" if ext else "INVALID_FILENAME",
            },
        )

    # 1. Enforce 250 MB Maximum Size Limit with Streamed Chunk Reading
    from ml.preprocessing.pipeline import DataQualityPipeline
    from app.services.pipeline_orchestrator import pipeline_orchestrator
    from app.models.audit import Case, Alert, IngestionJob

    chunk_size = 1024 * 1024  # 1MB chunks
    file_bytes = bytearray()
    total_bytes = 0

    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > MAX_FILE_SIZE_BYTES:
            size_mb = total_bytes / (1024 * 1024)
            raise HTTPException(
                status_code=413,
                detail={
                    "message": f"File exceeds the 250 MB AEGIS ingestion limit. Uploaded: {size_mb:.2f} MB, Maximum allowed: 250.00 MB.",
                    "error_code": "FILE_TOO_LARGE",
                    "file_size_bytes": total_bytes,
                    "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
                },
            )
        file_bytes.extend(chunk)

    if total_bytes == 0:
        raise HTTPException(
            status_code=400,
            detail={"message": "Uploaded file is empty.", "error_code": "EMPTY_FILE"},
        )

    # 2. Parse file into DataFrame
    try:
        if ext == "csv":
            from ml.preprocessing.csv_parser import robust_read_csv
            df = robust_read_csv(file_bytes)
        else:
            data = json.loads(file_bytes.decode("utf-8"))
            if isinstance(data, dict) and "transactions" in data:
                data = data["transactions"]
            df = pd.DataFrame(data)
    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail={"message": f"Failed to parse {ext.upper()} file: {str(e)}", "error_code": "PARSE_ERROR"},
        )

    # 3. Process through DataQualityPipeline (with DatasetSchemaAdapter & 250MB guard)
    proxy_ja3 = getattr(getattr(request, "state", None), "ja3_hash", None)
    if proxy_ja3 and "ja3_hash" not in df.columns:
        df["ja3_hash"] = proxy_ja3
    preprocessor = DataQualityPipeline()
    clean_df, report = preprocessor.process(df, file_size_bytes=total_bytes)

    if clean_df.empty or not report.schema_findings.get("valid", False):
        raise HTTPException(
            status_code=400,
            detail={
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

    # Resolve org_id. A tenant-less account cannot ingest data.
    org_id = require_org(auth)

    # Record Ingestion Job
    job = IngestionJob(
        org_id=org_id,
        filename=filename,
        file_type=ext.upper(),
        file_size_bytes=total_bytes,
        status="RUNNING",
        total_records=report.records_received,
        valid_records=report.records_valid,
        quality_score=report.quality_score,
    )
    db.add(job)
    await db.flush()

    from app.core.config import settings
    from app.services.ingestion import (
        apply_investigation_risk_to_account,
        persist_transactions,
        select_analysis_accounts,
        upsert_accounts,
    )
    from app.services.investigation_store import persist_investigation

    # Persist every eligible row in bounded chunks. The metadata below states
    # exactly what happened; nothing is silently dropped.
    persist_meta = await persist_transactions(
        db,
        org_id,
        clean_df,
        batch_size=max(1, settings.INGESTION_BATCH_SIZE),
        max_rows=settings.MAX_INGEST_ROWS,
    )
    account_meta = await upsert_accounts(
        db,
        org_id,
        persist_meta["activity"],
        batch_size=max(1, settings.INGESTION_BATCH_SIZE),
    )
    job.status = "COMPLETED"
    await db.commit()

    # Analyze accounts. The analysis limit is explicit and reported.
    accounts_set = set(clean_df["sender_account_id"]).union(
        set(clean_df["receiver_account_id"])
    )
    analysis_accounts, analysis_truncated = select_analysis_accounts(
        accounts_set, settings.MAX_ANALYZED_ACCOUNTS
    )

    anomalies_count = 0
    networks_count = 0
    alerts_count = 0
    cases_count = 0
    analysis_errors: list[dict[str, str]] = []

    batch_ctx = (
        pipeline_orchestrator.build_context(clean_df)
        if analysis_accounts
        else None
    )

    for acc_id in analysis_accounts:
        try:
            inv = pipeline_orchestrator.run_account_investigation(
                acc_id,
                clean_df,
                context=batch_ctx,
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
        except Exception as exc:
            analysis_errors.append(
                {"account_id": acc_id, "error": f"{type(exc).__name__}: {exc}"}
            )

    await db.commit()

    warnings: list[str] = []
    if persist_meta["truncated"]:
        warnings.append(
            f"{persist_meta['truncated']} rows were not persisted because "
            f"MAX_INGEST_ROWS={persist_meta['max_rows']}."
        )
    if analysis_truncated:
        warnings.append(
            f"Only {len(analysis_accounts)} of {len(accounts_set)} accounts were "
            f"analyzed because MAX_ANALYZED_ACCOUNTS={settings.MAX_ANALYZED_ACCOUNTS}."
        )
    if analysis_errors:
        warnings.append(
            f"{len(analysis_errors)} account(s) failed analysis; see analysis_errors."
        )

    from app.services.audit_log import append_event

    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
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

