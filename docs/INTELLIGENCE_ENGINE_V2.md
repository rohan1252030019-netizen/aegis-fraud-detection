# AEGIS — Intelligence Engine V2 Architecture

**Last Updated:** December 1, 2026  
**Version:** `2.0.0` (Feature Schema Digest: `e08837b4247321c3`)

---

## 1. Architectural Shift (V1 Unsupervised Rules -> V2 Calibrated Primary + Supporting Intelligence)

Previously, AEGIS V1 combined an unsupervised Isolation Forest (`0.5530` ROC-AUC), coarse temporal rules (`0.5296`), and an inverted Graph V1 rule set (`0.4182`) with fixed linear weights (`0.25 / 0.25 / 0.30`), collapsing composite discrimination to `0.4494` ROC-AUC.

Intelligence Engine V2 resolves these flaws through a four-tier architecture:

1. **Causal Feature Engineering V2 (`ml/features/extractor_v2.py`):**
   - 52 strictly causal account, transaction, rolling temporal, passthrough, and structural graph features.
   - Training-serving parity guaranteed by a single shared pure computation kernel (`_compute_single_account`) bounded by `as_of` cutoff timestamps.
2. **Primary Supervised Detection Engine & Champion/Challenger (`ml/supervised/champion.py`):**
   - Benchmarks Logistic Regression, Random Forest (`d8`/`d12`), XGBoost (`reg`/`deep`), and HistGradientBoosting on identical chronological splits.
   - Selects Champion strictly on Validation PR-AUC (`random_forest_d12` selected on combined chronological run; ROC-AUC `0.9081` / PR-AUC `0.7387` on V3.1; ROC-AUC `0.9964` / PR-AUC `0.9793` on persisted V4 chronological cohort).
   - Fits Platt & Isotonic calibrators exclusively on Validation outputs and embeds verified TreeSHAP feature attributions.
3. **Supporting Investigation Engines (`GraphIntelligenceV2`, `TemporalModelsV2`, `ThreatMemoryStore`):**
   - **Graph Intelligence V2 (`ml/graph/intelligence_v2.py`):** Distinguishes 2-node reciprocal edges (`A <-> B`) from 3+-node laundering cycles, applies reciprocity/hub discounting, and emits `topology_informative: bool`.
   - **Causal GNN Suite (`ml/graph/gnn_model.py`):** Benchmarks GCN, GraphSAGE, and GAT (`0.9337–0.9978` ROC-AUC) on isolated window subgraphs as investigative/meta intelligence.
   - **Temporal Sequence V2 (`ml/temporal/models_v2.py`):** Fixes Transformer logits (`0.3894 -> 0.7829` V3.1 / `0.9216` V4) and demonstrates lightweight `1D-TCN` (`0.9689` ROC / `0.9174` PR on V4) as the strongest neural sequence comparator.
4. **Missing-Evidence-Aware Fusion V2 (`ml/fusion/engine_v2.py`):**
   - Classifies each layer semantically into `MISSING`, `UNAVAILABLE`, `NEUTRAL`, `NEGATIVE`, `POSITIVE`, or `LOW_CONFIDENCE`.
   - Bounds primary-layer dilution across missing-layer and noisy-feed tests (surviving 100% graph dropout cleanly, whereas Legacy V1 fails under contradictory secondary feeds), while exposing exact ROC/PR/accuracy trade-offs in `docs/CROSS_GENERATOR_GENERALIZATION.md` and flagging contradictory signals, uncertainty, and human-review escalation triggers.

---

## 2. Live Propagation & Integrity Guarantees

- **SHA-256 Provenance Enforcement:** Both `champion_model.joblib` and `temporal_transformer.pt` verify checksums against JSON manifests at load time (`ml/model_store.py`).
- **Cross-Worker Lifecycle Sync:** `AegisPipelineOrchestrator.sync_with_lifecycle_db()` checks PostgreSQL `model_lifecycle_records` before distributed worker executions (`apps/api/app/worker/tasks.py`) so model approvals, activations, and rollbacks propagate across API and Celery workers.
- **Honest Promotion Gate:** Unpromoted checkpoints (`temporal_transformer`) remain strictly in `excluded_layers`.
