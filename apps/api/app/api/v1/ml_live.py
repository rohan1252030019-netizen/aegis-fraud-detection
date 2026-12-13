"""AEGIS - Live ML scoring, model comparison, persisted alerts, and cluster routes."""
from __future__ import annotations

import csv
import hashlib
import logging
import time
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from app.core.config import REPO_ROOT, settings
from app.core.dependencies import CurrentAuth, WriteAuth, require_org
from app.db.database import get_db
from app.events.producers import (
    emit_scoring_batch_completed,
    emit_scoring_event_persisted,
    scoring_events_enabled,
)
from app.models.audit import Case
from app.models.ml_scored_event import MlScoredEvent
from app.services.ml_case_service import (
    create_case_from_cluster,
    create_case_from_ml_event,
    derive_cluster_id,
)
from app.services.ml_client import (
    MLServiceClient,
    MLServiceUnavailableError,
    MLServiceValidationError,
    get_ml_client,
)
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Body,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import asc, desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

logger = logging.getLogger("aegis.api.ml_live")

router = APIRouter()

# Per-org sliding-window rate limiter for POST /ml/score
_RATE_WINDOW_SECONDS = 6.0
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


def reset_rate_limiter() -> None:
    """Reset the in-memory sliding-window rate limiter (used in tests)."""
    _rate_buckets.clear()


def _enforce_score_rate_limit(org_id: str) -> None:
    limit = max(1, settings.ML_SCORE_RATE_LIMIT_PER_MINUTE)
    now = time.monotonic()
    bucket = _rate_buckets[org_id]
    cutoff = now - _RATE_WINDOW_SECONDS
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
    if len(bucket) >= limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded: max {limit} live scoring requests per minute.",
        )
    bucket.append(now)


def _sanitize_record_summary(
    record: dict[str, Any],
    dataset: str,
    mode: str,
) -> dict[str, Any]:
    """Extract only non-PII numeric summary metadata for storage."""
    summary: dict[str, Any] = {
        "dataset": dataset,
        "mode": mode,
        "field_count": len(record),
    }
    for key in ("amount", "TransactionAmt", "Amount", "intended_balcon_amount", "step", "month"):
        val = record.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            summary[key] = float(val)
    return summary


class MlScoreRequest(BaseModel):
    """Payload for POST /api/v1/ml/score."""

    dataset: Literal["baf", "ieee_cis", "paysim", "ibm_aml"]
    mode: Literal["realtime", "replay", "post_hoc_audit"] = "realtime"
    top_k: int = Field(default=5, ge=1, le=20)
    explain: bool = Field(default=True)
    transaction_id: str | int | None = None
    entity_key: str | None = None
    record: dict[str, Any] = Field(default_factory=dict, max_length=500)


class TopReasonOut(BaseModel):
    feature: str
    value: Any
    shap_impact: float


class MlScoreResponse(BaseModel):
    event_id: str
    score: float
    risk_band: str
    threshold: float
    flagged: bool
    feature_completeness: float = 1.0
    warning: str | None = None
    top_reasons: list[TopReasonOut]
    model_name: str
    model_version: str
    dataset: str
    mode: str
    latency_ms: float
    created_at: str
    case_id: str | None = None
    case_number: str | None = None


async def _persist_scored_event(
    factory: async_sessionmaker[AsyncSession],
    event: MlScoredEvent,
    *,
    org_id: str,
    actor_id: str | None,
) -> None:
    try:
        async with factory.begin() as db:
            db.add(event)
            await emit_scoring_event_persisted(
                db,
                org_id=org_id,
                actor_id=actor_id,
                scored_event_id=event.id,
                dataset=event.dataset,
                mode=event.mode,
                score=float(event.score or 0.0),
                risk_band=event.risk_band,
                model_name=event.model_name,
                model_version=event.model_version,
                flagged=bool(event.flagged),
                threshold=float(event.threshold or 0.0),
                occurred_at=event.created_at,
            )
    except Exception:
        logger.exception("Failed background persistence for MlScoredEvent id=%s", event.id)


