# Issue Group: `[v2.3 / P2]` Adversarial Mitigations, Cohort Signals, Drift & Ops Integration

---

## Issue 11: `[P2] F12 Synchronized Batch Drop, F14 Wash Loops, F15 Refund Abuse & Whale OOD Triage`
- **Title:** `feat(ml): implement F12 /24 batch drops, F14 wash ratio, F15 refund asymmetry, and OOD scale-invariant triage`
- **Labels:** `priority:P2`, `area:ml-features`, `area:fusion`
- **Estimate:** `M` | **Dependencies:** `v2.2.0`
- **Problem:** Synchronized bot transfers sharing `/24` subnets (`F12`), fake turnover loops (`F14`), refund bust-outs (`F15`), and `$10M` legitimate treasury OOD alerts lacked structural separation hints.
- **Acceptance Criteria:**
  - [x] Compute `temporal_cooccurrence_score`, `ip_prefix_24_cluster_size`, `turnover_to_netflow_ratio`, `reversal_to_spend_ratio`.
  - [x] Append scale-invariant ratio triage summary inside `intelligence_v2.supporting_summary` when `ood_detected=True`.
- **Linked Test Cases:** `TC-17`, `test_p2_f12_f14_f15_and_festival_burst_downgrade`

---

## Issue 12: `[P2] Adversarial Evasion Defenses: Multi-Window Decay, Threat-Memory Poisoning & V2.1 Drift`
- **Title:** `security(ml): harden against timestamp jitter, device spoofing, feedback poisoning, and V2.1 covariate drift`
- **Labels:** `priority:P2`, `area:adversarial`, `area:security`, `area:ml-ops`
- **Estimate:** `L` | **Dependencies:** `v2.2.0`
- **Problem:** Attackers space bursts past `62m` window cuts, spoof fresh `device_id`s, attempt Threat-Memory corruption via false `FALSE_POSITIVE` analyst feedback, and induce shift on newly introduced P0/P1 signals.
- **Acceptance Criteria:**
  - [x] Compute exponentially decayed inter-tx velocity (`decayed_velocity_score`) alongside `1h`/`24h`/`7d`/`30d`/`90d` bands + `device_turnover_24h` / `/24` IP correlation.
  - [x] Cap `INVESTIGATOR_FEEDBACK` `FALSE_POSITIVE` `feedback_weight` (`<= 0.35`) and add `sample_for_blind_reverification` in `ThreatMemoryStore`.
  - [x] Extend `ml/drift.py` via `DRIFT_FEATURES_V2_1` & `assess_v21_feature_drift`.
- **Linked Test Cases:** `test_adversarial_mitigations_threat_memory_drift_privacy_and_config`

---

## Issue 13: `[P2] API/UI Reason Code Exposure, PII Log Masking, Multi-Seed Champion Retrain & Live Postgres Check`
- **Title:** `chore(ops): surface V2.1/V2.2 reason codes in UI, enforce PII log masking, and run live PG16 + Champion retrain`
- **Labels:** `priority:P2`, `area:api-ui`, `area:privacy`, `area:ml-ops`
- **Estimate:** `M` | **Dependencies:** `v2.2.0`
- **Problem:** Downstream analysts need explainable reason code pills in the UI, raw `ip_address`/`device_id`/`location` must be pseudonymized in logs/audit, and `champion_model.joblib` must be re-evaluated across external bank logs before schema promotion.
- **Acceptance Criteria:**
  - [x] Expose `intelligence_v2.reason_codes` + `explainability.reason_codes` and render badges in `apps/web/src/app/(dashboard)/cases/page.tsx`.
  - [x] Pseudonymize `ip_address`/`device_id`/`location` in `audit_log.py:redact_sensitive_payload` (`docs/PRIVACY_NOTES.md`) and archive `coverage.xml` in `.github/workflows/ci.yml`.
  - [ ] Execute `pytest tests/test_postgresql_integration.py` against live PostgreSQL 16 + retrain & promote V2.1/V2.2 Champion after external IBM AML / bank validation.
- **Linked Test Cases:** `test_adversarial_mitigations_threat_memory_drift_privacy_and_config`, `scripts/evaluate_v21_comparison.py`
