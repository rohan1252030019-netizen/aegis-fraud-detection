"""AEGIS — Serving-Grade Live GNN Inference Service (Hybrid SAGE->GAT->SAGE).

Design Guarantees:
1. SHA-256 & runtime provenance verified via `ml.model_store.verify_artifact` (`ModelRegistry`).
   Tampered or missing checkpoints fail closed (`gnn_score=None`, `status="gnn_unavailable"`).
2. Bounded per-org K-hop + recent-N-days subgraph extraction (`build_bounded_account_subgraph`)
   prevents full-graph rebuilds on every API / Celery request.
3. Explicit inference latency budget (`timeout_ms=300.0` default); deadline overruns return
   `status="gnn_unavailable"` (`unavailable_reason="LATENCY_BUDGET_EXCEEDED"`), never throwing.
4. Deterministic node ordering & `eval()` inference; returns calibrated `gnn_score` (0..1)
   plus top GAT neighbor attention weights for analyst explainability.
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass, field
from datetime import timedelta
import math
from pathlib import Path
import threading
import time
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
from sklearn.preprocessing import RobustScaler
import torch

from ml.features.extractor_v2 import FEATURE_NAMES_V2, FEATURE_SCHEMA_VERSION, FeatureExtractorV2
from ml.graph.gnn_model import HybridGraphSAGEGATNet, build_causal_graph_tensors
from ml.model_store import MODEL_DIR, artifact_paths, verify_artifact


@dataclass
class GNNPredictionResult:
    account_id: str
    gnn_score: float | None = None  # Calibrated probability [0, 1]; None when unavailable/timeout
    gnn_risk_score_100: float | None = None
    gnn_version: str = "1.0.0"
    model_key: str = "gnn_hybrid_sage_gat"
    status: str = "gnn_unavailable"  # VERIFIED | gnn_unavailable | DISABLED | INSUFFICIENT_TOPOLOGY
    unavailable_reason: str = ""
    top_neighbor_attentions: list[dict[str, Any]] = field(default_factory=list)
    latency_ms: float = 0.0
    subgraph_nodes: int = 0
    subgraph_edges: int = 0
    calibration_status: str = "UNAVAILABLE"
    stacker_weights: dict[str, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "gnn_score": self.gnn_score,
            "gnn_risk_score_100": self.gnn_risk_score_100,
            "gnn_version": self.gnn_version,
            "model_key": self.model_key,
            "status": self.status,
            "unavailable_reason": self.unavailable_reason,
            "top_neighbor_attentions": self.top_neighbor_attentions,
            "latency_ms": self.latency_ms,
            "subgraph_nodes": self.subgraph_nodes,
            "subgraph_edges": self.subgraph_edges,
            "calibration_status": self.calibration_status,
            "stacker_weights": self.stacker_weights,
        }


def build_bounded_account_subgraph(
    df: pd.DataFrame,
    target_accounts: Sequence[str],
    *,
    lookback_days: int = 30,
    hops: int = 2,
    max_nodes: int = 250,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Extract a bounded recent-N-days, K-hop subgraph around `target_accounts`.

    Deterministic ordering guarantees reproducible tensors and inference scores.
    """
    if df is None or df.empty or not target_accounts:
        return pd.DataFrame(), {"nodes": 0, "edges": 0}

    work = df
    if "timestamp" in work.columns and lookback_days > 0:
        ts = pd.to_datetime(work["timestamp"], errors="coerce", utc=True)
        valid_ts = ts.dropna()
        if not valid_ts.empty:
            cutoff = valid_ts.max() - timedelta(days=int(lookback_days))
            mask = ts >= cutoff
            filtered = work.loc[mask]
            if not filtered.empty:
                work = filtered

    # Build deterministic undirected adjacency lookup for bounded K-hop expansion
    nbrs: dict[str, set[str]] = {}
    src_col = work["sender_account_id"].astype(str).tolist()
    dst_col = work["receiver_account_id"].astype(str).tolist()
    for u, v in zip(src_col, dst_col):
        nbrs.setdefault(u, set()).add(v)
        nbrs.setdefault(v, set()).add(u)

    visited: list[str] = []
    seen: set[str] = set()
    queue: deque[tuple[str, int]] = deque()
    for acc in sorted(set(str(a) for a in target_accounts)):
        seen.add(acc)
        visited.append(acc)
        queue.append((acc, 0))

    cap = max(len(visited), int(max_nodes))
    while queue and len(visited) < cap:
        curr, depth = queue.popleft()
        if depth >= max(1, int(hops)):
            continue
        for nxt in sorted(nbrs.get(curr, ())):
            if nxt not in seen:
                seen.add(nxt)
                visited.append(nxt)
                if len(visited) >= cap:
                    break
                queue.append((nxt, depth + 1))

    sub_mask = work["sender_account_id"].astype(str).isin(seen) & work["receiver_account_id"].astype(str).isin(seen)
    sub_df = work.loc[sub_mask].copy().reset_index(drop=True)
    return sub_df, {"nodes": len(seen), "edges": int(len(sub_df))}


