# AEGIS Fraud Coverage & Roadmap (`v2.1` – `v2.3`)

## 1. Current vs New Detection Coverage

| Fraud Typology | `v2.0.0` Baseline | `v2.1`–`v2.3` Coverage | Primary Layer & Artifact |
| :--- | :--- | :--- | :--- |
| Classic rapid passthrough mule | Covered (lifetime `[0.85, 1.15]`) | Exact interval `[0.850, 1.150]` (`1e-9` tolerance) | `ml/temporal/engine.py` |
| Aged / masked-history passthrough (`F5`) | Missed (diluted lifetime sum) | **`WINDOWED_PASSTHROUGH`** (`24h`/`7d` + z-score) | `ml/features/p0_signals.py`, `ml/temporal/engine.py` |
| Account Takeover balance sweep (`F1`) | Unmodeled | **`ATO_BALANCE_DRAIN`** (`PRE_TX`/`POST_TX` + new device/channel) | `ml/features/p0_signals.py`, `ml/temporal/engine.py` |
| Geo-impossible travel (`F2`) | Unmodeled | **`GEO_IMPOSSIBLE_TRAVEL` / `ATO_GEO_SWEEP`** (normalized city/lat-lon Haversine `>= 900 km/h` + same-device downgrade) | `ml/features/p0_signals.py`, `ml/temporal/engine.py` |
| Micro-probe -> large cashout sweep (`F3`) | Missed | **`MICRO_PROBE_SWEEP`** (`np.searchsorted` + deque `O(N log N)`) | `ml/features/p0_signals.py`, `ml/temporal/engine.py` |
| SIM-swap / credential reset night cashout (`F4`) | Missed | **`SIM_SWAP_NIGHT_CASHOUT`** (`00:00–05:00`, new device + new beneficiary) | `ml/features/p1_p2_signals.py`, `ml/temporal/engine.py` |
| Shared IP farm / device spoofing (`F16`) | Bypassed by spoofed `device_id` | **`SHARED_IP_FARM`** (`1h` window, skips RFC1918, `100.64.0.0/10` CGNAT & allowlist) | `ml/graph/engine.py`, `ml/graph/intelligence_v2.py` |
| Co-beneficiary syndicate (`F6`) | Missed | **`CO_BENEFICIARY_CONCENTRATION`** (`>= 5` distinct senders -> 1 beneficiary) | `ml/features/p1_p2_signals.py`, `ml/graph/intelligence_v2.py` |
| Sub-2000 micro-smurfing (`F7`) | Missed (`2000..9999` only) | **`MICRO_STRUCTURING`** (`CV <= 0.08`, `count >= 5`, user-median deviation) | `ml/features/p1_p2_signals.py`, `ml/temporal/engine.py` |
| Cross-currency FX arbitrage layering (`F8`) | Missed | **`FX_PASSTHROUGH_LAYERING`** (configurable `fx_rates_to_usd` YAML table) | `config/detection_thresholds.yaml`, `ml/features/p1_p2_signals.py` |
| Shell merchant (`F9`), Vishing (`F10`), BIN burst (`F11`) | Missed | **`SHELL_MERCHANT_COLLUSION`**, **`VISHING_ASCENDING_TRANSFER`**, **`BIN_BRUTE_FORCE_BURST`** | `ml/features/p1_p2_signals.py`, `ml/temporal/engine.py` |
| Split-hop peel chains (`F13`) | Missed (requires closed rings) | **`PEEL_CHAIN_DETECTED`** (decay `0.85..0.98`, depth `>= 3` within `6h`) | `ml/features/p1_p2_signals.py`, `ml/graph/intelligence_v2.py` |
| `/24` batch drop (`F12`), wash turnover (`F14`), refund abuse (`F15`) | Missed | **`SYNCHRONIZED_BATCH_DROP`**, `turnover_to_netflow_ratio`, `reversal_to_spend_ratio` | `ml/features/p1_p2_signals.py`, `ml/graph/engine.py` |
| Cold-start `< 3` tx & missing optional fields | Partial (`temporal >= 2`, `NaN` coerced) | **`COLD_START_UNINFORMATIVE`** + `informative=False` + `has_*_telemetry` + `metadata_json` DB persistence | `pipeline_orchestrator.py`, `ingestion.py`, `transaction_loader.py` |

---

## 2. Fraud Scenario Catalogue (`F1`–`F16`)

