"""AEGIS - Ed25519 audit signing and external key rotation verification.

Signing keys MUST be managed outside the database and NEVER committed to git.
Load the active Ed25519 private key from ``AUDIT_SIGNING_PRIVATE_KEY_PEM`` or
``AUDIT_SIGNING_KEY_PATH``, and rotated historical public keys from
``AUDIT_PUBLIC_KEYS_JSON`` / ``AUDIT_PUBLIC_KEYS_PATH``.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from app.core.config import settings


def generate_ed25519_keypair() -> tuple[str, str, str]:
    """Generate ``(private_pem, public_pem, key_id)`` outside the repo/DB."""
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    priv_pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = pub.public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return priv_pem, pub_pem, compute_key_id(pub)


def compute_key_id(public_key: Ed25519PublicKey) -> str:
    raw = public_key.public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return f"ed25519-{hashlib.sha256(raw).hexdigest()[:12]}"


def _load_private_key_from_settings() -> tuple[Ed25519PrivateKey | None, str | None]:
    pem = (settings.AUDIT_SIGNING_PRIVATE_KEY_PEM or "").strip()
    if not pem and (settings.AUDIT_SIGNING_KEY_PATH or "").strip():
        path = Path(settings.AUDIT_SIGNING_KEY_PATH).expanduser()
        if path.exists():
            pem = path.read_text(encoding="utf-8")
    if not pem:
        return None, None
    pem_norm = pem.replace("\\n", "\n")
    key = serialization.load_pem_private_key(pem_norm.encode("utf-8"), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("AUDIT signing key must be an Ed25519 private key.")
    key_id = (settings.AUDIT_SIGNING_KEY_ID or "").strip() or compute_key_id(key.public_key())
    return key, key_id


def _load_public_key(pem_or_b64: str) -> Ed25519PublicKey:
    text = pem_or_b64.strip().replace("\\n", "\n")
    if "BEGIN PUBLIC KEY" in text:
        loaded = serialization.load_pem_public_key(text.encode("utf-8"))
        if not isinstance(loaded, Ed25519PublicKey):
            raise ValueError("Public key in keyring is not Ed25519.")
        return loaded
    raw = base64.b64decode(text.encode("utf-8"))
    return Ed25519PublicKey.from_public_bytes(raw)


def load_public_keyring() -> dict[str, Ed25519PublicKey]:
    """Return all trusted historical + active public keys keyed by ``key_id``."""
    keyring: dict[str, Ed25519PublicKey] = {}

    raw_json = (settings.AUDIT_PUBLIC_KEYS_JSON or "").strip()
    if not raw_json and (settings.AUDIT_PUBLIC_KEYS_PATH or "").strip():
        p = Path(settings.AUDIT_PUBLIC_KEYS_PATH).expanduser()
        if p.exists():
            raw_json = p.read_text(encoding="utf-8").strip()

    if raw_json:
        mapping = json.loads(raw_json)
        if isinstance(mapping, dict):
            for kid, pub_str in mapping.items():
                keyring[str(kid)] = _load_public_key(str(pub_str))

    try:
        priv, active_kid = _load_private_key_from_settings()
        if priv is not None and active_kid:
            keyring[active_kid] = priv.public_key()
    except Exception:  # noqa: BLE001
        pass

    return keyring


def _parse_iso_utc(raw: Any) -> datetime | None:
    if raw is None or str(raw).strip() == "":
        return None
    dt = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_revocation_spec(raw: Any) -> dict[str, datetime | None]:
    """Parse ``AUDIT_REVOKED_KEYS`` supporting blanket ``kid`` and boundary ``kid@ISO8601``."""
    policy: dict[str, datetime | None] = {}
    if not raw:
        return policy
    if isinstance(raw, Mapping):
        for kid, cutoff in raw.items():
            k = str(kid).strip()
            if k:
                policy[k] = _parse_iso_utc(cutoff)
        return policy
    if isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw if str(x).strip()]
    else:
        text = str(raw).strip()
        if not text:
            return policy
        if text.startswith("{") or text.startswith("["):
            try:
                return parse_revocation_spec(json.loads(text))
            except Exception:
                pass
        items = [x.strip() for x in text.split(",") if x.strip()]

    for item in items:
        if "@" in item:
            kid, ts_raw = item.split("@", 1)
            kid = kid.strip()
            if kid:
                policy[kid] = _parse_iso_utc(ts_raw)
        else:
            policy[item] = None
    return policy


def load_revocation_policy() -> dict[str, datetime | None]:
    """Return revocation policy map ``{key_id: cutoff_utc_or_None_for_all}``."""
    return parse_revocation_spec(getattr(settings, "AUDIT_REVOKED_KEYS", "") or "")


def load_revoked_keys() -> set[str]:
    """Return set of unconditionally revoked key IDs."""
    return set(load_revocation_policy().keys())


def check_key_revocation(
    key_id: str,
    *,
    signed_at: datetime | None = None,
    revocation_policy: Mapping[str, datetime | None] | None = None,
) -> tuple[bool, str | None]:
    """Return ``(is_revoked, reason)`` honoring blanket vs boundary revocation."""
    policy = load_revocation_policy() if revocation_policy is None else dict(revocation_policy)
    if key_id not in policy:
        return False, None
    boundary = policy[key_id]
    if boundary is None:
        return True, f"Signing key '{key_id}' has been unconditionally revoked."
    if signed_at is None:
        return True, f"Signing key '{key_id}' revoked at {boundary.isoformat()} and entry lacks timestamp."
    ts = signed_at.replace(tzinfo=timezone.utc) if signed_at.tzinfo is None else signed_at.astimezone(timezone.utc)
    if ts >= boundary:
        return True, f"Signing key '{key_id}' was revoked at {boundary.isoformat()} before event timestamp {ts.isoformat()}."
    return False, None


def export_public_keyring_pem() -> dict[str, str]:
    """Export public keys as PEM strings safe to share with offline verifiers."""
    keyring = load_public_keyring()
    return {
        kid: pub.public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode("utf-8")
        for kid, pub in keyring.items()
    }


def canonical_entry_signing_message(
    *, schema_version: int, chain_id: str, seq: int, entry_hash: str, key_id: str
) -> bytes:
    return f"AEGIS-AUDIT-ENTRY-V{schema_version}:{chain_id}:{seq}:{entry_hash}:{key_id}".encode(
        "utf-8"
    )


def canonical_checkpoint_signing_message(
    *,
    chain_id: str,
    from_seq: int,
    to_seq: int,
    head_hash: str,
    checkpoint_hash: str,
    key_id: str,
) -> bytes:
    return (
        f"AEGIS-AUDIT-CHECKPOINT-V1:{chain_id}:{from_seq}:{to_seq}:{head_hash}:{checkpoint_hash}:{key_id}"
    ).encode("utf-8")


def sign_entry_hash(
    *, schema_version: int, chain_id: str, seq: int, entry_hash: str
) -> tuple[str | None, str | None]:
    """Sign an audit entry hash with the active external Ed25519 private key."""
    priv, key_id = _load_private_key_from_settings()
    if priv is None or key_id is None:
        return None, None
    msg = canonical_entry_signing_message(
        schema_version=schema_version,
        chain_id=chain_id,
        seq=seq,
        entry_hash=entry_hash,
        key_id=key_id,
    )
    sig = base64.b64encode(priv.sign(msg)).decode("ascii")
    return key_id, sig


def verify_entry_signature(
    *,
    schema_version: int,
    chain_id: str,
    seq: int,
    entry_hash: str,
    key_id: str | None,
    signature: str | None,
    keyring: dict[str, Ed25519PublicKey] | None = None,
    signed_at: datetime | None = None,
    revocation_policy: Mapping[str, datetime | None] | None = None,
) -> tuple[bool, str]:
    if not signature and not key_id:
        return True, "UNSIGNED"
    if not signature or not key_id:
        return False, "Entry has incomplete signature metadata (missing key_id or signature)."
    is_rev, rev_reason = check_key_revocation(
        key_id, signed_at=signed_at, revocation_policy=revocation_policy
    )
    if is_rev:
        return False, rev_reason or f"Signing key '{key_id}' has been revoked."
    keys = keyring if keyring is not None else load_public_keyring()
    pub = keys.get(key_id)
    if pub is None:
        return False, f"Unknown Ed25519 signing key_id '{key_id}'."
    try:
        raw_sig = base64.b64decode(signature.encode("ascii"), validate=True)
        msg = canonical_entry_signing_message(
            schema_version=schema_version,
            chain_id=chain_id,
            seq=seq,
            entry_hash=entry_hash,
            key_id=key_id,
        )
        pub.verify(raw_sig, msg)
        return True, "VALID_SIGNATURE"
    except (InvalidSignature, ValueError):
        return False, f"Ed25519 signature verification failed for seq {seq} (key {key_id})."


def sign_checkpoint_hash(
    *,
    chain_id: str,
    from_seq: int,
    to_seq: int,
    head_hash: str,
    checkpoint_hash: str,
) -> tuple[str | None, str | None]:
    priv, key_id = _load_private_key_from_settings()
    if priv is None or key_id is None:
        return None, None
    msg = canonical_checkpoint_signing_message(
        chain_id=chain_id,
        from_seq=from_seq,
        to_seq=to_seq,
        head_hash=head_hash,
        checkpoint_hash=checkpoint_hash,
        key_id=key_id,
    )
    sig = base64.b64encode(priv.sign(msg)).decode("ascii")
    return key_id, sig


def verify_checkpoint_signature(
    *,
    chain_id: str,
    from_seq: int,
    to_seq: int,
    head_hash: str,
    checkpoint_hash: str,
    key_id: str | None,
    signature: str | None,
    keyring: dict[str, Ed25519PublicKey] | None = None,
    signed_at: datetime | None = None,
    revocation_policy: Mapping[str, datetime | None] | None = None,
) -> tuple[bool, str]:
    if not signature and not key_id:
        return True, "UNSIGNED"
    if not signature or not key_id:
        return False, "Checkpoint has incomplete signature metadata."
    is_rev, rev_reason = check_key_revocation(
        key_id, signed_at=signed_at, revocation_policy=revocation_policy
    )
    if is_rev:
        return False, rev_reason or f"Checkpoint signing key '{key_id}' has been revoked."
    keys = keyring if keyring is not None else load_public_keyring()
    pub = keys.get(key_id)
    if pub is None:
        return False, f"Unknown checkpoint signing key_id '{key_id}'."
    try:
        raw_sig = base64.b64decode(signature.encode("ascii"), validate=True)
        msg = canonical_checkpoint_signing_message(
            chain_id=chain_id,
            from_seq=from_seq,
            to_seq=to_seq,
            head_hash=head_hash,
            checkpoint_hash=checkpoint_hash,
            key_id=key_id,
        )
        pub.verify(raw_sig, msg)
        return True, "VALID_SIGNATURE"
    except (InvalidSignature, ValueError):
        return False, f"Checkpoint Ed25519 signature verification failed for seq {to_seq}."


def signing_status() -> dict[str, Any]:
    priv, active_kid = _load_private_key_from_settings()
    keys = load_public_keyring()
    return {
        "signing_configured": priv is not None,
        "active_key_id": active_kid,
        "trusted_key_ids": sorted(keys.keys()),
        "algorithm": "Ed25519" if priv is not None else None,
    }