def _apply_saved_calibration(raw_prob: float, cal_spec: Mapping[str, Any] | None) -> float:
    p = float(min(1.0, max(0.0, raw_prob)))
    if not cal_spec:
        return p
    method = str(cal_spec.get("method", "none")).lower()
    if method == "constant" and cal_spec.get("constant") is not None:
        return float(min(1.0, max(0.0, float(cal_spec["constant"]))))
    if method == "isotonic" and cal_spec.get("x_thresholds") and cal_spec.get("y_thresholds"):
        xs = np.asarray(cal_spec["x_thresholds"], dtype=float)
        ys = np.asarray(cal_spec["y_thresholds"], dtype=float)
        return float(np.clip(np.interp(p, xs, ys), 0.0, 1.0))
    if method == "platt" and ("coefficient" in cal_spec or "coef" in cal_spec) and "intercept" in cal_spec:
        mean = float(cal_spec.get("mean", 0.0))
        scale = float(cal_spec.get("scale", 1.0)) or 1.0
        coef = float(cal_spec.get("coefficient", cal_spec.get("coef", 1.0)))
        z_raw = (p - mean) / scale
        z = coef * z_raw + float(cal_spec["intercept"])
        z = max(-30.0, min(30.0, z))
        return float(1.0 / (1.0 + math.exp(-z)))
    return p


