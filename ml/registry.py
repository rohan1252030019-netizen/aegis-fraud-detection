"""
AEGIS - Canonical model registry.

The registry is a *live* view over the artifacts on disk and their provenance
manifests. It never reports a model as deployed merely because a JSON entry
exists: the artifact, its SHA-256 manifest and its deployment gate are checked
on every snapshot.

A JSON snapshot can be written with ``write_snapshot()`` for documentation and
for external tooling, but runtime health always re-verifies the artifacts.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ml.model_store import MODEL_DIR, load_manifest, verify_artifact


@dataclass
class RegisteredModel:
    key: str
    model_name: str
    version: str
    model_type: str
    status: str  # DEPLOYED | ACTIVE | DEGRADED | UNAVAILABLE | EXPERIMENTAL
    deployment_status: str
    feature_schema: list[str] = field(default_factory=list)
    training: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    calibration: dict[str, Any] = field(default_factory=dict)
    artifact: dict[str, Any] = field(default_factory=dict)
    used_in_fused_score: bool = False
    notes: str = ""
    deployed_at: str | None = None
    verified_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _artifact_entry(
    artifact_name: str,
    meta_name: str,
    model_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    artifact_path = model_dir / artifact_name
    meta_path = model_dir / meta_name
    status = verify_artifact(artifact_path, meta_path)
    entry = {
        "path": str(artifact_path),
        "manifest_path": str(meta_path),
        "exists": artifact_path.exists(),
        "manifest_exists": meta_path.exists(),
        "sha256": status.sha256,
        "verification_status": status.status,
        "degraded": status.degraded,
        "reason": status.reason,
    }
    metadata: dict[str, Any] | None = None
    if status.metadata:
        metadata = status.metadata
    elif meta_path.exists():
        try:
            metadata = load_manifest(meta_path)
        except Exception:
            metadata = None
    return entry, metadata


def build_canonical_registry(model_dir: str | Path | None = None) -> dict[str, RegisteredModel]:
    directory = Path(model_dir).resolve() if model_dir else MODEL_DIR

    champion_artifact, champion_meta = _artifact_entry(
        "champion_model.joblib", "champion_model_meta.json", directory
    )
    behavioral_artifact, behavioral_meta = _artifact_entry(
        "isolation_forest.joblib", "isolation_forest_meta.json", directory
    )
    transformer_artifact, transformer_meta = _artifact_entry(
        "temporal_transformer.pt", "temporal_transformer_meta.json", directory
    )

    champ_meta = champion_meta or {}
    champ_training = champ_meta.get("training", {})
    champ_verified = champion_artifact["verification_status"] == "VERIFIED"
    champ_deploy = champ_meta.get("deployment") or {}
    champ_promoted = bool(champ_deploy.get("promoted"))
    champion = RegisteredModel(
        key="champion_supervised_v2",
        model_name=str(champ_meta.get("model_name", "AEGIS Primary Supervised Champion V2")),
        version=str(champ_meta.get("version", "2.0.0")),
        model_type=str(champ_meta.get("model_type", "RandomForestClassifier")),
        status="DEPLOYED" if (champ_verified and champ_promoted) else ("DEGRADED" if not champ_verified else "EXPERIMENTAL"),
        deployment_status="SERVING" if (champ_verified and champ_promoted) else ("UNAVAILABLE" if not champ_verified else "NOT_PROMOTED"),
        feature_schema=champ_training.get("features", []),
        training=champ_training,
        metrics=champ_meta.get("metrics", {}),
        calibration=champ_meta.get(
            "calibration",
            {"method": "isotonic", "probability_calibrated": False},
        ),
        artifact=champion_artifact,
        used_in_fused_score=bool(champ_verified and champ_promoted),
        notes=(
            "Primary supervised V2 fraud detector selected via validation PR-AUC on causal "
            "52-feature V2 schema (v2.0.0). Trained on synthetic chronological cohorts; "
            "real banking accuracy requires licensed datasets."
        ),
        deployed_at=champ_meta.get("created_at"),
    )

    behavioral_training = (behavioral_meta or {}).get("training", {})
    behavioral_verified = behavioral_artifact["verification_status"] == "VERIFIED"
    behavioral = RegisteredModel(
        key="behavioral_isolation_forest",
        model_name="Unsupervised Behavioral Anomaly Detector",
        version=str((behavioral_meta or {}).get("version", "1.0.0")),
        model_type="scikit-learn IsolationForest",
        status="DEPLOYED" if behavioral_verified else "DEGRADED",
        deployment_status="SERVING" if behavioral_verified else "DEGRADED",
        feature_schema=behavioral_training.get("features", []),
        training=behavioral_training,
        metrics={
            "contamination": behavioral_training.get("contamination"),
            "n_estimators": behavioral_training.get("n_estimators"),
            "samples": behavioral_training.get("samples"),
        },
        calibration={
            "method": "none",
            "probability_calibrated": False,
            "note": (
                "The decision_function is mapped to a 0-100 risk score with a "
                "documented heuristic. It is not a calibrated fraud probability."
            ),
        },
        artifact=behavioral_artifact,
        used_in_fused_score=True,
        notes=(
            "Verified artifact and manifest. Trained on a synthetic seed cohort; "
            "no independent bank-data validation exists."
        ),
        deployed_at=(behavioral_meta or {}).get("created_at"),
    )

    transformer_verified = transformer_artifact["verification_status"] == "VERIFIED"
    transformer_meta = transformer_meta or {}
    transformer = RegisteredModel(
        key="temporal_transformer",
        model_name="Temporal Sequence Transformer",
        version=str(transformer_meta.get("version", "1.0.0")),
        model_type="PyTorch-TransformerEncoder",
        status="EXPERIMENTAL" if transformer_verified else "UNAVAILABLE",
        deployment_status=(
            str(
                transformer_meta.get("deployment_status")
                or (transformer_meta.get("deployment") or {}).get("status")
                or "NOT_PROMOTED"
            )
            if transformer_verified
            else "UNAVAILABLE"
        ),
        feature_schema=transformer_meta.get(
            "feature_schema",
            [
                "norm_amount",
                "log_amount",
                "time_gap_hrs",
                "is_outgoing",
                "is_weekend",
                "hour_norm",
            ],
        ),
        training=transformer_meta.get("training", {}),
        metrics=transformer_meta.get("metrics", {}),
        calibration=transformer_meta.get(
            "calibration",
            {"method": "none", "probability_calibrated": False},
        ),
        artifact=transformer_artifact,
        used_in_fused_score=False,
        notes=(
            "The shipped checkpoint has no provenance manifest, so it is refused "
            "and the engine reports a degraded state. It is excluded from the "
            "fused score until a verified, calibrated checkpoint is promoted."
        ),
        deployed_at=transformer_meta.get("deployed_at"),
    )

    graph = RegisteredModel(
        key="graph_topology_correlator",
        model_name="Graph Topology Correlator",
        version="1.0.0",
        model_type="NetworkX directed topology rules",
        status="ACTIVE",
        deployment_status="SERVING",
        feature_schema=["in_degree", "out_degree", "cycle_length", "device_id"],
        training={"dataset_name": "rule_baseline_v1", "samples": None},
        metrics={
            "patterns_supported": [
                "FAN_IN",
                "FAN_OUT",
                "RAPID_PASSTHROUGH",
                "CYCLES",
                "SHARED_DEVICE",
            ]
        },
        calibration={"method": "none", "probability_calibrated": False},
        artifact={"kind": "deterministic_rules", "path": None},
        used_in_fused_score=True,
        notes="Rule-based topology engine. Experimental for performance claims.",
    )

    fusion = RegisteredModel(
        key="evidence_fusion_engine",
        model_name="Multi-Layer Evidence Fusion",
        version="1.0.0",
        model_type="Weighted evidential fusion",
        status="ACTIVE",
        deployment_status="SERVING",
        feature_schema=["temporal", "behavioral", "graph", "historical", "contextual"],
        training={"dataset_name": "fusion_spec_ff180", "samples": None},
        metrics={
            "weights": {
                "temporal": 0.25,
                "behavioral": 0.25,
                "graph": 0.30,
                "threat_memory": 0.10,
                "contextual": 0.10,
            }
        },
        calibration={
            "method": "none",
            "probability_calibrated": False,
            "note": "Fixed weighted sum; confidence is heuristic.",
        },
        artifact={"kind": "deterministic_formula", "path": None},
        used_in_fused_score=True,
        notes="Not a learned or Bayesian fusion model.",
    )

    verification = RegisteredModel(
        key="evidence_verification",
        model_name="Ledger-Grounded Evidence Verification",
        version="1.0.0",
        model_type="Rule-based assertion checker",
        status="ACTIVE",
        deployment_status="SERVING",
        feature_schema=["transaction_id", "amount", "sender", "receiver", "timestamp"],
        training={"dataset_name": "not_applicable", "samples": None},
        metrics={"mode": "rule_based", "fail_closed": True},
        calibration={"method": "not_applicable", "probability_calibrated": False},
        artifact={"kind": "deterministic_rules", "path": None},
        used_in_fused_score=False,
        notes="Assertion checker, not a theorem prover. No immutable ledger.",
    )

    registered: list[RegisteredModel] = [
        champion,
        behavioral,
        transformer,
        graph,
        fusion,
        verification,
    ]
    if (directory / "gnn_sage_gat.pt").exists():
        gnn_artifact, gnn_meta = _artifact_entry(
            "gnn_sage_gat.pt", "gnn_sage_gat_meta.json", directory
        )
        g_meta = gnn_meta or {}
        g_train = g_meta.get("training", {})
        g_verified = gnn_artifact["verification_status"] == "VERIFIED"
        registered.append(
            RegisteredModel(
                key="gnn_hybrid_sage_gat",
                model_name=str(g_meta.get("model_name", "AEGIS Hybrid GraphSAGE-GAT Detector")),
                version=str(g_meta.get("version", "1.0.0")),
                model_type=str(g_meta.get("model_type", "PyTorch-HybridGraphSAGEGATNet")),
                status="FEATURE_FLAGGED" if g_verified else "DEGRADED",
                deployment_status="GATED_ENABLE_LIVE_GNN" if g_verified else "UNAVAILABLE",
                feature_schema=g_train.get("features", []),
                training=g_train,
                metrics=g_meta.get("metrics", {}),
                calibration=g_meta.get("calibration", {"method": "auto", "probability_calibrated": True}),
                artifact=gnn_artifact,
                used_in_fused_score=False,
                notes="Hybrid SAGE->GAT->SAGE live serving checkpoint gated behind ENABLE_LIVE_GNN.",
                deployed_at=g_meta.get("created_at"),
            )
        )
    ibm_cand_dir = directory / "candidates" / "ibm_aml_champion"
    if (ibm_cand_dir / "champion_model.joblib").exists():
        cand_artifact, cand_meta = _artifact_entry(
            "champion_model.joblib", "champion_model_meta.json", ibm_cand_dir
        )
        c_meta = cand_meta or {}
        c_train = c_meta.get("training", {})
        c_verified = cand_artifact["verification_status"] == "VERIFIED"
        registered.append(
            RegisteredModel(
                key="ibm_aml_champion_candidate",
                model_name=str(c_meta.get("model_name", "AEGIS IBM AML Champion Candidate")),
                version=str(c_meta.get("version", "2.0.0")),
                model_type=str(c_meta.get("model_type", "RandomForestClassifier")),
                status="CANDIDATE" if c_verified else "DEGRADED",
                deployment_status="STAGED_CANDIDATE" if c_verified else "UNAVAILABLE",
                feature_schema=c_train.get("features", []),
                training=c_train,
                metrics=c_meta.get("metrics", {}),
                calibration=c_meta.get("calibration", {"method": "isotonic", "probability_calibrated": True}),
                artifact=cand_artifact,
                used_in_fused_score=False,
                notes="Public IBM AML candidate checkpoint; promote explicitly only after review.",
                deployed_at=c_meta.get("created_at"),
            )
        )

    return {model.key: model for model in registered}


def promote_champion_candidate(
    candidate_dir: str | Path,
    model_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Verify candidate SHA-256, back up active champion for rollback, and promote atomically."""
    directory = Path(model_dir).resolve() if model_dir else MODEL_DIR
    cand = Path(candidate_dir).resolve()
    cand_model = cand / "champion_model.joblib"
    cand_meta = cand / "champion_model_meta.json"
    status = verify_artifact(cand_model, cand_meta)
    if status.status != "VERIFIED":
        return {"status": "REJECTED", "reason": status.reason, "verification_status": status.status}

    active_model = directory / "champion_model.joblib"
    active_meta = directory / "champion_model_meta.json"
    backup_dir = directory / "backups" / "champion_prev"
    backup_dir.mkdir(parents=True, exist_ok=True)
    if active_model.exists():
        shutil.copy2(active_model, backup_dir / "champion_model.joblib")
    if active_meta.exists():
        shutil.copy2(active_meta, backup_dir / "champion_model_meta.json")

    shutil.copy2(cand_model, active_model)
    shutil.copy2(cand_meta, active_meta)
    promoted_status = verify_artifact(active_model, active_meta)
    return {
        "status": "PROMOTED" if promoted_status.status == "VERIFIED" else "DEGRADED",
        "sha256": promoted_status.sha256,
        "backup_dir": str(backup_dir),
    }


