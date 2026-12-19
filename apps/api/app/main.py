"""
AEGIS - FastAPI Main Application
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Keep numerical libraries from creating one worker per reported CPU core by
# default. On memory-limited Windows hosts that can make the API fail during
# import (OpenBLAS allocation errors), which leaves every UI request timing out.
# Operators can still choose explicit thread counts in the process environment.
for _thread_env in (
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
):
    os.environ.setdefault(_thread_env, "1")

from fastapi import FastAPI, HTTPException, Request, Response  # noqa: E402
from fastapi.exceptions import RequestValidationError  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

import app.models  # noqa: E402
from app.api.v1 import api_router  # noqa: E402
from app.core.config import settings, validate_runtime_settings  # noqa: E402
from app.core.ja3 import extract_trusted_ja3_hash  # noqa: E402
from app.core.observability import (  # noqa: E402
    ACTIVE_LEASES_GAUGE,
    CLICKHOUSE_AVAILABLE_GAUGE,
    DB_CONNECTED_GAUGE,
    EVENT_CONSUMER_LAG_SECONDS_GAUGE,
    EVENT_ERROR_RATE_GAUGE,
    EVENT_INGEST_RATE_PER_MINUTE_GAUGE,
    EVENT_OUTBOX_DEAD_LETTER_GAUGE,
    EVENT_OUTBOX_FAILED_GAUGE,
    EVENT_OUTBOX_PENDING_GAUGE,
    FEATURE_STORE_AVAILABLE_GAUGE,
    FEATURE_STORE_EVENT_LAG_SECONDS_GAUGE,
    FEATURE_STORE_FRESHNESS_AGE_SECONDS_GAUGE,
    FEATURE_STORE_FRESH_KEYS_GAUGE,
    FEATURE_STORE_STALE_KEYS_GAUGE,
    HTTP_ERRORS_TOTAL,
    HTTP_REQUEST_LATENCY_SECONDS,
    HTTP_REQUESTS_TOTAL,
    KAFKA_CONSUMER_LAG_GAUGE,
    NEO4J_AVAILABLE_GAUGE,
    NEO4J_PROJECTED_TRANSACTIONS_GAUGE,
    NEO4J_PROJECTION_LAG_SECONDS_GAUGE,
    OUTBOX_PENDING_GAUGE,
    QUEUE_DEPTH_GAUGE,
    configure_structured_logging,
    correlation_id_ctx,
    render_prometheus_metrics,
)
from app.core.security import decode_token  # noqa: E402
from app.db.database import AsyncSessionLocal, check_database, init_db  # noqa: E402
from app.events.outbox import outbox_stats  # noqa: E402
from app.models.event import EventOutbox  # noqa: E402
from app.services.audit_log import append_event  # noqa: E402
from app.services.clickhouse_analytics import clickhouse_status  # noqa: E402
from app.services.feature_store import feature_store_status  # noqa: E402
from app.services.job_store import queue_diagnostics  # noqa: E402
from app.services.kafka_consumer import kafka_consumer_status  # noqa: E402
from app.services.neo4j_graph import graph_status  # noqa: E402
from app.worker.celery_app import check_redis_broker  # noqa: E402
from ml.registry import ModelRegistry  # noqa: E402

configure_structured_logging(settings.LOG_FORMAT)
logger = logging.getLogger("aegis.startup")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.startup_ready = False
    await init_db()
    try:
        from app.services.dev_seed import seed_dev_user_if_enabled

        async with AsyncSessionLocal() as session:
            await seed_dev_user_if_enabled(session)
    except Exception:
        logger.exception("Dev user seeding check failed")
    try:
        from app.services.investigation_manager import investigation_manager

        recovery = await investigation_manager.recover_interrupted_jobs()
        app.state.recovered_jobs = recovery
        if recovery.get("interrupted"):
            logger.warning(
                "Recovered %s interrupted local investigation job(s): %s",
                recovery["interrupted"],
                recovery["job_ids"],
            )
    except Exception:
        logger.exception("Investigation job recovery failed")
        app.state.recovered_jobs = {"interrupted": 0, "job_ids": [], "error": True}
    app.state.startup_ready = True
    try:
        yield
    finally:
        try:
            from app.services.xrpl_ingestor import xrpl_ingestor

            await xrpl_ingestor.stop()
        except Exception:
            logger.exception("Failed stopping XRPL ingestor during shutdown")


def create_app() -> FastAPI:
    validate_runtime_settings(settings)

    app = FastAPI(
        title="AEGIS API",
        description="A Biomimetic Multi-Layer Framework for Financial Fraud & Mule Detection",
        version=settings.APP_VERSION,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def observability_and_security_middleware(request: Request, call_next):
        # 1. Early payload size guard
        content_len = request.headers.get("content-length")
        if content_len and content_len.isdigit():
            if int(content_len) > settings.MAX_REQUEST_BODY_BYTES:
                return JSONResponse(
                    status_code=413,
                    content={"detail": "Request payload exceeds maximum allowed size."},
                )

        corr_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        request.state.correlation_id = corr_id
        request.state.ja3_hash = extract_trusted_ja3_hash(request, settings)
        ctx_token = correlation_id_ctx.set(corr_id)
        start = time.monotonic()
        path = request.url.path

        try:
            response = await call_next(request)
        except Exception as exc:
            logger.exception(
                "Unhandled API error on %s %s: %s",
                request.method,
                path,
                exc,
            )
            response = JSONResponse(
                status_code=500,
                content={"detail": "Internal server error while processing request."},
            )
        finally:
            correlation_id_ctx.reset(ctx_token)

        elapsed = max(0.0, time.monotonic() - start)
        status_str = str(response.status_code)
        # Use the matched route template, never the raw request path: the raw path is
        # attacker-controlled and would create unbounded Prometheus label values.
        matched_route = request.scope.get("route")
        metric_path = getattr(matched_route, "path", None) or "__unmatched__"
        HTTP_REQUESTS_TOTAL.labels(request.method, metric_path, status_str).inc()
        HTTP_REQUEST_LATENCY_SECONDS.labels(request.method, metric_path).observe(elapsed)
        if response.status_code >= 400:
            HTTP_ERRORS_TOTAL.labels(status_str, metric_path).inc()

        # Security headers + request correlation ID
        response.headers["X-Request-ID"] = corr_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            )
        return response

    @app.exception_handler(HTTPException)
    async def audited_http_exception_handler(request: Request, exc: HTTPException):
        if exc.status_code == 403:
            actor_id = None
            actor_email = None
            org_id = None
            auth_header = request.headers.get("authorization") or ""
            if auth_header.lower().startswith("bearer "):
                try:
                    claims = decode_token(auth_header.split(" ", 1)[1].strip())
                    actor_id = claims.get("sub")
                    actor_email = claims.get("email")
                    org_id = claims.get("org_id")
                except Exception:  # noqa: BLE001
                    pass
            try:
                async with AsyncSessionLocal() as db:
                    await append_event(
                        db,
                        org_id=org_id,
                        actor_id=str(actor_id) if actor_id else None,
                        actor_email=actor_email,
                        action="AUTHZ_DENIED",
                        entity_type="ENDPOINT",
                        entity_id=f"{request.method} {request.url.path}",
                        outcome="DENIED",
                        payload={"detail": str(exc.detail)[:300]},
                        correlation_id=getattr(request.state, "correlation_id", None),
                        description="Authorization policy denied access with HTTP 403.",
                    )
                    await db.commit()
            except Exception:
                logger.debug("Failed to record 403 audit event", exc_info=True)
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=exc.headers or None,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={"detail": exc.errors()},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.exception(
            "Unhandled API error on %s %s: %s",
            request.method,
            request.url.path,
            exc,
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error while processing request."},
        )

    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    # Register CORSMiddleware last so it executes outermost (covers early 413/middleware responses).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_origin_regex=settings.ALLOWED_ORIGIN_REGEX or None,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-ID", "X-AEGIS-File-Size"],
    )

    @app.get("/health")
    @app.get("/health/live")
    async def liveness_check():
        return {
            "status": "LIVE",
            "app": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "environment": settings.ENVIRONMENT,
        }

    @app.get("/health/startup")
    async def startup_check(response: Response):
        ready = bool(getattr(app.state, "startup_ready", False))
        if not ready:
            response.status_code = 503
        return {
            "status": "STARTED" if ready else "STARTING",
            "recovered_jobs": getattr(app.state, "recovered_jobs", None),
        }

    @app.get("/health/ready")
    async def readiness_check(response: Response):
        db_health = await check_database()
        db_ok = db_health.get("status") == "CONNECTED"
        DB_CONNECTED_GAUGE.set(1.0 if db_ok else 0.0)
        celery_required = (settings.EXECUTION_BACKEND or "").lower() == "celery"
        broker_health = (
            await asyncio.to_thread(check_redis_broker)
            if celery_required
            else {"status": "OPTIONAL", "note": "Local worker fallback enabled when Redis absent"}
        )
        reg_health = await asyncio.to_thread(ModelRegistry().health)
        ready = db_ok and (not celery_required or broker_health.get("status") == "CONNECTED")
        if not ready:
            response.status_code = 503
        return {
            "status": "READY" if ready else "NOT_READY",
            "database": db_health,
            "broker": broker_health,
            "model_registry": reg_health,
        }

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon():
        icon_path = Path(__file__).resolve().parents[2] / "web" / "public" / "favicon.ico"
        if icon_path.is_file():
            return FileResponse(icon_path, media_type="image/x-icon")
        return Response(status_code=204)

    @app.get("/metrics")
    async def prometheus_metrics():
        try:
            db_health = await check_database()
            DB_CONNECTED_GAUGE.set(1.0 if db_health.get("status") == "CONNECTED" else 0.0)
            q = await queue_diagnostics()
            for status_key, count_val in q.get("counts", {}).items():
                QUEUE_DEPTH_GAUGE.labels(status_key).set(float(count_val))
            ACTIVE_LEASES_GAUGE.set(float(q.get("active_leases", 0)))
            OUTBOX_PENDING_GAUGE.set(float(q.get("outbox_pending", 0)))
        except Exception:  # noqa: BLE001
            DB_CONNECTED_GAUGE.set(0.0)

        # Phase 9: event-plane and derived-store metrics computed from live
        # reads on every scrape. Failure of any block leaves only safe zeros.
        try:
            async with AsyncSessionLocal() as db:
                ev = await outbox_stats(db)
                since = datetime.now(timezone.utc) - timedelta(seconds=60)
                recent_ingest = int(
                    (
                        await db.execute(
                            select(func.count())
                            .select_from(EventOutbox)
                            .where(EventOutbox.created_at >= since)
                        )
                    ).scalar_one()
                    or 0
                )
                total_events = int(
                    (
                        await db.execute(
                            select(func.count()).select_from(EventOutbox)
                        )
                    ).scalar_one()
                    or 0
                )
            failed = int(ev.get("failed") or 0)
            dead = int(ev.get("dead_letter") or 0)
            EVENT_INGEST_RATE_PER_MINUTE_GAUGE.set(float(recent_ingest))
            EVENT_OUTBOX_PENDING_GAUGE.set(float(ev.get("pending") or 0))
            EVENT_OUTBOX_FAILED_GAUGE.set(float(failed))
            EVENT_OUTBOX_DEAD_LETTER_GAUGE.set(float(dead))
            EVENT_CONSUMER_LAG_SECONDS_GAUGE.set(
                float(ev.get("oldest_pending_age_seconds") or 0.0)
            )
            EVENT_ERROR_RATE_GAUGE.set(
                (float(failed + dead) / float(total_events)) if total_events else 0.0
            )
        except Exception:  # noqa: BLE001
            EVENT_INGEST_RATE_PER_MINUTE_GAUGE.set(0.0)
            EVENT_CONSUMER_LAG_SECONDS_GAUGE.set(0.0)
            EVENT_ERROR_RATE_GAUGE.set(0.0)

        try:
            fs = await feature_store_status()
            available = fs.get("status") in {"OPERATIONAL", "DEGRADED"}
            FEATURE_STORE_AVAILABLE_GAUGE.set(1.0 if available else 0.0)
            FEATURE_STORE_FRESH_KEYS_GAUGE.set(float(fs.get("fresh") or 0))
            FEATURE_STORE_STALE_KEYS_GAUGE.set(float(fs.get("stale") or 0))
            FEATURE_STORE_FRESHNESS_AGE_SECONDS_GAUGE.set(
                float(fs.get("max_freshness_age_seconds") or 0.0)
            )
            FEATURE_STORE_EVENT_LAG_SECONDS_GAUGE.set(
                float(fs.get("max_event_lag_seconds") or 0.0)
            )
        except Exception:  # noqa: BLE001
            FEATURE_STORE_AVAILABLE_GAUGE.set(0.0)

        try:
            gs = await graph_status()
            available = gs.get("status") in {"OPERATIONAL", "DEGRADED"}
            NEO4J_AVAILABLE_GAUGE.set(1.0 if available else 0.0)
            NEO4J_PROJECTION_LAG_SECONDS_GAUGE.set(
                float(gs.get("projection_lag_seconds") or 0.0)
            )
            nodes = gs.get("nodes") if isinstance(gs.get("nodes"), dict) else {}
            NEO4J_PROJECTED_TRANSACTIONS_GAUGE.set(
                float(nodes.get("transactions") or 0)
            )
        except Exception:  # noqa: BLE001
            NEO4J_AVAILABLE_GAUGE.set(0.0)

        try:
            chs = await clickhouse_status()
            CLICKHOUSE_AVAILABLE_GAUGE.set(
                1.0 if chs.get("status") == "OPERATIONAL" else 0.0
            )
        except Exception:  # noqa: BLE001
            CLICKHOUSE_AVAILABLE_GAUGE.set(0.0)

        try:
            KAFKA_CONSUMER_LAG_GAUGE.set(
                float(kafka_consumer_status().get("lag_messages") or 0)
            )
        except Exception:  # noqa: BLE001
            KAFKA_CONSUMER_LAG_GAUGE.set(0.0)

        raw, ctype = render_prometheus_metrics()
        return Response(content=raw, media_type=ctype)

    return app


app = create_app()
