# AEGIS Telemetry Privacy, Masking & Retention Policy (`v2.1.0`)

## 1. Classification of Enrichment Telemetry Fields

AEGIS ingestion optionally accepts fields used for fraud & ATO detection (`ml/features/p0_signals.py:OPTIONAL_TELEMETRY_COLUMNS`):

| Field | Privacy Class | Analytical Purpose | Logging / Audit Handling |
|---|---|---|---|
| `ip_address` | Direct / Quasi-PII (GDPR/DPDP) | `SHARED_IP_FARM` (`F16`), `/24` batch drop (`F12`), `BIN_BRUTE_FORCE` (`F11`) | Masked via `mask_ip_for_log` (`ip_<sha256_12>`) before log/audit emission. |
| `device_id` | Persistent Device Identifier / Quasi-PII | Device collision & turnover (`F1`, `F4`, `F16`) | Masked via `mask_device_for_log` (`dev_<sha256_12>`) in audit/log payloads. |
| `location` | Fine-grained Geographic PII | Normalized city/lat-lon Haversine velocity (`F2`) | Masked via `mask_location_for_log` (`loc_<sha256_12>`) in audit/log payloads. |
| `account_balance`, `channel`, `merchant_id`, `beneficiary_id` | Financial Metadata | `balance_drain_ratio`, merchant HHI (`F9`), co-beneficiary (`F6`) | Stored inside tenant-scoped `Transaction.metadata_json`; redacted from credentials/secrets trails. |

## 2. Cryptographic Pseudonymization & Key Hygiene

- **Helper Module:** `ml/features/privacy.py` (`hash_pii_token`, `mask_ip_for_log`, `mask_device_for_log`, `mask_location_for_log`, `sanitize_log_telemetry`).
- **Integration Point:** `apps/api/app/services/audit_log.py` (`redact_sensitive_payload`) automatically masks `ip_address`, `device_id`, and `location` inside audit JSON payloads before canonical hashing and Ed25519 signing.
- **Salt Management:** `AEGIS_PII_MASK_SALT` is the only stable salt source.
  - **Production (`ENVIRONMENT=production`):** the API refuses to start (module-import `RuntimeError`) when the salt is missing; inject it via KMS/Docker Secrets so cross-environment log hashes cannot be rainbow-reversed.
  - **Development/test:** when the variable is unset, a random per-process salt is generated (`secrets.token_hex(16)`) and a single warning is logged. Hashes are deterministic only within that process; set the variable to correlate hashes across restarts.
  - No constant fallback salt exists in code.

## 3. Data Retention & Fixture Boundaries

1. **Raw Telemetry Retention Recommendation:**
   - **Hot Ledger (`Transaction.metadata_json`):** Retain granular optional enrichment fields for `90–180 days` to support `30d`/`90d` slow-drip detection (`F5` / `F13`) and active case disputes.
   - **Cold Archive / Deletion:** Purge or pseudonymize `ip_address`, `device_id`, and precise `location` after `180 days` (unless held under an active legal SAR/FRO hold), keeping only aggregated numeric graph/feature summaries and SHA-256 audit chains.
2. **Test Fixtures & Synthetic Seeds:**
   - All test fixtures (`tests/test_p0_fraud_cases.py`, `tests/test_tc_full_matrix.py`, `tests/test_p1_p2_and_adversarial.py`) use strictly synthetic/RFC-safe or documentation identifiers (`BOT_0`, `EMU_DEV_0`, `45.33.32.x`, `100.64.12.5`) — **zero real customer account IDs, real home IPs, or personal locations are permitted in the repository.**
