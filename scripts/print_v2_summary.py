"""Prints full V3.1 and V4 benchmark tables directly from ml/models/intelligence_v2_benchmark.json."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "ml" / "models" / "intelligence_v2_benchmark.json").read_text(encoding="utf-8"))

print("Runtime sec:", DATA["total_runtime_sec"])
print("Hardware:", DATA["hardware"])
print("Persisted Champion:", json.dumps(DATA["persisted_champion"], indent=2))

for key in ("v3_1_summary", "v4_summary"):
    print(f"\n=== {key} ===")
    for model, s in DATA[key].items():
        dur = s.get("train_duration_ms_mean", "-")
        print(
            f"{model:38s} | ROC={s['roc_auc_mean']:.4f}+/-{s['roc_auc_std']:.4f} {s['roc_auc_ci95']} "
            f"| PR={s['pr_auc_mean']:.4f}+/-{s['pr_auc_std']:.4f} {s['pr_auc_ci95']} "
            f"| P={s['precision_mean']:.4f} R={s['recall_mean']:.4f} F1={s['f1_mean']:.4f} "
            f"| MCC={s['mcc_mean']:.4f} Brier={s['brier_mean']:.4f} ECE={s['ece_mean']:.4f} "
            f"| R@P80={s['recall_at_p80_mean']:.4f} P@10={s['precision_at_10_mean']:.4f} dur={dur}"
        )
