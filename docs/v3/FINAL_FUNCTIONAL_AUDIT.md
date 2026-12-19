# AEGIS v3 - Final Functional Audit (H-03 / H-05 / H-16)

**Date:** 2026-12-18  
**Live browser audit:** `scripts/verify_live_dashboard_v3.py` run with Playwright Chromium against the built Next.js 16 standalone production server (`NEXT_PUBLIC_DEMO_MODE=false`) and a real FastAPI API on a disposable SQLite database (synthetic data only).  
**Raw evidence:** `docs/v3/evidence/2026-12-18-live-dashboard-audit.json`, log `docs/v3/evidence/logs-2026-12-18/live-dashboard-audit.log`, screenshots `2026-12-18-live-audit-*.png`.  
**Result:** **PASS** - 14/14 routes passed; 6/6 interaction checks passed; 0 page errors; 0 console errors; 0 unexpected 5xx.

## Route sweep (all dashboard pages)

| Route | HTTP | H1 heading rendered | Demo-mode text present | Result |
| :--- | ---: | :--- | :--- | :--- |
| `/dashboard` | 200 | Security & Fraud Overview | no | PASS |
| `/transactions` | 200 | Transaction Ledger | no | PASS |
| `/accounts` | 200 | Monitored Accounts | no | PASS |
| `/alerts` | 200 | Security Alerts | no | PASS |
| `/cases` | 200 | Case Management & Investigation | no | PASS |
| `/graph` | 200 | Graph Network Correlation | no | PASS |
| `/models` | 200 | Model Intelligence & Lifecycle | no | PASS |
| `/audit` | 200 | Cryptographic Audit Trail | no | PASS |
| `/data-import` | 200 | Data Ingestion | no | PASS |
| `/batch-scoring` | 200 | Batch CSV Scoring | no | PASS |
| `/live-scoring` | 200 | Live ML Scoring | no | PASS |
| `/health` | 200 | System Health | no | PASS |
| `/live-monitoring` | 200 | Live Monitoring | no | PASS |
| `/simulator` | 200 | Streaming Simulator | no | PASS |

Every route returned non-empty rendered content (>80 chars) with no page error, no console error
and no 5xx response. Screenshots captured for dashboard, accounts, alerts, cases, models,
health, live-monitoring and simulator.

## Functional interactions verified

| Interaction | Evidence | Result |
| :--- | :--- | :--- |
| Real login (no demo redirect/badge) | POST `/auth/login` HTTP 200; redirected to `/dashboard`; no demo mode text | PASS |
| Live monitoring snapshot + SSE + entity timeline | Recent tenant events and seeded `TX-LIVE-AUDIT-1`/`ACC-LIVE-AUDIT-1` visible; `SSE connected` visible; `/live/entities/ACC-LIVE-AUDIT-1/timeline` 200 with 2 events + 1 evidence, `empty=false`; Events/Evidence labels rendered | PASS |
| Account risk history | Account search + Risk action; `/accounts/ACC-LIVE-AUDIT-1/risk-history` 200; 1 risk timeline entry, 1 alert, 2 recent transactions, monitoring `OPERATIONAL`; "Account risk history", "Risk timeline", "Monitoring (OPERATIONAL)" labels rendered | PASS |
| Streaming simulator controls | Created real run via UI (`started`), paused (`PAUSED`), stopped (`STOPPED`) through backend API | PASS |
| Cases controls + seeded case visibility | Target account input present (aria-label/placeholder selector audited); seeded case `Live audit case for ACC-LIVE-AUDIT-1` visible | PASS |
| Audit controls | "Seal Checkpoint" and verify controls present on `/audit` | PASS |

Optional ML service was intentionally not started for this audit; ML-dependent pages were
verified to render explicit states without crashes or fabricated success. Continuous ML badge
in account risk history reported `DISABLED` because `CONTINUOUS_ML_ENABLED=false` in this
configuration, as designed.

## Alert dedup, escalation, case correlation and evidence coverage (H-03/H-16)

