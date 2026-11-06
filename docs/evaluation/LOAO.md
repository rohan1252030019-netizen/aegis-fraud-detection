# Leave-One-Archetype-Out Evaluation (Phase 2.2)

**Generator:** `v3_1`  
**Seed:** `20260201`  
**Cohort:** 900 accounts / 228 mules per window  
**Protocol:** For each archetype, train and validation exclude it; only test contains it.
Models are fitted on train only, calibrated and threshold-selected on validation only.
Test is scored once per fold. The test numbers are descriptive, not a selection signal.

## Per-archetype test results (held-out archetype)

| Method | fanin_sweep AP / recall | rapid_passthrough AP / recall | cycle_ring AP / recall | fanout_dispersal AP / recall | velocity_no_topology AP / recall | structuring_no_topology AP / recall | Mean AP |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| AEGIS Behavioral (deployed B4) | 0.058 / 0.000 | 0.055 / 0.000 | 0.039 / 0.000 | 0.097 / 0.000 | 0.047 / 0.000 | 0.162 / 0.000 | 0.076 |
| AEGIS Behavioral (train-window refit) | 0.050 / 0.000 | 0.044 / 0.000 | 0.031 / 0.000 | 0.080 / 0.000 | 0.063 / 0.000 | 0.324 / 0.000 | 0.099 |
| AEGIS Fusion (deployed, calibrated) | 0.072 / 0.000 | 0.058 / 0.000 | 0.064 / 0.000 | 0.055 / 0.000 | 0.041 / 0.000 | 0.069 / 0.000 | 0.060 |
| AEGIS Temporal | 0.097 / 0.000 | 0.073 / 0.000 | 0.050 / 0.000 | 0.056 / 0.000 | 0.098 / 0.000 | 0.105 / 0.000 | 0.080 |
| AEGIS Threat Memory | 0.100 / 0.000 | 0.078 / 0.000 | 0.161 / 0.000 | 0.081 / 0.000 | 0.044 / 0.000 | 0.108 / 0.000 | 0.095 |
| Fusion with graph c1 (weight learned on train) | 0.127 / 0.000 | 0.074 / 0.000 | 0.048 / 0.000 | 0.084 / 0.000 | 0.065 / 0.000 | 0.102 / 0.000 | 0.084 |
| Fusion with graph c2 (weight learned on train) | 0.127 / 0.000 | 0.074 / 0.000 | 0.048 / 0.000 | 0.084 / 0.000 | 0.065 / 0.000 | 0.102 / 0.000 | 0.084 |
| Fusion with graph c3 (weight learned on train) | 0.127 / 0.000 | 0.074 / 0.000 | 0.048 / 0.000 | 0.084 / 0.000 | 0.065 / 0.000 | 0.102 / 0.000 | 0.084 |
| Fusion with graph v1 (weight learned on train) | 0.127 / 0.000 | 0.074 / 0.000 | 0.048 / 0.000 | 0.084 / 0.000 | 0.065 / 0.000 | 0.102 / 0.000 | 0.084 |
| Fusion with graph v2 (weight learned on train) | 0.127 / 0.000 | 0.074 / 0.000 | 0.048 / 0.000 | 0.084 / 0.000 | 0.065 / 0.000 | 0.102 / 0.000 | 0.084 |
| Graph c1 alone | 0.059 / 0.000 | 0.065 / 0.000 | 0.103 / 0.000 | 0.052 / 0.000 | 0.047 / 0.000 | 0.049 / 0.000 | 0.063 |
| Graph c2 alone | 0.045 / 0.000 | 0.044 / 0.000 | 0.131 / 0.000 | 0.048 / 0.000 | 0.067 / 0.000 | 0.047 / 0.000 | 0.063 |
| Graph c3 alone | 0.056 / 0.000 | 0.063 / 0.000 | 0.098 / 0.000 | 0.049 / 0.000 | 0.046 / 0.000 | 0.049 / 0.000 | 0.060 |
| Graph v1 alone | 0.058 / 0.000 | 0.065 / 0.000 | 0.102 / 0.000 | 0.051 / 0.000 | 0.049 / 0.000 | 0.049 / 0.000 | 0.062 |
| Graph v2 alone | 0.045 / 0.000 | 0.049 / 0.000 | 0.156 / 0.026 | 0.045 / 0.000 | 0.099 / 0.000 | 0.069 / 0.026 | 0.077 |
| Plain Isolation Forest | 0.040 / 0.000 | 0.039 / 0.000 | 0.103 / 0.000 | 0.060 / 0.000 | 0.205 / 0.000 | 0.263 / 0.026 | 0.118 |
| Signal: balance_flow_shape | 0.127 / 0.000 | 0.156 / 0.026 | 0.116 / 0.000 | 0.089 / 0.000 | 0.037 / 0.000 | 0.118 / 0.026 | 0.107 |
| Signal: counterparty_novelty | 0.116 / 0.000 | 0.118 / 0.000 | 0.073 / 0.000 | 0.115 / 0.000 | 0.031 / 0.000 | 0.039 / 0.000 | 0.082 |
| Signal: peer_deviation | 0.056 / 0.000 | 0.037 / 0.000 | 0.052 / 0.000 | 0.074 / 0.000 | 0.301 / 0.000 | 0.351 / 0.000 | 0.145 |
| Signal: self_history_deviation | 0.044 / 0.000 | 0.052 / 0.000 | 0.052 / 0.000 | 0.044 / 0.000 | 0.045 / 0.000 | 0.042 / 0.000 | 0.046 |
| XGBoost | 0.516 / 0.000 | 0.662 / 0.000 | 0.262 / 0.000 | 0.210 / 0.000 | 0.031 / 0.000 | 0.239 / 0.000 | 0.320 |

