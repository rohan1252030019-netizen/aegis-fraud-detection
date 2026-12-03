"""
AEGIS — Lightweight PyTorch Graph Neural Networks (GCN, GraphSAGE, GAT)

Design Guarantees:
- Pure PyTorch implementation (runs on CUDA RTX 4050 or CPU with zero C++ extension dependencies).
- Strictly causal graph construction: Train graph, Validation graph, and Test graph
  are constructed independently from their respective temporal snapshots; zero test
  labels or future edges leak into training.
- Class-weighted `BCEWithLogitsLoss(pos_weight=...)` and validation PR-AUC early stopping.
"""
from __future__ import annotations

import copy
import time
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.preprocessing import RobustScaler
import torch
import torch.nn as nn
import torch.nn.functional as F

from ml.features.extractor_v2 import FEATURE_NAMES_V2, FeatureExtractorV2


def build_causal_graph_tensors(
    df: pd.DataFrame,
    accounts: Sequence[str],
    labels: Mapping[str, bool] | None = None,
    *,
    feature_df: pd.DataFrame | None = None,
    scaler: RobustScaler | None = None,
    fit_scaler: bool = False,
) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor | None, RobustScaler, dict[str, int]]:
    """Build node feature matrix X [N, F] and normalized adjacency matrix A [N, N] for a causal window."""
    acc_list = list(accounts)
    # Include counterparty context nodes up to a bounded cap so message passing works cleanly
    all_nodes_set = set(acc_list)
    if df is not None and not df.empty:
        edges_src = df["sender_account_id"].astype(str).tolist()
        edges_dst = df["receiver_account_id"].astype(str).tolist()
        for u, v in zip(edges_src, edges_dst):
            if u in all_nodes_set or v in all_nodes_set:
                all_nodes_set.add(u)
                all_nodes_set.add(v)
    ordered_nodes = acc_list + sorted(all_nodes_set - set(acc_list))
    # Cap external counterparty context nodes for fast O(N^2) dense attention on 6 GB VRAM
    max_nodes = max(len(acc_list) + 250, 650)
    if len(ordered_nodes) > max_nodes:
        ordered_nodes = acc_list + ordered_nodes[len(acc_list) : max_nodes]
    node_idx = {node: idx for idx, node in enumerate(ordered_nodes)}
    N = len(ordered_nodes)

    if feature_df is not None and set(acc_list).issubset(set(feature_df["account_id"])):
        # Re-extract only context nodes not already in feature_df
        missing_ctx = [n for n in ordered_nodes if n not in set(feature_df["account_id"])]
        if missing_ctx:
            ctx_feat_df = FeatureExtractorV2.extract_batch(df, missing_ctx)
            full_df = pd.concat([feature_df, ctx_feat_df], ignore_index=True)
        else:
            full_df = feature_df
    else:
        full_df = FeatureExtractorV2.extract_batch(df, ordered_nodes)

    indexed = full_df.set_index("account_id").reindex(ordered_nodes).fillna(0.0)
    X_raw = np.log1p(np.clip(indexed[list(FEATURE_NAMES_V2)].to_numpy(dtype=np.float32), 0.0, None))
    # Preserve sign for net_flow / degree_asymmetry via signed log1p
    net_col = list(FEATURE_NAMES_V2).index("net_flow")
    asym_col = list(FEATURE_NAMES_V2).index("degree_asymmetry")
    raw_orig = indexed[list(FEATURE_NAMES_V2)].to_numpy(dtype=np.float32)
    X_raw[:, net_col] = np.sign(raw_orig[:, net_col]) * np.log1p(np.abs(raw_orig[:, net_col]))
    X_raw[:, asym_col] = raw_orig[:, asym_col]

    if fit_scaler or scaler is None:
        scaler = RobustScaler()
        # Fit scaler strictly on labelled target nodes
        X_scaled = X_raw.copy()
        scaler.fit(X_raw[: len(acc_list)])
        X_scaled = scaler.transform(X_raw)
    else:
        X_scaled = scaler.transform(X_raw)

    X_scaled = np.clip(X_scaled, -10.0, 10.0).astype(np.float32)

    # Symmetric + self-loop adjacency for stable message passing
    adj = np.eye(N, dtype=np.float32)
    if df is not None and not df.empty:
        for row in df.itertuples(index=False):
            u = node_idx.get(str(row.sender_account_id))
            v = node_idx.get(str(row.receiver_account_id))
            if u is not None and v is not None:
                adj[u, v] = 1.0
                adj[v, u] = 1.0

    # Symmetric degree normalization D^{-1/2} A D^{-1/2}
    deg = adj.sum(axis=1)
    deg_inv_sqrt = np.power(np.maximum(deg, 1.0), -0.5)
    adj_norm = (adj * deg_inv_sqrt[:, None]) * deg_inv_sqrt[None, :]

    y_tensor = None
    if labels is not None:
        y_arr = np.asarray([1.0 if labels.get(a, False) else 0.0 for a in acc_list], dtype=np.float32)
        y_tensor = torch.from_numpy(y_arr)

    return (
        torch.from_numpy(X_scaled),
        torch.from_numpy(adj_norm.astype(np.float32)),
        y_tensor,
        scaler,
        node_idx,
    )


