# AEGIS — Feature Engineering V2 Specification

**Schema Version:** `2.0.0`  
**Schema Digest:** `e08837b4247321c3`  
**Implementation:** `ml/features/extractor_v2.py` (`FeatureExtractorV2`)

---

## 1. Anti-Leakage & Causality Rules

1. **Temporal Cutoff (`as_of`):** Every call filters `timestamp <= as_of` prior to computing transaction statistics, rolling windows, or graph topology metrics (`_prepare_causal_frame`). Future rows cannot influence current predictions.
2. **Forbidden Columns Stripped:** Direct entity/transaction/device identifiers (`transaction_id`, `sender_account_id`, `receiver_account_id`, `device_id`), PaySim post-transaction balances (`oldbalanceOrg`, `newbalanceOrig`, `oldbalanceDest`, `newbalanceDest`), and labels are explicitly barred (`FORBIDDEN_FEATURE_COLUMNS`).
3. **Training-Serving Parity:** Batch training (`FeatureExtractorV2.extract_batch`) and single-account API scoring (`FeatureExtractorV2.extract_account`) execute the identical `_compute_single_account` kernel. Verified to `< 1e-5` tolerance in `tests/test_intelligence_v2.py`.

---

## 2. Complete Feature Catalog (52 Causal Features)

### Group 1 — Transaction & Amount Distribution (14 Features)
- `tx_count`, `send_count`, `recv_count`
- `avg_amount`, `median_amount`, `amount_std`, `amount_cv`, `iqr_amount`, `max_amount`, `max_amount_ratio`, `log_amount_mean`
- `round_amount_ratio` (proportion divisible by 500)
- `near_threshold_ratio` (proportion within `[0.88, 0.999)` of internal tier thresholds `[5k, 10k, 20k, 25k, 40k, 50k, 60k, 100k]`)
- `repeated_amount_ratio` (proportion falling in repeated `$10`-rounded buckets)

### Group 2 — Account-Level & Passthrough Structure (14 Features)
- `total_sent`, `total_recv`, `net_flow`, `send_recv_ratio`
- `passthrough_closeness`: `1 - |sent - recv| / (sent + recv + 1)`
- `rapid_passthrough_1h_count`, `rapid_passthrough_24h_count`: incoming funds matched by outbound transfers within `0.65x–1.15x` magnitude inside 1h/24h
- `unique_senders`, `unique_receivers`, `unique_counterparties`
- `counterparty_hhi`: Herfindahl-Hirschman concentration index across counterparties
- `reciprocity_ratio`: fraction of counterparties that are mutual (`sender ∩ receiver`), isolating bill-splitters and refund loops from one-way funnels
- `active_duration_hrs`, `shared_device_accounts`

### Group 3 — Temporal Rolling Windows & Burstiness (12 Features)
- `tx_velocity_per_day`, `tx_velocity_per_hour`
- `inter_tx_min_sec`, `inter_tx_median_sec`, `inter_tx_cv` (inter-arrival burstiness)
- `rolling_max_1h_count`, `rolling_max_24h_count`, `rolling_max_1h_sum`, `rolling_max_24h_sum` ($O(N)$ sliding-window peaks)
- `burst_concentration_1h` (`rolling_max_1h_count / tx_count`)
- `weekend_tx_ratio`, `night_tx_ratio`

### Group 4 — Causal Graph Structural Features (12 Features)
- `graph_in_degree`, `graph_out_degree`, `degree_asymmetry`
- `weighted_in_degree`, `weighted_out_degree`
- `in_repeat_ratio`, `out_repeat_ratio`
- `pagerank`, `local_clustering`
- `cycle_3plus_count` (strictly directed cycles of length `>= 3`; excludes 2-node reciprocal pairs)
- `cycle_2_reciprocal_count`
- `avg_neighbor_degree`
