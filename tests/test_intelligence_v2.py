"""AEGIS Intelligence Engine V2 Automated Verification Suite."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from apps.api.app.services.pipeline_orchestrator import AegisPipelineOrchestrator  # noqa: E402
from ml.features.extractor_v2 import FEATURE_NAMES_V2, FeatureExtractorV2  # noqa: E402
from ml.fusion.engine_v2 import EvidenceFusionV2, EvidenceState, LayerEvidenceInput  # noqa: E402
from ml.graph.intelligence_v2 import GraphIntelligenceV2  # noqa: E402
from ml.supervised.champion import ChampionDetector  # noqa: E402


def test_feature_extractor_v2_causality_and_parity():
    t0 = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    df = pd.DataFrame([
        {
            "transaction_id": "TX1",
            "sender_account_id": "A1",
            "receiver_account_id": "B1",
            "amount": 500.0,
            "timestamp": t0.isoformat(),
            "device_id": "D1",
        },
        {
            "transaction_id": "TX2",
            "sender_account_id": "A1",
            "receiver_account_id": "B2",
            "amount": 49000.0,
            "timestamp": (t0 + timedelta(hours=2)).isoformat(),
            "device_id": "D1",
        },
        {
            "transaction_id": "TX_FUTURE",
            "sender_account_id": "A1",
            "receiver_account_id": "B3",
            "amount": 95000.0,
            "timestamp": (t0 + timedelta(days=3)).isoformat(),
            "device_id": "D1",
        },
    ])
    # Strictly causal extraction up to t0 + 5h ignores TX_FUTURE
    cutoff = t0 + timedelta(hours=5)
    single = FeatureExtractorV2.extract_account("A1", df, as_of=cutoff)
    batch = FeatureExtractorV2.extract_batch(df, ["A1", "B1"], as_of=cutoff)
    row_a1 = batch.set_index("account_id").loc["A1"].to_dict()

    assert single["tx_count"] == 2.0
    assert single["total_sent"] == 49500.0
    for feat in FEATURE_NAMES_V2:
        assert single[feat] == pytest.approx(row_a1[feat], abs=1e-5)


def test_graph_v2_excludes_two_node_reciprocal_cycles_and_detects_three_hop_rings():
    t0 = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    # P1 <-> P2 (bill splitter reciprocal loop) vs R1 -> R2 -> R3 -> R1 (3-hop ring)
    df = pd.DataFrame([
        {"transaction_id": "T1", "sender_account_id": "P1", "receiver_account_id": "P2", "amount": 100.0, "timestamp": t0.isoformat()},
        {"transaction_id": "T2", "sender_account_id": "P2", "receiver_account_id": "P1", "amount": 98.0, "timestamp": t0.isoformat()},
        {"transaction_id": "T3", "sender_account_id": "R1", "receiver_account_id": "R2", "amount": 5000.0, "timestamp": t0.isoformat()},
        {"transaction_id": "T4", "sender_account_id": "R2", "receiver_account_id": "R3", "amount": 4900.0, "timestamp": t0.isoformat()},
        {"transaction_id": "T5", "sender_account_id": "R3", "receiver_account_id": "R1", "amount": 4850.0, "timestamp": t0.isoformat()},
        {"transaction_id": "T6", "sender_account_id": "ISO1", "receiver_account_id": "ISO2", "amount": 50.0, "timestamp": t0.isoformat()},
    ])
    g2 = GraphIntelligenceV2()
    ctx = g2.build_context(df)

    res_p1 = g2.analyze_account("P1", v2_context=ctx)
    assert res_p1.cycles_3plus == []
    assert res_p1.graph_risk_score == 0.0

    res_r1 = g2.analyze_account("R1", v2_context=ctx)
    assert len(res_r1.cycles_3plus) >= 1
    assert res_r1.graph_risk_score >= 45.0

    res_iso = g2.analyze_account("ISO1", v2_context=ctx)
    assert res_iso.topology_informative is False


def test_fusion_v2_missing_evidence_never_dilutes_champion():
    fusion = EvidenceFusionV2(residual_alpha=0.10)
    primary = LayerEvidenceInput("champion", score=88.0, available=True, informative=True, confidence=0.92)
    missing_graph = LayerEvidenceInput("graph", score=0.0, available=True, informative=False, confidence=0.35)
    unavail_tm = LayerEvidenceInput("threat_memory", score=0.0, available=False, informative=False, confidence=0.0)
    pos_temp = LayerEvidenceInput("temporal", score=72.0, available=True, informative=True, confidence=0.85)

    decision = fusion.fuse_with_supporting_intelligence(
        "ACC_TEST",
        primary_layer=primary,
        supporting_layers=[missing_graph, unavail_tm, pos_temp],
    )
    assert decision.layer_states["graph"] == EvidenceState.MISSING.value
    assert decision.layer_states["threat_memory"] == EvidenceState.UNAVAILABLE.value
    assert decision.composite_risk_score >= 85.0
    assert "graph" in decision.missing_layers
    assert decision.human_review_recommended is True


def test_champion_artifact_integrity_and_orchestrator_v2_payload():
    champ = ChampionDetector()
    assert champ.degraded is False
    assert champ.model_status == "VERIFIED"

    orch = AegisPipelineOrchestrator()
    df = pd.read_csv(ROOT / "data" / "sample" / "transactions.csv")
    acc = str(df["sender_account_id"].iloc[0])
    out = orch.run_account_investigation(acc, df)

    assert "intelligence_v2" in out
    v2 = out["intelligence_v2"]
    assert v2["active_primary_model"] != "BehavioralAnomalyDetector_Fallback"
    assert v2["validation_status"] == "PROMOTED"
    assert v2["score_type"] == "SUPERVISED_V2_INDEX"
    assert isinstance(v2["shap_drivers"], list)
    assert v2["abstention_state"] in {
        "AUTOMATED_DECISION",
        "ESCALATED_HIGH_RISK",
        "ABSTAIN_HUMAN_REVIEW",
    }
    assert "temporal_transformer" in [e["layer"] for e in v2["excluded_layers"]]

    # Verify OOD envelope flags extreme distribution shift on live ChampionDetector
    assert isinstance((champ.bundle or {}).get("feature_envelope"), dict)
    shifted = pd.DataFrame([
        {
            "transaction_id": f"OOD_{i}",
            "sender_account_id": "ACC_OOD_TEST",
            "receiver_account_id": f"RCV_{i}",
            "amount": 9_999_999.0 * (i + 1),
            "timestamp": f"2026-10-01T00:0{i}:00Z",
        }
        for i in range(6)
    ])
    ood_pred = champ.predict_account("ACC_OOD_TEST", shifted)
    assert ood_pred.ood_detected is True
    assert ood_pred.ood_score > 0.0


def test_pipeline_builds_graph_v2_context_once_per_batch(monkeypatch):
    """H1 regression: a shared PipelineContext must reuse one Graph-V2 build for N accounts."""
    orch = AegisPipelineOrchestrator()
    t0 = datetime(2026, 6, 1, 10, 0, tzinfo=timezone.utc)
    df = pd.DataFrame(
        [
            {
                "transaction_id": f"G2_{i}",
                "sender_account_id": f"G2_ACC_{i}",
                "receiver_account_id": f"G2_MERCH_{i}",
                "amount": 100.0 + i,
                "timestamp": (t0 + timedelta(minutes=i)).isoformat(),
                "device_id": "G2_DEV",
                "channel": "UPI",
            }
            for i in range(3)
        ]
    )

    calls = {"count": 0}
    real_build = GraphIntelligenceV2.build_context

    def _counting_build(self, *args, **kwargs):
        calls["count"] += 1
        return real_build(self, *args, **kwargs)

    monkeypatch.setattr(GraphIntelligenceV2, "build_context", _counting_build)

    context = orch.build_context(df)
    assert calls["count"] == 1
    for i in range(3):
        orch.run_account_investigation(f"G2_ACC_{i}", df, context=context)
    # One shared build for the batch, not one rebuild per account.
    assert calls["count"] == 1


def test_fusion_v2_explicit_insufficient_evidence_abstains_without_ood():
    """M8 regression: cold-start / insufficient evidence must abstain even when OOD never fires."""
    fusion = EvidenceFusionV2(residual_alpha=0.10)
    primary = LayerEvidenceInput("champion", score=30.0, available=True, informative=True, confidence=0.92)
    temporal = LayerEvidenceInput("temporal", score=0.0, available=True, informative=False, confidence=0.40)
    graph = LayerEvidenceInput("graph", score=0.0, available=True, informative=False, confidence=0.40)

    decision = fusion.fuse_with_supporting_intelligence(
        "ACC_COLD_EVIDENCE",
        primary_layer=primary,
        supporting_layers=[temporal, graph],
        insufficient_evidence=True,
    )
    assert decision.abstention_state == "ABSTAIN_HUMAN_REVIEW"
    assert decision.human_review_recommended is True
    assert "insufficient evidence" in decision.human_review_reason.lower()


def test_fusion_v2_abstains_on_ood_or_missing_primary():
    fusion = EvidenceFusionV2(residual_alpha=0.10)
    # Missing primary evidence must NEVER report routine automated clearance
    missing_primary = LayerEvidenceInput("champion", score=0.0, available=False, informative=False, confidence=0.0)
    legit_temp = LayerEvidenceInput("temporal", score=10.0, available=True, informative=True, confidence=0.90)
    d1 = fusion.fuse_with_supporting_intelligence(
        "ACC_MISS", primary_layer=missing_primary, supporting_layers=[legit_temp]
    )
    assert d1.human_review_recommended is True
    assert d1.abstention_state == "ABSTAIN_HUMAN_REVIEW"

    # Out-of-distribution primary score triggers abstention & escalation
    ood_primary = LayerEvidenceInput(
        "champion", score=22.0, available=True, informative=True, confidence=0.90, ood_detected=True, ood_score=0.85
    )
    d2 = fusion.fuse_with_supporting_intelligence(
        "ACC_OOD", primary_layer=ood_primary, supporting_layers=[legit_temp]
    )
    assert d2.human_review_recommended is True
    assert d2.abstention_state == "ABSTAIN_HUMAN_REVIEW"
    assert "Out-of-distribution" in d2.human_review_reason
