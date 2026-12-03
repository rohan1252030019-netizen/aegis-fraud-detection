# AEGIS (`v2.0.0`) — PPT & Pitch Generation Fact Sheet (INCURSION 2027)

**STRICT RULE FOR PRESENTATION AUTHORS:** Use ONLY verified numbers, technology names, screenshots, and boundaries listed in this package. Do NOT claim production banking certification, Kaggle dataset evaluation (`IBM AML`/`PaySim`/`Elliptic`/`IEEE-CIS` are blocked), or zero unpatched OS packages.

---

## 1. Quick-Reference Metrics Card

- **Project Name & Release:** **AEGIS `v2.0.0`** — Biomimetic Multi-Layer Financial Fraud & Anti-Mule Intelligence Platform
- **Category / Track:** INCURSION 2027 — **FIREWALL ZERO** (Cybersecurity & FinTech)
- **Pipeline Architecture:** **12-stage** deterministic + ML investigation orchestrator (`FastAPI` + `PostgreSQL 16` + `Redis 7` + `Celery` + `Next.js 16.5`)
- **Automated Regression Suite:** **`242 / 242` pytest tests passing (`0` failed, `0` skipped)** against live PostgreSQL 16 & SQLite
- **Browser E2E Suite (Playwright Chromium):** **`11 / 11` checks PASS**, **`0` console errors**, **`0` uncaught page errors**, **`0` unexpected `5xx`** (`1440x900` desktop & `390x844` mobile `0px` overflow)
- **Production Dependency CVEs:**
  - Python (`pip-audit -r apps/api/requirements.txt`, `PyJWT==2.15.1`): **`0` CVEs**
  - JS Prod (`npm audit --omit=dev`, `next@16.5.0`, `react@19.3.1`): **`0` vulnerabilities** *(9 dev-only advisories strictly in Electron desktop packaging)*
- **SAST & Secret History:**
  - `gitleaks`: **`0` leaks across `42` git commits**
  - `bandit -r apps/api/app ml -ll`: **`0` High / `0` Medium** (`18,588 LOC`)
  - `semgrep`: **`455` rules across `212` files** (`2` non-exploit false-positive/informational findings verified)
  - `trivy fs .`: **`0` vulnerabilities, `0` secrets** in Python/JS lockfiles
  - HTTP DAST Probe: **`7 / 7` checks PASS**
- **Real-World External Evaluation (ULB Credit Card OpenML `1597`, `N_test=56,962`, `0.1317%` fraud):**
  - Selected Champion `sup_xgboost_reg`: **`ROC-AUC = 0.9788`**, **`PR-AUC = 0.7699`**, **`Recall@P>=0.80 = 0.7733`**, **`ECE = 0.0002`**, **`FP/1k legit = 10.97`** *(single-transaction unit only; graph inapplicable)*
- **Multi-Account Synthetic V4 Champion (`random_forest_d12` w/ OOD `feature_envelope`):**
  - Holdout Test: **`ROC-AUC = 0.9964`**, **`PR-AUC = 0.9793`**, **`ECE = 0.027`**, **`F1 = 0.8955`**, **`TP=30, FP=7, TN=113, FN=0`** *(synthetic cohort)*
  - TreeSHAP additivity error: **`0.0`**
  - Host (`Python 3.13.14`) vs Container (`Python 3.13.18`) prediction difference: **`0.0`**
- **GNN Validation Calibration (`V4` 3-seed mean ECE reduction):**
  - `GCN`: `0.1570 -> 0.0405` | `GraphSAGE`: `0.1312 -> 0.0358` | `GAT`: `0.2510 -> 0.0328`
- **Cross-Generator Transfer (`V4 -> V3.1`):**
  - Removing `14` magnitude-shortcut features (`38` robust features): **`ROC-AUC 0.8003 -> 0.8537`**; OOD envelope + Fusion V2 escalates `24.80%` of shifted accounts to `ABSTAIN_HUMAN_REVIEW`
- **Distributed Reliability & Disaster Recovery:**
  - `7/7` Docker Compose services verified; `8/8` concurrent Celery investigations completed across mid-load `worker SIGKILL`; post-load audit chain **`VERIFIED`**
  - Clean PostgreSQL 16 + artifacts DR restore into `aegis_dr_test`: **`0.466s` backup**, **`13.11s` RTO**, `23` SHA-256 verified files

---

## 2. Suggested Slide-to-Screenshot Map (`screenshots/`)

| Slide Topic | Recommended Authentic Screenshot | Key Callout |
|---|---|---|
| Live SOC Overview | `screenshots/01_dashboard_populated.png` | `64` accounts, `30` alerts, `1` open case, live PG16 health, honest un-wired chart notice |
| Multi-Layer CSV Ingestion | `screenshots/02_data_import_complete.png` | `15` / `500`-row ingestion verification, quality score `100%`, auto-case escalation |
| Security Alerts & Triage | `screenshots/09_alerts_live.png` | Live `CRITICAL` & `HIGH` alerts persisted per tenant |
| Case Investigation & Dossier | `screenshots/04_cases_investigation.png` | Resolved `TRUE_POSITIVE` case (`CASE-...`) with investigator actions |
| Laundering Ring Graph | `screenshots/05_graph_explorer.png` | Interactive SVG multi-hop transaction network (`ACC_E2E_HUB`) |
| MLOps Registry & Provenance | `screenshots/06_models_registry.png` | SHA-256 `VERIFIED` Champion (`DEPLOYED`), experimental Transformer (`NOT_PROMOTED`) |
| Tamper-Evident Audit Chain | `screenshots/07_audit_trail.png` | Per-tenant SHA-256 chain + Ed25519 signatures + anchored checkpoints (`VERIFIED`) |
| System Health & Mobile Responsive | `screenshots/10_health_live.png` / `08_mobile_dashboard.png` | Live DB round-trip + `0px` mobile overflow |
