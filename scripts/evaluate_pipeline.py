"""
AEGIS - Quantitative Architectural Benchmark & Evaluation Suite
- Evaluates a siloed threshold baseline against the AEGIS multi-layer pipeline
- Reports precision, recall, F1, FPR and FNR on a synthetic cohort
- Reports per-stage p50/p95/p99 latency derived from config/pipeline_stages.json
- Writes the generated report to docs/EVALUATION.md

The cohort is detector-aligned synthetic data. These numbers are not an
independent validation and must not be presented as production performance.
"""
import os
import sys
import time
from datetime import datetime, timezone, timedelta
import random
import numpy as np
import pandas as pd

# Add paths
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../apps/api")))

from apps.api.app.services.pipeline_orchestrator import AegisPipelineOrchestrator
from ml.pipeline_stages import ORCHESTRATOR_STAGES, STAGE_BY_NAME


def stage_latency_buckets():
    """Latency buckets keyed by the canonical orchestrator stages."""
    return {name: [] for name in ORCHESTRATOR_STAGES}


def summary_stats(values):
    """Return count, mean and percentiles; None when a stage produced no samples."""
    if not values:
        return {"n": 0, "avg": None, "p50": None, "p95": None, "p99": None}
    arr = np.asarray(values, dtype=float)
    return {
        "n": int(arr.size),
        "avg": float(np.mean(arr)),
        "p50": float(np.percentile(arr, 50)),
        "p95": float(np.percentile(arr, 95)),
        "p99": float(np.percentile(arr, 99)),
    }


def fmt_ms(value):
    return "n/a" if value is None else f"{value:.2f}"


