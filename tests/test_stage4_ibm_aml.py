"""Stage 4 tests: IBM AML Small loader, Patterns.txt parsing, and mini-batch PyG GNN."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from src.data_loaders.ibm_aml import parse_patterns_file
from src.features.ibm_aml_features import (
    add_ibm_aml_tabular_features,
    build_ibm_aml_account_graph,
)
from src.models.gnn import train_gnn_minibatch


def test_parse_patterns_and_gnn_minibatch(tmp_path: Path):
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
    for i in range(60):
        rows.append(
            {
                "timestamp_sec": 1662000000 + i * 60,
                "from_account": f"B_{i % 15}",
                "to_account": f"B_{(i + 3) % 15}",
                "amount_received": float(100 + i),
                "amount_paid": float(100 + i),
                "receiving_currency": "US Dollar",
                "payment_currency": "US Dollar",
                "payment_format": "ACH",
                "is_laundering": 1 if (i % 7 == 0) else 0,
                "variant": "HI-Small",
                "pattern_type": "FAN-OUT" if (i % 7 == 0) else "NORMAL",
            }
        )
    df = pd.DataFrame(rows)
    feat_df, num_cols, _ = add_ibm_aml_tabular_features(df)
    assert "from_prior_tx_count" in num_cols

    g = build_ibm_aml_account_graph(feat_df.iloc[:36], feat_df.iloc[36:48], feat_df.iloc[48:])
    res = train_gnn_minibatch(
        g["node_features"],  # type: ignore[arg-type]
        g["edge_index_train"],  # type: ignore[arg-type]
        g["node_labels"],  # type: ignore[arg-type]
        np.ones(len(g["accounts"]), dtype=bool),  # type: ignore[arg-type]
        np.ones(len(g["accounts"]), dtype=bool),  # type: ignore[arg-type]
        np.ones(len(g["accounts"]), dtype=bool),  # type: ignore[arg-type]
        hidden_dim=16,
        epochs=2,
        batch_size=16,
    )
    assert "pr_auc" in res["test"]
    assert res["test"]["n_samples"] > 0
