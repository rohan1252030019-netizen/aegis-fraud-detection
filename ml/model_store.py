"""
AEGIS - Canonical model artifact store and provenance checks.

Every model loader uses this module. An artifact is only loaded when its
sidecar manifest exists, parses, and its SHA-256 matches the file on disk.
Failed checks never fall back to random weights; callers switch to an explicit
degraded mode instead.
"""
from __future__ import annotations

import hashlib
import importlib.metadata as importlib_metadata
import json
import os
import platform
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = Path(
    os.environ.get("AEGIS_MODEL_DIR", str(REPO_ROOT / "ml" / "models"))
).resolve()

_RUNTIME_PACKAGES: tuple[tuple[str, str], ...] = (
    ("numpy", "numpy"),
    ("pandas", "pandas"),
    ("scikit_learn", "scikit-learn"),
    ("xgboost", "xgboost"),
    ("shap", "shap"),
    ("joblib", "joblib"),
    ("torch", "torch"),
)


def _installed_version(dist_name: str) -> str | None:
    try:
        return importlib_metadata.version(dist_name)
    except importlib_metadata.PackageNotFoundError:
        return None


def _major_minor(version_str: str | None) -> tuple[int, int] | None:
    if not version_str:
        return None
    base = str(version_str).split("+", 1)[0].split("-", 1)[0]
    parts = []
    for token in base.split(".")[:2]:
        digits = "".join(ch for ch in token if ch.isdigit())
        if not digits:
            return None
        parts.append(int(digits))
    if len(parts) < 2:
        return None
    return (parts[0], parts[1])


def runtime_dependency_versions() -> dict[str, str]:
    """Capture Python and core ML runtime package versions for artifact manifests."""
    deps: dict[str, str] = {"python": platform.python_version()}
    for key, dist_name in _RUNTIME_PACKAGES:
        ver = _installed_version(dist_name)
        if ver is not None:
            deps[key] = ver
    return deps


@dataclass(frozen=True)
class ArtifactStatus:
    status: str                 # VERIFIED | MISSING_ARTIFACT | MISSING_METADATA | CORRUPT_METADATA | HASH_MISMATCH | INCOMPATIBLE_RUNTIME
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


def _check_runtime_compatibility(artifact: Path, metadata: dict[str, Any]) -> str | None:
    """Return an incompatibility reason when serialized artifact and serving runtime diverge."""
    deps = metadata.get("dependencies")
    model_type = str(metadata.get("model_type", ""))
    is_sklearn_artifact = artifact.suffix.lower() == ".joblib" or any(
        tok in model_type for tok in ("scikit-learn", "Classifier", "Forest", "Regressor", "XGB")
    )

    if is_sklearn_artifact:
        if not isinstance(deps, dict) or not deps.get("scikit_learn"):
            return (
                f"Manifest for {artifact.name} lacks dependencies.scikit_learn provenance; "
                "rebuild artifact against aligned runtime."
            )
        cur_sklearn = _installed_version("scikit-learn")
        art_mm = _major_minor(deps.get("scikit_learn"))
        cur_mm = _major_minor(cur_sklearn)
        if art_mm is None or cur_mm is None or art_mm != cur_mm:
            return (
                f"Incompatible scikit-learn runtime for {artifact.name}: "
                f"artifact={deps.get('scikit_learn')}, runtime={cur_sklearn}"
            )
        cur_numpy = _installed_version("numpy")
        art_np = _major_minor(deps.get("numpy"))
        cur_np_mm = _major_minor(cur_numpy)
        if art_np is not None and cur_np_mm is not None and art_np[0] != cur_np_mm[0]:
            return (
                f"Incompatible numpy major runtime for {artifact.name}: "
                f"artifact={deps.get('numpy')}, runtime={cur_numpy}"
            )
        if "XGB" in model_type and deps.get("xgboost"):
            cur_xgb = _installed_version("xgboost")
            if _major_minor(deps.get("xgboost")) != _major_minor(cur_xgb):
                return (
                    f"Incompatible xgboost runtime for {artifact.name}: "
                    f"artifact={deps.get('xgboost')}, runtime={cur_xgb}"
                )

    if ("PyTorch" in model_type or artifact.suffix.lower() == ".pt") and isinstance(deps, dict) and deps.get("torch"):
        cur_torch = _installed_version("torch")
        if cur_torch and _major_minor(deps.get("torch")) != _major_minor(cur_torch):
            return (
                f"Incompatible torch runtime for {artifact.name}: "
                f"artifact={deps.get('torch')}, runtime={cur_torch}"
            )

    return None


def verify_artifact(
    artifact_path: str | Path,
    meta_path: str | Path,
    *,
    enforce_runtime_compat: bool = True,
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

    if enforce_runtime_compat:
        compat_error = _check_runtime_compatibility(artifact, metadata)
        if compat_error is not None:
            return ArtifactStatus(
                status="INCOMPATIBLE_RUNTIME",
                artifact_path=str(artifact),
                sha256=actual,
                metadata=metadata,
                degraded=True,
                reason=compat_error,
            )

    return ArtifactStatus(
        status="VERIFIED",
        artifact_path=str(artifact),
        sha256=actual,
        metadata=metadata,
        degraded=False,
        reason="Artifact hash and runtime compatibility match its provenance manifest.",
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
        "dependencies": runtime_dependency_versions(),
        "training": training,
    }
    if extra:
        payload.update(extra)
    return payload


def artifact_paths(model_dir: str | Path | None, artifact_name: str, meta_name: str) -> tuple[Path, Path]:
    directory = Path(model_dir).resolve() if model_dir else MODEL_DIR
    directory.mkdir(parents=True, exist_ok=True)
    return directory / artifact_name, directory / meta_name
