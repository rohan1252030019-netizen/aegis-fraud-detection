"""Chunked batch CSV scoring, schema validation, point-in-time features, and PSI/KS drift checks."""
from __future__ import annotations

import io
import json
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from fastapi import HTTPException, UploadFile

from src.api.predict import FraudPredictor, risk_band_from_score
from src.evaluation.drift import compute_drift_report
from src.evaluation.explainability import top_reasons_for_row
from src.evaluation.metrics import compute_classification_metrics
from src.features.baf_features import add_baf_features
from src.features.ibm_aml_features import add_ibm_aml_tabular_features
from src.features.ieee_cis_features import (
    add_ieee_cis_point_in_time_features,
    fit_apply_ieee_entity_graph,
)
from src.features.paysim_features import add_paysim_features
from src.models.tabular import predict_calibrated

MAX_BATCH_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_BATCH_ROWS = 500_000
CHUNK_SIZE = 50_000
MAX_EXPLAIN_ROWS = 200

DATASET_SCHEMAS: dict[str, dict[str, Any]] = {
    "baf": {
        "required_columns": ["income", "customer_age", "credit_risk_score", "velocity_6h", "month"],
        "numeric_required": ["income", "customer_age", "credit_risk_score", "velocity_6h", "month"],
        "label_columns": ["fraud_bool"],
        "time_column": "month",
        "entity_column": None,
        "sample_row": {
            "income": 0.2,
            "name_email_similarity": 0.12,
            "prev_address_months_count": 2,
            "current_address_months_count": 6,
            "customer_age": 54,
            "days_since_request": 0.05,
            "intended_balcon_amount": 42.5,
            "payment_type": "AB",
            "zip_count_4w": 8,
            "velocity_6h": 4120.5,
            "velocity_24h": 5900.2,
            "velocity_4w": 4800.0,
            "employment_status": "CA",
            "credit_risk_score": 185,
            "housing_status": "BA",
            "source": "INTERNET",
            "device_os": "linux",
            "month": 7,
        },
    },
    "ieee_cis": {
        "required_columns": ["TransactionDT", "TransactionAmt"],
        "numeric_required": ["TransactionDT", "TransactionAmt"],
        "label_columns": ["isFraud"],
        "time_column": "TransactionDT",
        "entity_column": "card1",
        "sample_row": {
            "TransactionDT": 14500000,
            "TransactionAmt": 489.5,
            "ProductCD": "W",
            "card1": 12695,
            "card4": "visa",
            "card6": "debit",
            "addr1": 325.0,
            "P_emaildomain": "gmail.com",
            "DeviceType": "mobile",
        },
    },
    "paysim": {
        "required_columns": [
            "step",
            "type",
            "amount",
            "nameOrig",
            "oldbalanceOrg",
            "nameDest",
            "oldbalanceDest",
        ],
        "numeric_required": ["step", "amount", "oldbalanceOrg", "oldbalanceDest"],
        "label_columns": ["isFraud"],
        "time_column": "step",
        "entity_column": "nameOrig",
        "sample_row": {
            "step": 320,
            "type": "TRANSFER",
            "amount": 185000.0,
            "nameOrig": "C1000019",
            "oldbalanceOrg": 185000.0,
            "nameDest": "C2000084",
            "oldbalanceDest": 0.0,
        },
    },
    "ibm_aml": {
        "required_columns": [
            "timestamp_sec",
            "from_account",
            "to_account",
            "amount_paid",
            "amount_received",
        ],
        "numeric_required": ["timestamp_sec", "amount_paid", "amount_received"],
        "label_columns": ["is_laundering", "Is Laundering"],
        "time_column": "timestamp_sec",
        "entity_column": "from_account",
        "sample_row": {
            "timestamp_sec": 1663000000,
            "from_account": "8000A1B2C",
            "to_account": "8000F9E8D",
            "amount_paid": 9850.0,
            "amount_received": 9850.0,
            "payment_currency": "US Dollar",
            "receiving_currency": "US Dollar",
            "payment_format": "ACH",
        },
    },
}

_IBM_ALIASES: dict[str, str] = {
    "Timestamp": "timestamp_sec",
    "From Account": "from_account",
    "From_Account": "from_account",
    "To Account": "to_account",
    "To_Account": "to_account",
    "Amount Paid": "amount_paid",
    "Amount_Paid": "amount_paid",
    "Amount Received": "amount_received",
    "Amount_Received": "amount_received",
    "Payment Currency": "payment_currency",
    "Payment_Currency": "payment_currency",
    "Receiving Currency": "receiving_currency",
    "Receiving_Currency": "receiving_currency",
    "Payment Format": "payment_format",
    "Payment_Format": "payment_format",
    "Is Laundering": "is_laundering",
    "Is_Laundering": "is_laundering",
}