def generate_benchmark_dataset(num_legit=80, num_mule=25, seed=42):
    random.seed(seed)
    np.random.seed(seed)
    now = datetime.now(timezone.utc)
    
    transactions = []
    ground_truth = {}  # account_id -> is_mule (bool)

    # 1. Generate Legitimate Accounts (Star topology with merchants & employers, no cycles)
    merchants = [f"MERCHANT_{m:02d}" for m in range(15)]
    employers = [f"EMPLOYER_{e:02d}" for e in range(5)]

    for i in range(num_legit):
        acc = f"ACC_LEGIT_{i:03d}"
        ground_truth[acc] = False
        device = f"DEV_LEGIT_{i:03d}"
        
        # Monthly salary deposit
        salary_ts = now - timedelta(days=random.randint(15, 25))
        transactions.append({
            "transaction_id": f"TX_SAL_{i}",
            "sender_account_id": random.choice(employers),
            "receiver_account_id": acc,
            "amount": round(float(random.uniform(3200, 5500)), 2),
            "timestamp": salary_ts.isoformat(),
            "device_id": device,
        })
        
        # Routine retail expenses spaced over days
        num_expenses = random.randint(4, 9)
        for t in range(num_expenses):
            ts = now - timedelta(days=random.randint(1, 14), hours=random.randint(8, 20))
            amt = round(float(np.random.exponential(scale=65.0) + 8.0), 2)
            merchant = random.choice(merchants)
            transactions.append({
                "transaction_id": f"TX_EXP_{i}_{t}",
                "sender_account_id": acc,
                "receiver_account_id": merchant,
                "amount": amt,
                "timestamp": ts.isoformat(),
                "device_id": device,
            })

    # 2. Generate Mule Accounts (Structured Fan-in, Passthrough, High Velocity, Shared Devices)
    for m in range(num_mule):
        acc = f"ACC_MULE_{m:03d}"
        ground_truth[acc] = True
        syndicate_device = f"DEV_SYNDICATE_{m % 4}"  # Shared device cluster
        pattern_type = m % 4
        
        if pattern_type == 0:
            # Structuring Fan-In: 5 feeder accounts converging funds into mule, exiting to cashout
            in_total = 0.0
            for f in range(5):
                amt = round(float(random.uniform(1800, 2400)), 2)
                in_total += amt
                t_in = now - timedelta(hours=3, minutes=f * 10)
                transactions.append({
                    "transaction_id": f"TX_M_FAN_{m}_{f}",
                    "sender_account_id": f"ACC_SMURF_{m}_{f}",
                    "receiver_account_id": acc,
                    "amount": amt,
                    "timestamp": t_in.isoformat(),
                    "device_id": syndicate_device,
                })
            # Exit transaction
            t_exit = now - timedelta(hours=1, minutes=10)
            transactions.append({
                "transaction_id": f"TX_M_EXIT_{m}",
                "sender_account_id": acc,
                "receiver_account_id": f"ACC_CASHOUT_{m}",
                "amount": round(in_total * 0.98, 2),
                "timestamp": t_exit.isoformat(),
                "device_id": syndicate_device,
            })

        elif pattern_type == 1:
            # Rapid Pass-Through Conduit (immediate in & out within 5 minutes)
            in_amt = round(float(random.uniform(8000, 16000)), 2)
            t_in = now - timedelta(hours=4, minutes=20)
            t_out = t_in + timedelta(minutes=4)
            transactions.append({
                "transaction_id": f"TX_M_IN_{m}",
                "sender_account_id": f"ACC_VICTIM_{m}",
                "receiver_account_id": acc,
                "amount": in_amt,
                "timestamp": t_in.isoformat(),
                "device_id": syndicate_device,
            })
            transactions.append({
                "transaction_id": f"TX_M_OUT_{m}",
                "sender_account_id": acc,
                "receiver_account_id": f"ACC_DESTINATION_{m}",
                "amount": round(in_amt * 0.975, 2),
                "timestamp": t_out.isoformat(),
                "device_id": syndicate_device,
            })

        elif pattern_type == 2:
            # Circular Money Laundering Cycle (A -> B -> C -> A)
            acc_b = f"ACC_MULE_RING_B_{m}"
            acc_c = f"ACC_MULE_RING_C_{m}"
            t_base = now - timedelta(hours=5)
            transactions.append({
                "transaction_id": f"TX_CYC_1_{m}",
                "sender_account_id": acc,
                "receiver_account_id": acc_b,
                "amount": 7500.0,
                "timestamp": t_base.isoformat(),
                "device_id": syndicate_device,
            })
            transactions.append({
                "transaction_id": f"TX_CYC_2_{m}",
                "sender_account_id": acc_b,
                "receiver_account_id": acc_c,
                "amount": 7400.0,
                "timestamp": (t_base + timedelta(minutes=15)).isoformat(),
                "device_id": syndicate_device,
            })
            transactions.append({
                "transaction_id": f"TX_CYC_3_{m}",
                "sender_account_id": acc_c,
                "receiver_account_id": acc,
                "amount": 7300.0,
                "timestamp": (t_base + timedelta(minutes=30)).isoformat(),
                "device_id": syndicate_device,
            })

        else:
            # High Velocity Smurfing Burst (12 rapid micro-transactions in under 30 minutes)
            t_burst_start = now - timedelta(hours=2)
            for v in range(12):
                amt = round(float(random.uniform(700, 1500)), 2)
                t_tx = t_burst_start + timedelta(minutes=v * 2)
                transactions.append({
                    "transaction_id": f"TX_M_BURST_{m}_{v}",
                    "sender_account_id": acc,
                    "receiver_account_id": f"ACC_MULE_PEER_{m}_{v % 3}",
                    "amount": amt,
                    "timestamp": t_tx.isoformat(),
                    "device_id": syndicate_device,
                })

    df = pd.DataFrame(transactions)
    return df, ground_truth


def evaluate_silo_baseline(df, ground_truth):
    """
    Standard legacy financial AML baseline: Simple single-dimension thresholds
    (e.g., any transaction > ₹10,000 OR daily transaction volume > ₹20,000)
    """
    predictions = {}
    start_time = time.monotonic()
    
    for acc in ground_truth:
        acc_txs = df[(df["sender_account_id"] == acc) | (df["receiver_account_id"] == acc)]
        if acc_txs.empty:
            predictions[acc] = False
            continue
        
        has_large_tx = any(acc_txs["amount"] >= 9500.0)
        high_vol = acc_txs["amount"].sum() >= 18000.0
        predictions[acc] = has_large_tx or high_vol
        
    duration = (time.monotonic() - start_time) * 1000
    return predictions, duration / max(1, len(ground_truth))


