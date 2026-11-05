"""Retrain script: candidate registry entry, validation-only comparison, no promotion."""
from __future__ import annotations

import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _hash(path: Path) -> str | None:
    if not path.exists():
        return None
    return sha256(path.read_bytes()).hexdigest()


def test_retrain_writes_candidate_meta_and_does_not_touch_deployed(tmp_path):
    deployed = ROOT / "ml" / "models" / "isolation_forest.joblib"
    before = _hash(deployed)
    candidate = tmp_path / "candidate"
    report = tmp_path / "RETRAIN.md"
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "retrain_models.py"),
            "--accounts",
            "12",
            "--mules",
            "3",
            "--seed",
            "31",
            "--end-time",
            "2026-01-01T00:00:00+00:00",
            "--output-dir",
            str(candidate),
            "--report",
            str(report),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, result.stderr

    meta_path = candidate / "retrain_meta.json"
    assert meta_path.exists()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["promoted"] is False
    assert meta["promotion_status"] == "not promoted"
    assert meta["seed"] == 31
    assert len(meta["data_sha256"]) == 64
    assert meta["git"]["commit"]
    assert "behavioral" in meta["validation_comparison"]
    assert "fusion" in meta["validation_comparison"]
    assert meta["validation_comparison"]["window"] == "validation"
    assert meta["validation_comparison"]["behavioral"]["deployed"]["AP"] is not None
    assert meta["validation_comparison"]["behavioral"]["refit"]["AP"] is not None
    assert meta["artifacts"]["behavioral_model"]["sha256"] == _hash(
        Path(meta["artifacts"]["behavioral_model"]["path"])
    )
    assert meta["artifacts"]["fusion_spec"]["sha256"] == _hash(
        Path(meta["artifacts"]["fusion_spec"]["path"])
    )
    sidecar = candidate / "retrain_meta.json.sha256"
    assert sidecar.exists()
    assert sidecar.read_text(encoding="utf-8").strip() == _hash(meta_path)
    assert report.exists()
    assert "not promoted" in report.read_text(encoding="utf-8")
    # Deployed artifact bytes must be unchanged.
    assert _hash(deployed) == before
