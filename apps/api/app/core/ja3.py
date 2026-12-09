"""AEGIS — Trusted Reverse-Proxy JA3 TLS Fingerprint Extractor & Spoofing Defense."""
from __future__ import annotations

import hmac
import ipaddress
import logging
import re
from typing import Any

from ml.features.privacy import mask_ip_for_log, mask_ja3_for_log

logger = logging.getLogger("aegis.ja3")

_JA3_HEX_RE = re.compile(r"^[0-9a-f]{32}$")


def is_valid_ja3_hash(value: str | None) -> bool:
    """Strictly require 32-char lowercase hex MD5 format for JA3 hashes."""
    if not value or not isinstance(value, str):
        return False
    return bool(_JA3_HEX_RE.fullmatch(value.strip()))


def _is_trusted_proxy_ip(client_host: str | None, trusted_entries: list[str] | str | None) -> bool:
    if not client_host or not trusted_entries:
        return False
    entries = (
        [e.strip() for e in trusted_entries.split(",") if e.strip()]
        if isinstance(trusted_entries, str)
        else [str(e).strip() for e in trusted_entries if str(e).strip()]
    )
    if not entries:
        return False
    try:
        ip_obj = ipaddress.ip_address(str(client_host).strip())
    except ValueError:
        return False
    for entry in entries:
        try:
            net = ipaddress.ip_network(entry, strict=False)
            if ip_obj in net:
                return True
        except ValueError:
            continue
    return False


def extract_trusted_ja3_hash(request: Any, settings_obj: Any | None = None) -> str | None:
    """Extract and validate X-JA3-Hash strictly from trusted TLS-terminating proxies.

    Defense against client header spoofing:
    - Returns None when ENABLE_JA3_SIGNAL is False.
    - Requires EITHER constant-time shared-secret match (`X-Proxy-Secret` ==
      `JA3_PROXY_SHARED_SECRET`) OR client socket IP inside `JA3_TRUSTED_PROXIES`.
    - Rejects any non-32-char-lowercase-hex X-JA3-Hash value.
    - Logs masked PII only (`mask_ip_for_log` / `mask_ja3_for_log`).
    """
    if settings_obj is None:
        from app.core.config import settings as default_settings

        settings_obj = default_settings

    if not bool(getattr(settings_obj, "ENABLE_JA3_SIGNAL", False)):
        return None

    headers = getattr(request, "headers", {}) or {}
    raw_ja3 = headers.get("x-ja3-hash") or headers.get("X-JA3-Hash")
    if not raw_ja3:
        return None

    client = getattr(request, "client", None)
    client_host = getattr(client, "host", None) if client is not None else None

    expected_secret = str(getattr(settings_obj, "JA3_PROXY_SHARED_SECRET", "") or "").strip()
    provided_secret = str(headers.get("x-proxy-secret") or headers.get("X-Proxy-Secret") or "").strip()
    trusted_proxies = getattr(settings_obj, "JA3_TRUSTED_PROXIES", None)
    has_cidr_policy = bool(
        [e.strip() for e in trusted_proxies.split(",") if e.strip()]
        if isinstance(trusted_proxies, str)
        else [str(e).strip() for e in (trusted_proxies or []) if str(e).strip()]
    )

    secret_ok = bool(expected_secret and provided_secret and hmac.compare_digest(provided_secret, expected_secret))
    cidr_ok = _is_trusted_proxy_ip(client_host, trusted_proxies)

    # Require explicit trust verification:
    # - Fail closed if neither policy is configured.
    # - If both secret & CIDR policy are set, BOTH must pass; otherwise whichever is set must pass.
    if not expected_secret and not has_cidr_policy:
        trusted = False
    elif expected_secret and has_cidr_policy:
        trusted = secret_ok and cidr_ok
    elif expected_secret:
        trusted = secret_ok
    else:
        trusted = cidr_ok

    if not trusted:
        logger.warning(
            "Ignored untrusted X-JA3-Hash header from client=%s",
            mask_ip_for_log(client_host),
        )
        return None

    candidate = str(raw_ja3).strip()
    if not is_valid_ja3_hash(candidate):
        logger.warning(
            "Rejected malformed X-JA3-Hash from trusted proxy client=%s",
            mask_ip_for_log(client_host),
        )
        return None

    logger.debug("Accepted proxy JA3 token=%s", mask_ja3_for_log(candidate))
    return candidate
