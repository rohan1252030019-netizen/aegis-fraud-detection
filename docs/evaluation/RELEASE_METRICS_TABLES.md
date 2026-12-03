# AEGIS v2.0.0-rc.1 Machine-Generated Release Metrics Tables

Generated directly from `ml/models/*.json` and `docs/evaluation/public_datasets.json` via `scripts/generate_release_metrics.py`.

## 1. Real-World ULB Credit Card Fraud (Single Transaction-Level Benchmark)

- **Dataset:** `ulb_creditcard_fraud_openml_1597` (`GENUINE_TRANSACTIONS`, unit=`transaction`, test rows=`56962`, test fraud=`75`, prevalence=`0.1317%`, **majority-class baseline accuracy=`99.8683%`**)
- **Metric Scope Note:** `threshold` is fitted strictly on validation (targeting `FPR <= 0.05` in supervised candidate selection) or selected for fusion on validation; `recall_at_p80` in `compute_full_metrics` scans unique predicted probability cutoffs on the evaluated split to find the maximum recall achieving `precision >= 0.80`.

| Model | ROC-AUC | PR-AUC | Prec | Recall | F1 | Acc (Maj=99.87%) | FP / 1k Legit | ECE | Brier | R@P>=0.80 | Threshold | Confusion Matrix |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `sup_logistic_regression` | 0.9805 | 0.7486 | 0.0511 | 0.8933 | 0.0966 | 97.80% | 21.89 | 0.0002 | 0.0005 | 0.6800 | 0.0015 | TP=67, FP=1245, TN=55642, FN=8 |
| `sup_random_forest_d8` | 0.9686 | 0.7820 | 0.0493 | 0.8667 | 0.0933 | 97.78% | 22.03 | 0.0002 | 0.0004 | 0.7600 | 0.0022 | TP=65, FP=1253, TN=55634, FN=10 |
| `sup_random_forest_d12` | 0.9658 | 0.7744 | 0.0518 | 0.8933 | 0.0980 | 97.83% | 21.55 | 0.0002 | 0.0004 | 0.7600 | 0.0009 | TP=67, FP=1226, TN=55661, FN=8 |
| `sup_xgboost_reg` | 0.9788 | 0.7699 | 0.0943 | 0.8667 | 0.1702 | 98.89% | 10.97 | 0.0002 | 0.0004 | 0.7733 | 0.0013 | TP=65, FP=624, TN=56263, FN=10 |
| `sup_xgboost_deep` | 0.9651 | 0.7258 | 0.0301 | 0.8667 | 0.0583 | 96.31% | 36.76 | 0.0002 | 0.0005 | 0.7333 | 0.0016 | TP=65, FP=2091, TN=54796, FN=10 |
| `sup_hist_gradient_boosting` | 0.9114 | 0.6958 | 0.0232 | 0.7733 | 0.0450 | 95.67% | 43.02 | 0.0002 | 0.0005 | 0.6800 | 0.0016 | TP=58, FP=2447, TN=54440, FN=17 |
| `evidence_fusion_v2_no_graph` | 0.9788 | 0.7698 | 0.0942 | 0.8667 | 0.1699 | 98.89% | 10.99 | 0.0002 | 0.0004 | 0.7733 | 0.0013 | TP=65, FP=625, TN=56262, FN=10 |

> Notice: `evidence_fusion_v2_no_graph` performs identically/within rounding (`PR-AUC=0.7699` vs `sup_xgboost_reg` `0.7699`, `ECE=0.0017` vs `0.0016`) on ULB because graph and sequence channels are inapplicable (`graph_and_sequence_applicable=false`); fusion does NOT beat the single XGBoost tabular model on ULB.

## 2. Synthetic V4 Chronological Split (3 seeds)

- **Pooled Test Set across 3 seeds:** N=`336`, Positives=`66` (`19.64%`), **Majority-Class Baseline Accuracy=`80.36%`**

