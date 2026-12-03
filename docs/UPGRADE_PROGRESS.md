# AEGIS — Upgrade Progress Log

| Phase | Milestone | Status | Key Artifact / Verification |
|---|---|---|---|
| **Baseline Enterprise Hardening** | PostgreSQL 16, Alembic `0001–0003`, Outbox, Ed25519 signing, Threat Memory DB | `COMPLETED` | `apps/api/alembic/versions/`, `test_postgresql_integration.py`, `test_threat_memory_tenant_isolation.py` |
| **ML Root-Cause Audit** | Forensic diagnosis of Graph inversion, Transformer logit collapse, Fusion dilution | `COMPLETED` | `docs/ML_ROOT_CAUSE_ANALYSIS.md` |
| **Feature Engineering V2** | 52 strictly causal features (`v2.0.0`) with batch/single parity | `COMPLETED` | `ml/features/extractor_v2.py`, `docs/FEATURE_ENGINEERING.md` |
| **Primary Supervised & Champion** | Multi-model trainer, validation selection (`random_forest_d12`), Isotonic calibration, TreeSHAP | `COMPLETED` | `ml/supervised/champion.py`, `ml/models/champion_model.joblib` |
| **Graph & Temporal V2** | GraphIntelligenceV2 + Causal GCN/GraphSAGE/GAT + TransformerV2/GRU/LSTM/1D-TCN | `COMPLETED` | `ml/graph/intelligence_v2.py`, `ml/graph/gnn_model.py`, `ml/temporal/models_v2.py` |
| **Evidence Fusion V2 & Benchmark** | 8 fusion paradigms + missing-layer dropout stress tests across V3.1 & V4 (3 seeds) | `COMPLETED` | `ml/fusion/engine_v2.py`, `ml/models/intelligence_v2_benchmark.json` |
| **Platform Integration & Frontend** | In-place lifecycle reload, cross-worker DB sync, `intelligence_v2` API + `/models` & `/cases` UI | `COMPLETED` | `pipeline_orchestrator.py`, `worker/tasks.py`, `models/page.tsx`, `cases/page.tsx` |
| **Full Verification & Reports** | `233/233` pytest pass, `ruff` 0 errors, `tsc` 0 errors, `next build` 15/15, 15 docs complete | `COMPLETED` | `docs/FINAL_VALIDATION_REPORT.md`, `docs/RELEASE_GATE.md` |
