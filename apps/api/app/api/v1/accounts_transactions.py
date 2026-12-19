"""AEGIS - Accounts and Transactions API"""
from __future__ import annotations

import asyncio
import json
import shutil
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, PlainTextResponse
import pandas as pd
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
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


async def _queue_background_ingestion(
    *,
    file: UploadFile,
    filename: str,
    ext: str,
    total_bytes: int,
    auth: Any,
    org_id: Any,
    db: AsyncSession,
    proxy_ja3: str | None,
) -> JSONResponse:
    """Persist an uploaded file and hand it to the bounded background runner."""
    from app.models.audit import IngestionJob
    from app.services.ingestion_jobs import ingestion_job_manager, job_dir

    with ingestion_job_manager.reserve_slot(org_id) as available:
        if not available:
            raise HTTPException(
                status_code=429,
                detail={"message": "The ingestion queue is full. Retry after an active upload finishes.",
                        "error_code": "INGESTION_QUEUE_FULL"},
            )
        job = IngestionJob(
            org_id=org_id,
            filename=filename,
            file_type=ext.upper(),
            file_size_bytes=total_bytes,
            status="QUEUED",
            total_records=0,
            valid_records=0,
            quality_score=None,
        )
        db.add(job)
        await db.flush()

        source_path = job_dir() / f"{job.id}.{ext}"
        def copy_upload() -> None:
            with source_path.open("wb") as destination:
                shutil.copyfileobj(file.file, destination, length=1024 * 1024)

        try:
            await file.seek(0)
            await asyncio.to_thread(copy_upload)
            await db.commit()
        except Exception:
            source_path.unlink(missing_ok=True)
            raise

        snapshot = ingestion_job_manager.register(
            job_id=str(job.id),
            org_id=org_id,
            filename=filename,
            file_size_bytes=total_bytes,
            source_path=str(source_path),
            extension=ext,
            actor_id=str(auth.user.id),
            actor_email=auth.user.email,
            proxy_ja3=proxy_ja3,
        )
        return JSONResponse(
            status_code=202,
            content={
                "status": "QUEUED",
                "job_id": str(job.id),
                "filename": filename,
                "file_size_bytes": total_bytes,
                "progress": snapshot["progress"] if snapshot else 0,
                "message": (
                    "Dataset accepted. Large uploads are ingested and analyzed in the "
                    "background; poll this job for real progress and results."
                ),
            },
        )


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