## Learned graph fusion weight (train only)

| Archetype | v1 | c1 | c2 | c3 | v2 |
| :--- | ---: | ---: | ---: | ---: | ---: |
| fanin_sweep | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| rapid_passthrough | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| cycle_ring | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| fanout_dispersal | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| velocity_no_topology | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| structuring_no_topology | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |

A weight of `0.00` means the train-only search did not improve the
train ranking by adding the graph term. This is why the `Fusion with
graph ...` rows can be identical: they reduce to the same fusion
without a graph contribution.

## Full test metrics by fold

| Archetype | Method | AP (95% CI) | Precision | Recall | Alerts | Held-out AP | Held-out recall (95% CI) |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| fanin_sweep | AEGIS Behavioral (deployed B4) | 0.279 [0.242334, 0.321779] | 0.000 | 0.000 | 0 | 0.057608 | 0.000 [0.000, 0.092] |
| fanin_sweep | AEGIS Behavioral (train-window refit) | 0.277 [0.238088, 0.325786] | 0.000 | 0.000 | 0 | 0.049573 | 0.000 [0.000, 0.092] |
| fanin_sweep | AEGIS Fusion (deployed, calibrated) | 0.251 [0.220183, 0.295459] | 0.000 | 0.000 | 0 | 0.071725 | 0.000 [0.000, 0.092] |
| fanin_sweep | AEGIS Temporal | 0.289 [0.252334, 0.340844] | 0.000 | 0.000 | 0 | 0.096761 | 0.000 [0.000, 0.092] |
| fanin_sweep | AEGIS Threat Memory | 0.339 [0.289541, 0.399272] | 1.000 | 0.004 | 1 | 0.100323 | 0.000 [0.000, 0.092] |
| fanin_sweep | Fusion with graph c1 (weight learned on train) | 0.317 [0.273578, 0.375087] | 0.000 | 0.000 | 0 | 0.127493 | 0.000 [0.000, 0.092] |
| fanin_sweep | Fusion with graph c2 (weight learned on train) | 0.317 [0.273578, 0.375087] | 0.000 | 0.000 | 0 | 0.127493 | 0.000 [0.000, 0.092] |
| fanin_sweep | Fusion with graph c3 (weight learned on train) | 0.317 [0.273578, 0.375087] | 0.000 | 0.000 | 0 | 0.127493 | 0.000 [0.000, 0.092] |
| fanin_sweep | Fusion with graph v1 (weight learned on train) | 0.317 [0.273578, 0.375087] | 0.000 | 0.000 | 0 | 0.127493 | 0.000 [0.000, 0.092] |
| fanin_sweep | Fusion with graph v2 (weight learned on train) | 0.317 [0.273578, 0.375087] | 0.000 | 0.000 | 0 | 0.127493 | 0.000 [0.000, 0.092] |
| fanin_sweep | Graph c1 alone | 0.221 [0.195244, 0.249999] | 0.000 | 0.000 | 0 | 0.059186 | 0.000 [0.000, 0.092] |
| fanin_sweep | Graph c2 alone | 0.229 [0.201965, 0.26133] | 0.000 | 0.000 | 0 | 0.044655 | 0.000 [0.000, 0.092] |
| fanin_sweep | Graph c3 alone | 0.223 [0.196517, 0.25503] | 0.000 | 0.000 | 0 | 0.056475 | 0.000 [0.000, 0.092] |
| fanin_sweep | Graph v1 alone | 0.222 [0.195411, 0.252121] | 0.000 | 0.000 | 0 | 0.058224 | 0.000 [0.000, 0.092] |
| fanin_sweep | Graph v2 alone | 0.253 [0.222599, 0.287813] | 1.000 | 0.018 | 4 | 0.045109 | 0.000 [0.000, 0.092] |
| fanin_sweep | Plain Isolation Forest | 0.310 [0.272242, 0.363881] | 0.000 | 0.000 | 1 | 0.039618 | 0.000 [0.000, 0.092] |
| fanin_sweep | Signal: balance_flow_shape | 0.375 [0.33005, 0.444746] | 0.000 | 0.000 | 0 | 0.127358 | 0.000 [0.000, 0.092] |
| fanin_sweep | Signal: counterparty_novelty | 0.299 [0.256609, 0.343857] | 1.000 | 0.004 | 1 | 0.116175 | 0.000 [0.000, 0.092] |
| fanin_sweep | Signal: peer_deviation | 0.367 [0.314084, 0.432536] | 0.500 | 0.009 | 4 | 0.056338 | 0.000 [0.000, 0.092] |
| fanin_sweep | Signal: self_history_deviation | 0.217 [0.185577, 0.25188] | 0.000 | 0.000 | 0 | 0.044258 | 0.000 [0.000, 0.092] |
| fanin_sweep | XGBoost | 0.790 [0.742388, 0.832275] | 1.000 | 0.040 | 9 | 0.51578 | 0.000 [0.000, 0.092] |
| rapid_passthrough | AEGIS Behavioral (deployed B4) | 0.304 [0.26562, 0.353088] | 0.000 | 0.000 | 0 | 0.055144 | 0.000 [0.000, 0.092] |
| rapid_passthrough | AEGIS Behavioral (train-window refit) | 0.294 [0.252598, 0.347565] | 0.000 | 0.000 | 0 | 0.043987 | 0.000 [0.000, 0.092] |
| rapid_passthrough | AEGIS Fusion (deployed, calibrated) | 0.249 [0.21921, 0.288395] | 0.000 | 0.000 | 0 | 0.058412 | 0.000 [0.000, 0.092] |
| rapid_passthrough | AEGIS Temporal | 0.283 [0.24849, 0.328566] | 0.000 | 0.000 | 0 | 0.072682 | 0.000 [0.000, 0.092] |
| rapid_passthrough | AEGIS Threat Memory | 0.342 [0.294564, 0.406545] | 0.000 | 0.000 | 1 | 0.077743 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Fusion with graph c1 (weight learned on train) | 0.314 [0.2788, 0.371994] | 0.000 | 0.000 | 0 | 0.074323 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Fusion with graph c2 (weight learned on train) | 0.314 [0.2788, 0.371994] | 0.000 | 0.000 | 0 | 0.074323 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Fusion with graph c3 (weight learned on train) | 0.314 [0.2788, 0.371994] | 0.000 | 0.000 | 0 | 0.074323 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Fusion with graph v1 (weight learned on train) | 0.314 [0.2788, 0.371994] | 0.000 | 0.000 | 0 | 0.074323 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Fusion with graph v2 (weight learned on train) | 0.314 [0.2788, 0.371994] | 0.000 | 0.000 | 0 | 0.074323 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Graph c1 alone | 0.223 [0.193086, 0.249497] | 0.000 | 0.000 | 0 | 0.06515 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Graph c2 alone | 0.231 [0.204811, 0.263749] | 0.000 | 0.000 | 0 | 0.043819 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Graph c3 alone | 0.223 [0.194544, 0.251592] | 0.000 | 0.000 | 0 | 0.063075 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Graph v1 alone | 0.225 [0.196863, 0.253072] | 0.000 | 0.000 | 0 | 0.064823 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Graph v2 alone | 0.243 [0.21186, 0.276577] | 1.000 | 0.004 | 1 | 0.048951 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Plain Isolation Forest | 0.370 [0.316264, 0.428114] | 0.000 | 0.000 | 0 | 0.039122 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Signal: balance_flow_shape | 0.356 [0.310754, 0.425907] | 0.500 | 0.009 | 4 | 0.155849 | 0.026 [0.005, 0.135] |
| rapid_passthrough | Signal: counterparty_novelty | 0.310 [0.264466, 0.352402] | 1.000 | 0.004 | 1 | 0.11766 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Signal: peer_deviation | 0.398 [0.344475, 0.46049] | 0.556 | 0.022 | 9 | 0.03726 | 0.000 [0.000, 0.092] |
| rapid_passthrough | Signal: self_history_deviation | 0.215 [0.183371, 0.2519] | 0.000 | 0.000 | 0 | 0.051682 | 0.000 [0.000, 0.092] |
| rapid_passthrough | XGBoost | 0.806 [0.764313, 0.847912] | 1.000 | 0.040 | 9 | 0.662049 | 0.000 [0.000, 0.092] |
| cycle_ring | AEGIS Behavioral (deployed B4) | 0.273 [0.23792, 0.314585] | 0.000 | 0.000 | 0 | 0.03939 | 0.000 [0.000, 0.092] |
| cycle_ring | AEGIS Behavioral (train-window refit) | 0.287 [0.241729, 0.342181] | 0.000 | 0.000 | 0 | 0.031371 | 0.000 [0.000, 0.092] |
| cycle_ring | AEGIS Fusion (deployed, calibrated) | 0.242 [0.212915, 0.282115] | 0.000 | 0.000 | 0 | 0.06397 | 0.000 [0.000, 0.092] |
| cycle_ring | AEGIS Temporal | 0.282 [0.244437, 0.330027] | 0.000 | 0.000 | 0 | 0.050407 | 0.000 [0.000, 0.092] |
| cycle_ring | AEGIS Threat Memory | 0.352 [0.30183, 0.419091] | 0.000 | 0.000 | 0 | 0.161439 | 0.000 [0.000, 0.092] |
| cycle_ring | Fusion with graph c1 (weight learned on train) | 0.314 [0.275698, 0.37143] | 0.000 | 0.000 | 0 | 0.04788 | 0.000 [0.000, 0.092] |
| cycle_ring | Fusion with graph c2 (weight learned on train) | 0.314 [0.275698, 0.37143] | 0.000 | 0.000 | 0 | 0.04788 | 0.000 [0.000, 0.092] |
| cycle_ring | Fusion with graph c3 (weight learned on train) | 0.314 [0.275698, 0.37143] | 0.000 | 0.000 | 0 | 0.04788 | 0.000 [0.000, 0.092] |
| cycle_ring | Fusion with graph v1 (weight learned on train) | 0.314 [0.275698, 0.37143] | 0.000 | 0.000 | 0 | 0.04788 | 0.000 [0.000, 0.092] |
| cycle_ring | Fusion with graph v2 (weight learned on train) | 0.314 [0.275698, 0.37143] | 0.000 | 0.000 | 0 | 0.04788 | 0.000 [0.000, 0.092] |
| cycle_ring | Graph c1 alone | 0.219 [0.192071, 0.24573] | 0.000 | 0.000 | 0 | 0.102811 | 0.000 [0.000, 0.092] |
| cycle_ring | Graph c2 alone | 0.230 [0.204224, 0.260058] | 0.000 | 0.000 | 0 | 0.13064 | 0.000 [0.000, 0.092] |
| cycle_ring | Graph c3 alone | 0.218 [0.192815, 0.246344] | 0.000 | 0.000 | 0 | 0.09834 | 0.000 [0.000, 0.092] |
| cycle_ring | Graph v1 alone | 0.219 [0.193141, 0.246739] | 0.000 | 0.000 | 0 | 0.102374 | 0.000 [0.000, 0.092] |
| cycle_ring | Graph v2 alone | 0.234 [0.203322, 0.268795] | 1.000 | 0.004 | 1 | 0.155715 | 0.026 [0.005, 0.135] |
| cycle_ring | Plain Isolation Forest | 0.347 [0.291656, 0.4022] | 0.500 | 0.004 | 2 | 0.103268 | 0.000 [0.000, 0.092] |
| cycle_ring | Signal: balance_flow_shape | 0.373 [0.327174, 0.434586] | 0.000 | 0.000 | 0 | 0.115898 | 0.000 [0.000, 0.092] |
| cycle_ring | Signal: counterparty_novelty | 0.309 [0.264511, 0.350092] | 0.000 | 0.000 | 0 | 0.072639 | 0.000 [0.000, 0.092] |
| cycle_ring | Signal: peer_deviation | 0.343 [0.293392, 0.396656] | 0.000 | 0.000 | 0 | 0.051731 | 0.000 [0.000, 0.092] |
| cycle_ring | Signal: self_history_deviation | 0.214 [0.184081, 0.246166] | 0.000 | 0.000 | 0 | 0.052036 | 0.000 [0.000, 0.092] |
| cycle_ring | XGBoost | 0.794 [0.750944, 0.834527] | 1.000 | 0.040 | 9 | 0.262072 | 0.000 [0.000, 0.092] |
| fanout_dispersal | AEGIS Behavioral (deployed B4) | 0.278 [0.240419, 0.319808] | 0.000 | 0.000 | 0 | 0.096868 | 0.000 [0.000, 0.092] |
| fanout_dispersal | AEGIS Behavioral (train-window refit) | 0.287 [0.244903, 0.340059] | 0.000 | 0.000 | 0 | 0.080092 | 0.000 [0.000, 0.092] |
| fanout_dispersal | AEGIS Fusion (deployed, calibrated) | 0.238 [0.209221, 0.273896] | 0.000 | 0.000 | 0 | 0.055045 | 0.000 [0.000, 0.092] |
| fanout_dispersal | AEGIS Temporal | 0.270 [0.234915, 0.311574] | 0.000 | 0.000 | 0 | 0.055842 | 0.000 [0.000, 0.092] |
| fanout_dispersal | AEGIS Threat Memory | 0.367 [0.307067, 0.428538] | 0.000 | 0.000 | 1 | 0.080778 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Fusion with graph c1 (weight learned on train) | 0.299 [0.260533, 0.351386] | 0.000 | 0.000 | 0 | 0.084348 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Fusion with graph c2 (weight learned on train) | 0.299 [0.260533, 0.351386] | 0.000 | 0.000 | 0 | 0.084348 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Fusion with graph c3 (weight learned on train) | 0.299 [0.260533, 0.351386] | 0.000 | 0.000 | 0 | 0.084348 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Fusion with graph v1 (weight learned on train) | 0.299 [0.260533, 0.351386] | 0.000 | 0.000 | 0 | 0.084348 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Fusion with graph v2 (weight learned on train) | 0.299 [0.260533, 0.351386] | 0.000 | 0.000 | 0 | 0.084348 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Graph c1 alone | 0.222 [0.196549, 0.251966] | 0.000 | 0.000 | 0 | 0.052336 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Graph c2 alone | 0.229 [0.201663, 0.260515] | 0.000 | 0.000 | 1 | 0.048147 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Graph c3 alone | 0.221 [0.195185, 0.250964] | 0.000 | 0.000 | 0 | 0.049211 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Graph v1 alone | 0.222 [0.196083, 0.251545] | 0.000 | 0.000 | 0 | 0.050964 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Graph v2 alone | 0.239 [0.208524, 0.270817] | 1.000 | 0.004 | 1 | 0.044758 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Plain Isolation Forest | 0.322 [0.277877, 0.378561] | 0.000 | 0.000 | 0 | 0.05998 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Signal: balance_flow_shape | 0.337 [0.295728, 0.39856] | 0.143 | 0.004 | 7 | 0.089136 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Signal: counterparty_novelty | 0.304 [0.258199, 0.346599] | 1.000 | 0.004 | 1 | 0.114572 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Signal: peer_deviation | 0.337 [0.288739, 0.385712] | 0.000 | 0.000 | 0 | 0.074358 | 0.000 [0.000, 0.092] |
| fanout_dispersal | Signal: self_history_deviation | 0.209 [0.18075, 0.243341] | 0.250 | 0.004 | 4 | 0.043625 | 0.000 [0.000, 0.092] |
| fanout_dispersal | XGBoost | 0.724 [0.672796, 0.773694] | 1.000 | 0.040 | 9 | 0.210144 | 0.000 [0.000, 0.092] |
| velocity_no_topology | AEGIS Behavioral (deployed B4) | 0.300 [0.257317, 0.342823] | 0.000 | 0.000 | 0 | 0.046501 | 0.000 [0.000, 0.092] |
| velocity_no_topology | AEGIS Behavioral (train-window refit) | 0.280 [0.239682, 0.325306] | 0.000 | 0.000 | 0 | 0.063214 | 0.000 [0.000, 0.092] |
| velocity_no_topology | AEGIS Fusion (deployed, calibrated) | 0.236 [0.205568, 0.272042] | 0.000 | 0.000 | 0 | 0.040842 | 0.000 [0.000, 0.092] |
| velocity_no_topology | AEGIS Temporal | 0.268 [0.230902, 0.308353] | 0.000 | 0.000 | 0 | 0.097865 | 0.000 [0.000, 0.092] |
| velocity_no_topology | AEGIS Threat Memory | 0.355 [0.306037, 0.420203] | 0.000 | 0.000 | 0 | 0.044021 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Fusion with graph c1 (weight learned on train) | 0.303 [0.262594, 0.356953] | 0.000 | 0.000 | 0 | 0.064775 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Fusion with graph c2 (weight learned on train) | 0.303 [0.262594, 0.356953] | 0.000 | 0.000 | 0 | 0.064775 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Fusion with graph c3 (weight learned on train) | 0.303 [0.262594, 0.356953] | 0.000 | 0.000 | 0 | 0.064775 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Fusion with graph v1 (weight learned on train) | 0.303 [0.262594, 0.356953] | 0.000 | 0.000 | 0 | 0.064775 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Fusion with graph v2 (weight learned on train) | 0.303 [0.262594, 0.356953] | 0.000 | 0.000 | 0 | 0.064775 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Graph c1 alone | 0.225 [0.196691, 0.254326] | 0.000 | 0.000 | 0 | 0.047233 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Graph c2 alone | 0.232 [0.204591, 0.263078] | 0.000 | 0.000 | 1 | 0.066509 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Graph c3 alone | 0.219 [0.191679, 0.246484] | 0.000 | 0.000 | 0 | 0.045611 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Graph v1 alone | 0.224 [0.195965, 0.25317] | 0.000 | 0.000 | 0 | 0.048558 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Graph v2 alone | 0.226 [0.199628, 0.255917] | 1.000 | 0.004 | 1 | 0.098696 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Plain Isolation Forest | 0.340 [0.289827, 0.393666] | 0.000 | 0.000 | 0 | 0.204613 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Signal: balance_flow_shape | 0.352 [0.304481, 0.41682] | 0.000 | 0.000 | 4 | 0.037449 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Signal: counterparty_novelty | 0.290 [0.248124, 0.332488] | 1.000 | 0.004 | 1 | 0.031257 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Signal: peer_deviation | 0.383 [0.3283, 0.429936] | 0.000 | 0.000 | 1 | 0.30073 | 0.000 [0.000, 0.092] |
| velocity_no_topology | Signal: self_history_deviation | 0.205 [0.175242, 0.238823] | 0.000 | 0.000 | 2 | 0.044985 | 0.000 [0.000, 0.092] |
| velocity_no_topology | XGBoost | 0.697 [0.650078, 0.749522] | 1.000 | 0.040 | 9 | 0.030842 | 0.000 [0.000, 0.092] |
| structuring_no_topology | AEGIS Behavioral (deployed B4) | 0.279 [0.240563, 0.318363] | 0.000 | 0.000 | 0 | 0.162166 | 0.000 [0.000, 0.092] |
| structuring_no_topology | AEGIS Behavioral (train-window refit) | 0.286 [0.23873, 0.333914] | 0.000 | 0.000 | 1 | 0.323667 | 0.000 [0.000, 0.092] |
| structuring_no_topology | AEGIS Fusion (deployed, calibrated) | 0.261 [0.227422, 0.301849] | 0.000 | 0.000 | 0 | 0.068918 | 0.000 [0.000, 0.092] |
| structuring_no_topology | AEGIS Temporal | 0.291 [0.250728, 0.342656] | 0.000 | 0.000 | 0 | 0.105271 | 0.000 [0.000, 0.092] |
| structuring_no_topology | AEGIS Threat Memory | 0.367 [0.315288, 0.428966] | 0.000 | 0.000 | 0 | 0.107921 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Fusion with graph c1 (weight learned on train) | 0.329 [0.283846, 0.391776] | 0.000 | 0.000 | 0 | 0.10247 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Fusion with graph c2 (weight learned on train) | 0.329 [0.283846, 0.391776] | 0.000 | 0.000 | 0 | 0.10247 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Fusion with graph c3 (weight learned on train) | 0.329 [0.283846, 0.391776] | 0.000 | 0.000 | 0 | 0.10247 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Fusion with graph v1 (weight learned on train) | 0.329 [0.283846, 0.391776] | 0.000 | 0.000 | 0 | 0.10247 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Fusion with graph v2 (weight learned on train) | 0.329 [0.283846, 0.391776] | 0.000 | 0.000 | 0 | 0.10247 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Graph c1 alone | 0.226 [0.197318, 0.255496] | 0.000 | 0.000 | 0 | 0.048896 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Graph c2 alone | 0.224 [0.195777, 0.253708] | 0.000 | 0.000 | 0 | 0.046855 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Graph c3 alone | 0.224 [0.196444, 0.252308] | 0.000 | 0.000 | 0 | 0.048885 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Graph v1 alone | 0.227 [0.198657, 0.255578] | 0.000 | 0.000 | 0 | 0.049291 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Graph v2 alone | 0.226 [0.198086, 0.259869] | 1.000 | 0.009 | 2 | 0.069367 | 0.026 [0.005, 0.135] |
| structuring_no_topology | Plain Isolation Forest | 0.330 [0.276537, 0.38465] | 0.500 | 0.004 | 2 | 0.262778 | 0.026 [0.005, 0.135] |
| structuring_no_topology | Signal: balance_flow_shape | 0.360 [0.310724, 0.423218] | 0.286 | 0.009 | 7 | 0.118291 | 0.026 [0.005, 0.135] |
| structuring_no_topology | Signal: counterparty_novelty | 0.307 [0.264443, 0.352048] | 1.000 | 0.004 | 1 | 0.03937 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Signal: peer_deviation | 0.375 [0.31781, 0.43023] | 0.000 | 0.000 | 0 | 0.351139 | 0.000 [0.000, 0.092] |
| structuring_no_topology | Signal: self_history_deviation | 0.206 [0.178242, 0.239025] | 0.000 | 0.000 | 0 | 0.041663 | 0.000 [0.000, 0.092] |
| structuring_no_topology | XGBoost | 0.836 [0.79756, 0.871018] | 1.000 | 0.040 | 9 | 0.238534 | 0.000 [0.000, 0.092] |

