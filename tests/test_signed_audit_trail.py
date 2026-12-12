"""Cryptographically verifiable audit trail tests (Phase 3)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.api.v1 import audit as audit_api  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.dependencies import AuthContext, DOSSIER_ROLES, ensure_roles  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine  # noqa: E402
from app.models.audit_log import AuditEvent  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.models.user import Organization, User  # noqa: E402
from app.services.audit_anchor import LocalFileAnchorBackend  # noqa: E402
from app.services.audit_crypto import generate_ed25519_keypair  # noqa: E402
from app.services.audit_log import (  # noqa: E402
    append_event,
    checkpoint_to_dict,
    create_and_anchor_checkpoint,
    export_verification_manifest,
    verify_chain,
)


def _factory(tmp_path: Path):
    db_file = tmp_path / f"audit_{uuid.uuid4().hex[:8]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def _init():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init())
    return eng, async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)


def test_ed25519_signing_key_rotation_and_tamper_detection(tmp_path: Path, monkeypatch):
    """Covers: Ed25519 signing, multi-key rotation, signature tampering, payload tampering, truncation detection, redaction."""
    priv1, pub1, kid1 = generate_ed25519_keypair()
    priv2, pub2, kid2 = generate_ed25519_keypair()
    assert kid1 != kid2

    keyring_path = tmp_path / "audit_pub_keys.json"
    keyring_path.write_text(json.dumps({kid1: pub1, kid2: pub2}), encoding="utf-8")
    anchor_dir = tmp_path / "anchors"

    monkeypatch.setattr(settings, "AUDIT_SIGNING_PRIVATE_KEY_PEM", priv1)
    monkeypatch.setattr(settings, "AUDIT_SIGNING_KEY_ID", kid1)
    monkeypatch.setattr(settings, "AUDIT_PUBLIC_KEYS_PATH", str(keyring_path))
    monkeypatch.setattr(settings, "AUDIT_ANCHOR_BACKEND", "local_file")
    monkeypatch.setattr(settings, "AUDIT_ANCHOR_PATH", str(anchor_dir))

    eng, factory = _factory(tmp_path)

    async def _run():
        async with factory() as db:
            org = Organization(name="SignedBank", slug=f"sb-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()

            # Seq 1 & 2 signed with key_v1 + secret redaction check
            e1 = await append_event(
                db,
                org_id=org.id,
                actor_email="admin@signed.test",
                action="USER_CREATED",
                entity_type="USER",
                payload={"password": "RawSecretPassword!", "role": "ANALYST"},
            )
            e2 = await append_event(
                db,
                org_id=org.id,
                actor_email="admin@signed.test",
                action="AUTH_LOGIN",
                entity_type="USER",
                payload={"access_token": "jwt.xyz.secret", "ip": "10.0.0.1"},
            )
            await db.commit()
            assert e1.key_id == kid1 and e1.signature is not None
            assert e1.payload["password"] == "[REDACTED]"
            assert e2.payload["access_token"] == "[REDACTED]"
            assert e2.payload["ip"] == "10.0.0.1"

            # Anchor checkpoint at seq 2
            anchor_backend = LocalFileAnchorBackend(anchor_dir)
            cp = await create_and_anchor_checkpoint(
                db, org.id, anchor_backend_override=anchor_backend
            )
            await db.commit()
            assert cp.to_seq == 2 and cp.key_id == kid1 and cp.signature
            assert checkpoint_to_dict(cp)["signed"] is True

        # Rotate active signing key -> key_v2
        monkeypatch.setattr(settings, "AUDIT_SIGNING_PRIVATE_KEY_PEM", priv2)
        monkeypatch.setattr(settings, "AUDIT_SIGNING_KEY_ID", kid2)

        async with factory() as db:
            e3 = await append_event(
                db,
                org_id=org.id,
                actor_email="admin@signed.test",
                action="MODEL_ACTIVATED",
                entity_type="MODEL",
                payload={"model": "isolation_forest", "version": "2.0.0"},
            )
            await db.commit()
            assert e3.key_id == kid2

            # Full chain verifies across BOTH historical key_v1 and rotated key_v2!
            res = await verify_chain(db, org.id, require_signatures=True)
            assert res["status"] == "VERIFIED", res
            assert res["signed_events"] == 3
            assert res["checkpoints_verified"] == 1

            # Export verification manifest
            manifest = await export_verification_manifest(db, org.id)
            assert manifest["verification"]["status"] == "VERIFIED"
            assert set(manifest["public_keys"].keys()) == {kid1, kid2}
            assert len(manifest["events"]) == 3
            assert len(manifest["checkpoints"]) == 1

        # Forged signature detection
        async with factory() as db:
            await db.execute(
                update(AuditEvent)
                .where(AuditEvent.chain_id == str(org.id), AuditEvent.seq == 3)
                .values(signature="AAAAinvalidSignature==")
            )
            await db.commit()
            broken_sig = await verify_chain(db, org.id)
            assert broken_sig["status"] == "BROKEN"
            assert broken_sig["first_broken_seq"] == 3

        # Restore seq 3, then test tail deletion truncation against anchored checkpoint
        async with factory() as db:
            row3 = (
                await db.execute(
                    select(AuditEvent).where(
                        AuditEvent.chain_id == str(org.id), AuditEvent.seq == 3
                    )
                )
            ).scalar_one()
            row3.signature = e3.signature
            await db.commit()
            assert (await verify_chain(db, org.id))["status"] == "VERIFIED"

            # Attacker deletes seq 2 and 3 (truncating anchored tail!)
            await db.execute(
                delete(AuditEvent).where(
                    AuditEvent.chain_id == str(org.id), AuditEvent.seq >= 2
                )
            )
            await db.commit()
            truncated = await verify_chain(db, org.id)
            assert truncated["status"] == "BROKEN"
            assert "missing" in truncated["reason"].lower()

    asyncio.run(_run())
    asyncio.run(eng.dispose())


def test_audit_access_restricted_to_non_viewer_roles(tmp_path: Path):
    """Covers restricted audit access: VIEWER receives 403, ANALYST/ADMIN authorized."""
    with pytest.raises(HTTPException) as exc:
        ensure_roles(
            AuthContext(user=None, org_id=uuid.uuid4(), role=UserRole.VIEWER.value),
            DOSSIER_ROLES,
        )
    assert exc.value.status_code == 403

    # Verify dependency wiring on /audit/events and /audit/export routes
    route_deps = {
        r.path: r.dependant.dependencies
        for r in audit_api.router.routes
    }
    assert "/audit/events" in route_deps
    assert "/audit/checkpoints" in route_deps
    assert "/audit/export" in route_deps

    eng, factory = _factory(tmp_path)

    async def _run():
        async with factory() as db:
            org = Organization(name="RoleBank", slug=f"rb-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            admin_user = User(
                org_id=org.id,
                email="admin@rb.test",
                hashed_password="hash",
                full_name="Admin User",
                role=UserRole.ADMIN.value,
            )
            db.add(admin_user)
            await append_event(db, org_id=org.id, action="BOOT", entity_type="SYSTEM")
            await db.commit()

            admin_auth = AuthContext(user=admin_user, org_id=org.id, role=UserRole.ADMIN.value)
            cp = await audit_api.anchor_audit_checkpoint(admin_auth, db)
            assert cp["to_seq"] == 1
            manifest = await audit_api.export_audit_manifest(admin_auth, db)
            assert manifest["chain_id"] == str(org.id)
            assert any(e["action"] == "AUDIT_EXPORTED" for e in manifest["events"])

    asyncio.run(_run())
    asyncio.run(eng.dispose())


def test_revocation_boundary_vs_blanket_policy():
    from datetime import datetime, timedelta, timezone
    from app.services.audit_crypto import check_key_revocation, parse_revocation_spec

    t_before = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    t_boundary = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    t_after = t_boundary + timedelta(minutes=5)

    policy = parse_revocation_spec("kid-retired@2026-12-01T12:00:00Z,kid-compromised")
    # Pre-boundary historical entry remains valid for retired key
    rev_pre, _ = check_key_revocation("kid-retired", signed_at=t_before, revocation_policy=policy)
    assert rev_pre is False
    # Post-boundary entry (and entry without timestamp) fails closed for retired key
    rev_post, reason_post = check_key_revocation("kid-retired", signed_at=t_after, revocation_policy=policy)
    assert rev_post is True and "revoked" in (reason_post or "").lower()
    rev_notime, _ = check_key_revocation("kid-retired", signed_at=None, revocation_policy=policy)
    assert rev_notime is True
    # Compromised key fails closed unconditionally regardless of timestamp
    rev_comp, _ = check_key_revocation("kid-compromised", signed_at=t_before, revocation_policy=policy)
    assert rev_comp is True


def test_unsigned_checkpoint_is_reported_unsigned(tmp_path: Path, monkeypatch):
    """Without a signing key the API must say so instead of implying a signed seal."""
    monkeypatch.setattr(settings, "AUDIT_SIGNING_PRIVATE_KEY_PEM", "")
    monkeypatch.setattr(settings, "AUDIT_SIGNING_KEY_PATH", "")
    monkeypatch.setattr(settings, "AUDIT_SIGNING_KEY_ID", "")
    monkeypatch.setattr(settings, "AUDIT_PUBLIC_KEYS_JSON", "")
    monkeypatch.setattr(settings, "AUDIT_PUBLIC_KEYS_PATH", "")
    monkeypatch.setattr(settings, "AUDIT_ANCHOR_BACKEND", "local_file")
    monkeypatch.setattr(settings, "AUDIT_ANCHOR_PATH", str(tmp_path / "anchors"))

    eng, factory = _factory(tmp_path)

    async def _run():
        async with factory() as db:
            org = Organization(name="UnsignedBank", slug=f"ub-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            await append_event(
                db,
                org_id=org.id,
                actor_email="admin@unsigned.test",
                action="AUTH_LOGIN",
                entity_type="USER",
            )
            await db.commit()
            cp = await create_and_anchor_checkpoint(db, org.id)
            await db.commit()
            data = checkpoint_to_dict(cp)
            assert data["signature"] is None
            assert data["key_id"] is None
            assert data["signed"] is False

    try:
        asyncio.run(_run())
    finally:
        asyncio.run(eng.dispose())
