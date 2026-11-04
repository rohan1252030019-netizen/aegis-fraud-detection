"""
AEGIS - Canonical model artifact store and provenance checks.

Every model loader uses this module. An artifact is only loaded when its
sidecar manifest exists, parses, and its SHA-256 matches the file on disk.
Failed checks never fall back to random weights; callers switch to an explicit
degraded mode instead.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = Path(
    os.environ.get("AEGIS_MODEL_DIR", str(REPO_ROOT / "ml" / "models"))
).resolve()


@dataclass(frozen=True)
class ArtifactStatus:
    status: str                 # VERIFIED | MISSING_ARTIFACT | MISSING_METADATA | CORRUPT_METADATA | HASH_MISMATCH
    artifact_path: str
    sha256: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    degraded: bool = True
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "artifact_path": self.artifact_path,
            "sha256": self.sha256,
            "metadata": self.metadata,
            "degraded": self.degraded,
            "reason": self.reason,
        }


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(meta_path: str | Path) -> dict[str, Any]:
    with open(meta_path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def atomic_write_json(path: str | Path, payload: dict[str, Any]) -> None:
    """Write JSON atomically so a crash cannot leave a half-written manifest."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=target.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def verify_artifact(
    artifact_path: str | Path,
    meta_path: str | Path,
) -> ArtifactStatus:
    artifact = Path(artifact_path)
    meta = Path(meta_path)

    if not artifact.exists():
        return ArtifactStatus(
            status="MISSING_ARTIFACT",
            artifact_path=str(artifact),
            reason=f"Model artifact not found: {artifact.name}",
        )
    if not meta.exists():
        return ArtifactStatus(
            status="MISSING_METADATA",
            artifact_path=str(artifact),
            reason=f"No provenance manifest for {artifact.name}; refusing to load it.",
        )
    try:
        metadata = load_manifest(meta)
    except Exception as exc:
        return ArtifactStatus(
            status="CORRUPT_METADATA",
            artifact_path=str(artifact),
            reason=f"Manifest {meta.name} is unreadable: {type(exc).__name__}",
        )

    expected = str(metadata.get("sha256", "")).lower()
    if not expected:
        return ArtifactStatus(
            status="CORRUPT_METADATA",
            artifact_path=str(artifact),
            metadata=metadata,
            reason=f"Manifest {meta.name} has no sha256 field.",
        )

    actual = sha256_file(artifact)
    if actual.lower() != expected:
        return ArtifactStatus(
            status="HASH_MISMATCH",
            artifact_path=str(artifact),
            sha256=actual,
            metadata=metadata,
            reason=(
                f"Hash mismatch for {artifact.name}: manifest {expected[:12]}… "
                f"but file is {actual[:12]}…"
            ),
        )

    return ArtifactStatus(
        status="VERIFIED",
        artifact_path=str(artifact),
        sha256=actual,
        metadata=metadata,
        degraded=False,
        reason="Artifact hash matches its provenance manifest.",
    )


def build_manifest(
    artifact_path: str | Path,
    *,
    model_name: str,
    version: str,
    model_type: str,
    training: dict[str, Any],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from datetime import datetime, timezone

    payload: dict[str, Any] = {
        "model_name": model_name,
        "version": version,
        "model_type": model_type,
        "artifact": Path(artifact_path).name,
        "sha256": sha256_file(artifact_path),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "training": training,
    }
    if extra:
        payload.update(extra)
    return payload


def artifact_paths(model_dir: str | Path | None, artifact_name: str, meta_name: str) -> tuple[Path, Path]:
    directory = Path(model_dir).resolve() if model_dir else MODEL_DIR
    directory.mkdir(parents=True, exist_ok=True)
    return directory / artifact_name, directory / meta_name
