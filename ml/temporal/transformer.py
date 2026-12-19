"""
AEGIS - Transformer-Based Temporal Sequence Model (PyTorch)

Architecture:
- Feature Embedding & Projection
- Sinusoidal Temporal / Positional Encoding
- Multi-Head Transformer Encoder
- Sequence Aggregation & Anomaly Classification Head
- Lightweight, CPU/GPU local execution

Status: EXPERIMENTAL.

Honesty rules:
- A missing, corrupt or hash-mismatched checkpoint never falls back to random
  weights; the engine reports a degraded state instead.
- Training requires explicit, grounded account-level labels. Heuristic labels
  are refused.
- Training produces account-level train/validation/test splits, early stopping,
  temperature calibration and measured metrics.
- A checkpoint is only marked ``PROMOTED`` when documented acceptance criteria
  are met on the held-out test split.
- Even when promoted, the transformer is not blended into the fused risk score
  unless fusion is explicitly enabled by an operator.
"""
from __future__ import annotations

import copy
import hashlib
import math
import os
import random
import tempfile
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
import pandas as pd
import torch
import torch.nn as nn

from ml.model_store import artifact_paths, atomic_write_json, build_manifest, verify_artifact


FEATURE_SCHEMA = [
    "norm_amount",
    "log_amount",
    "time_gap_hrs",
    "is_outgoing",
    "is_weekend",
    "hour_norm",
]

DEFAULT_ARCHITECTURE = {
    "input_dim": 6,
    "d_model": 64,
    "nhead": 4,
    "num_layers": 2,
    "dim_feedforward": 128,
    "dropout": 0.1,
    "max_seq_len": 50,
}

# Documented promotion gate. A checkpoint that fails any criterion stays
# NOT_PROMOTED and is excluded from scoring.
ACCEPTANCE_CRITERIA = {
    "min_test_samples": 30,
    "min_roc_auc": 0.70,
    "min_pr_auc": 0.50,
    "max_brier": 0.25,
    "max_calibration_error": 0.10,
}


class TemporalPositionalEncoding(nn.Module):
    def __init__(self, d_model: int, max_len: int = 500):
        super().__init__()
        pe = torch.zeros(max_len, d_model)
        position = torch.arange(0, max_len, dtype=torch.float).unsqueeze(1)
        div_term = torch.exp(torch.arange(0, d_model, 2).float() * (-math.log(10000.0) / d_model))

        pe[:, 0::2] = torch.sin(position * div_term)
        pe[:, 1::2] = torch.cos(position * div_term)
        pe = pe.unsqueeze(0)
        self.register_buffer("pe", pe)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: [batch_size, seq_len, d_model]
        return x + self.pe[:, :x.size(1)]


class TransformerSequenceModel(nn.Module):
    def __init__(
        self,
        input_dim: int = 6,
        d_model: int = 64,
        nhead: int = 4,
        num_layers: int = 2,
        dim_feedforward: int = 128,
        dropout: float = 0.1,
    ):
        super().__init__()
        self.input_proj = nn.Linear(input_dim, d_model)
        self.pos_encoder = TemporalPositionalEncoding(d_model)
        encoder_layer = nn.TransformerEncoderLayer(
            d_model=d_model,
            nhead=nhead,
            dim_feedforward=dim_feedforward,
            dropout=dropout,
            batch_first=True,
        )
        self.transformer_encoder = nn.TransformerEncoder(
            encoder_layer, num_layers=num_layers, enable_nested_tensor=False
        )
        # The final layer emits logits; probability is applied in forward().
        # Sigmoid has no parameters, so older checkpoints remain loadable.
        self.classifier = nn.Sequential(
            nn.Linear(d_model, 32),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(32, 1),
        )

    def forward(
        self,
        x: torch.Tensor,
        mask: Optional[torch.Tensor] = None,
        return_logits: bool = False,
    ) -> torch.Tensor:
        # x: [batch_size, seq_len, input_dim]
        h = self.input_proj(x)
        h = self.pos_encoder(h)
        encoded = self.transformer_encoder(h, src_key_padding_mask=mask)
        # Sequence pooling: mean representation over non-padded elements
        if mask is not None:
            mask_expanded = (~mask).unsqueeze(-1).float()
            pooled = (encoded * mask_expanded).sum(dim=1) / mask_expanded.sum(dim=1).clamp(min=1.0)
        else:
            pooled = encoded.mean(dim=1)
        logits = self.classifier(pooled).squeeze(-1)
        return logits if return_logits else torch.sigmoid(logits)


