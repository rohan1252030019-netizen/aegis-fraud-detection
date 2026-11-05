# Train-Window Refit Comparison (Phase 2.1d)

Generated: 2026-11-05 18:57:27 UTC  
Seed: `20260201`  
Train data SHA-256: `0e79ffa4fed2cdf61f43a597d0d6f2f20fea7cca7b05b5570fb3a5bbf5064277`  
Git commit: `dc154f5b4d2dc0f17bd9017833bc3b22672def62`  
Candidate directory: `C:\Users\ADMIN\Documents\EDI PROJECT\aegis\ml\models\candidates\v3_train_refit`

> Validation-only comparison. Nothing here is a test-window result, and no
> candidate was promoted. Promotion is a separate explicit operator action.

## Behavioural model

| Model | Validation AP | P@R50 | R@P90 | 1% budget precision (alerts; Wilson) |
| :--- | ---: | ---: | ---: | ---: |
| Deployed | 0.5517 | 0.6514 (n=175) | 0.0307 (n=7) | 0.7778 (n=9; 0.453-0.937) |
| Train-window refit | 0.4901 | 0.5205 (n=219) | n/a | 0.0000 (n=9; 0.000-0.299) |

Behavioural AP delta (refit minus deployed): -0.061599

## Fusion

| Model | Validation AP | P@R50 | R@P90 | 1% budget precision (alerts; Wilson) |
| :--- | ---: | ---: | ---: | ---: |
| Deployed | 0.8852 | 1.0000 (n=114) | 0.7719 (n=192) | 1.0000 (n=9; 0.701-1.000) |
| Train-window refit | 0.8816 | 1.0000 (n=114) | 0.7719 (n=191) | 1.0000 (n=9; 0.701-1.000) |

Fusion AP delta (refit minus deployed): -0.003586

## Registry entry

* Behavioural artifact: `C:\Users\ADMIN\Documents\EDI PROJECT\aegis\ml\models\candidates\v3_train_refit\isolation_forest.joblib`
* Behavioural SHA-256: `9f82d842a88cd72c776c8f5062cd6e2ab3dbbdae689ff519e7af2618bfb925c8`
* Fusion spec: `C:\Users\ADMIN\Documents\EDI PROJECT\aegis\ml\models\candidates\v3_train_refit\fusion_spec.json`
* Fusion spec SHA-256: `370f6c0e22233ddbadf9bf581e575e2a67dc61d8b2963ad1a02ff8ab51c8db3a`
* Meta: `C:\Users\ADMIN\Documents\EDI PROJECT\aegis\ml\models\candidates\v3_train_refit\retrain_meta.json`
* Meta SHA-256 (sidecar): `a1f2d0a7174538a61cd2051eab6a95d5352131029366c87aafe21f9806ff8c9c`

**Promotion status:** `not promoted`.
