# AEGIS — Scientific Research Methodology

**Last Updated:** December 1, 2026  
**Benchmark Script:** `scripts/run_intelligence_v2_benchmark.py`

---

## 1. Anti-Leakage Experimental Protocol

All models in `intelligence_v2_benchmark.json` obey identical, leakage-free experimental rules:

1. **Disjoint Chronological Windows:**
   - Train window: `[-21d, -14d]`
   - Validation window: `[-14d, -7d]`
   - Test window: `[-7d, 0d]`
   - Programmatically verified before every run using `verify_temporal_entity_split()` (`transaction_overlap_count == 0`, `entity_overlap_train_test == 0`, `entity_overlap_val_test == 0`).
2. **Held-Out Unseen Typology Probe:**
   - `structuring_no_topology` (zero-topology sub-threshold structuring) is completely excluded from Train and Validation cohorts and injected only into Test.
3. **Validation-Only Model Selection & Calibration:**
   - Hyperparameter/champion selection (`PR-AUC` primary), Platt/Isotonic calibration (`fit_calibrator`), operating thresholds (`select_threshold_for_fpr(target_fpr=0.05)`), OOF stacking weights, and Graph residual scaling `alpha` are fitted exclusively on Train/Validation splits. Test data is scored in a single frozen pass.
4. **Causal Graph Separation:**
   - `build_causal_graph_tensors()` constructs separate adjacency matrices per window so test edges and future transactions never enter training node neighborhoods or normalization statistics (`RobustScaler` fit strictly on `X_tr`).
5. **Multi-Seed Variance & Confidence Intervals:**
   - Every benchmark executes across deterministic seeds `[20260101, 20260102, 20260103]` and computes sample standard deviation (`ddof=1`) and 95% confidence intervals directly from individual run outputs without hardcoded rounding.
6. **Hardware Discipline:**
   - Sequence and GNN training executes on local `NVIDIA GeForce RTX 4050 Laptop GPU` (6 GB VRAM) with early stopping and gradient clipping.
