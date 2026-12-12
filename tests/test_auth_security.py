"""Authentication hardening: brute-force limits, refresh rotation, revocation."""
from __future__ import annotations

import asyncio
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials, OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.api.v1 import auth as auth_module  # noqa: E402
from app.core.dependencies import get_current_auth  # noqa: E402
from app.core.security import get_password_hash  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.user import Organization, User  # noqa: E402


def _request(host: str = "127.0.0.1"):
    return SimpleNamespace(client=SimpleNamespace(host=host))


def _form(email: str, password: str) -> OAuth2PasswordRequestForm:
    return OAuth2PasswordRequestForm(
        username=email, password=password, grant_type="password"
    )


def _factory(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'auth.db').as_posix()}"
    )

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        return async_sessionmaker(engine, expire_on_commit=False)

    return engine, asyncio.run(setup())


def _seed_user(factory, email: str, password: str) -> uuid.UUID:
    async def run():
        async with factory() as db:
            org = Organization(name="Auth Bank", slug=f"auth-{uuid.uuid4().hex[:8]}")
            db.add(org)
            await db.flush()
            user = User(
                org_id=org.id,
                email=email,
                hashed_password=get_password_hash(password),
                full_name="Auth Tester",
                role=UserRole.ADMIN.value,
                is_active=True,
                is_verified=True,
            )
            db.add(user)
            await db.commit()
            return user.id

    return asyncio.run(run())


def test_password_hashing_roundtrip_and_bcrypt_limit():
    from app.core.security import get_password_hash, verify_password

    hashed = get_password_hash("ShortButValid1!")
    assert hashed.startswith("$2")
    assert verify_password("ShortButValid1!", hashed) is True
    assert verify_password("wrong", hashed) is False
    assert verify_password("x" * 100, hashed) is False
    with pytest.raises(ValueError):
        get_password_hash("x" * 73)


def test_refresh_rotation_revokes_the_presented_token(tmp_path):
    engine, factory = _factory(tmp_path)
    email = "rotating@bank.example"
    password = "CorrectHorseBattery9!"
    _seed_user(factory, email, password)
    auth_module.reset_login_limiter()

    async def run():
        async with factory() as db:
            tokens = await auth_module.login(_request(), _form(email, password), db)
        assert tokens["access_token"] and tokens["refresh_token"]

        async with factory() as db:
            rotated = await auth_module.refresh(
                auth_module.RefreshRequest(refresh_token=tokens["refresh_token"]), db
            )
        assert rotated["refresh_token"] != tokens["refresh_token"]

        # The old refresh token can never be replayed.
        async with factory() as db:
            with pytest.raises(HTTPException) as exc:
                await auth_module.refresh(
                    auth_module.RefreshRequest(refresh_token=tokens["refresh_token"]), db
                )
        assert exc.value.status_code == 401
        assert "revoked" in str(exc.value.detail).lower()

        # The rotated access token still authenticates.
        async with factory() as db:
            credentials = HTTPAuthorizationCredentials(
                scheme="Bearer", credentials=rotated["access_token"]
            )
            context = await get_current_auth(credentials, db)
        assert context.user.email == email
        assert context.jti

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_logout_revokes_access_and_refresh_tokens(tmp_path):
    engine, factory = _factory(tmp_path)
    email = "logout@bank.example"
    password = "AnotherStrongPass1!"
    _seed_user(factory, email, password)
    auth_module.reset_login_limiter()

    async def run():
        async with factory() as db:
            tokens = await auth_module.login(_request(), _form(email, password), db)
        credentials = HTTPAuthorizationCredentials(
            scheme="Bearer", credentials=tokens["access_token"]
        )
        async with factory() as db:
            context = await get_current_auth(credentials, db)
        async with factory() as db:
            result = await auth_module.logout(
                context,
                auth_module.LogoutRequest(refresh_token=tokens["refresh_token"]),
                db,
            )
        assert result == {"status": "logged_out"}

        async with factory() as db:
            with pytest.raises(HTTPException) as exc:
                await get_current_auth(credentials, db)
        assert exc.value.status_code == 401
        assert "revoked" in str(exc.value.detail).lower()

        async with factory() as db:
            with pytest.raises(HTTPException) as exc:
                await auth_module.refresh(
                    auth_module.RefreshRequest(refresh_token=tokens["refresh_token"]), db
                )
        assert exc.value.status_code == 401

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_login_is_rate_limited_after_repeated_failures(tmp_path, monkeypatch):
    # Pin the threshold/window so the test is independent of a developer's .env
    # (which may raise the threshold above what fits in the window) and so it
    # does not spend minutes running bcrypt for a 500-attempt local override.
    monkeypatch.setattr(auth_module.settings, "LOGIN_RATE_LIMIT_ATTEMPTS", 3)
    monkeypatch.setattr(auth_module.settings, "LOGIN_RATE_LIMIT_WINDOW_SECONDS", 60)
    engine, factory = _factory(tmp_path)
    email = "target@bank.example"
    _seed_user(factory, email, "RightPassword1!")
    auth_module.reset_login_limiter()

    async def run():
        for _ in range(auth_module.settings.LOGIN_RATE_LIMIT_ATTEMPTS):
            async with factory() as db:
                with pytest.raises(HTTPException) as exc:
                    await auth_module.login(_request("10.0.0.5"), _form(email, "wrong"), db)
            assert exc.value.status_code == 401

        async with factory() as db:
            with pytest.raises(HTTPException) as exc:
                await auth_module.login(_request("10.0.0.5"), _form(email, "wrong"), db)
        assert exc.value.status_code == 429
        assert exc.value.headers["Retry-After"]

        # A different client is not blocked by this client's failures.
        async with factory() as db:
            tokens = await auth_module.login(
                _request("10.0.0.6"), _form(email, "RightPassword1!"), db
            )
        assert tokens["access_token"]

    asyncio.run(run())
    asyncio.run(engine.dispose())


def test_pyjwt_rejects_alg_none_expired_and_wrong_issuer_audience():
    import base64
    import json
    from datetime import datetime, timedelta, timezone
    import jwt as pyjwt
    from app.core.security import create_access_token, decode_token

    # Forged alg=none header token must be rejected
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).decode().rstrip("=")
    bdy = base64.urlsafe_b64encode(json.dumps({
        "sub": "00000000-0000-0000-0000-000000000001",
        "exp": 4102444800,
        "iat": 1700000000,
        "iss": auth_module.settings.JWT_ISSUER,
        "aud": auth_module.settings.JWT_AUDIENCE,
        "type": "access",
    }).encode()).decode().rstrip("=")
    with pytest.raises(ValueError):
        decode_token(f"{hdr}.{bdy}.")

    # Expired token rejected
    expired = create_access_token(
        {"sub": "00000000-0000-0000-0000-000000000001"},
        expires_delta=timedelta(minutes=-5),
    )
    with pytest.raises(ValueError):
        decode_token(expired)

    # Wrong issuer / audience rejected even when signed with SECRET_KEY
    wrong_iss = pyjwt.encode(
        {
            "sub": "00000000-0000-0000-0000-000000000001",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=10),
            "iat": datetime.now(timezone.utc),
            "iss": "rogue-issuer",
            "aud": auth_module.settings.JWT_AUDIENCE,
            "type": "access",
        },
        auth_module.settings.SECRET_KEY,
        algorithm="HS256",
    )
    with pytest.raises(ValueError):
        decode_token(wrong_iss)
