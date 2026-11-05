"""Phase 2.1d: train-window refit with an explicit, non-promoting registry entry.

What this script does
---------------------
1. Builds the V3 train/validation/test split.
2. Fits the behavioural Isolation Forest on the **train window only** and writes
   it to a candidate directory (never to the deployed ``ml/models`` root).
3. Recomputes the fixed-weight fusion with the refitted behavioural score on the
   **validation window only** and records a fusion spec.
4. Writes a meta JSON with the data hash, seed, parameters, validation metrics,
   git commit and SHA-256 of every artifact.
5. Compares deployed versus refit on validation only. It does not promote.

Promotion is a separate, explicit operator action. This script never copies a
candidate over the deployed artifact and never changes a threshold.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from ml.behavioral.detector import BehavioralAnomalyDetector, BEHAVIORAL_FEATURES  # noqa: E402
from ml.evaluation.metrics import (  # noqa: E402
    alert_budget_metrics,
    average_precision,
    precision_at_recall,
    recall_at_precision,
    wilson_interval,
)
from ml.model_store import atomic_write_json, load_manifest, sha256_file  # noqa: E402
from evaluate_pipeline import (  # noqa: E402
    _dataframe_sha256,
    _git_info,
    build_time_split,
    evaluate_aegis_signals,
    machine_spec,
    pipeline_orchestrator,
)


FUSION_WEIGHTS = {
    "temporal": 0.25,
    "behavioral": 0.25,
    "graph": 0.30,
    "historical": 0.10,
    "contextual": 0.10,
}
DEFAULT_SEED = 20260201
DEFAULT_OUTPUT = ROOT / "ml" / "models" / "candidates" / "v3_train_refit"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _validation_summary(truth: Mapping[str, bool], scores: Mapping[str, float]) -> dict[str, Any]:
    """Ranking metrics on validation only; no threshold is selected here."""
    return {
        "n": len(truth),
        "positives": int(sum(1 for value in truth.values() if value)),
        "AP": round(float(average_precision(truth, scores)), 6),
        "precision_at_recall": {
            f"{target:.0%}": precision_at_recall(truth, scores, target)
            for target in (0.50, 0.80)
        },
        "recall_at_precision": {
            f"{target:.0%}": recall_at_precision(truth, scores, target)
            for target in (0.90, 0.95, 0.99)
        },
        "alert_budget_metrics": {
            f"{budget:.0%}": alert_budget_metrics(truth, scores, budget)
            for budget in (0.25, 0.05, 0.01)
        },
    }


def _fusion_scores(signals: Mapping[str, Mapping[str, Any]], behavioral: Mapping[str, float]) -> dict[str, float]:
    return {
        account: round(
            FUSION_WEIGHTS["temporal"] * float(signals[account]["temporal"])
            + FUSION_WEIGHTS["behavioral"] * float(behavioral[account])
            + FUSION_WEIGHTS["graph"] * float(signals[account]["graph"])
            + FUSION_WEIGHTS["historical"] * float(signals[account]["historical"])
            + FUSION_WEIGHTS["contextual"] * float(signals[account]["contextual"]),
            2,
        )
        for account in signals
    }


def _metric_delta(deployed: float | None, refit: float | None) -> float | None:
    if deployed is None or refit is None:
        return None
    return round(float(refit - deployed), 6)


def _signal_map(signals: Mapping[str, Mapping[str, Any]], key: str) -> dict[str, float]:
    return {account: float(signals[account][key]) for account in signals}


def _fmt_value(value: float | None, digits: int = 4) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def _fmt_point(entry: Mapping[str, Any], key: str) -> str:
    value = entry.get(key)
    if value is None:
        return "n/a"
    return f"{value:.4f} (n={entry.get('alerts', 0)})"


def _render_report(payload: dict[str, Any]) -> str:
    comparison = payload["validation_comparison"]
    lines = [
        "# Train-Window Refit Comparison (Phase 2.1d)",
        "",
        f"Generated: {payload['created_at']}  ",
        f"Seed: `{payload['seed']}`  ",
        f"Train data SHA-256: `{payload['data_sha256']}`  ",
        f"Git commit: `{payload['git'].get('commit')}`  ",
        f"Candidate directory: `{payload['candidate_directory']}`",
        "",
        "> Validation-only comparison. Nothing here is a test-window result, and no",
        "> candidate was promoted. Promotion is a separate explicit operator action.",
        "",
        "## Behavioural model",
        "",
        "| Model | Validation AP | P@R50 | R@P90 | 1% budget precision (alerts; Wilson) |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for label, row in (
        ("Deployed", comparison["behavioral"]["deployed"]),
        ("Train-window refit", comparison["behavioral"]["refit"]),
    ):
        p50 = row["precision_at_recall"]["50%"]
        r90 = row["recall_at_precision"]["90%"]
        budget = row["alert_budget_metrics"]["1%"]
        lines.append(
            f"| {label} | {row['AP']:.4f} | {_fmt_point(p50, 'precision')} | "
            f"{_fmt_point(r90, 'recall')} | "
            f"{_fmt_value(budget['precision'])} (n={budget['alerts']}; "
            f"{_fmt_value(budget['precision_wilson_95'][0], 3)}-"
            f"{_fmt_value(budget['precision_wilson_95'][1], 3)}) |"
        )
    lines += [
        "",
        f"Behavioural AP delta (refit minus deployed): {comparison['behavioral']['ap_delta']}",
        "",
        "## Fusion",
        "",
        "| Model | Validation AP | P@R50 | R@P90 | 1% budget precision (alerts; Wilson) |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for label, row in (
        ("Deployed", comparison["fusion"]["deployed"]),
        ("Train-window refit", comparison["fusion"]["refit"]),
    ):
        p50 = row["precision_at_recall"]["50%"]
        r90 = row["recall_at_precision"]["90%"]
        budget = row["alert_budget_metrics"]["1%"]
        lines.append(
            f"| {label} | {row['AP']:.4f} | {_fmt_point(p50, 'precision')} | "
            f"{_fmt_point(r90, 'recall')} | "
            f"{_fmt_value(budget['precision'])} (n={budget['alerts']}; "
            f"{_fmt_value(budget['precision_wilson_95'][0], 3)}-"
            f"{_fmt_value(budget['precision_wilson_95'][1], 3)}) |"
        )
    lines += [
        "",
        f"Fusion AP delta (refit minus deployed): {comparison['fusion']['ap_delta']}",
        "",
        "## Registry entry",
        "",
        f"* Behavioural artifact: `{payload['artifacts']['behavioral_model']['path']}`",
        f"* Behavioural SHA-256: `{payload['artifacts']['behavioral_model']['sha256']}`",
        f"* Fusion spec: `{payload['artifacts']['fusion_spec']['path']}`",
        f"* Fusion spec SHA-256: `{payload['artifacts']['fusion_spec']['sha256']}`",
        f"* Meta: `{payload['artifacts']['meta']['path']}`",
        f"* Meta SHA-256 (sidecar): `{payload['artifacts']['meta']['sha256_sidecar']}`",
        "",
        "**Promotion status:** `not promoted`.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--accounts", type=int, default=900)
    parser.add_argument("--mules", type=int, default=228)
    parser.add_argument("--end-time", type=str, default=None)
    parser.add_argument("--output-dir", type=str, default=str(DEFAULT_OUTPUT))
    parser.add_argument("--report", type=str, default=str(ROOT / "docs" / "evaluation" / "RETRAIN_COMPARISON.md"))
    parser.add_argument("--force", action="store_true", help="Replace an existing candidate directory.")
    args = parser.parse_args()

    output_dir = Path(args.output_dir).resolve()
    if output_dir.exists() and any(output_dir.iterdir()) and not args.force:
        raise SystemExit(
            f"{output_dir} is not empty; pass --force to replace this candidate directory. "
            "Deployed artifacts are never touched by this script."
        )
    if output_dir.exists() and args.force:
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    end_time = None
    if args.end_time:
        end_time = datetime.fromisoformat(args.end_time.replace("Z", "+00:00"))
        if end_time.tzinfo is None:
            end_time = end_time.replace(tzinfo=timezone.utc)
    split = build_time_split(
        seed=args.seed,
        accounts=args.accounts,
        mules=args.mules,
        now=end_time,
        generator="v3",
    )
    train_df = split["frames"]["train"]
    validation_df = split["frames"]["validation"]
    validation_truth = split["truths"]["validation"]

    print("[1/3] Fitting the candidate behavioural model on the train window only...")
    refit = BehavioralAnomalyDetector(model_dir=str(output_dir))
    fit_result = refit.train(train_df, dataset_name="phase2_1d_train_window_v3")
    if fit_result.get("status") != "TRAINED":
        raise SystemExit(f"candidate fit failed: {fit_result}")

    print("[2/3] Scoring the validation window with deployed and refit models...")
    val_context = pipeline_orchestrator.build_context(validation_df)
    deployed = BehavioralAnomalyDetector()
    deployed_scores = {
        account: deployed.assess_account(account, val_context.clean_df).behavioral_score
        for account in validation_truth
    }
    refit_scores = {
        account: refit.assess_account(account, val_context.clean_df).behavioral_score
        for account in validation_truth
    }
    val_signals = evaluate_aegis_signals(
        validation_df,
        validation_truth,
        context=val_context,
        progress=False,
    )["signals"]
    deployed_fusion = _signal_map(val_signals, "fusion")
    refit_fusion = _fusion_scores(val_signals, refit_scores)

    behavioral_deployed = _validation_summary(validation_truth, deployed_scores)
    behavioral_refit = _validation_summary(validation_truth, refit_scores)
    fusion_deployed = _validation_summary(validation_truth, deployed_fusion)
    fusion_refit = _validation_summary(validation_truth, refit_fusion)

    comparison = {
        "window": "validation",
        "behavioral": {
            "deployed": behavioral_deployed,
            "refit": behavioral_refit,
            "ap_delta": _metric_delta(behavioral_deployed["AP"], behavioral_refit["AP"]),
        },
        "fusion": {
            "deployed": fusion_deployed,
            "refit": fusion_refit,
            "ap_delta": _metric_delta(fusion_deployed["AP"], fusion_refit["AP"]),
        },
        "note": "Validation only. No test window was read by this script.",
    }

    print("[3/3] Writing candidate registry entry and meta...")
    data_sha256 = _dataframe_sha256(train_df)
    git = _git_info()
    behavioural_sha = sha256_file(refit.model_path)
    fusion_payload = {
        "name": "AEGIS weighted evidence fusion",
        "type": "fixed_weight_formula",
        "weights": FUSION_WEIGHTS,
        "learned_parameters": False,
        "fit_window": "train",
        "data_sha256": data_sha256,
        "seed": args.seed,
        "validation_metrics": fusion_refit,
        "created_at": _utc_now(),
    }
    fusion_path = output_dir / "fusion_spec.json"
    atomic_write_json(fusion_path, fusion_payload)
    fusion_sha = sha256_file(fusion_path)

    meta_payload = {
        "candidate": "v3_train_refit",
        "candidate_directory": str(output_dir),
        "created_at": _utc_now(),
        "promoted": False,
        "promotion_status": "not promoted",
        "seed": args.seed,
        "data_sha256": data_sha256,
        "git": git,
        "machine": machine_spec(),
        "split": {
            "generator": split.get("generator"),
            "accounts": split.get("accounts"),
            "mules": split.get("mules"),
            "train_accounts": len(split["truths"]["train"]),
            "validation_accounts": len(validation_truth),
            "unseen_archetype": split.get("unseen_archetype"),
        },
        "params": {
            "behavioral": {
                "model": "IsolationForest",
                "features": BEHAVIORAL_FEATURES,
                "n_estimators": 100,
                "contamination": 0.15,
                "random_state": 42,
                "n_jobs": -1,
            },
            "fusion": FUSION_WEIGHTS,
        },
        "validation_comparison": comparison,
        "artifacts": {
            "behavioral_model": {
                "path": str(refit.model_path),
                "sha256": behavioural_sha,
            },
            "behavioral_manifest": {
                "path": str(refit.meta_path),
                "sha256": sha256_file(refit.meta_path),
            },
            "fusion_spec": {"path": str(fusion_path), "sha256": fusion_sha},
        },
        "note": (
            "No artifact was copied to the deployed model directory. Promotion is a "
            "separate explicit operation and requires operator approval."
        ),
    }
    meta_path = output_dir / "retrain_meta.json"
    atomic_write_json(meta_path, meta_payload)
    meta_payload["artifacts"]["meta"] = {
        "path": str(meta_path),
        "note": "Hash is written to retrain_meta.json.sha256 after this file is final.",
    }

    # Keep the behavioural manifest truthful about the extra provenance.
    manifest = load_manifest(refit.meta_path)
    manifest["candidate"] = True
    manifest["promoted"] = False
    manifest["data_sha256"] = data_sha256
    manifest["seed"] = args.seed
    manifest["git_commit"] = git.get("commit")
    manifest["validation_metrics"] = behavioral_refit
    manifest["sha256"] = behavioural_sha
    atomic_write_json(refit.meta_path, manifest)
    # Re-hash the manifest after augmentation for the final meta file.
    meta_payload["artifacts"]["behavioral_manifest"]["sha256"] = sha256_file(
        refit.meta_path
    )
    atomic_write_json(meta_path, meta_payload)
    meta_sha = sha256_file(meta_path)
    (output_dir / "retrain_meta.json.sha256").write_text(meta_sha + "\n", encoding="utf-8")
    meta_payload["artifacts"]["meta"]["sha256_sidecar"] = meta_sha

    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(_render_report(meta_payload), encoding="utf-8")

    print(json.dumps({
        "candidate_directory": str(output_dir),
        "behavioral_ap_deployed": behavioral_deployed["AP"],
        "behavioral_ap_refit": behavioral_refit["AP"],
        "fusion_ap_deployed": fusion_deployed["AP"],
        "fusion_ap_refit": fusion_refit["AP"],
        "promoted": False,
        "report": str(report_path),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