| ID | Typology | Red-Flag Signals | Engineered Features | Severity |
|---|---|---|---|---|
| `F1` | ATO -> Full Balance Sweep | New `device_id` + channel flip + pre-tx drain >= 85% | `balance_drain_ratio_max`, `is_new_device`, `channel_switch_1h_count` | High |
| `F2` | Geo-Impossible Travel | Physical hop speed `> 900 km/h` across distinct cities | `geo_max_implied_kmh`, `geo_impossible_hops`, `geo_unresolved_location_flag` | High |
| `F3` | Micro-Probing -> Big Sweep | Probe `<= 25` followed within 1h by `>= 20x` sweep (`>= 500`) | `probe_then_spike_ratio`, `micro_probe_spike_count`, `micro_tx_count_24h` | High |
| `F4` | SIM-Swap -> Night Cashout | New device + first-time `beneficiary_id` in `[00:00, 05:00)` | `new_device_new_beneficiary_flag`, `first_seen_beneficiary_amount_ratio` | High |
| `F5` | Aged / Masked-History Mule | `24h`/`7d` passthrough `[0.85, 1.15]` + high baseline z-score | `passthrough_ratio_24h`, `passthrough_ratio_7d`, `passthrough_baseline_zscore` | High |
| `F6` | Co-Beneficiary Syndicate | `>= 5` disjoint senders funneling to one `beneficiary_id` | `shared_beneficiary_accounts`, `beneficiary_in_degree`, `sender_community_concentration` | High |
| `F7` | Sub-2000 Micro-Smurfing | Repeated sub-threshold amounts with `CV <= 0.08` | `low_cv_cluster_count_24h`, `exact_amount_repeat_count`, `median_normalized_amount_dev` | Medium |
| `F8` | Cross-Currency FX Layering | Multi-currency inflow/outflow matching under FX rates in `2h` | `currency_diversity_24h`, `fx_normalized_passthrough_ratio` | Medium |
| `F9` | Shell Merchant Collusion | Single-merchant volume concentration + off-peak settlement | `merchant_hhi`, `merchant_avg_ticket_zscore`, `merchant_night_tx_ratio` | High |
| `F10` | Vishing Step-Up Sequence | Known device + `>= 3` ascending novel transfers `>= 2x p95` | `ascending_amount_sequence_1h`, `novel_counterparty_ratio`, `amount_vs_user_p95` | High |
| `F11` | Card BIN Brute-Force | Sub-10s bursts or `>= 5` accounts per IP in 10 min | `ip_distinct_accounts_10m`, `sub_10sec_burst_count` | High |
| `F12` | Synchronized Batch Drop | Tight timestamp std across `>= 4` accounts in `/24` IP block | `temporal_cooccurrence_score`, `ip_prefix_24_cluster_size` | Medium |
| `F13` | Split-Hop Peel Chain | Directed monotonic hops (`0.85..0.98` retention) in `6h` | `peel_chain_depth_6h`, `hop_decay_consistency` | High |
| `F14` | Circular Wash-Trading | High bilateral volume with near-zero `net_flow` | `turnover_to_netflow_ratio` | Medium |
| `F15` | Refund / Chargeback Bust-Out | Spend spike followed by reversal/refund ratio surge | `reversal_to_spend_ratio` | Medium |
| `F16` | Shared IP Farm (Spoofed Devices) | `>= 3` accounts on non-allowlisted public IP in 1h | `shared_ip_accounts_1h`, `ip_to_device_cardinality_ratio`, `ip_turnover_24h`, `device_turnover_24h` | High |

---

## 3. Edge Cases & False-Positive Handling

- **Salary Day / Payroll Disbursement:** Identified via `payroll_allowlist` or recurring `out_repeat_ratio >= 0.40` with zero inbound/passthrough flow (`LEGITIMATE_PAYROLL_PATTERN`, keeping graph risk `LOW`).
- **Festival / Holiday Sales Burst:** High velocity strictly across repeated established `merchant_id`s on the owner's single known `device_id` with zero inflows downgrades `BURST_ACTIVITY` penalty.
- **Verified Travel / Roaming:** Feasible aviation hops (`<= 900 km/h`, e.g., Mumbai -> Dubai `5.5h`) trigger zero geo alerts; same-device continuity downgrades severity on unexpected velocity jumps.
- **Low-and-Slow Drip Mules (`30d` / `90d`):** Extended lookbacks (`passthrough_ratio_30d`, `passthrough_ratio_90d`) surface weekly passthrough dripping missed by 24h windows (`LOW_AND_SLOW_PASSTHROUGH`).
- **Micro-Amount Laundering & Extreme Class Imbalance (`0.13%`):** Replaced raw accuracy and hardcoded `0.5` thresholds with `CV`/median-normalized structuring plus validation-calibrated FPR threshold selection (`select_threshold_for_fpr`).
- **Cold-Start (`< 3` tx) & Missing Optional Telemetry:** Forces `COLD_START_UNINFORMATIVE` and `informative=False` on temporal & graph layers; preserves `NaN` and exports explicit `has_*_telemetry` indicators without fabricating false signals.
- **Whale Treasury Outlier (`$10M`):** OOD detection triggers `ABSTAIN_HUMAN_REVIEW` safely while surfacing parallel scale-invariant ratios (`passthrough_24h`, `amount_cv`, `reciprocity`, `drain_max`) in `intelligence_v2.supporting_summary`.

