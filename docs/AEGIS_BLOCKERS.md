# AEGIS Remaining Blockers & Unverified Items (`feature/aegis-v2.1-coverage`)

Last updated: 2026-12-09

| # | Item | Severity | Status | Why it is blocked / what is still unverified |
|---|---|---|---|---|
| B1 | Live PostgreSQL 16 integration tests (`tests/test_postgresql_integration.py`) | Verification gap | **UNVERIFIED** | `AEGIS_TEST_POSTGRES_URL` is not set and no local PostgreSQL daemon is reachable on `127.0.0.1:5432`; tests remain skipped, not failed. |
| B2 | Real-bank / external dataset evaluation | Evidence gap | **NOT RUN** | All comparison numbers are from the offline synthetic generator (`seed=42`). No external bank ledger was supplied. Do not claim production accuracy. |
| B3 | Champion promotion | Release decision | **DEFERRED** | `ml/models/champion_model.joblib` and `champion_model_meta.json` remain the V2.0 52-feature artifact (`schema 2.0.0`). V2.1/V2.2 retraining and promotion are operator decisions, not part of this branch. |
| B4 | Live cross-generator OOD measurement in the comparison script | Evidence gap | **LABELLED** | `fusion_abstention_v2` now reports its in-distribution scope and a separate forced-OOD stress row. The stress row is a gate check, not a real V4→V3.1 shift measurement (see `docs/EXTERNAL_GENERALIZATION_REPORT.md` for that study). |
| B5 | Optional telemetry absent from real uploads | Behavioural limitation | **EXPECTED** | Device/IP/location/beneficiary rules disable themselves and set `has_*_telemetry=0`; they cannot fire on data that was never uploaded. |
| B6 | Frontend typecheck / production build | Verification step | **VERIFIED 2026-12-06** | `npx tsc --noEmit` exit 0; `npm run build` compiled 14/14 routes. |
| B7 | `npm audit` dev-toolchain advisories (`electron`, `electron-builder`, `tar`, `extract-zip`, …) | **Low (dev-only)** | **ACCEPTED** | `npm audit --omit=dev` reports **0 vulnerabilities**; all 14 advisories (11 moderate, 3 high) are reached only through the `electron`/`electron-builder` desktop-packaging devDependencies. Fixing them requires an Electron major upgrade (`npm audit fix --force`), which would change the desktop build. Not part of the server runtime or the Next.js production image. |
| B8 | XRPL `subscribe` mode does not score, raise Alerts, or open Cases | Functional limitation | **DOCUMENTED** | `XrplIngestionService._run_loop` subscribe branch persists validated payments only; scoring + threshold Alerts/Cases run in `poll` mode. README now states this instead of implying parity. |
| B9 | Fix commits withheld (repository HEAD is `main`) | Process note | **OPEN** | The audit fixes were applied to the working tree only, because the standing instruction is "never touch `main`" and the checked-out branch is `main` with the user's own uncommitted XRPL feature work. Commit/stage them on a dedicated branch when the user decides. |
| B10 | `scripts/run_cross_generator_validation.py` exits non-zero after a successful run on Windows | **Environment / teardown** | **DOCUMENTED, not fixed** | The study completes and writes `ml/models/cross_generator_and_fusion_report.json` (observed: `Wrote ... in 351.3s`), then the interpreter aborts with `0xC0000409` (`STATUS_STACK_BUFFER_OVERRUN`) during native teardown. Plain `import torch` exits 0, so the abort is in the scientific stack's finalization, not the study logic. The script has no `--help`/argparse. Re-running on Linux or pinning the native stack is required for a clean CI exit code. |
| B11 | Live PostgreSQL 16 + external-bank evaluation still not exercised in this audit | Verification gap | **UNVERIFIED** | No PostgreSQL daemon and no external corpus were available. The deep E2E used SQLite; all accuracy numbers remain synthetic (`seed=42`). See B1 and B2. |

## Merge policy

Any remaining **High** finding blocks merge (`MERGE-READY: NO`). Medium/Low items must be either fixed or explicitly listed here with an owner decision.
