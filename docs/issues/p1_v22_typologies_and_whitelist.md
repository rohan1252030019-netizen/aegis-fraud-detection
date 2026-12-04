# Issue Group: `[v2.2 / P1]` Multi-Hop Laundering, Micro-Smurfing & False-Positive Controls

---

## Issue 7: `[P1] F13 Split-Hop Peel Chain Detection (A -> B -> C -> D)`
- **Title:** `feat(graph): implement bounded 6h directed peel chain detector (F13)`
- **Labels:** `priority:P1`, `area:graph-engine`, `area:ml-features`
- **Estimate:** `L` | **Dependencies:** `v2.1.0`
- **Problem:** Layering chains retaining 2–15% fees per hop (`0.85 <= hop_out/hop_in <= 0.98`) never close a loop (`cycles_3plus = 0`) and evade equal-amount passthrough checks.
- **Acceptance Criteria:**
  - [x] Compute `peel_chain_depth_6h` and `hop_decay_consistency` via bounded DFS over time-ordered transfers.
  - [x] Emit `PEEL_CHAIN_DETECTED` in `FinancialGraphEngine` & `GraphIntelligenceV2` when depth `>= 3`.
  - [ ] Benchmark runtime overhead on 50k+ dense graph batches under Enterprise load suite.
- **Linked Test Cases:** `TC-20`

---

## Issue 8: `[P1] F6 Co-Beneficiary Mule Syndicate & Payroll Whitelist / Festival Downgrade`
- **Title:** `feat(graph): detect co-beneficiary concentration (F6) and protect recurring payroll / festival hubs`
- **Labels:** `priority:P1`, `area:graph-engine`, `area:precision`
- **Estimate:** `M` | **Dependencies:** `v2.1.0`
- **Problem:** Disjoint senders with distinct devices still funnel funds to shared external `beneficiary_id` endpoints, while corporate payroll dispersals and holiday e-commerce spikes risk high-degree false positives.
- **Acceptance Criteria:**
  - [x] Track `shared_beneficiary_accounts`, `beneficiary_in_degree`, and `sender_community_concentration` -> `CO_BENEFICIARY_CONCENTRATION`.
  - [x] Support `payroll_allowlist` in `config/detection_thresholds.yaml` + recurring inbound-free dispersal check emitting `LEGITIMATE_PAYROLL_PATTERN`.
  - [x] Downgrade `BURST_ACTIVITY` when high velocity occurs solely across repeated established merchants on a known owner device.
- **Linked Test Cases:** `TC-05`, `TC-08`, `test_p2_f12_f14_f15_and_festival_burst_downgrade`

---

## Issue 9: `[P1] F7 Sub-2000 Micro-Smurfing & 30d/90d Low-and-Slow Drip`
- **Title:** `feat(temporal): add user-median micro-structuring CV detector (F7) and 30d/90d passthrough bands`
- **Labels:** `priority:P1`, `area:ml-features`, `area:temporal-engine`
- **Estimate:** `M` | **Dependencies:** `v2.1.0`
- **Problem:** Hardcoded `2000 <= amount <= 9999` structuring misses `$1,450` uniform batches (`F7`), and 24h/7d windows miss weekly slow drips spreading over 30–90 days.
- **Acceptance Criteria:**
  - [x] Implement `low_cv_cluster_count_24h` (`CV < 0.08`, count `>= 5` below `2000`), `exact_amount_repeat_count`, and `median_normalized_amount_dev` -> `MICRO_STRUCTURING`.
  - [x] Add `passthrough_ratio_30d`, `passthrough_ratio_90d` -> `LOW_AND_SLOW_PASSTHROUGH`.
- **Linked Test Cases:** `TC-06`, `TC-16`, `test_p1_f4_f9_f10_f11_and_low_slow_drip`

---

## Issue 10: `[P1] F8 Cross-Currency FX Layering, F9 Shell Merchant, F10 Vishing & F11 BIN Enumeration`
- **Title:** `feat(temporal): add configurable FX layering (F8), shell merchant (F9), vishing (F10), and BIN burst (F11)`
- **Labels:** `priority:P1`, `area:ml-features`, `area:temporal-engine`
- **Estimate:** `L` | **Dependencies:** `v2.1.0`, `config/detection_thresholds.yaml`
- **Problem:** Multi-currency swaps (`USD->EUR`), shell merchant concentration (`merchant_hhi > 0.70`), escalating vishing transfers, and sub-10s BIN brute-forcing evade single-currency/static rules.
- **Acceptance Criteria:**
  - [x] Externalize `fx_rates_to_usd` in `config/detection_thresholds.yaml` and emit `FX_PASSTHROUGH_LAYERING` (`F8`).
  - [x] Emit `SHELL_MERCHANT_COLLUSION` (`F9`), `VISHING_ASCENDING_TRANSFER` (`F10`), and `BIN_BRUTE_FORCE_BURST` (`F11`).
  - [ ] Integrate live daily FX feed synchronization adapter in production ingestion worker (future enhancement).
- **Linked Test Cases:** `TC-19`, `test_p1_f4_f9_f10_f11_and_low_slow_drip`
