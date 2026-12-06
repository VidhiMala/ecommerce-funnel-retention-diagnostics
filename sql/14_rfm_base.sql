-- =============================================================================
-- 14_rfm_base.sql
-- Business question: For each buyer, how recently, how often and how much did they buy?
-- Approved decisions (2026-12-06, docs/metric_definitions.md §3d):
--   Recency   = whole UTC calendar days from the buyer's last valid purchase to the last day of data.
--   Frequency = purchasing sessions (A2) in the observed period (Oct 2019 - Jan 2020 only).
--   Monetary  = estimated purchase revenue (A1: sum of valid purchase prices, one unit per row).
--   One row per buyer (D7-1). Requires sql/12-13 internal tables (same connection).
-- =============================================================================

-- name: _rfm_base
WITH v AS (
    SELECT user_id, MAX(event_time) AS last_purchase_utc, SUM(CAST(price AS DECIMAL(18,2))) AS monetary
    FROM events WHERE event_type = 'purchase' AND is_valid_price GROUP BY 1
)
SELECT c.user_id, c.cohort_month, v.last_purchase_utc,
       date_diff('day', CAST(v.last_purchase_utc AS DATE), CAST(p.data_end_utc AS DATE)) AS recency_days,
       CAST(COALESCE(f.occasions, 0) AS INTEGER)                                         AS frequency,
       v.monetary
FROM q__rt_cohorts c JOIN v USING (user_id)
LEFT JOIN q__rt_first_occasion f USING (user_id), q__rt_params p;

-- name: rfm_base_summary
SELECT COUNT(*)                                        AS buyers,
       SUM(frequency)                                  AS purchasing_sessions,
       SUM(monetary)                                   AS revenue,
       ROUND(AVG(frequency), 4)                        AS mean_frequency,
       quantile_cont(recency_days, 0.25)               AS p25_recency_days,
       quantile_cont(recency_days, 0.50)               AS p50_recency_days,
       quantile_cont(recency_days, 0.75)               AS p75_recency_days,
       ROUND(quantile_cont(monetary, 0.25), 2)         AS p25_monetary,
       ROUND(quantile_cont(monetary, 0.50), 2)         AS p50_monetary,
       ROUND(quantile_cont(monetary, 0.75), 2)         AS p75_monetary,
       ROUND(quantile_cont(monetary, 0.90), 2)         AS p90_monetary
FROM q__rfm_base;

-- name: rfm_frequency_distribution
SELECT LEAST(frequency, 4)                                         AS f_score,
       CASE WHEN frequency >= 4 THEN '4+' ELSE CAST(frequency AS VARCHAR) END AS purchasing_sessions,
       COUNT(*)                                                    AS buyers,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 4)          AS share_of_buyers_pct,
       SUM(monetary)                                               AS revenue,
       ROUND(100.0 * SUM(monetary) / SUM(SUM(monetary)) OVER (), 4) AS share_of_revenue_pct
FROM q__rfm_base GROUP BY 1, 2 ORDER BY 1;
