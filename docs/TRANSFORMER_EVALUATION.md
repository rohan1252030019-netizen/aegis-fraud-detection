# AEGIS — Temporal Transformer V2 vs Recurrent / Convolutional / Tabular Baselines

> Source artifact: `ml/models/intelligence_v2_benchmark.json` (Hardware: `NVIDIA GeForce RTX 4050 Laptop GPU`).

## 1. Remediations Applied Over V1 Transformer Failure

V1 `TemporalTransformerEngine` previously scored `ROC-AUC = 0.3894`, `PR-AUC = 0.1596` (collapsed probability `0.2378 ± 0.0081`) due to unweighted BCE, premature early stopping at epoch 3, `$10,000` clipping saturation, and mean-pooling dilution. V2 (`ml/temporal/models_v2.py`) introduces:
- 10 non-saturating causal sequence features (continuous `log1p(amount)`, relative-to-median amount, `log1p(time_gap_hrs)`, sin/cos hour encoding, counterparty novelty, cumulative passthrough balance, reporting-tier proximity).
- `BCEWithLogitsLoss(pos_weight=neg/pos)` for class imbalance.
- Joint Attention + Max + Mean pooling (`_AttnMaxMeanPool`) so burst anomalies survive cover transactions.
- Mini-batch `AdamW` + CosineAnnealingLR + gradient norm clipping + early stopping on Validation PR-AUC.

## 2. Unified Benchmark Comparison (V3.1 & V4)

### Generator V3.1 (3 Seeds)
| Model / Variant | ROC-AUC (Mean ± Std) | 95% CI ROC | PR-AUC (Mean ± Std) | 95% CI PR | F1 | MCC | Brier | ECE | R@P80 | P@10 | Train (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `v1_temporal_rules` | `0.5296 ± 0.1176` | `[0.3965, 0.6627]` | `0.2336 ± 0.0581` | `[0.1678, 0.2993]` | `0.0580` | `-0.0390` | `0.2205` | `0.1998` | `0.0000` | `0.1333` | `—` |
| `temporal_transformer_v2` | `0.7829 ± 0.0770` | `[0.6958, 0.8701]` | `0.5372 ± 0.0842` | `[0.4419, 0.6325]` | `0.3850` | `0.3227` | `0.1612` | `0.1535` | `0.1555` | `0.5667` | `3133.6` |
| `temporal_gru` | `0.6741 ± 0.2498` | `[0.3914, 0.9568]` | `0.4865 ± 0.3229` | `[0.1212, 0.8519]` | `0.3824` | `0.3135` | `0.1850` | `0.2113` | `0.2667` | `0.4667` | `1189.5` |
| `temporal_lstm` | `0.8085 ± 0.1394` | `[0.6507, 0.9663]` | `0.5447 ± 0.2451` | `[0.2674, 0.8221]` | `0.3450` | `0.2959` | `0.1523` | `0.1441` | `0.1778` | `0.5333` | `2007.6` |
| `temporal_tcn` | `0.7804 ± 0.0728` | `[0.6980, 0.8627]` | `0.5253 ± 0.1134` | `[0.3970, 0.6535]` | `0.3575` | `0.2715` | `0.1454` | `0.1251` | `0.1778` | `0.5333` | `1439.1` |
| `sup_xgboost_reg` | `0.8765 ± 0.0805` | `[0.7854, 0.9675]` | `0.6354 ± 0.1938` | `[0.4161, 0.8547]` | `0.3394` | `0.3002` | `0.1049` | `0.0871` | `0.1778` | `0.6667` | `95.4` |

### Generator V4 (3 Seeds)
| Model / Variant | ROC-AUC (Mean ± Std) | 95% CI ROC | PR-AUC (Mean ± Std) | 95% CI PR | F1 | MCC | Brier | ECE | R@P80 | P@10 | Train (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `v1_temporal_rules` | `0.7045 ± 0.0513` | `[0.6465, 0.7626]` | `0.3814 ± 0.0364` | `[0.3402, 0.4227]` | `0.2991` | `0.2888` | `0.1589` | `0.1619` | `0.0000` | `0.4333` | `—` |
| `temporal_transformer_v2` | `0.9216 ± 0.0716` | `[0.8406, 1.0000]` | `0.8553 ± 0.0836` | `[0.7607, 0.9499]` | `0.7664` | `0.7098` | `0.0884` | `0.0843` | `0.7576` | `1.0000` | `4028.7` |
| `temporal_gru` | `0.9295 ± 0.0175` | `[0.9097, 0.9492]` | `0.8479 ± 0.0067` | `[0.8403, 0.8555]` | `0.7711` | `0.7215` | `0.0799` | `0.0805` | `0.6970` | `1.0000` | `3044.3` |
| `temporal_lstm` | `0.8844 ± 0.0694` | `[0.8059, 0.9629]` | `0.7821 ± 0.0511` | `[0.7242, 0.8400]` | `0.7074` | `0.6384` | `0.0980` | `0.0978` | `0.5606` | `0.9667` | `3431.0` |
| `temporal_tcn` | `0.9689 ± 0.0109` | `[0.9566, 0.9811]` | `0.9174 ± 0.0289` | `[0.8846, 0.9502]` | `0.7899` | `0.7432` | `0.0562` | `0.0561` | `0.8636` | `1.0000` | `1824.5` |
| `sup_xgboost_reg` | `0.9532 ± 0.0079` | `[0.9442, 0.9621]` | `0.8877 ± 0.0265` | `[0.8578, 0.9177]` | `0.8280` | `0.7860` | `0.0506` | `0.0448` | `0.7424` | `1.0000` | `102.6` |

## 3. Scientific Conclusion & Promotion Gate Decision

- **V2 Sequence Recovery:** Remediated `temporal_transformer_v2` improved from `0.3894` (collapsed) to `ROC=0.7829` on V3.1 and `ROC=0.9216` (`PR=0.8553`) on V4!
- **Simpler Temporal Architecture Wins:** On V4, lightweight **`1D-TCN` (`temporal_tcn`)** achieved `ROC=0.9689`, `PR=0.9174`, and lowest ECE (`0.0561`) in `1825 ms` — outperforming `TransformerV2` (`ROC=0.9216`, `4029 ms`) at half the training time!
- **Promotion Gate Enforcement:** Because `temporal_transformer.pt` remains `NOT_PROMOTED` against independent real-world banking criteria and `1D-TCN` + `Champion Supervised` outperform it on compute/latency/calibration, the legacy Transformer remains **excluded** from live risk fusion (`excluded_layers: ["temporal_transformer"]`).
