"""Standalone inference predictor loading versioned joblib model bundles."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from src.evaluation.explainability import build_tree_explainer, top_reasons_for_row
from src.features.baf_features import add_baf_features
from src.features.ibm_aml_features import add_ibm_aml_tabular_features
from src.features.ieee_cis_features import add_ieee_cis_point_in_time_features
from src.features.paysim_features import add_paysim_features
from src.models.tabular import predict_calibrated

ROOT = Path(__file__).resolve().parents[2]


def risk_band_from_score(score: float, threshold: float) -> str:
    if score >= max(0.80, threshold * 1.4):
        return "CRITICAL"
    if score >= threshold:
        return "HIGH"
    if score >= threshold * 0.5:
        return "MEDIUM"
    return "LOW"


class FraudPredictor:
    """Load a trained model bundle once and score raw records with top SHAP reasons."""

    def __init__(self, artifact_path: Path) -> None:
        self.artifact_path = artifact_path
        payload = joblib.load(artifact_path)
        self.dataset: str = str(payload["dataset"])
        self.model_name: str = str(payload["model_name"])
        self.preprocessor = payload["preprocessor"]
        self.bundle: dict[str, Any] = payload["bundle"]
        self.threshold: float = float(payload.get("threshold", 0.5))
        self.feature_names: list[str] = list(payload.get("feature_names", []))
        self._explainer = build_tree_explainer(self.bundle["model"])

    def _prepare_row(self, record: dict[str, Any]) -> pd.DataFrame:
        df = pd.DataFrame([record])
        for col in self.preprocessor.numeric_cols:
            if col not in df.columns:
                df[col] = self.preprocessor.medians_.get(col, 0.0)
        for col in self.preprocessor.categorical_cols:
            if col not in df.columns:
                df[col] = "__MISSING__"
        if self.dataset == "baf" and "velocity_6h" in df.columns and "income" in df.columns:
            df, _, _ = add_baf_features(df)
        elif self.dataset == "paysim" and {"step", "type", "amount", "nameOrig", "nameDest"}.issubset(df.columns):
            df, _, _ = add_paysim_features(df)
        elif self.dataset == "ieee_cis" and {"TransactionDT", "TransactionAmt"}.issubset(df.columns):
            df, _, _ = add_ieee_cis_point_in_time_features(df)
        elif self.dataset == "ibm_aml" and {"timestamp_sec", "amount_paid", "amount_received"}.issubset(df.columns):
            df, _, _ = add_ibm_aml_tabular_features(df)

        for col in self.preprocessor.numeric_cols:
            if col not in df.columns:
                df[col] = self.preprocessor.medians_.get(col, 0.0)
        for col in self.preprocessor.categorical_cols:
            if col not in df.columns:
                df[col] = "__MISSING__"
        return self.preprocessor.transform(df)

    def score(self, record: dict[str, Any], top_k: int = 5, explain: bool = True) -> dict[str, Any]:
        x_row = self._prepare_row(record)
        prob = float(np.clip(predict_calibrated(self.bundle, x_row)[0], 0.0, 1.0))
        reasons = (
            top_reasons_for_row(
                self.bundle["model"],
                x_row,
                self.feature_names or list(x_row.columns),
                top_k=top_k,
                explainer=self._explainer,
            )
            if explain
            else []
        )
        return {
            "dataset": self.dataset,
            "model_name": self.model_name,
            "fraud_score": round(prob, 6),
            "threshold": round(self.threshold, 6),
            "flagged": prob >= self.threshold,
            "risk_band": risk_band_from_score(prob, self.threshold),
            "top_reasons": reasons,
        }


def find_default_artifact(models_root: Path = ROOT / "models") -> Path | None:
    preferred = [
        models_root / "baf" / "lightgbm.joblib",
        models_root / "baf" / "xgboost.joblib",
        models_root / "ieee_cis" / "lightgbm.joblib",
        models_root / "paysim" / "lightgbm.joblib",
        models_root / "ibm_aml" / "lightgbm.joblib",
    ]
    for p in preferred:
        if p.is_file():
            return p
    found = sorted(models_root.rglob("*.joblib")) if models_root.exists() else []
    return found[0] if found else None
