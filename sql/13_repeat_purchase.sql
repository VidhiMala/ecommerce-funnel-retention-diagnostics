-- =============================================================================
-- 13_repeat_purchase.sql
-- Business question: How many first-time (first-observed) buyers come back, and how quickly?
-- Approved decisions (2026-12-06, docs/metric_definitions.md §3d):
--   Purchase occasion = purchasing session (A2: session_key with >= 1 valid purchase); its time is
--   the session's first valid purchase.
--   Repeat = a second occasion STRICTLY AFTER the first (an occasion at the same second is not a
--   repeat; such buyers are reported). Computed two independent ways (join + MIN, ASOF).
--   D7-3 censoring-aware grid: for each window N, only buyers with >= N days of data after their
--   first occasion are counted. No headline window is chosen here.
-- Requires the internal tables of sql/12 (same connection).
-- =============================================================================

-- name: _rt_occasions
SELECT user_id, session_key, MIN(event_time) AS occasion_utc,
       SUM(CAST(price AS DECIMAL(18,2)))     AS occasion_value
FROM events WHERE event_type = 'purchase' AND is_valid_price AND has_session
GROUP BY 1, 2;

-- name: _rt_first_occasion
SELECT user_id, MIN(occasion_utc) AS first_utc, COUNT(*) AS occasions FROM q__rt_occasions GROUP BY 1;

-- name: _rt_second_join
-- Method A: every later occasion, keep the earliest.
SELECT f.user_id, MIN(o.occasion_utc) FILTER (WHERE o.occasion_utc > f.first_utc) AS second_utc
FROM q__rt_first_occasion f JOIN q__rt_occasions o USING (user_id) GROUP BY 1;

-- name: _rt_second_asof
-- Method B (independent): ASOF join to the next occasion strictly after the first.
SELECT f.user_id, o.occasion_utc AS second_utc
FROM q__rt_first_occasion f
ASOF LEFT JOIN q__rt_occasions o ON f.user_id = o.user_id AND o.occasion_utc > f.first_utc;

-- name: _rt_repeat
SELECT f.user_id, f.first_utc, f.occasions, a.second_utc,
       date_diff('second', f.first_utc, a.second_utc)                          AS delay_s,
       date_diff('second', f.first_utc, (SELECT data_end_utc FROM q__rt_params)) AS followup_s
FROM q__rt_first_occasion f JOIN q__rt_second_asof a USING (user_id);

-- name: repeat_summary
SELECT COUNT(*)                                                      AS buyers_with_purchasing_session,
       COUNT(*) FILTER (WHERE occasions >= 2)                        AS buyers_with_2plus_occasions,
       COUNT(*) FILTER (WHERE second_utc IS NOT NULL)                AS repeated_by_data_end,
       COUNT(*) FILTER (WHERE occasions >= 2 AND second_utc IS NULL) AS second_occasion_same_second_only,
       ROUND(100.0 * COUNT(*) FILTER (WHERE second_utc IS NOT NULL) / COUNT(*), 4) AS repeated_by_data_end_pct,
       ROUND(quantile_cont(delay_s, 0.25) / 86400.0, 3)              AS p25_days_to_second,
       ROUND(quantile_cont(delay_s, 0.50) / 86400.0, 3)              AS p50_days_to_second,
       ROUND(quantile_cont(delay_s, 0.75) / 86400.0, 3)              AS p75_days_to_second,
       ROUND(quantile_cont(delay_s, 0.90) / 86400.0, 3)              AS p90_days_to_second
FROM q__rt_repeat;

-- name: repeat_window_grid
-- Censoring-aware: eligible = >= N days observed after the first occasion. Repeat within N days
-- is inclusive (exactly N days counts). Each row uses its own eligible set.
WITH w AS (SELECT * FROM (VALUES (1, 7), (2, 14), (3, 30), (4, 60)) t(window_order, window_days))
SELECT w.window_order, w.window_days,
       COUNT(*) FILTER (WHERE r.followup_s >= w.window_days * 86400)                                  AS eligible_buyers,
       COUNT(*) FILTER (WHERE r.followup_s >= w.window_days * 86400 AND r.delay_s <= w.window_days * 86400) AS repeated_within,
       ROUND(100.0 * COUNT(*) FILTER (WHERE r.followup_s >= w.window_days * 86400 AND r.delay_s <= w.window_days * 86400)
             / NULLIF(COUNT(*) FILTER (WHERE r.followup_s >= w.window_days * 86400), 0), 4)          AS repeat_rate_pct,
       COUNT(*) FILTER (WHERE r.followup_s < w.window_days * 86400)                                   AS censored_not_counted
FROM w, q__rt_repeat r GROUP BY 1, 2 ORDER BY 1;
