"""Tests for Task C: IBM AML champion retraining, strict entity-disjoint chronological splits,
multi-seed baselines, cross-dataset transfer, ModelRegistry SHA-256 verification & rollback."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ml.registry import ModelRegistry, promote_champion_candidate, rollback_champion  # noqa: E402
from ml.training.train_champion_ibm_aml import (  # noqa: E402
    build_chronological_entity_disjoint_split,
    discover_ibm_aml_dataset,
    load_ibm_aml_for_training,
    run_ibm_aml_benchmark,
)


def _write_synthetic_ibm_aml_csv(path: Path, seed: int = 101) -> Path:
    """Create a realistic IBM AML formatted CSV with disjoint chronological entity windows."""
    rng = np.random.default_rng(seed)
    base_ts = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
    rows: list[dict] = []
    tx_idx = 0

    for win_idx, win_day_offset in enumerate((0, 10, 20)):
        # 20 disjoint legit clusters + 6 disjoint laundering subgraphs per window
        for k in range(20):
            s_acc = f"ACC_L_{win_idx}_{k}"
            r_acc = f"ACC_LP_{win_idx}_{k}"
            for rep in range(4):
                ts = base_ts + timedelta(days=win_day_offset, hours=rep * 12 + int(rng.integers(0, 4)))
                amt = round(float(rng.uniform(40.0, 250.0)), 2)
                rows.append(
                    {
                        "Timestamp": ts.strftime("%Y/%m/%d %H:%M"),
                        "From Bank": "001",
                        "Account": s_acc,
                        "To Bank": "002",
                        "Account.1": r_acc,
                        "Amount Received": amt,
                        "Receiving Currency": "US Dollar",
                        "Amount Paid": amt,
                        "Payment Currency": "US Dollar",
                        "Payment Format": "ACH",
                        "Is Laundering": 0,
                    }
                )
                tx_idx += 1

        for m in range(6):
            hub = f"ACC_MULE_{win_idx}_{m}"
            srcs = [f"ACC_MSRC_{win_idx}_{m}_{j}" for j in range(4)]
            exits = [f"ACC_MEXT_{win_idx}_{m}_{j}" for j in range(3)]
            t_start = base_ts + timedelta(days=win_day_offset, hours=3)
            for j, src in enumerate(srcs):
                amt = round(float(rng.uniform(4500.0, 5200.0)), 2)
                rows.append(
                    {
                        "Timestamp": (t_start + timedelta(minutes=j * 5)).strftime("%Y/%m/%d %H:%M"),
                        "From Bank": "010",
                        "Account": src,
                        "To Bank": "020",
                        "Account.1": hub,
                        "Amount Received": amt,
                        "Receiving Currency": "US Dollar",
                        "Amount Paid": amt,
                        "Payment Currency": "US Dollar",
                        "Payment Format": "Wire",
                        "Is Laundering": 1,
                    }
                )
            for j, ext in enumerate(exits):
                amt = round(float(rng.uniform(6000.0, 6500.0)), 2)
                rows.append(
                    {
                        "Timestamp": (t_start + timedelta(minutes=25 + j * 4)).strftime("%Y/%m/%d %H:%M"),
                        "From Bank": "020",
                        "Account": hub,
                        "To Bank": "030",
                        "Account.1": ext,
                        "Amount Received": amt,
                        "Receiving Currency": "US Dollar",
                        "Amount Paid": amt,
                        "Payment Currency": "US Dollar",
                        "Payment Format": "Wire",
                        "Is Laundering": 1,
                    }
                )

    pd.DataFrame(rows).to_csv(path, index=False)
    assert tx_idx > 0
    return path


def test_missing_ibm_aml_fails_closed(tmp_path: Path):
    assert discover_ibm_aml_dataset(tmp_path) is None


def test_ibm_aml_chronological_disjoint_multiseed_cross_transfer_and_rollback(tmp_path: Path):
    csv_path = _write_synthetic_ibm_aml_csv(tmp_path / "HI-Small_Trans.csv")
    df = load_ibm_aml_for_training(csv_path, max_rows=10_000, seed=42)
    tr_df, va_df, te_df, audit = build_chronological_entity_disjoint_split(df)

    assert audit["valid"] is True
    assert audit["transaction_overlap_count"] == 0
    assert audit["entity_overlap_train_test"] == 0
    assert audit["entity_overlap_val_test"] == 0
    assert len(tr_df) > 0 and len(va_df) > 0 and len(te_df) > 0

    cand_dir = tmp_path / "models" / "candidates" / "ibm_aml_champion"
    report = run_ibm_aml_benchmark(
        csv_path,
        seeds=(42, 123, 999),
        max_rows=10_000,
        candidate_dir=cand_dir,
        include_gnn=False,
        persist_candidate=True,
    )
    assert report["status"] == "COMPLETED"
    summary = report["baselines_summary"]
    assert set(("ibm_aml_retrained", "current_synthetic_champion", "simple_rule_baseline")).issubset(
        summary.keys()
    )
    ibm_sum = summary["ibm_aml_retrained"]
    for metric_name in ("pr_auc", "roc_auc", "precision_at_10", "recall_at_fpr_5pct", "f1", "ece"):
        assert metric_name in ibm_sum
        assert "mean" in ibm_sum[metric_name] and "std" in ibm_sum[metric_name]
    assert "accuracy" not in ibm_sum

    xfer = report["cross_dataset_generalization"]
    assert "synthetic_champion_on_ibm_aml" in xfer
    assert "ibm_aml_candidate_on_synthetic_v4" in xfer
    assert "pr_auc" in xfer["ibm_aml_candidate_on_synthetic_v4"]

    # ModelRegistry SHA-256 verification + Promotion + One-step Rollback
    reg_dir = tmp_path / "models"
    # Copy active champion into temp reg_dir to test promotion + rollback without mutating repo root
    repo_models = ROOT / "ml" / "models"
    for fname in (
        "champion_model.joblib",
        "champion_model_meta.json",
        "isolation_forest.joblib",
        "isolation_forest_meta.json",
        "temporal_transformer.pt",
        "temporal_transformer_meta.json",
    ):
        src = repo_models / fname
        if src.exists():
            shutil.copy2(src, reg_dir / fname)

    orig_sha = json.loads((reg_dir / "champion_model_meta.json").read_text(encoding="utf-8"))["sha256"]
    reg = ModelRegistry(model_dir=reg_dir)
    cand_entry = reg.get("ibm_aml_champion_candidate")
    assert cand_entry is not None
    assert cand_entry["artifact"]["verification_status"] == "VERIFIED"

    promo = promote_champion_candidate(cand_dir, model_dir=reg_dir)
    assert promo["status"] == "PROMOTED"
    assert promo["sha256"] != orig_sha

    rb = rollback_champion(model_dir=reg_dir)
    assert rb["status"] == "ROLLED_BACK"
    assert rb["sha256"] == orig_sha
