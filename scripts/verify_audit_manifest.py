"""Offline cryptographic verifier for exported AEGIS audit manifests.

Allows an external auditor with NO database access to independently verify
sequence continuity, canonical SHA-256 hash links (v1 and v2), Ed25519
signatures across rotated or revoked public keys, external anchor proofs,
and checkpoint integrity against independently trusted public keys.

Usage:
    python scripts/verify_audit_manifest.py --manifest aegis-audit-manifest.json \
        --trusted-keys trusted_keyring.json --anchor-dir /path/to/anchors
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey  # noqa: E402

from app.services.audit_anchor import LocalFileAnchorBackend  # noqa: E402
from app.services.audit_crypto import (  # noqa: E402
    check_key_revocation,
    parse_revocation_spec,
    verify_checkpoint_signature,
    verify_entry_signature,
)
from app.services.audit_log import (  # noqa: E402
    GENESIS_HASH,
    compute_checkpoint_hash,
    compute_entry_hash,
)


def _parse_keyring(raw_keys: Mapping[str, Any]) -> dict[str, Ed25519PublicKey]:
    keyring: dict[str, Ed25519PublicKey] = {}
    for kid, val in raw_keys.items():
        if isinstance(val, Ed25519PublicKey):
            keyring[str(kid)] = val
        else:
            loaded = serialization.load_pem_public_key(str(val).encode("utf-8"))
            if isinstance(loaded, Ed25519PublicKey):
                keyring[str(kid)] = loaded
    return keyring


def verify_manifest_dict(
    manifest: dict[str, Any],
    *,
    trusted_public_keys: Mapping[str, Any] | None = None,
    revoked_key_ids: set[str] | None = None,
    anchor_dir: Path | str | None = None,
) -> tuple[bool, dict[str, Any]]:
    chain_id = str(manifest.get("chain_id") or "")
    events = manifest.get("events", [])
    checkpoints = manifest.get("checkpoints", [])

    # Prefer independently pinned trusted public keys when provided; reject untrusted manifest keys.
    if trusted_public_keys is not None:
        keyring = _parse_keyring(trusted_public_keys)
    else:
        keyring = _parse_keyring(manifest.get("public_keys", {}))
    revoked_policy = parse_revocation_spec(revoked_key_ids or ())

    external_anchors: list[dict[str, Any]] = []
    if anchor_dir is not None and chain_id:
        external_anchors = LocalFileAnchorBackend(root_dir=anchor_dir).list_anchors(chain_id)

    if not events:
        broken = bool(checkpoints or external_anchors)
        return not broken, {"status": "EMPTY" if not broken else "BROKEN", "events": 0}

    prev_hash = GENESIS_HASH
    expected_seq = 1
    by_seq: dict[int, dict] = {}
    for ev in events:
        seq = int(ev["seq"])
        if seq != expected_seq:
            return False, {"status": "BROKEN", "seq": seq, "reason": f"Expected seq {expected_seq}, got {seq}"}
        if ev["prev_hash"] != prev_hash:
            return False, {"status": "BROKEN", "seq": seq, "reason": "Previous hash link mismatch"}
        kid = ev.get("key_id")
        schema_ver = int(ev.get("schema_version", 1))
        created = datetime.fromisoformat(str(ev["created_at"]).replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if kid:
            is_rev, rev_msg = check_key_revocation(
                str(kid), signed_at=created, revocation_policy=revoked_policy
            )
            if is_rev:
                return False, {"status": "BROKEN", "seq": seq, "reason": rev_msg or f"Signing key {kid!r} is revoked."}
        recomputed = compute_entry_hash(
            prev_hash=ev["prev_hash"],
            chain_id=str(ev["chain_id"]),
            seq=seq,
            actor_id=ev.get("actor_id"),
            actor_email=ev.get("actor_email"),
            action=ev["action"],
            entity_type=ev["entity_type"],
            entity_id=ev.get("entity_id"),
            outcome=ev["outcome"],
            payload=ev.get("payload"),
            created_at=created,
            schema_version=schema_ver,
            correlation_id=ev.get("correlation_id"),
        )
        if recomputed != ev["entry_hash"]:
            return False, {"status": "BROKEN", "seq": seq, "reason": "Entry hash mismatch"}
        ok_sig, sig_msg = verify_entry_signature(
            schema_version=schema_ver,
            chain_id=str(ev["chain_id"]),
            seq=seq,
            entry_hash=ev["entry_hash"],
            key_id=kid,
            signature=ev.get("signature"),
            keyring=keyring,
            signed_at=created,
            revocation_policy=revoked_policy,
        )
        if not ok_sig:
            return False, {"status": "BROKEN", "seq": seq, "reason": sig_msg}
        by_seq[seq] = ev
        prev_hash = ev["entry_hash"]
        expected_seq += 1

    cp_seqs: set[int] = set()
    for cp in checkpoints:
        to_seq = int(cp["to_seq"])
        cp_seqs.add(to_seq)
        anchor_ev = by_seq.get(to_seq)
        if not anchor_ev or anchor_ev["entry_hash"] != cp["head_hash"]:
            return False, {"status": "BROKEN", "seq": to_seq, "reason": "Checkpoint mismatch"}
        cp_kid = cp.get("key_id")
        cp_anchored_at = None
        if cp.get("anchored_at"):
            cp_anchored_at = datetime.fromisoformat(str(cp["anchored_at"]).replace("Z", "+00:00"))
            if cp_anchored_at.tzinfo is None:
                cp_anchored_at = cp_anchored_at.replace(tzinfo=timezone.utc)
        if cp_kid:
            is_rev, rev_msg = check_key_revocation(
                str(cp_kid), signed_at=cp_anchored_at, revocation_policy=revoked_policy
            )
            if is_rev:
                return False, {"status": "BROKEN", "seq": to_seq, "reason": rev_msg or f"Checkpoint key {cp_kid!r} is revoked."}
        cp_hash = compute_checkpoint_hash(
            chain_id=str(cp["chain_id"]),
            from_seq=int(cp["from_seq"]),
            to_seq=to_seq,
            entry_count=int(cp["entry_count"]),
            head_hash=cp["head_hash"],
        )
        if cp_hash != cp["checkpoint_hash"]:
            return False, {"status": "BROKEN", "seq": to_seq, "reason": "Checkpoint hash tampered"}
        ok_cp, cp_msg = verify_checkpoint_signature(
            chain_id=str(cp["chain_id"]),
            from_seq=int(cp["from_seq"]),
            to_seq=to_seq,
            head_hash=cp["head_hash"],
            checkpoint_hash=cp["checkpoint_hash"],
            key_id=cp_kid,
            signature=cp.get("signature"),
            keyring=keyring,
            signed_at=cp_anchored_at,
            revocation_policy=revoked_policy,
        )
        if not ok_cp:
            return False, {"status": "BROKEN", "seq": to_seq, "reason": cp_msg}

    for ext_cp in external_anchors:
        ext_seq = int(ext_cp["to_seq"])
        anchor_ev = by_seq.get(ext_seq)
        if not anchor_ev or anchor_ev["entry_hash"] != ext_cp.get("head_hash"):
            return False, {
                "status": "BROKEN",
                "seq": ext_seq,
                "reason": f"External anchor mismatch/truncation at seq {ext_seq}",
            }
        if ext_seq not in cp_seqs:
            return False, {
                "status": "BROKEN",
                "seq": ext_seq,
                "reason": f"Manifest omitted external anchor checkpoint at seq {ext_seq}",
            }

    return True, {
        "status": "VERIFIED",
        "chain_id": chain_id,
        "events": len(events),
        "checkpoints_verified": len(checkpoints),
        "trusted_key_mode": "external_pinned" if trusted_public_keys is not None else "manifest_embedded",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify an exported AEGIS audit manifest offline")
    parser.add_argument("--manifest", required=True, help="Path to exported JSON manifest")
    parser.add_argument("--trusted-keys", help="Optional JSON mapping {key_id: pem_public_key}")
    parser.add_argument("--revoked-keys", default="", help="Comma-separated revoked key_ids")
    parser.add_argument("--anchor-dir", help="Optional external anchor directory to detect DB/manifest truncation")
    args = parser.parse_args()
    data = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    trusted = json.loads(Path(args.trusted_keys).read_text(encoding="utf-8")) if args.trusted_keys else None
    revoked = {k.strip() for k in args.revoked_keys.split(",") if k.strip()}
    ok, report = verify_manifest_dict(
        data,
        trusted_public_keys=trusted,
        revoked_key_ids=revoked,
        anchor_dir=args.anchor_dir,
    )
    print(json.dumps(report, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
