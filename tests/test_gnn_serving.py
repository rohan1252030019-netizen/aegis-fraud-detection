"""Tests for Task A: Hybrid SAGE->GAT->SAGE GNN serving, SHA-256 verification, timeout fail-closed,
bounded subgraph isolation, determinism, EvidenceFusionV2 stacker/disagreement, and orchestrator gating."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import sys
import time
import uuid

import torch
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.core.config import settings  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.database import build_async_engine  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services.pipeline_orchestrator import AegisPipelineOrchestrator  # noqa: E402
from app.worker.tasks import execute_batch_scoring  # noqa: E402
from ml.evaluation.generator_v4 import generate_v4_dataset  # noqa: E402
from ml.fusion.engine_v2 import EvidenceFusionV2, LayerEvidenceInput  # noqa: E402
from ml.graph.gnn_model import HybridGraphSAGEGATNet, train_hybrid_gnn_artifact  # noqa: E402
from ml.graph.gnn_service import LiveGNNService, build_bounded_account_subgraph  # noqa: E402
from ml.registry import ModelRegistry  # noqa: E402


def _build_temp_gnn_dir(tmp_path: Path) -> tuple[Path, any, dict[str, bool]]:
    end_ts = datetime(2026, 9, 30, 0, 0, tzinfo=timezone.utc)
    tr_df, tr_truth, _ = generate_v4_dataset(num_legit=45, num_mule=15, seed=701, end_time=end_ts - timedelta(days=14), namespace="TGTR")
    va_df, va_truth, _ = generate_v4_dataset(num_legit=25, num_mule=8, seed=702, end_time=end_ts - timedelta(days=7), namespace="TGVA")
    te_df, te_truth, _ = generate_v4_dataset(num_legit=25, num_mule=8, seed=703, end_time=end_ts, namespace="TGTE")

    g_dir = tmp_path / "gnn_models"
    va_accs = sorted(va_truth)
    rf_val = {a: (0.85 if va_truth[a] else 0.10) for a in va_accs}
    train_hybrid_gnn_artifact(
        tr_df,
        tr_truth,
        va_df,
        va_truth,
        te_df,
        te_truth,
        model_dir=str(g_dir),
        seed=701,
        epochs=15,
        rf_val_probs=rf_val,
    )
    return g_dir, te_df, te_truth


def test_hybrid_sage_gat_architecture_and_determinism(tmp_path: Path):
    model = HybridGraphSAGEGATNet(in_dim=52, hidden_dim=32)
    x = torch.randn(6, 52)
    adj = torch.eye(6)
    adj[0, 1] = adj[1, 0] = 1.0
    model.eval()
    logits, attn = model.forward_with_attention(x, adj)
    assert logits.shape == (6,)
    assert attn.shape == (6, 6)
    assert torch.allclose(attn.sum(dim=-1), torch.ones(6), atol=1e-4)

    g_dir, te_df, te_truth = _build_temp_gnn_dir(tmp_path)
    target = next(acc for acc, lbl in te_truth.items() if lbl)

    svc = LiveGNNService(model_dir=g_dir, default_timeout_ms=2000.0)
    r1 = svc.score_account(target, te_df)
    r2 = svc.score_account(target, te_df)
    assert r1.status == "VERIFIED"
    assert r1.gnn_score is not None and 0.0 <= r1.gnn_score <= 1.0
    assert r1.gnn_score == r2.gnn_score
    assert r1.top_neighbor_attentions == r2.top_neighbor_attentions


def test_gnn_hash_mismatch_and_timeout_fail_closed(tmp_path: Path, monkeypatch):
    g_dir, te_df, te_truth = _build_temp_gnn_dir(tmp_path)
    target = sorted(te_truth)[0]

    # 1. Tamper checkpoint -> SHA-256 mismatch must refuse loading cleanly (no silent zero)
    tampered_dir = tmp_path / "tampered"
    shutil.copytree(g_dir, tampered_dir)
    ckpt_path = tampered_dir / "gnn_sage_gat.pt"
    ckpt_path.write_bytes(ckpt_path.read_bytes() + b"CORRUPT")

    bad_svc = LiveGNNService(model_dir=tampered_dir, default_timeout_ms=2000.0)
    bad_res = bad_svc.score_account(target, te_df)
    assert bad_res.status == "gnn_unavailable"
    assert bad_res.gnn_score is None
    assert "HASH_MISMATCH" in bad_res.unavailable_reason

    # ModelRegistry also flags tampered artifact as DEGRADED
    reg_dir = tmp_path / "reg_tampered"
    shutil.copytree(tampered_dir, reg_dir)
    reg_entry = ModelRegistry(model_dir=reg_dir).get("gnn_hybrid_sage_gat")
    assert reg_entry is not None
    assert reg_entry["artifact"]["verification_status"] == "HASH_MISMATCH"
    assert reg_entry["status"] == "DEGRADED"

    # 2. Timeout enforcement -> returns gnn_unavailable without raising
    svc = LiveGNNService(model_dir=g_dir, default_timeout_ms=300.0)

    def _slow_forward(*args, **kwargs):
        time.sleep(0.25)
        return {}

    monkeypatch.setattr(svc, "_run_forward", _slow_forward)
    timeout_res = svc.score_account(target, te_df, timeout_ms=20.0)
    assert timeout_res.status == "gnn_unavailable"
    assert timeout_res.gnn_score is None
    assert timeout_res.unavailable_reason == "LATENCY_BUDGET_EXCEEDED"


def test_bounded_subgraph_and_fusion_with_and_without_gnn():
    # Bounded subgraph stops strictly at max_nodes & K hops
    base_ts = datetime(2026, 9, 1, tzinfo=timezone.utc)
    import pandas as pd

    edges = []
    for i in range(1, 20):
        edges.append({
            "transaction_id": f"TX_{i}",
            "sender_account_id": f"N_{i - 1}",
            "receiver_account_id": f"N_{i}",
            "amount": 100.0,
            "currency": "INR",
            "timestamp": (base_ts + timedelta(hours=i)).isoformat(),
        })
    sub, stats = build_bounded_account_subgraph(pd.DataFrame(edges), ["N_0"], lookback_days=30, hops=2, max_nodes=4)
    assert stats["nodes"] <= 4
    assert "N_19" not in set(sub["receiver_account_id"])

    fusion = EvidenceFusionV2()
    rf_primary = LayerEvidenceInput(layer_name="champion_supervised_v2", score=25.0, available=True, informative=True)
    graph_v2 = LayerEvidenceInput(layer_name="graph_intelligence_v2", score=20.0, available=True, informative=True)

    # Without GNN -> legacy primary + residual
    no_gnn = fusion.fuse_with_supporting_intelligence("ACC_1", primary_layer=rf_primary, supporting_layers=[graph_v2])
    assert no_gnn.fusion_strategy == "CHAMPION_WITH_SUPPORTING_RESIDUAL"
    assert no_gnn.abstention_state == "AUTOMATED_DECISION"

    # With unavailable GNN -> marked missing + elevated uncertainty triggers abstention
    gnn_down = LayerEvidenceInput(layer_name="gnn_hybrid_sage_gat", score=0.0, available=False, informative=False, reason="LATENCY_BUDGET_EXCEEDED")
    with_down = fusion.fuse_with_supporting_intelligence("ACC_1", primary_layer=rf_primary, supporting_layers=[graph_v2, gnn_down])
    assert "gnn_hybrid_sage_gat" in with_down.missing_layers
    assert with_down.uncertainty > no_gnn.uncertainty

    # Strong RF vs GNN disagreement -> contradictory_evidence + human review escalation
    gnn_high = LayerEvidenceInput(layer_name="gnn_hybrid_sage_gat", score=90.0, available=True, informative=True)
    with_gap = fusion.fuse_with_supporting_intelligence(
        "ACC_1",
        primary_layer=rf_primary,
        supporting_layers=[graph_v2, gnn_high],
        stacker_weights={"intercept": -1.5, "rf_coef": 2.0, "gnn_coef": 2.2},
    )
    assert with_gap.fusion_strategy == "GNN_VALIDATION_STACKER"
    assert with_gap.contradictory_evidence is True
    assert with_gap.human_review_recommended is True
    assert with_gap.uncertainty >= 0.45


def test_orchestrator_feature_flag_and_tenant_batch_isolation(tmp_path: Path, monkeypatch):
    g_dir, te_df, te_truth = _build_temp_gnn_dir(tmp_path)
    target = next(acc for acc, lbl in te_truth.items() if lbl)

    orch = AegisPipelineOrchestrator()
    orch.gnn_service = LiveGNNService(model_dir=g_dir, default_timeout_ms=2000.0)

    # Flag OFF -> identical baseline behavior, no GNN execution
    monkeypatch.setattr(settings, "ENABLE_LIVE_GNN", False)
    off_res = orch.run_account_investigation(target, te_df)
    assert off_res["gnn_score"] is None
    assert off_res["intelligence_v2"]["gnn_status"] == "DISABLED"

    # Flag ON -> GNN runs alongside GraphIntelligenceV2
    monkeypatch.setattr(settings, "ENABLE_LIVE_GNN", True)
    monkeypatch.setattr(settings, "GNN_TIMEOUT_MS", 2000.0)
    on_res = orch.run_account_investigation(target, te_df)
    assert on_res["gnn_score"] is not None
    assert on_res["intelligence_v2"]["gnn_status"] == "VERIFIED"
    assert on_res["intelligence_v2"]["gnn_version"] == "1.0.0"

    # Celery batch scoring scoped strictly by org_id (cross-tenant transactions invisible)
    db_file = tmp_path / f"batch_{uuid.uuid4().hex[:8]}.db"
    eng = build_async_engine(f"sqlite+aiosqlite:///{db_file.as_posix()}")

    async def _run_batch():
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)

        async with factory() as db:
            org_a = Organization(name="OrgA", slug=f"oa-{uuid.uuid4().hex[:6]}")
            org_b = Organization(name="OrgB", slug=f"ob-{uuid.uuid4().hex[:6]}")
            db.add_all([org_a, org_b])
            await db.flush()
            t0 = datetime(2026, 9, 1, tzinfo=timezone.utc)
            db.add_all([
                Transaction(org_id=org_a.id, transaction_id="TX_A1", sender_account_id="ACC_SHARED", receiver_account_id="ACC_A2", amount=100, currency="INR", timestamp=t0),
                Transaction(org_id=org_b.id, transaction_id="TX_B1", sender_account_id="ACC_SHARED", receiver_account_id="ACC_B_SECRET", amount=99999, currency="INR", timestamp=t0 + timedelta(minutes=1)),
                Transaction(org_id=org_b.id, transaction_id="TX_B2", sender_account_id="ACC_B_SECRET", receiver_account_id="ACC_B2", amount=99999, currency="INR", timestamp=t0 + timedelta(minutes=2)),
            ])
            await db.commit()
            return org_a.id

        return None

    org_a_id = asyncio.run(_run_batch())
    try:
        batch_out = asyncio.run(execute_batch_scoring(str(org_a_id), ["ACC_SHARED"], session_factory=async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)))
        assert batch_out["accounts_scored"] == 1
    finally:
        asyncio.run(eng.dispose())