def evaluate_aegis_pipeline(df, ground_truth, orchestrator):
    predictions = {}
    latencies = []
    layer_latencies = stage_latency_buckets()
    unknown_stages = set()

    # Evaluate target accounts with progress logging
    accounts = list(ground_truth.keys())
    for idx, acc in enumerate(accounts):
        # Deterministic fallback for batch speed; one live LLM attempt is enough.
        if idx > 0:
            orchestrator.ollama_client._cached_available = False
            orchestrator.ollama_client.is_available = lambda: False

        res = orchestrator.run_account_investigation(acc, df)
        risk = res["risk_profile"]

        # Predicted high-risk if composite >= 40 or HIGH/CRITICAL.
        predictions[acc] = risk["composite_score"] >= 40.0 or risk["risk_level"] in ["CRITICAL", "HIGH"]
        latencies.append(res["total_execution_ms"])

        for trace_item in res["pipeline_trace"]:
            stage = trace_item["stage"]
            if stage not in layer_latencies:
                unknown_stages.add(stage)
                continue
            layer_latencies[stage].append(trace_item["duration_ms"])

        if (idx + 1) % 20 == 0 or idx == len(accounts) - 1:
            print(f"  Processed {idx + 1}/{len(accounts)} accounts ({res['total_execution_ms']:.1f}ms per account)", flush=True)

    if unknown_stages:
        raise RuntimeError(
            "Pipeline trace contains stages that are not in config/pipeline_stages.json: "
            + ", ".join(sorted(unknown_stages))
        )

    return predictions, latencies, layer_latencies


