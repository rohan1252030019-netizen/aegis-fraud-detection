"""Mini-batch PyTorch Geometric link-level (edge) GraphSAGE+GAT model for 6GB VRAM GPUs."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from sklearn.metrics import roc_auc_score
from torch import nn
from torch_geometric.nn import GATConv, SAGEConv

from src.evaluation.metrics import (
    compute_classification_metrics,
    select_threshold_by_cost,
)
from src.utils.logging_utils import get_logger

logger = get_logger("aegis.models.gnn")


class LinkSageGatNet(nn.Module):
    """2-layer GraphSAGE -> GAT node encoder + bilinear/MLP edge classifier."""

    def __init__(
        self,
        node_in_channels: int,
        edge_in_channels: int,
        hidden_dim: int = 64,
        dropout: float = 0.2,
    ) -> None:
        super().__init__()
        self.conv1 = SAGEConv(node_in_channels, hidden_dim)
        self.conv2 = GATConv(hidden_dim, hidden_dim // 2, heads=2, concat=True, dropout=dropout)
        self.skip = nn.Linear(node_in_channels, hidden_dim)
        self.norm = nn.LayerNorm(hidden_dim)
        pair_dim = hidden_dim * 4 + edge_in_channels
        self.edge_head = nn.Sequential(
            nn.Linear(pair_dim, hidden_dim),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_dim, 1),
        )
        self.dropout = dropout

    def encode_nodes(self, x: torch.Tensor, edge_index: torch.Tensor) -> torch.Tensor:
        h = F.relu(self.conv1(x, edge_index))
        h = F.dropout(h, p=self.dropout, training=self.training)
        h = F.relu(self.conv2(h, edge_index))
        return self.norm(h + self.skip(x))

    def score_edges(
        self,
        h: torch.Tensor,
        local_src: torch.Tensor,
        local_dst: torch.Tensor,
        edge_attr: torch.Tensor,
    ) -> torch.Tensor:
        hu = h[local_src]
        hv = h[local_dst]
        feat = torch.cat([hu, hv, torch.abs(hu - hv), hu * hv, edge_attr], dim=-1)
        return self.edge_head(feat).squeeze(-1)


def _build_adj_lists(num_nodes: int, edge_index: np.ndarray) -> list[np.ndarray]:
    """Build undirected adjacency lists once on CPU for fast k-hop mini-batch sampling."""
    if edge_index.shape[1] == 0:
        return [np.empty(0, dtype=np.int64) for _ in range(num_nodes)]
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


def _sample_khop_for_edges(
    batch_src: np.ndarray,
    batch_dst: np.ndarray,
    adj: list[np.ndarray],
    num_neighbors: tuple[int, int],
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Sample a 2-hop induced subgraph around batch edge endpoints."""
    unique_seeds = np.unique(np.concatenate([batch_src, batch_dst]))
    visited: dict[int, int] = {int(nid): idx for idx, nid in enumerate(unique_seeds)}
    frontier = [int(nid) for nid in unique_seeds]
    edges_u: list[int] = []
    edges_v: list[int] = []

    for fanout in num_neighbors:
        next_frontier: list[int] = []
        for u in frontier:
            nbrs = adj[u]
            if len(nbrs) == 0:
                continue
            chosen = rng.choice(nbrs, size=fanout, replace=False) if len(nbrs) > fanout else nbrs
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
        local_idx = np.arange(len(nodes), dtype=np.int64)
        sub_edge_index = np.vstack([local_idx, local_idx])
    else:
        sub_edge_index = np.vstack(
            [np.array(edges_u, dtype=np.int64), np.array(edges_v, dtype=np.int64)]
        )
    local_src = np.array([visited[int(u)] for u in batch_src], dtype=np.int64)
    local_dst = np.array([visited[int(v)] for v in batch_dst], dtype=np.int64)
    return nodes, sub_edge_index, local_src, local_dst


