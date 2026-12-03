"""
AEGIS - Security & JWT Authentication
"""
from __future__ import annotations
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
import bcrypt
import jwt
from jwt import PyJWTError
from app.core.config import settings

# bcrypt has a hard 72-byte input limit. We enforce it explicitly instead of
# silently truncating, and use the native bcrypt API because passlib is not
# compatible with bcrypt >= 4.1 (missing ``__about__``) and fails its own
# backend self-test.
MAX_PASSWORD_BYTES = 72


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not plain_password or not hashed_password:
        return False
    try:
        encoded = plain_password.encode("utf-8")
        if len(encoded) > MAX_PASSWORD_BYTES:
            return False
        return bcrypt.checkpw(encoded, hashed_password.encode("utf-8"))
    except (TypeError, ValueError):
        return False


def get_password_hash(password: str) -> str:
    encoded = (password or "").encode("utf-8")
    if not encoded:
        raise ValueError("Password must not be empty.")
    if len(encoded) > MAX_PASSWORD_BYTES:
        raise ValueError(
            f"Password must be at most {MAX_PASSWORD_BYTES} bytes when UTF-8 encoded."
        )
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode("utf-8")


def create_access_token(data: dict[str, Any], expires_delta: timedelta | None = None) -> str:
    now = datetime.now(timezone.utc)
    to_encode = data.copy()
    expire = now + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode["exp"] = expire
    to_encode["iat"] = now
    to_encode["iss"] = settings.JWT_ISSUER
    to_encode["aud"] = settings.JWT_AUDIENCE
    to_encode["type"] = "access"
    to_encode["jti"] = secrets.token_urlsafe(24)
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_refresh_token(data: dict[str, Any]) -> str:
    now = datetime.now(timezone.utc)
    to_encode = data.copy()
    expire = now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    to_encode["exp"] = expire
    to_encode["iat"] = now
    to_encode["iss"] = settings.JWT_ISSUER
    to_encode["aud"] = settings.JWT_AUDIENCE
    to_encode["type"] = "refresh"
    to_encode["jti"] = secrets.token_urlsafe(24)
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str) -> dict[str, Any]:
    try:
        header = jwt.get_unverified_header(token)
        alg = str(header.get("alg") or "").upper()
        if not alg or alg == "NONE" or alg != settings.ALGORITHM.upper():
            raise ValueError(f"Unsupported or disallowed JWT algorithm: {alg!r}")
        return jwt.decode(
            token,
            settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            issuer=settings.JWT_ISSUER,
            audience=settings.JWT_AUDIENCE,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
    except PyJWTError as e:
        raise ValueError(f"Invalid token: {e}") from e


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
