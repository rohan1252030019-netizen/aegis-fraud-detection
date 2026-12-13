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

import app.models  # noqa: E402
from app.api.v1 import api_router  # noqa: E402
from app.core.config import settings, validate_runtime_settings  # noqa: E402
from app.core.ja3 import extract_trusted_ja3_hash  # noqa: E402
from app.core.observability import (  # noqa: E402
    ACTIVE_LEASES_GAUGE,
    DB_CONNECTED_GAUGE,
    HTTP_ERRORS_TOTAL,
    HTTP_REQUEST_LATENCY_SECONDS,
    HTTP_REQUESTS_TOTAL,
    OUTBOX_PENDING_GAUGE,
    QUEUE_DEPTH_GAUGE,
    configure_structured_logging,
    correlation_id_ctx,
    render_prometheus_metrics,
)
from app.core.security import decode_token  # noqa: E402
from app.db.database import AsyncSessionLocal, check_database, init_db  # noqa: E402
from app.services.audit_log import append_event  # noqa: E402
from app.services.job_store import queue_diagnostics  # noqa: E402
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
        raw, ctype = render_prometheus_metrics()
        return Response(content=raw, media_type=ctype)

    return app


app = create_app()
