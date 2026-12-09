"""AEGIS Privacy & PII Masking Helpers for Telemetry Logging and Diagnostics.

Ensures raw `ip_address`, `device_id`, and `location` PII never appear verbatim in
structured logs, audit trails, or diagnostic error traces while preserving stable
non-reversible correlation hashes (`ip_<sha12>`, `dev_<sha12>`, `loc_<sha12>`).
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
from typing import Any

logger = logging.getLogger(__name__)

_PII_FIELDS = frozenset({"ip_address", "device_id", "location", "ja3_hash", "ja3"})
_SALT_ENV_VAR = "AEGIS_PII_MASK_SALT"


def _resolve_salt() -> str:
    """Return the log-pseudonym salt, failing closed in production.

    Precedence: explicit environment secret -> random per-process salt (dev/test).
    A constant fallback is deliberately forbidden so log hashes cannot be
    rainbow-tabled across deployments.
    """
    configured = os.environ.get(_SALT_ENV_VAR, "").strip()
    if configured:
        return configured
    environment = os.environ.get("ENVIRONMENT", "development").strip().lower()
    if environment == "production":
        raise RuntimeError(
            f"{_SALT_ENV_VAR} must be set to an environment-managed secret in production; "
            "refusing to start with a predictable PII log-mask salt."
        )
    generated = secrets.token_hex(16)
    logger.warning(
        "%s is not set; using a random per-process PII log-mask salt. "
        "Cross-process log correlation will not be stable until a secret is configured.",
        _SALT_ENV_VAR,
    )
    return generated


_SALT = _resolve_salt()


def hash_pii_token(value: str, prefix: str = "pii") -> str:
    """Return deterministic truncated salted SHA-256 pseudonym for logs."""
    clean = (value or "").strip()
    if not clean:
        return ""
    digest = hashlib.sha256(f"{_SALT}:{prefix}:{clean}".encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def mask_ip_for_log(ip: str | None) -> str:
    """Mask raw IPv4/IPv6 to non-identifying pseudonymous prefix + hash."""
    if not ip or not str(ip).strip():
        return ""
    return hash_pii_token(str(ip), prefix="ip")


def mask_device_for_log(device_id: str | None) -> str:
    """Mask device fingerprint before emitting to logs or traces."""
    if not device_id or not str(device_id).strip():
        return ""
    return hash_pii_token(str(device_id), prefix="dev")


def mask_location_for_log(location: str | None) -> str:
    """Mask granular user location string before emitting to logs."""
    if not location or not str(location).strip():
        return ""
    return hash_pii_token(str(location), prefix="loc")


def mask_ja3_for_log(ja3_hash: str | None) -> str:
    """Mask raw JA3 TLS fingerprint before emitting to logs or audit trails."""
    if not ja3_hash or not str(ja3_hash).strip():
        return ""
    return hash_pii_token(str(ja3_hash).strip().lower(), prefix="ja3")


def sanitize_log_telemetry(payload: Any) -> Any:
    """Recursively mask `ip_address`, `device_id`, `location`, and `ja3_hash` inside log dictionaries."""
    if isinstance(payload, dict):
        out: dict[str, Any] = {}
        for k, v in payload.items():
            kl = str(k).lower()
            if kl == "ip_address":
                out[k] = mask_ip_for_log(str(v) if v is not None else "")
            elif kl == "device_id":
                out[k] = mask_device_for_log(str(v) if v is not None else "")
            elif kl == "location":
                out[k] = mask_location_for_log(str(v) if v is not None else "")
            elif kl in {"ja3_hash", "ja3", "ja3_raw"}:
                out[k] = mask_ja3_for_log(str(v) if v is not None else "")
            elif kl in _PII_FIELDS:
                out[k] = hash_pii_token(str(v) if v is not None else "", prefix=kl[:3])
            else:
                out[k] = sanitize_log_telemetry(v)
        return out
    if isinstance(payload, list):
        return [sanitize_log_telemetry(item) for item in payload]
    return payload