def _binary_metrics(
    y_true: np.ndarray,
    probabilities: np.ndarray,
    threshold: float,
) -> dict[str, Any]:
    """Compute classification and calibration metrics, tolerating tiny splits."""
    metrics: dict[str, Any] = {
        "samples": int(len(y_true)),
        "positives": int(y_true.sum()) if len(y_true) else 0,
        "negatives": int(len(y_true) - y_true.sum()) if len(y_true) else 0,
        "threshold": round(float(threshold), 6),
        "roc_auc": None,
        "pr_auc": None,
        "brier": None,
        "precision": None,
        "recall": None,
        "f1": None,
        "calibration_error": None,
        "true_positives": None,
        "false_positives": None,
        "true_negatives": None,
        "false_negatives": None,
    }
    if len(y_true) == 0:
        return metrics

    predictions = (probabilities >= threshold).astype(int)
    tp = int(((predictions == 1) & (y_true == 1)).sum())
    fp = int(((predictions == 1) & (y_true == 0)).sum())
    tn = int(((predictions == 0) & (y_true == 0)).sum())
    fn = int(((predictions == 0) & (y_true == 1)).sum())
    metrics.update(
        {
            "true_positives": tp,
            "false_positives": fp,
            "true_negatives": tn,
            "false_negatives": fn,
        }
    )
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (
        2 * precision * recall / (precision + recall)
        if (precision + recall)
        else 0.0
    )
    metrics.update(
        {
            "precision": round(precision, 6),
            "recall": round(recall, 6),
            "f1": round(f1, 6),
        }
    )

    try:
        from sklearn.metrics import (
            average_precision_score,
            brier_score_loss,
            roc_auc_score,
        )

        if len(np.unique(y_true)) == 2:
            metrics["roc_auc"] = round(float(roc_auc_score(y_true, probabilities)), 6)
            metrics["pr_auc"] = round(
                float(average_precision_score(y_true, probabilities)), 6
            )
        metrics["brier"] = round(float(brier_score_loss(y_true, probabilities)), 6)
    except Exception:  # pragma: no cover - sklearn is a declared dependency
        pass

    # Expected calibration error over 10 equal-width bins.
    try:
        bins = np.linspace(0.0, 1.0, 11)
        ece = 0.0
        for lower, upper in zip(bins[:-1], bins[1:]):
            in_bin = (probabilities >= lower) & (
                probabilities < upper if upper < 1.0 else probabilities <= upper
            )
            if not in_bin.any():
                continue
            confidence = float(probabilities[in_bin].mean())
            accuracy = float(y_true[in_bin].mean())
            ece += (in_bin.sum() / len(y_true)) * abs(confidence - accuracy)
        metrics["calibration_error"] = round(float(ece), 6)
    except Exception:  # pragma: no cover - defensive
        pass

    return metrics


def _fit_temperature(
    logits: np.ndarray,
    labels: np.ndarray,
) -> float:
    """Grid-search a single temperature that minimises validation BCE."""
    if len(logits) == 0:
        return 1.0
    best_temperature = 1.0
    best_loss = float("inf")
    labels_t = torch.tensor(labels, dtype=torch.float32)
    for temperature in np.arange(0.5, 3.01, 0.05):
        scaled = torch.tensor(logits / temperature, dtype=torch.float32)
        loss = float(nn.functional.binary_cross_entropy_with_logits(scaled, labels_t))
        if loss < best_loss:
            best_loss = loss
            best_temperature = float(temperature)
    return round(best_temperature, 4)


def _select_threshold(
    probabilities: np.ndarray,
    labels: np.ndarray,
) -> float:
    """Choose the F1-maximising threshold on validation data."""
    if len(probabilities) == 0 or len(np.unique(labels)) < 2:
        return 0.5
    best_threshold = 0.5
    best_f1 = -1.0
    for threshold in np.arange(0.05, 0.96, 0.01):
        metrics = _binary_metrics(labels, probabilities, float(threshold))
        f1 = metrics.get("f1") or 0.0
        if f1 > best_f1:
            best_f1 = f1
            best_threshold = float(threshold)
    return round(best_threshold, 4)


