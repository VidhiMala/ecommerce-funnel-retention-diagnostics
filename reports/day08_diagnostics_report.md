# Day 8 diagnostics: session-duration distribution shift (read-only)

**Validation: PASSED** (6/6 checks) · runtime 35.2s

Nothing was trained, tuned or refitted. The saved Day 8 model is only scored on **validation** rows. Test **features** are described for drift; test **labels** are never read.

Training 99th percentile of `sess_minutes` = 25,267.90 min; training median = 22.98 min. Times are UTC. Interpretation is written in `reports/day08_findings.md`.

## 1. Distribution of `sess_minutes` per set (minutes)

| set | carts | mean | zero_share_pct | p50 | p75 | p90 | p95 | p99 | p99.9 | max | share_over_60_min_pct | share_over_24_h_pct | share_over_7_d_pct | mean_without_top_1pct | top_1pct_share_of_total_minutes_pct | mean_log1p |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| train | 839,169 | 592.3652 | 1.3264 | 22.9833 | 52.7500 | 94.8667 | 155.3167 | 25,267.9000 | 58,986.4333 | 67,601.3167 | 20.9578 | 2.2446 | 1.6077 | 177.0630 | 70.4080 | 3.1607 |
| validation | 400,585 | 1,182.5878 | 1.4494 | 21.8500 | 51.0000 | 87.8500 | 135.0500 | 70,709.7167 | 103,602.8167 | 111,873.3833 | 19.6390 | 1.9519 | 1.5245 | 275.9291 | 76.9004 | 3.1078 |
| test | 406,711 | 1,967.9457 | 1.4585 | 22.9333 | 51.5833 | 90.9167 | 143.2583 | 120,326.4417 | 150,172.9500 | 155,936.1333 | 20.1327 | 2.0835 | 1.7371 | 582.9875 | 70.6721 | 3.1633 |

## 2. Where long values come from: time before vs after the cart

| set | carts_with_session | mean_sess_minutes | mean_minutes_start_to_cart | mean_minutes_cart_to_last | max_minutes_cart_to_last | share_started_over_24h_before_cart_pct | share_touching_2plus_utc_days_pct | share_touching_8plus_utc_days_pct | max_utc_days_touched | median_session_events_to_s |
|---|---|---|---|---|---|---|---|---|---|---|
| train | 838,743 | 592.6661 | 576.7871 | 15.8790 | 60.0000 | 2.2400 | 3.1736 | 0.4714 | 41 | 24.0000 |
| validation | 400,332 | 1,183.3352 | 1,167.7062 | 15.6290 | 60.0000 | 1.9499 | 2.8297 | 0.7711 | 63 | 23.0000 |
| test | 406,477 | 1,969.0786 | 1,953.1959 | 15.8827 | 60.0000 | 2.0710 | 3.1367 | 1.0953 | 90 | 23.0000 |

## 3. Drift of every numeric feature (PSI on the model's log1p scale; bins = training deciles)

| feature | bins | train_mean | validation_mean | psi_train_to_validation | test_mean | psi_train_to_test | reading |
|---|---|---|---|---|---|---|---|
| cart_price | 10 | 5.2493 | 5.2725 | 0.0152 | 5.3645 | 0.0220 | small (< 0.10) |
| prod_purchases_14d | 10 | 25.8885 | 38.6757 | 0.0084 | 24.2637 | 0.0200 | small (< 0.10) |
| prod_views_14d | 10 | 148.1220 | 231.1868 | 0.0061 | 183.1314 | 0.0119 | small (< 0.10) |
| prod_carts_14d | 10 | 110.3838 | 148.9136 | 0.0037 | 112.2048 | 0.0222 | small (< 0.10) |
| user_carts_14d | 10 | 45.5865 | 49.8745 | 0.0033 | 43.2064 | 0.0093 | small (< 0.10) |
| sess_carts | 10 | 27.7564 | 29.2949 | 0.0025 | 29.8550 | 0.0013 | small (< 0.10) |
| sess_minutes | 10 | 592.3652 | 1,182.5878 | 0.0023 | 1,967.9457 | 0.0008 | small (< 0.10) |
| user_sessions_14d | 7 | 6.3733 | 9.0870 | 0.0012 | 5.8100 | 0.0098 | small (< 0.10) |
| days_since_prev_session | 7 | 7.0616 | 7.1039 | 0.0009 | 7.4737 | 0.0128 | small (< 0.10) |
| user_removals_14d | 9 | 20.1637 | 22.7851 | 0.0007 | 21.1633 | 0.0051 | small (< 0.10) |
| user_removals_in_hour | 7 | 5.7936 | 6.3561 | 0.0004 | 6.4439 | 0.0008 | small (< 0.10) |
| sess_views | 9 | 8.7162 | 9.1638 | 0.0004 | 10.0943 | 0.0011 | small (< 0.10) |
| sess_distinct_viewed | 9 | 7.1505 | 7.3773 | 0.0003 | 7.9959 | 0.0010 | small (< 0.10) |
| user_purchasing_sessions_14d | 3 | 0.1982 | 0.2143 | 0.0003 | 0.1636 | 0.0049 | small (< 0.10) |
| user_revenue_14d | 3 | 12.0036 | 11.9339 | 0.0000 | 9.2120 | 0.0029 | small (< 0.10) |