@router.get("/accounts/{account_id}/risk-history")
async def get_account_risk_history(
    account_id: str,
    auth: CurrentAuth,
    db: AsyncSession = Depends(get_db),
    limit: int = Query(default=50, ge=1, le=200),
):
    """Tenant-scoped account risk history assembled from persisted evidence.

    Combines persisted investigation risk scores (chronological timeline with
    deltas), alerts, recent transaction summaries, and—when enabled—stateful
    mule-monitoring state/evidence and continuous ML decisions. Returns an
    explicit empty state when no history exists; never fabricates a risk curve.
    """
    from app.models.audit import Alert
    from app.services.investigation_store import list_investigations, to_timeline_entry

    org_id = require_org(auth)
    acc = (
        await db.execute(
            select(Account).where(
                Account.account_id == account_id, Account.org_id == org_id
            )
        )
    ).scalar_one_or_none()
    if acc is None:
        raise HTTPException(status_code=404, detail="Account not found")

    records = await list_investigations(db, org_id, account_id, limit=limit)
    timeline: list[dict[str, Any]] = []
    previous: float | None = None
    for record in records:
        timeline.append(to_timeline_entry(record, previous))
        previous = record.composite_score

    alert_rows = (
        await db.execute(
            select(Alert)
            .where(
                Alert.org_id == org_id,
                Alert.entity_id == account_id,
            )
            .order_by(Alert.created_at.desc(), Alert.id.asc())
            .limit(limit)
        )
    ).scalars().all()
    alerts = [
        {
            "id": str(row.id),
            "alert_type": row.alert_type,
            "severity": row.severity,
            "status": row.status,
            "title": row.title,
            "risk_score": row.risk_score,
            "risk_level": row.risk_level,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in alert_rows
    ]

    tx_rows = (
        await db.execute(
            select(Transaction)
            .where(
                Transaction.org_id == org_id,
                or_(
                    Transaction.sender_account_id == account_id,
                    Transaction.receiver_account_id == account_id,
                ),
            )
            .order_by(Transaction.timestamp.desc())
            .limit(min(limit, 100))
        )
    ).scalars().all()
    transactions = [
        {
            "transaction_id": row.transaction_id,
            "sender_account_id": row.sender_account_id,
            "receiver_account_id": row.receiver_account_id,
            "amount": float(row.amount or 0.0),
            "currency": row.currency,
            "direction": "OUT" if row.sender_account_id == account_id else "IN",
            "is_flagged": bool(row.is_flagged),
            "risk_score": row.risk_score,
            "risk_level": row.risk_level,
            "timestamp": row.timestamp.isoformat() if row.timestamp else None,
        }
        for row in tx_rows
    ]

    monitoring: dict[str, Any] = {"status": "DISABLED", "enabled": False}
    if settings.MULE_MONITORING_ENABLED:
        from app.services.mule_monitoring import (
            get_entity_state,
            evidence_to_dict,
            list_entity_evidence,
            normalize_entity_type,
            state_to_dict,
        )

        try:
            entity_type = normalize_entity_type("ACCOUNT")
            state = await get_entity_state(db, org_id, entity_type, account_id)
            evidence_rows = await list_entity_evidence(
                db, org_id, entity_type, account_id, limit=min(limit, 200)
            )
            evidence = []
            for row in evidence_rows:
                item = evidence_to_dict(row)
                item.pop("payload", None)
                evidence.append(item)
            monitoring = {
                "status": "OPERATIONAL",
                "enabled": True,
                "state": state_to_dict(state) if state else None,
                "evidence": evidence,
            }
        except Exception as exc:  # noqa: BLE001 - report explicit diagnostic
            monitoring = {
                "status": "UNAVAILABLE",
                "enabled": True,
                "reason": type(exc).__name__,
            }

    continuous: dict[str, Any] = {"status": "DISABLED", "enabled": False, "items": []}
    if settings.CONTINUOUS_ML_ENABLED:
        from app.models.continuous_ml import ContinuousMlDecision
        from app.services.continuous_ml import decision_to_dict

        decision_rows = (
            await db.execute(
                select(ContinuousMlDecision)
                .where(
                    ContinuousMlDecision.org_id == org_id,
                    ContinuousMlDecision.account_id == account_id,
                )
                .order_by(ContinuousMlDecision.created_at.desc())
                .limit(min(limit, 100))
            )
        ).scalars().all()
        continuous = {
            "status": "OPERATIONAL",
            "enabled": True,
            "items": [decision_to_dict(row) for row in decision_rows],
        }

    return {
        "org_id": str(org_id),
        "account_id": account_id,
        "account": {
            "id": str(acc.id),
            "account_id": acc.account_id,
            "classification": acc.classification,
            "risk_level": acc.risk_level,
            "composite_risk_score": acc.composite_risk_score,
            "individual_risk_score": acc.individual_risk_score,
            "network_risk_score": acc.network_risk_score,
            "total_transactions": acc.total_transactions,
            "total_sent": float(acc.total_sent or 0.0),
            "total_received": float(acc.total_received or 0.0),
            "is_watchlisted": bool(acc.is_watchlisted),
            "first_seen": acc.first_seen.isoformat() if acc.first_seen else None,
            "last_seen": acc.last_seen.isoformat() if acc.last_seen else None,
        },
        "risk_timeline": timeline,
        "alerts": alerts,
        "recent_transactions": transactions,
        "monitoring": monitoring,
        "continuous_ml": continuous,
        "insufficient_data": not timeline and not alerts and not transactions,
        "generated_at": datetime.now(timezone.utc).isoformat(),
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
    request: Request,
    auth: WriteAuth,
    file: UploadFile = File(...),
):
    """
    Lightweight, streaming schema inspector. Validates file size (250MB limit) and
    detects dataset schema format, missing canonical fields, and column mappings
    without loading entire dataset into memory or mutating the database.

    The web client uploads only the leading sample and declares the real file
    size in ``X-AEGIS-File-Size`` so validating a large file never requires
    pushing the whole file through the API twice. Callers that omit the header
    keep the original behaviour: the body is streamed to measure its size.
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

    declared_total: Optional[int] = None
    raw_declared = request.headers.get("x-aegis-file-size")
    if raw_declared:
        try:
            parsed_total = int(raw_declared.strip())
        except (TypeError, ValueError):
            parsed_total = 0
        if parsed_total > 0:
            declared_total = parsed_total

    if declared_total is not None and declared_total > MAX_FILE_SIZE_BYTES:
        return {
            "valid": False,
            "file_size_bytes": declared_total,
            "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
            "detected_format": "UNKNOWN",
            "detected_columns": [],
            "missing_required_columns": list(CANONICAL_REQUIRED_COLUMNS),
            "errors": [
                f"File exceeds the 250 MB AEGIS ingestion limit. "
                f"Declared size: {declared_total / (1024 * 1024):.2f} MB, "
                f"Maximum allowed: 250.00 MB."
            ],
            "warnings": [],
        }

    # Stream the leading chunk (up to the inspection sample) for schema detection.
    # When the caller declares the full size we stop reading once the sample is
    # complete; JSON needs the whole document to stay parseable.
    chunk_size = 1024 * 1024  # 1MB
    sample_limit = settings.UPLOAD_VALIDATE_SAMPLE_BYTES
    stop_after = sample_limit if (declared_total is not None and ext == "csv") else None
    first_chunk = bytearray()
    total_bytes = 0

    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total_bytes += len(chunk)
        if len(first_chunk) < sample_limit:
            remaining = sample_limit - len(first_chunk)
            first_chunk.extend(chunk[:remaining])
        if stop_after is not None and total_bytes >= stop_after:
            break
        if declared_total is None and total_bytes > MAX_FILE_SIZE_BYTES:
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
            "file_size_bytes": declared_total or 0,
            "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
            "detected_format": "EMPTY_FILE",
            "detected_columns": [],
            "missing_required_columns": list(CANONICAL_REQUIRED_COLUMNS),
            "errors": ["Uploaded file is completely empty (0 bytes)."],
            "warnings": [],
        }

    effective_total = max(total_bytes, declared_total or 0)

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
            "file_size_bytes": effective_total,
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
        file_size_bytes=effective_total,
    )
    res_dict = inspection.to_dict()
    res_dict["file_size_bytes"] = effective_total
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

    org_id = require_org(auth)

    # Starlette counts the actual bytes written to the multipart spool.
    total_bytes = file.size
    if total_bytes is None:
        total_bytes = await asyncio.to_thread(file.file.seek, 0, 2)
    if total_bytes > MAX_FILE_SIZE_BYTES:
        raise HTTPException(
            status_code=413,
            detail={
                "message": "File exceeds the 250 MB AEGIS ingestion limit.",
                "error_code": "FILE_TOO_LARGE",
                "file_size_bytes": total_bytes,
                "max_file_size_bytes": MAX_FILE_SIZE_BYTES,
            },
        )

    if total_bytes == 0:
        raise HTTPException(
            status_code=400,
            detail={"message": "Uploaded file is empty.", "error_code": "EMPTY_FILE"},
        )

    # Large batches are parsed, persisted and analyzed in the background. The
    # client gets a job id immediately instead of holding a request open for
    # tens of minutes (which used to abort at the 5-minute UI timeout while the
    # progress bar sat frozen at 90%).
    proxy_ja3 = getattr(getattr(request, "state", None), "ja3_hash", None)
    if total_bytes > max(0, int(settings.INGEST_ASYNC_THRESHOLD_BYTES)):
        return await _queue_background_ingestion(
            file=file,
            filename=filename,
            ext=ext,
            total_bytes=total_bytes,
            auth=auth,
            org_id=org_id,
            db=db,
            proxy_ja3=proxy_ja3,
        )

    # 2. Parse file into DataFrame
    try:
        await file.seek(0)
        file_bytes = await file.read()
        if ext == "csv":
            from ml.preprocessing.csv_parser import robust_read_csv
            df = await asyncio.to_thread(robust_read_csv, file_bytes)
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

    # 3. Attach any trusted-proxy JA3 signal, then validate, persist and analyze
    # through the shared pipeline. Small batches keep the synchronous response;
    # large batches were already handed to the background runner above.
    if proxy_ja3 and "ja3_hash" not in df.columns:
        df["ja3_hash"] = proxy_ja3

    from app.models.audit import IngestionJob
    from app.services.ingestion_pipeline import (
        IngestionDatasetError,
        run_ingestion_pipeline,
    )

    job = IngestionJob(
        org_id=org_id,
        filename=filename,
        file_type=ext.upper(),
        file_size_bytes=total_bytes,
        status="RUNNING",
        total_records=0,
        valid_records=0,
        quality_score=None,
    )
    db.add(job)
    await db.flush()

    try:
        result = await run_ingestion_pipeline(
            db,
            job=job,
            org_id=org_id,
            filename=filename,
            total_bytes=total_bytes,
            df=df,
            actor_id=str(auth.user.id),
            actor_email=auth.user.email,
        )
    except IngestionDatasetError as exc:
        raise HTTPException(status_code=400, detail=exc.detail) from exc

    job.status = "COMPLETED"
    await db.commit()
    return result


@router.get("/upload/jobs/{job_id}")
async def get_ingestion_job(job_id: str, auth: CurrentAuth):
    """Return real progress and results for a background ingestion job."""
    from app.services.ingestion_jobs import ingestion_job_manager

    payload = await ingestion_job_manager.get(job_id, require_org(auth))
    if payload is None:
        raise HTTPException(404, f"Ingestion job {job_id} not found")
    return payload
