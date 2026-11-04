"""
AEGIS - Transformer-Based Temporal Sequence Model (PyTorch)
Architecture:
- Feature Embedding & Projection
- Sinusoidal Temporal / Positional Encoding
- Multi-Head Transformer Encoder
- Sequence Aggregation & Anomaly Classification Head
- Lightweight, CPU/GPU local execution

Status: EXPERIMENTAL. The sequence model is excluded from the fused risk
score until a verified checkpoint with grounded labels is supplied. A missing,
corrupt or hash-mismatched checkpoint never falls back to random weights; the
engine reports a degraded state instead.
"""
from __future__ import annotations

import hashlib
import math
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, Optional

import numpy as np
import pandas as pd
import torch
import torch.nn as nn

from ml.model_store import artifact_paths, atomic_write_json, build_manifest, verify_artifact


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
        input_dim: int = 6,      # [norm_amount, log_amount, time_gap_sec, is_outgoing, is_weekend, hour_norm]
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
        self.transformer_encoder = nn.TransformerEncoder(encoder_layer, num_layers=num_layers)
        self.classifier = nn.Sequential(
            nn.Linear(d_model, 32),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(32, 1),
            nn.Sigmoid(),
        )

    def forward(self, x: torch.Tensor, mask: Optional[torch.Tensor] = None) -> torch.Tensor:
        # x: [batch_size, seq_len, input_dim]
        h = self.input_proj(x)
        h = self.pos_encoder(h)
        encoded = self.transformer_encoder(h, src_key_padding_mask=mask)
        # Sequence pooling: Mean representation over non-padded elements
        if mask is not None:
            mask_expanded = (~mask).unsqueeze(-1).float()
            pooled = (encoded * mask_expanded).sum(dim=1) / mask_expanded.sum(dim=1).clamp(min=1.0)
        else:
            pooled = encoded.mean(dim=1)
        anomaly_prob = self.classifier(pooled)
        return anomaly_prob.squeeze(-1)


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
        self._load_verified()

    def _load_verified(self) -> None:
        status = verify_artifact(self.model_path, self.meta_path)
        self.provenance = status.to_dict()
        if status.status != "VERIFIED":
            self.model_status = status.status
            self.is_degraded = True
            self.degraded_reason = status.reason
            self.model = None
            return
        try:
            model = TransformerSequenceModel()
            state_dict = torch.load(self.model_path, map_location="cpu", weights_only=True)
            model.load_state_dict(state_dict)
            model.eval()
            self.model = model
            self.model_status = "VERIFIED"
            self.is_degraded = False
            self.degraded_reason = ""
        except Exception as exc:
            self.model_status = "CORRUPT_ARTIFACT"
            self.is_degraded = True
            self.degraded_reason = f"Checkpoint failed to load ({type(exc).__name__})."
            self.model = None

    def extract_sequence_features(self, account_id: str, df: pd.DataFrame, max_seq_len: int = 50) -> np.ndarray:
        """
        Extract numerical sequence tensor for an account's recent transactions.
        Features per tx:
        0: Normalized amount (amount / 10000)
        1: Log amount: log1p(amount) / 10.0
        2: Delta time in hours since previous tx (normalized)
        3: Is outgoing transaction (1.0 if sender else 0.0)
        4: Is weekend (1.0 or 0.0)
        5: Normalized hour of day (hour / 24.0)
        """
        if df.empty:
            return np.zeros((1, max_seq_len, 6), dtype=np.float32)

        acc_txs = df[
            (df["sender_account_id"] == account_id) |
            (df["receiver_account_id"] == account_id)
        ].copy()

        if acc_txs.empty:
            return np.zeros((1, max_seq_len, 6), dtype=np.float32)

        acc_txs["ts"] = pd.to_datetime(acc_txs["timestamp"])
        acc_txs = acc_txs.sort_values(by="ts")

        # Time delta
        acc_txs["time_gap_hrs"] = acc_txs["ts"].diff().dt.total_seconds().fillna(0) / 3600.0

        features = []
        for _, row in acc_txs.tail(max_seq_len).iterrows():
            amt = float(row.get("amount", 0.0))
            is_outgoing = 1.0 if str(row.get("sender_account_id")) == account_id else 0.0
            ts = row["ts"]
            feat = [
                min(1.0, amt / 10000.0),
                min(1.0, np.log1p(amt) / 10.0),
                min(1.0, float(row.get("time_gap_hrs", 0.0)) / 24.0),
                is_outgoing,
                1.0 if ts.weekday() >= 5 else 0.0,
                float(ts.hour) / 24.0,
            ]
            features.append(feat)

        # Pad to max_seq_len
        seq_len = len(features)
        if seq_len < max_seq_len:
            pad = [[0.0] * 6 for _ in range(max_seq_len - seq_len)]
            features = pad + features

        return np.array([features], dtype=np.float32)

    def predict_account(self, account_id: str, df: pd.DataFrame) -> dict[str, Any]:
        """Runs temporal sequence inference only when a verified checkpoint exists."""
        if self.model is None or self.is_degraded:
            return {
                "account_id": account_id,
                "temporal_transformer_score": 0.0,
                "model_version": self.version,
                "model_type": "TransformerSequenceModel",
                "sequence_length_evaluated": min(50, len(df)),
                "is_anomalous": False,
                "experimental": self.is_experimental,
                "degraded": True,
                "model_status": self.model_status,
                "degraded_reason": self.degraded_reason,
            }

        feats = self.extract_sequence_features(account_id, df)
        tensor_x = torch.from_numpy(feats)
        with torch.no_grad():
            score_tensor = self.model(tensor_x)
            prob = float(score_tensor.item())

        score_100 = round(prob * 100.0, 1)
        return {
            "account_id": account_id,
            "temporal_transformer_score": score_100,
            "model_version": self.version,
            "model_type": "TransformerSequenceModel",
            "sequence_length_evaluated": min(50, len(df)),
            "is_anomalous": score_100 >= 60.0,
            "experimental": self.is_experimental,
            "degraded": False,
            "model_status": self.model_status,
        }

    def train_baseline(
        self,
        df: pd.DataFrame,
        labels: Optional[dict[str, float]] = None,
        epochs: int = 5,
        dataset_name: str = "caller_provided",
    ) -> dict[str, Any]:
        """Train only with explicit, grounded labels.

        The old heuristic label (``len(transactions) >= 15``) was circular:
        it reproduced the detector's own rule. Without a label map this method
        refuses to train.
        """
        if not labels:
            return {
                "status": "SKIPPED",
                "reason": "Grounded labels are required; refusing heuristic labels.",
            }

        accounts = [
            acc for acc in set(df["sender_account_id"]).union(set(df["receiver_account_id"]))
            if acc in labels
        ]
        if len(accounts) < 4:
            return {"status": "SKIPPED", "reason": "Insufficient labelled accounts to train"}

        X_list, y_list = [], []
        for acc in accounts:
            feats = self.extract_sequence_features(acc, df)
            X_list.append(feats[0])
            y_list.append(float(labels[acc]))

        X = torch.tensor(np.array(X_list), dtype=torch.float32)
        y = torch.tensor(y_list, dtype=torch.float32)

        model = TransformerSequenceModel()
        model.train()
        optimizer = torch.optim.Adam(model.parameters(), lr=0.001)
        criterion = nn.BCELoss()

        total_loss = 0.0
        for _ in range(epochs):
            optimizer.zero_grad()
            preds = model(X)
            loss = criterion(preds, y)
            loss.backward()
            optimizer.step()
            total_loss = float(loss.item())

        model.eval()

        fd, tmp_path = tempfile.mkstemp(dir=self.model_dir, suffix=".pt.tmp")
        os.close(fd)
        try:
            torch.save(model.state_dict(), tmp_path)
            os.replace(tmp_path, self.model_path)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

        manifest = build_manifest(
            self.model_path,
            model_name="Temporal Sequence Transformer",
            version=self.version,
            model_type="PyTorch-TransformerEncoder",
            training={
                "dataset_name": dataset_name,
                "samples": len(X_list),
                "final_loss": round(total_loss, 4),
                "label_source": "explicit_labels",
                "feature_matrix_sha256": hashlib.sha256(X.numpy().tobytes()).hexdigest(),
                "trained_at": datetime.now(timezone.utc).isoformat(),
            },
            extra={"experimental": True, "used_in_fused_score": False},
        )
        atomic_write_json(self.meta_path, manifest)

        self.model = model
        self.model_status = "VERIFIED"
        self.is_degraded = False
        self.degraded_reason = ""
        self.provenance = verify_artifact(self.model_path, self.meta_path).to_dict()

        return manifest
