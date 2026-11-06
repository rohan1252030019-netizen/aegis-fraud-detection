# Generator Leak Audit (Phase 2.2)

**Generator:** `v3`  
**Data SHA-256:** `d872ab7d908576a1a5afeb52a7f20d88275b765c6917ed170e240b871fe9946e`  
**Audit windows:** train + validation only (test not scored)  
**Seed:** `20260201`  

A feature with high univariate AUC means the synthetic label can be
recovered from that one column. That is a generator tell, not detector
generalisation. `strength = max(AUC, 1-AUC)` and `direction` shows which
way the feature leans.

## Features above 0.95

| Feature | AUC | Strength | Direction | Why the generator leaks it |
| :--- | ---: | ---: | :--- | :--- |
| `activity_span_days` | 0.0000 | 1.0000 | lower_is_mule | Mule activity is compressed into a short burst, legitimate activity spans most of the week. |
| `amount_p95_over_median` | 0.0000 | 1.0000 | lower_is_mule | Generator convention; inspect the feature definition. |
| `median_gap_minutes` | 0.0000 | 1.0000 | lower_is_mule | Archetype events are emitted at fixed minute offsets. |
| `in_out_amount_ratio` | 0.0006 | 0.9994 | lower_is_mule | Near pass-through archetypes send almost exactly what they receive. |
| `net_flow_ratio` | 0.0006 | 0.9994 | lower_is_mule | Mule accounts are net pass-through, legitimate accounts retain salary. |
| `send_recv_ratio` | 0.9994 | 0.9994 | higher_is_mule | Mule archetypes are built as near pass-through, so sent/received amount separates them from salaried accounts. |
| `burstiness` | 0.0070 | 0.9930 | lower_is_mule | Fixed inter-arrival spacing makes mule sequences more regular than ordinary spending. |
| `amount_cv` | 0.0185 | 0.9815 | lower_is_mule | Same as amount_std: the amount distribution shape follows the archetype. |

## Constant and identifier-token columns

A zero-variance column has no AUC, so it cannot appear in the ranked table above.
Identifier tokens are reported explicitly here because a constant `1.0` means every
account (or transaction, or device) id carries the label.

| Feature | Constant value | ID-token feature | Leak | Note |
| :--- | ---: | :---: | :---: | :--- |
| `account_id_labelled` | 1.0000 | yes | **LEAK** | Account id embeds a MULE/LEGIT token, so an id-aware model can read the label. |
| `tx_id_labelled_fraction` | 1.0000 | yes | **LEAK** | Transaction ids embed MULE/LEGIT/archetype words. |
| `in_repeat_ratio` | 0.0000 | no | no | Archetype counterparties repeat at a fixed rate. |
| `round_1000_fraction` | 0.0000 | no | no | Large mule funding transfers are round thousands; legitimate salaries are not. |
| `shared_devices` | 1.0000 | no | no | Device sharing is assigned per archetype, not by observed behaviour. |

## All features, strongest first

| Feature | AUC | Strength | Direction |
| :--- | ---: | ---: | :--- |
| `activity_span_days` | 0.0000 | 1.0000 | lower_is_mule |
| `amount_p95_over_median` | 0.0000 | 1.0000 | lower_is_mule |
| `median_gap_minutes` | 0.0000 | 1.0000 | lower_is_mule |
| `in_out_amount_ratio` | 0.0006 | 0.9994 | lower_is_mule |
| `net_flow_ratio` | 0.0006 | 0.9994 | lower_is_mule |
| `send_recv_ratio` | 0.9994 | 0.9994 | higher_is_mule |
| `burstiness` | 0.0070 | 0.9930 | lower_is_mule |
| `amount_cv` | 0.0185 | 0.9815 | lower_is_mule |
| `weekend_fraction` | 0.0647 | 0.9353 | lower_is_mule |
| `weekend_tx_ratio` | 0.0647 | 0.9353 | lower_is_mule |
| `tx_velocity_per_day` | 0.9225 | 0.9225 | higher_is_mule |
| `distinct_hours` | 0.0963 | 0.9037 | lower_is_mule |
| `min_gap_minutes` | 0.1065 | 0.8935 | lower_is_mule |
| `max_amount_ratio` | 0.1414 | 0.8586 | lower_is_mule |
| `out_degree` | 0.1804 | 0.8196 | lower_is_mule |
| `unique_receivers` | 0.1804 | 0.8196 | lower_is_mule |
| `unique_counterparties` | 0.2503 | 0.7497 | lower_is_mule |
| `avg_amount` | 0.7479 | 0.7479 | higher_is_mule |
| `night_tx_ratio` | 0.3400 | 0.6600 | lower_is_mule |
| `out_transactions` | 0.3445 | 0.6555 | lower_is_mule |
| `shared_device_accounts` | 0.6352 | 0.6352 | higher_is_mule |
| `device_id_labelled` | 0.3991 | 0.6009 | lower_is_mule |
| `round_amount_fraction` | 0.6009 | 0.6009 | higher_is_mule |
| `amount_std` | 0.4044 | 0.5956 | lower_is_mule |
| `same_amount_fraction` | 0.5927 | 0.5927 | higher_is_mule |
| `send_fraction` | 0.4085 | 0.5915 | lower_is_mule |
| `in_degree` | 0.4198 | 0.5802 | lower_is_mule |
| `in_transactions` | 0.4198 | 0.5802 | lower_is_mule |
| `unique_senders` | 0.4198 | 0.5802 | lower_is_mule |
| `counterparty_per_tx` | 0.4348 | 0.5652 | lower_is_mule |
| `out_repeat_ratio` | 0.5652 | 0.5652 | higher_is_mule |
| `tx_per_counterparty` | 0.5652 | 0.5652 | higher_is_mule |
| `tx_count` | 0.4477 | 0.5523 | lower_is_mule |
| `timestamp_second_zero_fraction` | 0.4549 | 0.5451 | lower_is_mule |

## Engine scores (fitted on train only)

| Score | Train AUC | Validation AUC | Note |
| :--- | ---: | ---: | :--- |
| AEGIS Behavioral | 0.738973 | 0.739848 | Isolation Forest behavioural score built from the same eight features. |
| AEGIS Fusion | 0.914927 | 0.923709 | Weighted combination of the engines above. |
| AEGIS Graph | 0.644241 | 0.651136 | Topology rules built from the same degree shapes. |
| AEGIS Temporal | 0.979545 | 0.978521 | Rule engine with fixed velocity/structuring thresholds that match the archetype design. |
| AEGIS Threat Memory | 0.861199 | 0.860798 | Synthetic seed records and generated account fingerprints. |
| Plain Isolation Forest | 0.880646 | 0.887368 | Unsupervised model fitted on the same behavioural features that encode the archetypes. |
| XGBoost | 1.0 | 1.0 | Supervised model fitted on the generated labels; it can combine the generator's archetype conventions. |

## How to read this

* An ID token or a fixed transaction count is a hard leak: remove it, do not model around it.
* An amount or timing distribution is a soft leak: widen and overlap the distributions.
* A supervised XGBoost score near 1.0 on validation is expected when the generator has
  archetype-specific feature shapes; it is an upper bound, not a deployable detector.
* No test-window number appears in this audit and no detector was tuned on it.
