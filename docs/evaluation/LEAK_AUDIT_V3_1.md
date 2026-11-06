# Generator Leak Audit (Phase 2.2)

**Generator:** `v3_1`  
**Data SHA-256:** `60a1367450b37af83280856771a509a60ddbd1864928fe682869ed1afe206454`  
**Audit windows:** train + validation only (test not scored)  
**Seed:** `20260201`  

A feature with high univariate AUC means the synthetic label can be
recovered from that one column. That is a generator tell, not detector
generalisation. `strength = max(AUC, 1-AUC)` and `direction` shows which
way the feature leans.

## Features above 0.95

None. No single feature crosses the 0.95 leak threshold on train + validation.

## Constant and identifier-token columns

A zero-variance column has no AUC, so it cannot appear in the ranked table above.
Identifier tokens are reported explicitly here because a constant `1.0` means every
account (or transaction, or device) id carries the label.

| Feature | Constant value | ID-token feature | Leak | Note |
| :--- | ---: | :---: | :---: | :--- |
| `account_id_labelled` | 0.0000 | yes | no | Account id embeds a MULE/LEGIT token, so an id-aware model can read the label. |
| `device_id_labelled` | 0.0000 | yes | no | Device ids embed MULE/LEGIT/SYNDICATE words. |
| `round_1000_fraction` | 0.0000 | no | no | Large mule funding transfers are round thousands; legitimate salaries are not. |
| `shared_devices` | 1.0000 | no | no | Device sharing is assigned per archetype, not by observed behaviour. |
| `tx_id_labelled_fraction` | 0.0000 | yes | no | Transaction ids embed MULE/LEGIT/archetype words. |

## All features, strongest first

| Feature | AUC | Strength | Direction |
| :--- | ---: | ---: | :--- |
| `max_amount_ratio` | 0.3288 | 0.6712 | lower_is_mule |
| `send_recv_ratio` | 0.6557 | 0.6557 | higher_is_mule |
| `in_out_amount_ratio` | 0.3456 | 0.6544 | lower_is_mule |
| `net_flow_ratio` | 0.3456 | 0.6544 | lower_is_mule |
| `amount_cv` | 0.3614 | 0.6386 | lower_is_mule |
| `counterparty_per_tx` | 0.6343 | 0.6343 | higher_is_mule |
| `tx_per_counterparty` | 0.3657 | 0.6343 | lower_is_mule |
| `in_transactions` | 0.3711 | 0.6289 | lower_is_mule |
| `in_degree` | 0.3754 | 0.6246 | lower_is_mule |
| `unique_senders` | 0.3754 | 0.6246 | lower_is_mule |
| `amount_p95_over_median` | 0.3834 | 0.6166 | lower_is_mule |
| `avg_amount` | 0.6055 | 0.6055 | higher_is_mule |
| `activity_span_days` | 0.3990 | 0.6010 | lower_is_mule |
| `send_fraction` | 0.5893 | 0.5893 | higher_is_mule |
| `in_repeat_ratio` | 0.4167 | 0.5833 | lower_is_mule |
| `out_repeat_ratio` | 0.5754 | 0.5754 | higher_is_mule |
| `distinct_hours` | 0.4343 | 0.5657 | lower_is_mule |
| `tx_count` | 0.4407 | 0.5593 | lower_is_mule |
| `amount_std` | 0.5521 | 0.5521 | higher_is_mule |
| `unique_counterparties` | 0.4562 | 0.5438 | lower_is_mule |
| `min_gap_minutes` | 0.5345 | 0.5345 | higher_is_mule |
| `median_gap_minutes` | 0.5319 | 0.5319 | higher_is_mule |
| `shared_device_accounts` | 0.4688 | 0.5312 | lower_is_mule |
| `same_amount_fraction` | 0.4730 | 0.5270 | lower_is_mule |
| `burstiness` | 0.4754 | 0.5246 | lower_is_mule |
| `out_degree` | 0.4772 | 0.5228 | lower_is_mule |
| `unique_receivers` | 0.4772 | 0.5228 | lower_is_mule |
| `tx_velocity_per_day` | 0.4782 | 0.5218 | lower_is_mule |
| `out_transactions` | 0.5194 | 0.5194 | higher_is_mule |
| `weekend_fraction` | 0.4826 | 0.5174 | lower_is_mule |
| `weekend_tx_ratio` | 0.4826 | 0.5174 | lower_is_mule |
| `night_tx_ratio` | 0.4863 | 0.5137 | lower_is_mule |
| `timestamp_second_zero_fraction` | 0.4864 | 0.5136 | lower_is_mule |
| `round_amount_fraction` | 0.4996 | 0.5004 | lower_is_mule |

## Engine scores (fitted on train only)

| Score | Train AUC | Validation AUC | Note |
| :--- | ---: | ---: | :--- |
| AEGIS Behavioral | 0.537251 | 0.529152 | Isolation Forest behavioural score built from the same eight features. |
| AEGIS Fusion | 0.542117 | 0.545798 | Weighted combination of the engines above. |
| AEGIS Graph | 0.457478 | 0.444236 | Topology rules built from the same degree shapes. |
| AEGIS Temporal | 0.557262 | 0.597575 | Rule engine with fixed velocity/structuring thresholds that match the archetype design. |
| AEGIS Threat Memory | 0.639558 | 0.609427 | Synthetic seed records and generated account fingerprints. |
| Plain Isolation Forest | 0.51802 | 0.536674 | Unsupervised model fitted on the same behavioural features that encode the archetypes. |
| XGBoost | 0.990921 | 0.938303 | Supervised model fitted on the generated labels; it can combine the generator's archetype conventions. |

## How to read this

* An ID token or a fixed transaction count is a hard leak: remove it, do not model around it.
* An amount or timing distribution is a soft leak: widen and overlap the distributions.
* A supervised XGBoost score near 1.0 on validation is expected when the generator has
  archetype-specific feature shapes; it is an upper bound, not a deployable detector.
* No test-window number appears in this audit and no detector was tuned on it.
