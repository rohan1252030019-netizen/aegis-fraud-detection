"""AEGIS v3 Phase 8 - service-to-service credentials and tenant binding.

Service clients are tenant-bound machines that submit validated events to the
unified ingestion endpoints. Only a salted HMAC digest of a client secret is
persisted; the plaintext secret is returned exactly once at creation/rotation
and is never written to logs, audit payloads, or list responses.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.service_client import ServiceClient
from app.services.audit_log import append_event

ALLOWED_SCOPES = frozenset({"ingest:write", "events:read", "events:consume"})
SECRET_PREFIX = "aegis_sk_"  # noqa: S105 - identifier prefix, not a secret


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


def _org_uuid(org_id: Any) -> uuid.UUID:
    return org_id if isinstance(org_id, uuid.UUID) else uuid.UUID(str(org_id))


def generate_service_secret() -> str:
    return SECRET_PREFIX + secrets.token_urlsafe(32)


def _digest(secret: str, salt: str) -> str:
    key = settings.SECRET_KEY.encode("utf-8")
    message = f"{salt}:{secret}".encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def normalize_scopes(scopes: Any) -> list[str]:
    if isinstance(scopes, str):
        values = [item.strip() for item in scopes.split(",")]
    else:
        values = [str(item).strip() for item in (scopes or [])]
    normalized = sorted({value for value in values if value})
    if not normalized:
        raise ValueError("At least one scope is required")
    unknown = [scope for scope in normalized if scope not in ALLOWED_SCOPES]
    if unknown:
        raise ValueError(f"Unsupported service scope(s): {', '.join(unknown)}")
    if "ingest:write" not in normalized and "events:consume" not in normalized:
        # events:read-only clients are allowed; no extra restriction needed.
        pass
    return normalized


def _validate_name(name: str) -> str:
    text = str(name or "").strip()
    if not text or len(text) > 128:
        raise ValueError("name must be 1..128 characters")
    return text


def service_client_to_dict(client: ServiceClient) -> dict[str, Any]:
    """Public representation: never includes secret/hash/salt."""
    return {
        "id": str(client.id),
        "org_id": str(client.org_id),
        "name": client.name,
        "scopes": list(client.scopes or []),
        "is_active": bool(client.is_active),
        "created_by": client.created_by,
        "expires_at": _as_utc(client.expires_at).isoformat()
        if client.expires_at
        else None,
        "rotated_at": _as_utc(client.rotated_at).isoformat()
        if client.rotated_at
        else None,
        "revoked_at": _as_utc(client.revoked_at).isoformat()
        if client.revoked_at
        else None,
        "last_used_at": _as_utc(client.last_used_at).isoformat()
        if client.last_used_at
        else None,
        "created_at": _as_utc(client.created_at).isoformat()
        if client.created_at
        else None,
        "updated_at": _as_utc(client.updated_at).isoformat()
        if client.updated_at
        else None,
    }


async def create_service_client(
    db: AsyncSession,
    *,
    org_id: Any,
    name: str,
    scopes: Any,
    actor_id: str,
    actor_email: str | None = None,
    ttl_days: int | None = None,
) -> tuple[ServiceClient, str]:
    org = _org_uuid(org_id)
    clean_name = _validate_name(name)
    clean_scopes = normalize_scopes(scopes)
    existing = (
        await db.execute(
            select(ServiceClient).where(
                ServiceClient.org_id == org, ServiceClient.name == clean_name
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ValueError("A service client with this name already exists")

    ttl = settings.SERVICE_CLIENT_DEFAULT_TTL_DAYS if ttl_days is None else ttl_days
    now = utcnow()
    expires_at = now + timedelta(days=int(ttl)) if int(ttl) > 0 else None
    secret = generate_service_secret()
    salt = secrets.token_hex(16)
    client = ServiceClient(
        org_id=org,
        name=clean_name,
        scopes=clean_scopes,
        secret_hash=_digest(secret, salt),
        secret_salt=salt,
        is_active=True,
        created_by=str(actor_id),
        expires_at=expires_at,
    )
    db.add(client)
    await db.flush()
    await append_event(
        db,
        org_id=org,
        actor_id=str(actor_id),
        actor_email=actor_email,
        action="SERVICE_CLIENT_CREATED",
        entity_type="SERVICE_CLIENT",
        entity_id=str(client.id),
        payload={
            "client_id": str(client.id),
            "name": clean_name,
            "scopes": clean_scopes,
            "expires_at": expires_at.isoformat() if expires_at else None,
        },
        description=f"Created service client '{clean_name}'.",
    )
    return client, secret


async def list_service_clients(
    db: AsyncSession, org_id: Any
) -> list[ServiceClient]:
    return list(
        (
            await db.execute(
                select(ServiceClient)
                .where(ServiceClient.org_id == _org_uuid(org_id))
                .order_by(ServiceClient.created_at.asc(), ServiceClient.id.asc())
            )
        )
        .scalars()
        .all()
    )


async def get_service_client(
    db: AsyncSession, org_id: Any, client_id: Any
) -> ServiceClient | None:
    try:
        cid = client_id if isinstance(client_id, uuid.UUID) else uuid.UUID(str(client_id))
    except (TypeError, ValueError):
        return None
    return (
        await db.execute(
            select(ServiceClient).where(
                ServiceClient.id == cid,
                ServiceClient.org_id == _org_uuid(org_id),
            )
        )
    ).scalar_one_or_none()


async def rotate_service_secret(
    db: AsyncSession,
    *,
    org_id: Any,
    client_id: Any,
    actor_id: str,
    actor_email: str | None = None,
) -> tuple[ServiceClient, str]:
    client = await get_service_client(db, org_id, client_id)
    if client is None:
        raise LookupError("Service client not found")
    if not client.is_active or client.revoked_at is not None:
        raise ValueError("Cannot rotate a revoked or inactive service client")
    secret = generate_service_secret()
    salt = secrets.token_hex(16)
    client.secret_salt = salt
    client.secret_hash = _digest(secret, salt)
    client.rotated_at = utcnow()
    await db.flush()
    await append_event(
        db,
        org_id=client.org_id,
        actor_id=str(actor_id),
        actor_email=actor_email,
        action="SERVICE_CLIENT_ROTATED",
        entity_type="SERVICE_CLIENT",
        entity_id=str(client.id),
        payload={"client_id": str(client.id), "name": client.name},
        description=f"Rotated secret for service client '{client.name}'.",
    )
    return client, secret


async def revoke_service_client(
    db: AsyncSession,
    *,
    org_id: Any,
    client_id: Any,
    actor_id: str,
    actor_email: str | None = None,
) -> ServiceClient:
    client = await get_service_client(db, org_id, client_id)
    if client is None:
        raise LookupError("Service client not found")
    if not client.is_active and client.revoked_at is not None:
        return client
    client.is_active = False
    client.revoked_at = utcnow()
    await db.flush()
    await append_event(
        db,
        org_id=client.org_id,
        actor_id=str(actor_id),
        actor_email=actor_email,
        action="SERVICE_CLIENT_REVOKED",
        entity_type="SERVICE_CLIENT",
        entity_id=str(client.id),
        payload={"client_id": str(client.id), "name": client.name},
        description=f"Revoked service client '{client.name}'.",
    )
    return client


def _client_is_usable(client: ServiceClient, now: datetime) -> bool:
    if not client.is_active or client.revoked_at is not None:
        return False
    expires = _as_utc(client.expires_at)
    if expires is not None and expires <= now:
        return False
    return True


async def verify_service_credentials(
    db: AsyncSession, client_id: str | None, secret: str | None
) -> ServiceClient | None:
    """Return the active tenant-bound client, or None. Never raises on bad input."""
    if not client_id or not secret:
        return None
    try:
        cid = uuid.UUID(str(client_id).strip())
    except (TypeError, ValueError):
        return None
    client = (await db.execute(select(ServiceClient).where(ServiceClient.id == cid))).scalar_one_or_none()
    if client is None:
        return None
    expected = _digest(str(secret), client.secret_salt)
    if not hmac.compare_digest(expected, client.secret_hash):
        return None
    if not _client_is_usable(client, utcnow()):
        return None
    return client


async def authenticate_service_request(
    db: AsyncSession,
    *,
    client_id: str | None,
    secret: str | None,
    required_scope: str | None = None,
) -> ServiceClient | None:
    client = await verify_service_credentials(db, client_id, secret)
    if client is None:
        return None
    if required_scope and required_scope not in (client.scopes or []):
        raise PermissionError(f"Service client lacks required scope '{required_scope}'")
    client.last_used_at = utcnow()
    return client
