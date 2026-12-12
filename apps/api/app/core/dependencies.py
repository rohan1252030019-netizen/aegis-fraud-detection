"""AEGIS - FastAPI Authentication, RBAC and Tenant Scoping

Security baseline (B5):
- No development authentication bypass. Every request needs a valid access token.
- Role checks are explicit per endpoint through ``require_roles``.
- Every tenant-owned query must be scoped with ``tenant_scope`` or ``require_org``.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Iterable
from uuid import UUID

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db.database import get_db
from app.models.enums import UserRole

bearer_scheme = HTTPBearer(auto_error=False)

# Roles allowed to write data or change an investigation.
WRITE_ROLES: tuple[str, ...] = (
    UserRole.SUPER_ADMIN.value,
    UserRole.ADMIN.value,
    UserRole.INVESTIGATOR.value,
    UserRole.ANALYST.value,
)
# Roles allowed to see investigation output and export a dossier.
DOSSIER_ROLES: tuple[str, ...] = WRITE_ROLES
# Roles allowed to read operational telemetry.
READ_ROLES: tuple[str, ...] = (
    UserRole.SUPER_ADMIN.value,
    UserRole.ADMIN.value,
    UserRole.INVESTIGATOR.value,
    UserRole.ANALYST.value,
    UserRole.VIEWER.value,
)


class AuthContext:
    def __init__(
        self,
        user: Any,
        org_id: UUID | None,
        role: str,
        jti: str | None = None,
        token_expires_at: datetime | None = None,
    ):
        self.user = user
        self.org_id = org_id
        self.role = role
        self.jti = jti
        self.token_expires_at = token_expires_at


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=401,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_auth(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    db: AsyncSession = Depends(get_db),
) -> AuthContext:
    """Resolve the caller from a bearer token. Fails closed in every environment."""
    if not credentials or not credentials.credentials:
        raise _unauthorized("Authentication credentials required")

    try:
        payload = decode_token(credentials.credentials)
    except Exception:
        raise _unauthorized("Invalid authentication token")

    if payload.get("type") != "access":
        raise _unauthorized("Invalid token type: access token required")

    user_id = payload.get("sub")
    if not user_id:
        raise _unauthorized("Invalid token subject")

    from app.models.user import User

    try:
        user_uuid = UUID(str(user_id))
    except (TypeError, ValueError):
        raise _unauthorized("Invalid token subject")

    result = await db.execute(select(User).where(User.id == user_uuid))
    user = result.scalar_one_or_none()

    if not user or not user.is_active:
        raise _unauthorized("User account not found or inactive")

    jti = payload.get("jti")
    if jti:
        from app.models.token import RevokedToken

        revoked = (
            await db.execute(
                select(RevokedToken).where(RevokedToken.jti == str(jti))
            )
        ).scalar_one_or_none()
        if revoked is not None:
            raise _unauthorized("Token has been revoked")

    token_expires_at = None
    if payload.get("exp"):
        try:
            token_expires_at = datetime.fromtimestamp(float(payload["exp"]), tz=timezone.utc)
        except (TypeError, ValueError, OSError):
            token_expires_at = None

    role = str(user.role or UserRole.VIEWER.value)
    return AuthContext(
        user=user,
        org_id=user.org_id,
        role=role,
        jti=str(jti) if jti else None,
        token_expires_at=token_expires_at,
    )


CurrentAuth = Annotated[AuthContext, Depends(get_current_auth)]


def ensure_roles(auth: AuthContext, allowed: Iterable[str]) -> None:
    """Raise 403 unless the caller holds one of the allowed roles."""
    allowed_set = {str(role) for role in allowed}
    if auth.role == UserRole.SUPER_ADMIN.value:
        return
    if auth.role not in allowed_set:
        raise HTTPException(
            status_code=403,
            detail=f"Role {auth.role} is not permitted to perform this action",
        )


def require_roles(*allowed: str):
    """FastAPI dependency factory for explicit role-based access control."""

    async def _guard(auth: CurrentAuth) -> AuthContext:
        ensure_roles(auth, allowed)
        return auth

    return _guard


WriteAuth = Annotated[AuthContext, Depends(require_roles(*WRITE_ROLES))]
SuperAdminAuth = Annotated[AuthContext, Depends(require_roles(UserRole.SUPER_ADMIN.value))]
DossierAuth = Annotated[AuthContext, Depends(require_roles(*DOSSIER_ROLES))]
AdminAuth = Annotated[
    AuthContext,
    Depends(require_roles(UserRole.SUPER_ADMIN.value, UserRole.ADMIN.value)),
]


def require_org(auth: AuthContext) -> UUID:
    """Return the caller's organization, refusing tenant-less accounts."""
    if auth.org_id is None:
        raise HTTPException(
            status_code=403,
            detail="User account is not attached to an organization",
        )
    return auth.org_id


def tenant_scope(query, model, auth: AuthContext):
    """Apply an organization filter to a tenant-owned query."""
    return query.where(model.org_id == require_org(auth))