class LiveGNNService:
    """Lazy-loading, SHA-256 verified, timeout-bounded Hybrid SAGE-GAT inference engine."""

    def __init__(self, model_dir: str | Path | None = None, *, default_timeout_ms: float = 300.0):
        self.model_dir = str(model_dir or MODEL_DIR)
        self.model_path, self.meta_path = artifact_paths(
            self.model_dir, "gnn_sage_gat.pt", "gnn_sage_gat_meta.json"
        )
        self.default_timeout_ms = float(default_timeout_ms)
        self._lock = threading.Lock()
        self._loaded_sha: str | None = None
        self._model: HybridGraphSAGEGATNet | None = None
        self._scaler: RobustScaler | None = None
        self._meta: dict[str, Any] = {}
        self._checkpoint: dict[str, Any] = {}
        self._provenance: dict[str, Any] = {}
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="aegis-gnn")

    def _ensure_loaded(self) -> tuple[bool, str, str]:
        """Lazy load and verify SHA-256 + schema on every first load or file change."""
        with self._lock:
            status = verify_artifact(self.model_path, self.meta_path)
            self._provenance = status.to_dict()
            if status.status != "VERIFIED":
                self._model = None
                self._loaded_sha = None
                return False, status.status, status.reason

            if self._model is not None and self._loaded_sha == status.sha256:
                return True, "VERIFIED", ""

            try:
                ckpt = torch.load(self.model_path, map_location="cpu", weights_only=True)
                if not isinstance(ckpt, dict) or ckpt.get("architecture") != "HybridGraphSAGEGATNet":
                    raise TypeError("Unsupported or invalid GNN checkpoint structure.")
                if ckpt.get("feature_schema_version") != FEATURE_SCHEMA_VERSION:
                    raise ValueError(
                        f"Feature schema mismatch: {ckpt.get('feature_schema_version')} != {FEATURE_SCHEMA_VERSION}"
                    )

                in_dim = int(ckpt.get("in_dim", len(FEATURE_NAMES_V2)))
                hidden_dim = int(ckpt.get("hidden_dim", 64))
                dropout = float(ckpt.get("dropout", 0.25))
                model = HybridGraphSAGEGATNet(in_dim=in_dim, hidden_dim=hidden_dim, dropout=dropout)
                model.load_state_dict(ckpt["state_dict"])
                model.eval()

                scaler = RobustScaler()
                scaler.center_ = np.asarray(ckpt["scaler_center"], dtype=np.float32)
                scaler.scale_ = np.asarray(ckpt["scaler_scale"], dtype=np.float32)

                self._model = model
                self._scaler = scaler
                self._checkpoint = ckpt
                self._meta = status.metadata or {}
                self._loaded_sha = status.sha256
                return True, "VERIFIED", ""
            except Exception as exc:
                self._model = None
                self._loaded_sha = None
                return False, "CORRUPT_ARTIFACT", f"Failed to load GNN checkpoint: {type(exc).__name__}: {exc}"

    def provenance(self) -> dict[str, Any]:
        self._ensure_loaded()
        return dict(self._provenance)

    def _run_forward(
        self,
        accounts: Sequence[str],
        df: pd.DataFrame,
        *,
        lookback_days: int,
        hops: int,
        max_nodes: int,
        deadline: float,
    ) -> dict[str, GNNPredictionResult]:
        t0 = time.monotonic()
        ver = str(self._meta.get("version") or self._checkpoint.get("version") or "1.0.0")
        cal_spec = self._checkpoint.get("calibration")
        stacker = self._checkpoint.get("stacker_weights")

        if time.monotonic() > deadline:
            return {
                a: GNNPredictionResult(
                    account_id=a,
                    gnn_version=ver,
                    status="gnn_unavailable",
                    unavailable_reason="LATENCY_BUDGET_EXCEEDED",
                    latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                )
                for a in accounts
            }

        sub_df, graph_stats = build_bounded_account_subgraph(
            df,
            accounts,
            lookback_days=lookback_days,
            hops=hops,
            max_nodes=max_nodes,
        )
        if sub_df.empty or graph_stats["edges"] == 0:
            return {
                a: GNNPredictionResult(
                    account_id=a,
                    gnn_version=ver,
                    status="INSUFFICIENT_TOPOLOGY",
                    unavailable_reason="No graph edges in bounded window.",
                    latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                    subgraph_nodes=graph_stats["nodes"],
                    subgraph_edges=0,
                )
                for a in accounts
            }

        if time.monotonic() > deadline:
            return {
                a: GNNPredictionResult(
                    account_id=a,
                    gnn_version=ver,
                    status="gnn_unavailable",
                    unavailable_reason="LATENCY_BUDGET_EXCEEDED",
                    latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                    subgraph_nodes=graph_stats["nodes"],
                    subgraph_edges=graph_stats["edges"],
                )
                for a in accounts
            }

        ordered_targets = list(accounts)
        all_nodes = sorted(
            set(sub_df["sender_account_id"].astype(str)).union(sub_df["receiver_account_id"].astype(str))
        )
        feat_df = FeatureExtractorV2.extract_batch(sub_df, all_nodes)
        X, adj, _, _, node_idx = build_causal_graph_tensors(
            sub_df,
            ordered_targets,
            feature_df=feat_df,
            scaler=self._scaler,
            fit_scaler=False,
        )

        if time.monotonic() > deadline:
            return {
                a: GNNPredictionResult(
                    account_id=a,
                    gnn_version=ver,
                    status="gnn_unavailable",
                    unavailable_reason="LATENCY_BUDGET_EXCEEDED",
                    latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                    subgraph_nodes=int(X.shape[0]),
                    subgraph_edges=graph_stats["edges"],
                )
                for a in accounts
            }

        assert self._model is not None  # noqa: S101 - invariant checked inside trusted serving path
        idx_to_node = {idx: name for name, idx in node_idx.items()}
        with torch.no_grad():
            logits, attn = self._model.forward_with_attention(X, adj)
            logits_np = logits.cpu().numpy()
            attn_np = attn.cpu().numpy()

        total_ms = round((time.monotonic() - t0) * 1000.0, 2)
        if time.monotonic() > deadline:
            return {
                a: GNNPredictionResult(
                    account_id=a,
                    gnn_version=ver,
                    status="gnn_unavailable",
                    unavailable_reason="LATENCY_BUDGET_EXCEEDED",
                    latency_ms=total_ms,
                    subgraph_nodes=int(X.shape[0]),
                    subgraph_edges=graph_stats["edges"],
                )
                for a in accounts
            }

        results: dict[str, GNNPredictionResult] = {}
        for acc in ordered_targets:
            i = node_idx.get(acc)
            if i is None:
                results[acc] = GNNPredictionResult(
                    account_id=acc,
                    gnn_version=ver,
                    status="INSUFFICIENT_TOPOLOGY",
                    unavailable_reason="Account missing in bounded subgraph.",
                    latency_ms=total_ms,
                    subgraph_nodes=int(X.shape[0]),
                    subgraph_edges=graph_stats["edges"],
                )
                continue

            raw_logit = float(np.clip(logits_np[i], -30.0, 30.0))
            raw_p = 1.0 / (1.0 + math.exp(-raw_logit))
            cal_p = round(_apply_saved_calibration(raw_p, cal_spec), 6)

            row_attn = attn_np[i]
            nbr_indices = np.argsort(row_attn)[::-1]
            top_neighbors: list[dict[str, Any]] = []
            for j in nbr_indices:
                j_int = int(j)
                if j_int == i:
                    continue
                w = float(row_attn[j_int])
                if w <= 1e-4 or float(adj[i, j_int].item()) <= 0.0:
                    continue
                top_neighbors.append({
                    "neighbor_account_id": idx_to_node.get(j_int, f"node_{j_int}"),
                    "attention_weight": round(w, 4),
                })
                if len(top_neighbors) >= 5:
                    break

            results[acc] = GNNPredictionResult(
                account_id=acc,
                gnn_score=cal_p,
                gnn_risk_score_100=round(cal_p * 100.0, 2),
                gnn_version=ver,
                status="VERIFIED",
                top_neighbor_attentions=top_neighbors,
                latency_ms=total_ms,
                subgraph_nodes=int(X.shape[0]),
                subgraph_edges=graph_stats["edges"],
                calibration_status=str((cal_spec or {}).get("method", "none")).upper(),
                stacker_weights=dict(stacker) if isinstance(stacker, dict) else None,
            )
        return results

    def score_accounts_batch(
        self,
        accounts: Sequence[str],
        df: pd.DataFrame,
        *,
        timeout_ms: float | None = None,
        lookback_days: int = 30,
        hops: int = 2,
        max_nodes: int = 250,
    ) -> dict[str, GNNPredictionResult]:
        """Score a batch of target accounts with SHA-256 verification and strict timeout budget."""
        t_start = time.monotonic()
        acc_list = [str(a) for a in accounts]
        if not acc_list:
            return {}

        ok, load_status, reason = self._ensure_loaded()
        if not ok:
            return {
                a: GNNPredictionResult(
                    account_id=a,
                    status="gnn_unavailable",
                    unavailable_reason=f"{load_status}: {reason}",
                    latency_ms=round((time.monotonic() - t_start) * 1000.0, 2),
                )
                for a in acc_list
            }

        budget_ms = float(self.default_timeout_ms if timeout_ms is None else timeout_ms)
        if budget_ms <= 0.0:
            return {
                a: GNNPredictionResult(
                    account_id=a,
                    gnn_version=str(self._meta.get("version") or "1.0.0"),
                    status="gnn_unavailable",
                    unavailable_reason="LATENCY_BUDGET_EXCEEDED",
                    latency_ms=0.0,
                )
                for a in acc_list
            }

        t_infer_start = time.monotonic()
        deadline = t_infer_start + (budget_ms / 1000.0)
        fut = self._executor.submit(
            self._run_forward,
            acc_list,
            df,
            lookback_days=lookback_days,
            hops=hops,
            max_nodes=max_nodes,
            deadline=deadline,
        )
        try:
            return fut.result(timeout=max(0.001, budget_ms / 1000.0))
        except FuturesTimeoutError:
            return {
                a: GNNPredictionResult(
                    account_id=a,
                    gnn_version=str(self._meta.get("version") or "1.0.0"),
                    status="gnn_unavailable",
                    unavailable_reason="LATENCY_BUDGET_EXCEEDED",
                    latency_ms=round((time.monotonic() - t_start) * 1000.0, 2),
                )
                for a in acc_list
            }
        except Exception as exc:
            return {
                a: GNNPredictionResult(
                    account_id=a,
                    gnn_version=str(self._meta.get("version") or "1.0.0"),
                    status="gnn_unavailable",
                    unavailable_reason=f"INFERENCE_ERROR: {type(exc).__name__}",
                    latency_ms=round((time.monotonic() - t_start) * 1000.0, 2),
                )
                for a in acc_list
            }

    def score_account(
        self,
        account_id: str,
        df: pd.DataFrame,
        *,
        timeout_ms: float | None = None,
        lookback_days: int = 30,
        hops: int = 2,
        max_nodes: int = 250,
    ) -> GNNPredictionResult:
        res = self.score_accounts_batch(
            [account_id],
            df,
            timeout_ms=timeout_ms,
            lookback_days=lookback_days,
            hops=hops,
            max_nodes=max_nodes,
        )
        return res[str(account_id)]
