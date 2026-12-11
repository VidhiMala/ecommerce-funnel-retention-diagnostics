# Day 10: Power BI export

**Validation: PASS (57/57 checks).** Tables published to `powerbi/data/`, model files to `powerbi/model/`.

Inputs: the published CSVs in `reports/day04_kpis` … `reports/day09_recovery` only (no raw data, no Parquet). No metric is recalculated: values are copied as text; percentages become fractions by an exact decimal shift.

## Validations

| # | Validation | Result |
|---|---|---|
| 1 | dim_month: 4 months, contiguous Oct 2019 - Jan 2020 | PASS |
| 2 | dim_date: 123 contiguous UTC days | PASS |
| 3 | dim_price_band: bands 1-5 + no valid price | PASS |
| 4 | dim_rfm_segment: six segments | PASS |
| 5 | parameter tables: exactly one default each | PASS |
| 6 | default recovery rate = conservative scenario rate | PASS |
| 7 | every copied value equals its source CSV (text identical, or exact decimal shift for percentages) | PASS |
| 8 | values compared against the sources | PASS |
| 9 | every fact key exists in its dimension (20 relationships) | PASS |
| 10 | every sensitivity lever value is a slicer value | PASS |
| 11 | months add up to the Day 4 total: est_revenue | PASS |
| 12 | days add up to the Day 4 total: est_revenue | PASS |
| 13 | months add up to the Day 4 total: purchasing_sessions | PASS |
| 14 | days add up to the Day 4 total: purchasing_sessions | PASS |
| 15 | months add up to the Day 4 total: sessions | PASS |
| 16 | days add up to the Day 4 total: sessions | PASS |
| 17 | months add up to the Day 4 total: valid_purchase_events | PASS |
| 18 | days add up to the Day 4 total: valid_purchase_events | PASS |
| 19 | Day 5 purchasing sessions by session month add up to the total | PASS |
| 20 | Day 4 and Day 5 monthly sessions agree | PASS |
| 21 | Day 4 and Day 5 monthly visitors and buyers agree | PASS |
| 22 | months do NOT add up to distinct visitors (why Visitors is not a SUM) | PASS |
| 23 | f_abandon_month adds up to Day 6: eligible | PASS |
| 24 | f_abandon_month adds up to Day 6: converted_within_window | PASS |
| 25 | f_abandon_month adds up to Day 6: abandoned | PASS |
| 26 | f_abandon_month adds up to Day 6 value at risk | PASS |
| 27 | f_abandon_band adds up to Day 6: eligible | PASS |
| 28 | f_abandon_band adds up to Day 6: converted_within_window | PASS |
| 29 | f_abandon_band adds up to Day 6: abandoned | PASS |
| 30 | f_abandon_band adds up to Day 6 value at risk | PASS |
| 31 | f_brand adds up to Day 6: eligible | PASS |
| 32 | f_brand adds up to Day 6: converted_within_window | PASS |
| 33 | f_brand adds up to Day 6: abandoned | PASS |
| 34 | f_brand adds up to Day 6 value at risk | PASS |
| 35 | f_abandon_band removals add up to Day 6 | PASS |
| 36 | f_brand revenue adds up to the Day 4 total | PASS |
| 37 | f_rfm_segment adds up to buyers and revenue | PASS |
| 38 | f_rfm_rf_grid adds up to buyers and revenue | PASS |
| 39 | f_rfm_segment: Day 7 segment and profile buyers agree | PASS |
| 40 | f_rfm_band_mix adds up to observed revenue | PASS |
| 41 | cohorts: month +0 retains every cohort buyer; cohorts add up to buyers | PASS |
| 42 | recovery waterfall ends at the reminder candidates | PASS |
| 43 | f_recovery_base adds up to rc_totals (daily_bundle; counts and money exact) | PASS |
| 44 | f_recovery_base messages add up to rc_totals (daily_bundle; 6 decimals, as Day 9) | PASS |
| 45 | f_recovery_base adds up to rc_totals (per_cart; counts and money exact) | PASS |
| 46 | f_recovery_base messages add up to rc_totals (per_cart; 6 decimals, as Day 9) | PASS |
| 47 | deciles add up to the test set | PASS |
| 48 | Day 9 formulas from the exported base reproduce every scenario, band and grid value (relative 1e-9) | PASS |
| 49 | scenario tables complete: 2 policies x 3 scenarios; x 6 bands; 224 grid cells | PASS |
| 50 | Python mirror of the DAX measures passes all 96 reconciliation checks | PASS |
| 51 | reconciliation checks cover all five analytical pages | PASS |
| 52 | DAX: every measure / column / table reference resolves; brackets balance | PASS |
| 53 | Power Query: one query per exported table | PASS |
| 54 | headline metrics: unique ids, known kinds and periods | PASS |
| 55 | every hypothetical headline is labelled as such in its caveat | PASS |
| 56 | labels never call purchasing sessions orders (no 'order', 'AOV', 'estimated revenue') | PASS |
| 57 | no absolute paths or e-mail addresses in any output | PASS |

## Tables

| Table | Rows | Columns |
|---|---|---|
| `dim_month` | 4 | 4 |
| `dim_date` | 123 | 4 |
| `dim_price_band` | 6 | 7 |
| `dim_policy` | 2 | 5 |
| `dim_scenario` | 3 | 5 |
| `dim_rfm_segment` | 6 | 3 |
| `p_recovery_rate` | 8 | 5 |
| `p_cost` | 6 | 4 |
| `p_discount` | 3 | 4 |
| `p_margin` | 5 | 4 |
| `dim_period` | 5 | 4 |
| `headline_metrics` | 58 | 11 |
| `f_daily` | 123 | 5 |
| `f_month_kpi` | 4 | 33 |
| `f_brand` | 12 | 18 |
| `f_funnel_stage` | 9 | 9 |
| `f_band_funnel` | 5 | 14 |
| `f_abandon_month` | 4 | 12 |
| `f_abandon_band` | 6 | 17 |
| `f_delay_curve` | 12 | 6 |
| `f_cohort` | 10 | 10 |
| `f_repeat_window` | 4 | 9 |
| `f_rfm_segment` | 6 | 12 |
| `f_rfm_band_mix` | 30 | 5 |
| `f_rfm_rf_grid` | 20 | 7 |
| `f_recovery_flow` | 3 | 4 |
| `f_recovery_base` | 46 | 10 |
| `f_scenario` | 6 | 25 |
| `f_scenario_band` | 36 | 18 |
| `f_sensitivity` | 224 | 11 |
| `f_propensity_decile` | 10 | 12 |
| `_measures` | 1 | 1 |
| `pbi_checks` | 96 | 9 |

DAX measures: 139. Reconciliation checks: 96.