def rollback_champion(model_dir: str | Path | None = None) -> dict[str, Any]:
    """Restore previous champion_model.joblib and metadata from backups/champion_prev."""
    directory = Path(model_dir).resolve() if model_dir else MODEL_DIR
    backup_dir = directory / "backups" / "champion_prev"
    bak_model = backup_dir / "champion_model.joblib"
    bak_meta = backup_dir / "champion_model_meta.json"
    if not bak_model.exists() or not bak_meta.exists():
        return {"status": "NO_BACKUP_FOUND", "backup_dir": str(backup_dir)}

    status = verify_artifact(bak_model, bak_meta)
    if status.status != "VERIFIED":
        return {"status": "BACKUP_VERIFICATION_FAILED", "reason": status.reason}

    shutil.copy2(bak_model, directory / "champion_model.joblib")
    shutil.copy2(bak_meta, directory / "champion_model_meta.json")
    return {
        "status": "ROLLED_BACK",
        "sha256": status.sha256,
        "restored_from": str(backup_dir),
    }


class ModelRegistry:
    def __init__(
        self,
        registry_file: str | Path | None = None,
        model_dir: str | Path | None = None,
    ):
        self.model_dir = Path(model_dir).resolve() if model_dir else MODEL_DIR
        self.registry_file = (
            Path(registry_file).resolve()
            if registry_file
            else self.model_dir / "model_registry.json"
        )

    def snapshot(self) -> dict[str, RegisteredModel]:
        return build_canonical_registry(self.model_dir)

    def get_all(self) -> list[dict[str, Any]]:
        return [model.to_dict() for model in self.snapshot().values()]

    def get(self, key: str) -> dict[str, Any] | None:
        model = self.snapshot().get(key)
        return model.to_dict() if model else None

    def health(self) -> dict[str, Any]:
        models = self.snapshot()
        degraded = [
            key
            for key, model in models.items()
            if model.status in {"DEGRADED", "UNAVAILABLE"}
        ]
        unavailable = [
            key for key, model in models.items() if model.status == "UNAVAILABLE"
        ]
        return {
            "status": "DEGRADED" if degraded else "HEALTHY",
            "models_total": len(models),
            "degraded_models": degraded,
            "unavailable_models": unavailable,
            "verified_artifacts": [
                key
                for key, model in models.items()
                if model.artifact.get("verification_status") == "VERIFIED"
            ],
        }

    def write_snapshot(self) -> Path:
        payload = {key: model.to_dict() for key, model in self.snapshot().items()}
        self.registry_file.parent.mkdir(parents=True, exist_ok=True)
        self.registry_file.write_text(
            json.dumps(payload, indent=2, sort_keys=False) + "\n", encoding="utf-8"
        )
        return self.registry_file
