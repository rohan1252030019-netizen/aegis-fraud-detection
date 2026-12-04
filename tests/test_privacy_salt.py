"""PII log-mask salt: env-managed in production, random per process in dev/test."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def test_hash_is_deterministic_within_process_and_changes_with_salt(monkeypatch):
    import ml.features.privacy as privacy

    first = privacy.hash_pii_token("203.0.113.9", prefix="ip")
    second = privacy.hash_pii_token("203.0.113.9", prefix="ip")
    assert first == second
    assert first.startswith("ip_") and "203.0.113.9" not in first

    monkeypatch.setattr(privacy, "_SALT", privacy._SALT + "-rotated")
    rotated = privacy.hash_pii_token("203.0.113.9", prefix="ip")
    assert rotated != first


def test_production_requires_salt_and_development_uses_random_per_process_salt():
    base_env = os.environ.copy()
    base_env.pop("AEGIS_PII_MASK_SALT", None)
    base_env.pop("ENVIRONMENT", None)
    base_env["PYTHONPATH"] = str(ROOT)

    prod = subprocess.run(
        [sys.executable, "-c", "import ml.features.privacy"],
        cwd=str(ROOT),
        env={**base_env, "ENVIRONMENT": "production"},
        capture_output=True,
        text=True,
    )
    assert prod.returncode != 0
    assert "AEGIS_PII_MASK_SALT" in (prod.stderr + prod.stdout)

    dev = subprocess.run(
        [sys.executable, "-c", "import ml.features.privacy as p; print(p._SALT)"],
        cwd=str(ROOT),
        env={**base_env, "ENVIRONMENT": "development"},
        capture_output=True,
        text=True,
    )
    assert dev.returncode == 0
    salt = dev.stdout.strip().splitlines()[-1]
    assert salt and salt != "aegis-pii-log-salt-v1"
    assert len(salt) >= 16
    assert "AEGIS_PII_MASK_SALT" in dev.stderr
