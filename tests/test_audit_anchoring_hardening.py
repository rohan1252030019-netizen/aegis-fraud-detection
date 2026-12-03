"""Hardening tests for External Audit Anchoring, Truncation, Rotation, Revocation, and Offline Verify."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import uuid

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine  # noqa: E402
from app.models.audit_log import AuditCheckpoint, AuditEvent  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services.audit_anchor import LocalFileAnchorBackend  # noqa: E402
from app.services.audit_crypto import generate_ed25519_keypair  # noqa: E402
from app.services.audit_log import (  # noqa: E402
    append_event,
    create_and_anchor_checkpoint,
    export_verification_manifest,
    verify_chain,
)
from scripts.verify_audit_manifest import verify_manifest_dict  # noqa: E402


def _factory(tmp_path: Path):
    db_file = tmp_path / f"audit_harden_{uuid.uuid4().hex[:8]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def _init():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_init())
    return eng, async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)


def test_audit_anchoring_hardening_full_matrix(tmp_path: Path, monkeypatch):
    anchor_dir = tmp_path / "anchors"
    priv1, pub1, kid1 = generate_ed25519_keypair()
    priv2, pub2, kid2 = generate_ed25519_keypair()
    _, rogue_pub, rogue_kid = generate_ed25519_keypair()

    keyring_path = tmp_path / "audit_pub_keys.json"
    keyring_path.write_text(json.dumps({kid1: pub1, kid2: pub2}), encoding="utf-8")

    monkeypatch.setattr(settings, "AUDIT_ANCHOR_BACKEND", "local_file")
    monkeypatch.setattr(settings, "AUDIT_ANCHOR_PATH", str(anchor_dir))
    monkeypatch.setattr(settings, "AUDIT_SIGNING_PRIVATE_KEY_PEM", priv1)
    monkeypatch.setattr(settings, "AUDIT_SIGNING_KEY_ID", kid1)
    monkeypatch.setattr(settings, "AUDIT_PUBLIC_KEYS_PATH", str(keyring_path))
    monkeypatch.setattr(settings, "AUDIT_REVOKED_KEYS", "")

    eng, factory = _factory(tmp_path)

    async def _run():
        async with factory() as db:
            org = Organization(name="HardenedBank", slug=f"hb-{uuid.uuid4().hex[:6]}")
            db.add(org)
            await db.flush()
            org_id = org.id

            # 1. Append initial events under kid1 and anchor checkpoint
            await append_event(db, org_id=org_id, action="INIT", entity_type="ORG", entity_id=str(org_id))
            await append_event(db, org_id=org_id, action="UPLOAD", entity_type="TXN", entity_id="B1")
            await db.commit()

            cp1 = await create_and_anchor_checkpoint(db, org_id=org_id)
            await db.commit()
            assert cp1.to_seq == 2
            assert Path(cp1.anchor_reference).exists()

            # 2. Anchor failure recovery: failing backend raises without corrupting DB checkpoints, then succeeds
            class FailingAnchor:
                name = "failing_stub"
                def anchor_checkpoint(self, checkpoint):
                    raise RuntimeError("Simulated S3 outage")
                def verify_anchor(self, checkpoint, anchor_reference):
                    return False, "unreachable"

            await append_event(db, org_id=org_id, action="INVESTIGATE", entity_type="JOB", entity_id="J1")
            await db.commit()
            with pytest.raises(RuntimeError, match="Simulated S3 outage"):
                await create_and_anchor_checkpoint(db, org_id=org_id, anchor_backend_override=FailingAnchor())
            await db.rollback()

            # Retry succeeds with local anchor backend + signing key rotation (kid1 -> kid2)
            monkeypatch.setattr(settings, "AUDIT_SIGNING_PRIVATE_KEY_PEM", priv2)
            monkeypatch.setattr(settings, "AUDIT_SIGNING_KEY_ID", kid2)
            await append_event(db, org_id=org_id, action="ROTATED", entity_type="KEY", entity_id=kid2)
            await db.commit()
            cp2 = await create_and_anchor_checkpoint(db, org_id=org_id)
            await db.commit()
            assert cp2.to_seq == 4
            assert cp2.key_id == kid2

            ok_online = await verify_chain(db, org_id, require_signatures=True)
            assert ok_online["status"] == "VERIFIED"
            assert ok_online["checkpoints_verified"] == 2

            # 3. Export manifest & test offline verification against independently trusted public keys
            manifest = await export_verification_manifest(db, org_id)
            pinned_keys = {kid1: pub1, kid2: pub2}
            ok_off, rep_off = verify_manifest_dict(
                manifest, trusted_public_keys=pinned_keys, anchor_dir=anchor_dir
            )
            assert ok_off and rep_off["trusted_key_mode"] == "external_pinned"

            # Untrusted manifest substitution: rogue key rejected under pinned trusted_public_keys
            tampered_manifest = json.loads(json.dumps(manifest))
            tampered_manifest["public_keys"][rogue_kid] = rogue_pub
            tampered_manifest["events"][0]["key_id"] = rogue_kid
            ok_rogue, rep_rogue = verify_manifest_dict(tampered_manifest, trusted_public_keys=pinned_keys)
            assert not ok_rogue and rep_rogue["status"] == "BROKEN"

            # Revoked-key policy (offline & online): revoking kid1 rejects chain cleanly
            ok_rev_off, rep_rev_off = verify_manifest_dict(
                manifest, trusted_public_keys=pinned_keys, revoked_key_ids={kid1}
            )
            assert not ok_rev_off and "revoked" in rep_rev_off["reason"].lower()

            monkeypatch.setattr(settings, "AUDIT_REVOKED_KEYS", kid1)
            rev_online = await verify_chain(db, org_id)
            assert rev_online["status"] == "BROKEN"
            assert "revoked" in rev_online["reason"].lower()
            monkeypatch.setattr(settings, "AUDIT_REVOKED_KEYS", "")

            # 4. Anchor rollback / overwrite protection
            backend = LocalFileAnchorBackend(root_dir=anchor_dir)
            with pytest.raises((ValueError, RuntimeError), match="Rollback|rollback|tampering"):
                backend.anchor_checkpoint({
                    "chain_id": manifest["chain_id"],
                    "from_seq": 1,
                    "to_seq": 2,
                    "entry_count": 2,
                    "head_hash": "deadbeef" * 8,
                    "checkpoint_hash": "badhash" * 8,
                })

            # 5. Chain truncation detection EVEN IF attacker deletes BOTH tail events AND DB checkpoint row!
            chain_id = manifest["chain_id"]
            await db.execute(
                delete(AuditCheckpoint).where(
                    AuditCheckpoint.chain_id == chain_id, AuditCheckpoint.to_seq == 4
                )
            )
            await db.execute(
                delete(AuditEvent).where(AuditEvent.chain_id == chain_id, AuditEvent.seq >= 3)
            )
            await db.commit()

            trunc_res = await verify_chain(db, org_id)
            assert trunc_res["status"] == "BROKEN"
            assert "missing from database" in trunc_res["reason"].lower()

            # Offline verifier with --anchor-dir also catches omitted checkpoint / truncated tail!
            trunc_manifest = json.loads(json.dumps(manifest))
            trunc_manifest["events"] = trunc_manifest["events"][:2]
            trunc_manifest["checkpoints"] = trunc_manifest["checkpoints"][:1]
            ok_trunc, rep_trunc = verify_manifest_dict(
                trunc_manifest, trusted_public_keys=pinned_keys, anchor_dir=anchor_dir
            )
            assert not ok_trunc and rep_trunc["status"] == "BROKEN"

    asyncio.run(_run())
    asyncio.run(eng.dispose())