@router.post("/score", response_model=MlScoreResponse)
async def score_live_event(
    payload: MlScoreRequest,
    auth: WriteAuth,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    ml_client: Annotated[MLServiceClient, Depends(get_ml_client)],
) -> MlScoreResponse:
    """Score a raw transaction/onboarding record via the standalone ML service and persist it."""
    org_id = str(require_org(auth))
    _enforce_score_rate_limit(org_id)

    is_replay = (
        payload.mode == "replay"
        or payload.transaction_id is not None
        or payload.entity_key is not None
    )
    if not is_replay and not payload.record:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="record must be non-empty in realtime mode.",
        )

    t0 = time.perf_counter()
    try:
        if payload.dataset == "baf":
            result = await ml_client.score_account_onboarding(
                record=payload.record,
                top_k=payload.top_k,
                explain=payload.explain,
                mode=payload.mode,
                transaction_id=payload.transaction_id,
                entity_key=payload.entity_key,
            )
        else:
            result = await ml_client.score_transaction(
                record=payload.record,
                dataset=payload.dataset,
                mode=payload.mode,
                top_k=payload.top_k,
                explain=payload.explain,
                transaction_id=payload.transaction_id,
                entity_key=payload.entity_key,
            )
    except MLServiceValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except MLServiceUnavailableError as exc:
        logger.warning(
            "ML service unavailable during /ml/score org_id=%s dataset=%s",
            org_id,
            payload.dataset,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ML scoring service is offline or unreachable. Start src/api on port 8080 and retry.",
        ) from exc

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    score = float(result.get("fraud_score", 0.0))
    threshold = float(result.get("threshold", 0.5))
    flagged = bool(result.get("flagged", score >= threshold))
    risk_band = str(result.get("risk_band", "LOW"))
    model_name = str(result.get("model_name", "unknown"))
    model_version = str(result.get("model_version", f"{payload.dataset}:{model_name}"))
    top_reasons = list(result.get("top_reasons", []))

    event_id = uuid.uuid4()
    now = datetime.now(UTC)
    event = MlScoredEvent(
        id=event_id,
        org_id=org_id,
        dataset=payload.dataset,
        mode=payload.mode,
        model_name=model_name,
        model_version=model_version,
        score=score,
        threshold=threshold,
        flagged=flagged,
        risk_band=risk_band,
        latency_ms=latency_ms,
        top_reasons_json=top_reasons,
        record_summary_json=_sanitize_record_summary(payload.record, payload.dataset, payload.mode),
        created_by=str(auth.user.id),
        created_at=now,
    )
    auto_band = (settings.ML_AUTO_CASE_RISK_BAND or "").strip().upper()
    created_case_id: str | None = None
    created_case_number: str | None = None
    if auto_band and flagged and risk_band.upper() == auto_band:
        db.add(event)
        await db.flush()
        # Same transaction as the score and the case: all three commit together.
        await emit_scoring_event_persisted(
            db,
            org_id=org_id,
            actor_id=str(auth.user.id),
            scored_event_id=event_id,
            dataset=payload.dataset,
            mode=payload.mode,
            score=score,
            risk_band=risk_band,
            model_name=model_name,
            model_version=model_version,
            flagged=flagged,
            threshold=threshold,
            occurred_at=now,
        )
        case_obj, _ = await create_case_from_ml_event(
            db,
            org_id=require_org(auth),
            event=event,
            actor_id=str(auth.user.id),
            actor_email=auth.user.email,
            auto_created=True,
        )
        await db.commit()
        created_case_id = str(case_obj.id)
        created_case_number = case_obj.case_number
    else:
        background_tasks.add_task(
            _persist_scored_event,
            async_sessionmaker(db.bind),
            event,
            org_id=org_id,
            actor_id=str(auth.user.id),
        )

    logger.info(
        "Scored live ML event id=%s org_id=%s dataset=%s band=%s flagged=%s latency_ms=%.2f",
        event_id,
        org_id,
        payload.dataset,
        risk_band,
        flagged,
        latency_ms,
    )

    return MlScoreResponse(
        event_id=str(event_id),
        score=score,
        risk_band=risk_band,
        threshold=threshold,
        flagged=flagged,
        feature_completeness=float(result.get("feature_completeness", 1.0)),
        warning=result.get("warning"),
        top_reasons=[TopReasonOut(**r) for r in top_reasons],
        model_name=model_name,
        model_version=model_version,
        dataset=payload.dataset,
        mode=payload.mode,
        latency_ms=latency_ms,
        created_at=now.isoformat(),
        case_id=created_case_id,
        case_number=created_case_number,
    )


