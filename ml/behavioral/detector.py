"""
AEGIS - Unsupervised Behavioral Anomaly Detection Engine
Architecture:
- Multi-dimensional behavioral feature extraction per account
- Unsupervised Isolation Forest model (scikit-learn)
- Verified artifact loading with SHA-256 provenance
- Explicit degraded mode when no verified artifact exists
- Structured behavioral evidence emission

The detector never trains on the batch it is scoring. Training is an explicit
operation (scripts/train_models.py or a caller that owns a labelled corpus).
"""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from ml.fusion.evidence import EvidenceItem, EvidenceSourceType, EvidenceSeverity
from ml.model_store import (
    MODEL_DIR,
    artifact_paths,
    atomic_write_json,
    build_manifest,
    verify_artifact,
)


BEHAVIORAL_FEATURES = [
    "tx_count",
    "avg_amount",
    "amount_std",
    "send_recv_ratio",
    "unique_counterparties",
    "tx_velocity_per_day",
    "max_amount_ratio",
    "weekend_tx_ratio",
]


@dataclass
class BehavioralEvidence:
    account_id: str
    behavioral_score: float = 0.0
    is_anomalous: bool = False
    raw_anomaly_score: float = 0.0
    extracted_features: dict[str, float] = field(default_factory=dict)
    evidence_items: list[EvidenceItem] = field(default_factory=list)
    confidence: float = 0.90
    model_version: str = "1.0.0"
    model_status: str = "UNTRAINED"
    degraded: bool = True
    degraded_reason: str = ""
    provenance: dict[str, Any] = field(default_factory=dict)


