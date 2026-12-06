# Issue Group: `[v2.1 / P0]` Core Causal Features, Telemetry Safety & Enrichment Signals

---

## Issue 1: `[P0] F5 Windowed Passthrough (24h/7d + Baseline Z-Score)`
- **Title:** `feat(ml): add causal 24h/7d windowed passthrough ratio and baseline Z-score (F5)`
- **Labels:** `priority:P0`, `area:ml-features`, `area:temporal-engine`
- **Estimate:** `S` | **Dependencies:** None
- **Problem:** `Rule_MulePassThrough_v1.0` evaluates lifetime `total_sent / total_recv`, allowing aged accounts with long benign histories to hide sudden money-mule activation bursts.
- **Acceptance Criteria:**
  - [x] Compute `passthrough_ratio_24h`, `passthrough_ratio_7d`, and `passthrough_baseline_zscore` strictly from Core fields relative to explicit `as_of`.
  - [x] Emit `WINDOWED_PASSTHROUGH` when recent window hits `[0.85, 1.15]` with significant outflow or `zscore >= 2.0`.
  - [x] Preserve exact `[0.850, 1.150]` closed-interval boundaries without `+1e-5` bias.
- **Linked Test Cases:** `TC-03`, `TC-15`

---

## Issue 2: `[P0] Missing-Column Safety, Cold-Start (<3 tx) Gate & DB Telemetry Round-Trip`
- **Title:** `fix(pipeline): enforce cold-start <3 gate, missingness flags, and Transaction.metadata_json persistence`
- **Labels:** `priority:P0`, `area:fusion`, `area:backend-ingestion`
- **Estimate:** `M` | **Dependencies:** None
- **Problem:** Accounts with `1-2` transactions caused noisy confidence; missing optional fields risked naive zero coercion; optional upload telemetry was dropped before PostgreSQL re-investigation.
- **Acceptance Criteria:**
  - [x] Set `is_cold_start=1.0`, `COLD_START_UNINFORMATIVE` reason code, and `informative=False` on temporal & graph layers when `tx_count < 3`.
  - [x] Export explicit `has_device_telemetry`, `has_ip_telemetry`, `has_location_telemetry`, `has_balance_telemetry`, `has_channel_telemetry` flags.
  - [x] Preserve optional `account_balance` `NaN` in `DataQualityPipeline` and round-trip optional columns via `Transaction.metadata_json`.
- **Linked Test Cases:** `TC-07`, `TC-10`, `TC-11`, `TC-12`, `TC-13`, `TC-14`

---

## Issue 3: `[P0] F1 Account Balance Drain & Configurable PRE_TX/POST_TX Semantics`
- **Title:** `feat(ml): add balance_drain_ratio_max with verified PRE_TX config flag and ATO trigger (F1)`
- **Labels:** `priority:P0`, `area:ml-features`, `area:temporal-engine`
- **Estimate:** `S` | **Dependencies:** Issue 2 (`Missing-Column Safety`)
- **Problem:** Account takeovers draining nearly 100% of available funds are missed without ratio features combining balance drain, new devices, and 1h channel switches.
- **Acceptance Criteria:**
  - [x] Document verified `PRE_TX` semantics (`schema_adapter.py:67`) and expose `balance_is_pre_tx` in `config/detection_thresholds.yaml` + settings.
  - [x] Compute `balance_drain_ratio_max`, `balance_drain_high_count`, `is_new_device`, `channel_switch_1h_count`.
  - [x] Emit `ATO_BALANCE_DRAIN` (`ATO_GEO_SWEEP` when combined with impossible travel).
- **Linked Test Cases:** `TC-01`

---

## Issue 4: `[P0] F2 Normalized Geo-Impossible Travel (Haversine km/h & Device Continuity)`
- **Title:** `feat(ml): implement location-normalized Haversine geo-velocity detector (F2)`
- **Labels:** `priority:P0`, `area:ml-features`, `area:temporal-engine`
- **Estimate:** `M` | **Dependencies:** Issue 2 (`Missing-Column Safety`)
- **Problem:** String-inequality checks trigger false alarms on formatting variants (`"Mumbai"` vs `"Mumbai, IN"`) and fail to separate feasible flights from impossible speed jumps.
- **Acceptance Criteria:**
  - [x] Normalize city labels, country suffixes, airport codes, and `lat,lon` pairs via `resolve_location_coords`.
  - [x] Flag jumps exceeding `geo_max_speed_kmh` (`900.0`) over `>= 50 km`; downgrade severity when same continuous `device_id` persists.
  - [x] Set `geo_unresolved_location_flag=1.0` and `geo_max_implied_kmh=0.0` on unmapped locations.
- **Linked Test Cases:** `TC-01`, `TC-09`, Extra same-city FP test

---

## Issue 5: `[P0] F16 Shared IP Emulator Farm Correlation (NAT/CGNAT Safe)`
- **Title:** `feat(graph): add time-windowed shared IP farm detection with CGNAT/NAT allowlist (F16)`
- **Labels:** `priority:P0`, `area:graph-engine`, `area:ml-features`
- **Estimate:** `M` | **Dependencies:** Issue 2 (`Missing-Column Safety`)
- **Problem:** Spoofing randomized `device_id`s bypasses `shared_device_accounts`, while naive IP matching creates false positives across mobile CGNAT and corporate office NAT gateways.
- **Acceptance Criteria:**
  - [x] Compute O(N log N) 1h sliding IP correlation combining `shared_ip_accounts_1h`, `ip_to_device_cardinality_ratio`, `ip_turnover_24h`, `device_turnover_24h`.
  - [x] Exclude RFC1918 private networks, RFC6598 `100.64.0.0/10` CGNAT, and configurable `shared_ip_allowlist`.
  - [x] Emit `SHARED_IP_FARM` in both `FinancialGraphEngine` and `GraphIntelligenceV2`.
- **Linked Test Cases:** `TC-04`, Office NAT/CGNAT FP tests

---

## Issue 6: `[P0] F3 Vectorized Micro-Probe -> Large Sweep Detector & F4 SIM-Swap Night Cashout`
- **Title:** `feat(temporal): add O(N log N) micro-probe sweep (F3) and SIM-swap night cashout (F4)`
- **Labels:** `priority:P0`, `area:ml-features`, `area:performance`
- **Estimate:** `M` | **Dependencies:** Issue 2
- **Problem:** Penny-drop card/account probes followed by large sweeps (`F3`) and midnight new-device new-beneficiary drains (`F4`) bypass static rules; naive nested loops degrade at 1M rows.
- **Acceptance Criteria:**
  - [x] Implement `np.searchsorted` + monotonic `deque` O(N log N) detector (`probe_then_spike_ratio`, `micro_tx_count_24h`, `MICRO_PROBE_SWEEP`).
  - [x] Verify `1,000,000`-row smoke benchmark completes under `5s`.
  - [x] Implement `new_device_new_beneficiary_flag`, `first_seen_beneficiary_amount_ratio`, and `SIM_SWAP_NIGHT_CASHOUT` (`F4`).
- **Linked Test Cases:** `TC-02`, 1M-row smoke test, `test_p1_f4_f9_f10_f11_and_low_slow_drip`
