"""
AEGIS - Temporal Transaction Analysis Engine
Combines Rule-Based Velocity Pattern Matching + Transformer Sequence Anomaly Modeling.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
import pandas as pd
from ml.features.config_loader import load_detection_thresholds
from ml.features.p0_signals import P0Config, compute_account_p0_signals
from ml.features.p1_p2_signals import compute_account_p1_p2_signals
from ml.fusion.evidence import EvidenceItem, EvidenceSourceType, EvidenceSeverity
from ml.temporal.transformer import TemporalTransformerEngine


@dataclass
class TemporalEvidence:
    account_id: str
    temporal_score: float = 0.0
    transformer_score: float = 0.0
    detected_patterns: list[dict] = field(default_factory=list)
    evidence_items: list[EvidenceItem] = field(default_factory=list)
    risk_level: str = "LOW"
    confidence: float = 0.90
    transformer_experimental: bool = True
    transformer_status: str = "UNTRAINED"
    informative: bool = True
    reason_codes: list[str] = field(default_factory=list)


class TemporalAnalysisEngine:
    def __init__(self):
        self.transformer_engine = TemporalTransformerEngine()

    def analyze_rules(
        self,
        account_id: str,
        df: pd.DataFrame,
        *,
        as_of: datetime | None = None,
        p0_config: P0Config | None = None,
        shared_ip_stats: tuple[int, int] | None = None,
        shared_ja3_stats: tuple[int, str] | None = None,
        batch_ctx: dict[str, Any] | None = None,
    ) -> tuple[float, list[dict], list[EvidenceItem]]:
        if df is None or df.empty or ("sender_account_id" not in df.columns and "receiver_account_id" not in df.columns):
            return 0.0, [], []

        cfg = p0_config or P0Config()
        tcfg = load_detection_thresholds()
        p_min = float(tcfg.get("passthrough_ratio_min", 0.85))
        p_max = float(tcfg.get("passthrough_ratio_max", 1.15))
        p_z = float(tcfg.get("passthrough_zscore_min", 2.0))
        drain_alert = float(tcfg.get("balance_drain_alert_ratio", 0.85))
        drain_repeat = float(tcfg.get("balance_drain_repeat_ratio", 0.92))
        work = df.copy()
        work["ts"] = pd.to_datetime(work["timestamp"], errors="coerce", utc=True)
        work = work.dropna(subset=["ts"])
        if as_of is not None:
            cutoff = pd.Timestamp(as_of)
            if cutoff.tzinfo is None:
                cutoff = cutoff.tz_localize("UTC")
            work = work[work["ts"] <= cutoff]

        work["sender_account_id"] = work["sender_account_id"].astype(str)
        work["receiver_account_id"] = work["receiver_account_id"].astype(str)
        work["amount"] = pd.to_numeric(work["amount"], errors="coerce").fillna(0.0).clip(lower=0.0)

        acc_txs = work[(work["sender_account_id"] == account_id) | (work["receiver_account_id"] == account_id)].copy()
        if acc_txs.empty:
            return 0.0, [], []

        acc_txs = acc_txs.sort_values(by="ts", kind="mergesort")

        detected = []
        evidence_list: list[EvidenceItem] = []
        score = 0.0

        # Pattern 1: Burst Activity (High volume in short time)
        if len(acc_txs) >= 10:
            duration_hrs = max(0.1, (acc_txs["ts"].max() - acc_txs["ts"].min()).total_seconds() / 3600.0)
            velocity = len(acc_txs) / duration_hrs
            if velocity >= 2.0 or len(acc_txs) >= 15:
                detected.append({
                    "pattern": "BURST_ACTIVITY",
                    "description": f"High volume transaction burst detected ({len(acc_txs)} transactions across {round(duration_hrs, 1)} hrs)",
                    "severity": 0.7,
                })
                score += 35.0
                evidence_list.append(EvidenceItem(
                    source_type=EvidenceSourceType.TEMPORAL_RULE,
                    source_record=str(acc_txs.iloc[-1].get("transaction_id", "")),
                    entity_id=account_id,
                    feature="transaction_velocity_burst",
                    observed_value=round(velocity, 2),
                    expected_value="< 1.0 tx/hr",
                    severity=EvidenceSeverity.HIGH,
                    score_contribution=35.0,
                    rule_or_model="Rule_TemporalBurst_v1.0",
                    description=f"Transaction velocity surged to {round(velocity, 2)} tx/hr.",
                ))

        # Pattern 2: Rapid Passthrough / Immediate cashout (Mule hallmark)
        sends = acc_txs[acc_txs["sender_account_id"] == account_id]
        receives = acc_txs[acc_txs["receiver_account_id"] == account_id]

        if not sends.empty and not receives.empty:
            total_sent = float(sends["amount"].sum())
            total_recv = float(receives["amount"].sum())
            ratio = (total_sent / total_recv) if total_recv > 0.0 else 0.0

            if total_recv > 0.0 and (p_min - 1e-9) <= ratio <= (p_max + 1e-9):
                detected.append({
                    "pattern": "RAPID_PASSTHROUGH",
                    "description": f"Funds received (${round(total_recv, 2)}) dispersed in near-equal amount (${round(total_sent, 2)})",
                    "severity": 0.85,
                })
                score += 45.0
                evidence_list.append(EvidenceItem(
                    source_type=EvidenceSourceType.TEMPORAL_RULE,
                    source_record=str(sends.iloc[0].get("transaction_id", "")),
                    entity_id=account_id,
                    feature="passthrough_disbursement_ratio",
                    observed_value=round(ratio, 3),
                    expected_value=f"< {p_min:.2f} or > {p_max:.2f}",
                    severity=EvidenceSeverity.CRITICAL,
                    score_contribution=45.0,
                    rule_or_model="Rule_MulePassThrough_v1.0",
                    description="Classic money mule signature: Funds received and rapidly flushed out in near-exact quantity.",
                ))

        # Pattern 3: Repeated Small Structuring Transactions
        small_txs = acc_txs[(acc_txs["amount"] >= 2000) & (acc_txs["amount"] <= 9999)]
        if len(small_txs) >= 3:
            detected.append({
                "pattern": "STRUCTURING_REPEATED_AMOUNTS",
                "description": f"{len(small_txs)} transactions just below threshold amount detected",
                "severity": 0.6,
            })
            score += 20.0
            evidence_list.append(EvidenceItem(
                source_type=EvidenceSourceType.TEMPORAL_RULE,
                source_record=str(small_txs.iloc[0].get("transaction_id", "")),
                entity_id=account_id,
                feature="structuring_sub_threshold",
                observed_value=len(small_txs),
                expected_value="< 2 structured transfers",
                severity=EvidenceSeverity.HIGH,
                score_contribution=20.0,
                rule_or_model="Rule_StructuringPattern_v1.0",
                description=f"Detected {len(small_txs)} clustered payments structured beneath reporting limits.",
            ))

        # P0 Rules (strictly causal using as_of + missingness-aware telemetry)
        p0 = compute_account_p0_signals(
            account_id,
            acc_txs,
            sends,
            receives,
            as_of=as_of,
            shared_ip_stats=shared_ip_stats,
            shared_ja3_stats=shared_ja3_stats,
            cfg=cfg,
        )
        p0_feats = p0["features"]
        win_flows = p0["window_flows"]

        # Pattern 4 (F5): Windowed Passthrough (24h / 7d) catching aged dormant-turned-mule accounts
        if not any(p["pattern"] == "RAPID_PASSTHROUGH" for p in detected):
            r24_val = p0_feats["passthrough_ratio_24h"]
            r7d_val = p0_feats["passthrough_ratio_7d"]
            z_val = p0_feats["passthrough_baseline_zscore"]
            win_hit_24h = (
                win_flows["recv_24h"] > 0.0
                and win_flows["sent_24h"] >= 5000.0
                and (p_min - 1e-9) <= r24_val <= (p_max + 1e-9)
            )
            win_hit_7d = (
                win_flows["recv_7d"] > 0.0
                and win_flows["sent_7d"] >= 5000.0
                and (p_min - 1e-9) <= r7d_val <= (p_max + 1e-9)
                and z_val >= p_z
            )
            if win_hit_24h or win_hit_7d:
                win_label = "24h" if win_hit_24h else "7d"
                obs_ratio = r24_val if win_hit_24h else r7d_val
                detected.append({
                    "pattern": "WINDOWED_PASSTHROUGH",
                    "description": f"Windowed ({win_label}) passthrough ratio={obs_ratio:.3f} (baseline z={z_val:.2f}) despite longer account history",
                    "severity": 0.85,
                })
                score += 40.0
                evidence_list.append(EvidenceItem(
                    source_type=EvidenceSourceType.TEMPORAL_RULE,
                    source_record=str(sends.iloc[-1].get("transaction_id", "")) if not sends.empty else account_id,
                    entity_id=account_id,
                    feature=f"passthrough_ratio_{win_label}",
                    observed_value=round(obs_ratio, 3),
                    expected_value=f"Balanced net retention (< {p_min:.2f} or > {p_max:.2f})",
                    severity=EvidenceSeverity.CRITICAL,
                    score_contribution=40.0,
                    rule_or_model="Rule_WindowedPassThrough_v1.0",
                    description=f"Aged/mixed-history account converted to rapid {win_label} cash-out conduit (z={z_val:.2f}).",
                ))

        # Pattern 5 (F1): Account Balance Drain (PRE_TX semantics + ATO context)
        drain_max = p0_feats["balance_drain_ratio_max"]
        drain_cnt = int(p0_feats["balance_drain_high_count"])
        chan_switches = int(p0_feats["channel_switch_1h_count"])
        new_dev_drain = bool(p0["new_device_with_drain"])
        geo_hops = int(p0_feats["geo_impossible_hops"])
        geo_kmh = p0_feats["geo_max_implied_kmh"]

        if p0_feats["has_balance_telemetry"] > 0.0 and (
            (drain_max >= drain_alert and (new_dev_drain or chan_switches >= 1 or geo_hops >= 1))
            or (drain_max >= drain_repeat and drain_cnt >= 2)
        ):
            detected.append({
                "pattern": "ATO_BALANCE_DRAIN",
                "description": f"Pre-tx balance drain ratio reached {drain_max:.2f} with ATO context (new_dev={new_dev_drain}, ch_switch={chan_switches}, geo_hops={geo_hops})",
                "severity": 0.85,
            })
            score += 35.0
            evidence_list.append(EvidenceItem(
                source_type=EvidenceSourceType.TEMPORAL_RULE,
                source_record=str(sends.iloc[-1].get("transaction_id", "")) if not sends.empty else account_id,
                entity_id=account_id,
                feature="balance_drain_ratio_max",
                observed_value=round(drain_max, 3),
                expected_value=f"< {drain_alert:.2f} ({cfg.balance_semantics})",
                severity=EvidenceSeverity.CRITICAL,
                score_contribution=35.0,
                rule_or_model="Rule_AccountBalanceDrain_v1.0",
                description=f"Account takeover indicator: {drain_max*100:.1f}% pre-transaction balance drained alongside device/channel/geo anomaly.",
            ))

        # Pattern 6 (F2): Geo-Impossible Travel (Haversine km/h >= threshold, downgraded on same-device continuity)
        same_dev_travel = bool(p0.get("same_device_travel", False))
        if geo_hops >= 1 and p0_feats["has_location_telemetry"] > 0.0:
            downgraded = same_dev_travel and not new_dev_drain and drain_max < 0.80
            geo_pts = 15.0 if downgraded else 35.0
            geo_sev = EvidenceSeverity.MEDIUM if downgraded else EvidenceSeverity.HIGH
            detected.append({
                "pattern": "GEO_IMPOSSIBLE_TRAVEL",
                "description": (
                    f"Implied physical velocity reached {geo_kmh:.1f} km/h across {geo_hops} hop(s) "
                    + ("(downgraded due to same-device continuity)" if downgraded else f"(>= {cfg.geo_max_speed_kmh:.0f} km/h)")
                ),
                "severity": 0.45 if downgraded else 0.85,
            })
            score += geo_pts
            evidence_list.append(EvidenceItem(
                source_type=EvidenceSourceType.TEMPORAL_RULE,
                source_record=str(acc_txs.iloc[-1].get("transaction_id", "")),
                entity_id=account_id,
                feature="geo_max_implied_kmh",
                observed_value=round(geo_kmh, 1),
                expected_value=f"< {cfg.geo_max_speed_kmh:.0f} km/h",
                severity=geo_sev,
                score_contribution=geo_pts,
                rule_or_model="Rule_GeoImpossibleTravel_v1.0",
                description=(
                    f"Location velocity jump ({geo_kmh:.0f} km/h) detected"
                    + (" with same continuous device." if downgraded else " across consecutive transactions.")
                ),
            ))
            if drain_max >= 0.80 or new_dev_drain:
                detected.append({
                    "pattern": "ATO_GEO_SWEEP",
                    "description": f"Combined impossible travel ({geo_kmh:.0f} km/h) and balance sweep/new device",
                    "severity": 0.90,
                })
                score += 15.0

        # Pattern 7 (F3): Micro-Probe -> Large Sweep
        probe_spikes = int(p0_feats["micro_probe_spike_count"])
        probe_ratio = p0_feats["probe_then_spike_ratio"]
        if probe_spikes >= 1:
            detected.append({
                "pattern": "MICRO_PROBE_SWEEP",
                "description": f"Detected {probe_spikes} micro-probe(s) followed by large outbound sweep (max ratio={probe_ratio:.1f}x within {int(cfg.probe_spike_window_sec)}s)",
                "severity": 0.80,
            })
            score += 35.0
            evidence_list.append(EvidenceItem(
                source_type=EvidenceSourceType.TEMPORAL_RULE,
                source_record=str(sends.iloc[-1].get("transaction_id", "")) if not sends.empty else account_id,
                entity_id=account_id,
                feature="probe_then_spike_ratio",
                observed_value=round(probe_ratio, 2),
                expected_value="< 20.0x after <=25 probe",
                severity=EvidenceSeverity.HIGH,
                score_contribution=35.0,
                rule_or_model="Rule_MicroProbeSpike_v1.0",
                description=f"Small balance-testing probe followed within 1h by {probe_ratio:.1f}x outbound sweep.",
            ))

        # P1 & P2 Causal Signals
        p1p2_out = compute_account_p1_p2_signals(
            account_id,
            acc_txs,
            sends,
            receives,
            as_of=as_of,
            batch_ctx=batch_ctx,
            thresholds=tcfg,
        )
        p1_feats = p1p2_out["features"]

        # Edge downgrade: festival retail bursts across established merchants on owner device
        if p1p2_out["is_festival_burst_benign"] and any(p["pattern"] == "BURST_ACTIVITY" for p in detected):
            score = max(0.0, score - 25.0)
            for p in detected:
                if p["pattern"] == "BURST_ACTIVITY":
                    p["severity"] = 0.25
                    p["description"] += " [downgraded: established retail merchant & owner device]"

        # Pattern 8 (F7): Sub-2000 Micro-Smurfing
        min_micro_cnt = int(tcfg.get("micro_structuring_min_count", 5))
        if p1_feats["low_cv_cluster_count_24h"] >= min_micro_cnt:
            detected.append({
                "pattern": "MICRO_STRUCTURING",
                "description": f"Uniform sub-threshold outbound batch ({int(p1_feats['low_cv_cluster_count_24h'])} low-CV txs in 24h)",
                "severity": 0.72,
            })
            score += 25.0
            evidence_list.append(EvidenceItem(
                source_type=EvidenceSourceType.TEMPORAL_RULE,
                source_record=str(sends.iloc[-1].get("transaction_id", "")) if not sends.empty else account_id,
                entity_id=account_id,
                feature="low_cv_cluster_count_24h",
                observed_value=int(p1_feats["low_cv_cluster_count_24h"]),
                expected_value=f"< {min_micro_cnt} uniform sub-2000 splits",
                severity=EvidenceSeverity.MEDIUM,
                score_contribution=25.0,
                rule_or_model="Rule_MicroStructuring_v1.0",
                description="Uniform repeated micro-transfers structured below legacy reporting thresholds.",
            ))

        # Pattern 9 (F8): Cross-Currency FX Passthrough Layering
        fx_ratio = p1_feats["fx_normalized_passthrough_ratio"]
        if p1_feats["currency_diversity_24h"] >= 2.0 and (p_min - 1e-9) <= fx_ratio <= (p_max + 1e-9):
            detected.append({
                "pattern": "FX_PASSTHROUGH_LAYERING",
                "description": f"Cross-currency inbound/outbound passthrough ratio={fx_ratio:.3f} (USD-normalized)",
                "severity": 0.82,
            })
            score += 35.0
            evidence_list.append(EvidenceItem(
                source_type=EvidenceSourceType.TEMPORAL_RULE,
                source_record=str(sends.iloc[-1].get("transaction_id", "")) if not sends.empty else account_id,
                entity_id=account_id,
                feature="fx_normalized_passthrough_ratio",
                observed_value=round(fx_ratio, 3),
                expected_value="Single-currency or < 0.85 / > 1.15",
                severity=EvidenceSeverity.HIGH,
                score_contribution=35.0,
                rule_or_model="Rule_FXLayering_v1.0",
                description="Rapid cross-currency inflow and outflow closely matching under USD FX conversion.",
            ))

        # Pattern 10 (F4): SIM-Swap / Credential Reset Night Cashout
        if p1_feats["new_device_new_beneficiary_flag"] >= 1.0:
            detected.append({
                "pattern": "SIM_SWAP_NIGHT_CASHOUT",
                "description": "New device sending funds to novel beneficiary during off-hour [00:00-05:00) window",
                "severity": 0.82,
            })
            score += 35.0
            evidence_list.append(EvidenceItem(
                source_type=EvidenceSourceType.TEMPORAL_RULE,
                source_record=str(sends.iloc[-1].get("transaction_id", "")) if not sends.empty else account_id,
                entity_id=account_id,
                feature="new_device_new_beneficiary_flag",
                observed_value=1.0,
                expected_value="0.0",
                severity=EvidenceSeverity.HIGH,
                score_contribution=35.0,
                rule_or_model="Rule_SimSwapNightCashout_v1.0",
                description="New device paired with first-time beneficiary transfer during high-risk night hours.",
            ))

        # Pattern 11 (F9): Shell Merchant Collusion
        if (
            len(acc_txs) >= 5
            and p1_feats["merchant_hhi"] >= float(tcfg.get("shell_merchant_min_hhi", 0.70))
            and p1_feats["merchant_night_tx_ratio"] >= float(tcfg.get("shell_merchant_min_night_ratio", 0.50))
        ):
            detected.append({
                "pattern": "SHELL_MERCHANT_COLLUSION",
                "description": f"Merchant concentration HHI={p1_feats['merchant_hhi']:.2f} with night ratio={p1_feats['merchant_night_tx_ratio']:.2f}",
                "severity": 0.75,
            })
            score += 25.0

        # Pattern 12 (F10): Vishing Ascending Step-Up Sequence
        min_steps = int(tcfg.get("vishing_min_ascending_steps", 3))
        if (
            p1_feats["ascending_amount_sequence_1h"] >= min_steps
            and p1_feats["novel_counterparty_ratio"] >= 0.60
            and p1_feats["amount_vs_user_p95"] >= 2.0
        ):
            detected.append({
                "pattern": "VISHING_ASCENDING_TRANSFER",
                "description": f"Escalating sequence of {int(p1_feats['ascending_amount_sequence_1h'])} novel transfers in 1h (>=2x p95)",
                "severity": 0.78,
            })
            score += 30.0

        # Pattern 13 (F11): Card BIN Brute-Force Enumeration
        bin_burst_min = int(tcfg.get("bin_bruteforce_sub10s_count", 4))
        bin_ip_min = int(tcfg.get("bin_bruteforce_ip_accounts_10m", 5))
        if (
            p1_feats["sub_10sec_burst_count"] >= bin_burst_min
            or p1_feats["ip_distinct_accounts_10m"] >= bin_ip_min
        ):
            detected.append({
                "pattern": "BIN_BRUTE_FORCE_BURST",
                "description": (
                    f"Detected {int(p1_feats['sub_10sec_burst_count'])} sub-10s enumeration bursts "
                    f"and {int(p1_feats['ip_distinct_accounts_10m'])} accounts on one IP/10m"
                ),
                "severity": 0.78,
            })
            score += 30.0

        # Pattern 14: Low-and-Slow Drip Passthrough (30d/90d)
        if (
            not any(p["pattern"] in {"RAPID_PASSTHROUGH", "WINDOWED_PASSTHROUGH"} for p in detected)
            and len(sends) >= 3
            and len(receives) >= 3
            and (
                (p_min - 1e-9) <= p1_feats["passthrough_ratio_30d"] <= (p_max + 1e-9)
                or (p_min - 1e-9) <= p1_feats["passthrough_ratio_90d"] <= (p_max + 1e-9)
            )
        ):
            slow_r = p1_feats["passthrough_ratio_30d"] or p1_feats["passthrough_ratio_90d"]
            detected.append({
                "pattern": "LOW_AND_SLOW_PASSTHROUGH",
                "description": f"Long-horizon (30d/90d) drip passthrough ratio={slow_r:.3f}",
                "severity": 0.74,
            })
            score += 30.0

        # Weak-to-moderate JA3 TLS fingerprint signals (only active when enable_ja3_signal=True;
        # capped at <= 25 pts so JA3 alone can never trigger high-confidence risk or hard blocks).
        ja3_sig = p0.get("ja3_signals") or {}
        if cfg.enable_ja3_signal and ja3_sig.get("flags"):
            ja3_pts = 0.0
            if "SHARED_JA3_ACCOUNTS" in ja3_sig["flags"]:
                cnt_j = int(ja3_sig["shared_ja3_accounts"])
                tok_j = str(ja3_sig.get("shared_ja3_token") or "ja3_masked")
                pts = 12.0
                ja3_pts += pts
                detected.append({
                    "pattern": "SHARED_JA3_ACCOUNTS",
                    "description": f"Weak/moderate signal: {cnt_j} accounts shared non-browser JA3 ({tok_j}) in window.",
                    "severity": 0.40,
                })
                evidence_list.append(EvidenceItem(
                    source_type=EvidenceSourceType.TEMPORAL_RULE,
                    source_record=account_id,
                    entity_id=account_id,
                    feature="shared_ja3_accounts",
                    observed_value=f"{cnt_j} ({tok_j})",
                    expected_value=f"< {cfg.ja3_shared_min_accounts} distinct accounts",
                    severity=EvidenceSeverity.LOW,
                    score_contribution=pts,
                    rule_or_model="Rule_JA3SharedCluster_v1.0",
                    description="Corroborating TLS client clustering (weak signal; popular browsers allowlisted).",
                ))
            if "JA3_KNOWN_AUTOMATION" in ja3_sig["flags"]:
                lbl_j = str(ja3_sig.get("automation_label") or "automation client")
                tok_j = str(ja3_sig.get("automation_ja3_token") or "ja3_masked")
                pts = 15.0
                ja3_pts += pts
                detected.append({
                    "pattern": "JA3_KNOWN_AUTOMATION",
                    "description": f"Moderate automation indicator: matched known headless/script JA3 ({tok_j}: {lbl_j}).",
                    "severity": 0.45,
                })
                evidence_list.append(EvidenceItem(
                    source_type=EvidenceSourceType.TEMPORAL_RULE,
                    source_record=account_id,
                    entity_id=account_id,
                    feature="ja3_known_automation",
                    observed_value=tok_j,
                    expected_value="Non-automation browser TLS",
                    severity=EvidenceSeverity.MEDIUM,
                    score_contribution=pts,
                    rule_or_model="Rule_JA3KnownAutomation_v1.0",
                    description="Client TLS matched curated automation list (supporting evidence only).",
                ))
            if "JA3_ROTATION" in ja3_sig["flags"]:
                dist_j = int(ja3_sig["distinct_ja3_in_window"])
                pts = 12.0
                ja3_pts += pts
                detected.append({
                    "pattern": "JA3_ROTATION",
                    "description": f"Moderate client-churn signal: {dist_j} distinct JA3 fingerprints observed in window.",
                    "severity": 0.42,
                })
                evidence_list.append(EvidenceItem(
                    source_type=EvidenceSourceType.TEMPORAL_RULE,
                    source_record=account_id,
                    entity_id=account_id,
                    feature="ja3_rotation_count",
                    observed_value=dist_j,
                    expected_value=f"< {cfg.ja3_rotation_min_distinct} distinct JA3 hashes",
                    severity=EvidenceSeverity.MEDIUM,
                    score_contribution=pts,
                    rule_or_model="Rule_JA3Rotation_v1.0",
                    description="Rapid client TLS fingerprint rotation observed within window.",
                ))
            score += min(25.0, ja3_pts)

        # Explicit Payroll Whitelist Indicator (zero risk penalty)
        if p1p2_out["is_payroll_whitelisted"] and score == 0.0:
            detected.append({
                "pattern": "LEGITIMATE_PAYROLL_PATTERN",
                "description": "Recurring inbound-free dispersal signature consistent with payroll hub",
                "severity": 0.0,
            })

        return round(score, 1), detected, evidence_list

    def blend_results(
        self,
        account_id: str,
        rule_score: float,
        detected_patterns: list[dict],
        evidence_list: list[EvidenceItem],
        t_score: float,
        *,
        informative: bool = True,
    ) -> TemporalEvidence:
        ev_items = list(evidence_list)
        capped_rule_score = min(100.0, round(float(rule_score), 1))
        transformer_experimental = bool(
            getattr(self.transformer_engine, "is_experimental", True)
        )
        if t_score >= 50.0 and not transformer_experimental:
            ev_items.append(EvidenceItem(
                source_type=EvidenceSourceType.TEMPORAL_TRANSFORMER,
                source_record=account_id,
                entity_id=account_id,
                feature="transformer_sequence_anomaly",
                observed_value=t_score,
                expected_value="< 40.0",
                severity=EvidenceSeverity.HIGH if t_score >= 75.0 else EvidenceSeverity.MEDIUM,
                score_contribution=round(t_score * 0.3, 1),
                rule_or_model="PyTorch_TransformerSequence_v1.0",
                description=f"Neural sequence encoder flagged temporal flow anomaly score of {t_score}/100.",
            ))

        if transformer_experimental:
            # Experimental model output is recorded but never blended into risk.
            final_temporal_score = capped_rule_score
        elif capped_rule_score == 0:
            final_temporal_score = min(20.0, round(t_score * 0.2, 1))
        else:
            final_temporal_score = min(100.0, round((capped_rule_score * 0.65) + (t_score * 0.35), 1))
        risk_level = "CRITICAL" if final_temporal_score >= 80 else "HIGH" if final_temporal_score >= 60 else "MODERATE" if final_temporal_score >= 30 else "LOW"
        reason_codes = [str(p.get("pattern", "")) for p in detected_patterns if p.get("pattern")]
        if not informative and "COLD_START_UNINFORMATIVE" not in reason_codes:
            reason_codes.append("COLD_START_UNINFORMATIVE")

        return TemporalEvidence(
            account_id=account_id,
            temporal_score=final_temporal_score,
            transformer_score=t_score,
            detected_patterns=detected_patterns,
            evidence_items=ev_items,
            risk_level=risk_level,
            confidence=0.92 if informative else 0.40,
            transformer_experimental=transformer_experimental,
            transformer_status=getattr(self.transformer_engine, "model_status", "UNTRAINED"),
            informative=informative,
            reason_codes=reason_codes,
        )

    def analyze_account(
        self,
        account_id: str,
        df: pd.DataFrame,
        *,
        as_of: datetime | None = None,
        p0_config: P0Config | None = None,
    ) -> TemporalEvidence:
        cfg = p0_config or P0Config()
        score, detected, evidence_list = self.analyze_rules(account_id, df, as_of=as_of, p0_config=cfg)
        acc_txs_count = 0
        if df is not None and not df.empty and {"sender_account_id", "receiver_account_id"}.issubset(df.columns):
            sub = df[(df["sender_account_id"].astype(str) == account_id) | (df["receiver_account_id"].astype(str) == account_id)]
            if as_of is not None and not sub.empty and "timestamp" in sub.columns:
                ts = pd.to_datetime(sub["timestamp"], errors="coerce", utc=True)
                cutoff = pd.Timestamp(as_of)
                if cutoff.tzinfo is None:
                    cutoff = cutoff.tz_localize("UTC")
                sub = sub[ts <= cutoff]
            acc_txs_count = len(sub)
        trans_result = self.transformer_engine.predict_account(account_id, df)
        t_score = trans_result["temporal_transformer_score"]
        return self.blend_results(
            account_id,
            score,
            detected,
            evidence_list,
            t_score,
            informative=acc_txs_count >= cfg.cold_start_min_tx,
        )