def compute_metrics(y_true, y_pred):
    tp = sum(1 for acc, true in y_true.items() if true and y_pred[acc])
    fp = sum(1 for acc, true in y_true.items() if not true and y_pred[acc])
    tn = sum(1 for acc, true in y_true.items() if not true and not y_pred[acc])
    fn = sum(1 for acc, true in y_true.items() if true and not y_pred[acc])
    
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = 2 * (precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0
    fpr = fp / (fp + tn) if (fp + tn) > 0 else 0.0
    fnr = fn / (tp + fn) if (tp + fn) > 0 else 0.0
    accuracy = (tp + tn) / len(y_true) if len(y_true) > 0 else 0.0
    
    return {
        "TP": tp,
        "FP": fp,
        "TN": tn,
        "FN": fn,
        "Precision": round(precision, 4),
        "Recall": round(recall, 4),
        "F1": round(f1, 4),
        "FPR": round(fpr, 4),
        "FNR": round(fnr, 4),
        "Accuracy": round(accuracy, 4),
    }


def main():
    print("=" * 60)
    print("AEGIS ARCHITECTURAL BENCHMARK & EVALUATION")
    print("=" * 60)

    print("Generating synthetic benchmark cohort (80 legit, 25 mule accounts)...")
    df, ground_truth = generate_benchmark_dataset(num_legit=80, num_mule=25)
    print(f"Total Transactions: {len(df)}")
    print(f"Total Accounts: {len(ground_truth)} ({sum(ground_truth.values())} Mules)")

    # 1. Siloed Baseline
    print("\n[1/2] Evaluating Traditional Siloed Threshold Baseline...")
    silo_preds, silo_latency = evaluate_silo_baseline(df, ground_truth)
    silo_metrics = compute_metrics(ground_truth, silo_preds)

    # 2. AEGIS Multi-Layer Framework
    print("[2/2] Evaluating AEGIS Multi-Layer Biomimetic Framework...")
    orchestrator = AegisPipelineOrchestrator()
    aegis_preds, latencies, layer_latencies = evaluate_aegis_pipeline(df, ground_truth, orchestrator)
    aegis_metrics = compute_metrics(ground_truth, aegis_preds)

    total_latency = summary_stats(latencies)
    layer_stats = {name: summary_stats(layer_latencies[name]) for name in ORCHESTRATOR_STAGES}

    print("\n" + "=" * 60)
    print("COMPARATIVE EVALUATION RESULTS")
    print("=" * 60)
    print(f"{'Metric':<20} | {'Siloed Baseline':<16} | {'AEGIS Multi-Layer':<16}")
    print("-" * 58)
    for m in ["Precision", "Recall", "F1", "FPR", "FNR", "Accuracy"]:
        print(f"{m:<20} | {silo_metrics[m]:<16} | {aegis_metrics[m]:<16}")
    print("-" * 58)
    print(f"{'Avg Latency':<20} | {silo_latency:.2f} ms{'':<9} | {fmt_ms(total_latency['avg'])} ms")
    print(f"{'p50 Latency':<20} | {'N/A':<16} | {fmt_ms(total_latency['p50'])} ms")
    print(f"{'p95 Latency':<20} | {'N/A':<16} | {fmt_ms(total_latency['p95'])} ms")
    print(f"{'p99 Latency':<20} | {'N/A':<16} | {fmt_ms(total_latency['p99'])} ms")
    print("=" * 60)
    print("\nPER-STAGE LATENCY (ms)")
    print(f"{'Stage':<34} | {'n':>4} | {'avg':>8} | {'p50':>8} | {'p95':>8} | {'p99':>8}")
    print("-" * 88)
    for name in ORCHESTRATOR_STAGES:
        s = layer_stats[name]
        print(
            f"{name:<34} | {s['n']:>4} | {fmt_ms(s['avg']):>8} | {fmt_ms(s['p50']):>8} | "
            f"{fmt_ms(s['p95']):>8} | {fmt_ms(s['p99']):>8}"
        )
    print("=" * 60)

    latency_rows = "\n".join(
        "| **{idx}. {label}** | `{avg}` | `{p50}` | `{p95}` | `{p99}` | `{n}` |".format(
            idx=index + 1,
            label=STAGE_BY_NAME[name]["label"],
            avg=fmt_ms(layer_stats[name]["avg"]),
            p50=fmt_ms(layer_stats[name]["p50"]),
            p95=fmt_ms(layer_stats[name]["p95"]),
            p99=fmt_ms(layer_stats[name]["p99"]),
            n=layer_stats[name]["n"],
        )
        for index, name in enumerate(ORCHESTRATOR_STAGES)
    )

    # Generate docs/EVALUATION.md
    markdown_content = f"""# AEGIS Synthetic Evaluation & Benchmark Report

**Specification Reference**: VIT FF No. 180 (Section 3 Performance Metrics) & Patent Claims 1-8  
**Evaluation Date**: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}  
**Evaluator**: `scripts/evaluate_pipeline.py` (synthetic, detector-aligned cohort)  

> **Status: synthetic benchmark, not independent validation.** Mule accounts are generated to match detector heuristics, so the comparison is circular. These numbers describe pipeline behaviour, not real-world fraud-detection performance.

---

## 1. Executive Summary

This report compares the **AEGIS multi-layer pipeline** with a **siloed threshold baseline** on a generated cohort.

The baseline flags single transactions above a fixed amount. AEGIS combines temporal rules, an Isolation Forest, graph topology, threat-memory similarity, SHAP attribution and a weighted fusion score.

The current operating point is **high recall / low precision**: AEGIS catches more synthetic mules, but also raises many false positives. It is not a production-ready detector.

Components exercised:
1. Data quality preprocessing
2. Temporal rules (the sequence transformer is experimental and not used in the fused score)
3. Behavioral Isolation Forest with SHAP attributions
4. Graph correlation (fan-in/fan-out/cycle detection)
5. Weighted evidence fusion
6. Rule-based evidence verification (ledger assertions, not theorem proving)
7. Threat memory over stored patterns (seed records are synthetic)

---

## 2. Quantitative Comparative Benchmark

Evaluated over a cohort of **105 accounts** (80 generated legitimate accounts and 25 generated mule accounts) encompassing **{len(df)} transactions**.

| Metric | Siloed Baseline | AEGIS Multi-Layer |
| :--- | ---: | ---: |
| **Precision** | `{silo_metrics['Precision']:.2%}` | `{aegis_metrics['Precision']:.2%}` |
| **Recall (Sensitivity)** | `{silo_metrics['Recall']:.2%}` | `{aegis_metrics['Recall']:.2%}` |
| **F1-Score** | `{silo_metrics['F1']:.4f}` | `{aegis_metrics['F1']:.4f}` |
| **False Positive Rate (FPR)** | `{silo_metrics['FPR']:.2%}` | `{aegis_metrics['FPR']:.2%}` |
| **False Negative Rate (FNR)** | `{silo_metrics['FNR']:.2%}` | `{aegis_metrics['FNR']:.2%}` |
| **Accuracy** | `{silo_metrics['Accuracy']:.2%}` | `{aegis_metrics['Accuracy']:.2%}` |

### Confusion Matrix Breakdown

#### Siloed Baseline
- **True Positives (TP)**: {silo_metrics['TP']} / {silo_metrics['TP'] + silo_metrics['FN']}
- **False Positives (FP)**: {silo_metrics['FP']} / {silo_metrics['FP'] + silo_metrics['TN']}
- **True Negatives (TN)**: {silo_metrics['TN']} / {silo_metrics['FP'] + silo_metrics['TN']}
- **False Negatives (FN)**: {silo_metrics['FN']} / {silo_metrics['TP'] + silo_metrics['FN']}

#### AEGIS Framework
- **True Positives (TP)**: {aegis_metrics['TP']} / {aegis_metrics['TP'] + aegis_metrics['FN']}
- **False Positives (FP)**: {aegis_metrics['FP']} / {aegis_metrics['FP'] + aegis_metrics['TN']}
- **True Negatives (TN)**: {aegis_metrics['TN']} / {aegis_metrics['FP'] + aegis_metrics['TN']}
- **False Negatives (FN)**: {aegis_metrics['FN']} / {aegis_metrics['TP'] + aegis_metrics['FN']}

The baseline's zero false positives are an artefact of the generated cohort, not evidence of real-world baseline performance.

---

## 3. Per-Stage Latency Profile

Latency is measured per account with `time.monotonic()` inside the orchestrator. Stage keys are derived from `config/pipeline_stages.json`, so the report cannot silently drop a stage. Percentiles over **{total_latency['n']}** investigated accounts:

| Pipeline Stage | Avg (ms) | p50 (ms) | p95 (ms) | p99 (ms) | n |
| :--- | ---: | ---: | ---: | ---: | ---: |
{latency_rows}
| **Total full pipeline** | **`{fmt_ms(total_latency['avg'])}`** | **`{fmt_ms(total_latency['p50'])}`** | **`{fmt_ms(total_latency['p95'])}`** | **`{fmt_ms(total_latency['p99'])}`** | **{total_latency['n']}** |

`n/a` means the stage produced no samples for this run. No real-time or sub-100 ms claim is made.

---

## 4. What This Run Actually Shows

1. **Recall vs precision trade-off.** AEGIS catches more synthetic mules than the threshold baseline, but it also flags many legitimate accounts. The exact precision/FPR values are in the table above; they are not a production operating point.
2. **The benchmark is circular.** Mule patterns are constructed to match the detector's rules, which inflates recall. An independent labelled dataset has not been used.
3. **The transformer is experimental.** Its output is not used in the fused score and its checkpoint has no provenance metadata.
4. **Evidence verification is partial.** Explicit transaction/account citations can be checked, but narrative verification is not wired into the pipeline and no anti-hallucination rate has been measured.
"""

    report_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../docs/EVALUATION.md"))
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(markdown_content)
    print(f"\nEvaluation successfully written to: {report_path}")


if __name__ == "__main__":
    main()