---

## 4. Adversarial Threat Model & Mitigations

| Attack Vector | Evasion Technique | Implemented Control |
|---|---|---|
| Scale / Threshold Manipulation | Splits just under `2000` or `_REPORTING_TIERS`; inflates scale volume | Scale-invariant ratio features (`amount_cv`, `passthrough_closeness`, HHI, user-baseline z-score) |
| History Padding / Wash Dilution | Hundreds of benign micro-transfers dilute lifetime ratio before cashout | Multi-scale windows (`1h`, `24h`, `7d`, `30d`, `90d`) + amount-weighted ratios (`F5`) |
| Timestamp Jittering | Spaces burst events `> 60m` apart to evade hard 1h step cutoffs | Parallel sliding bands + continuous exponentially decayed velocity (`decayed_velocity_score`) |
| Device / Session Spoofing | Generates fresh random `device_id` on every login | `/24` IPv4 clustering, shared public IP 1h cardinality, `device_turnover_24h` / `ip_turnover_24h` |
| Threat-Memory Poisoning | Adversary submits repeated `FALSE_POSITIVE` analyst overrides | `UNVERIFIED_QUARANTINE` gate, Ed25519 signed audit trail, `threat_memory_feedback_weight_cap = 0.35`, deterministic `sample_for_blind_reverification` |
| Concept Drift & Covariate Shift | Shifts into new rails, off-peak hours, or regional patterns | `ml/drift.py:assess_v21_feature_drift` (`PSI` + 2-sample `KS`) wired into `GET /api/v1/models/drift` (`v21` payload) + `ChampionDetector` `ood_detected` abstention |

---

## 5. Evaluation Strategy (Imbalanced Fraud Discipline)

AEGIS prohibits reporting accuracy on imbalanced fraud datasets (`0.13%` base rate yields trivial `99.87%` accuracy for an all-negative classifier). Models are benchmarked on chronological, entity-disjoint splits using validation-calibrated thresholds (`select_threshold_for_fpr`) across:
- **PR-AUC** (primary Champion selection criterion) & **ROC-AUC**
- **Recall @ Fixed FPR `<= 1%`** & **False Positives per 1,000 Legitimate Accounts**
- **Recall @ Precision >= 0.80** (`recall_at_p80`) & **Precision@K** (`K=10`)
- **Expected Calibration Error (ECE)** & **Brier Score**
- **Abstention Coverage vs Accepted-Slice Error Rate** under `EvidenceFusionV2` (the comparison script reports an in-distribution scope plus a separate forced-OOD stress row; it does not claim a live cross-generator measurement).

---

## 6. Rule vs ML vs Fusion Decision Matrix

| Decision Category | Primary Layer | Rationale |
|---|---|---|
| Zero/negative amount, bad ISO timestamp, duplicate `transaction_id`, CSV formula injection (`=cmd\|'/C calc'!A0`) | **Deterministic Pre-Ingestion Validation (`Rule`)** | Hard safety & ledger invariants blocked before entering ML. `DataQualityPipeline` neutralizes formula prefixes in text/identifier columns via `sanitize_csv_cell`; numeric fields keep their dtype. |
| Geo-impossible travel, pre-tx balance drain + new device, SIM-swap/channel flip | **Deterministic Temporal / Context Rules (`TemporalAnalysisEngine`)** | Explicit physical/policy invariants producing auditable compliance reason codes. |
| Shared IP farm, co-beneficiary syndicate, split-hop peel chain (`A->B->C->D`) | **Graph Topology Engine (`FinancialGraphEngine` / `GraphIntelligenceV2`)** | Exact structural subgraphs & peer concentration interpretable for investigators. |
| Aged mule windows, micro-smurfing `CV`, FX passthrough, `/24` coordinated timing | **Causal ML Features (`FeatureExtractorV21` / `V22` -> `ChampionDetector`)** | Captures smooth non-linear multi-signal interactions where rigid thresholds generate high FPs. |
| Cold-start (`< 3` tx), domain OOD outlier, degraded/unavailable primary model | **Fusion Policy Gate (`EvidenceFusionV2`)** | Enforces fail-safe `ABSTAIN_HUMAN_REVIEW` escalation instead of blind auto-clearance. |
