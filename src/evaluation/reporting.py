"""Cross-model and cross-dataset results aggregation."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd


def update_comparison_tables(reports_dir: Path) -> pd.DataFrame:
    """Aggregate all reports/*_metrics.json into comparison CSV and Markdown table."""
    rows: list[dict[str, Any]] = []
    for path in sorted(reports_dir.glob("*_metrics.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        dataset = payload.get("dataset", path.stem)
        for model_name, res in payload.get("models", {}).items():
            test_m = res.get("test", {})
            rows.append(
                {
                    "dataset": dataset,
                    "model": model_name,
                    "device": res.get("device", "cpu"),
                    "eval_prevalence": round(float(test_m.get("positive_rate", 0.0)), 6),
                    "pr_auc": round(float(test_m.get("pr_auc", 0.0)), 4),
                    "roc_auc": round(float(test_m.get("roc_auc", 0.0)), 4),
                    "recall_at_1pct_fpr": round(float(test_m.get("recall_at_1pct_fpr", 0.0)), 4),
                    "precision_at_k": round(
                        float(
                            next(
                                (v for k, v in test_m.items() if k.startswith("precision_at_")),
                                0.0,
                            )
                        ),
                        4,
                    ),
                    "f1": round(float(test_m.get("f1", 0.0)), 4),
                    "ece": round(float(test_m.get("ece", 0.0)), 4),
                    "threshold": round(float(test_m.get("threshold", 0.5)), 4),
                }
            )
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(["dataset", "pr_auc"], ascending=[True, False]).reset_index(drop=True)
        df.to_csv(reports_dir / "model_comparison.csv", index=False)
    return df
