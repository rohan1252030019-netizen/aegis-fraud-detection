"""FastAPI dependencies for tenant-bound service authentication.

Secrets travel only in dedicated request headers (``X-AEGIS-Service-Id`` and
``X-AEGIS-Service-Secret``), never in query strings or request bodies, so they
do not leak into access logs of URL parameters or persisted payloads.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.rate_limit import RateLimiter
from app.db.database import get_db
from app.services.service_auth import utcnow, verify_service_credentials

service_ingest_limiter = RateLimiter("service_ingest")


@dataclass(frozen=True)
class ServiceContext:
    client_id: uuid.UUID
    org_id: uuid.UUID
    name: str
    scopes: frozenset[str]

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=401,
        detail=detail,
        headers={"WWW-Authenticate": "Service"},
    )


async def get_service_context(
    x_aegis_service_id: Annotated[
        str | None, Header(alias="X-AEGIS-Service-Id")
    ] = None,
    x_aegis_service_secret: Annotated[
        str | None, Header(alias="X-AEGIS-Service-Secret")
    ] = None,
    db: AsyncSession = Depends(get_db),
) -> ServiceContext:
    if not x_aegis_service_id or not x_aegis_service_secret:
        raise _unauthorized("Service authentication credentials required")
    client = await verify_service_credentials(
        db, x_aegis_service_id, x_aegis_service_secret
    )
    if client is None:
        # Same message for unknown id, bad secret, revoked/expired client.
        raise _unauthorized("Invalid or inactive service credentials")
    client.last_used_at = utcnow()
    return ServiceContext(
        client_id=client.id,
        org_id=client.org_id,
        name=client.name,
        scopes=frozenset(client.scopes or []),
    )


def require_service_scope(scope: str):
    async def _guard(
        context: Annotated[ServiceContext, Depends(get_service_context)],
    ) -> ServiceContext:
        if not context.has_scope(scope):
            raise HTTPException(
                status_code=403,
                detail=f"Service client lacks required scope '{scope}'",
            )
        return context

    return _guard


ServiceIngestAuth = Annotated[ServiceContext, Depends(require_service_scope("ingest:write"))]
ServiceReadAuth = Annotated[ServiceContext, Depends(require_service_scope("events:read"))]
ServiceConsumerAuth = Annotated[
    ServiceContext, Depends(require_service_scope("events:consume"))
]


def enforce_service_rate_limit(context: ServiceContext) -> None:
    limit = max(1, int(settings.SERVICE_INGEST_RATE_LIMIT_PER_MINUTE))
    key = str(context.client_id)
    if service_ingest_limiter.is_limited(key, max_attempts=limit, window_seconds=60):
        raise HTTPException(
            status_code=429,
            detail="Service ingestion rate limit exceeded",
        )
    service_ingest_limiter.record(key, window_seconds=60)