| Model | ROC-AUC (Mean [95% CI]) | PR-AUC (Mean [95% CI]) | Prec | Recall | F1 | Pooled Acc | FP / 1k Legit | ECE | Pooled Confusion Matrix |
|---|---|---|---|---:|---:|---:|---:|---:|---|
| `v1_temporal_rules` | 0.7045 [0.6465, 0.7626] | 0.3814 [0.3402, 0.4227] | 0.6667 | 0.1970 | 0.2991 | 82.14% | 25.93 | 0.1619 | TP=13, FP=7, TN=263, FN=53 |
| `v1_behavioral_iforest` | 0.8684 [0.8418, 0.8951] | 0.7034 [0.5976, 0.8091] | 0.8860 | 0.4242 | 0.5708 | 87.50% | 14.81 | 0.2945 | TP=28, FP=4, TN=266, FN=38 |
| `v1_graph_rules` | 0.3621 [0.3361, 0.3881] | 0.1618 [0.1599, 0.1637] | 0.0000 | 0.0000 | 0.0000 | 80.36% | 0.00 | 0.4052 | TP=0, FP=0, TN=270, FN=66 |
| `v2_graph_intelligence_rules` | 0.4268 [0.4032, 0.4503] | 0.2992 [0.2882, 0.3102] | 1.0000 | 0.1364 | 0.2400 | 83.04% | 0.00 | 0.3298 | TP=9, FP=0, TN=270, FN=57 |
| `sup_logistic_regression` | 0.9135 [0.8398, 0.9872] | 0.8372 [0.7396, 0.9347] | 0.9427 | 0.7576 | 0.8376 | 94.35% | 11.11 | 0.0388 | TP=50, FP=3, TN=267, FN=16 |
| `sup_random_forest_d8` | 0.9652 [0.9591, 0.9713] | 0.8990 [0.8614, 0.9365] | 0.8914 | 0.8182 | 0.8354 | 93.75% | 33.33 | 0.0479 | TP=54, FP=9, TN=261, FN=12 |
| `sup_random_forest_d12` | 0.9490 [0.9212, 0.9768] | 0.8685 [0.8060, 0.9310] | 0.8609 | 0.8788 | 0.8660 | 94.64% | 37.04 | 0.0407 | TP=58, FP=10, TN=260, FN=8 |
| `sup_xgboost_reg` | 0.9532 [0.9442, 0.9621] | 0.8877 [0.8578, 0.9177] | 0.7846 | 0.8788 | 0.8280 | 92.86% | 59.26 | 0.0448 | TP=58, FP=16, TN=254, FN=8 |
| `sup_xgboost_deep` | 0.9292 [0.8986, 0.9598] | 0.7908 [0.6718, 0.9098] | 0.7278 | 0.8485 | 0.7825 | 90.77% | 77.78 | 0.0554 | TP=56, FP=21, TN=249, FN=10 |
| `sup_hist_gradient_boosting` | 0.9155 [0.9076, 0.9234] | 0.7354 [0.6500, 0.8208] | 0.8703 | 0.5606 | 0.6794 | 89.58% | 22.22 | 0.0620 | TP=37, FP=6, TN=264, FN=29 |
| `gnn_gcn` | 0.9887 [0.9701, 1.0000] | 0.9709 [0.9261, 1.0000] | 0.8456 | 0.9545 | 0.8935 | 95.54% | 44.44 | 0.2383 | TP=63, FP=12, TN=258, FN=3 |
| `gnn_graphsage` | 0.9941 [0.9884, 0.9999] | 0.9784 [0.9564, 1.0000] | 0.8121 | 0.9697 | 0.8834 | 94.94% | 55.56 | 0.2450 | TP=64, FP=15, TN=255, FN=2 |
| `gnn_gat` | 0.9978 [0.9935, 1.0000] | 0.9926 [0.9781, 1.0000] | 0.8352 | 0.9848 | 0.9033 | 95.83% | 48.15 | 0.2349 | TP=65, FP=13, TN=257, FN=1 |
| `temporal_transformer_v2` | 0.9216 [0.8406, 1.0000] | 0.8553 [0.7607, 0.9499] | 0.7625 | 0.7727 | 0.7664 | 90.77% | 59.26 | 0.0843 | TP=51, FP=16, TN=254, FN=15 |
| `temporal_gru` | 0.9295 [0.9097, 0.9492] | 0.8479 [0.8403, 0.8555] | 0.7997 | 0.7576 | 0.7711 | 91.07% | 51.85 | 0.0805 | TP=50, FP=14, TN=256, FN=16 |
| `temporal_lstm` | 0.8844 [0.8059, 0.9629] | 0.7821 [0.7242, 0.8400] | 0.7206 | 0.6970 | 0.7074 | 88.69% | 66.67 | 0.0978 | TP=46, FP=18, TN=252, FN=20 |
| `temporal_tcn` | 0.9689 [0.9566, 0.9811] | 0.9174 [0.8846, 0.9502] | 0.8051 | 0.7879 | 0.7899 | 91.67% | 51.85 | 0.0561 | TP=52, FP=14, TN=256, FN=14 |
| `fusion_1_primary_champion_only` | 0.9076 [0.8445, 0.9706] | 0.8195 [0.7548, 0.8842] | 0.8862 | 0.8030 | 0.8306 | 93.75% | 29.63 | 0.0504 | TP=53, FP=8, TN=262, FN=13 |
| `fusion_2_legacy_static_v1` | 0.6071 [0.5784, 0.6357] | 0.2907 [0.2203, 0.3611] | 0.4481 | 0.1212 | 0.1867 | 79.76% | 37.04 | 0.2424 | TP=8, FP=10, TN=260, FN=58 |
| `fusion_3_validation_weighted` | 0.9951 [0.9927, 0.9975] | 0.9820 [0.9734, 0.9906] | 0.8664 | 0.9394 | 0.8963 | 95.54% | 40.74 | 0.1564 | TP=62, FP=11, TN=259, FN=4 |
| `fusion_4_reliability_adaptive` | 0.9756 [0.9566, 0.9946] | 0.9355 [0.9192, 0.9518] | 0.7825 | 0.8939 | 0.8235 | 92.56% | 66.67 | 0.0507 | TP=59, FP=18, TN=252, FN=7 |
| `fusion_5_oof_stacking` | 0.9937 [0.9914, 0.9960] | 0.9787 [0.9734, 0.9841] | 0.8583 | 0.9394 | 0.8910 | 95.24% | 44.44 | 0.2465 | TP=62, FP=12, TN=258, FN=4 |
| `fusion_6_gated_moe` | 0.9948 [0.9935, 0.9960] | 0.9813 [0.9760, 0.9866] | 0.8417 | 0.9242 | 0.8752 | 94.64% | 48.15 | 0.1317 | TP=61, FP=13, TN=257, FN=5 |
| `fusion_7_graph_assisted_residual` | 0.9586 [0.9032, 1.0000] | 0.9064 [0.8042, 1.0000] | 0.8740 | 0.8485 | 0.8482 | 94.05% | 37.04 | 0.0419 | TP=56, FP=10, TN=260, FN=10 |
| `fusion_8_missing_evidence_aware` | 0.9586 [0.9032, 1.0000] | 0.9064 [0.8042, 1.0000] | 0.8740 | 0.8485 | 0.8482 | 94.05% | 37.04 | 0.0419 | TP=56, FP=10, TN=260, FN=10 |
| `stress_no_graph_missing_aware` | 0.9076 [0.8445, 0.9706] | 0.8195 [0.7548, 0.8842] | 0.8876 | 0.8182 | 0.8415 | 94.05% | 29.63 | 0.0504 | TP=54, FP=8, TN=262, FN=12 |
| `stress_no_graph_static_v1` | 0.8445 [0.8095, 0.8794] | 0.5655 [0.5580, 0.5731] | 0.0000 | 0.0000 | 0.0000 | 80.36% | 0.00 | 0.1072 | TP=0, FP=0, TN=270, FN=66 |
| `ablation_rf_without_graph_features` | 0.9870 [0.9734, 1.0000] | 0.9678 [0.9420, 0.9935] | 0.8680 | 0.9394 | 0.8955 | 95.54% | 40.74 | 0.1221 | TP=62, FP=11, TN=259, FN=4 |
| `ablation_rf_without_temporal_features` | 0.9788 [0.9610, 0.9965] | 0.9368 [0.9002, 0.9734] | 0.8407 | 0.8636 | 0.8442 | 93.75% | 44.44 | 0.1110 | TP=57, FP=12, TN=258, FN=9 |