class TemporalTransformerEngine:
    is_experimental = True

    def __init__(self, model_dir: str | None = None):
        self.model_dir = str(artifact_paths(model_dir, "temporal_transformer.pt", "temporal_transformer_meta.json")[0].parent)
        self.model_path, self.meta_path = artifact_paths(
            self.model_dir, "temporal_transformer.pt", "temporal_transformer_meta.json"
        )
        self.model: Optional[TransformerSequenceModel] = None
        self.version = "1.0.0"
        self.model_status = "UNTRAINED"
        self.is_degraded = True
        self.degraded_reason = "No verified temporal transformer checkpoint loaded."
        self.provenance: dict[str, Any] = {}
        self.architecture: dict[str, Any] = dict(DEFAULT_ARCHITECTURE)
        self.temperature = 1.0
        self.threshold = 0.6
        self.metrics: dict[str, Any] = {}
        self.deployment_status = "NOT_PROMOTED"
        self.deployment_reasons: list[str] = ["No verified checkpoint."]
        self.fusion_eligible = False
        self._load_verified()

    # ------------------------------------------------------------------ load
    def _load_verified(self) -> None:
        status = verify_artifact(self.model_path, self.meta_path)
        self.provenance = status.to_dict()
        if status.status != "VERIFIED":
            self.model_status = status.status
            self.is_degraded = True
            self.degraded_reason = status.reason
            self.model = None
            return

        metadata = status.metadata or {}
        architecture = {**DEFAULT_ARCHITECTURE, **(metadata.get("architecture") or {})}
        self.architecture = architecture
        calibration = metadata.get("calibration") or {}
        self.temperature = float(calibration.get("temperature", 1.0) or 1.0)
        self.threshold = float(calibration.get("threshold", 0.6) or 0.6)
        self.metrics = metadata.get("metrics") or {}
        deployment = metadata.get("deployment") or {}
        self.deployment_status = str(deployment.get("status", "NOT_PROMOTED"))
        self.deployment_reasons = list(deployment.get("reasons") or [])
        self.fusion_eligible = bool(deployment.get("promoted")) and os.environ.get(
            "AEGIS_ENABLE_TRANSFORMER_FUSION", "false"
        ).lower() in {"1", "true", "yes"}

        try:
            model = TransformerSequenceModel(
                input_dim=int(architecture["input_dim"]),
                d_model=int(architecture["d_model"]),
                nhead=int(architecture["nhead"]),
                num_layers=int(architecture["num_layers"]),
                dim_feedforward=int(architecture["dim_feedforward"]),
                dropout=float(architecture["dropout"]),
            )
            state_dict = torch.load(self.model_path, map_location="cpu", weights_only=True)
            model.load_state_dict(state_dict)
            model.eval()
            self.model = model
            self.model_status = "VERIFIED"
            self.is_degraded = False
            self.degraded_reason = (
                ""
                if self.deployment_status == "PROMOTED"
                else "Checkpoint is verified but has not passed the promotion gate."
            )
        except Exception as exc:
            self.model_status = "CORRUPT_ARTIFACT"
            self.is_degraded = True
            self.degraded_reason = f"Checkpoint failed to load ({type(exc).__name__})."
            self.model = None

    # --------------------------------------------------------------- features
    def extract_sequence_features(
        self,
        account_id: str,
        df: pd.DataFrame,
        max_seq_len: int | None = None,
    ) -> tuple[np.ndarray, np.ndarray, int]:
        """Return (features, padding_mask, sequence_length).

        Padding is appended at the end and marked in the mask so attention does
        not read fabricated zeros as real history.
        """
        limit = int(max_seq_len or self.architecture.get("max_seq_len", 50))
        features, length = self._account_sequence(account_id, df, limit)
        mask = np.zeros((1, limit), dtype=bool)
        mask[0, length:] = True
        return features, mask, length

    def _account_sequence(
        self,
        account_id: str,
        df: pd.DataFrame,
        max_seq_len: int,
    ) -> tuple[np.ndarray, int]:
        empty = np.zeros((1, max_seq_len, len(FEATURE_SCHEMA)), dtype=np.float32)
        if df.empty:
            return empty, 0

        acc_txs = df[
            (df["sender_account_id"] == account_id)
            | (df["receiver_account_id"] == account_id)
        ].copy()
        if acc_txs.empty:
            return empty, 0

        acc_txs["ts"] = pd.to_datetime(acc_txs["timestamp"], errors="coerce", utc=True)
        acc_txs = acc_txs.dropna(subset=["ts"]).sort_values(by="ts")
        if acc_txs.empty:
            return empty, 0

        acc_txs["time_gap_hrs"] = (
            acc_txs["ts"].diff().dt.total_seconds().fillna(0) / 3600.0
        )

        rows = []
        for _, row in acc_txs.tail(max_seq_len).iterrows():
            amount = float(row.get("amount", 0.0) or 0.0)
            timestamp = row["ts"]
            rows.append(
                [
                    min(1.0, amount / 10000.0),
                    min(1.0, np.log1p(max(0.0, amount)) / 10.0),
                    min(1.0, float(row.get("time_gap_hrs", 0.0)) / 24.0),
                    1.0 if str(row.get("sender_account_id")) == account_id else 0.0,
                    1.0 if timestamp.weekday() >= 5 else 0.0,
                    float(timestamp.hour) / 24.0,
                ]
            )

        length = len(rows)
        padded = rows + [[0.0] * len(FEATURE_SCHEMA) for _ in range(max_seq_len - length)]
        return np.array([padded], dtype=np.float32), length

    # -------------------------------------------------------------- inference
    def predict_account(self, account_id: str, df: pd.DataFrame) -> dict[str, Any]:
        """Run temporal sequence inference only when a verified checkpoint exists."""
        if self.model is None or self.is_degraded:
            return {
                "account_id": account_id,
                "temporal_transformer_score": 0.0,
                "model_version": self.version,
                "model_type": "TransformerSequenceModel",
                "sequence_length_evaluated": 0,
                "is_anomalous": False,
                "experimental": self.is_experimental,
                "degraded": True,
                "model_status": self.model_status,
                "degraded_reason": self.degraded_reason,
                "deployment_status": self.deployment_status,
                "calibration": {
                    "method": "temperature_scaling",
                    "temperature": self.temperature,
                    "threshold": self.threshold,
                },
                "used_in_fused_score": False,
            }

        features, mask, length = self.extract_sequence_features(account_id, df)
        tensor_x = torch.from_numpy(features)
        tensor_mask = torch.from_numpy(mask)
        with torch.no_grad():
            logits = self.model(tensor_x, mask=tensor_mask, return_logits=True)
            probability = float(torch.sigmoid(logits / self.temperature).item())

        score_100 = round(probability * 100.0, 1)
        return {
            "account_id": account_id,
            "temporal_transformer_score": score_100,
            "probability": round(probability, 6),
            "model_version": self.version,
            "model_type": "TransformerSequenceModel",
            "sequence_length_evaluated": length,
            "is_anomalous": probability >= self.threshold,
            "experimental": self.is_experimental,
            "degraded": False,
            "model_status": self.model_status,
            "deployment_status": self.deployment_status,
            "calibration": {
                "method": "temperature_scaling",
                "temperature": self.temperature,
                "threshold": self.threshold,
            },
            "used_in_fused_score": self.fusion_eligible,
        }

    # --------------------------------------------------------------- training
    def train_baseline(
        self,
        df: pd.DataFrame,
        labels: Optional[dict[str, float]] = None,
        epochs: int = 50,
        dataset_name: str = "caller_provided",
        *,
        val_fraction: float = 0.2,
        test_fraction: float = 0.2,
        patience: int = 8,
        seed: int = 42,
        learning_rate: float = 1e-3,
        max_seq_len: int | None = None,
        device: str = "auto",
    ) -> dict[str, Any]:
        """Train only with explicit, grounded account-level labels.

        The old heuristic label (``len(transactions) >= 15``) was circular: it
        reproduced the detector's own rule. Without a label map this method
        refuses to train.

        The split is account-level to prevent sequence leakage between train and
        test. Metrics are measured on the held-out test split; the checkpoint is
        only marked PROMOTED when the documented gate is satisfied.
        """
        if not labels:
            return {
                "status": "SKIPPED",
                "reason": "Grounded labels are required; refusing heuristic labels.",
            }

        accounts = sorted(
            acc
            for acc in set(df["sender_account_id"]).union(set(df["receiver_account_id"]))
            if acc in labels
        )
        if len(accounts) < 6:
            return {
                "status": "SKIPPED",
                "reason": "Insufficient labelled accounts to train (need at least 6).",
            }

        rng = random.Random(seed)  # noqa: S311 - deterministic synthetic/seed usage, not cryptographic
        shuffled = list(accounts)
        rng.shuffle(shuffled)
        n_test = max(1, int(round(len(shuffled) * test_fraction)))
        n_val = max(1, int(round(len(shuffled) * val_fraction)))
        if n_test + n_val >= len(shuffled):
            return {"status": "SKIPPED", "reason": "Split leaves no training accounts."}
        test_accounts = shuffled[:n_test]
        val_accounts = shuffled[n_test : n_test + n_val]
        train_accounts = shuffled[n_test + n_val :]

        sequence_length = int(max_seq_len or self.architecture.get("max_seq_len", 50))

        def build(account_subset: list[str]):
            features, masks, targets = [], [], []
            for account in account_subset:
                array, mask, _ = self.extract_sequence_features(
                    account, df, max_seq_len=sequence_length
                )
                features.append(array[0])
                masks.append(mask[0])
                targets.append(float(labels[account]))
            return (
                torch.tensor(np.array(features), dtype=torch.float32),
                torch.tensor(np.array(masks), dtype=bool),
                torch.tensor(targets, dtype=torch.float32),
            )

        X_train, mask_train, y_train = build(train_accounts)
        X_val, mask_val, y_val = build(val_accounts)
        X_test, mask_test, y_test = build(test_accounts)

        target_device = (
            torch.device("cuda" if torch.cuda.is_available() else "cpu")
            if device == "auto"
            else torch.device(device)
        )

        model = TransformerSequenceModel(
            input_dim=int(self.architecture["input_dim"]),
            d_model=int(self.architecture["d_model"]),
            nhead=int(self.architecture["nhead"]),
            num_layers=int(self.architecture["num_layers"]),
            dim_feedforward=int(self.architecture["dim_feedforward"]),
            dropout=float(self.architecture["dropout"]),
        ).to(target_device)
        optimizer = torch.optim.Adam(model.parameters(), lr=learning_rate)
        criterion = nn.BCEWithLogitsLoss()

        X_train_d = X_train.to(target_device)
        mask_train_d = mask_train.to(target_device)
        y_train_d = y_train.to(target_device)

        X_val_d = X_val.to(target_device)
        mask_val_d = mask_val.to(target_device)
        y_val_d = y_val.to(target_device)

        best_state = copy.deepcopy(model.state_dict())
        best_val_loss = float("inf")
        best_epoch = 0
        stale_epochs = 0
        history: list[dict[str, float]] = []

        for epoch in range(1, max(1, epochs) + 1):
            model.train()
            optimizer.zero_grad()
            train_logits = model(X_train_d, mask=mask_train_d, return_logits=True)
            train_loss = criterion(train_logits, y_train_d)
            train_loss.backward()
            optimizer.step()

            model.eval()
            with torch.no_grad():
                val_logits = model(X_val_d, mask=mask_val_d, return_logits=True)
                val_loss = float(criterion(val_logits, y_val_d).item())
            history.append(
                {
                    "epoch": epoch,
                    "train_loss": round(float(train_loss.item()), 6),
                    "val_loss": round(val_loss, 6),
                }
            )
            if val_loss < best_val_loss - 1e-6:
                best_val_loss = val_loss
                best_epoch = epoch
                best_state = copy.deepcopy(model.state_dict())
                stale_epochs = 0
            else:
                stale_epochs += 1
                if stale_epochs >= patience:
                    break

        model.load_state_dict(best_state)
        model.to("cpu")
        model.eval()

        with torch.no_grad():
            val_logits_np = model(X_val, mask=mask_val, return_logits=True).numpy()
            test_logits_np = model(X_test, mask=mask_test, return_logits=True).numpy()
        y_val_np = y_val.numpy()
        y_test_np = y_test.numpy()

        temperature = _fit_temperature(val_logits_np, y_val_np)
        val_probabilities = 1.0 / (
            1.0 + np.exp(-val_logits_np / max(temperature, 1e-6))
        )
        threshold = _select_threshold(val_probabilities, y_val_np)
        test_probabilities = 1.0 / (
            1.0 + np.exp(-test_logits_np / max(temperature, 1e-6))
        )
        test_metrics = _binary_metrics(y_test_np, test_probabilities, threshold)
        val_metrics = _binary_metrics(y_val_np, val_probabilities, threshold)

        reasons: list[str] = []
        if test_metrics["samples"] < ACCEPTANCE_CRITERIA["min_test_samples"]:
            reasons.append(
                f"test samples {test_metrics['samples']} < "
                f"{ACCEPTANCE_CRITERIA['min_test_samples']}"
            )
        if test_metrics["positives"] == 0 or test_metrics["negatives"] == 0:
            reasons.append("test split does not contain both classes")
        if test_metrics["roc_auc"] is None or test_metrics["roc_auc"] < ACCEPTANCE_CRITERIA["min_roc_auc"]:
            reasons.append(
                f"roc_auc {test_metrics['roc_auc']} < {ACCEPTANCE_CRITERIA['min_roc_auc']}"
            )
        if test_metrics["pr_auc"] is None or test_metrics["pr_auc"] < ACCEPTANCE_CRITERIA["min_pr_auc"]:
            reasons.append(
                f"pr_auc {test_metrics['pr_auc']} < {ACCEPTANCE_CRITERIA['min_pr_auc']}"
            )
        if test_metrics["brier"] is None or test_metrics["brier"] > ACCEPTANCE_CRITERIA["max_brier"]:
            reasons.append(
                f"brier {test_metrics['brier']} > {ACCEPTANCE_CRITERIA['max_brier']}"
            )
        if (
            test_metrics["calibration_error"] is None
            or test_metrics["calibration_error"] > ACCEPTANCE_CRITERIA["max_calibration_error"]
        ):
            reasons.append(
                f"calibration_error {test_metrics['calibration_error']} > "
                f"{ACCEPTANCE_CRITERIA['max_calibration_error']}"
            )

        promoted = not reasons
        deployment_status = "PROMOTED" if promoted else "NOT_PROMOTED"

        fd, tmp_path = tempfile.mkstemp(dir=self.model_dir, suffix=".pt.tmp")
        os.close(fd)
        try:
            torch.save(model.state_dict(), tmp_path)
            os.replace(tmp_path, self.model_path)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

        dataset_hash = hashlib.sha256(
            pd.util.hash_pandas_object(
                df.sort_values("transaction_id")[
                    [
                        "transaction_id",
                        "sender_account_id",
                        "receiver_account_id",
                        "amount",
                        "timestamp",
                    ]
                ],
                index=False,
            ).values.tobytes()
        ).hexdigest()

        manifest = build_manifest(
            self.model_path,
            model_name="Temporal Sequence Transformer",
            version=self.version,
            model_type="PyTorch-TransformerEncoder",
            training={
                "dataset_name": dataset_name,
                "dataset_hash": dataset_hash,
                "samples": len(accounts),
                "split": {
                    "strategy": "account_level",
                    "seed": seed,
                    "train": len(train_accounts),
                    "validation": len(val_accounts),
                    "test": len(test_accounts),
                },
                "epochs_requested": epochs,
                "epochs_run": len(history),
                "best_epoch": best_epoch,
                "early_stopping_patience": patience,
                "learning_rate": learning_rate,
                "device": str(target_device),
                "final_train_loss": history[-1]["train_loss"] if history else None,
                "best_validation_loss": round(best_val_loss, 6),
                "label_source": "explicit_labels",
                "feature_schema": list(FEATURE_SCHEMA),
                "feature_matrix_sha256": hashlib.sha256(X_train.numpy().tobytes()).hexdigest(),
                "trained_at": datetime.now(timezone.utc).isoformat(),
                "history": history,
            },
            extra={
                "experimental": True,
                "used_in_fused_score": False,
                "architecture": dict(self.architecture),
                "calibration": {
                    "method": "temperature_scaling",
                    "temperature": temperature,
                    "threshold": threshold,
                },
                "metrics": {
                    "validation": val_metrics,
                    "test": test_metrics,
                },
                "deployment": {
                    "status": deployment_status,
                    "promoted": promoted,
                    "acceptance_criteria": ACCEPTANCE_CRITERIA,
                    "reasons": reasons,
                    "fusion_enabled": False,
                },
            },
        )
        atomic_write_json(self.meta_path, manifest)

        self.model = model
        self.model_status = "VERIFIED"
        self.is_degraded = False
        self.degraded_reason = (
            "" if promoted else "Checkpoint is verified but has not passed the promotion gate."
        )
        self.temperature = temperature
        self.threshold = threshold
        self.metrics = manifest["metrics"]
        self.deployment_status = deployment_status
        self.deployment_reasons = reasons
        self.fusion_eligible = False
        self.provenance = verify_artifact(self.model_path, self.meta_path).to_dict()

        return manifest
