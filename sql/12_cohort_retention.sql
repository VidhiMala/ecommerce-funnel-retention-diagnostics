-- =============================================================================
-- 12_cohort_retention.sql
-- Business question: After a customer's first purchase, do they buy again in later months?
-- Approved decisions (2026-12-06, docs/metric_definitions.md §3d):
--   D7-1 customer (buyer) = user_id with >= 1 VALID purchase (price > 0), as Day 4 `buyers`.
--   D7-2 cohort = UTC month of the FIRST OBSERVED valid purchase ("first-observed purchase cohort").
--        The data start on 2019-10-01, so the October cohort also contains customers who bought
--        before October (left-censoring). This is a stated limitation, not corrected.
--   Retention cell = cohort buyers with >= 1 valid purchase in calendar month (cohort + offset).
--   Right-censoring: only cells whose calendar month is inside the data are produced (a triangle).
-- Tables starting with "_" are internal (shared with sql/13-16).
-- =============================================================================

-- name: _rt_params
SELECT MAX(event_time) AS data_end_utc, strftime(MAX(event_time), '%Y-%m') AS last_month_utc FROM events;

-- name: _rt_buyer_months
SELECT DISTINCT user_id, strftime(event_time, '%Y-%m') AS month_utc
FROM events WHERE event_type = 'purchase' AND is_valid_price;

-- name: _rt_cohorts
SELECT user_id, MIN(month_utc) AS cohort_month FROM q__rt_buyer_months GROUP BY 1;

-- name: _rt_grid
-- Every (cohort, offset) whose calendar month is observed.
SELECT c.cohort_month, CAST(o.month_offset AS INTEGER) AS month_offset,
       strftime(CAST(c.cohort_month || '-01' AS DATE) + to_months(CAST(o.month_offset AS INTEGER)), '%Y-%m') AS calendar_month
FROM (SELECT DISTINCT cohort_month FROM q__rt_cohorts) c, range(0, 24) o(month_offset), q__rt_params p
WHERE CAST(c.cohort_month || '-01' AS DATE) + to_months(CAST(o.month_offset AS INTEGER))
      <= CAST(p.last_month_utc || '-01' AS DATE);

-- name: _rt_retention_check
-- Method B (independent of _rt_buyer_months / _rt_cohorts): per-user month lists straight from events.
WITH m AS (
    SELECT user_id, list(DISTINCT strftime(event_time, '%Y-%m')) AS months
    FROM events WHERE event_type = 'purchase' AND is_valid_price GROUP BY 1
)
SELECT g.cohort_month, g.month_offset,
       COUNT(m.user_id) FILTER (WHERE list_contains(m.months, g.calendar_month)) AS retained_buyers
FROM q__rt_grid g LEFT JOIN m ON list_min(m.months) = g.cohort_month
GROUP BY 1, 2;

-- name: cohort_sizes
SELECT c.cohort_month,
       COUNT(*)                                                       AS cohort_buyers,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 4)             AS share_of_buyers_pct,
       (SELECT MAX(month_offset) FROM q__rt_grid g WHERE g.cohort_month = c.cohort_month) AS months_observed_after_first
FROM q__rt_cohorts c GROUP BY 1 ORDER BY 1;

-- name: cohort_retention
-- Method A: join of cohorts to buyer-months. Long format (one row per observed cell).
WITH cells AS (
    SELECT c.cohort_month, b.month_utc AS calendar_month, COUNT(*) AS retained_buyers
    FROM q__rt_cohorts c JOIN q__rt_buyer_months b USING (user_id) GROUP BY 1, 2
),
sizes AS (SELECT cohort_month, COUNT(*) AS cohort_buyers FROM q__rt_cohorts GROUP BY 1)
SELECT g.cohort_month, g.month_offset, g.calendar_month, s.cohort_buyers,
       COALESCE(x.retained_buyers, 0)                                     AS retained_buyers,
       ROUND(100.0 * COALESCE(x.retained_buyers, 0) / s.cohort_buyers, 4) AS retention_pct
FROM q__rt_grid g JOIN sizes s USING (cohort_month)
LEFT JOIN cells x ON x.cohort_month = g.cohort_month AND x.calendar_month = g.calendar_month
ORDER BY 1, 2;

-- name: cohort_active_buyers_by_month
-- Buyers active in each calendar month, split into new (first observed purchase that month) and
-- returning. active_buyers equals Day 4 monthly `buyers`.
SELECT calendar_month,
       SUM(retained_buyers)                                     AS active_buyers,
       SUM(retained_buyers) FILTER (WHERE month_offset = 0)     AS new_buyers,
       COALESCE(SUM(retained_buyers) FILTER (WHERE month_offset > 0), 0) AS returning_buyers,
       ROUND(100.0 * COALESCE(SUM(retained_buyers) FILTER (WHERE month_offset > 0), 0) / SUM(retained_buyers), 4)
                                                                AS returning_share_pct
FROM q_cohort_retention GROUP BY 1 ORDER BY 1;