## 2. Synthetic V3.1 Grounded Cohort (3 seeds)

- **Pooled Test Set across 3 seeds:** N=`225`, Positives=`45` (`20.00%`), **Majority-Class Baseline Accuracy=`80.00%`**

| Model | ROC-AUC (Mean [95% CI]) | PR-AUC (Mean [95% CI]) | Prec | Recall | F1 | Pooled Acc | FP / 1k Legit | ECE | Pooled Confusion Matrix |
|---|---|---|---|---:|---:|---:|---:|---:|---|
| `v1_temporal_rules` | 0.5296 [0.3965, 0.6627] | 0.2336 [0.1678, 0.2993] | 0.0833 | 0.0444 | 0.0580 | 76.44% | 55.56 | 0.1998 | TP=2, FP=10, TN=170, FN=43 |
| `v1_behavioral_iforest` | 0.5530 [0.4992, 0.6068] | 0.3303 [0.2843, 0.3763] | 0.3790 | 0.1778 | 0.2414 | 77.78% | 72.22 | 0.2578 | TP=8, FP=13, TN=167, FN=37 |
| `v1_graph_rules` | 0.4182 [0.3803, 0.4560] | 0.1875 [0.1771, 0.1980] | 0.0000 | 0.0000 | 0.0000 | 80.00% | 0.00 | 0.3975 | TP=0, FP=0, TN=180, FN=45 |
| `v2_graph_intelligence_rules` | 0.6074 [0.5414, 0.6735] | 0.3822 [0.3393, 0.4251] | 0.8333 | 0.1778 | 0.2848 | 82.22% | 16.67 | 0.2076 | TP=8, FP=3, TN=177, FN=37 |
| `sup_logistic_regression` | 0.8150 [0.7858, 0.8442] | 0.6270 [0.5536, 0.7003] | 0.8056 | 0.5333 | 0.6319 | 87.56% | 38.89 | 0.0759 | TP=24, FP=7, TN=173, FN=21 |
| `sup_random_forest_d8` | 0.8940 [0.8136, 0.9745] | 0.6961 [0.4926, 0.8995] | 0.7625 | 0.4889 | 0.5150 | 84.89% | 61.11 | 0.0912 | TP=22, FP=11, TN=169, FN=23 |
| `sup_random_forest_d12` | 0.9081 [0.8390, 0.9772] | 0.7387 [0.5588, 0.9186] | 0.4458 | 0.5333 | 0.4842 | 85.33% | 66.67 | 0.0901 | TP=24, FP=12, TN=168, FN=21 |
| `sup_xgboost_reg` | 0.8765 [0.7854, 0.9675] | 0.6354 [0.4161, 0.8547] | 0.4676 | 0.2667 | 0.3394 | 83.11% | 27.78 | 0.0871 | TP=12, FP=5, TN=175, FN=33 |
| `sup_xgboost_deep` | 0.8711 [0.7893, 0.9529] | 0.6588 [0.5206, 0.7970] | 0.7949 | 0.5333 | 0.6191 | 87.11% | 44.44 | 0.0801 | TP=24, FP=8, TN=172, FN=21 |
| `sup_hist_gradient_boosting` | 0.8367 [0.7860, 0.8874] | 0.5566 [0.4462, 0.6671] | 0.4485 | 0.2222 | 0.2872 | 81.78% | 33.33 | 0.0896 | TP=10, FP=6, TN=174, FN=35 |
| `gnn_gcn` | 0.9567 [0.9294, 0.9839] | 0.8951 [0.8437, 0.9464] | 0.8501 | 0.8445 | 0.8456 | 93.78% | 38.89 | 0.0993 | TP=38, FP=7, TN=173, FN=7 |
| `gnn_graphsage` | 0.9293 [0.8705, 0.9881] | 0.8473 [0.7313, 0.9633] | 0.7106 | 0.7556 | 0.7272 | 88.44% | 83.33 | 0.0790 | TP=34, FP=15, TN=165, FN=11 |
| `gnn_gat` | 0.9337 [0.8569, 1.0000] | 0.9249 [0.8494, 1.0000] | 0.7593 | 0.9111 | 0.8283 | 92.44% | 72.22 | 0.0961 | TP=41, FP=13, TN=167, FN=4 |
| `temporal_transformer_v2` | 0.7829 [0.6958, 0.8701] | 0.5372 [0.4419, 0.6325] | 0.5981 | 0.2889 | 0.3850 | 81.78% | 50.00 | 0.1535 | TP=13, FP=9, TN=171, FN=32 |
| `temporal_gru` | 0.6741 [0.3914, 0.9568] | 0.4865 [0.1212, 0.8519] | 0.5694 | 0.2889 | 0.3824 | 81.78% | 50.00 | 0.2113 | TP=13, FP=9, TN=171, FN=32 |
| `temporal_lstm` | 0.8085 [0.6507, 0.9663] | 0.5447 [0.2674, 0.8221] | 0.5905 | 0.2445 | 0.3450 | 81.78% | 38.89 | 0.1441 | TP=11, FP=7, TN=173, FN=34 |
| `temporal_tcn` | 0.7804 [0.6980, 0.8627] | 0.5253 [0.3970, 0.6535] | 0.4960 | 0.2889 | 0.3575 | 80.44% | 66.67 | 0.1251 | TP=13, FP=12, TN=168, FN=32 |
| `fusion_1_primary_champion_only` | 0.8648 [0.8310, 0.8986] | 0.6700 [0.5924, 0.7476] | 0.7792 | 0.6889 | 0.6963 | 88.44% | 66.67 | 0.0696 | TP=31, FP=12, TN=168, FN=14 |
| `fusion_2_legacy_static_v1` | 0.4494 [0.3956, 0.5033] | 0.1828 [0.1657, 0.1999] | 0.0000 | 0.0000 | 0.0000 | 77.78% | 27.78 | 0.2630 | TP=0, FP=5, TN=175, FN=45 |
| `fusion_3_validation_weighted` | 0.9230 [0.8799, 0.9660] | 0.8574 [0.7765, 0.9383] | 0.7544 | 0.8000 | 0.7669 | 89.78% | 77.78 | 0.1854 | TP=36, FP=14, TN=166, FN=9 |
| `fusion_4_reliability_adaptive` | 0.9015 [0.8552, 0.9478] | 0.7785 [0.6812, 0.8758] | 0.7000 | 0.6222 | 0.6445 | 86.22% | 77.78 | 0.0598 | TP=28, FP=14, TN=166, FN=17 |
| `fusion_5_oof_stacking` | 0.9304 [0.8720, 0.9888] | 0.8686 [0.7651, 0.9722] | 0.7041 | 0.8000 | 0.7470 | 88.89% | 88.89 | 0.1633 | TP=36, FP=16, TN=164, FN=9 |
| `fusion_6_gated_moe` | 0.9333 [0.8841, 0.9825] | 0.8593 [0.7663, 0.9522] | 0.6667 | 0.8000 | 0.7238 | 87.56% | 105.56 | 0.1498 | TP=36, FP=19, TN=161, FN=9 |
| `fusion_7_graph_assisted_residual` | 0.8970 [0.8778, 0.9163] | 0.8197 [0.7755, 0.8638] | 0.6532 | 0.7778 | 0.7042 | 86.67% | 111.11 | 0.0646 | TP=35, FP=20, TN=160, FN=10 |
| `fusion_8_missing_evidence_aware` | 0.8959 [0.8773, 0.9146] | 0.8177 [0.7698, 0.8657] | 0.6648 | 0.7778 | 0.7143 | 87.56% | 100.00 | 0.0773 | TP=35, FP=18, TN=162, FN=10 |
| `stress_no_graph_missing_aware` | 0.8648 [0.8310, 0.8986] | 0.6700 [0.5924, 0.7476] | 0.6495 | 0.7778 | 0.7064 | 87.11% | 105.56 | 0.0696 | TP=35, FP=19, TN=161, FN=10 |
| `stress_no_graph_static_v1` | 0.5698 [0.4278, 0.7118] | 0.3011 [0.1504, 0.4518] | 0.0000 | 0.0000 | 0.0000 | 80.00% | 0.00 | 0.0945 | TP=0, FP=0, TN=180, FN=45 |
| `ablation_rf_without_graph_features` | 0.9189 [0.8455, 0.9923] | 0.8544 [0.7342, 0.9747] | 0.7454 | 0.7111 | 0.7194 | 88.44% | 72.22 | 0.1173 | TP=32, FP=13, TN=167, FN=13 |
| `ablation_rf_without_temporal_features` | 0.9304 [0.8941, 0.9667] | 0.8008 [0.6817, 0.9198] | 0.7548 | 0.6667 | 0.6894 | 87.56% | 72.22 | 0.1071 | TP=30, FP=13, TN=167, FN=15 |