def train_link_gnn_minibatch(
    node_features: np.ndarray,
    train_graph_edges: np.ndarray,
    val_graph_edges: np.ndarray,
    test_graph_edges: np.ndarray,
    train_target_edges: np.ndarray,
    train_edge_attr: np.ndarray,
    train_labels: np.ndarray,
    val_target_edges: np.ndarray,
    val_edge_attr: np.ndarray,
    val_labels: np.ndarray,
    test_target_edges: np.ndarray,
    test_edge_attr: np.ndarray,
    test_labels: np.ndarray,
    *,
    hidden_dim: int = 64,
    epochs: int = 8,
    batch_size: int = 2048,
    lr: float = 0.002,
    num_neighbors: tuple[int, int] = (10, 6),
    patience: int = 3,
    seed: int = 42,
    missed_fraud_cost: float = 20.0,
    false_alert_cost: float = 1.0,
    max_train_edges_per_epoch: int = 120_000,
    checkpoint_path: Path | None = None,
) -> dict[str, Any]:
    """Train LinkSageGatNet using past-only message-passing graphs per split."""
    rng = np.random.default_rng(seed)
    torch.manual_seed(seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    use_amp = device.type == "cuda"

    num_nodes = node_features.shape[0]
    x_cpu = np.nan_to_num(np.asarray(node_features, dtype=np.float32), nan=0.0, posinf=10.0, neginf=-10.0)
    train_edge_attr = np.clip(np.nan_to_num(np.asarray(train_edge_attr, dtype=np.float32), nan=0.0), -10.0, 10.0)
    val_edge_attr = np.clip(np.nan_to_num(np.asarray(val_edge_attr, dtype=np.float32), nan=0.0), -10.0, 10.0)
    test_edge_attr = np.clip(np.nan_to_num(np.asarray(test_edge_attr, dtype=np.float32), nan=0.0), -10.0, 10.0)

    adj_train = _build_adj_lists(num_nodes, train_graph_edges)
    adj_val = _build_adj_lists(num_nodes, val_graph_edges)
    adj_test = _build_adj_lists(num_nodes, test_graph_edges)

    pos_idx = np.where(train_labels == 1)[0]
    neg_idx = np.where(train_labels == 0)[0]
    neg_to_pos_ratio = float(len(neg_idx) / max(1, len(pos_idx)))
    pos_weight = torch.tensor([min(15.0, max(1.0, neg_to_pos_ratio / 5.0))], device=device)

    model = LinkSageGatNet(
        node_in_channels=x_cpu.shape[1],
        edge_in_channels=train_edge_attr.shape[1],
        hidden_dim=hidden_dim,
    ).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    criterion = nn.BCEWithLogitsLoss(pos_weight=pos_weight)
    amp_dtype = torch.bfloat16 if use_amp else torch.float32

    def _predict_edges(
        target_edges: np.ndarray,
        edge_attr: np.ndarray,
        adj_list: list[np.ndarray],
    ) -> np.ndarray:
        model.eval()
        n_e = target_edges.shape[1]
        probs = np.zeros(n_e, dtype=np.float64)
        with torch.no_grad():
            for start in range(0, n_e, batch_size):
                end = min(n_e, start + batch_size)
                b_src = target_edges[0, start:end]
                b_dst = target_edges[1, start:end]
                sub_nodes, sub_edges, l_src, l_dst = _sample_khop_for_edges(
                    b_src, b_dst, adj_list, num_neighbors, rng
                )
                xb = torch.from_numpy(x_cpu[sub_nodes]).to(device, non_blocking=True)
                eb = torch.from_numpy(sub_edges).to(device, non_blocking=True)
                ea = torch.from_numpy(edge_attr[start:end]).to(device, non_blocking=True)
                ls = torch.from_numpy(l_src).to(device, non_blocking=True)
                ld = torch.from_numpy(l_dst).to(device, non_blocking=True)
                with torch.amp.autocast("cuda", dtype=amp_dtype, enabled=use_amp):
                    h = model.encode_nodes(xb, eb)
                    logits = model.score_edges(h, ls, ld, ea)
                probs[start:end] = torch.sigmoid(logits).float().cpu().numpy()
        return probs

    best_val_pr = -1.0
    best_state: dict[str, torch.Tensor] | None = None
    no_improve = 0
    history: list[dict[str, float]] = []

    for epoch in range(1, epochs + 1):
        model.train()
        # Keep 100% of positive edges + bounded random negative sample per epoch for fast convergence.
        if len(train_labels) > max_train_edges_per_epoch and len(pos_idx) > 0:
            n_neg_keep = min(len(neg_idx), max(len(pos_idx) * 15, max_train_edges_per_epoch - len(pos_idx)))
            sampled_neg = rng.choice(neg_idx, size=n_neg_keep, replace=False)
            epoch_idx = rng.permutation(np.concatenate([pos_idx, sampled_neg]))
        else:
            epoch_idx = rng.permutation(len(train_labels))

        epoch_loss = 0.0
        steps = 0
        train_logits_list: list[np.ndarray] = []
        train_y_list: list[np.ndarray] = []

        for start in range(0, len(epoch_idx), batch_size):
            b_idx = epoch_idx[start : start + batch_size]
            b_src = train_target_edges[0, b_idx]
            b_dst = train_target_edges[1, b_idx]
            sub_nodes, sub_edges, l_src, l_dst = _sample_khop_for_edges(
                b_src, b_dst, adj_train, num_neighbors, rng
            )
            xb = torch.from_numpy(x_cpu[sub_nodes]).to(device, non_blocking=True)
            eb = torch.from_numpy(sub_edges).to(device, non_blocking=True)
            ea = torch.from_numpy(train_edge_attr[b_idx]).to(device, non_blocking=True)
            ls = torch.from_numpy(l_src).to(device, non_blocking=True)
            ld = torch.from_numpy(l_dst).to(device, non_blocking=True)
            yb = torch.from_numpy(train_labels[b_idx].astype(np.float32)).to(device)

            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast("cuda", dtype=amp_dtype, enabled=use_amp):
                h = model.encode_nodes(xb, eb)
                logits = model.score_edges(h, ls, ld, ea)
                loss = criterion(logits, yb)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), max_norm=2.0)
            optimizer.step()

            epoch_loss += float(loss.detach().cpu())
            steps += 1
            if len(train_logits_list) < 20:
                train_logits_list.append(torch.sigmoid(logits.detach()).float().cpu().numpy())
                train_y_list.append(train_labels[b_idx])

        tr_p = np.nan_to_num(
            np.concatenate(train_logits_list) if train_logits_list else np.zeros(1),
            nan=0.5,
        )
        tr_y = np.concatenate(train_y_list) if train_y_list else np.zeros(1)
        train_auc = float(roc_auc_score(tr_y, tr_p)) if len(np.unique(tr_y)) >= 2 else 0.5

        val_prob = _predict_edges(val_target_edges, val_edge_attr, adj_val)
        val_metrics = compute_classification_metrics(val_labels, val_prob, threshold=0.5)
        avg_loss = epoch_loss / max(1, steps)
        history.append(
            {
                "epoch": float(epoch),
                "loss": round(avg_loss, 4),
                "train_roc_auc": round(train_auc, 4),
                "val_pr_auc": round(val_metrics["pr_auc"], 4),
                "val_roc_auc": round(val_metrics["roc_auc"], 4),
            }
        )
        logger.info(
            "LinkGNN epoch %d/%d | loss=%.4f | train_roc_auc=%.4f | val_pr_auc=%.4f | val_roc_auc=%.4f",
            epoch,
            epochs,
            avg_loss,
            train_auc,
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
                logger.info("LinkGNN early stopping at epoch %d", epoch)
                break

    if best_state is not None:
        model.load_state_dict({k: v.to(device) for k, v in best_state.items()})

    if checkpoint_path is not None:
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        torch.save(
            {
                "state_dict": best_state or model.state_dict(),
                "node_in_channels": x_cpu.shape[1],
                "edge_in_channels": train_edge_attr.shape[1],
                "hidden_dim": hidden_dim,
            },
            checkpoint_path,
        )

    val_prob_final = _predict_edges(val_target_edges, val_edge_attr, adj_val)
    thresh, _ = select_threshold_by_cost(
        val_labels,
        val_prob_final,
        missed_fraud_cost=missed_fraud_cost,
        false_alert_cost=false_alert_cost,
    )
    test_prob = _predict_edges(test_target_edges, test_edge_attr, adj_test)
    val_metrics = compute_classification_metrics(val_labels, val_prob_final, threshold=thresh)
    test_metrics = compute_classification_metrics(test_labels, test_prob, threshold=thresh)

    return {
        "device": "cuda" if use_amp else "cpu",
        "history": history,
        "val": val_metrics,
        "test": test_metrics,
        "val_probs": val_prob_final,
        "test_probs": test_prob,
        "threshold": thresh,
    }