class BehavioralAnomalyDetector:
    def __init__(self, model_dir: str | None = None):
        self.model_dir = str(Path(model_dir).resolve()) if model_dir else str(MODEL_DIR)
        self.model_path, self.meta_path = artifact_paths(
            self.model_dir, "isolation_forest.joblib", "isolation_forest_meta.json"
        )
        self.version = "1.0.0"
        self.model = IsolationForest(
            n_estimators=100,
            contamination=0.15,
            random_state=42,
            n_jobs=-1,
        )
        self.is_trained = False
        self.model_status = "UNTRAINED"
        self.degraded = True
        self.degraded_reason = "No verified Isolation Forest artifact loaded."
        self.provenance: dict[str, Any] = {}
        self._load_verified()

    def _load_verified(self) -> None:
        status = verify_artifact(self.model_path, self.meta_path)
        self.provenance = status.to_dict()
        if status.status != "VERIFIED":
            self.is_trained = False
            self.model_status = status.status
            self.degraded = True
            self.degraded_reason = status.reason
            return
        try:
            loaded = joblib.load(self.model_path)
            if not hasattr(loaded, "decision_function"):
                raise TypeError("artifact is not an IsolationForest-like model")
            self.model = loaded
            self.is_trained = True
            self.model_status = "VERIFIED"
            self.degraded = False
            self.degraded_reason = ""
        except Exception as exc:
            self.is_trained = False
            self.model_status = "CORRUPT_ARTIFACT"
            self.degraded = True
            self.degraded_reason = f"Artifact failed to load ({type(exc).__name__})."

    def extract_features(self, account_id: str, df: pd.DataFrame) -> dict[str, float]:
        if df.empty:
            return {f: 0.0 for f in BEHAVIORAL_FEATURES}

        sends = df[df["sender_account_id"] == account_id]
        recvs = df[df["receiver_account_id"] == account_id]
        acc_txs = pd.concat([sends, recvs]).drop_duplicates(subset=["transaction_id"])

        if acc_txs.empty:
            return {f: 0.0 for f in BEHAVIORAL_FEATURES}

        amounts = acc_txs["amount"].astype(float)
        total_tx = len(acc_txs)
        total_sent = float(sends["amount"].sum()) if not sends.empty else 0.0
        total_recv = float(recvs["amount"].sum()) if not recvs.empty else 0.0

        counterparties = set(sends["receiver_account_id"]).union(set(recvs["sender_account_id"]))
        counterparties.discard(account_id)

        # Timestamps for velocity
        ts = pd.to_datetime(acc_txs["timestamp"])
        days = max(1.0, (ts.max() - ts.min()).total_seconds() / 86400.0)
        velocity = total_tx / days

        weekend_count = (ts.dt.weekday >= 5).sum()
        max_amt = float(amounts.max()) if not amounts.empty else 0.0
        mean_amt = float(amounts.mean()) if not amounts.empty else 0.0

        return {
            "tx_count": float(total_tx),
            "avg_amount": round(mean_amt, 2),
            "amount_std": round(float(amounts.std()) if total_tx > 1 else 0.0, 2),
            "send_recv_ratio": round(total_sent / (total_recv + 1.0), 3),
            "unique_counterparties": float(len(counterparties)),
            "tx_velocity_per_day": round(velocity, 2),
            "max_amount_ratio": round(max_amt / (mean_amt + 1.0), 2),
            "weekend_tx_ratio": round(weekend_count / max(1, total_tx), 3),
        }

    def train(self, df: pd.DataFrame, dataset_name: str = "caller_provided") -> dict[str, Any]:
        """Explicit training entry point. Never called during scoring."""
        accounts = list(set(df["sender_account_id"]).union(set(df["receiver_account_id"])))
        if len(accounts) < 10:
            return {"status": "SKIPPED", "reason": "Need at least 10 accounts to train Isolation Forest"}

        feat_list = []
        for acc in accounts:
            feat_dict = self.extract_features(acc, df)
            feat_list.append([feat_dict[f] for f in BEHAVIORAL_FEATURES])

        X = np.array(feat_list)
        self.model.fit(X)
        self.is_trained = True

        fd, tmp_path = tempfile.mkstemp(dir=self.model_dir, suffix=".joblib.tmp")
        os.close(fd)
        try:
            joblib.dump(self.model, tmp_path)
            os.replace(tmp_path, self.model_path)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

        manifest = build_manifest(
            self.model_path,
            model_name="Unsupervised Behavioral Anomaly Detector",
            version=self.version,
            model_type="scikit-learn IsolationForest",
            training={
                "dataset_name": dataset_name,
                "samples": len(accounts),
                "features": BEHAVIORAL_FEATURES,
                "feature_matrix_sha256": __import__("hashlib").sha256(X.tobytes()).hexdigest(),
                "contamination": 0.15,
                "n_estimators": 100,
            },
        )
        atomic_write_json(self.meta_path, manifest)
        self.model_status = "VERIFIED"
        self.degraded = False
        self.degraded_reason = ""
        self.provenance = verify_artifact(self.model_path, self.meta_path).to_dict()

        return {
            "status": "TRAINED",
            "model": "IsolationForest",
            "samples": len(accounts),
            "features": BEHAVIORAL_FEATURES,
            "version": self.version,
            "artifact": str(self.model_path),
            "metadata": str(self.meta_path),
        }

    def fit_in_memory(
        self,
        df: pd.DataFrame,
        dataset_name: str = "eval_train_window",
    ) -> dict[str, Any]:
        """Fit an evaluation-only Isolation Forest without writing artifacts.

        This exists so an out-of-time evaluation can refit the unsupervised
        model on the training window without mutating the deployed B4 artifact.
        The fitted object is intentionally not persisted and must never be used
        by the serving path.
        """
        accounts = sorted(
            set(df["sender_account_id"].astype(str)).union(
                set(df["receiver_account_id"].astype(str))
            )
        )
        if len(accounts) < 10:
            return {
                "status": "SKIPPED",
                "reason": "Need at least 10 accounts to fit Isolation Forest",
            }
        features = [self.extract_features(acc, df) for acc in accounts]
        matrix = np.asarray(
            [[row[name] for name in BEHAVIORAL_FEATURES] for row in features],
            dtype=float,
        )
        model = IsolationForest(
            n_estimators=100,
            contamination=0.15,
            random_state=42,
            n_jobs=-1,
        )
        model.fit(matrix)
        self.model = model
        self.is_trained = True
        self.model_status = "EVAL_TRAINED_IN_MEMORY"
        self.degraded = False
        self.degraded_reason = ""
        self.provenance = {
            "status": "EVAL_TRAINED_IN_MEMORY",
            "artifact_path": None,
            "sha256": None,
            "degraded": False,
            "reason": "Evaluation-only in-memory fit; not persisted and not served.",
            "metadata": {
                "dataset_name": dataset_name,
                "samples": len(accounts),
                "features": BEHAVIORAL_FEATURES,
                "contamination": 0.15,
                "n_estimators": 100,
            },
        }
        return {
            "status": "FIT_IN_MEMORY",
            "samples": len(accounts),
            "features": BEHAVIORAL_FEATURES,
        }

    def assess_account(self, account_id: str, df: pd.DataFrame) -> BehavioralEvidence:
        feat_dict = self.extract_features(account_id, df)
        vector = np.array([[feat_dict[f] for f in BEHAVIORAL_FEATURES]])

        raw_score = 0.0
        if self.is_trained:
            # decision_function: lower score = more abnormal
            dec = float(self.model.decision_function(vector)[0])
            # Map decision function (-0.5 to +0.5 typically) to 0 - 100 risk
            norm_anomaly = (0.3 - dec) / 0.6  # > 0 means anomalous
            score_100 = round(max(0.0, min(100.0, norm_anomaly * 100.0)), 1)
            raw_score = dec
        else:
            # Explicit degraded heuristic. It is not a trained model score.
            score_100 = 65.0 if feat_dict["tx_count"] > 15 else 20.0

        is_anom = score_100 >= 60.0
        evidence_items = []
        if is_anom:
            evidence_items.append(EvidenceItem(
                source_type=EvidenceSourceType.BEHAVIORAL_ISOLATION_FOREST,
                source_record=account_id,
                entity_id=account_id,
                feature="isolation_forest_anomaly",
                observed_value=score_100,
                expected_value="< 50.0",
                severity=EvidenceSeverity.HIGH if score_100 >= 75.0 else EvidenceSeverity.MEDIUM,
                score_contribution=score_100,
                rule_or_model=(
                    f"IsolationForest_{self.version}"
                    if self.is_trained
                    else "HeuristicColdStart_degraded"
                ),
                description=(
                    f"Unsupervised Isolation Forest detected severe behavioral outlier profile "
                    f"with {feat_dict['unique_counterparties']} counterparties and {feat_dict['tx_velocity_per_day']} tx/day."
                    if self.is_trained
                    else f"Degraded heuristic flagged high transaction count "
                         f"({feat_dict['tx_count']} transactions); no verified model was used."
                ),
            ))

        return BehavioralEvidence(
            account_id=account_id,
            behavioral_score=score_100,
            is_anomalous=is_anom,
            raw_anomaly_score=raw_score,
            extracted_features=feat_dict,
            evidence_items=evidence_items,
            confidence=0.91 if self.is_trained else 0.40,
            model_version=self.version,
            model_status=self.model_status,
            degraded=not self.is_trained,
            degraded_reason=self.degraded_reason,
            provenance=self.provenance,
        )
