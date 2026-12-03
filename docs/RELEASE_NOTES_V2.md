# AEGIS `v2.0.0-rc.1` Release Notes

**Release Date:** December 3, 2026  
**Version Tag:** `2.0.0-rc.1` (Freeze Only — Local Release Candidate, Not Published Publicly)

---

## 1. Highlights & Stabilization Fixes

1. **Aligned Host & Container ML Runtime (`Python 3.13`, Zero Version Warnings):**
   - Upgraded `docker/api/Dockerfile` from `python:3.11-slim` (`scikit-learn 1.7.2`) to `python:3.13-slim` with exact pinned runtime libraries (`numpy==2.5.1`, `pandas==3.0.3`, `scikit-learn==1.9.0`, `xgboost==3.4.1`, `shap==0.52.0`, `joblib==1.5.3`, `torch==2.11.0+cpu`), matching host `Python 3.13.14` (`torch==2.11.0+cu128`).
   - Enhanced `ml/model_store.py` (`build_manifest` & `verify_artifact`) to stamp `"dependencies"` into every model manifest and fail safe (`INCOMPATIBLE_RUNTIME`, `degraded=True`) when artifact and serving runtime library versions diverge.
   - Rebuilt `champion_model.joblib`, `isolation_forest.joblib`, and `temporal_transformer.pt` with dependency provenance and verified **`0.0` cross-environment prediction diff** and zero `InconsistentVersionWarning` messages between host and Docker API containers.
2. **Docker Compose Hardening & Multi-Worker Failure Verification:**
   - Added `.dockerignore` and cleaned baked `/app/audit_anchors` & `/app/uploads` during Dockerfile build, eliminating the parallel volume copy-up `mkdir ... file exists` race between `api` and `worker`.
   - Replaced inherited HTTP port `8000` healthchecks on non-HTTP containers with service-specific checks: `migrate` (`disable: true`), `worker` (`celery inspect ping`), `beat` (`/proc/*/cmdline` Beat check + Redis `ping()`), and `web` (`node fetch http://127.0.0.1:3000/login`).
   - Verified live container execution (`docs/evaluation/compose_runtime_report.json`): all 7 services healthy (`migrate` exit `0`), outbox completion, duplicate delivery idempotency, stale lease fencing, cancellation safety, `SIGKILL` worker crash recovery (`attempt_count=2`), Redis restart outbox recovery, and persistent volume survival across graceful restarts.
3. **Security & Supply-Chain Hardening:**
   - Resolved **33 Python CVEs across 5 packages** in `apps/api/requirements.txt` (`python-multipart==0.0.32`, `starlette==1.3.1`, `cryptography==50.0.1`, `pydantic-settings==2.14.2`, `python-dotenv==1.2.2`).
   - Remediated both Bandit `B310` (`urllib.request.urlopen`) findings in `ml/llm/client.py` by enforcing `http://`/`https://` URL scheme validation and using `httpx.Client` (`0 High`, `0 Medium` remaining across `18,273 LOC`).
   - Generated CycloneDX SBOMs (`docs/evaluation/sbom_python.cdx.json` and `docs/evaluation/sbom_web.cdx.json`).
4. **Scientific Reporting & Metric Precision:**
   - Added deterministic benchmark/table generator `scripts/generate_release_metrics.py` reading directly from JSON outputs into `docs/evaluation/RELEASE_METRICS_TABLES.md` and `docs/evaluation/release_metrics_summary.json`, reporting majority-class baselines, full confusion matrices, `FP / 1k legit`, CIs, exact `recall_at_p80` methodology, and explicit boundaries (`ULB` tabular scope vs synthetic multi-account evaluation).

---

## 2. Model Distinctions (Do Not Conflate)

- **Live Serving Supervised Champion (`ml/models/champion_model.joblib`):** `random_forest_d12` trained on synthetic chronological `V4` 52-feature account vectors (`PR-AUC = 0.9793` persisted holdout, `0.8685` 3-seed V4 mean, `0.7387` 3-seed V3.1 mean). **Synthetic artifact only.**
- **External Real-World Tabular Benchmark (`sup_xgboost_reg` on ULB Credit Card OpenML 1597):** `ROC-AUC = 0.9788`, `PR-AUC = 0.7699`, `ECE = 0.0002`, `FP/1k = 10.97` (`N_test=56,962`, `0.1317%` prevalence, majority baseline `99.8683%`). Single-transaction tabular benchmark only; `EvidenceFusionV2` ties single XGBoost (`PR=0.7698`).
- **Supporting Unsupervised Behavioral Signal (`ml/models/isolation_forest.joblib`):** Uncalibrated 8-feature Isolation Forest baseline.
- **Temporal Transformer V1 (`ml/models/temporal_transformer.pt`):** **`NOT_PROMOTED`** (`test PR=0.4295 < 0.50`, `ROC=0.7131`); gated off production scoring.

---

## 3. Upgrade & Rollback Guidance

- Follow `docs/DEPLOYMENT_RUNBOOK.md` for production secrets (`ENVIRONMENT=production`, `SECRET_KEY`, `DB_PASSWORD`), Compose startup, `scripts/backup_restore.py` snapshot/restore, schema rollback (`scripts/migrate_database.py --downgrade -1`), and model registry rollback (`/api/v1/models/{key}/rollback`).
- Complete prerequisites in `docs/OWNER_ACTIONS.md` (Kaggle licensed bank/AML datasets, AWS S3 Object Lock `object_lock_s3` bucket, CI `trivy`/`gitleaks`/`semgrep`, and scheduled `next@16` / `zod@4` upgrade) before unrestricted production banking rollout.