def get_dataset_schema(dataset: str) -> dict[str, Any]:
    if dataset not in DATASET_SCHEMAS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown dataset '{dataset}'. Expected one of {sorted(DATASET_SCHEMAS)}.",
        )
    spec = DATASET_SCHEMAS[dataset]
    return {
        "dataset": dataset,
        "required_columns": spec["required_columns"],
        "numeric_required": spec["numeric_required"],
        "label_columns": spec["label_columns"],
        "time_column": spec["time_column"],
        "entity_column": spec["entity_column"],
        "max_file_bytes": MAX_BATCH_BYTES,
        "max_rows": MAX_BATCH_ROWS,
        "sample_row": spec["sample_row"],
    }


def _normalize_chunk(df: pd.DataFrame, dataset: str, mapping: dict[str, str]) -> pd.DataFrame:
    if mapping:
        df = df.rename(columns=mapping)
    if dataset == "ibm_aml":
        rename_map = {k: v for k, v in _IBM_ALIASES.items() if k in df.columns and v not in df.columns}
        if rename_map:
            df = df.rename(columns=rename_map)
        if "timestamp_sec" in df.columns and not pd.api.types.is_numeric_dtype(df["timestamp_sec"]):
            parsed_ts = pd.to_datetime(df["timestamp_sec"], errors="coerce", utc=True)
            df["timestamp_sec"] = (parsed_ts.astype("int64") // 10**9).where(parsed_ts.notna(), np.nan)
    return df


async def score_batch_csv(
    *,
    upload: UploadFile,
    dataset: str,
    predictor: FraudPredictor,
    cache_root: Path,
    column_mapping_raw: str | None = None,
) -> dict[str, Any]:
    schema = get_dataset_schema(dataset)
    mapping: dict[str, str] = {}
    if column_mapping_raw:
        try:
            parsed_map = json.loads(column_mapping_raw)
            if not isinstance(parsed_map, dict):
                raise HTTPException(status_code=422, detail="column_mapping must be a JSON object.")
            mapping = {str(k): str(v) for k, v in parsed_map.items()}
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=f"Invalid column_mapping JSON: {exc}") from exc

    # Stream upload in 1 MB chunks with strict 50 MB limit
    total_bytes = 0
    with tempfile.SpooledTemporaryFile(max_size=10 * 1024 * 1024, mode="w+b") as tmp:
        while True:
            chunk_bytes = await upload.read(1024 * 1024)
            if not chunk_bytes:
                break
            total_bytes += len(chunk_bytes)
            if total_bytes > MAX_BATCH_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"CSV file exceeds maximum size limit ({MAX_BATCH_BYTES // (1024 * 1024)} MB).",
                )
            tmp.write(chunk_bytes)
        if total_bytes == 0:
            raise HTTPException(status_code=422, detail="Uploaded CSV file is empty.")
        tmp.seek(0)

        chunks: list[pd.DataFrame] = []
        total_rows = 0
        required_cols: list[str] = schema["required_columns"]
        numeric_req: list[str] = schema["numeric_required"]
        expected_known = set(predictor.preprocessor.numeric_cols) | set(predictor.preprocessor.categorical_cols) | set(required_cols) | set(schema["label_columns"])

        try:
            reader = pd.read_csv(tmp, chunksize=CHUNK_SIZE, low_memory=False)
            for chunk in reader:
                chunk = _normalize_chunk(chunk, dataset, mapping)
                if not chunks:
                    missing = [c for c in required_cols if c not in chunk.columns]
                    unknown = [c for c in chunk.columns if c not in expected_known]
                    if missing:
                        raise HTTPException(
                            status_code=422,
                            detail={
                                "message": f"Missing required columns for '{dataset}'.",
                                "missing_columns": missing,
                                "unknown_columns": unknown[:30],
                                "expected_schema": {
                                    "required_columns": required_cols,
                                    "numeric_required": numeric_req,
                                    "label_columns": schema["label_columns"],
                                },
                            },
                        )
                total_rows += len(chunk)
                if total_rows > MAX_BATCH_ROWS:
                    raise HTTPException(
                        status_code=422,
                        detail=f"CSV row count exceeds maximum limit ({MAX_BATCH_ROWS:,} rows).",
                    )
                chunks.append(chunk)
        except HTTPException:
            raise
        except (pd.errors.ParserError, UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=f"Failed to parse CSV: {exc}") from exc

    if not chunks or total_rows == 0:
        raise HTTPException(status_code=422, detail="Uploaded CSV contains 0 data rows.")

    raw_df = pd.concat(chunks, axis=0, ignore_index=True)
    raw_df["_orig_row_idx"] = np.arange(len(raw_df), dtype=np.int64)

    warnings: list[str] = []
    null_rates: dict[str, float] = {}
    for col in numeric_req:
        coerced = pd.to_numeric(raw_df[col], errors="coerce")
        null_rate = float(coerced.isna().mean())
        null_rates[col] = round(null_rate, 4)
        if null_rate >= 1.0:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": f"Required numeric column '{col}' could not be parsed as numbers.",
                    "missing_columns": [],
                    "unknown_columns": [],
                    "expected_schema": {"required_columns": required_cols, "numeric_required": numeric_req},
                },
            )
        if null_rate > 0.20:
            warnings.append(f"Column '{col}' has {null_rate * 100:.1f}% missing/invalid values.")
        raw_df[col] = coerced.fillna(float(coerced.median()) if coerced.notna().any() else 0.0)

    # Check entity history sufficiency
    entity_col = schema["entity_column"]
    avg_rows_per_entity = None
    if entity_col and entity_col in raw_df.columns:
        n_entities = max(1, int(raw_df[entity_col].nunique(dropna=True)))
        avg_rows_per_entity = len(raw_df) / n_entities
        if len(raw_df) < 50 or avg_rows_per_entity < 2.0:
            warnings.append(
                f"Low entity history ({len(raw_df)} rows, {avg_rows_per_entity:.2f} rows/{entity_col}); "
                "point-in-time velocity/prior features may have sparse history."
            )

    # Sort chronologically and compute point-in-time features inside the uploaded file
    time_col = schema["time_column"]
    work_df = raw_df.sort_values(time_col, kind="mergesort").reset_index(drop=True)

    if dataset == "baf":
        work_df = predictor._fill_missing_columns(work_df)
        feat_df, _, _ = add_baf_features(work_df)
        row_completeness = np.ones(len(feat_df), dtype=np.float32)
    elif dataset == "paysim":
        feat_df, _, _ = add_paysim_features(work_df, mode="realtime")
        has_hist = (feat_df["orig_prior_tx_count"] > 0) | (feat_df["dest_prior_in_count"] > 0)
        row_completeness = np.where(has_hist, 1.0, 0.5).astype(np.float32)
    elif dataset == "ieee_cis":
        work_df = predictor._fill_missing_columns(work_df)
        feat_df, _, _ = add_ieee_cis_point_in_time_features(
            work_df, ignore_unknown_device_history=getattr(predictor.preprocessor, "ignore_unknown_device_history", False),
        )
        feat_df, _, _, _ = fit_apply_ieee_entity_graph(feat_df, feat_df.iloc[:0], feat_df.iloc[:0])
        has_card = (feat_df["card_prior_tx_count"] > 0).astype(np.float32)
        has_dev = (feat_df["device_prior_tx_count"] > 0).astype(np.float32)
        row_completeness = (0.5 + 0.25 * has_card + 0.25 * has_dev).astype(np.float32)
    elif dataset == "ibm_aml":
        work_df = predictor._fill_missing_columns(work_df)
        feat_df, _, _ = add_ibm_aml_tabular_features(work_df)
        has_hist = (feat_df["from_prior_tx_count"] > 0) | (feat_df["to_prior_in_count"] > 0)
        row_completeness = np.where(has_hist, 1.0, 0.5).astype(np.float32)
    else:
        feat_df = work_df
        row_completeness = np.ones(len(feat_df), dtype=np.float32)

    feat_df = predictor._fill_missing_columns(feat_df)
    x_mat = predictor.preprocessor.transform(feat_df)
    probs = np.clip(predict_calibrated(predictor.bundle, x_mat), 0.0, 1.0)
    thresh = float(predictor.threshold)
    flagged = probs >= thresh
    bands = [risk_band_from_score(float(p), thresh) for p in probs]

    # Top-3 SHAP reasons for top flagged rows (bounded for latency)
    reasons_by_pos: dict[int, list[dict[str, Any]]] = {}
    flagged_positions = np.where(flagged)[0]
    if len(flagged_positions) > 0:
        ranked_positions = flagged_positions[np.argsort(-probs[flagged_positions])][:MAX_EXPLAIN_ROWS]
        feat_names = predictor.feature_names or list(x_mat.columns)
        est = predictor.bundle["model"]
        for pos in ranked_positions:
            reasons_by_pos[int(pos)] = top_reasons_for_row(
                est,
                x_mat.iloc[[int(pos)]],
                feat_names,
                top_k=3,
                explainer=predictor._explainer,
            )

    # Optional label evaluation metrics
    metrics: dict[str, Any] | None = None
    label_col = next((c for c in schema["label_columns"] if c in work_df.columns), None)
    if label_col is not None:
        y_vals = pd.to_numeric(work_df[label_col], errors="coerce")
        valid_mask = y_vals.isin([0, 1]).to_numpy()
        if valid_mask.sum() >= 10 and len(np.unique(y_vals[valid_mask])) >= 2:
            y_arr = y_vals[valid_mask].to_numpy(dtype=np.int64)
            p_arr = probs[valid_mask]
            m = compute_classification_metrics(y_arr, p_arr, threshold=thresh)
            metrics = {
                "label_column": label_col,
                "prevalence": round(float(np.mean(y_arr)), 6),
                "pr_auc": round(float(m["pr_auc"]), 4),
                "roc_auc": round(float(m["roc_auc"]), 4),
                "recall_at_1pct_fpr": round(float(m["recall_at_1pct_fpr"]), 4),
                "precision_at_threshold": round(float(m["precision"]), 4),
                "recall_at_threshold": round(float(m["recall"]), 4),
            }

    # PSI/KS drift check against cached training/test reference
    drift_summary: dict[str, Any] = {"status": "skipped", "max_psi": 0.0, "top_drifted": []}
    ref_pq = cache_root / dataset / "replay_test.parquet"
    if ref_pq.is_file() and len(feat_df) >= 20:
        ref_df = pd.read_parquet(ref_pq)
        if len(ref_df) > 5000:
            ref_df = ref_df.sample(5000, random_state=42)
        drift_cols = [c for c in predictor.preprocessor.numeric_cols if c in ref_df.columns and c in feat_df.columns][:20]
        drift_rows = compute_drift_report(ref_df, feat_df, drift_cols, max_sample=5000)
        max_psi = max((r["psi"] for r in drift_rows), default=0.0)
        status = "HIGH" if max_psi >= 0.25 else ("MODERATE" if max_psi >= 0.10 else "STABLE")
        drift_summary = {
            "status": status,
            "max_psi": round(float(max_psi), 4),
            "top_drifted": drift_rows[:5],
        }
        if max_psi >= 0.25:
            warnings.append(
                f"High feature drift detected (max PSI={max_psi:.2f} >= 0.25); results may be unreliable for this data."
            )

    # Restore original row order for scored CSV output
    order_back = np.argsort(work_df["_orig_row_idx"].to_numpy())
    out_raw = raw_df.drop(columns=["_orig_row_idx"]).copy()
    out_raw["score"] = np.round(probs[order_back], 6)
    out_raw["risk_band"] = [bands[i] for i in order_back]
    out_raw["flagged"] = flagged[order_back]
    out_raw["feature_completeness"] = np.round(row_completeness[order_back], 4)

    r1, r2, r3 = [], [], []
    for orig_pos in order_back:
        rs = reasons_by_pos.get(int(orig_pos), [])
        r1.append(f"{rs[0]['feature']} ({rs[0]['shap_impact']:+.4f})" if len(rs) > 0 else "")
        r2.append(f"{rs[1]['feature']} ({rs[1]['shap_impact']:+.4f})" if len(rs) > 1 else "")
        r3.append(f"{rs[2]['feature']} ({rs[2]['shap_impact']:+.4f})" if len(rs) > 2 else "")
    out_raw["top_reason_1"] = r1
    out_raw["top_reason_2"] = r2
    out_raw["top_reason_3"] = r3

    csv_buf = io.StringIO()
    out_raw.to_csv(csv_buf, index=False)

    # Score histogram (10 bins)
    counts, edges = np.histogram(probs, bins=np.linspace(0.0, 1.0, 11))
    histogram = [
        {"bin": f"{edges[i]:.1f}-{edges[i + 1]:.1f}", "count": int(counts[i])}
        for i in range(len(counts))
    ]

    # Top flagged rows for JSON preview & gateway alert persistence
    top_flagged: list[dict[str, Any]] = []
    if len(flagged_positions) > 0:
        for pos in flagged_positions[np.argsort(-probs[flagged_positions])][:50]:
            p_int = int(pos)
            top_flagged.append(
                {
                    "row_index": int(work_df.loc[p_int, "_orig_row_idx"]),
                    "score": round(float(probs[p_int]), 6),
                    "risk_band": bands[p_int],
                    "flagged": True,
                    "feature_completeness": round(float(row_completeness[p_int]), 4),
                    "top_reasons": reasons_by_pos.get(p_int, []),
                }
            )

    return {
        "summary": {
            "dataset": dataset,
            "model_name": predictor.model_name,
            "model_version": f"{predictor.dataset}/{predictor.model_name}:v2.1.0",
            "row_count": len(raw_df),
            "flagged_count": int(flagged.sum()),
            "threshold": round(thresh, 6),
            "mean_completeness": round(float(np.mean(row_completeness)), 4),
            "null_rates": null_rates,
            "score_histogram": histogram,
            "drift": drift_summary,
            "metrics": metrics,
            "warnings": warnings,
        },
        "top_flagged_rows": top_flagged,
        "scored_csv": csv_buf.getvalue(),
    }
