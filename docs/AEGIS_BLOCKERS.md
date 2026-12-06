# AEGIS Remaining Blockers & Unverified Items (`feature/aegis-v2.1-coverage`)

Last updated: 2026-12-06

| # | Item | Severity | Status | Why it is blocked / what is still unverified |
|---|---|---|---|---|
| B1 | Live PostgreSQL 16 integration tests (`tests/test_postgresql_integration.py`) | Verification gap | **UNVERIFIED** | `AEGIS_TEST_POSTGRES_URL` is not set and no local PostgreSQL daemon is reachable on `127.0.0.1:5432`; tests remain skipped, not failed. |
| B2 | Real-bank / external dataset evaluation | Evidence gap | **NOT RUN** | All comparison numbers are from the offline synthetic generator (`seed=42`). No external bank ledger was supplied. Do not claim production accuracy. |
| B3 | Champion promotion | Release decision | **DEFERRED** | `ml/models/champion_model.joblib` and `champion_model_meta.json` remain the V2.0 52-feature artifact (`schema 2.0.0`). V2.1/V2.2 retraining and promotion are operator decisions, not part of this branch. |
| B4 | Live cross-generator OOD measurement in the comparison script | Evidence gap | **LABELLED** | `fusion_abstention_v2` now reports its in-distribution scope and a separate forced-OOD stress row. The stress row is a gate check, not a real V4→V3.1 shift measurement (see `docs/EXTERNAL_GENERALIZATION_REPORT.md` for that study). |
| B5 | Optional telemetry absent from real uploads | Behavioural limitation | **EXPECTED** | Device/IP/location/beneficiary rules disable themselves and set `has_*_telemetry=0`; they cannot fire on data that was never uploaded. |
| B6 | Frontend typecheck / production build | Verification step | **VERIFIED 2026-12-06** | `npx tsc --noEmit` exit 0; `npm run build` compiled 14/14 routes. |

## Merge policy

Any remaining **High** finding blocks merge (`MERGE-READY: NO`). Medium/Low items must be either fixed or explicitly listed here with an owner decision.
