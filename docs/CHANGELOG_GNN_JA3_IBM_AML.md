# AEGIS Changelog — Public IBM AML Retraining, Live Hybrid GNN, and Trusted-Proxy JA3

## Summary of Changes
1. **Task C — Public IBM AML Retraining & Cross-Dataset Benchmarking (`f8b9894`):**
   - Added [ml/training/train_champion_ibm_aml.py](../ml/training/train_champion_ibm_aml.py) with dataset suitability rationale (`IBM AML` primary vs `IEEE-CIS` / `ULB Credit Card` non-mule sanity only), strict chronological + entity-disjoint splitting (`verify_temporal_entity_split`), `FeatureExtractorV2` 52-feature serving parity, class-weight handling (no SMOTE), validation isotonic calibration, 3-seed baseline comparison (`ibm_aml_retrained`, `current_synthetic_champion`, `simple_rule_baseline`, optional `gnn_only`), cross-dataset evaluation (`IBM AML <-> Synthetic V4`), and 1-step champion promotion/rollback in [ml/registry.py](../ml/registry.py).
   - Added fail-closed local missing-file report (`ml/models/ibm_aml_benchmark_report.json`: `NOT_RUN_MISSING_LOCAL_DATASET`).

2. **Task A — Live Hybrid SAGE->GAT->SAGE GNN Serving (`eea741e`):**
   - Added `HybridGraphSAGEGATNet` (`SAGEConv -> GATConv -> SAGEConv` with residual skip & GAT attention extraction) and `train_hybrid_gnn_artifact` in [ml/graph/gnn_model.py](../ml/graph/gnn_model.py).
   - Added [ml/graph/gnn_service.py](../ml/graph/gnn_service.py) with `ModelRegistry` SHA-256 verification, lazy cache, bounded per-org K-hop + lookback subgraph extraction, and `300 ms` inference budget failing closed to `gnn_unavailable`.
   - Integrated GNN into [ml/fusion/engine_v2.py](../ml/fusion/engine_v2.py) (learned RF+GNN validation stacker or `GNN_FUSION_WEIGHT`, uncertainty elevation on GNN unavailability / strong RF-vs-GNN disagreement), [pipeline_orchestrator.py](../apps/api/app/services/pipeline_orchestrator.py), [investigation_store.py](../apps/api/app/services/investigation_store.py), and Celery batch scoring [tasks.py](../apps/api/app/worker/tasks.py).
   - Generated SHA-256 verified checkpoint `ml/models/gnn_sage_gat.pt` + manifest via [scripts/train_gnn.py](../scripts/train_gnn.py).

3. **Task B — Trusted Reverse-Proxy JA3 TLS Signal (`1aace7a`):**
   - Added Alembic reversible migration `0006_ja3_signal_column` (`transactions.ja3_hash` + `ix_transactions_org_ja3`).
   - Added spoofing-resistant proxy extractor [apps/api/app/core/ja3.py](../apps/api/app/core/ja3.py), PII JA3 masking (`mask_ja3_for_log`), file-configurable bot/browser lists ([config/ja3_fingerprints.json](../config/ja3_fingerprints.json)), O(N log N) org-scoped sliding-window `build_shared_ja3_context` + P0/Temporal rules (`SHARED_JA3_ACCOUNTS`, `JA3_KNOWN_AUTOMATION`, `JA3_ROTATION` capped at `<= 25 pts`), and [docker/nginx/ja3-proxy.conf](../docker/nginx/ja3-proxy.conf).

## Feature Flags (All Default OFF)
- `ENABLE_LIVE_GNN=false`
- `ENABLE_JA3_SIGNAL=false`

## Explicitly Unvalidated / Remaining Boundaries
- Real `HI-Small_Trans.csv` / `HI-Medium_Trans.csv` runs remain `NOT_RUN_MISSING_LOCAL_DATASET` until data files are placed in `data/`.
- `gnn_sage_gat.pt` is validated only on `synthetic_v4_chronological` (`UNVALIDATED` on real banking or UPI production traffic).
- Real Nginx TLS-terminating JA3 proxy deployment and live traffic false-positive rates remain `UNVALIDATED`.

## Rollback Instructions
1. **Instant Runtime Disable (Zero Downtime):** Set `ENABLE_LIVE_GNN=false` and `ENABLE_JA3_SIGNAL=false` in `.env` and restart API/workers.
2. **Model Rollback (Task C):** `python ml/training/train_champion_ibm_aml.py --rollback` restores the previous `champion_model.joblib` and `champion_model_meta.json` from `ml/models/backups/champion_prev/`.
3. **Database Schema Rollback (Task B):** `cd apps/api; python -m alembic downgrade 0005_tenant_unique_accounts_transactions`.
4. **Git Revert:** `git revert <commit-sha>` cleanly reverses any individual upgrade (`1aace7a`, `eea741e`, `f8b9894`).