## Signature-free signals (validation only, used for keep/drop)

| Archetype | Signal | Validation AP | Recall at 1% | Alerts |
| :--- | :--- | ---: | ---: | ---: |
| fanin_sweep | peer_deviation | 0.327 | 0.013 | 9 |
| fanin_sweep | self_history_deviation | 0.225 | 0.013 | 9 |
| fanin_sweep | counterparty_novelty | 0.313 | 0.004 | 9 |
| fanin_sweep | balance_flow_shape | 0.356 | 0.022 | 9 |
| rapid_passthrough | peer_deviation | 0.331 | 0.031 | 9 |
| rapid_passthrough | self_history_deviation | 0.220 | 0.013 | 9 |
| rapid_passthrough | counterparty_novelty | 0.302 | 0.009 | 9 |
| rapid_passthrough | balance_flow_shape | 0.313 | 0.013 | 9 |
| cycle_ring | peer_deviation | 0.314 | 0.022 | 9 |
| cycle_ring | self_history_deviation | 0.207 | 0.000 | 9 |
| cycle_ring | counterparty_novelty | 0.352 | 0.009 | 9 |
| cycle_ring | balance_flow_shape | 0.330 | 0.013 | 9 |
| fanout_dispersal | peer_deviation | 0.256 | 0.013 | 9 |
| fanout_dispersal | self_history_deviation | 0.241 | 0.013 | 9 |
| fanout_dispersal | counterparty_novelty | 0.320 | 0.013 | 9 |
| fanout_dispersal | balance_flow_shape | 0.361 | 0.026 | 9 |
| velocity_no_topology | peer_deviation | 0.218 | 0.013 | 9 |
| velocity_no_topology | self_history_deviation | 0.220 | 0.018 | 9 |
| velocity_no_topology | counterparty_novelty | 0.424 | 0.013 | 9 |
| velocity_no_topology | balance_flow_shape | 0.439 | 0.018 | 9 |
| structuring_no_topology | peer_deviation | 0.300 | 0.022 | 9 |
| structuring_no_topology | self_history_deviation | 0.218 | 0.009 | 9 |
| structuring_no_topology | counterparty_novelty | 0.326 | 0.004 | 9 |
| structuring_no_topology | balance_flow_shape | 0.346 | 0.022 | 9 |

## Reading

* A low held-out AP is the expected result for a signature-based detector on a
  typology it was not trained on. It is a limitation, not a bug to hide.
* Graph v2 variants are diagnostic; v1 remains the default and no claim wording
  was changed.
* Signal keep/drop is decided from the validation columns only. Test columns are
  reported after the fact.