@router.get("/replay-samples")
async def get_replay_samples(
    auth: CurrentAuth,
    ml_client: Annotated[MLServiceClient, Depends(get_ml_client)],
    dataset: Literal["baf", "ieee_cis", "paysim", "ibm_aml"] = Query(...),
    limit: int = Query(default=8, ge=1, le=50),
) -> dict[str, Any]:
    """Fetch sample test-split transactions for replay mode."""
    require_org(auth)
    try:
        return await ml_client.fetch_replay_samples(dataset=dataset, limit=limit)
    except MLServiceValidationError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except MLServiceUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ML service is offline; cannot load replay samples.",
        ) from exc


def _read_model_comparison_csv() -> list[dict[str, Any]]:
    csv_path = REPO_ROOT / "reports" / "model_comparison.csv"
    if not csv_path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            parsed: dict[str, Any] = {}
            for k, v in row.items():
                if v is None or v == "":
                    parsed[k] = None
                elif k in {"dataset", "model", "status"}:
                    parsed[k] = v
                else:
                    try:
                        parsed[k] = float(v)
                    except ValueError:
                        parsed[k] = v
            rows.append(parsed)
    return rows


@router.get("/models")
async def list_ml_models(
    auth: CurrentAuth,
    ml_client: Annotated[MLServiceClient, Depends(get_ml_client)],
) -> dict[str, Any]:
    """Return served models, cross-dataset metrics from reports/model_comparison.csv, and caveats."""
    require_org(auth)
    ml_status = "offline"
    loaded_datasets: list[str] = []
    try:
        health = await ml_client.health_check()
        ml_status = str(health.get("status", "ok"))
        loaded_datasets = list(health.get("loaded_datasets", []))
    except MLServiceUnavailableError:
        ml_status = "offline"

    models = _read_model_comparison_csv()
    return {
        "ml_service_status": ml_status,
        "loaded_datasets": loaded_datasets,
        "models": models,
        "fairness_disparity": {
            "dataset": "baf",
            "group_gte_50_fpr": 0.0516,
            "group_lt_50_fpr": 0.0146,
            "summary": "BAF age >= 50 false positive rate is 5.16% vs 1.46% for age < 50.",
        },
        "limitations": (
            "Research prototype trained on public and synthetic datasets (BAF, IEEE-CIS, PaySim, "
            "IBM AML Small); not validated on live customer or UPI/NEFT production rails. "
            "PaySim and IBM AML are synthetic benchmarks, and PaySim scores are inflated by a "
            "simulator artifact (full_drain_flag) and must not be read as real-world accuracy."
        ),
    }