## 4. Later-purchase rate by `sess_minutes` band (train, validation)

| split | band | carts | bought_later | later_purchase_rate_pct | share_of_set_carts_pct |
|---|---|---|---|---|---|
| train | 0 (no session or 1 event) | 11,131 | 1,142 | 10.2596 | 1.3264 |
| train | (0, 1] | 35,487 | 3,767 | 10.6152 | 4.2288 |
| train | (1, 10] | 189,228 | 19,211 | 10.1523 | 22.5495 |
| train | (10, 60] | 427,452 | 54,070 | 12.6494 | 50.9375 |
| train | (1 h, 24 h] | 157,035 | 27,976 | 17.8151 | 18.7132 |
| train | (24 h, 7 d] | 5,345 | 1,009 | 18.8775 | 0.6369 |
| train | > 7 d | 13,491 | 2,383 | 17.6636 | 1.6077 |
| validation | 0 (no session or 1 event) | 5,806 | 466 | 8.0262 | 1.4494 |
| validation | (0, 1] | 18,499 | 1,757 | 9.4978 | 4.6180 |
| validation | (1, 10] | 92,654 | 8,938 | 9.6466 | 23.1297 |
| validation | (10, 60] | 204,955 | 24,975 | 12.1856 | 51.1639 |
| validation | (1 h, 24 h] | 70,852 | 12,156 | 17.1569 | 17.6871 |
| validation | (24 h, 7 d] | 1,712 | 272 | 15.8879 | 0.4274 |
| validation | > 7 d | 6,107 | 850 | 13.9185 | 1.5245 |

## 5. Effect on the saved model (validation rows only)

| scenario | validation_pr_auc | change_vs_published |
|---|---|---|
| as published (validation) | 0.2768 | 0.0000 |
| sess_minutes capped at training p99 (25,267.9 min) | 0.2768 | -0.0000 |
| sess_minutes fixed at training median (23.0 min) | 0.2397 | -0.0371 |
| subset: rows <= training p99 (395,096 rows, base rate 12.31%) | 0.2770 |  |
| subset: rows > training p99 (5,489 rows, base rate 14.16%) | 0.2859 |  |

## 6. Mean prediction vs observed rate by band (validation; the calibrator was fitted on validation)

| band | carts | observed_rate_pct | mean_predicted_pct | predicted_minus_observed_pp |
|---|---|---|---|---|
| 0 (no session or 1 event) | 5,806 | 8.0262 | 9.7500 | 1.7238 |
| (0, 1] | 18,499 | 9.4978 | 10.6790 | 1.1812 |
| (1, 10] | 92,654 | 9.6466 | 10.3046 | 0.6580 |
| (10, 60] | 204,955 | 12.1856 | 12.4283 | 0.2427 |
| (1 h, 24 h] | 70,852 | 17.1569 | 17.4411 | 0.2842 |
| (24 h, 7 d] | 1,712 | 15.8879 | 17.5165 | 1.6287 |
| > 7 d | 6,107 | 13.9185 | 17.7401 | 3.8216 |

## Validations

| Check | Expected | Actual | Result |
|---|---|---|---|
| set sizes = published pm_split_summary (train/validation/test) | 839169/400585/406711 | 839169/400585/406711 | PASS |
| per-set feature means reproduce published feature_means.csv (max relative difference < 1e-9) | True | True | PASS |
| decomposition: sess_minutes = (cart - session start) + (last event <= s - cart) for every cart with a session | 0 | 0 | PASS |
| decomposition: the part after the cart is within [0, 60] minutes | 0 | 0 | PASS |
| carts without a session have sess_minutes = 0 | 0 | 0 | PASS |
| saved model reproduces the published validation PR-AUC of the selected setting (|diff| < 1e-6) | True | True | PASS |
