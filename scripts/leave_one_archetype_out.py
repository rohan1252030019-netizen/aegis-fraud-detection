"""Leave-one-archetype-out evaluation (Phase 2.2).

For each mule archetype, the training and validation windows exclude it. Only
the test window contains it. Models are fitted on train only, calibrated and
threshold-selected on validation only, and test is scored once per fold.

The final standard V3.1 test artifact is produced separately by
``scripts/evaluate_pipeline.py``. This script is the generalisation probe.

Usage:
    python scripts/leave_one_archetype_out.py
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from evaluate_pipeline import (  # noqa: E402
    _git_info,
    _split_hash,
    evaluate_aegis_signals,
    evaluate_method,
    fit_isolation_forest,
    fit_xgboost,
    pipeline_orchestrator,
    score_isolation_forest,
    score_xgboost,
)
from ml.behavioral.detector import BehavioralAnomalyDetector  # noqa: E402
from ml.evaluation.generator_v3_1 import (  # noqa: E402
    ALL_ARCHETYPES,
    SEEN_ARCHETYPES,
    generate_v31_dataset,
)
from ml.evaluation.metrics import (  # noqa: E402
    average_precision,
    bootstrap_intervals,
    prevalence_adjusted_precision,
    wilson_interval,
)
from ml.evaluation.signature_free import (  # noqa: E402
    fit_peer_model,
    signal_scores,
)
from ml.graph.engine import FinancialGraphEngine  # noqa: E402
from ml.graph.engine_v2 import VARIANTS, score_variants  # noqa: E402


GRAPH_VARIANTS = ("v1", "c1", "c2", "c3", "v2")
SIGNAL_NAMES = (
    "peer_deviation",
    "self_history_deviation",
    "counterparty_novelty",
    "balance_flow_shape",
)


def _parse_end_time(value: str | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def build_loao_fold(
    archetype: str,
    *,
    seed: int,
    accounts: int,
    mules: int,
    now: datetime,
    lookback_days: float = 7.0,
) -> dict[str, Any]:
    """Train and validation exclude ``archetype``; only test contains it.

    Calibration and threshold selection are part of the fitted pipeline, so the
    held-out archetype must not appear in validation either. Test is the genuine
    unseen-typology probe.
    """
    legit = accounts - mules
    splits = {
        "train": now - timedelta(days=21),
        "validation": now - timedelta(days=14),
        "test": now,
    }
    namespaces = {"train": "LOTR", "validation": "LOVA", "test": "LOTE"}
    seeds = {"train": seed + 11, "validation": seed + 12, "test": seed + 13}
    frames: dict[str, pd.DataFrame] = {}
    truths: dict[str, dict[str, bool]] = {}
    archetypes: dict[str, dict[str, str]] = {}
    unseen: dict[str, list[str]] = {}
    for name, end_time in splits.items():
        if name in {"train", "validation"}:
            allowed = [item for item in SEEN_ARCHETYPES if item != archetype]
            force = None
            heldout = None
        else:
            allowed = list(ALL_ARCHETYPES)
            force = archetype
            heldout = archetype
        df, truth, meta = generate_v31_dataset(
            num_legit=legit,
            num_mule=mules,
            seed=seeds[name],
            end_time=end_time,
            namespace=namespaces[name],
            lookback_days=lookback_days,
            archetypes=allowed,
            force_archetype=force,
            heldout_archetype=heldout,
        )
        frames[name] = df
        truths[name] = truth
        archetypes[name] = meta["archetypes"]
        unseen[name] = list(meta["unseen_accounts"])

    if not frames["train"]["timestamp"].max() < frames["validation"]["timestamp"].min():
        raise AssertionError("LOAO train/validation overlap")
    if not frames["validation"]["timestamp"].max() < frames["test"]["timestamp"].min():
        raise AssertionError("LOAO validation/test overlap")
    if not set(truths["train"]).isdisjoint(set(truths["validation"])):
        raise AssertionError("LOAO train/validation account overlap")
    if not set(truths["validation"]).isdisjoint(set(truths["test"])):
        raise AssertionError("LOAO validation/test account overlap")
    if unseen["train"]:
        raise AssertionError("held-out archetype leaked into LOAO train")
    return {
        "frames": frames,
        "truths": truths,
        "archetypes": archetypes,
        "unseen": unseen,
        "archetype": archetype,
        "seed": seed,
        "lookback_days": lookback_days,
    }


def _signal_map(signals: dict[str, dict[str, Any]], key: str) -> dict[str, float]:
    return {account: float(signals[account][key]) for account in signals}


def _fusion_with_graph(
    signals: dict[str, dict[str, Any]],
    graph_scores: dict[str, float],
    weight: float,
) -> dict[str, float]:
    other_weight = 1.0 - float(weight)
    return {
        account: round(
            float(weight) * float(graph_scores[account])
            + other_weight
            * (
                0.25 * float(row["temporal"])
                + 0.25 * float(row["behavioral"])
                + 0.10 * float(row["historical"])
                + 0.10 * float(row["contextual"])
            )
            / 0.70,
            3,
        )
        for account, row in signals.items()
    }


def learn_graph_weight(
    signals: dict[str, dict[str, Any]],
    graph_scores: dict[str, float],
    truth: dict[str, bool],
) -> float:
    """C4: pick the graph weight on the training window only."""
    grid = [round(step / 20.0, 2) for step in range(0, 13)]  # 0.00 .. 0.60
    best_weight = 0.0
    best_ap = -1.0
    for weight in grid:
        scores = _fusion_with_graph(signals, graph_scores, weight)
        ap = average_precision(truth, scores)
        if ap is not None and ap > best_ap:
            best_ap = ap
            best_weight = weight
    return best_weight


def _subset_for_archetype(
    truth: dict[str, bool],
    archetype_accounts: set[str],
) -> dict[str, bool]:
    """Held-out mules plus every legitimate account."""
    return {
        account: is_mule
        for account, is_mule in truth.items()
        if is_mule is False or account in archetype_accounts
    }


def archetype_metrics(
    truth: dict[str, bool],
    scores: dict[str, float],
    predictions: dict[str, bool],
    archetype_accounts: set[str],
    *,
    archetype: str,
    iterations: int,
    seed: int,
) -> dict[str, Any]:
    subset = _subset_for_archetype(truth, archetype_accounts)
    positives = len(archetype_accounts)
    ap = average_precision(subset, scores)
    tp = sum(1 for account in archetype_accounts if predictions.get(account, False))
    alerts = sum(1 for account in subset if predictions.get(account, False))
    precision = tp / alerts if alerts else 0.0
    recall = tp / positives if positives else 0.0
    precision_ci = wilson_interval(tp, alerts)
    recall_ci = wilson_interval(tp, positives)
    intervals = bootstrap_intervals(
        subset,
        {account: scores[account] for account in subset},
        preds={account: predictions.get(account, False) for account in subset},
        iterations=iterations,
        seed=seed,
    )
    return {
        "archetype": archetype,
        "positives": positives,
        "alerts": alerts,
        "tp": tp,
        "fp": alerts - tp,
        "precision": round(precision, 6),
        "precision_wilson_95": [round(precision_ci[0], 6), round(precision_ci[1], 6)],
        "recall": round(recall, 6),
        "recall_wilson_95": [round(recall_ci[0], 6), round(recall_ci[1], 6)],
        "AP": None if ap is None else round(ap, 6),
        "AP_ci": intervals.get("AP"),
    }


def _run_fold(
    archetype: str,
    *,
    seed: int,
    accounts: int,
    mules: int,
    now: datetime,
    bootstrap_iterations: int,
) -> dict[str, Any]:
    fold = build_loao_fold(
        archetype, seed=seed, accounts=accounts, mules=mules, now=now
    )
    frames = fold["frames"]
    truths = fold["truths"]
    print(f"\n=== LOAO fold: {archetype} ===")

    if_model, _ = fit_isolation_forest(frames["train"], truths["train"], seed=seed)
    xgb_model, _ = fit_xgboost(frames["train"], truths["train"], seed=seed)

    contexts = {
        name: pipeline_orchestrator.build_context(frames[name])
        for name in ("train", "validation", "test")
    }
    signals = {
        name: evaluate_aegis_signals(
            frames[name],
            truths[name],
            orchestrator=pipeline_orchestrator,
            context=contexts[name],
            progress=False,
        )["signals"]
        for name in ("train", "validation", "test")
    }

    refit = BehavioralAnomalyDetector()
    refit.fit_in_memory(frames["train"], dataset_name=f"loao_{archetype}_train")
    refit_scores = {
        name: {
            account: refit.assess_account(account, contexts[name].clean_df).behavioral_score
            for account in truths[name]
        }
        for name in ("validation", "test")
    }

    if_scores = {
        name: score_isolation_forest(if_model, frames[name], truths[name])[0]
        for name in ("validation", "test")
    }
    xgb_scores = {}
    if xgb_model is not None:
        xgb_scores = {
            name: score_xgboost(xgb_model, frames[name], truths[name])[0]
            for name in ("validation", "test")
        }

    graph_scores: dict[str, dict[str, dict[str, float]]] = {variant: {} for variant in GRAPH_VARIANTS}
    for name in ("train", "validation", "test"):
        per_variant = {
            account: score_variants(contexts[name].graph_context, account, GRAPH_VARIANTS)
            for account in truths[name]
        }
        for variant in GRAPH_VARIANTS:
            graph_scores[variant][name] = {
                account: float(per_variant[account][variant]["score"])
                for account in truths[name]
            }

    peer = fit_peer_model(frames["train"], truths["train"])
    signature_scores = {
        name: signal_scores(frames[name], truths[name], peer=peer)
        for name in ("train", "validation", "test")
    }

    methods: dict[str, Any] = {}
    specs: dict[str, dict[str, Any]] = {
        "Plain Isolation Forest": {
            "val_scores": if_scores["validation"],
            "test_scores": if_scores["test"],
        },
        "AEGIS Temporal": {
            "val_scores": _signal_map(signals["validation"], "temporal"),
            "test_scores": _signal_map(signals["test"], "temporal"),
        },
        "AEGIS Behavioral (deployed B4)": {
            "val_scores": _signal_map(signals["validation"], "behavioral"),
            "test_scores": _signal_map(signals["test"], "behavioral"),
        },
        "AEGIS Behavioral (train-window refit)": {
            "val_scores": refit_scores["validation"],
            "test_scores": refit_scores["test"],
        },
        "AEGIS Threat Memory": {
            "val_scores": _signal_map(signals["validation"], "historical"),
            "test_scores": _signal_map(signals["test"], "historical"),
        },
        "AEGIS Fusion (deployed, calibrated)": {
            "val_scores": _signal_map(signals["validation"], "fusion"),
            "test_scores": _signal_map(signals["test"], "fusion"),
        },
    }
    if xgb_model is not None:
        specs["XGBoost"] = {
            "val_scores": xgb_scores["validation"],
            "test_scores": xgb_scores["test"],
        }

    for variant in GRAPH_VARIANTS:
        label = f"Graph {variant} alone"
        specs[label] = {
            "val_scores": graph_scores[variant]["validation"],
            "test_scores": graph_scores[variant]["test"],
        }

    for signal in SIGNAL_NAMES:
        specs[f"Signal: {signal}"] = {
            "val_scores": signature_scores["validation"][signal],
            "test_scores": signature_scores["test"][signal],
        }

    for name, spec in specs.items():
        methods[name] = evaluate_method(
            name,
            val_scores=spec["val_scores"],
            test_scores=spec["test_scores"],
            val_truth=truths["validation"],
            test_truth=truths["test"],
            bootstrap_iterations=bootstrap_iterations,
            seed=seed,
        )

    # C4: graph weight learned on the training window for each variant.
    learned_weights: dict[str, float] = {}
    for variant in GRAPH_VARIANTS:
        weight = learn_graph_weight(
            signals["train"], graph_scores[variant]["train"], truths["train"]
        )
        learned_weights[variant] = weight
        val_fusion = _fusion_with_graph(
            signals["validation"], graph_scores[variant]["validation"], weight
        )
        test_fusion = _fusion_with_graph(
            signals["test"], graph_scores[variant]["test"], weight
        )
        label = f"Fusion with graph {variant} (weight learned on train)"
        methods[label] = evaluate_method(
            label,
            val_scores=val_fusion,
            test_scores=test_fusion,
            val_truth=truths["validation"],
            test_truth=truths["test"],
            bootstrap_iterations=bootstrap_iterations,
            seed=seed,
        )

    heldout_accounts = {
        account
        for account, is_mule in truths["test"].items()
        if is_mule and fold["archetypes"]["test"].get(account) == archetype
    }
    per_archetype: dict[str, Any] = {}
    for name, metrics in methods.items():
        per_archetype[name] = archetype_metrics(
            truths["test"],
            metrics["test_scores"],
            metrics["test_predictions"],
            heldout_accounts,
            archetype=archetype,
            iterations=bootstrap_iterations,
            seed=seed,
        )

    # Validation-only signal summary: AP and recall at a 1% budget across the
    # archetypes that are present in validation. The held-out archetype is not
    # there, so test remains the unseen probe.
    signal_validation: dict[str, Any] = {}
    validation_subset = dict(truths["validation"])
    for signal in SIGNAL_NAMES:
        scores = signature_scores["validation"][signal]
        ap = average_precision(validation_subset, scores)
        ranked = sorted(
            validation_subset, key=lambda account: (-float(scores[account]), account)
        )
        k = max(1, int(round(0.01 * len(validation_subset))))
        tp = sum(1 for account in ranked[:k] if validation_subset[account])
        positives = sum(1 for value in validation_subset.values() if value)
        signal_validation[signal] = {
            "AP": None if ap is None else round(ap, 6),
            "recall_at_1pct": round(tp / positives, 6) if positives else None,
            "alerts": k,
        }

    return {
        "archetype": archetype,
        "data_sha256": _split_hash(frames),
        "train_archetypes": sorted(set(fold["archetypes"]["train"].values())),
        "test_archetype_counts": {
            key: sum(1 for value in fold["archetypes"]["test"].values() if value == key)
            for key in sorted(set(fold["archetypes"]["test"].values()))
        },
        "heldout_test_accounts": len(heldout_accounts),
        "learned_graph_weights": learned_weights,
        "methods": {
            name: {
                "validation": {
                    "AP": metrics["validation"]["AP"],
                    "Recall": metrics["validation"]["Recall"],
                    "Alerts": metrics["validation"]["Alerts"],
                },
                "test": {
                    "AP": metrics["AP"],
                    "AP_ci": metrics["ci"]["AP"],
                    "Precision": metrics["Precision"],
                    "Recall": metrics["Recall"],
                    "Alerts": metrics["Alerts"],
                    "selected_k_test": metrics.get("selected_k_test"),
                },
                "heldout_archetype": per_archetype[name],
            }
            for name, metrics in methods.items()
        },
        "signal_validation": signal_validation,
        "signature_scores": signature_scores,
        "truths": truths,
        "graph_scores": {
            variant: {
                "validation": graph_scores[variant]["validation"],
                "test": graph_scores[variant]["test"],
            }
            for variant in GRAPH_VARIANTS
        },
    }


def _summarise(folds: dict[str, Any]) -> dict[str, Any]:
    method_names = sorted(
        {name for fold in folds.values() for name in fold["methods"]}
    )
    summary: dict[str, Any] = {}
    for name in method_names:
        rows = [
            fold["methods"].get(name, {}).get("heldout_archetype")
            for fold in folds.values()
            if name in fold["methods"]
        ]
        rows = [row for row in rows if row and row.get("AP") is not None]
        if not rows:
            continue
        aps = [row["AP"] for row in rows]
        recalls = [row["recall"] for row in rows]
        summary[name] = {
            "folds": len(rows),
            "mean_AP": round(float(np.mean(aps)), 6),
            "min_AP": round(float(np.min(aps)), 6),
            "max_AP": round(float(np.max(aps)), 6),
            "mean_recall": round(float(np.mean(recalls)), 6),
            "min_recall": round(float(np.min(recalls)), 6),
            "max_recall": round(float(np.max(recalls)), 6),
        }
    return summary


def _render(report: dict[str, Any]) -> str:
    lines = [
        "# Leave-One-Archetype-Out Evaluation (Phase 2.2)",
        "",
        f"**Generator:** `v3_1`  ",
        f"**Seed:** `{report['seed']}`  ",
        f"**Cohort:** {report['accounts']} accounts / {report['mules']} mules per window  ",
        "**Protocol:** For each archetype, train and validation exclude it; only test contains it.",
        "Models are fitted on train only, calibrated and threshold-selected on validation only.",
        "Test is scored once per fold. The test numbers are descriptive, not a selection signal.",
        "",
        "## Per-archetype test results (held-out archetype)",
        "",
        "| Method | " + " | ".join(f"{arch} AP / recall" for arch in report["folds"]) + " | Mean AP |",
        "| :--- | " + " | ".join("---:" for _ in report["folds"]) + " | ---: |",
    ]
    method_names = sorted(report["summary"])
    for name in method_names:
        cells = []
        for arch in report["folds"]:
            row = report["folds"][arch]["methods"].get(name, {}).get("heldout_archetype")
            if not row or row.get("AP") is None:
                cells.append("n/a")
            else:
                cells.append(f"{row['AP']:.3f} / {row['recall']:.3f}")
        lines.append(f"| {name} | " + " | ".join(cells) + f" | {report['summary'][name]['mean_AP']:.3f} |")
    lines.extend(
        [
            "",
            "## Learned graph fusion weight (train only)",
            "",
            "| Archetype | v1 | c1 | c2 | c3 | v2 |",
            "| :--- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for arch, fold in report["folds"].items():
        weights = fold["learned_graph_weights"]
        lines.append(
            f"| {arch} | "
            + " | ".join(f"{weights.get(variant, 0.0):.2f}" for variant in GRAPH_VARIANTS)
            + " |"
        )
    lines.extend(
        [
            "",
            "A weight of `0.00` means the train-only search did not improve the",
            "train ranking by adding the graph term. This is why the `Fusion with",
            "graph ...` rows can be identical: they reduce to the same fusion",
            "without a graph contribution.",
            "",
            "## Full test metrics by fold",
            "",
            "| Archetype | Method | AP (95% CI) | Precision | Recall | Alerts | Held-out AP | Held-out recall (95% CI) |",
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for arch, fold in report["folds"].items():
        for name in sorted(fold["methods"]):
            row = fold["methods"][name]
            test = row["test"]
            held = row["heldout_archetype"]
            ap_ci = test.get("AP_ci") or [None, None]
            lines.append(
                f"| {arch} | {name} | {test['AP']:.3f} [{ap_ci[0]}, {ap_ci[1]}] | "
                f"{test['Precision']:.3f} | {test['Recall']:.3f} | {test['Alerts']} | "
                f"{held['AP'] if held['AP'] is not None else 'n/a'} | "
                f"{held['recall']:.3f} [{held['recall_wilson_95'][0]:.3f}, {held['recall_wilson_95'][1]:.3f}] |"
            )
    lines.extend(
        [
            "",
            "## Signature-free signals (validation only, used for keep/drop)",
            "",
            "| Archetype | Signal | Validation AP | Recall at 1% | Alerts |",
            "| :--- | :--- | ---: | ---: | ---: |",
        ]
    )
    for arch, fold in report["folds"].items():
        for signal, row in fold["signal_validation"].items():
            lines.append(
                f"| {arch} | {signal} | {row['AP']:.3f} | {row['recall_at_1pct']:.3f} | {row['alerts']} |"
            )
    lines.extend(
        [
            "",
            "## Reading",
            "",
            "* A low held-out AP is the expected result for a signature-based detector on a",
            "  typology it was not trained on. It is a limitation, not a bug to hide.",
            "* Graph v2 variants are diagnostic; v1 remains the default and no claim wording",
            "  was changed.",
            "* Signal keep/drop is decided from the validation columns only. Test columns are",
            "  reported after the fact.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accounts", type=int, default=900)
    parser.add_argument("--mules", type=int, default=228)
    parser.add_argument("--seed", type=int, default=20260201)
    parser.add_argument("--end-time", default="2026-11-05T00:00:00+00:00")
    parser.add_argument("--bootstrap", type=int, default=300)
    parser.add_argument("--output", default="docs/evaluation/loao_results.json")
    parser.add_argument("--markdown", default="docs/evaluation/LOAO.md")
    parser.add_argument("--archetypes", nargs="*", default=None)
    args = parser.parse_args()

    now = _parse_end_time(args.end_time)
    selected = args.archetypes or list(ALL_ARCHETYPES)
    folds: dict[str, Any] = {}
    for archetype in selected:
        fold = _run_fold(
            archetype,
            seed=args.seed,
            accounts=args.accounts,
            mules=args.mules,
            now=now,
            bootstrap_iterations=args.bootstrap,
        )
        # Keep the artifact small: score maps are only needed for the summary
        # and per-archetype table, both already computed.
        fold.pop("signature_scores", None)
        fold.pop("truths", None)
        fold.pop("graph_scores", None)
        folds[archetype] = fold

    report = {
        "generator": "v3_1",
        "seed": args.seed,
        "accounts": args.accounts,
        "mules": args.mules,
        "end_time": now.isoformat(),
        "provenance": {"git": _git_info()},
        "folds": folds,
        "summary": _summarise(folds),
    }
    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    markdown = ROOT / args.markdown
    markdown.write_text(_render(report), encoding="utf-8")
    print(f"Wrote {output}")
    print(f"Wrote {markdown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
