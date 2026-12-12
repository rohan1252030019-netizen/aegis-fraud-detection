"""AEGIS - Auth & RBAC User Management API router.

Security baseline:
- Login & token refresh are brute-force rate-limited (Redis when available, else
  thread-safe in-process fallback).
- Refresh tokens rotate on every use; replaying a revoked ``jti`` is refused
  and recorded as an audited security event.
- Self-registration is disabled; Admin user management routes require explicit
  ``AdminAuth`` and emit tamper-evident audit events.
"""
from __future__ import annotations

from datetime import datetime, timezone
import asyncio
import hashlib
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import AdminAuth, CurrentAuth, require_org
from app.core.rate_limit import RateLimiter
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_password_hash,
    verify_password,
)
from app.db.database import get_db
from app.models.enums import UserRole
from app.models.token import RevokedToken
from app.models.user import User
from app.services.audit_log import append_event

router = APIRouter()

_login_limiter = RateLimiter(namespace="login")
_refresh_limiter = RateLimiter(namespace="refresh")
_dummy_password_hash = get_password_hash(secrets.token_hex(24))


class RefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str | None = None


class CreateUserPayload(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    full_name: str = Field(min_length=2, max_length=200)
    password: str = Field(min_length=8, max_length=72)
    role: UserRole = UserRole.ANALYST


class UpdateRolePayload(BaseModel):
    role: UserRole


class UpdateStatusPayload(BaseModel):
    is_active: bool


def _current_request(request: Request) -> Request:
    return request


def _client_host(request: object) -> str:
    client = getattr(request, "client", None)
    if client is not None:
        return getattr(client, "host", None) or "unknown"
    return "unknown"


def _corr_id(request: object) -> str | None:
    state = getattr(request, "state", None)
    return getattr(state, "correlation_id", None) if state is not None else None


def _rate_key(request: Request | None, email: str) -> str:
    return f"{_client_host(request)}:{email.strip().lower()}"


def _is_rate_limited(key: str) -> bool:
    return _login_limiter.is_limited(
        key,
        max_attempts=settings.LOGIN_RATE_LIMIT_ATTEMPTS,
        window_seconds=settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS,
    )


def _record_failure(key: str) -> None:
    _login_limiter.record(key, window_seconds=settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS)


def _clear_failures(key: str) -> None:
    _login_limiter.clear(key)


def reset_login_limiter() -> None:
    """Test hook: clear login & refresh rate limit state."""
    _login_limiter.reset_all()
    _refresh_limiter.reset_all()


def _expiry_from_payload(payload: dict) -> datetime | None:
    if not payload.get("exp"):
        return None
    try:
        return datetime.fromtimestamp(float(payload["exp"]), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


async def _revoke_token(
    db: AsyncSession,
    payload: dict,
    *,
    reason: str,
) -> None:
    jti = payload.get("jti")
    if not jti:
        return
    existing = await db.get(RevokedToken, str(jti))
    if existing is not None:
        return
    db.add(
        RevokedToken(
            jti=str(jti),
            token_type=str(payload.get("type", "unknown")),
            subject=str(payload["sub"]) if payload.get("sub") else None,
            expires_at=_expiry_from_payload(payload),
            reason=reason,
        )
    )


@router.post("/login")
async def login(
    request: Request,
    body: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db),
):
    key = _rate_key(request, body.username)
    ip_key = f"ip:{_client_host(request)}"
    corr_id = _corr_id(request)
    if _is_rate_limited(key) or _login_limiter.is_limited(
        ip_key,
        max_attempts=settings.LOGIN_RATE_LIMIT_ATTEMPTS * 4,
        window_seconds=settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS,
    ):
        await append_event(
            db,
            org_id=None,
            actor_email=body.username,
            action="AUTH_LOGIN",
            entity_type="USER",
            entity_id=None,
            outcome="DENIED",
            payload={"reason": "rate_limited", "client": key.rsplit(":", 1)[0]},
            correlation_id=corr_id,
            description="Login blocked by the brute-force limiter.",
        )
        await db.commit()
        raise HTTPException(
            status_code=429,
            detail=(
                "Too many failed login attempts. Try again in "
                f"{settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS} seconds."
            ),
            headers={"Retry-After": str(settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS)},
        )

    result = await db.execute(select(User).where(User.email == body.username))
    user = result.scalar_one_or_none()

    valid_password = await asyncio.to_thread(
        verify_password, body.password, user.hashed_password if user else _dummy_password_hash
    )
    if not user or not valid_password:
        _record_failure(key)
        _record_failure(ip_key)
        await append_event(
            db,
            org_id=user.org_id if user else None,
            actor_id=str(user.id) if user else None,
            actor_email=body.username,
            action="AUTH_LOGIN",
            entity_type="USER",
            entity_id=str(user.id) if user else None,
            outcome="FAILURE",
            payload={"reason": "invalid_credentials"},
            correlation_id=corr_id,
            description="Login rejected: invalid email or password.",
        )
        await db.commit()
        raise HTTPException(status_code=401, detail="Invalid email or password")

    if not user.is_active:
        _record_failure(key)
        _record_failure(ip_key)
        await append_event(
            db,
            org_id=user.org_id,
            actor_id=str(user.id),
            actor_email=user.email,
            action="AUTH_LOGIN",
            entity_type="USER",
            entity_id=str(user.id),
            outcome="DENIED",
            payload={"reason": "account_disabled"},
            correlation_id=corr_id,
            description="Login rejected: account is disabled.",
        )
        await db.commit()
        raise HTTPException(status_code=401, detail="Account is disabled")

    _clear_failures(key)
    user.last_login_at = datetime.now(timezone.utc)
    await append_event(
        db,
        org_id=user.org_id,
        actor_id=str(user.id),
        actor_email=user.email,
        action="AUTH_LOGIN",
        entity_type="USER",
        entity_id=str(user.id),
        outcome="SUCCESS",
        payload={"role": user.role},
        correlation_id=corr_id,
        description="User signed in.",
    )
    await db.commit()

    token_data = {
        "sub": str(user.id),
        "email": user.email,
        "org_id": str(user.org_id) if user.org_id else None,
        "role": user.role,
    }
    access_token = create_access_token(token_data)
    refresh_token = create_refresh_token({"sub": str(user.id)})

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "user": {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
        },
        "org_id": str(user.org_id) if user.org_id else None,
    }


