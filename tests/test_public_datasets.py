"""Local public-dataset loaders: schema, truth, and clean 'not run' status."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import evaluate_public  # noqa: E402
from evaluate_public import (  # noqa: E402
    file_status,
    load_creditcard,
    load_elliptic,
    load_ibm_aml,
    load_ieee_cis,
    load_paysim,
    time_split,
    truth_creditcard,
    truth_elliptic,
    truth_ibm_aml,
    truth_ieee_cis,
    truth_paysim,
)


def test_file_status_reports_missing_without_guessing_hashes(tmp_path, monkeypatch):
    monkeypatch.setattr(evaluate_public, "DATA_DIR", tmp_path)
    status = file_status(("HI-Small_Trans.csv",))
    assert status["present"] is False
    assert status["missing"] == ["HI-Small_Trans.csv"]
    assert status["files"][0]["sha256"] is None


def test_ibm_aml_loader_and_account_truth(tmp_path):
    path = tmp_path / "HI-Small_Trans.csv"
    pd.DataFrame(
        [
            ["2022/09/01 00:00", 10, "A1", 20, "B1", 100.0, "US Dollar", 100.0, "US Dollar", "Wire", 0],
            ["2022/09/01 01:00", 10, "A1", 20, "B2", 200.0, "US Dollar", 200.0, "US Dollar", "Wire", 1],
            ["2022/09/02 00:00", 30, "C1", 40, "D1", 50.0, "US Dollar", 50.0, "US Dollar", "Wire", 0],
            ["2022/09/03 00:00", 30, "C2", 40, "D2", 60.0, "US Dollar", 60.0, "US Dollar", "Wire", 0],
        ],
        columns=[
            "Timestamp",
            "From Bank",
            "Account",
            "To Bank",
            "Account.1",
            "Amount Received",
            "Receiving Currency",
            "Amount Paid",
            "Payment Currency",
            "Payment Format",
            "Is Laundering",
        ],
    ).to_csv(path, index=False)
    frame = load_ibm_aml(path)
    assert len(frame) == 4
    assert {"sender_account_id", "receiver_account_id", "amount", "timestamp"}.issubset(frame.columns)
    assert frame["timestamp"].is_monotonic_increasing
    truth = truth_ibm_aml(frame)
    assert truth["10:A1"] is True
    assert truth["20:B2"] is True
    assert truth["30:C1"] is False
    train, validation, test = time_split(frame)
    assert len(train) + len(validation) + len(test) == len(frame)


def test_paysim_loader_drops_balance_columns_and_labels_sender(tmp_path):
    path = tmp_path / "PS_20174392719_1491204439457_log.csv"
    pd.DataFrame(
        [
            [1, "PAYMENT", 10.0, "C1", 100.0, 90.0, "M1", 0.0, 10.0, 0, 0],
            [2, "TRANSFER", 20.0, "C2", 200.0, 180.0, "M2", 0.0, 20.0, 1, 0],
            [3, "CASH_OUT", 30.0, "C3", 300.0, 270.0, "M3", 0.0, 30.0, 0, 0],
            [4, "PAYMENT", 40.0, "C4", 400.0, 360.0, "M4", 0.0, 40.0, 0, 0],
        ],
        columns=[
            "step",
            "type",
            "amount",
            "nameOrig",
            "oldbalanceOrg",
            "newbalanceOrig",
            "nameDest",
            "oldbalanceDest",
            "newbalanceDest",
            "isFraud",
            "isFlaggedFraud",
        ],
    ).to_csv(path, index=False)
    frame = load_paysim(path)
    assert "oldbalanceOrg" not in frame.columns
    assert "newbalanceDest" not in frame.columns
    assert frame["transaction_id"].is_unique
    truth = truth_paysim(frame)
    assert truth["C2"] is True
    assert truth["M2"] is False


def test_elliptic_loader_keeps_unknown_nodes_as_graph_context(tmp_path):
    features = tmp_path / "elliptic_txs_features.csv"
    classes = tmp_path / "elliptic_txs_classes.csv"
    edges = tmp_path / "elliptic_txs_edgelist.csv"
    pd.DataFrame(
        [
            [1, 1, 0.1],
            [2, 1, 0.2],
            [3, 2, 0.3],
            [4, 2, 0.4],
            [5, 3, 0.5],
        ],
        columns=["txId", "Time step", "f1"],
    ).to_csv(features, index=False)
    pd.DataFrame(
        [[1, 1], [2, 2], [3, 0], [4, 2], [5, 1]],
        columns=["txId", "class"],
    ).to_csv(classes, index=False)
    pd.DataFrame(
        [[1, 2], [2, 3], [3, 4], [4, 5]],
        columns=["txId1", "txId2"],
    ).to_csv(edges, index=False)
    frame, label_map = load_elliptic(features, classes, edges)
    assert len(frame) == 4
    assert "transaction_id" in frame.columns
    assert label_map == {"1": True, "2": False, "4": False, "5": True}
    truth = truth_elliptic(frame, label_map)
    # Unknown node 3 stays in the graph but is not a scored account.
    assert "3" not in truth
    assert truth["1"] is True


def test_ieee_cis_and_creditcard_preserve_transaction_prediction_units(tmp_path):
    ieee_path = tmp_path / "train_transaction.csv"
    pd.DataFrame(
        [
            [1001, 0, 86400, 120.5, 9500, "W", "gmail.com"],
            [1002, 1, 86500, 450.0, 9500, "C", "yahoo.com"],
            [1003, 0, 86600, 25.0, 4120, "H", "gmail.com"],
        ],
        columns=["TransactionID", "isFraud", "TransactionDT", "TransactionAmt", "card1", "ProductCD", "P_emaildomain"],
    ).to_csv(ieee_path, index=False)
    ieee_df = load_ieee_cis(ieee_path)
    assert len(ieee_df) == 3
    # Same card1 BIN does NOT merge TX_1001 and TX_1002 into one fraudulent entity
    ieee_truth = truth_ieee_cis(ieee_df)
    assert ieee_truth["TX_1001"] is False
    assert ieee_truth["TX_1002"] is True

    cc_path = tmp_path / "creditcard.csv"
    pd.DataFrame(
        [
            [0.0, 1.2, -0.5, 149.62, 0],
            [10.0, -2.1, 0.8, 2.69, 1],
            [20.0, 0.4, -0.1, 378.66, 0],
        ],
        columns=["Time", "V1", "V2", "Amount", "Class"],
    ).to_csv(cc_path, index=False)
    cc_df = load_creditcard(cc_path)
    assert "V1" in cc_df.columns and "V2" in cc_df.columns
    assert cc_df["transaction_id"].is_unique
    cc_truth = truth_creditcard(cc_df)
    assert cc_truth["ULB_0"] is False
    assert cc_truth["ULB_1"] is True
    assert cc_truth["ULB_2"] is False