## 3. Cross-Generator Transfer (`v3_1_to_v4` vs `v4_to_v3_1`)

| Direction | Model | ROC-AUC Mean (+/- Std) | PR-AUC Mean | Acc Mean | ECE Mean |
|---|---|---:|---:|---:|---:|
| `v3_1_to_v4` | `sup_logistic_regression` | 0.9132 +/- 0.0453 | 0.7807 | 90.40% | 0.0689 |
| `v3_1_to_v4` | `sup_random_forest_d8` | 0.9325 +/- 0.0086 | 0.7384 | 82.00% | 0.0936 |
| `v3_1_to_v4` | `sup_random_forest_d12` | 0.9105 +/- 0.0126 | 0.6608 | 80.40% | 0.1004 |
| `v3_1_to_v4` | `sup_xgboost_reg` | 0.9133 +/- 0.0092 | 0.6591 | 86.00% | 0.1061 |
| `v3_1_to_v4` | `sup_xgboost_deep` | 0.8959 +/- 0.0205 | 0.6083 | 82.40% | 0.0982 |
| `v3_1_to_v4` | `sup_hist_gradient_boosting` | 0.8643 +/- 0.0216 | 0.5813 | 76.80% | 0.1270 |
| `v3_1_to_v4` | `gnn_graphsage` | 0.9576 +/- 0.0051 | 0.8246 | 90.00% | 0.0960 |
| `v3_1_to_v4` | `gnn_gat` | 0.9720 +/- 0.0175 | 0.8895 | 92.00% | 0.0960 |
| `v3_1_to_v4` | `temporal_gru` | 0.8008 +/- 0.1273 | 0.5941 | 83.60% | 0.2041 |
| `v4_to_v3_1` | `sup_logistic_regression` | 0.6626 +/- 0.1168 | 0.3294 | 78.40% | 0.2022 |
| `v4_to_v3_1` | `sup_random_forest_d8` | 0.6401 +/- 0.0655 | 0.2814 | 78.40% | 0.1565 |
| `v4_to_v3_1` | `sup_random_forest_d12` | 0.6785 +/- 0.1421 | 0.3259 | 77.60% | 0.1387 |
| `v4_to_v3_1` | `sup_xgboost_reg` | 0.5693 +/- 0.0369 | 0.2405 | 67.60% | 0.2641 |
| `v4_to_v3_1` | `sup_xgboost_deep` | 0.5497 +/- 0.0140 | 0.2133 | 68.00% | 0.2518 |
| `v4_to_v3_1` | `sup_hist_gradient_boosting` | 0.6106 +/- 0.0308 | 0.2626 | 73.60% | 0.1780 |
| `v4_to_v3_1` | `gnn_graphsage` | 0.7770 +/- 0.0014 | 0.4307 | 65.60% | 0.2278 |
| `v4_to_v3_1` | `gnn_gat` | 0.7326 +/- 0.1423 | 0.4127 | 68.00% | 0.2907 |
| `v4_to_v3_1` | `temporal_gru` | 0.7790 +/- 0.0467 | 0.5538 | 80.00% | 0.1436 |

