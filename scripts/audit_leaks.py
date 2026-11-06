"""Leak audit for the synthetic generator (Phase 2.2).

Runs the univariate audit on the train + validation windows only. It never
looks at the test window and never changes a detector. The output is evidence
for fixing the generator, not a performance result.

Usage:
    python scripts/audit_leaks.py --generator v3
    python scripts/audit_leaks.py --generator v3_1
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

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
    build_time_split,
    evaluate_aegis_signals,
    fit_isolation_forest,
    fit_xgboost,
    score_isolation_forest,
    score_xgboost,
)
from ml.evaluation.leak_audit import (  # noqa: E402
    constant_columns,
    feature_table,
    high_leak_features,
    summarize_engine_scores,
    univariate_auc,
)


def _parse_end_time(value: str | None) -> datetime:
    if value is None:
        return datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return parsed


def _engine_scores(frames, truths, seed: int) -> dict[str, dict[str, dict[str, float]]]:
    """Engine score maps on train and validation, all fitted on train only."""
    if_model, _ = fit_isolation_forest(frames["train"], truths["train"], seed=seed)
    xgb_model, _ = fit_xgboost(frames["train"], truths["train"], seed=seed)

    output: dict[str, dict[str, dict[str, float]]] = {"train": {}, "validation": {}}
    for window in ("train", "validation"):
        df = frames[window]
        truth = truths[window]
        context = None
        # evaluate_aegis_signals builds its own context when omitted; passing a
        # shared context is not needed for a single window here.
        signals = evaluate_aegis_signals(
            df, truth, context=context, progress=False
        )["signals"]
        output[window]["AEGIS Temporal"] = {a: signals[a]["temporal"] for a in truth}
        output[window]["AEGIS Behavioral"] = {a: signals[a]["behavioral"] for a in truth}
        output[window]["AEGIS Graph"] = {a: signals[a]["graph"] for a in truth}
        output[window]["AEGIS Threat Memory"] = {a: signals[a]["historical"] for a in truth}
        output[window]["AEGIS Fusion"] = {a: signals[a]["fusion"] for a in truth}

        output[window]["Plain Isolation Forest"] = score_isolation_forest(
            if_model, df, truth
        )[0]
        if xgb_model is not None:
            output[window]["XGBoost"] = score_xgboost(xgb_model, df, truth)[0]
    return output


def _render(report: dict) -> str:
    lines = [
        "# Generator Leak Audit (Phase 2.2)",
        "",
        f"**Generator:** `{report['generator']}`  ",
        f"**Data SHA-256:** `{report['provenance']['data_sha256']}`  ",
        f"**Audit windows:** train + validation only (test not scored)  ",
        f"**Seed:** `{report['seed']}`  ",
        "",
        "A feature with high univariate AUC means the synthetic label can be",
        "recovered from that one column. That is a generator tell, not detector",
        "generalisation. `strength = max(AUC, 1-AUC)` and `direction` shows which",
        "way the feature leans.",
        "",
        "## Features above 0.95",
        "",
    ]
    high = report["high_leak_features"]
    if not high:
        lines.append("None. No single feature crosses the 0.95 leak threshold on train + validation.")
    else:
        lines.append("| Feature | AUC | Strength | Direction | Why the generator leaks it |")
        lines.append("| :--- | ---: | ---: | :--- | :--- |")
        for row in high:
            lines.append(
                f"| `{row['feature']}` | {row['auc']:.4f} | {row['strength']:.4f} | "
                f"{row['direction']} | {row['explanation']} |"
            )
    lines.extend(
        [
            "",
            "## Constant and identifier-token columns",
            "",
            "A zero-variance column has no AUC, so it cannot appear in the ranked table above.",
            "Identifier tokens are reported explicitly here because a constant `1.0` means every",
            "account (or transaction, or device) id carries the label.",
            "",
            "| Feature | Constant value | ID-token feature | Leak | Note |",
            "| :--- | ---: | :---: | :---: | :--- |",
        ]
    )
    if not report["constant_features"]:
        lines.append("| _none_ | — | — | — | No zero-variance columns were found. |")
    else:
        for row in report["constant_features"]:
            lines.append(
                f"| `{row['feature']}` | {row['value']:.4f} | "
                f"{'yes' if row['id_token_feature'] else 'no'} | "
                f"{'**LEAK**' if row['leak'] else 'no'} | {row['note']} |"
            )
    lines.extend(
        [
            "",
            "## All features, strongest first",
            "",
            "| Feature | AUC | Strength | Direction |",
            "| :--- | ---: | ---: | :--- |",
        ]
    )
    for row in report["feature_ranking"]:
        lines.append(
            f"| `{row['feature']}` | {row['auc']:.4f} | {row['strength']:.4f} | {row['direction']} |"
        )
    lines.extend(
        [
            "",
            "## Engine scores (fitted on train only)",
            "",
            "| Score | Train AUC | Validation AUC | Note |",
            "| :--- | ---: | ---: | :--- |",
        ]
    )
    for name, row in report["engine_scores"].items():
        train_auc = row["train"]["auc"]
        val_auc = row["validation"]["auc"]
        lines.append(
            f"| {name} | {train_auc if train_auc is not None else 'n/a'} | "
            f"{val_auc if val_auc is not None else 'n/a'} | {row['explanation']} |"
        )
    lines.extend(
        [
            "",
            "## How to read this",
            "",
            "* An ID token or a fixed transaction count is a hard leak: remove it, do not model around it.",
            "* An amount or timing distribution is a soft leak: widen and overlap the distributions.",
            "* A supervised XGBoost score near 1.0 on validation is expected when the generator has",
            "  archetype-specific feature shapes; it is an upper bound, not a deployable detector.",
            "* No test-window number appears in this audit and no detector was tuned on it.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generator", default="v3", choices=["v3", "v3_1"])
    parser.add_argument("--accounts", type=int, default=900)
    parser.add_argument("--mules", type=int, default=228)
    parser.add_argument("--seed", type=int, default=20260201)
    parser.add_argument("--end-time", default="2026-11-05T00:00:00+00:00")
    parser.add_argument("--output", default="docs/evaluation/leak_audit.json")
    parser.add_argument("--markdown", default="docs/evaluation/LEAK_AUDIT.md")
    args = parser.parse_args()

    split = build_time_split(
        seed=args.seed,
        accounts=args.accounts,
        mules=args.mules,
        now=_parse_end_time(args.end_time),
        generator=args.generator,
    )
    frames = split["frames"]
    truths = split["truths"]

    combined_df = pd.concat([frames["train"], frames["validation"]], ignore_index=True)
    combined_truth = {**truths["train"], **truths["validation"]}
    table = feature_table(combined_df, combined_truth)
    aucs = univariate_auc(table)
    ranking = sorted(
        (
            {"feature": name, **values}
            for name, values in aucs.items()
        ),
        key=lambda row: (-row["strength"], row["feature"]),
    )
    high = high_leak_features(aucs)
    constants = constant_columns(table)
    id_leaks = [row for row in constants if row["leak"]]

    engines = _engine_scores(frames, truths, args.seed)
    engine_rows: dict[str, dict] = {}
    for name in sorted({**engines["train"], **engines["validation"]}):
        train_row = summarize_engine_scores(
            {name: engines["train"][name]}, truths["train"]
        )[name]
        val_row = summarize_engine_scores(
            {name: engines["validation"][name]}, truths["validation"]
        )[name]
        engine_rows[name] = {
            "train": train_row,
            "validation": val_row,
            "explanation": train_row.get("explanation", ""),
        }

    report = {
        "generator": args.generator,
        "seed": args.seed,
        "accounts": args.accounts,
        "mules": args.mules,
        "audit_windows": ["train", "validation"],
        "provenance": {
            "generated_at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z"),
            "git": _git_info(),
            "data_sha256": _split_hash(frames),
        },
        "feature_auc": aucs,
        "feature_ranking": ranking,
        "high_leak_features": high,
        "constant_features": constants,
        "id_token_leaks": id_leaks,
        "engine_scores": engine_rows,
        "notes": [
            "The audit uses train + validation only; the test window is not scored.",
            "High AUC is a generator tell, not evidence of real-world detection.",
            "XGBoost is a supervised upper bound fitted on generated labels.",
        ],
    }

    output = ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    markdown = ROOT / args.markdown
    markdown.write_text(_render(report), encoding="utf-8")
    print(f"Wrote {output}")
    print(f"Wrote {markdown}")
    print(f"High-leak features: {len(high)}")
    for row in high[:10]:
        print(f"  {row['feature']}: strength={row['strength']:.4f} ({row['direction']})")
    if id_leaks:
        print(f"Constant identifier-token leaks: {len(id_leaks)}")
        for row in id_leaks:
            print(f"  {row['feature']} = {row['value']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
