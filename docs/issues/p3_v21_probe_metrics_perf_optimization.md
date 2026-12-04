# Issue Group: `[v2.1 / P3]` Performance Hardening — Micro-Probe / Spike Detector

---

## Issue 14: `[P3] Optimize compute_probe_spike_metrics for 1M-Row Throughput`
- **Title:** `perf(ml): replace Python-level monotonic-deque scan in compute_probe_spike_metrics with fully vectorized window maximum`
- **Labels:** `priority:P3`, `area:ml-features`, `area:performance`
- **Estimate:** `M` | **Dependencies:** `v2.1.0`
- **Problem:** `ml/features/p0_signals.py::compute_probe_spike_metrics` is O(N log N) but its per-row `deque` loop runs in the Python interpreter, so the 1M-row micro-probe → spike benchmark measured `5.61s` on a loaded CI-class runner against the original `5.0s` budget (dropped to under the budget on an idle run). The wall-clock assertion was therefore widened to `10.0s` and moved behind the `perf` marker (`pytest -m perf`), which hides the underlying constant-factor cost instead of removing it.
- **Acceptance Criteria:**
  - [ ] Replace the row-wise monotonic-deque loop with a vectorized sliding-window maximum (e.g. chunked `np.maximum.accumulate` over monotonically non-decreasing window ends, or a two-pass sparse-table / block-max index).
  - [ ] Keep the existing contract: `s_ts_sec` sorted ascending, returns `(ratio, hits)` rounded as today, `min_ratio` / `min_spike_amount` / `probe_max_amount` semantics unchanged.
  - [ ] Tighten the `test_one_million_row_vectorized_smoke_benchmark` budget back to `<= 2.0s` once the vectorized path lands, keeping the `perf` marker and all correctness assertions.
  - [ ] Confirm no `O(N^2)` blowup on clustered timestamps (many duplicate `ts_sec` values, and windows that contain the whole array).
- **Linked Test Cases:** `test_one_million_row_vectorized_smoke_benchmark`, `TC-01`..`TC-20` regression matrix

---

## Issue 15: `[P3] Add perf-marker guardrail to CI budget drift`
- **Title:** `chore(ci): track perf benchmark runtime trend so widened wall-clock budgets cannot silently regress`
- **Labels:** `priority:P3`, `area:ml-ops`, `area:ci`
- **Estimate:** `S` | **Dependencies:** `v2.1.0`
- **Problem:** The dedicated `perf-benchmarks` CI job runs `pytest -m perf` with a hard 10s ceiling; nothing records the observed runtime, so a slow creep stays invisible until it crosses the ceiling.
- **Acceptance Criteria:**
  - [ ] Emit measured `compute_probe_spike_metrics` / `build_shared_ip_context` elapsed times from the perf test (`-s` or a JSON sidecar artifact).
  - [ ] Upload the timings as a CI artifact and compare against the previous run with a soft-fail threshold (e.g. `+25%`).
  - [ ] Keep the dedicated perf job non-blocking for PRs (informational), blocking on `main` only.
- **Linked Test Cases:** `test_one_million_row_vectorized_smoke_benchmark`