@router.post("/refresh")
async def refresh(
    body: RefreshRequest,
    db: AsyncSession = Depends(get_db),
    request: Request = Depends(_current_request),
):
    token_fp = hashlib.sha256(body.refresh_token.encode("utf-8")).hexdigest()[:16]
    rkey = f"{_client_host(request)}:{token_fp}"
    if _refresh_limiter.is_limited(
        rkey,
        max_attempts=settings.REFRESH_RATE_LIMIT_ATTEMPTS,
        window_seconds=settings.REFRESH_RATE_LIMIT_WINDOW_SECONDS,
    ):
        raise HTTPException(
            status_code=429,
            detail="Refresh rate limit exceeded.",
            headers={"Retry-After": str(settings.REFRESH_RATE_LIMIT_WINDOW_SECONDS)},
        )
    _refresh_limiter.record(rkey, window_seconds=settings.REFRESH_RATE_LIMIT_WINDOW_SECONDS)

    try:
        payload = decode_token(body.refresh_token)
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    if payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="Invalid token type for refresh")

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="Invalid token subject")
    if not payload.get("jti"):
        raise HTTPException(status_code=401, detail="Refresh token is not rotatable")

    revoked = await db.get(RevokedToken, str(payload["jti"]))
    if revoked is not None:
        reuse_user = None
        try:
            reuse_user = (
                await db.execute(select(User).where(User.id == uuid.UUID(str(user_id))))
            ).scalar_one_or_none()
        except (TypeError, ValueError):
            reuse_user = None
        await append_event(
            db,
            org_id=reuse_user.org_id if reuse_user else None,
            actor_id=str(reuse_user.id) if reuse_user else str(user_id),
            actor_email=reuse_user.email if reuse_user else None,
            action="AUTH_REFRESH_REUSE_BLOCKED",
            entity_type="TOKEN",
            entity_id=str(payload["jti"]),
            outcome="DENIED",
            payload={"reason": "refresh_token_already_revoked"},
            description="Replay of a revoked refresh token was refused.",
        )
        await db.commit()
        raise HTTPException(status_code=401, detail="Refresh token has been revoked")

    try:
        user_uuid = uuid.UUID(str(user_id))
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid token subject")

    result = await db.execute(select(User).where(User.id == user_uuid))
    user = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="User not found or disabled")

    await _revoke_token(db, payload, reason="rotation")

    token_data = {
        "sub": str(user.id),
        "email": user.email,
        "org_id": str(user.org_id) if user.org_id else None,
        "role": user.role,
    }
    new_access = create_access_token(token_data)
    new_refresh = create_refresh_token({"sub": str(user.id)})
    await append_event(
        db,
        org_id=user.org_id,
        actor_id=str(user.id),
        actor_email=user.email,
        action="AUTH_REFRESH_ROTATED",
        entity_type="TOKEN",
        entity_id=str(payload["jti"]),
        payload={"rotated": True},
        description="Refresh token rotated; the presented token was revoked.",
    )
    await db.commit()

    return {
        "access_token": new_access,
        "refresh_token": new_refresh,
        "token_type": "bearer",
    }