| Capability | Verification | Result |
| :--- | :--- | :--- |
| Continuous ML alert creation + deterministic idempotent alert ID | `tests/test_continuous_ml.py::test_continuous_ml_scores_alerts_and_sanitizes_output` (re-apply same envelope -> 1 decision, 1 alert, 1 ML scored event, audit action `CONTINUOUS_ML_ALERT_RAISED`) | PASS |
| Deep investigation escalation (threshold gated) + idempotency key | `tests/test_continuous_ml.py::test_continuous_ml_deep_trigger_and_idempotency` (job `continuous-ml:{event_id}`, re-apply -> 1 job) and live prior pipeline `deep_investigation_job outcome=COMPLETED` | PASS |
| ML outage must not hide persisted score / no misleading NORMAL risk | `tests/test_continuous_ml.py::test_continuous_ml_outage_does_not_dead_letter_transaction`, `test_alert_failure_does_not_hide_persisted_score`, live `2026-12-18-live-ml-outage.json` | PASS |
| Monitoring evidence idempotent, append-only, tenant-scoped | `tests/test_mule_monitoring.py::test_evidence_is_idempotent_append_only_and_tenant_scoped` | PASS |
| Duplicate event + case linkage survives reload; cross-tenant case link rejected | `tests/test_mule_monitoring.py::test_duplicate_event_and_case_linkage_survive_reload` | PASS |
| Risk-state transitions, policy assessment, analyst hold, lease prevents double processing | `tests/test_mule_monitoring.py::test_explicit_transitions_audit_events_and_reversibility`, `test_policy_assessment_and_analyst_hold`, `test_lease_prevents_double_processing_and_expires_after_restart` | PASS |
| Live monitoring tenant isolation/no raw payload/SSE + timeline | `tests/test_live_monitoring.py` (4 tests) and live dashboard audit above | PASS |
| Live PG/API/ML pipeline alert -> deep job -> persisted investigation -> snapshot/SSE/risk history/reconciliation/tenant isolation | prior `docs/v3/evidence/2026-12-18-live-pipeline-verification.json` (PASS) | PASS |

No autonomous account freeze, payment/customer decision or case closure exists; all outputs
are analyst-review indicators.

## Defects found and fixed during/around this phase

1. **XRPL saved-cursor range bug:** after a poll advanced to `ledger_index_max` (which can be
   ahead of the next validated ledger), the next `account_tx` request returned "Ledger range is
   invalid." The adapter now clamps the cursor to the node's validated ledger via `server_info`
   (with a new unit test) instead of failing; verified against live Testnet.
2. **Next.js 16 standalone serving:** `next start` refuses `output: standalone`; the audit
   script now syncs `.next/static`/`public` into `.next/standalone` and starts `node server.js`
   directly. This is also documented in the staging guide.
3. **Dashboard audit selectors/labels:** the audit originally matched case-sensitive labels and
   the wrong JSON key (`transactions` vs `recent_transactions`) and used an outdated case input
   placeholder; corrected to verify real API payloads and case-insensitive UI labels.
4. **Frontend build/server start** works with no demo mode, no console/page errors, and all
   routes return 200 against a real API.

## Residual functional limitations

- Audit was run on SQLite-backed FastAPI with optional ML service/Neo4j/ClickHouse/Kafka/Redis
  disabled; full optional-stack UI behaviour (graph from Neo4j, analytics from ClickHouse,
  live scoring with ML service) relies on prior live pipeline evidence and must be re-run on
  staging with those services enabled.
- Data Import, Batch Scoring, Graph and live-scoring pages were verified to render against the
  real API but their full interactive workflows were not exercised by this specific script
  (CSV upload/investigation/decision flow is covered by earlier demo/Playwright suites and
  prior live pipeline; the focused audit covers all routes, live monitoring, risk history,
  simulator, cases and audit controls).
- Visual/accessibility/mobile and cross-browser audits remain non-exhaustive.