## 4. Canonical Serving & Research Artifact Checksums

| Artifact Path | Exists | SHA-256 |
|---|---|---|
| `ml/models/champion_model.joblib` | `True` | `da4b56148e4b7ff62ad8a9f5e045cfcf9a35d8133f0423afecbe9ce53223e9bc` |
| `ml/models/champion_model_meta.json` | `True` | `d6aadfd935bcf91fc5842d70ecc610b21b2790e97bb2469f0522c032fab5934b` |
| `ml/models/isolation_forest.joblib` | `True` | `4f090ee9721c648cf246dc6a9f1c68f343049a13c9df3fb1f08128caa00064cc` |
| `ml/models/isolation_forest_meta.json` | `True` | `6a360662b08179d70024adf6efc8eef5755e0b7f3d043ca25731da716431d04c` |
| `ml/models/temporal_transformer.pt` | `True` | `0d90243b67eafce51fc1dc9375a92699409c6b9674d644afc2e40f78207bd6e0` |
| `ml/models/temporal_transformer_meta.json` | `True` | `525a205017986ae669273feca6e1d382a3a823528ef6d8a4d680aef104910255` |
| `ml/models/intelligence_v2_benchmark.json` | `True` | `adc366cb1e02631c8b0b01fda5d602c17546f125a6958fb8373c2aa09d44c551` |
| `ml/models/cross_generator_and_fusion_report.json` | `True` | `e7d7be91a19a68e2ce6d3593011485eb613958bb733f4ee5150eb9c586ffa77f` |
| `ml/models/external_real_world_validation.json` | `True` | `3de88d30bfcc55d75fd1910ffa87bc642c3eed439772bf835d6736088894d911` |
| `data/creditcard.csv` | `True` | `a949becdc43a8a4f16cf8eff14f375e3b24ed7f885e81cab843539943f6a168a` |