@router.post("/logout")
async def logout(
    auth: CurrentAuth,
    body: LogoutRequest | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Revoke the current access token and, when supplied, the refresh token."""
    if auth.jti:
        await _revoke_token(
            db,
            {
                "jti": auth.jti,
                "type": "access",
                "sub": str(auth.user.id) if auth.user else None,
                "exp": auth.token_expires_at.timestamp()
                if auth.token_expires_at
                else None,
            },
            reason="logout",
        )
    if body and body.refresh_token:
        try:
            payload = decode_token(body.refresh_token)
            if payload.get("type") == "refresh":
                await _revoke_token(db, payload, reason="logout")
        except Exception:
            pass
    await append_event(
        db,
        org_id=auth.org_id,
        actor_id=str(auth.user.id) if auth.user else None,
        actor_email=auth.user.email if auth.user else None,
        action="AUTH_LOGOUT",
        entity_type="USER",
        entity_id=str(auth.user.id) if auth.user else None,
        payload={"refresh_token_supplied": bool(body and body.refresh_token)},
        description="User signed out; tokens revoked.",
    )
    await db.commit()
    return {"status": "logged_out"}


@router.get("/me")
async def get_current_user(auth: CurrentAuth):
    return {
        "id": str(auth.user.id),
        "email": auth.user.email,
        "full_name": auth.user.full_name,
        "role": auth.role,
        "org_id": str(auth.org_id) if auth.org_id else None,
    }


def _user_summary(u: User) -> dict:
    return {
        "id": str(u.id),
        "email": u.email,
        "full_name": u.full_name,
        "role": u.role,
        "is_active": u.is_active,
        "org_id": str(u.org_id) if u.org_id else None,
        "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
        "created_at": u.created_at.isoformat() if u.created_at else None,
    }


@router.get("/users")
async def list_org_users(auth: AdminAuth, db: AsyncSession = Depends(get_db)):
    org_id = require_org(auth)
    users = (
        await db.execute(
            select(User).where(User.org_id == org_id).order_by(User.created_at.desc())
        )
    ).scalars().all()
    return {"items": [_user_summary(u) for u in users], "total": len(users)}


@router.post("/users", status_code=201)
async def create_org_user(
    payload: CreateUserPayload,
    auth: AdminAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    if payload.role == UserRole.SUPER_ADMIN and auth.role != UserRole.SUPER_ADMIN.value:
        raise HTTPException(status_code=403, detail="Only SUPER_ADMIN may provision SUPER_ADMIN users.")

    existing = (
        await db.execute(select(User).where(User.email == str(payload.email)))
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail="A user with this email already exists.")

    new_user = User(
        org_id=org_id,
        email=str(payload.email),
        hashed_password=get_password_hash(payload.password),
        full_name=payload.full_name,
        role=payload.role.value,
        is_active=True,
    )
    db.add(new_user)
    await db.flush()
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id) if auth.user else None,
        actor_email=auth.user.email if auth.user else None,
        action="USER_CREATED",
        entity_type="USER",
        entity_id=str(new_user.id),
        payload={"email": new_user.email, "role": new_user.role},
        description="Administrator created a tenant user account.",
    )
    await db.commit()
    return _user_summary(new_user)


@router.patch("/users/{user_id}/role")
async def update_user_role(
    user_id: str,
    payload: UpdateRolePayload,
    auth: AdminAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    if payload.role == UserRole.SUPER_ADMIN and auth.role != UserRole.SUPER_ADMIN.value:
        raise HTTPException(status_code=403, detail="Only SUPER_ADMIN may assign SUPER_ADMIN.")
    try:
        target_uuid = uuid.UUID(user_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="User not found")

    target = (
        await db.execute(select(User).where(User.id == target_uuid, User.org_id == org_id))
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    if target.role == UserRole.SUPER_ADMIN.value and auth.role != UserRole.SUPER_ADMIN.value:
        raise HTTPException(status_code=403, detail="Only SUPER_ADMIN may modify a SUPER_ADMIN user.")
    if auth.user and target.id == auth.user.id and payload.role not in {UserRole.ADMIN, UserRole.SUPER_ADMIN}:
        raise HTTPException(status_code=400, detail="Administrators cannot demote themselves.")

    previous_role = target.role
    target.role = payload.role.value
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id) if auth.user else None,
        actor_email=auth.user.email if auth.user else None,
        action="USER_ROLE_CHANGED",
        entity_type="USER",
        entity_id=str(target.id),
        payload={"previous_role": previous_role, "new_role": target.role, "target_email": target.email},
        description=f"User role updated from {previous_role} to {target.role}.",
    )
    await db.commit()
    return _user_summary(target)


@router.patch("/users/{user_id}/status")
async def update_user_status(
    user_id: str,
    payload: UpdateStatusPayload,
    auth: AdminAuth,
    db: AsyncSession = Depends(get_db),
):
    org_id = require_org(auth)
    try:
        target_uuid = uuid.UUID(user_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="User not found")

    target = (
        await db.execute(select(User).where(User.id == target_uuid, User.org_id == org_id))
    ).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    if target.role == UserRole.SUPER_ADMIN.value and auth.role != UserRole.SUPER_ADMIN.value:
        raise HTTPException(status_code=403, detail="Only SUPER_ADMIN may modify a SUPER_ADMIN user.")
    if auth.user and target.id == auth.user.id and not payload.is_active:
        raise HTTPException(status_code=400, detail="Administrators cannot disable their own account.")

    target.is_active = bool(payload.is_active)
    await append_event(
        db,
        org_id=org_id,
        actor_id=str(auth.user.id) if auth.user else None,
        actor_email=auth.user.email if auth.user else None,
        action="USER_STATUS_CHANGED",
        entity_type="USER",
        entity_id=str(target.id),
        payload={"is_active": target.is_active, "target_email": target.email},
        description=f"User active status changed to {target.is_active}.",
    )
    await db.commit()
    return _user_summary(target)
