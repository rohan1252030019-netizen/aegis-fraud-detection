"""AEGIS P0 Fraud Detection & Edge-Case Regression Suite (aligned with AEGIS Analysis Document, V2.1)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import time
import uuid

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))

import app.models  # noqa: F401,E402
from app.db.base import Base  # noqa: E402
from app.models.transaction import Transaction  # noqa: E402
from app.models.user import Organization  # noqa: E402
from app.services.ingestion import persist_transactions  # noqa: E402
from app.services.transaction_loader import _rows_to_frame  # noqa: E402
from ml.features.extractor_v2 import (  # noqa: E402
    FEATURE_NAMES_V2,
    FEATURE_NAMES_V2_1,
    FEATURE_SCHEMA_VERSION,
    FEATURE_SCHEMA_VERSION_V2_1,
    FeatureExtractorV2,
    FeatureExtractorV21,
)
from ml.features.p0_signals import (  # noqa: E402
    P0Config,
    compute_probe_spike_metrics,
    haversine_km,
    is_eligible_public_ip,
    resolve_location_coords,
)
from ml.graph.engine import FinancialGraphEngine  # noqa: E402
from ml.graph.intelligence_v2 import GraphIntelligenceV2  # noqa: E402
from ml.preprocessing.csv_parser import robust_read_csv, sanitize_csv_cell  # noqa: E402
from ml.preprocessing.pipeline import DataQualityPipeline  # noqa: E402
from ml.temporal.engine import TemporalAnalysisEngine  # noqa: E402


def test_tc01_ato_geo_sweep():
    """TC-01 (F1 + F2):
    Input: ACC_A (`device=D_NEW`, `BLR` -> 10m later `LON`, `amount=49500`, `balance=50000`).
    Expected: HIGH/CRITICAL risk + `ATO_BALANCE_DRAIN`, `GEO_IMPOSSIBLE_TRAVEL`, `ATO_GEO_SWEEP`.
    Reason: Impossible physical speed (> 900 km/h) + new device + 99% pre-tx balance sweep.
    """
    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    df = pd.DataFrame(
        [
            {
                "transaction_id": "TC01_BASE",
                "sender_account_id": "ACC_A",
                "receiver_account_id": "MERC_BLR",
                "amount": 500.0,
                "timestamp": (t0 - timedelta(days=1)).isoformat(),
                "device_id": "D_OWNER",
                "location": "BLR",
                "channel": "MOBILE",
                "account_balance": 50500.0,
            },
            {
                "transaction_id": "TC01_LEGIT_BLR",
                "sender_account_id": "ACC_A",
                "receiver_account_id": "CAFE_BLR",
                "amount": 500.0,
                "timestamp": (t0 - timedelta(minutes=10)).isoformat(),
                "device_id": "D_NEW",
                "ip_address": "9.9.9.9",
                "location": "BLR",
                "channel": "MOBILE",
                "account_balance": 50500.0,
            },
            {
                "transaction_id": "TC01_SWEEP_LON",
                "sender_account_id": "ACC_A",
                "receiver_account_id": "MULE_DROP",
                "amount": 49500.0,
                "timestamp": t0.isoformat(),
                "device_id": "D_NEW",
                "ip_address": "8.8.8.8",
                "location": "LON",
                "channel": "NET_BANKING",
                "account_balance": 50000.0,  # PRE_TX semantics: 49500 / 50000 = 0.99
            },
        ]
    )

    feats = FeatureExtractorV21.extract_account("ACC_A", df, as_of=t0)
    assert feats["balance_drain_ratio_max"] == pytest.approx(0.99, abs=1e-4)
    assert feats["balance_drain_high_count"] == 1.0
    assert feats["geo_impossible_hops"] == 1.0
    assert feats["geo_max_implied_kmh"] > 900.0
    assert feats["geo_unresolved_location_flag"] == 0.0

    temp = TemporalAnalysisEngine().analyze_account("ACC_A", df, as_of=t0)
    patterns = {p["pattern"] for p in temp.detected_patterns}
    assert "ATO_BALANCE_DRAIN" in patterns
    assert "GEO_IMPOSSIBLE_TRAVEL" in patterns
    assert "ATO_GEO_SWEEP" in patterns
    assert temp.temporal_score >= 80.0

    # Also verify POST_TX config mode: 49500 / (500 + 49500) = 0.99
    df_post = df.copy()
    df_post.loc[df_post["transaction_id"] == "TC01_SWEEP_LON", "account_balance"] = 500.0
    feats_post = FeatureExtractorV21.extract_account(
        "ACC_A", df_post, as_of=t0, p0_config=P0Config(balance_semantics="POST_TX")
    )
    assert feats_post["balance_drain_ratio_max"] == pytest.approx(0.99, abs=1e-4)


def test_tc02_micro_probe_then_spike_and_vectorized_scale():
    """TC-02 (F3):
    Input: `ACC_B` `$1.50` probe -> 4 min later `$9,800` outflow to `ACC_MULE`.
    Expected: `MICRO_PROBE_SPIKE` (`probe_then_spike_ratio >= 6500`), O(N log N) scaling < 1.5s on 100k rows.
    Reason: Penny-drop card/account validation followed rapidly by large cash-out sweep.
    """
    t0 = datetime(2026, 6, 15, 14, 0, tzinfo=timezone.utc)
    df = pd.DataFrame(
        [
            {
                "transaction_id": "TC02_PROBE",
                "sender_account_id": "ACC_B",
                "receiver_account_id": "MERC_VERIFY",
                "amount": 1.50,
                "timestamp": (t0 - timedelta(minutes=4)).isoformat(),
            },
            {
                "transaction_id": "TC02_SWEEP",
                "sender_account_id": "ACC_B",
                "receiver_account_id": "ACC_MULE",
                "amount": 9800.0,
                "timestamp": t0.isoformat(),
            },
        ]
    )

    feats = FeatureExtractorV21.extract_account("ACC_B", df, as_of=t0)
    assert feats["probe_then_spike_ratio"] == pytest.approx(9800.0 / 1.50, abs=1.0)
    assert feats["micro_probe_spike_count"] >= 1.0

    temp = TemporalAnalysisEngine().analyze_account("ACC_B", df, as_of=t0)
    assert any(p["pattern"] == "MICRO_PROBE_SWEEP" for p in temp.detected_patterns)
    assert feats["micro_tx_count_24h"] == 1.0

    # 100,000-row scaling benchmark verifying no O(N^2) blowup
    rng = np.random.default_rng(42)
    n = 100_000
    ts_sec = np.cumsum(rng.integers(1, 5, size=n)).astype(np.float64)
    amts = rng.uniform(50.0, 400.0, size=n)
    amts[50_000] = 5.0
    amts[50_020] = 15_000.0
    start = time.perf_counter()
    ratio, hits = compute_probe_spike_metrics(ts_sec, amts)
    elapsed = time.perf_counter() - start
    assert ratio >= 3000.0
    assert hits >= 1
    assert elapsed < 1.5, f"Expected O(N log N) scaling < 1.5s, got {elapsed:.2f}s"


def test_tc03_aged_mule_windowed_passthrough():
    """TC-03 (F5):
    Input: `ACC_C` with quiet 30d history diluting lifetime ratio, then `+48,000` in / `-47,800` out in 2h.
    Expected: `WINDOWED_PASSTHROUGH` fires (`passthrough_ratio_24h ≈ 0.9958`, `baseline_zscore > 2`).
    Reason: Lifetime-only rule misses aged mules whose historical inflows mask sudden bursts.
    """
    t0 = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    rows = []
    for d in range(15):
        ts = t0 - timedelta(days=25 - d)
        rows.append(
            {
                "transaction_id": f"HIST_IN_{d}",
                "sender_account_id": f"PAYER_{d}",
                "receiver_account_id": "ACC_C",
                "amount": 8000.0,
                "timestamp": ts.isoformat(),
            }
        )
        rows.append(
            {
                "transaction_id": f"HIST_OUT_{d}",
                "sender_account_id": "ACC_C",
                "receiver_account_id": f"MERC_{d % 4}",
                "amount": 1000.0,
                "timestamp": (ts + timedelta(hours=3)).isoformat(),
            }
        )

    rows.append(
        {
            "transaction_id": "TC03_IN",
            "sender_account_id": "VICTIM_1",
            "receiver_account_id": "ACC_C",
            "amount": 48000.0,
            "timestamp": (t0 - timedelta(hours=2)).isoformat(),
        }
    )
    rows.append(
        {
            "transaction_id": "TC03_OUT",
            "sender_account_id": "ACC_C",
            "receiver_account_id": "MULE_OUT_1",
            "amount": 47800.0,
            "timestamp": (t0 - timedelta(minutes=30)).isoformat(),
        }
    )

    df = pd.DataFrame(rows)
    feats = FeatureExtractorV21.extract_account("ACC_C", df, as_of=t0)
    assert feats["passthrough_ratio_24h"] == pytest.approx(47800.0 / 48000.0, abs=1e-4)
    assert feats["passthrough_baseline_zscore"] > 2.0

    temp = TemporalAnalysisEngine().analyze_account("ACC_C", df, as_of=t0)
    patterns = {p["pattern"] for p in temp.detected_patterns}
    assert "WINDOWED_PASSTHROUGH" in patterns
    assert temp.temporal_score >= 40.0


def test_tc04_shared_ip_farm_and_office_nat_exclusions():
    """TC-04 (F16):
    Input: 6 senders with 6 spoofed devices sharing `45.33.32.77` in 20m vs CGNAT `100.64.12.5`,
           RFC1918 `192.168.1.50`, allowlisted office NAT `151.101.1.10`, and >1h spaced public IP.
    Expected: Only `BOT_*` farm triggers `SHARED_IP_FARM`; CGNAT/private/allowlist/>1h never false-alert.
    Reason: Spoofed device IDs evade `SHARED_DEVICE_ASSOCIATION`, while NAT/CGNAT exclusions prevent FP storms.
    """
    t0 = datetime(2026, 6, 15, 16, 0, tzinfo=timezone.utc)
    rows = []
    for idx in range(6):
        rows.append(
            {
                "transaction_id": f"FARM_{idx}",
                "sender_account_id": f"BOT_{idx}",
                "receiver_account_id": "BOSS_HUB",
                "amount": 3500.0,
                "timestamp": (t0 + timedelta(minutes=3 * idx)).isoformat(),
                "ip_address": "45.33.32.77",
                "device_id": f"EMU_DEV_{idx}",
            }
        )
    for idx in range(4):
        rows.append(
            {
                "transaction_id": f"CGNAT_{idx}",
                "sender_account_id": f"MOB_{idx}",
                "receiver_account_id": "MERC_COMMON",
                "amount": 400.0,
                "timestamp": (t0 + timedelta(minutes=idx)).isoformat(),
                "ip_address": "100.64.12.5",
                "device_id": f"PHONE_{idx}",
            }
        )
    for idx in range(4):
        rows.append(
            {
                "transaction_id": f"NAT_{idx}",
                "sender_account_id": f"EMP_{idx}",
                "receiver_account_id": "CAFETERIA",
                "amount": 250.0,
                "timestamp": (t0 + timedelta(minutes=idx)).isoformat(),
                "ip_address": "151.101.1.10",
                "device_id": f"CORP_LAPTOP_{idx}",
            }
        )
    for idx in range(4):
        rows.append(
            {
                "transaction_id": f"PRIV_{idx}",
                "sender_account_id": f"LAN_{idx}",
                "receiver_account_id": "LOCAL_POS",
                "amount": 150.0,
                "timestamp": (t0 + timedelta(minutes=idx)).isoformat(),
                "ip_address": "192.168.1.50",
                "device_id": f"LAN_DEV_{idx}",
            }
        )
    for idx in range(4):
        rows.append(
            {
                "transaction_id": f"SLOW_{idx}",
                "sender_account_id": f"SLOW_{idx}",
                "receiver_account_id": "MERCHANT_S",
                "amount": 900.0,
                "timestamp": (t0 + timedelta(hours=3 * idx)).isoformat(),
                "ip_address": "45.33.32.200",
                "device_id": f"SLOW_DEV_{idx}",
            }
        )

    df = pd.DataFrame(rows)
    cfg = P0Config(shared_ip_allowlist=frozenset({"151.101.1.10"}))

    assert is_eligible_public_ip("100.64.12.5", allowlist=cfg.shared_ip_allowlist) is False
    assert is_eligible_public_ip("192.168.1.50", allowlist=cfg.shared_ip_allowlist) is False
    assert is_eligible_public_ip("151.101.1.10", allowlist=cfg.shared_ip_allowlist) is False
    assert is_eligible_public_ip("45.33.32.77", allowlist=cfg.shared_ip_allowlist) is True

    g1 = FinancialGraphEngine()
    ctx1 = g1.build_context(df, p0_config=cfg)
    assert any(p["pattern"] == "SHARED_IP_FARM" for p in g1.analyze_account("BOT_0", df, context=ctx1, p0_config=cfg).detected_patterns)
    assert not any(p["pattern"] == "SHARED_IP_FARM" for p in g1.analyze_account("MOB_0", df, context=ctx1, p0_config=cfg).detected_patterns)
    assert not any(p["pattern"] == "SHARED_IP_FARM" for p in g1.analyze_account("EMP_0", df, context=ctx1, p0_config=cfg).detected_patterns)
    assert not any(p["pattern"] == "SHARED_IP_FARM" for p in g1.analyze_account("LAN_0", df, context=ctx1, p0_config=cfg).detected_patterns)
    assert not any(p["pattern"] == "SHARED_IP_FARM" for p in g1.analyze_account("SLOW_0", df, context=ctx1, p0_config=cfg).detected_patterns)

    g2 = GraphIntelligenceV2()
    ctx2 = g2.build_context(df, p0_config=cfg)
    assert any(p["pattern"] == "SHARED_IP_FARM" for p in g2.analyze_account("BOT_1", df, v2_context=ctx2, p0_config=cfg).detected_patterns)
    assert not any(p["pattern"] == "SHARED_IP_FARM" for p in g2.analyze_account("EMP_1", df, v2_context=ctx2, p0_config=cfg).detected_patterns)

    batch = FeatureExtractorV21.extract_batch(df, ["BOT_0", "MOB_0", "EMP_0", "SLOW_0"], p0_config=cfg).set_index("account_id")
    assert batch.loc["BOT_0", "shared_ip_accounts_1h"] == 6.0
    assert batch.loc["MOB_0", "shared_ip_accounts_1h"] == 0.0
    assert batch.loc["EMP_0", "shared_ip_accounts_1h"] == 0.0
    assert batch.loc["SLOW_0", "shared_ip_accounts_1h"] == 0.0


def test_tc07_cold_start_account_safety():
    """TC-07:
    Input: Single-tx new account `ACC_COLD` (`tx_count=1`, `amount=250.0`, `device=D1`).
    Expected: `is_cold_start=1.0`, Temporal `informative=False`, Graph `topology_informative=False`.
    Reason: Sparse 1-2 tx accounts must trigger fusion uncertainty rather than confident false alerts.
    """
    t0 = datetime(2026, 6, 15, 9, 0, tzinfo=timezone.utc)
    df = pd.DataFrame(
        [
            {
                "transaction_id": "TC07_1",
                "sender_account_id": "ACC_COLD",
                "receiver_account_id": "MERC_1",
                "amount": 250.0,
                "timestamp": t0.isoformat(),
                "device_id": "D1",
            }
        ]
    )
    feats = FeatureExtractorV21.extract_account("ACC_COLD", df, as_of=t0 + timedelta(minutes=5))
    assert feats["is_cold_start"] == 1.0
    assert feats["has_device_telemetry"] == 1.0
    assert feats["has_ip_telemetry"] == 0.0
    assert feats["has_balance_telemetry"] == 0.0

    temp = TemporalAnalysisEngine().analyze_account("ACC_COLD", df)
    assert temp.informative is False
    assert "COLD_START_UNINFORMATIVE" in temp.reason_codes

    g2 = GraphIntelligenceV2().analyze_account("ACC_COLD", df)
    assert g2.topology_informative is False

    # End-to-end: sparse cold-start evidence must not auto-clear (M8 regression).
    from app.services.pipeline_orchestrator import AegisPipelineOrchestrator

    inv = AegisPipelineOrchestrator().run_account_investigation("ACC_COLD", df)
    v2 = inv["intelligence_v2"]
    assert v2["abstention_state"] == "ABSTAIN_HUMAN_REVIEW"
    assert v2["human_review_recommended"] is True
    assert "COLD_START_UNINFORMATIVE" in v2["reason_codes"]


def test_tc08_legitimate_payroll_low_risk():
    """TC-08:
    Input: Payroll `ACC_PAY` sends 120 equal `$3,000` payouts across cycles, `0` inbound, `passthrough=0`.
    Expected: LOW graph risk (`< 30.0`), zero passthrough/cycle alerts.
    Reason: Repeat-counterparty discount separates legitimate payroll dispersal from 1-way mule conduits.
    """
    t0 = datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc)
    rows = []
    for cycle in range(3):
        for emp_idx in range(40):
            rows.append(
                {
                    "transaction_id": f"PAY_{cycle}_{emp_idx}",
                    "sender_account_id": "ACC_PAY",
                    "receiver_account_id": f"EMP_{emp_idx}",
                    "amount": 3000.0,
                    "timestamp": (t0 + timedelta(days=30 * cycle, minutes=emp_idx)).isoformat(),
                }
            )
    df = pd.DataFrame(rows)
    g2 = GraphIntelligenceV2()
    res = g2.analyze_account("ACC_PAY", df)
    assert res.graph_risk_score < 30.0
    assert res.cycles_3plus == []


def test_tc08b_payroll_heuristic_not_labelled_legit_when_fan_out_fires():
    """TC-08b (M9):
    A one-way dispersal hub that already triggers `ASYMMETRIC_FAN_OUT` must not also be
    labelled `LEGITIMATE_PAYROLL_PATTERN`; the heuristic payroll notice is mutually
    exclusive with an active fan-out alert. Explicit allowlist suppression is unchanged.
    """
    t0 = datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc)
    rows = []
    for cycle in range(3):
        for emp_idx in range(8):
            rows.append(
                {
                    "transaction_id": f"FANOUT_{cycle}_{emp_idx}",
                    "sender_account_id": "ACC_FANOUT",
                    "receiver_account_id": f"BEN_{emp_idx}",
                    "amount": 3000.0,
                    "timestamp": (t0 + timedelta(days=30 * cycle, minutes=emp_idx)).isoformat(),
                }
            )
    df = pd.DataFrame(rows)
    res = GraphIntelligenceV2().analyze_account("ACC_FANOUT", df)
    patterns = [p["pattern"] for p in res.detected_patterns]
    assert "ASYMMETRIC_FAN_OUT" in patterns
    assert "LEGITIMATE_PAYROLL_PATTERN" not in patterns


def test_tc09_valid_travel_no_geo_alert():
    """TC-09 (F2 Edge Case):
    Input: `ACC_TRV` transacts in `Mumbai` at `08:00 UTC`, then `Dubai` (`~1937 km`) at `13:30 UTC` (same device).
    Expected: Feasible flight speed (`~352 km/h < 900`), `geo_impossible_hops=0`, NO `GEO_IMPOSSIBLE_TRAVEL`.
    Reason: Real commercial aviation between `Mumbai` and `Dubai` over `5.5h` is physically valid.
    """
    t0 = datetime(2026, 6, 15, 8, 0, tzinfo=timezone.utc)
    df = pd.DataFrame(
        [
            {
                "transaction_id": "TC09_BOM",
                "sender_account_id": "ACC_TRV",
                "receiver_account_id": "HOTEL_BOM",
                "amount": 4000.0,
                "timestamp": t0.isoformat(),
                "location": "Mumbai",
                "device_id": "D_TRV",
            },
            {
                "transaction_id": "TC09_DXB",
                "sender_account_id": "ACC_TRV",
                "receiver_account_id": "DUTY_FREE_DXB",
                "amount": 5500.0,
                "timestamp": (t0 + timedelta(hours=5, minutes=30)).isoformat(),
                "location": "Dubai",
                "device_id": "D_TRV",
            },
        ]
    )
    feats = FeatureExtractorV21.extract_account("ACC_TRV", df, as_of=t0 + timedelta(hours=6))
    assert 300.0 <= feats["geo_max_implied_kmh"] <= 420.0
    assert feats["geo_impossible_hops"] == 0.0
    assert feats["geo_unresolved_location_flag"] == 0.0

    temp = TemporalAnalysisEngine().analyze_account("ACC_TRV", df, as_of=t0 + timedelta(hours=6))
    assert not any(p["pattern"] in {"GEO_IMPOSSIBLE_TRAVEL", "ATO_GEO_SWEEP"} for p in temp.detected_patterns)


def test_tc11_csv_formula_injection_sanitization():
    """TC-11:
    Input: CSV formula payload `=cmd|'/C calc'!A0`, `+1+1`, `-2+3`, `@SUM(1+1)`.
    Expected: Prefix escaped with leading `'`; ingestion parses cleanly without formula execution.
    Reason: Prevents Excel/LibreOffice DDE code execution in exported CSV reports.
    """
    payload = "=cmd|'/C calc'!A0"
    assert sanitize_csv_cell(payload) == "'=cmd|'/C calc'!A0"
    assert sanitize_csv_cell(payload, quote=True) == '"\'=cmd|\'/C calc\'!A0"'
    assert sanitize_csv_cell("+1+1") == "'+1+1"
    assert sanitize_csv_cell("-2+3") == "'-2+3"
    assert sanitize_csv_cell("@SUM(1+1)") == "'@SUM(1+1)"
    assert sanitize_csv_cell(" =1+1") == "' =1+1"
    assert sanitize_csv_cell("SAFE_ACC_01") == "SAFE_ACC_01"

    payloads = [payload, "+1+1", "-1+1", "@SUM(A1)", " =1+1"]
    rows = "".join(
        f'TX_CSV_{i},ACC_{i},{i}_ACC,{1500 + i},2026-06-15T10:0{i}:00Z,"{p}"\n'
        for i, p in enumerate(payloads)
    )
    csv_bytes = (
        "transaction_id,sender_account_id,receiver_account_id,amount,timestamp,merchant_id\n"
        + rows
    ).encode("utf-8")
    parsed = robust_read_csv(csv_bytes)
    assert len(parsed) == len(payloads)
    clean_df, report = DataQualityPipeline().process(parsed)
    assert report.schema_findings["valid"] is True
    assert len(clean_df) == len(payloads)
    stored = clean_df.set_index("transaction_id")["merchant_id"].to_dict()
    assert stored["TX_CSV_0"] == "'=cmd|'/C calc'!A0"
    assert stored["TX_CSV_1"] == "'+1+1"
    assert stored["TX_CSV_2"] == "'-1+1"
    assert stored["TX_CSV_3"] == "'@SUM(A1)"
    # Optional-field cleanup strips surrounding whitespace first, so the stored
    # value is the neutralized form of the trimmed payload.
    assert stored["TX_CSV_4"] == "'=1+1"
    # Numeric columns must remain numeric and unchanged by the text sanitizer.
    assert clean_df["amount"].tolist() == [1500.0, 1501.0, 1502.0, 1503.0, 1504.0]


def test_tc13_missing_optional_columns_and_db_telemetry_preservation():
    """TC-13:
    Input: (a) Upload missing `device_id=None`, `ip_address=NaN`, `location=""`, `account_balance=None`;
           (b) DB persistence round-trip with full optional telemetry.
    Expected: (a) No crash/NaN errors & `has_*_telemetry=0`; (b) optional fields survive `metadata_json` reload.
    Reason: Missing telemetry stays neutral while present telemetry is never lost between upload & investigation.
    """
    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    sparse_df = pd.DataFrame(
        [
            {
                "transaction_id": f"SP_{i}",
                "sender_account_id": "ACC_SPARSE",
                "receiver_account_id": f"DEST_{i}",
                "amount": 1000.0 + i,
                "timestamp": (t0 + timedelta(hours=i)).isoformat(),
                "device_id": None,
                "ip_address": float("nan"),
                "location": "",
                "account_balance": None,
            }
            for i in range(4)
        ]
    )
    feats = FeatureExtractorV21.extract_account("ACC_SPARSE", sparse_df, as_of=t0 + timedelta(hours=5))
    assert feats["is_cold_start"] == 0.0
    assert feats["has_device_telemetry"] == 0.0
    assert feats["has_ip_telemetry"] == 0.0
    assert feats["has_location_telemetry"] == 0.0
    assert feats["has_balance_telemetry"] == 0.0
    assert all(np.isfinite(float(v)) for v in feats.values())

    async def _run():
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        Session = async_sessionmaker(engine, expire_on_commit=False)

        async with Session() as session:
            org = Organization(id=uuid.uuid4(), name="P0 Test Bank", slug="p0-test-bank")
            session.add(org)
            await session.flush()

            df = pd.DataFrame(
                [
                    {
                        "transaction_id": "TX_KEEP_1",
                        "sender_account_id": "S_1",
                        "receiver_account_id": "R_1",
                        "amount": 9000.0,
                        "timestamp": "2026-06-15T10:00:00Z",
                        "device_id": "DEV_X1",
                        "ip_address": "45.33.32.12",
                        "location": "Mumbai",
                        "country": "IN",
                        "channel": "MOBILE",
                        "account_balance": 10000.0,
                    },
                    {
                        "transaction_id": "TX_KEEP_1",
                        "sender_account_id": "S_1",
                        "receiver_account_id": "R_1",
                        "amount": 9000.0,
                        "timestamp": "2026-06-15T10:00:00Z",
                    },
                ]
            )

            meta = await persist_transactions(session, org.id, df)
            assert meta["inserted"] == 1
            assert meta["skipped_duplicate_in_file"] == 1
            await session.commit()

            meta2 = await persist_transactions(session, org.id, df.iloc[[0]])
            assert meta2["inserted"] == 0
            assert meta2["skipped_existing"] == 1

            rows = (await session.execute(select(Transaction).where(Transaction.org_id == org.id))).scalars().all()
            reloaded = _rows_to_frame(list(rows))
            assert len(reloaded) == 1
            assert reloaded.iloc[0]["device_id"] == "DEV_X1"
            assert reloaded.iloc[0]["ip_address"] == "45.33.32.12"
            assert reloaded.iloc[0]["location"] == "Mumbai"
            assert reloaded.iloc[0]["channel"] == "MOBILE"
            assert float(reloaded.iloc[0]["account_balance"]) == 10000.0

        await engine.dispose()

    asyncio.run(_run())


@pytest.mark.parametrize(
    ("ratio", "expected_hit"),
    [
        (0.849, False),
        (0.850, True),
        (1.150, True),
        (1.151, False),
    ],
)
def test_tc15_passthrough_ratio_exact_boundaries(ratio: float, expected_hit: bool):
    """TC-15:
    Input: `total_recv=10000`, `total_sent = 10000 * ratio` across `0.849 / 0.850 / 1.150 / 1.151`.
    Expected: `0.850` & `1.150` trigger `RAPID_PASSTHROUGH`; `0.849` & `1.151` do not.
    Reason: Closed-interval boundary `[0.85, 1.15]` must remain exact without `+1e-5` bias.
    """
    t0 = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    recv_amt = 10000.0
    sent_amt = round(recv_amt * ratio, 6)
    df = pd.DataFrame(
        [
            {
                "transaction_id": "B_IN",
                "sender_account_id": "EXT_IN",
                "receiver_account_id": "BOUND_ACC",
                "amount": recv_amt,
                "timestamp": t0.isoformat(),
            },
            {
                "transaction_id": "B_OUT",
                "sender_account_id": "BOUND_ACC",
                "receiver_account_id": "EXT_OUT",
                "amount": sent_amt,
                "timestamp": (t0 + timedelta(minutes=30)).isoformat(),
            },
        ]
    )
    _, detected, _ = TemporalAnalysisEngine().analyze_rules("BOUND_ACC", df, as_of=t0 + timedelta(hours=1))
    hit = any(p["pattern"] == "RAPID_PASSTHROUGH" for p in detected)
    assert hit is expected_hit


def test_geo_location_normalization_and_unresolved_fallback():
    """Extra FP Check (F2):
    Input: `"Mumbai"` -> `"Mumbai, IN"` (5 min apart) and `"SmallHamlet Nowhere"`.
    Expected: `"Mumbai"` == `"Mumbai, IN"` (`0.0 km/h`), unknown city sets `geo_unresolved_location_flag=1.0`.
    Reason: Naive string inequality creates false travel alerts when upstream formats city suffixes differently.
    """
    c1, n1 = resolve_location_coords("Mumbai")
    c2, n2 = resolve_location_coords("Mumbai, IN")
    assert c1 is not None and c1 == c2
    assert n1 == n2 == "mumbai"
    assert haversine_km(c1[0], c1[1], c2[0], c2[1]) == 0.0

    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    same_city_df = pd.DataFrame(
        [
            {
                "transaction_id": "G1",
                "sender_account_id": "TRAV_ACC",
                "receiver_account_id": "M1",
                "amount": 500.0,
                "timestamp": t0.isoformat(),
                "location": "Mumbai",
            },
            {
                "transaction_id": "G2",
                "sender_account_id": "TRAV_ACC",
                "receiver_account_id": "M2",
                "amount": 600.0,
                "timestamp": (t0 + timedelta(minutes=5)).isoformat(),
                "location": "Mumbai, IN",
            },
        ]
    )
    feats_same = FeatureExtractorV21.extract_account("TRAV_ACC", same_city_df, as_of=t0 + timedelta(minutes=10))
    assert feats_same["geo_max_implied_kmh"] == 0.0
    assert feats_same["geo_impossible_hops"] == 0.0
    assert feats_same["geo_unresolved_location_flag"] == 0.0

    unresolved_df = same_city_df.copy()
    unresolved_df.loc[1, "location"] = "SmallHamlet Nowhere"
    feats_unk = FeatureExtractorV21.extract_account("TRAV_ACC", unresolved_df, as_of=t0 + timedelta(minutes=10))
    assert feats_unk["geo_unresolved_location_flag"] == 1.0
    assert feats_unk["geo_impossible_hops"] == 0.0
    temp_unk = TemporalAnalysisEngine().analyze_account("TRAV_ACC", unresolved_df, as_of=t0 + timedelta(minutes=10))
    assert not any(p["pattern"] == "GEO_IMPOSSIBLE_TRAVEL" for p in temp_unk.detected_patterns)


def test_strict_as_of_causality_determinism_and_v20_compatibility():
    """Extra Causality & Compatibility Check:
    Input: Past transactions <= `cutoff`, identical DF + future row (`ts > cutoff`), and shuffled DF.
    Expected: Exact equality of V2.1 features & Temporal rules across past/future/shuffled + V2.0 52-feat parity.
    Reason: Prevents lookahead leakage and guarantees reproducible inference regardless of row order.
    """
    assert FEATURE_SCHEMA_VERSION == "2.0.0"
    assert FEATURE_SCHEMA_VERSION_V2_1 == "2.1.0"
    assert len(FEATURE_NAMES_V2) == 52
    assert len(FEATURE_NAMES_V2_1) == 76

    t0 = datetime(2026, 6, 15, 10, 0, tzinfo=timezone.utc)
    cutoff = t0 + timedelta(hours=3)
    base_rows = [
        {
            "transaction_id": "C1",
            "sender_account_id": "EXT_1",
            "receiver_account_id": "DET_ACC",
            "amount": 20000.0,
            "timestamp": t0.isoformat(),
            "location": "Delhi",
            "channel": "UPI",
        },
        {
            "transaction_id": "C2",
            "sender_account_id": "DET_ACC",
            "receiver_account_id": "EXT_2",
            "amount": 20.0,
            "timestamp": (t0 + timedelta(hours=1)).isoformat(),
            "location": "Delhi",
            "channel": "MOBILE",
            "account_balance": 20000.0,
        },
        {
            "transaction_id": "C3",
            "sender_account_id": "DET_ACC",
            "receiver_account_id": "EXT_3",
            "amount": 18000.0,
            "timestamp": (t0 + timedelta(hours=1, minutes=20)).isoformat(),
            "location": "Delhi",
            "channel": "MOBILE",
            "account_balance": 19980.0,
        },
    ]
    future_row = {
        "transaction_id": "C_FUTURE",
        "sender_account_id": "DET_ACC",
        "receiver_account_id": "EXT_4",
        "amount": 500000.0,
        "timestamp": (t0 + timedelta(days=5)).isoformat(),
        "location": "Tokyo",
        "channel": "NET_BANKING",
        "account_balance": 500000.0,
    }

    df_past = pd.DataFrame(base_rows)
    df_with_future = pd.DataFrame(base_rows + [future_row])
    df_shuffled = df_with_future.sample(frac=1.0, random_state=99).reset_index(drop=True)

    f_v2 = FeatureExtractorV2.extract_account("DET_ACC", df_past, as_of=cutoff)
    assert len(f_v2) == 52

    f1 = FeatureExtractorV21.extract_account("DET_ACC", df_past, as_of=cutoff)
    f2 = FeatureExtractorV21.extract_account("DET_ACC", df_with_future, as_of=cutoff)
    f3 = FeatureExtractorV21.extract_account("DET_ACC", df_shuffled, as_of=cutoff)
    assert f1 == f2 == f3

    r1, d1, _ = TemporalAnalysisEngine().analyze_rules("DET_ACC", df_past, as_of=cutoff)
    r2, d2, _ = TemporalAnalysisEngine().analyze_rules("DET_ACC", df_with_future, as_of=cutoff)
    assert r1 == r2
    assert d1 == d2
