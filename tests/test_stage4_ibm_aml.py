"""Stage 4 tests: IBM AML Small loader, Patterns.txt parsing, and link-level PyG GNN."""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.data_loaders.ibm_aml import parse_patterns_file
from src.features.ibm_aml_features import (
    add_ibm_aml_tabular_features,
    build_ibm_aml_link_graph,
)
from src.features.temporal_encoders import TabularPreprocessor
from src.models.gnn import train_link_gnn_minibatch


def test_parse_patterns_and_link_gnn_minibatch(tmp_path: Path):
    pat_file = tmp_path / "HI-Small_Patterns.txt"
    pat_file.write_text(
        "BEGIN LAUNDERING ATTEMPT - FAN-OUT: Max 2-degree\n"
        "2022/09/01 00:06,010,A1,020,A2,100.00,US Dollar,100.00,US Dollar,ACH,1\n"
        "END LAUNDERING ATTEMPT\n",
        encoding="utf-8",
    )
    parsed = parse_patterns_file(pat_file)
    assert parsed[("2022/09/01 00:06", "010_A1", "020_A2", "100.00")] == "FAN-OUT"

    rows = []
    for i in range(80):
        is_l = 1 if (i % 5 == 0) else 0
        rows.append(
            {
                "timestamp_sec": 1662000000 + i * 60,
                "from_account": f"B_{i % 14}",
                "to_account": f"B_{(i + 3) % 14}",
                "amount_received": float(1000 + i * 50) if is_l else float(20 + (i % 10)),
                "amount_paid": float(1000 + i * 50) if is_l else float(20 + (i % 10)),
                "receiving_currency": "US Dollar",
                "payment_currency": "US Dollar",
                "payment_format": "ACH",
                "is_laundering": is_l,
                "variant": "HI-Small",
                "pattern_type": "FAN-OUT" if is_l else "NORMAL",
            }
        )
    df = pd.DataFrame(rows)
    feat_df, num_cols, cat_cols = add_ibm_aml_tabular_features(df)
    tr, va, te = feat_df.iloc[:50], feat_df.iloc[50:65], feat_df.iloc[65:]
    prep = TabularPreprocessor(num_cols, cat_cols, "is_laundering").fit(tr)
    g = build_ibm_aml_link_graph(tr, va, te, prep.transform(tr), prep.transform(va), prep.transform(te))

    res = train_link_gnn_minibatch(
        g["node_features"],  # type: ignore[arg-type]
        g["train_graph_edges"],  # type: ignore[arg-type]
        g["val_graph_edges"],  # type: ignore[arg-type]
        g["test_graph_edges"],  # type: ignore[arg-type]
        g["train_target_edges"],  # type: ignore[arg-type]
        g["train_edge_attr"],  # type: ignore[arg-type]
        g["train_labels"],  # type: ignore[arg-type]
        g["val_target_edges"],  # type: ignore[arg-type]
        g["val_edge_attr"],  # type: ignore[arg-type]
        g["val_labels"],  # type: ignore[arg-type]
        g["test_target_edges"],  # type: ignore[arg-type]
        g["test_edge_attr"],  # type: ignore[arg-type]
        g["test_labels"],  # type: ignore[arg-type]
        hidden_dim=16,
        epochs=2,
        batch_size=16,
    )
    assert "pr_auc" in res["test"]
    assert len(res["history"]) >= 1
    assert res["test"]["n_samples"] == 15
