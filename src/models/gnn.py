"""Mini-batch PyTorch Geometric GraphSAGE+GAT model for 6GB VRAM GPUs."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn
from torch_geometric.nn import GATConv, SAGEConv

from src.evaluation.metrics import (
    compute_classification_metrics,
    select_threshold_by_cost,
)
from src.utils.logging_utils import get_logger

logger = get_logger("aegis.models.gnn")


class HybridSageGatNet(nn.Module):
    """2-layer GraphSAGE -> GAT -> residual linear head for account-level risk scoring."""

    def __init__(self, in_channels: int, hidden_dim: int = 64, dropout: float = 0.2) -> None:
        super().__init__()
        self.conv1 = SAGEConv(in_channels, hidden_dim)
        self.conv2 = GATConv(hidden_dim, hidden_dim // 2, heads=2, concat=True, dropout=dropout)
        self.skip = nn.Linear(in_channels, hidden_dim)
        self.head = nn.Sequential(
            nn.Linear(hidden_dim, hidden_dim // 2),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_dim // 2, 1),
        )
        self.dropout = dropout

    def forward(self, x: torch.Tensor, edge_index: torch.Tensor) -> torch.Tensor:
        h = F.relu(self.conv1(x, edge_index))
        h = F.dropout(h, p=self.dropout, training=self.training)
        h = F.relu(self.conv2(h, edge_index))
        h = h + self.skip(x)
        return self.head(h).squeeze(-1)


def _build_adj_lists(num_nodes: int, edge_index: np.ndarray) -> list[np.ndarray]:
    """Build undirected adjacency lists once on CPU for fast k-hop mini-batch sampling."""
    src = edge_index[0]
    dst = edge_index[1]
    both_src = np.concatenate([src, dst])
    both_dst = np.concatenate([dst, src])
    order = np.argsort(both_src, kind="mergesort")
    sorted_src = both_src[order]
    sorted_dst = both_dst[order]
    counts = np.bincount(sorted_src, minlength=num_nodes)
    offsets = np.zeros(num_nodes + 1, dtype=np.int64)
    np.cumsum(counts, out=offsets[1:])
    return [sorted_dst[offsets[i] : offsets[i + 1]] for i in range(num_nodes)]


def _sample_khop_subgraph(
    seed_nodes: np.ndarray,
    adj: list[np.ndarray],
    num_neighbors: tuple[int, int],
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, int]:
    """Sample a 2-hop induced subgraph for mini-batch GNN training/inference."""
    seed_list = seed_nodes.tolist()
    visited: dict[int, int] = {nid: idx for idx, nid in enumerate(seed_list)}
    frontier = list(seed_list)
    edges_u: list[int] = []
    edges_v: list[int] = []

    for fanout in num_neighbors:
        next_frontier: list[int] = []
        for u in frontier:
            nbrs = adj[u]
            if len(nbrs) == 0:
                continue
            if len(nbrs) > fanout:
                chosen = rng.choice(nbrs, size=fanout, replace=False)
            else:
                chosen = nbrs
            u_local = visited[u]
            for v in chosen.tolist():
                if v not in visited:
                    visited[v] = len(visited)
                    next_frontier.append(v)
                v_local = visited[v]
                edges_u.append(v_local)
                edges_v.append(u_local)
        frontier = next_frontier

    nodes = np.fromiter(visited.keys(), dtype=np.int64, count=len(visited))
    if not edges_u:
        # Self-loops for isolated seed batch
        n_seed = len(seed_list)
        local_idx = np.arange(n_seed, dtype=np.int64)
        edge_arr = np.vstack([local_idx, local_idx])
    else:
        edge_arr = np.vstack([np.array(edges_u, dtype=np.int64), np.array(edges_v, dtype=np.int64)])
    return nodes, edge_arr, len(seed_list)


def train_gnn_minibatch(
    node_features: np.ndarray,
    edge_index: np.ndarray,
    node_labels: np.ndarray,
    train_mask: np.ndarray,
    val_mask: np.ndarray,
    test_mask: np.ndarray,
    *,
    hidden_dim: int = 64,
    epochs: int = 8,
    batch_size: int = 2048,
    lr: float = 0.002,
    num_neighbors: tuple[int, int] = (12, 8),
    patience: int = 3,
    seed: int = 42,
    missed_fraud_cost: float = 20.0,
    false_alert_cost: float = 1.0,
    checkpoint_path: Path | None = None,
) -> dict[str, Any]:
    """Train HybridSageGatNet with mini-batch neighbor sampling and mixed precision."""
    rng = np.random.default_rng(seed)
    torch.manual_seed(seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_amp = device.type == "cuda"

    num_nodes = node_features.shape[0]
    adj = _build_adj_lists(num_nodes, edge_index)
    x_cpu = np.asarray(node_features, dtype=np.float32)

    train_idx = np.where(train_mask)[0]
    val_idx = np.where(val_mask)[0]
    test_idx = np.where(test_mask)[0]

    pos_cnt = float(np.sum(node_labels[train_idx] == 1))
    neg_cnt = float(np.sum(node_labels[train_idx] == 0))
    pos_weight = torch.tensor([min(40.0, max(1.0, neg_cnt / max(1.0, pos_cnt)))], device=device)

    model = HybridSageGatNet(in_channels=x_cpu.shape[1], hidden_dim=hidden_dim).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    criterion = nn.BCEWithLogitsLoss(pos_weight=pos_weight)
    scaler = torch.amp.GradScaler("cuda", enabled=use_amp)

    def _predict_indices(indices: np.ndarray) -> np.ndarray:
        model.eval()
        probs = np.zeros(len(indices), dtype=np.float64)
        with torch.no_grad():
            for start in range(0, len(indices), batch_size):
                batch_nodes = indices[start : start + batch_size]
                sub_nodes, sub_edges, n_seed = _sample_khop_subgraph(
                    batch_nodes, adj, num_neighbors, rng
                )
                xb = torch.from_numpy(x_cpu[sub_nodes]).to(device, non_blocking=True)
                eb = torch.from_numpy(sub_edges).to(device, non_blocking=True)
                with torch.amp.autocast("cuda", enabled=use_amp):
                    logits = model(xb, eb)[:n_seed]
                probs[start : start + n_seed] = torch.sigmoid(logits).float().cpu().numpy()
        return probs

    best_val_pr = -1.0
    best_state: dict[str, torch.Tensor] | None = None
    no_improve = 0

    for epoch in range(1, epochs + 1):
        model.train()
        perm = rng.permutation(train_idx)
        epoch_loss = 0.0
        steps = 0
        for start in range(0, len(perm), batch_size):
            batch_nodes = perm[start : start + batch_size]
            sub_nodes, sub_edges, n_seed = _sample_khop_subgraph(
                batch_nodes, adj, num_neighbors, rng
            )
            xb = torch.from_numpy(x_cpu[sub_nodes]).to(device, non_blocking=True)
            eb = torch.from_numpy(sub_edges).to(device, non_blocking=True)
            yb = torch.from_numpy(node_labels[batch_nodes].astype(np.float32)).to(device)

            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast("cuda", enabled=use_amp):
                logits = model(xb, eb)[:n_seed]
                loss = criterion(logits, yb)
            scaler.scale(loss).backward()
            scaler.step(optimizer)
            scaler.update()

            epoch_loss += float(loss.detach().cpu())
            steps += 1

        val_prob = _predict_indices(val_idx)
        val_metrics = compute_classification_metrics(node_labels[val_idx], val_prob, threshold=0.5)
        logger.info(
            "GNN epoch %d/%d | loss=%.4f | val_pr_auc=%.4f | val_roc_auc=%.4f",
            epoch,
            epochs,
            epoch_loss / max(1, steps),
            val_metrics["pr_auc"],
            val_metrics["roc_auc"],
        )
        if val_metrics["pr_auc"] > best_val_pr:
            best_val_pr = val_metrics["pr_auc"]
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            no_improve = 0
        else:
            no_improve += 1
            if no_improve >= patience:
                logger.info("GNN early stopping at epoch %d", epoch)
                break

    if best_state is not None:
        model.load_state_dict({k: v.to(device) for k, v in best_state.items()})

    if checkpoint_path is not None:
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        torch.save(
            {"state_dict": best_state or model.state_dict(), "in_channels": x_cpu.shape[1], "hidden_dim": hidden_dim},
            checkpoint_path,
        )

    val_prob_final = _predict_indices(val_idx)
    thresh, _ = select_threshold_by_cost(
        node_labels[val_idx],
        val_prob_final,
        missed_fraud_cost=missed_fraud_cost,
        false_alert_cost=false_alert_cost,
    )
    test_prob = _predict_indices(test_idx)
    test_metrics = compute_classification_metrics(node_labels[test_idx], test_prob, threshold=thresh)
    val_metrics = compute_classification_metrics(node_labels[val_idx], val_prob_final, threshold=thresh)

    return {
        "device": "cuda" if use_amp else "cpu",
        "val": val_metrics,
        "test": test_metrics,
        "val_probs": val_prob_final,
        "test_probs": test_prob,
        "threshold": thresh,
    }
