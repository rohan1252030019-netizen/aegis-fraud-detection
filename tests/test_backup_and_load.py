"""Backup/restore DR verification, Compose/Dockerfile validation & load benchmark tests (Phases 11-13)."""
from __future__ import annotations

import asyncio
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.backup_restore import create_backup_bundle, verify_and_restore_bundle  # noqa: E402
from scripts.load_test import run_benchmark  # noqa: E402


def test_backup_create_verify_tamper_detection_and_restore(tmp_path: Path):
    src_db = tmp_path / "src.db"
    conn = sqlite3.connect(str(src_db))
    conn.execute("CREATE TABLE demo (id INTEGER PRIMARY KEY, val TEXT)")
    conn.execute("INSERT INTO demo VALUES (1, 'aegis-row')")
    conn.commit()
    conn.close()

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    (models_dir / "model.txt").write_text("artifact-v1", encoding="utf-8")

    anchors_dir = tmp_path / "anchors"
    anchors_dir.mkdir()
    (anchors_dir / "cp.json").write_text('{"seq": 1}', encoding="utf-8")

    out_dir = tmp_path / "backups"
    manifest = create_backup_bundle(
        output_dir=out_dir,
        sqlite_db_path=src_db,
        models_dir=models_dir,
        anchors_dir=anchors_dir,
    )
    assert manifest["file_count"] == 3
    bundle_dir = Path(manifest["bundle_dir"])

    restore_db = tmp_path / "restored.db"
    restore_models = tmp_path / "restored_models"
    restore_anchors = tmp_path / "restored_anchors"
    res = verify_and_restore_bundle(
        bundle_dir=bundle_dir,
        restore_sqlite_path=restore_db,
        restore_models_dir=restore_models,
        restore_anchors_dir=restore_anchors,
    )
    assert res["restored"] is True
    rconn = sqlite3.connect(str(restore_db))
    assert rconn.execute("SELECT val FROM demo WHERE id=1").fetchone()[0] == "aegis-row"
    rconn.close()

    # Checksum tamper refusal test
    (bundle_dir / "models" / "model.txt").write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="checksum mismatch"):
        verify_and_restore_bundle(bundle_dir=bundle_dir, restore_models_dir=tmp_path / "x")


def test_docker_files_and_compose_static_integrity():
    api_dockerfile = (ROOT / "docker" / "api" / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY config /app/config" in api_dockerfile
    assert "COPY ml /app/ml" in api_dockerfile
    assert "USER aegis" in api_dockerfile
    assert "HEALTHCHECK" in api_dockerfile

    compose_text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    for svc in ("postgres:", "redis:", "migrate:", "api:", "worker:", "beat:", "web:", "prometheus:"):
        assert svc in compose_text
    assert "service_healthy" in compose_text

    # Validate compose YAML if docker compose CLI is available
    if shutil.which("docker") is None:
        return
    docker = subprocess.run(["docker", "--version"], capture_output=True, text=True)
    if docker.returncode == 0:
        cfg = subprocess.run(
            ["docker", "compose", "config", "-q"],
            cwd=str(ROOT),
            env={"DB_PASSWORD": "testpw", "SECRET_KEY": "x" * 36, "PATH": ""},
            capture_output=True,
            text=True,
        )
        # Do not rely solely on empty PATH; run with inherited env override safely
        if cfg.returncode != 0:
            import os
            env = os.environ.copy()
            env.setdefault("DB_PASSWORD", "testpw")
            env.setdefault("SECRET_KEY", "x" * 36)
            cfg2 = subprocess.run(
                ["docker", "compose", "config", "-q"], cwd=str(ROOT), env=env, capture_output=True, text=True
            )
            assert cfg2.returncode == 0, cfg2.stderr


def test_load_benchmark_smoke():
    report = asyncio.run(run_benchmark(concurrency=4, requests_per_endpoint=8))
    assert report["endpoints"]["/health/live"]["errors"] == 0
    assert report["endpoints"]["/api/v1/analytics/overview"]["errors"] == 0
    assert report["endpoints"]["/api/v1/analytics/overview"]["p95_ms"] >= 0.0