@router.get("/alerts")
async def list_ml_alerts(
    auth: CurrentAuth,
    db: Annotated[AsyncSession, Depends(get_db)],
    dataset: str | None = Query(default=None),
    risk_band: str | None = Query(default=None),
    flagged_only: bool = Query(default=True),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    sort_by: Literal["created_at", "score"] = Query(default="created_at"),
    sort_dir: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    """List persisted live ML scored events for the current organization."""
    org_id = str(require_org(auth))
    filters = [MlScoredEvent.org_id == org_id]
    if flagged_only:
        filters.append(MlScoredEvent.flagged.is_(True))
    if dataset:
        filters.append(MlScoredEvent.dataset == dataset)
    if risk_band:
        filters.append(MlScoredEvent.risk_band == risk_band.upper())
    if date_from:
        try:
            dt_from = datetime.fromisoformat(date_from)
            filters.append(MlScoredEvent.created_at >= dt_from)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid date_from format; expected ISO-8601.",
            ) from exc
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to)
            filters.append(MlScoredEvent.created_at <= dt_to)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid date_to format; expected ISO-8601.",
            ) from exc

    count_stmt = select(func.count(MlScoredEvent.id)).where(*filters)
    total = int((await db.execute(count_stmt)).scalar() or 0)

    order_col = MlScoredEvent.score if sort_by == "score" else MlScoredEvent.created_at
    order_expr = asc(order_col) if sort_dir == "asc" else desc(order_col)

    rows_stmt = (
        select(MlScoredEvent)
        .where(*filters)
        .order_by(order_expr)
        .limit(limit)
        .offset(offset)
    )
    events = (await db.execute(rows_stmt)).scalars().all()

    org_uuid = require_org(auth)
    case_map: dict[uuid.UUID, Case] = {}
    if events:
        event_ids = [ev.id for ev in events]
        linked_cases = (
            await db.execute(
                select(Case).where(
                    Case.org_id == org_uuid,
                    Case.ml_scored_event_id.in_(event_ids),
                )
            )
        ).scalars().all()
        for c in linked_cases:
            if c.ml_scored_event_id is not None:
                case_map[c.ml_scored_event_id] = c

    return {
        "items": [
            {
                "id": str(ev.id),
                "dataset": ev.dataset,
                "mode": ev.mode,
                "model_name": ev.model_name,
                "model_version": ev.model_version,
                "score": ev.score,
                "threshold": ev.threshold,
                "flagged": ev.flagged,
                "risk_band": ev.risk_band,
                "latency_ms": ev.latency_ms,
                "top_reasons": ev.top_reasons_json,
                "record_summary": ev.record_summary_json,
                "created_by": ev.created_by,
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
                "case_id": str(case_map[ev.id].id) if ev.id in case_map else None,
                "case_number": case_map[ev.id].case_number if ev.id in case_map else None,
            }
            for ev in events
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/alerts/{event_id}/case")
async def create_case_from_alert(
    event_id: str,
    request: Request,
    auth: WriteAuth,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Promote a flagged ML scored event to an investigation Case (idempotent, org-scoped)."""
    try:
        ev_uuid = uuid.UUID(event_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scored event not found.") from exc

    org_uuid = require_org(auth)
    org_id = str(org_uuid)
    event = (
        await db.execute(
            select(MlScoredEvent).where(MlScoredEvent.id == ev_uuid, MlScoredEvent.org_id == org_id)
        )
    ).scalar_one_or_none()
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scored event not found.")

    try:
        case, created = await create_case_from_ml_event(
            db,
            org_id=org_uuid,
            event=event,
            actor_id=str(auth.user.id),
            actor_email=auth.user.email,
            correlation_id=getattr(request.state, "correlation_id", None),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    await db.commit()
    return {
        "case_id": str(case.id),
        "case_number": case.case_number,
        "created": created,
        "status": case.status,
        "severity": case.severity,
        "source": case.source,
        "event_id": str(event.id),
    }


@router.get("/clusters")
async def get_ml_clusters(
    auth: CurrentAuth,
    ml_client: Annotated[MLServiceClient, Depends(get_ml_client)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = Query(default=6, ge=1, le=20),
) -> dict[str, Any]:
    """Fetch flagged mule/fraud account clusters from the ML service, annotated with linked case_id."""
    org_uuid = require_org(auth)
    try:
        data = await ml_client.fetch_clusters(limit=limit)
    except MLServiceUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ML service is offline; cannot load flagged account clusters.",
        ) from exc

    clusters = list(data.get("clusters") or [])
    cluster_ids: list[str] = []
    for cl in clusters:
        cid = derive_cluster_id(cl)
        cl["cluster_id"] = cid
        cluster_ids.append(cid)

    case_map: dict[str, Case] = {}
    if cluster_ids:
        linked = (
            await db.execute(
                select(Case).where(Case.org_id == org_uuid, Case.cluster_id.in_(cluster_ids))
            )
        ).scalars().all()
        for c in linked:
            if c.cluster_id:
                case_map[c.cluster_id] = c

    for cl in clusters:
        c = case_map.get(cl["cluster_id"])
        cl["case_id"] = str(c.id) if c else None
        cl["case_number"] = c.case_number if c else None

    data["clusters"] = clusters
    return data


@router.post("/clusters/{cluster_id}/case")
async def create_case_from_ml_cluster(
    cluster_id: str,
    request: Request,
    auth: WriteAuth,
    ml_client: Annotated[MLServiceClient, Depends(get_ml_client)],
    db: Annotated[AsyncSession, Depends(get_db)],
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    """Create (or return existing) Case for a flagged mule cluster (idempotent, org-scoped)."""
    org_uuid = require_org(auth)
    existing = (
        await db.execute(select(Case).where(Case.org_id == org_uuid, Case.cluster_id == cluster_id))
    ).scalar_one_or_none()
    if existing is not None:
        return {
            "case_id": str(existing.id),
            "case_number": existing.case_number,
            "created": False,
            "status": existing.status,
            "severity": existing.severity,
            "source": existing.source,
            "cluster_id": cluster_id,
        }

    cluster_obj: dict[str, Any] | None = None
    if payload and payload.get("nodes"):
        cluster_obj = dict(payload)
        cluster_obj["cluster_id"] = cluster_id
    else:
        try:
            data = await ml_client.fetch_clusters(limit=20)
            for cl in data.get("clusters") or []:
                if derive_cluster_id(cl) == cluster_id:
                    cluster_obj = cl
                    break
        except MLServiceUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="ML service is offline and no cluster payload was provided.",
            ) from exc

    if cluster_obj is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Cluster {cluster_id} not found.")

    case, created = await create_case_from_cluster(
        db,
        org_id=org_uuid,
        cluster_id=cluster_id,
        cluster_payload=cluster_obj,
        actor_id=str(auth.user.id),
        actor_email=auth.user.email,
        correlation_id=getattr(request.state, "correlation_id", None),
    )
    await db.commit()
    return {
        "case_id": str(case.id),
        "case_number": case.case_number,
        "created": created,
        "status": case.status,
        "severity": case.severity,
        "source": case.source,
        "cluster_id": cluster_id,
    }


@router.get("/schema")
async def get_batch_schema(
    auth: CurrentAuth,
    ml_client: Annotated[MLServiceClient, Depends(get_ml_client)],
    dataset: Literal["baf", "ieee_cis", "paysim", "ibm_aml"] = Query(...),
) -> dict[str, Any]:
    """Proxy expected CSV schema for batch upload preview."""
    require_org(auth)
    try:
        return await ml_client.fetch_schema(dataset=dataset)
    except MLServiceValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except MLServiceUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ML service is offline; cannot load dataset schema.",
        ) from exc


async def _persist_batch_flagged_events(
    factory: async_sessionmaker[AsyncSession],
    *,
    org_id: str,
    created_by: str | None,
    dataset: str,
    model_name: str,
    model_version: str,
    threshold: float,
    flagged_rows: list[dict[str, Any]],
    batch_key: str | None = None,
    row_count: int = 0,
    flagged_count: int | None = None,
) -> None:
    try:
        now = datetime.now(UTC)
        async with factory.begin() as db:
            db.add_all([
                MlScoredEvent(
                    id=uuid.uuid4(),
                    org_id=org_id,
                    dataset=dataset,
                    mode="batch",
                    model_name=model_name,
                    model_version=model_version,
                    score=float(row.get("score", 0.0)),
                    threshold=threshold,
                    flagged=True,
                    risk_band=str(row.get("risk_band", "HIGH")),
                    latency_ms=0.0,
                    top_reasons_json=list(row.get("top_reasons", [])),
                    record_summary_json={
                        "dataset": dataset,
                        "mode": "batch",
                        "row_index": row.get("row_index"),
                    },
                    created_by=created_by,
                    created_at=now,
                ) for row in flagged_rows[:500]
            ])
            if batch_key:
                await emit_scoring_batch_completed(
                    db,
                    org_id=org_id,
                    actor_id=created_by,
                    batch_key=batch_key,
                    dataset=dataset,
                    row_count=row_count,
                    flagged_count=(
                        len(flagged_rows) if flagged_count is None else flagged_count
                    ),
                    model_name=model_name,
                    model_version=model_version,
                    threshold=threshold,
                )
    except Exception:
        logger.exception("Failed background persistence for batch flagged events org_id=%s", org_id)


@router.post("/score-batch")
async def score_batch_upload(
    auth: WriteAuth,
    background_tasks: BackgroundTasks,
    db: Annotated[AsyncSession, Depends(get_db)],
    ml_client: Annotated[MLServiceClient, Depends(get_ml_client)],
    file: Annotated[UploadFile, File()],
    dataset: Literal["baf", "ieee_cis", "paysim", "ibm_aml"] = Query(...),
    column_mapping: str | None = Form(default=None),
    column_mapping_q: str | None = Query(default=None, alias="column_mapping"),
) -> dict[str, Any]:
    """Proxy a CSV batch upload to the ML service and persist flagged rows in background."""
    org_id = str(require_org(auth))
    _enforce_score_rate_limit(org_id)

    max_bytes = 50 * 1024 * 1024
    chunks: list[bytes] = []
    total_size = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="CSV file exceeds maximum size limit (50 MB).",
            )
        chunks.append(chunk)

    file_bytes = b"".join(chunks)
    if not file_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded CSV file is empty.",
        )

    try:
        result = await ml_client.score_batch(
            file_bytes=file_bytes,
            filename=file.filename or "batch.csv",
            dataset=dataset,
            column_mapping=column_mapping or column_mapping_q,
        )
    except MLServiceValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except MLServiceUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ML scoring service is offline or unreachable.",
        ) from exc

    summary = result.get("summary", {})
    flagged_rows = result.get("top_flagged_rows", [])
    # Hash the upload only when the scoring producer is on: a byte-identical
    # retry then maps to the same event id instead of a second batch event.
    batch_key = (
        hashlib.sha256(file_bytes).hexdigest() if scoring_events_enabled() else None
    )
    if flagged_rows or batch_key:
        background_tasks.add_task(
            _persist_batch_flagged_events,
            async_sessionmaker(db.bind),
            org_id=org_id,
            created_by=str(auth.user.id),
            dataset=dataset,
            model_name=str(summary.get("model_name", "unknown")),
            model_version=str(summary.get("model_version", f"{dataset}:v2.1.0")),
            threshold=float(summary.get("threshold", 0.5)),
            flagged_rows=flagged_rows,
            batch_key=batch_key,
            row_count=int(summary.get("row_count") or 0),
            flagged_count=int(summary.get("flagged_count") or len(flagged_rows)),
        )

    logger.info(
        "Completed ML batch score org_id=%s dataset=%s rows=%s flagged=%s",
        org_id,
        dataset,
        summary.get("row_count"),
        summary.get("flagged_count"),
    )
    return result