class GraphConvNet(nn.Module):
    """2-layer GCN with dropout and residual linear skip."""

    def __init__(self, in_dim: int, hidden_dim: int = 64, dropout: float = 0.25):
        super().__init__()
        self.lin1 = nn.Linear(in_dim, hidden_dim)
        self.lin2 = nn.Linear(hidden_dim, hidden_dim)
        self.skip = nn.Linear(in_dim, hidden_dim)
        self.norm1 = nn.LayerNorm(hidden_dim)
        self.head = nn.Linear(hidden_dim, 1)
        self.dropout = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor, adj: torch.Tensor) -> torch.Tensor:
        h = torch.matmul(adj, self.lin1(x)) + 0.3 * self.skip(x)
        h = F.gelu(self.norm1(h))
        h = self.dropout(h)
        h = torch.matmul(adj, self.lin2(h)) + h
        h = F.gelu(h)
        return self.head(h).squeeze(-1)


class GraphSAGENet(nn.Module):
    """2-layer GraphSAGE (explicit concatenation of self and mean-aggregated neighbor embeddings)."""

    def __init__(self, in_dim: int, hidden_dim: int = 64, dropout: float = 0.25):
        super().__init__()
        self.self1 = nn.Linear(in_dim, hidden_dim // 2)
        self.nbr1 = nn.Linear(in_dim, hidden_dim // 2)
        self.norm1 = nn.LayerNorm(hidden_dim)
        self.self2 = nn.Linear(hidden_dim, hidden_dim // 2)
        self.nbr2 = nn.Linear(hidden_dim, hidden_dim // 2)
        self.norm2 = nn.LayerNorm(hidden_dim)
        self.head = nn.Sequential(
            nn.Linear(hidden_dim, 32),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(32, 1),
        )
        self.dropout = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor, adj: torch.Tensor) -> torch.Tensor:
        # Row-normalized neighbor aggregate
        row_sum = adj.sum(dim=1, keepdim=True).clamp(min=1.0)
        mean_nbr = torch.matmul(adj / row_sum, x)
        h1 = torch.cat([self.self1(x), self.nbr1(mean_nbr)], dim=-1)
        h1 = self.dropout(F.gelu(self.norm1(h1)))

        nbr2 = torch.matmul(adj / row_sum, h1)
        h2 = torch.cat([self.self2(h1), self.nbr2(nbr2)], dim=-1)
        h2 = F.gelu(self.norm2(h2)) + h1
        return self.head(h2).squeeze(-1)


class GraphAttentionNet(nn.Module):
    """Lightweight masked Graph Attention Network (GAT)."""

    def __init__(self, in_dim: int, hidden_dim: int = 48, dropout: float = 0.25):
        super().__init__()
        self.W1 = nn.Linear(in_dim, hidden_dim, bias=False)
        self.a_src = nn.Parameter(torch.empty(hidden_dim, 1))
        self.a_dst = nn.Parameter(torch.empty(hidden_dim, 1))
        nn.init.xavier_uniform_(self.a_src)
        nn.init.xavier_uniform_(self.a_dst)
        self.norm = nn.LayerNorm(hidden_dim)
        self.skip = nn.Linear(in_dim, hidden_dim)
        self.head = nn.Linear(hidden_dim, 1)
        self.dropout = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor, adj: torch.Tensor) -> torch.Tensor:
        h = self.W1(x)
        e_src = torch.matmul(h, self.a_src)  # [N, 1]
        e_dst = torch.matmul(h, self.a_dst)  # [N, 1]
        attn_logits = F.leaky_relu(e_src + e_dst.transpose(0, 1), negative_slope=0.2)
        mask = adj > 0
        attn_logits = attn_logits.masked_fill(~mask, -1e9)
        alpha = F.softmax(attn_logits, dim=-1)
        alpha = self.dropout(alpha)
        out = torch.matmul(alpha, h) + 0.4 * self.skip(x)
        out = F.gelu(self.norm(out))
        return self.head(out).squeeze(-1)


def train_and_evaluate_gnn(
    arch: str,
    tr_df: pd.DataFrame,
    tr_truth: Mapping[str, bool],
    va_df: pd.DataFrame,
    va_truth: Mapping[str, bool],
    te_df: pd.DataFrame,
    te_truth: Mapping[str, bool],
    *,
    tr_feat_df: pd.DataFrame | None = None,
    va_feat_df: pd.DataFrame | None = None,
    te_feat_df: pd.DataFrame | None = None,
    precomputed_tensors: tuple | None = None,
    seed: int = 42,
    epochs: int = 80,
    patience: int = 15,
) -> dict[str, Any]:
    """Train a GNN strictly on the training snapshot, validate on val snapshot, score test snapshot once."""
    torch.manual_seed(seed)
    np.random.seed(seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    tr_acc = sorted(tr_truth)
    va_acc = sorted(va_truth)
    te_acc = sorted(te_truth)

    t0 = time.monotonic()
    if precomputed_tensors is not None:
        X_tr, adj_tr, y_tr, X_va, adj_va, y_va, X_te, adj_te, y_te = precomputed_tensors
    else:
        X_tr, adj_tr, y_tr, scaler, _ = build_causal_graph_tensors(
            tr_df, tr_acc, tr_truth, feature_df=tr_feat_df, fit_scaler=True
        )
        X_va, adj_va, y_va, _, _ = build_causal_graph_tensors(
            va_df, va_acc, va_truth, feature_df=va_feat_df, scaler=scaler, fit_scaler=False
        )
        X_te, adj_te, y_te, _, _ = build_causal_graph_tensors(
            te_df, te_acc, te_truth, feature_df=te_feat_df, scaler=scaler, fit_scaler=False
        )

    in_dim = X_tr.shape[1]
    if arch == "gcn":
        model: nn.Module = GraphConvNet(in_dim)
    elif arch == "graphsage":
        model = GraphSAGENet(in_dim)
    elif arch == "gat":
        model = GraphAttentionNet(in_dim)
    else:
        raise ValueError(f"Unsupported GNN architecture: {arch}")

    model = model.to(device)
    X_tr_d, adj_tr_d, y_tr_d = X_tr.to(device), adj_tr.to(device), y_tr.to(device)
    X_va_d, adj_va_d = X_va.to(device), adj_va.to(device)

    pos_cnt = float(y_tr.sum().item())
    neg_cnt = float(len(y_tr) - pos_cnt)
    pos_weight = torch.tensor([max(1.0, neg_cnt / max(1.0, pos_cnt))], device=device)
    criterion = nn.BCEWithLogitsLoss(pos_weight=pos_weight)
    optimizer = torch.optim.AdamW(model.parameters(), lr=2e-3, weight_decay=1e-3)

    best_state = copy.deepcopy(model.state_dict())
    best_val_ap = -1.0
    stale = 0
    y_va_np = y_va.numpy()

    for _epoch in range(1, epochs + 1):
        model.train()
        optimizer.zero_grad()
        logits = model(X_tr_d, adj_tr_d)[: len(tr_acc)]
        loss = criterion(logits, y_tr_d)
        loss.backward()
        nn.utils.clip_grad_norm_(model.parameters(), 2.0)
        optimizer.step()

        model.eval()
        with torch.no_grad():
            va_logits = model(X_va_d, adj_va_d)[: len(va_acc)].cpu().numpy()
            va_probs = 1.0 / (1.0 + np.exp(-np.clip(va_logits, -30.0, 30.0)))
            va_ap = float(average_precision_score(y_va_np, va_probs)) if len(np.unique(y_va_np)) > 1 else 0.0
        if va_ap > best_val_ap + 1e-4:
            best_val_ap = va_ap
            best_state = copy.deepcopy(model.state_dict())
            stale = 0
        else:
            stale += 1
            if stale >= patience:
                break

    train_ms = round((time.monotonic() - t0) * 1000.0, 2)
    model.load_state_dict(best_state)
    model.eval()

    with torch.no_grad():
        val_logits = model(X_va_d, adj_va_d)[: len(va_acc)].cpu().numpy()
        val_probs = 1.0 / (1.0 + np.exp(-np.clip(val_logits, -30.0, 30.0)))
        X_te_d, adj_te_d = X_te.to(device), adj_te.to(device)
        test_logits = model(X_te_d, adj_te_d)[: len(te_acc)].cpu().numpy()
        test_probs = 1.0 / (1.0 + np.exp(-np.clip(test_logits, -30.0, 30.0)))

    y_te_np = y_te.numpy()
    roc = float(roc_auc_score(y_te_np, test_probs)) if len(np.unique(y_te_np)) > 1 else 0.0
    pr = float(average_precision_score(y_te_np, test_probs)) if len(np.unique(y_te_np)) > 1 else 0.0

    # Validation-only post-hoc calibration (Platt / Isotonic / Temperature scaling)
    from ml.evaluation.calibration import expected_calibration_error, fit_calibrator

    y_va_int = y_va_np.astype(int)
    y_te_int = y_te_np.astype(int)

    def _brier(y_arr: np.ndarray, p_arr: np.ndarray) -> float:
        return round(float(np.mean((p_arr - y_arr) ** 2)), 4)

    # 1. Temperature scaling fitted purely on val_logits minimizing NLL
    best_temp = 1.0
    best_nll = float("inf")
    for temp in np.linspace(0.5, 5.0, 46):
        scaled_p = 1.0 / (1.0 + np.exp(-np.clip(val_logits / temp, -30.0, 30.0)))
        eps = 1e-6
        p_clip = np.clip(scaled_p, eps, 1.0 - eps)
        nll = -float(np.mean(y_va_int * np.log(p_clip) + (1 - y_va_int) * np.log(1.0 - p_clip)))
        if nll < best_nll:
            best_nll = nll
            best_temp = float(temp)

    temp_val_probs = 1.0 / (1.0 + np.exp(-np.clip(val_logits / best_temp, -30.0, 30.0)))
    temp_test_probs = 1.0 / (1.0 + np.exp(-np.clip(test_logits / best_temp, -30.0, 30.0)))

    # 2. Platt & Isotonic CV selection fitted purely on val_probs
    platt_cal = fit_calibrator(val_probs, y_va_int, method="platt", seed=seed)
    platt_val_probs = np.clip(platt_cal.predict(val_probs), 0.0, 1.0)
    platt_test_probs = np.clip(platt_cal.predict(test_probs), 0.0, 1.0)

    auto_cal = fit_calibrator(val_probs, y_va_int, method="auto", seed=seed)
    auto_val_probs = np.clip(auto_cal.predict(val_probs), 0.0, 1.0)
    auto_test_probs = np.clip(auto_cal.predict(test_probs), 0.0, 1.0)

    # Choose between temperature vs platt vs auto purely on validation Brier
    cal_candidates = [
        ("temperature_scaling", temp_val_probs, temp_test_probs),
        ("platt", platt_val_probs, platt_test_probs),
        (auto_cal.method, auto_val_probs, auto_test_probs),
    ]
    best_method, cal_val_probs, cal_test_probs = min(
        cal_candidates, key=lambda item: float(np.mean((item[1] - y_va_int) ** 2))
    )

    raw_val_ece = round(float(expected_calibration_error(y_va_int, val_probs)), 4)
    raw_test_ece = round(float(expected_calibration_error(y_te_int, test_probs)), 4)
    cal_val_ece = round(float(expected_calibration_error(y_va_int, cal_val_probs)), 4)
    cal_test_ece = round(float(expected_calibration_error(y_te_int, cal_test_probs)), 4)

    return {
        "architecture": arch,
        "device": str(device),
        "train_duration_ms": train_ms,
        "val_probs": {a: float(p) for a, p in zip(va_acc, val_probs)},
        "test_probs": {a: float(p) for a, p in zip(te_acc, test_probs)},
        "raw_val_probs": {a: float(p) for a, p in zip(va_acc, val_probs)},
        "raw_test_probs": {a: float(p) for a, p in zip(te_acc, test_probs)},
        "calibrated_val_probs": {a: float(p) for a, p in zip(va_acc, cal_val_probs)},
        "calibrated_test_probs": {a: float(p) for a, p in zip(te_acc, cal_test_probs)},
        "calibration": {
            "method": best_method,
            "temperature": round(best_temp, 3),
            "calibrated_on": "validation_split_only",
            "raw_val_ece": raw_val_ece,
            "calibrated_val_ece": cal_val_ece,
            "raw_test_ece": raw_test_ece,
            "calibrated_test_ece": cal_test_ece,
            "raw_test_brier": _brier(y_te_int, test_probs),
            "calibrated_test_brier": _brier(y_te_int, cal_test_probs),
            "temp_test_ece": round(float(expected_calibration_error(y_te_int, temp_test_probs)), 4),
            "platt_test_ece": round(float(expected_calibration_error(y_te_int, platt_test_probs)), 4),
            "auto_test_ece": round(float(expected_calibration_error(y_te_int, auto_test_probs)), 4),
            "is_raw_uncalibrated": bool(raw_test_ece > 0.12),
            "is_calibrated_acceptable": bool(cal_test_ece <= 0.12),
            "serving_guard": "NEVER_EXPOSE_RAW_GNN_SCORES_AS_CALIBRATED_PROBABILITIES",
        },
        "test_roc_auc": round(roc, 4),
        "test_pr_auc": round(pr, 4),
    }
