# AEGIS `v2.0.0` — Final Release Evidence & Artifact Index

**Version:** `2.0.0` (Promoted from `2.0.0-rc.1` upon Gate B closure)  
**Date:** December 4, 2026  

---

## 1. Primary Narrative Reports

| Report | Coverage | Path |
|---|---|---|
| Release Gate & Gate A–D Verdicts | Gate pass/block decisions & evidence mapping | [RELEASE_GATE.md](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/RELEASE_GATE.md) |
| Final Security Audit & Triage | `pip-audit`, `npm audit --omit=dev`, `bandit`, `semgrep`, `gitleaks`, `trivy fs`, DAST probe, PyJWT, SSRF, CSP | [FINAL_SECURITY_AUDIT.md](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/FINAL_SECURITY_AUDIT.md) |
| Final Remediation Backlog | Closure ledger for `REM-01`..`REM-10` | [FINAL_REMEDIATION_BACKLOG.md](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/FINAL_REMEDIATION_BACKLOG.md) |
| External Generalization & Calibration | ULB Credit Card real-world benchmark, GNN post-hoc calibration, `V4->V3.1` 38-feat shift, Fusion V2 stress | [EXTERNAL_GENERALIZATION_REPORT.md](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/EXTERNAL_GENERALIZATION_REPORT.md) |
| Browser E2E Verification Report | 11-check Playwright Chromium walkthrough + 4 production fixes found & resolved | [BROWSER_E2E_REPORT.md](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/BROWSER_E2E_REPORT.md) |
| Reliability & Endurance Report | 7-service Compose health, `0.0` cross-env parity, bounded load test, mid-load SIGKILL recovery | [RELIABILITY_TEST_REPORT.md](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/RELIABILITY_TEST_REPORT.md) |
| Backup & Disaster Recovery Guide | Clean PostgreSQL 16 (`aegis_dr_test`) + artifact DR drill (`13.11s` RTO) | [BACKUP_RECOVERY.md](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/BACKUP_RECOVERY.md) |
| Owner Actions Required | Blocked Kaggle datasets, `object_lock_s3`, `trivy image` disk-budgeted CI step, pilot governance | [OWNER_ACTIONS.md](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/OWNER_ACTIONS.md) |

---

## 2. Machine-Readable Verification Artifacts

| Artifact | Purpose | Path |
|---|---|---|
| Release Metrics Summary & Tables | Auto-generated confusion matrices, PR/ROC-AUC, CIs, `FP/1k` from JSON benchmarks | [release_metrics_summary.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/release_metrics_summary.json) |
| Playwright Browser E2E JSON + Shots | `11/11 PASS`, `0` console/page/5xx errors + visual captures | [playwright_e2e_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/playwright_e2e_report.json) |
| Compose Stack & Parity JSON | 7-service healthchecks, `0.0` parity diff, distributed lease/outbox/SIGKILL recovery | [compose_runtime_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/compose_runtime_report.json) |
| Phase 11 Endurance JSON | Upload/burst p50/p95/p99, `8/8` Celery completion post-SIGKILL, container RAM/CPU | [reliability_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/reliability_report.json) |
| Phase 12 Disaster Recovery JSON | Backup (`0.466s`), restore+verify (`13.11s`), row counts, tenant isolation, audit verification | [dr_recovery_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/dr_recovery_report.json) |
| Authorized Local HTTP DAST JSON | `7/7 PASS` headers/CSP/CORS/JWT `alg=none`/traversal/SQLi/413 checks | [dast_baseline_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/dast_baseline_report.json) |
| GNN Calibration & `V4->V3.1` Study | 3-seed GNN post-hoc ECE reductions & 38-feature shift + OOD abstention rates | [phase6_phase7_study_report.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/ml/models/phase6_phase7_study_report.json) |
| CycloneDX Supply-Chain SBOMs | Python API + Next.js Web `v2.0.0` manifests | [sbom_python.cdx.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/sbom_python.cdx.json), [sbom_web.cdx.json](file:///c:/Users/ADMIN/Documents/EDI%20PROJECT/aegis/docs/evaluation/sbom_web.cdx.json) |
