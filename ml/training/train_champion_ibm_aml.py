"""AEGIS — Public IBM AML Champion Retraining & Honest Cross-Dataset Benchmarking.

Dataset Suitability Assessment
------------------------------
* PRIMARY (IBM AML HI-Small / HI-Medium): Best public fit for AEGIS AML/mule detection
  because transactions carry persistent ``From Bank:Account`` -> ``To Bank:Account.1``
  graph structure and explicit ``Is Laundering`` labels, matching our 52 causal
  account-level + topology features.
* SECONDARY / NON-MULE ONLY (IEEE-CIS / ULB Credit Card): Card-not-present payment fraud
  without multi-hop bank laundering rings or persistent account-transfer graphs.
  Useful ONLY as a secondary tabular transfer/sanity check, never as a direct
  money-mule benchmark.

Protocol Guarantees
-------------------
1. Strict chronological + entity-disjoint split (``train < val < test`` in time AND zero
   shared account IDs across splits verified via ``verify_temporal_entity_split``).
2. Identical 52 causal features computed via ``FeatureExtractorV2.extract_batch`` (zero
   training/serving skew).
3. Class imbalance handled via class-weighting / ``scale_pos_weight`` (no SMOTE unless
   justified on validation to avoid synthetic edge/entity leakage).
4. Post-hoc isotonic calibration + operating thresholds fitted strictly on Validation;
   held-out Test scored once per seed across fixed seeds ``(42, 123, 999)``.
5. Candidate artifacts saved with SHA-256 provenance manifests under
   ``ml/models/candidates/ibm_aml_champion/``; previous champion remains intact for
   one-step rollback. Missing local IBM AML files fail closed without synthetic metrics.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_public import DATA_DIR, load_ibm_aml, truth_ibm_aml  # noqa: E402
from ml.evaluation.calibration import expected_calibration_error, fit_calibrator  # noqa: E402
from ml.evaluation.generator_v4 import generate_v4_dataset  # noqa: E402
from ml.evaluation.metrics import precision_at_k, select_threshold_for_fpr  # noqa: E402
from ml.evaluation.provenance import compute_file_sha256, verify_temporal_entity_split  # noqa: E402
from ml.features.extractor_v2 import FEATURE_NAMES_V2, FeatureExtractorV2  # noqa: E402
from ml.model_store import MODEL_DIR, atomic_write_json  # noqa: E402
from ml.supervised.champion import ChampionDetector, train_and_select_champion  # noqa: E402
from ml.temporal.engine import TemporalAnalysisEngine  # noqa: E402

DEFAULT_SEEDS: tuple[int, ...] = (42, 123, 999)
CANDIDATE_DIR = MODEL_DIR / "candidates" / "ibm_aml_champion"
BENCHMARK_REPORT_PATH = MODEL_DIR / "ibm_aml_benchmark_report.json"

DATASET_SUITABILITY_ASSESSMENT: dict[str, dict[str, str]] = {
    "ibm_aml": {
        "suitability": "PRIMARY",
        "rationale": (
            "Explicit sender/receiver account transfer graph and Is Laundering labels; "
            "supports all 52 causal amount, passthrough, velocity, and graph topology features."
        ),
    },
    "ieee_cis": {
        "suitability": "SECONDARY_NON_MULE_SANITY_ONLY",
        "rationale": (
            "Card-not-present payment fraud dataset without bank-to-bank laundering network "
            "edges; cannot serve as a direct mule-ring benchmark."
        ),
    },
    "ulb_creditcard": {
        "suitability": "SECONDARY_TABULAR_SANITY_ONLY",
        "rationale": (
            "PCA-anonymized single-transaction card fraud without persistent account IDs or "
            "graph structure; validates tabular calibration/fallback only."
        ),
    },
}


def load_ibm_aml_for_training(
    csv_path: str | Path,
    *,
    max_rows: int | None = None,
    seed: int = 42,
) -> pd.DataFrame:
    """Reuse canonical IBM AML loader and enrich currency/channel columns cleanly for serving parity."""
    path = Path(csv_path)
    df = load_ibm_aml(path, max_rows=max_rows, seed=seed).copy()
    if "currency" not in df.columns:
        df["currency"] = "USD"
    if "transaction_type" not in df.columns:
        df["transaction_type"] = "TRANSFER"
    return df


def discover_ibm_aml_dataset(data_dir: Path | None = None) -> Path | None:
    """Locate a local IBM AML CSV placed in data/ (HI-Small preferred over HI-Medium for laptop speed)."""
    base = Path(data_dir or DATA_DIR)
    for name in ("HI-Small_Trans.csv", "LI-Small_Trans.csv", "HI-Medium_Trans.csv", "LI-Medium_Trans.csv"):
        cand = base / name
        if cand.exists():
            return cand
    return None


def _filter_window_disjoint(
    window_df: pd.DataFrame,
    allowed_accounts: set[str],
    forbidden_accounts: set[str],
) -> tuple[pd.DataFrame, set[str]]:
    """Keep rows touching no forbidden accounts; return (filtered_df, owned_accounts)."""
    if window_df.empty:
        return window_df.copy(), set()
    s = window_df["sender_account_id"].astype(str)
    r = window_df["receiver_account_id"].astype(str)
    mask = (~s.isin(forbidden_accounts)) & (~r.isin(forbidden_accounts))
    if allowed_accounts:
        mask = mask & s.isin(allowed_accounts) & r.isin(allowed_accounts)
    sub = window_df.loc[mask].copy().reset_index(drop=True)
    owned = set(sub["sender_account_id"].astype(str)).union(set(sub["receiver_account_id"].astype(str)))
    return sub, owned


def build_chronological_entity_disjoint_split(
    df: pd.DataFrame,
    *,
    train_fraction: float = 0.60,
    val_fraction: float = 0.20,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """Create strict chronological + entity-disjoint train/val/test subgraphs.

    Accounts are assigned without cross-split overlap using chronological cutpoints
    so neither future timestamps nor shared train/val/test account identities leak.
    """
    if df.empty or len(df) < 6:
        raise ValueError("Dataset too small for chronological entity-disjoint 3-way split.")

    ordered = df.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
    n = len(ordered)

    candidate_ratios: list[tuple[float, float]] = [(train_fraction, val_fraction)]
    for fallback_pair in ((0.50, 0.25), (0.40, 0.30), (0.34, 0.33)):
        if fallback_pair not in candidate_ratios:
            candidate_ratios.append(fallback_pair)

    chosen: tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, set[str], set[str], set[str], pd.DataFrame, pd.DataFrame, pd.DataFrame, tuple[float, float]] | None = None

    for tr_f, va_f in candidate_ratios:
        tr_cut = max(2, int(math.floor(n * tr_f)))
        va_cut = max(tr_cut + 2, int(math.floor(n * (tr_f + va_f))))
        if va_cut >= n - 1:
            continue

        w_tr = ordered.iloc[:tr_cut].copy()
        w_va = ordered.iloc[tr_cut:va_cut].copy()
        w_te = ordered.iloc[va_cut:].copy()

        # Compute account participation counts per window so boundary accounts stay with
        # the chronological window where most of their activity lives (no starvation).
        def _win_counts(frame: pd.DataFrame) -> dict[str, int]:
            counts: dict[str, int] = {}
            for col in ("sender_account_id", "receiver_account_id"):
                for acc, cnt in frame[col].astype(str).value_counts().items():
                    counts[acc] = counts.get(acc, 0) + int(cnt)
            return counts

        c_tr = _win_counts(w_tr)
        c_va = _win_counts(w_va)
        c_te = _win_counts(w_te)

        tr_accs: set[str] = set()
        va_only: set[str] = set()
        te_only: set[str] = set()
        for acc in sorted(set(c_tr) | set(c_va) | set(c_te)):
            t_c, v_c, e_c = c_tr.get(acc, 0), c_va.get(acc, 0), c_te.get(acc, 0)
            # Chronological precedence with strict disjointness by dominant window
            if t_c >= v_c and t_c >= e_c:
                tr_accs.add(acc)
            elif e_c > v_c:
                te_only.add(acc)
            else:
                va_only.add(acc)

        tr_df, tr_owned = _filter_window_disjoint(w_tr, tr_accs, va_only | te_only)
        va_df, va_owned = _filter_window_disjoint(w_va, va_only, tr_accs | te_only)
        te_df, te_owned = _filter_window_disjoint(w_te, te_only, tr_accs | va_only)

        if tr_df.empty or va_df.empty or te_df.empty:
            continue

        has_label_col = "is_laundering" in ordered.columns
        if has_label_col:
            ok_classes = all(
                frame["is_laundering"].nunique() >= 2 for frame in (tr_df, va_df, te_df)
            )
            if not ok_classes:
                chosen = chosen or (tr_df, va_df, te_df, tr_owned, va_owned, te_owned, w_tr, w_va, w_te, (tr_f, va_f))
                continue

        chosen = (tr_df, va_df, te_df, tr_owned, va_owned, te_owned, w_tr, w_va, w_te, (tr_f, va_f))
        break

    if chosen is None:
        raise ValueError("Chronological entity-disjoint split could not form 3 non-empty partitions.")

    tr_df, va_df, te_df, tr_owned, va_owned, te_owned, w_tr, w_va, w_te, used_ratios = chosen

    audit = verify_temporal_entity_split(tr_df, va_df, te_df)
    if not audit["valid"] or audit["entity_overlap_train_test"] != 0 or audit["entity_overlap_val_test"] != 0:
        raise RuntimeError(f"Split integrity check failed: {audit}")

    audit["rows_before_disjoint_filter"] = {
        "train": int(len(w_tr)),
        "validation": int(len(w_va)),
        "test": int(len(w_te)),
    }
    audit["rows_after_disjoint_filter"] = {
        "train": int(len(tr_df)),
        "validation": int(len(va_df)),
        "test": int(len(te_df)),
    }
    audit["account_counts"] = {
        "train": len(tr_owned),
        "validation": len(va_owned),
        "test": len(te_owned),
    }
    audit["split_ratios_used"] = {"train": used_ratios[0], "validation": used_ratios[1]}
    return tr_df, va_df, te_df, audit


def _recall_at_fpr(y_true: np.ndarray, y_prob: np.ndarray, target_fpr: float = 0.05) -> float:
    if len(np.unique(y_true)) < 2:
        return 0.0
    fpr_arr, tpr_arr, _ = roc_curve(y_true, y_prob)
    eligible = tpr_arr[fpr_arr <= target_fpr]
    return round(float(np.max(eligible)) if len(eligible) else 0.0, 4)


def _compute_honest_metrics(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    threshold: float,
) -> dict[str, Any]:
    """Compute imbalance-aware evaluation metrics without accuracy headline bias."""
    y_int = np.asarray(y_true, dtype=int)
    probs = np.clip(np.asarray(y_prob, dtype=float), 0.0, 1.0)
    preds = (probs >= float(threshold)).astype(int)
    has_two = len(np.unique(y_int)) > 1
    k10 = min(10, len(y_int))
    k25 = min(25, len(y_int))
    return {
        "pr_auc": round(float(average_precision_score(y_int, probs)), 4) if has_two else 0.0,
        "roc_auc": round(float(roc_auc_score(y_int, probs)), 4) if has_two else 0.5,
        "precision_at_10": round(float(precision_at_k(y_int, probs, k10)), 4) if k10 > 0 else 0.0,
        "precision_at_25": round(float(precision_at_k(y_int, probs, k25)), 4) if k25 > 0 else 0.0,
        "recall_at_fpr_5pct": _recall_at_fpr(y_int, probs, target_fpr=0.05),
        "precision": round(float(precision_score(y_int, preds, zero_division=0)), 4),
        "recall": round(float(recall_score(y_int, preds, zero_division=0)), 4),
        "f1": round(float(f1_score(y_int, preds, zero_division=0)), 4),
        "ece": round(float(expected_calibration_error(y_int, probs)), 4),
        "brier": round(float(brier_score_loss(y_int, probs)), 4),
        "threshold": round(float(threshold), 4),
        "positives": int(np.sum(y_int == 1)),
        "total": int(len(y_int)),
    }


def _aggregate_seed_metrics(per_seed: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, float]]:
    keys = ("pr_auc", "roc_auc", "precision_at_10", "precision_at_25", "recall_at_fpr_5pct", "f1", "ece")
    summary: dict[str, dict[str, float]] = {}
    for k in keys:
        vals = [float(row[k]) for row in per_seed if k in row]
        if vals:
            summary[k] = {
                "mean": round(float(np.mean(vals)), 4),
                "std": round(float(np.std(vals)), 4),
            }
    return summary


def _score_rule_baseline(
    df: pd.DataFrame,
    accounts: Sequence[str],
) -> np.ndarray:
    engine = TemporalAnalysisEngine()
    scores = []
    for acc in accounts:
        r_score, _, _ = engine.analyze_rules(acc, df)
        scores.append(min(1.0, max(0.0, float(r_score) / 100.0)))
    return np.asarray(scores, dtype=float)


def _predict_with_detector(
    det: ChampionDetector,
    feat_df: pd.DataFrame,
) -> tuple[np.ndarray, float] | None:
    """Score extracted V2 feature rows using a SHA-256 verified ChampionDetector bundle."""
    if det.degraded or not det.bundle or feat_df.empty:
        return None
    est = det.bundle.get("estimator")
    cal = det.bundle.get("calibrator")
    if est is None or cal is None:
        return None
    cols = list(det.bundle.get("feature_names") or FEATURE_NAMES_V2)
    X_arr = feat_df[cols].to_numpy(dtype=float)
    raw_p = est.predict_proba(X_arr)[:, 1]
    cal_p = np.clip(cal.predict(raw_p * 100.0), 0.0, 1.0)
    thr = float(det.bundle.get("threshold", 0.5))
    return cal_p, thr


def evaluate_cross_dataset_transfer(
    *,
    ibm_features_test: pd.DataFrame,
    ibm_y_test: np.ndarray,
    ibm_bundle_dir: Path | None,
    seed: int = 42,
    v4_legit: int = 120,
    v4_mule: int = 30,
) -> dict[str, Any]:
    """Measure honest cross-domain generalization between IBM AML and Synthetic V4."""
    v4_df, v4_truth, _ = generate_v4_dataset(
        num_legit=v4_legit,
        num_mule=v4_mule,
        seed=seed + 700,
        namespace=f"XFER_{seed}",
    )
    v4_accs = sorted(v4_truth)
    v4_feats = FeatureExtractorV2.extract_batch(v4_df, v4_accs)
    v4_y = np.asarray([1 if v4_truth[a] else 0 for a in v4_accs], dtype=int)

    results: dict[str, Any] = {}

    # 1. Existing Synthetic V4 Champion -> IBM AML Test
    synth_pred = _predict_with_detector(ChampionDetector(), ibm_features_test)
    if synth_pred is not None:
        cal_p, thr = synth_pred
        results["synthetic_champion_on_ibm_aml"] = _compute_honest_metrics(
            ibm_y_test, cal_p, threshold=thr
        )
    else:
        results["synthetic_champion_on_ibm_aml"] = {"status": "UNAVAILABLE"}

    # 2. IBM AML Candidate -> Synthetic V4 Test
    if ibm_bundle_dir is not None and (ibm_bundle_dir / "champion_model.joblib").exists():
        ibm_det = ChampionDetector(model_dir=str(ibm_bundle_dir))
        ibm_pred = _predict_with_detector(ibm_det, v4_feats)
        if ibm_pred is not None:
            cal_p, thr = ibm_pred
            results["ibm_aml_candidate_on_synthetic_v4"] = _compute_honest_metrics(
                v4_y, cal_p, threshold=thr
            )
        else:
            results["ibm_aml_candidate_on_synthetic_v4"] = {
                "status": "DEGRADED",
                "reason": ibm_det.degraded_reason,
            }
    else:
        results["ibm_aml_candidate_on_synthetic_v4"] = {"status": "NOT_PERSISTED"}

    return results


def run_ibm_aml_benchmark(
    csv_path: str | Path,
    *,
    seeds: Sequence[int] = DEFAULT_SEEDS,
    max_rows: int | None = 250_000,
    candidate_dir: Path | None = CANDIDATE_DIR,
    include_gnn: bool = False,
    persist_candidate: bool = True,
) -> dict[str, Any]:
    """Run multi-seed chronological + entity-disjoint IBM AML training & baseline benchmark."""
    path = Path(csv_path)
    dataset_sha = compute_file_sha256(path)
    df = load_ibm_aml_for_training(path, max_rows=max_rows, seed=int(seeds[0]))
    tr_df, va_df, te_df, split_audit = build_chronological_entity_disjoint_split(df)

    tr_truth = truth_ibm_aml(tr_df)
    va_truth = truth_ibm_aml(va_df)
    te_truth = truth_ibm_aml(te_df)

    tr_accs = sorted(tr_truth)
    va_accs = sorted(va_truth)
    te_accs = sorted(te_truth)

    y_tr = np.asarray([1 if tr_truth[a] else 0 for a in tr_accs], dtype=int)
    y_va = np.asarray([1 if va_truth[a] else 0 for a in va_accs], dtype=int)
    y_te = np.asarray([1 if te_truth[a] else 0 for a in te_accs], dtype=int)

    for split_name, y_arr in (("train", y_tr), ("validation", y_va), ("test", y_te)):
        if len(np.unique(y_arr)) < 2:
            raise ValueError(
                f"Split '{split_name}' lacks both classes after chronological+disjoint partitioning "
                f"(positives={int(y_arr.sum())}/{len(y_arr)})."
            )

    # Identical FeatureExtractorV2 path used during serving -> zero train/serve skew
    X_tr = FeatureExtractorV2.extract_batch(tr_df, tr_accs)
    X_va = FeatureExtractorV2.extract_batch(va_df, va_accs)
    X_te = FeatureExtractorV2.extract_batch(te_df, te_accs)

    # Rule baseline is deterministic across seeds
    rule_va = _score_rule_baseline(va_df, va_accs)
    rule_te = _score_rule_baseline(te_df, te_accs)
    va_truth_idx = {str(i): bool(y_va[i] == 1) for i in range(len(y_va))}

    per_seed_ibm: list[dict[str, Any]] = []
    per_seed_synth: list[dict[str, Any]] = []
    per_seed_rules: list[dict[str, Any]] = []
    per_seed_gnn: list[dict[str, Any]] = []

    best_candidate_info: dict[str, Any] | None = None
    best_val_ap = -1.0

    synth_det = ChampionDetector()

    for idx, seed in enumerate(seeds):
        should_persist = bool(persist_candidate and idx == 0)
        res = train_and_select_champion(
            X_tr,
            y_tr,
            X_va,
            y_va,
            X_te,
            y_te,
            seed=int(seed),
            dataset_name=f"ibm_aml_{path.stem}",
            model_dir=str(candidate_dir) if candidate_dir else None,
            persist_artifact=should_persist,
        )
        champ_key = res["champion_name"]
        te_p = res["test_probs"]
        va_thr = float(res["candidates"][champ_key]["validation"]["threshold"])
        ibm_te_m = _compute_honest_metrics(y_te, te_p, va_thr)
        ibm_te_m["seed"] = int(seed)
        ibm_te_m["champion_model"] = champ_key
        per_seed_ibm.append(ibm_te_m)

        if float(res["candidates"][champ_key]["validation"]["pr_auc"]) > best_val_ap:
            best_val_ap = float(res["candidates"][champ_key]["validation"]["pr_auc"])
            best_candidate_info = res.get("artifact") or best_candidate_info

        # Baseline 1: Current synthetic-trained champion evaluated on identical test split
        synth_pred = _predict_with_detector(synth_det, X_te)
        if synth_pred is not None:
            cal_s_te, s_thr = synth_pred
            s_m = _compute_honest_metrics(y_te, cal_s_te, s_thr)
        else:
            s_m = {"pr_auc": 0.0, "roc_auc": 0.5, "precision_at_10": 0.0, "precision_at_25": 0.0, "recall_at_fpr_5pct": 0.0, "f1": 0.0, "ece": 0.0}
        s_m["seed"] = int(seed)
        per_seed_synth.append(s_m)

        # Baseline 2: Simple temporal rule baseline (threshold calibrated on validation)
        r_va_map = {str(i): float(rule_va[i]) for i in range(len(y_va))}
        r_thr = float(select_threshold_for_fpr(va_truth_idx, r_va_map, target_fpr=0.05))
        r_m = _compute_honest_metrics(y_te, rule_te, r_thr)
        r_m["seed"] = int(seed)
        per_seed_rules.append(r_m)

        # Baseline 3: Optional GNN-only (enabled cleanly once Task A hybrid GNN is available)
        if include_gnn:
            from ml.graph.gnn_model import train_and_evaluate_gnn

            gnn_arch = "hybrid_sage_gat"
            try:
                gnn_res = train_and_evaluate_gnn(
                    gnn_arch,
                    tr_df,
                    tr_truth,
                    va_df,
                    va_truth,
                    te_df,
                    te_truth,
                    tr_feat_df=X_tr,
                    va_feat_df=X_va,
                    te_feat_df=X_te,
                    seed=int(seed),
                    epochs=40,
                )
            except ValueError:
                gnn_res = train_and_evaluate_gnn(
                    "gat",
                    tr_df,
                    tr_truth,
                    va_df,
                    va_truth,
                    te_df,
                    te_truth,
                    tr_feat_df=X_tr,
                    va_feat_df=X_va,
                    te_feat_df=X_te,
                    seed=int(seed),
                    epochs=40,
                )
            cal_va_g = np.asarray([gnn_res["calibrated_val_probs"][a] for a in va_accs], dtype=float)
            cal_te_g = np.asarray([gnn_res["calibrated_test_probs"][a] for a in te_accs], dtype=float)
            # Tune validation threshold cleanly
            g_cal = fit_calibrator(cal_va_g, y_va, method="isotonic", seed=int(seed))
            g_va_cal = np.clip(g_cal.predict(cal_va_g), 0.0, 1.0)
            g_te_cal = np.clip(g_cal.predict(cal_te_g), 0.0, 1.0)
            g_va_map = {str(i): float(g_va_cal[i]) for i in range(len(y_va))}
            g_thr = float(select_threshold_for_fpr(va_truth_idx, g_va_map, target_fpr=0.05))
            g_m = _compute_honest_metrics(y_te, g_te_cal, g_thr)
            g_m["seed"] = int(seed)
            g_m["architecture"] = gnn_res["architecture"]
            per_seed_gnn.append(g_m)

    # Augment persisted candidate metadata with split windows & multi-seed benchmark summary
    if persist_candidate and candidate_dir and (candidate_dir / "champion_model_meta.json").exists():
        meta_path = candidate_dir / "champion_model_meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        meta["dataset_suitability"] = DATASET_SUITABILITY_ASSESSMENT["ibm_aml"]
        meta["training"]["split_dates"] = split_audit["windows"]
        meta["training"]["source_file"] = path.name
        meta["training"]["source_sha256"] = dataset_sha
        meta["training"]["class_imbalance_strategy"] = "class_weight_balanced_no_smote"
        meta["multi_seed_summary"] = {
            "seeds": list(seeds),
            "ibm_aml_retrained": _aggregate_seed_metrics(per_seed_ibm),
        }
        atomic_write_json(meta_path, meta)

    cross_domain = evaluate_cross_dataset_transfer(
        ibm_features_test=X_te,
        ibm_y_test=y_te,
        ibm_bundle_dir=candidate_dir if persist_candidate else None,
        seed=int(seeds[0]),
    )

    report = {
        "status": "COMPLETED",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset": {
            "filename": path.name,
            "sha256": dataset_sha,
            "rows_loaded": int(len(df)),
            "suitability": DATASET_SUITABILITY_ASSESSMENT,
        },
        "split_audit": split_audit,
        "class_imbalance_policy": "class_weight / scale_pos_weight (SMOTE avoided to prevent synthetic graph/entity leakage)",
        "seeds": list(seeds),
        "baselines_per_seed": {
            "ibm_aml_retrained": per_seed_ibm,
            "current_synthetic_champion": per_seed_synth,
            "simple_rule_baseline": per_seed_rules,
            **({"gnn_only": per_seed_gnn} if include_gnn else {}),
        },
        "baselines_summary": {
            "ibm_aml_retrained": _aggregate_seed_metrics(per_seed_ibm),
            "current_synthetic_champion": _aggregate_seed_metrics(per_seed_synth),
            "simple_rule_baseline": _aggregate_seed_metrics(per_seed_rules),
            **({"gnn_only": _aggregate_seed_metrics(per_seed_gnn)} if include_gnn else {}),
        },
        "cross_dataset_generalization": cross_domain,
        "candidate_artifact": best_candidate_info,
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="AEGIS Public IBM AML Retraining & Benchmark")
    parser.add_argument("--csv", type=str, default=None, help="Path to IBM AML CSV (e.g. data/HI-Small_Trans.csv)")
    parser.add_argument("--max-rows", type=int, default=250_000, help="Bounded row cap for laptop RAM safety")
    parser.add_argument("--seeds", nargs="+", type=int, default=list(DEFAULT_SEEDS))
    parser.add_argument("--include-gnn", action="store_true", help="Include GNN-only baseline in multi-seed comparison")
    parser.add_argument("--output", type=str, default=str(BENCHMARK_REPORT_PATH))
    parser.add_argument("--promote", action="store_true", help="Promote IBM AML candidate to active champion with backup")
    parser.add_argument("--rollback", action="store_true", help="Rollback champion to previous backup in ml/models/backups")
    parser.add_argument("--require-dataset", action="store_true", help="Exit nonzero if IBM AML CSV is missing")
    args = parser.parse_args()

    from ml.registry import promote_champion_candidate, rollback_champion

    if args.rollback:
        res = rollback_champion()
        print(json.dumps(res, indent=2))
        return 0 if res.get("status") == "ROLLED_BACK" else 1

    csv_target = Path(args.csv) if args.csv else discover_ibm_aml_dataset()
    if csv_target is None or not csv_target.exists():
        missing_report = {
            "status": "NOT_RUN_MISSING_LOCAL_DATASET",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "reason": "No local IBM AML CSV (HI-Small_Trans.csv / HI-Medium_Trans.csv) found under data/.",
            "suitability": DATASET_SUITABILITY_ASSESSMENT,
            "instruction": "Download HI-Small_Trans.csv or HI-Medium_Trans.csv into data/ and re-run.",
        }
        atomic_write_json(Path(args.output), missing_report)
        print(json.dumps(missing_report, indent=2))
        return 2 if args.require_dataset else 0

    report = run_ibm_aml_benchmark(
        csv_target,
        seeds=args.seeds,
        max_rows=args.max_rows,
        include_gnn=args.include_gnn,
        persist_candidate=True,
    )
    atomic_write_json(Path(args.output), report)
    if args.promote:
        promo = promote_champion_candidate(CANDIDATE_DIR)
        report["promotion"] = promo
    print(json.dumps({"status": report["status"], "baselines_summary": report["baselines_summary"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
