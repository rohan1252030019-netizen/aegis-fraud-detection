"""AEGIS Phase 3-6.5 Suite: P1/P2 Signals, Adversarial Mitigations, Privacy, Config & API Reason Codes."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

from app.services.audit_log import redact_sensitive_payload  # noqa: E402
from app.services.pipeline_orchestrator import AegisPipelineOrchestrator  # noqa: E402
from ml.drift import assess_v21_feature_drift  # noqa: E402
from ml.features.config_loader import load_detection_thresholds  # noqa: E402
from ml.features.extractor_v2 import (  # noqa: E402
    FEATURE_NAMES_V2_2,
    FeatureExtractorV22,
)
from ml.graph.engine import FinancialGraphEngine  # noqa: E402
from ml.temporal.engine import TemporalAnalysisEngine  # noqa: E402
from ml.threat_memory.store import ThreatMemoryStore, ThreatPatternRecord  # noqa: E402


def test_p1_f4_f9_f10_f11_and_low_slow_drip():
    """Verify F4 SIM-swap night cashout, F9 shell merchant, F10 vishing, F11 BIN bursts, and 30d/90d slow drip."""
    t0 = datetime(2026, 6, 15, 2, 0, tzinfo=timezone.utc)  # Night window [00:00-05:00)

    # F4 SIM-swap night cashout
    df_f4 = pd.DataFrame(
        [
            {
                "transaction_id": "F4_1",
                "sender_account_id": "ACC_F4",
                "receiver_account_id": "B_OLD",
                "beneficiary_id": "BEN_OLD",
                "amount": 1000.0,
                "timestamp": (t0 - timedelta(days=2)).isoformat(),
                "device_id": "DEV_ORIG",
            },
            {
                "transaction_id": "F4_2",
                "sender_account_id": "ACC_F4",
                "receiver_account_id": "B_NEW",
                "beneficiary_id": "BEN_NEW_99",
                "amount": 45000.0,
                "timestamp": t0.isoformat(),
                "device_id": "DEV_HIJACK",
            },
        ]
    )
    t_f4 = TemporalAnalysisEngine().analyze_account("ACC_F4", df_f4, as_of=t0 + timedelta(minutes=5))
    assert "SIM_SWAP_NIGHT_CASHOUT" in t_f4.reason_codes

    # F9 Shell merchant collusion (100% HHI on 1 merchant + night window)
    df_f9 = pd.DataFrame(
        [
            {
                "transaction_id": f"F9_{i}",
                "sender_account_id": "ACC_F9",
                "receiver_account_id": f"M_{i}",
                "merchant_id": "SHELL_MERC_1",
                "amount": 15000.0 + i * 500,
                "timestamp": (t0 + timedelta(minutes=5 * i)).isoformat(),
            }
            for i in range(6)
        ]
    )
    t_f9 = TemporalAnalysisEngine().analyze_account("ACC_F9", df_f9, as_of=t0 + timedelta(hours=1))
    assert "SHELL_MERCHANT_COLLUSION" in t_f9.reason_codes

    # F10 Vishing ascending transfers within 1h to novel counters
    df_f10 = pd.DataFrame(
        [
            {
                "transaction_id": "F10_BASE",
                "sender_account_id": "ACC_F10",
                "receiver_account_id": "FAM_1",
                "amount": 1000.0,
                "timestamp": (t0 - timedelta(days=3)).isoformat(),
            },
            {
                "transaction_id": "F10_1",
                "sender_account_id": "ACC_F10",
                "receiver_account_id": "VISH_1",
                "amount": 5000.0,
                "timestamp": t0.isoformat(),
            },
            {
                "transaction_id": "F10_2",
                "sender_account_id": "ACC_F10",
                "receiver_account_id": "VISH_2",
                "amount": 25000.0,
                "timestamp": (t0 + timedelta(minutes=15)).isoformat(),
            },
            {
                "transaction_id": "F10_3",
                "sender_account_id": "ACC_F10",
                "receiver_account_id": "VISH_3",
                "amount": 75000.0,
                "timestamp": (t0 + timedelta(minutes=30)).isoformat(),
            },
        ]
    )
    t_f10 = TemporalAnalysisEngine().analyze_account("ACC_F10", df_f10, as_of=t0 + timedelta(hours=1))
    assert "VISHING_ASCENDING_TRANSFER" in t_f10.reason_codes

    # F11 BIN Brute-Force (sub-10s bursts)
    df_f11 = pd.DataFrame(
        [
            {
                "transaction_id": f"F11_{i}",
                "sender_account_id": "ACC_F11",
                "receiver_account_id": f"BIN_{i}",
                "amount": 50.0,
                "timestamp": (t0 + timedelta(seconds=3 * i)).isoformat(),
            }
            for i in range(6)
        ]
    )
    t_f11 = TemporalAnalysisEngine().analyze_account("ACC_F11", df_f11, as_of=t0 + timedelta(minutes=5))
    assert "BIN_BRUTE_FORCE_BURST" in t_f11.reason_codes

    # Slow-drip 30d passthrough (older baseline dilutes lifetime, weekly transfers escape 24h & 7d)
    slow_rows = [
        {
            "transaction_id": f"SL_OLD_{k}",
            "sender_account_id": f"SALARY_{k}",
            "receiver_account_id": "ACC_DRIP",
            "amount": 20000.0,
            "timestamp": (t0 - timedelta(days=120 - 5 * k)).isoformat(),
        }
        for k in range(3)
    ]
    for w in range(3):
        ts_w = t0 - timedelta(days=26 - 9 * w)
        slow_rows.append(
            {
                "transaction_id": f"SL_IN_{w}",
                "sender_account_id": f"IN_{w}",
                "receiver_account_id": "ACC_DRIP",
                "amount": 12000.0,
                "timestamp": ts_w.isoformat(),
            }
        )
        slow_rows.append(
            {
                "transaction_id": f"SL_OUT_{w}",
                "sender_account_id": "ACC_DRIP",
                "receiver_account_id": f"OUT_{w}",
                "amount": 11500.0,
                "timestamp": (ts_w + timedelta(days=2)).isoformat(),
            }
        )
    t_drip = TemporalAnalysisEngine().analyze_account("ACC_DRIP", pd.DataFrame(slow_rows), as_of=t0 + timedelta(hours=1))
    assert "LOW_AND_SLOW_PASSTHROUGH" in t_drip.reason_codes


def test_p2_f12_f14_f15_and_festival_burst_downgrade():
    """Verify F12 synchronized /24 batch drop, F14 wash ratio, F15 refund ratio, and festival burst suppression."""
    t0 = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
    rows = []
    # F12: 5 distinct accounts in 45.33.32.0/24 within 3 minutes
    for idx in range(5):
        rows.append(
            {
                "transaction_id": f"BD_{idx}",
                "sender_account_id": f"BD_ACC_{idx}",
                "receiver_account_id": f"DEST_{idx}",
                "amount": 1200.0,
                "timestamp": (t0 + timedelta(seconds=30 * idx)).isoformat(),
                "ip_address": f"45.33.32.{10 + idx}",
                "device_id": f"BD_DEV_{idx}",
            }
        )
    # F14 + F15 on WASH_REFUND_ACC
    for idx in range(3):
        rows.append(
            {
                "transaction_id": f"WF_IN_{idx}",
                "sender_account_id": "PARTNER",
                "receiver_account_id": "WASH_REFUND_ACC",
                "amount": 10000.0,
                "transaction_type": "TRANSFER",
                "timestamp": (t0 + timedelta(hours=idx)).isoformat(),
            }
        )
        rows.append(
            {
                "transaction_id": f"WF_OUT_{idx}",
                "sender_account_id": "WASH_REFUND_ACC",
                "receiver_account_id": "PARTNER",
                "amount": 9950.0,
                "transaction_type": "REFUND" if idx == 0 else "TRANSFER",
                "timestamp": (t0 + timedelta(hours=idx, minutes=20)).isoformat(),
            }
        )

    df = pd.DataFrame(rows)
    assert len(FEATURE_NAMES_V2_2) == 103
    batch = FeatureExtractorV22.extract_batch(df, ["BD_ACC_0", "WASH_REFUND_ACC"], as_of=t0 + timedelta(hours=5)).set_index("account_id")
    assert batch.loc["BD_ACC_0", "ip_prefix_24_cluster_size"] == 5.0
    assert batch.loc["BD_ACC_0", "temporal_cooccurrence_score"] >= 0.8
    assert batch.loc["WASH_REFUND_ACC", "turnover_to_netflow_ratio"] > 50.0
    assert batch.loc["WASH_REFUND_ACC", "reversal_to_spend_ratio"] > 0.0

    g1 = FinancialGraphEngine()
    ctx = g1.build_context(df)
    assert any(p["pattern"] == "SYNCHRONIZED_BATCH_DROP" for p in g1.analyze_account("BD_ACC_0", df, context=ctx).detected_patterns)

    # Festival burst: 12 txs to repeated known merchants on single owner device, 0 inflow -> downgraded
    fest_df = pd.DataFrame(
        [
            {
                "transaction_id": f"FEST_{i}",
                "sender_account_id": "SHOPPER_1",
                "receiver_account_id": f"AMZ_{i % 3}",
                "merchant_id": f"ESTABLISHED_MERC_{i % 3}",
                "device_id": "SHOPPER_PHONE",
                "amount": 850.0 + i * 25,
                "timestamp": (t0 + timedelta(minutes=20 * i)).isoformat(),
            }
            for i in range(12)
        ]
    )
    t_fest = TemporalAnalysisEngine().analyze_account("SHOPPER_1", fest_df, as_of=t0 + timedelta(hours=6))
    assert t_fest.temporal_score < 20.0


def test_adversarial_mitigations_threat_memory_drift_privacy_and_config(tmp_path: Path):
    """Verify Phase 5 adversarial mitigations + Phase 6.5 PII masking, YAML config, and API reason codes."""
    # 1. Config YAML single source of truth
    thresholds = load_detection_thresholds()
    assert thresholds["cold_start_min_tx"] == 3
    assert thresholds["balance_is_pre_tx"] is True
    assert thresholds["geo_max_speed_kmh"] == 900.0
    assert "EUR" in thresholds["fx_rates_to_usd"]

    # 2. Adversarial timestamp-jitter resistance via exponentially decayed velocity
    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    jitter_df = pd.DataFrame(
        [
            {
                "transaction_id": f"JIT_{i}",
                "sender_account_id": "ACC_JIT",
                "receiver_account_id": f"R_{i}",
                "amount": 2500.0,
                "timestamp": (t0 + timedelta(minutes=62 * i)).isoformat(),
            }
            for i in range(6)
        ]
    )
    feats_v22 = FeatureExtractorV22.extract_account("ACC_JIT", jitter_df, as_of=t0 + timedelta(hours=6))
    assert feats_v22["decayed_velocity_score"] > 1.0

    # 3. ThreatMemory poisoning mitigation: FALSE_POSITIVE feedback weight cap + blind audit sampling
    tm = ThreatMemoryStore(storage_dir=str(tmp_path / "tm"))
    sig = [18.0, 4800.0, 600.0, 0.99, 4.0, 9.2, 2.1, 0.20]
    rec = ThreatPatternRecord(
        pattern_id="FB_TEST_1",
        pattern_type="RAPID_PASSTHROUGH",
        account_id="ACC_POISON_TRY",
        risk_score=80.0,
        confirmed_status="FALSE_POSITIVE",
        feature_signature=sig,
        topology_description="Synthetic adversarial FP label attempt",
        origin="INVESTIGATOR_FEEDBACK",
    )
    tm.add_threat_pattern(rec, quarantine_unverified=True)
    # Unverified record MUST be quarantined & excluded by default
    hits_before = tm.search_similar_patterns(sig, threshold=0.90)
    assert all(m["pattern_id"] != "FB_TEST_1" for m in hits_before)
    assert tm.verify_pattern("FB_TEST_1") is True
    hits_after = tm.search_similar_patterns(sig, threshold=0.90)
    fb_match = next(m for m in hits_after if m["pattern_id"] == "FB_TEST_1")
    assert fb_match["feedback_weight"] <= 0.35
    sample = tm.sample_for_blind_reverification(sample_size=2, seed=42)
    assert any(s["pattern_id"] == "FB_TEST_1" for s in sample)

    # 4. Concept drift monitoring on V2.1 P0/P1 signals (ml/drift.py)
    rng = np.random.default_rng(123)
    base_df = pd.DataFrame(
        {
            "tx_count": rng.normal(10, 2, size=80),
            "avg_amount": rng.normal(1000, 150, size=80),
            "passthrough_ratio_24h": rng.uniform(0.05, 0.20, size=80),
            "geo_max_implied_kmh": rng.uniform(0.0, 50.0, size=80),
        }
    )
    shifted_df = pd.DataFrame(
        {
            "tx_count": rng.normal(10, 2, size=80),
            "avg_amount": rng.normal(1000, 150, size=80),
            "passthrough_ratio_24h": rng.uniform(0.85, 1.05, size=80),  # Severe shift!
            "geo_max_implied_kmh": rng.uniform(1200.0, 5000.0, size=80),  # Severe shift!
        }
    )
    drift_res = assess_v21_feature_drift(base_df, shifted_df)
    assert drift_res["status"] == "DRIFT_DETECTED"
    assert any(a["feature"] == "passthrough_ratio_24h" for a in drift_res["alerts"])

    # 5. PII masking in audit payloads + Orchestrator reason_codes API payload exposure
    masked = redact_sensitive_payload({"ip_address": "1.2.3.4", "device_id": "PHONE_XYZ", "location": "Mumbai", "safe": 42})
    assert masked["ip_address"].startswith("ip_") and "1.2.3.4" not in masked["ip_address"]
    assert masked["device_id"].startswith("dev_") and "PHONE_XYZ" not in masked["device_id"]
    assert masked["location"].startswith("loc_") and "Mumbai" not in masked["location"]
    assert masked["safe"] == 42

    orch = AegisPipelineOrchestrator()
    ato_df = pd.DataFrame(
        [
            {
                "transaction_id": "API_1",
                "sender_account_id": "API_ACC",
                "receiver_account_id": "M1",
                "amount": 500.0,
                "timestamp": (t0 - timedelta(days=1)).isoformat(),
                "device_id": "D1",
                "location": "BLR",
                "channel": "MOBILE",
                "account_balance": 50500.0,
            },
            {
                "transaction_id": "API_2",
                "sender_account_id": "API_ACC",
                "receiver_account_id": "M2",
                "amount": 49500.0,
                "timestamp": (t0 - timedelta(days=1, minutes=-10)).isoformat(),
                "device_id": "D_ATK",
                "location": "LON",
                "channel": "NET_BANKING",
                "account_balance": 50000.0,
            },
        ]
    )
    res = orch.run_account_investigation("API_ACC", ato_df)
    assert "ATO_GEO_SWEEP" in res["intelligence_v2"]["reason_codes"]
    assert "COLD_START_UNINFORMATIVE" in res["intelligence_v2"]["reason_codes"]
    assert "ATO_GEO_SWEEP" in res["explainability"]["reason_codes"]
