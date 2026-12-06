"""AEGIS — Before/After V2.0 (52 features) vs V2.1 (76 features) Retrain & Comparison Benchmark.

Reuses the repository's chronological, entity-disjoint split pipeline, validation-fitted
calibration (Platt / Isotonic), and validation-tuned FPR threshold selection (NEVER
hardcoding 0.5). Compares held-out Test performance:
  - PR-AUC, ROC-AUC
  - Recall @ FPR <= 1% (or configurable --target-fpr)
  - FP per 1,000 legitimate accounts
  - Recall @ Precision >= 0.80, Precision@10, Brier, ECE
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import time
from typing import Any

import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss
import xgboost as xgb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from ml.evaluation.calibration import fit_calibrator  # noqa: E402
from ml.evaluation.generator_v4 import generate_v4_dataset  # noqa: E402
from ml.evaluation.metrics import select_threshold_for_fpr  # noqa: E402
from ml.evaluation.provenance import verify_temporal_entity_split  # noqa: E402
from ml.features.extractor_v2 import (  # noqa: E402
    FEATURE_NAMES_V2,
    FEATURE_NAMES_V2_1,
    FEATURE_NAMES_V2_2,
    FeatureExtractorV2,
    FeatureExtractorV21,
    FeatureExtractorV22,
)
from ml.fusion.engine_v2 import EvidenceFusionV2, LayerEvidenceInput  # noqa: E402
from ml.graph.intelligence_v2 import GraphIntelligenceV2  # noqa: E402
from ml.supervised.champion import _build_candidates, compute_full_metrics  # noqa: E402
from ml.temporal.engine import TemporalAnalysisEngine  # noqa: E402


def _inject_p0_telemetry_cases(
    df: pd.DataFrame,
    truth: dict[str, bool],
    *,
    end_time: datetime,
    seed: int,
    n_ato: int = 8,
    n_dormant_mule: int = 8,
    n_probe_spike: int = 6,
) -> tuple[pd.DataFrame, dict[str, bool]]:
    """Overlay optional P0 fraud typologies (ATO balance drain/geo, aged dormant mule, micro-probe)."""
    rng = np.random.default_rng(seed)
    extra_rows: list[dict[str, Any]] = []
    updated_truth = dict(truth)

    base_df = df.copy()
    if "location" not in base_df.columns:
        base_df["location"] = "Mumbai"
    if "channel" not in base_df.columns:
        base_df["channel"] = "MOBILE"
    if "account_balance" not in base_df.columns:
        base_df["account_balance"] = 120000.0
    if "ip_address" not in base_df.columns:
        base_df["ip_address"] = "100.64.0.10"

    # 1. ATO: legitimate history then impossible geo jump + new device + balance drain
    for i in range(n_ato):
        acc = f"P0_ATO_{seed}_{i}"
        updated_truth[acc] = True
        for d in range(3):
            ts = end_time - timedelta(days=5 - d, hours=int(rng.integers(1, 10)))
            extra_rows.append(
                {
                    "transaction_id": f"{acc}_BASE_{d}",
                    "sender_account_id": acc,
                    "receiver_account_id": f"LEGIT_MERC_{d}",
                    "amount": float(rng.uniform(400.0, 1200.0)),
                    "timestamp": ts.isoformat(),
                    "device_id": f"DEV_{acc}",
                    "ip_address": "100.64.5.12",
                    "location": "Mumbai",
                    "channel": "MOBILE",
                    "account_balance": 100000.0,
                }
            )
        extra_rows.append(
            {
                "transaction_id": f"{acc}_SWEEP",
                "sender_account_id": acc,
                "receiver_account_id": f"DROP_{seed}_{i}",
                "amount": 92000.0,
                "timestamp": (end_time - timedelta(minutes=15)).isoformat(),
                "device_id": f"ATK_DEV_{acc}",
                "ip_address": f"45.33.32.{10 + (i % 50)}",
                "location": "London",
                "channel": "NET_BANKING",
                "account_balance": 96000.0,
            }
        )

    # 2. Aged dormant-turned-mule (F5 windowed passthrough)
    for i in range(n_dormant_mule):
        acc = f"P0_DMULE_{seed}_{i}"
        updated_truth[acc] = True
        for d in range(6):
            ts = end_time - timedelta(days=6 - d, hours=3)
            extra_rows.append(
                {
                    "transaction_id": f"{acc}_H_IN_{d}",
                    "sender_account_id": f"PAYER_{d}",
                    "receiver_account_id": acc,
                    "amount": 8000.0,
                    "timestamp": ts.isoformat(),
                    "location": "Delhi",
                    "channel": "UPI",
                    "account_balance": 15000.0,
                }
            )
        in_amt = 60000.0
        extra_rows.append(
            {
                "transaction_id": f"{acc}_W_IN",
                "sender_account_id": f"VICTIM_{seed}_{i}",
                "receiver_account_id": acc,
                "amount": in_amt,
                "timestamp": (end_time - timedelta(hours=3)).isoformat(),
                "location": "Delhi",
                "channel": "NET_BANKING",
                "account_balance": 5000.0,
            }
        )
        extra_rows.append(
            {
                "transaction_id": f"{acc}_W_OUT",
                "sender_account_id": acc,
                "receiver_account_id": f"CASHOUT_{seed}_{i}",
                "amount": round(in_amt * 0.96, 2),
                "timestamp": (end_time - timedelta(hours=2)).isoformat(),
                "location": "Delhi",
                "channel": "NET_BANKING",
                "account_balance": 65000.0,
            }
        )

    # 3. Micro-probe -> large spike (F3)
    for i in range(n_probe_spike):
        acc = f"P0_PROBE_{seed}_{i}"
        updated_truth[acc] = True
        extra_rows.append(
            {
                "transaction_id": f"{acc}_P0",
                "sender_account_id": acc,
                "receiver_account_id": f"CARD_TEST_{i}",
                "amount": 12.0,
                "timestamp": (end_time - timedelta(minutes=35)).isoformat(),
                "location": "Bengaluru",
                "channel": "CARD",
                "account_balance": 80000.0,
            }
        )
        extra_rows.append(
            {
                "transaction_id": f"{acc}_SPIKE",
                "sender_account_id": acc,
                "receiver_account_id": f"CASH_MERC_{i}",
                "amount": 35000.0,
                "timestamp": (end_time - timedelta(minutes=10)).isoformat(),
                "location": "Bengaluru",
                "channel": "CARD",
                "account_balance": 79988.0,
            }
        )

    if extra_rows:
        base_df = pd.concat([base_df, pd.DataFrame(extra_rows)], ignore_index=True)
    return base_df, updated_truth


def _evaluate_feature_set(
    *,
    feature_names: tuple[str, ...],
    X_tr: pd.DataFrame,
    y_tr: np.ndarray,
    X_va: pd.DataFrame,
    y_va: np.ndarray,
    X_te: pd.DataFrame,
    y_te: np.ndarray,
    seed: int,
    target_fpr: float,
) -> dict[str, Any]:
    cols = list(feature_names)
    tr_arr = X_tr[cols].to_numpy(dtype=float)
    va_arr = X_va[cols].to_numpy(dtype=float)
    te_arr = X_te[cols].to_numpy(dtype=float)

    pos_cnt = int(np.sum(y_tr == 1))
    neg_cnt = int(len(y_tr) - pos_cnt)
    candidates = _build_candidates(seed, pos_cnt, neg_cnt)
    val_truth = {str(i): bool(y_va[i] == 1) for i in range(len(y_va))}

    results: dict[str, Any] = {}
    best_name = ""
    best_val_pr = -1.0

    for name, clf in candidates.items():
        if isinstance(clf, xgb.XGBClassifier):
            clf.fit(tr_arr, y_tr, eval_set=[(va_arr, y_va)], verbose=False)
        else:
            clf.fit(tr_arr, y_tr)

        raw_va = clf.predict_proba(va_arr)[:, 1]
        raw_te = clf.predict_proba(te_arr)[:, 1]

        platt = fit_calibrator(raw_va * 100.0, y_va, method="platt", seed=seed)
        iso = fit_calibrator(raw_va * 100.0, y_va, method="isotonic", seed=seed)
        p_va = platt.predict(raw_va * 100.0)
        i_va = iso.predict(raw_va * 100.0)
        if brier_score_loss(y_va, i_va) <= brier_score_loss(y_va, p_va):
            cal_va = i_va
            cal_te = iso.predict(raw_te * 100.0)
            cal_method = "isotonic"
        else:
            cal_va = p_va
            cal_te = platt.predict(raw_te * 100.0)
            cal_method = "platt"

        va_score_map = {str(i): float(cal_va[i]) for i in range(len(y_va))}
        thr = float(select_threshold_for_fpr(val_truth, va_score_map, target_fpr=target_fpr))

        val_m = compute_full_metrics(y_va, cal_va, thr)
        te_m = compute_full_metrics(y_te, cal_te, thr)
        cm = te_m["confusion_matrix"]
        legit_total = cm["tn"] + cm["fp"]
        fp_per_1k = round((cm["fp"] / legit_total) * 1000.0, 2) if legit_total > 0 else 0.0

        results[name] = {
            "calibrator": cal_method,
            "val_pr_auc": val_m["pr_auc"],
            "test_probs": [float(x) for x in cal_te],
            "test": {
                **te_m,
                "fp_per_1000_legit": fp_per_1k,
                "recall_at_target_fpr": te_m["recall"],
            },
        }
        if val_m["pr_auc"] > best_val_pr:
            best_val_pr = val_m["pr_auc"]
            best_name = name

    return {"champion": best_name, "models": results}


def _evaluate_fusion_abstention(
    te_df: pd.DataFrame,
    te_accs: list[str],
    y_te: np.ndarray,
    primary_probs: list[float],
    thr: float,
) -> dict[str, Any]:
    """Measure Fusion V2 abstention coverage vs accepted-slice error rate (never accuracy)."""
    temp_eng = TemporalAnalysisEngine()
    g2_eng = GraphIntelligenceV2()
    g2_ctx = g2_eng.build_context(te_df)
    fusion = EvidenceFusionV2()

    abstained = 0
    ood_abstained = 0
    accepted_fp = 0
    accepted_fn = 0
    accepted_total = 0

    for idx, acc in enumerate(te_accs):
        p_score = float(primary_probs[idx]) * 100.0
        t_ev = temp_eng.analyze_account(acc, te_df)
        g_ev = g2_eng.analyze_account(acc, te_df, v2_context=g2_ctx)
        supporting = [
            LayerEvidenceInput(
                layer_name="temporal_rules",
                score=t_ev.temporal_score,
                available=True,
                informative=t_ev.informative,
                confidence=0.85 if t_ev.informative else 0.40,
            ),
            LayerEvidenceInput(
                layer_name="graph_intelligence_v2",
                score=g_ev.graph_risk_score,
                available=True,
                informative=g_ev.topology_informative,
                confidence=0.88 if g_ev.topology_informative else 0.40,
            ),
        ]
        decision = fusion.fuse_with_supporting_intelligence(
            acc,
            primary_layer=LayerEvidenceInput(
                layer_name="champion_supervised_v2",
                score=p_score,
                available=True,
                informative=True,
                confidence=0.92,
            ),
            supporting_layers=supporting,
        )
        if decision.abstention_state == "ABSTAIN_HUMAN_REVIEW":
            abstained += 1
        else:
            accepted_total += 1
            pred = int(float(primary_probs[idx]) >= thr)
            if pred == 1 and int(y_te[idx]) == 0:
                accepted_fp += 1
            elif pred == 0 and int(y_te[idx]) == 1:
                accepted_fn += 1

        # OOD stress row: force the primary layer OOD flag and confirm the gate abstains.
        ood_decision = fusion.fuse_with_supporting_intelligence(
            acc,
            primary_layer=LayerEvidenceInput(
                layer_name="champion_supervised_v2",
                score=p_score,
                available=True,
                informative=True,
                confidence=0.92,
                ood_detected=True,
                ood_score=0.90,
            ),
            supporting_layers=supporting,
        )
        if ood_decision.abstention_state == "ABSTAIN_HUMAN_REVIEW":
            ood_abstained += 1

    n = max(1, len(te_accs))
    return {
        "total_test_accounts": len(te_accs),
        "scope": "in-distribution: primary layer not OOD and all supporting layers available",
        "ood_stress": {
            "primary_ood_detected": True,
            "ood_score": 0.90,
            "abstained_count": ood_abstained,
            "abstention_rate": round(ood_abstained / n, 4),
        },
        "abstained_count": abstained,
        "abstention_rate": round(abstained / n, 4),
        "accepted_count": accepted_total,
        "accepted_error_rate": round((accepted_fp + accepted_fn) / max(1, accepted_total), 4),
        "accepted_fp": accepted_fp,
        "accepted_fn": accepted_fn,
    }


def run_comparison(seed: int = 42, target_fpr: float = 0.01, include_p0_stress: bool = True) -> dict[str, Any]:
    t0 = time.monotonic()
    base_end = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)

    tr_df, tr_truth, _ = generate_v4_dataset(
        num_legit=220, num_mule=45, seed=seed, end_time=base_end - timedelta(days=14), namespace=f"TR_{seed}", lookback_days=6.5
    )
    va_df, va_truth, _ = generate_v4_dataset(
        num_legit=140, num_mule=30, seed=seed + 1000, end_time=base_end - timedelta(days=7), namespace=f"VA_{seed}", lookback_days=6.5
    )
    te_df, te_truth, _ = generate_v4_dataset(
        num_legit=160, num_mule=35, seed=seed + 2000, end_time=base_end, namespace=f"TE_{seed}", lookback_days=6.5
    )

    if include_p0_stress:
        tr_df, tr_truth = _inject_p0_telemetry_cases(tr_df, tr_truth, end_time=base_end - timedelta(days=14), seed=seed)
        va_df, va_truth = _inject_p0_telemetry_cases(va_df, va_truth, end_time=base_end - timedelta(days=7), seed=seed + 1000)
        te_df, te_truth = _inject_p0_telemetry_cases(te_df, te_truth, end_time=base_end, seed=seed + 2000)

    split_check = verify_temporal_entity_split(tr_df, va_df, te_df)
    if not split_check.get("valid", True):
        raise RuntimeError(f"Temporal split integrity check failed: {split_check}")
    if (set(tr_truth) & set(va_truth)) or (set(va_truth) & set(te_truth)) or (set(tr_truth) & set(te_truth)):
        raise RuntimeError("Account overlap detected across train/val/test truth sets")

    tr_accs = sorted(tr_truth)
    va_accs = sorted(va_truth)
    te_accs = sorted(te_truth)

    y_tr = np.array([int(tr_truth[a]) for a in tr_accs])
    y_va = np.array([int(va_truth[a]) for a in va_accs])
    y_te = np.array([int(te_truth[a]) for a in te_accs])

    # Extract V2.2 superset (includes V2 52 + V2.1 P0 + V2.2 P1/P2 features)
    X_tr_v22 = FeatureExtractorV22.extract_batch(tr_df, tr_accs, as_of=base_end - timedelta(days=14))
    X_va_v22 = FeatureExtractorV22.extract_batch(va_df, va_accs, as_of=base_end - timedelta(days=7))
    X_te_v22 = FeatureExtractorV22.extract_batch(te_df, te_accs, as_of=base_end)

    X_tr_v21 = FeatureExtractorV21.extract_batch(tr_df, tr_accs, as_of=base_end - timedelta(days=14))
    X_va_v21 = FeatureExtractorV21.extract_batch(va_df, va_accs, as_of=base_end - timedelta(days=7))
    X_te_v21 = FeatureExtractorV21.extract_batch(te_df, te_accs, as_of=base_end)

    X_tr_v20 = FeatureExtractorV2.extract_batch(tr_df, tr_accs, as_of=base_end - timedelta(days=14))
    X_va_v20 = FeatureExtractorV2.extract_batch(va_df, va_accs, as_of=base_end - timedelta(days=7))
    X_te_v20 = FeatureExtractorV2.extract_batch(te_df, te_accs, as_of=base_end)

    res_v20 = _evaluate_feature_set(
        feature_names=FEATURE_NAMES_V2,
        X_tr=X_tr_v20, y_tr=y_tr,
        X_va=X_va_v20, y_va=y_va,
        X_te=X_te_v20, y_te=y_te,
        seed=seed, target_fpr=target_fpr,
    )
    res_v21 = _evaluate_feature_set(
        feature_names=FEATURE_NAMES_V2_1,
        X_tr=X_tr_v21, y_tr=y_tr,
        X_va=X_va_v21, y_va=y_va,
        X_te=X_te_v21, y_te=y_te,
        seed=seed, target_fpr=target_fpr,
    )
    res_v22 = _evaluate_feature_set(
        feature_names=FEATURE_NAMES_V2_2,
        X_tr=X_tr_v22, y_tr=y_tr,
        X_va=X_va_v22, y_va=y_va,
        X_te=X_te_v22, y_te=y_te,
        seed=seed, target_fpr=target_fpr,
    )

    champ_v22_name = res_v22["champion"]
    abstention_stats = _evaluate_fusion_abstention(
        te_df,
        te_accs,
        y_te,
        res_v22["models"][champ_v22_name]["test_probs"],
        res_v22["models"][champ_v22_name]["test"]["threshold"],
    )
    # Drop bulky raw per-account test_probs arrays before JSON serialization
    for res_sec in (res_v20, res_v21, res_v22):
        for m_info in res_sec["models"].values():
            m_info.pop("test_probs", None)

    return {
        "seed": seed,
        "target_fpr": target_fpr,
        "include_p0_stress": include_p0_stress,
        "splits": {
            "train_accounts": len(tr_accs),
            "val_accounts": len(va_accs),
            "test_accounts": len(te_accs),
            "test_frauds": int(np.sum(y_te)),
        },
        "elapsed_sec": round(time.monotonic() - t0, 2),
        "v2_0_baseline_52": res_v20,
        "v2_1_p0_76": res_v21,
        "v2_2_full_103": res_v22,
        "fusion_abstention_v2": abstention_stats,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            f"Compare V2.0 ({len(FEATURE_NAMES_V2)} feats) vs "
            f"V2.1 ({len(FEATURE_NAMES_V2_1)} feats) with val-calibrated thresholds."
        )
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--target-fpr", type=float, default=0.01)
    parser.add_argument("--no-p0-stress", action="store_true", help="Run strictly on raw V4 generator without P0 telemetry overlay.")
    parser.add_argument("--save-json", type=Path, default=None)
    args = parser.parse_args()

    report = run_comparison(
        seed=args.seed,
        target_fpr=args.target_fpr,
        include_p0_stress=not args.no_p0_stress,
    )
    if args.save_json:
        args.save_json.parent.mkdir(parents=True, exist_ok=True)
        args.save_json.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"\nAEGIS V2.0 (52) vs V2.1 (76) vs V2.2 (103) Comparison | seed={args.seed} | target_fpr={args.target_fpr:.2%}")
    for label, section in (
        ("V2.0 (52 features)", report["v2_0_baseline_52"]),
        ("V2.1 (76 P0 feats)", report["v2_1_p0_76"]),
        ("V2.2 (103 full)", report["v2_2_full_103"]),
    ):
        champ = section["champion"]
        m = section["models"][champ]["test"]
        print(
            f"  {label:<20} champ={champ:<22} "
            f"PR-AUC={m['pr_auc']:.4f} ROC-AUC={m['roc_auc']:.4f} "
            f"Recall@FPR={m['recall_at_target_fpr']:.4f} FP/1k={m['fp_per_1000_legit']:.2f} "
            f"R@P80={m['recall_at_p80']:.4f} P@10={m['precision_at_10']:.4f} "
            f"ECE={m['ece']:.4f} Brier={m['brier']:.4f} thr={m['threshold']:.4f}"
        )
    ab = report["fusion_abstention_v2"]
    print(
        f"  Fusion V2 Abstention: abstained={ab['abstained_count']}/{ab['total_test_accounts']} "
        f"({ab['abstention_rate']:.2%}) | accepted_error_rate={ab['accepted_error_rate']:.4f} "
        f"(fp={ab['accepted_fp']}, fn={ab['accepted_fn']})"
    )
    ood = ab["ood_stress"]
    print(
        f"  Fusion V2 OOD Stress: abstained={ood['abstained_count']}/{ab['total_test_accounts']} "
        f"({ood['abstention_rate']:.2%}) | forced primary ood_score={ood['ood_score']:.2f}"
    )


if __name__ == "__main__":
    main()
