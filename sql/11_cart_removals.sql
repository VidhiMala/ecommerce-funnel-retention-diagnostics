-- =============================================================================
-- 11_cart_removals.sql  (upgrade 1A, approved as the priority differentiating analysis, D6-5)
-- Business question: How often do shoppers remove a carted product, how quickly, and does a
--   removal mean the sale is lost?
-- Scope: ELIGIBLE first carts (complete 14-day follow-up, from sql/09). A removal counts if the same
--   user removes the same product AT or AFTER the first cart and within the same 14 days.
--   Merged duplicate removal copies are not units (D6-3): a pair is removed or not.
-- Conversion = the sql/09 rule (valid purchase of the same product strictly after the first cart,
--   within 14 days). "bought after removal" = that purchase happened after the first removal.
-- Requires the internal tables of sql/09 (same connection).
-- =============================================================================

-- name: rm_summary
SELECT COUNT(*)                                                                          AS eligible,
       COUNT(*) FILTER (WHERE removed_in_window)                                         AS removed,
       ROUND(100.0 * COUNT(*) FILTER (WHERE removed_in_window) / COUNT(*), 4)            AS removal_rate_pct,
       COUNT(*) FILTER (WHERE removed_in_window AND status = 'converted')                AS removed_converted,
       COUNT(*) FILTER (WHERE removed_in_window AND status = 'abandoned')                AS removed_abandoned,
       COUNT(*) FILTER (WHERE NOT removed_in_window AND status = 'converted')            AS not_removed_converted,
       COUNT(*) FILTER (WHERE NOT removed_in_window AND status = 'abandoned')            AS not_removed_abandoned,
       ROUND(100.0 * COUNT(*) FILTER (WHERE removed_in_window AND status = 'converted')
             / NULLIF(COUNT(*) FILTER (WHERE removed_in_window), 0), 4)                  AS conversion_if_removed_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE NOT removed_in_window AND status = 'converted')
             / NULLIF(COUNT(*) FILTER (WHERE NOT removed_in_window), 0), 4)              AS conversion_if_not_removed_pct,
       COUNT(*) FILTER (WHERE removed_in_window AND status = 'converted'
                          AND next_purchase_utc > first_removal_utc)                     AS removed_then_bought_after_removal
FROM q__ab_pairs WHERE eligible;

-- name: rm_purchase_order
-- TEMPORAL ORDER inside the "removed" pairs (added after the Day 6 real-data review, 2026-12-06).
-- removed_converted in rm_summary counts removal and purchase in EITHER order within the window, so it
-- mixes two different situations:
--   bought AFTER the first removal   -> the shopper removed the product and came back to buy it
--   bought BEFORE / in the SAME SECOND as the first removal -> the removal came after (or with) the
--                                       conversion; it can't have preceded the decision to buy
-- conversion_after_removal_pct is the temporally valid rate: among pairs whose first removal came
-- BEFORE any purchase (removed and abandoned, or bought strictly after the removal), the share bought.
-- Descriptive only: removal is not randomised, so this is an association, not an effect of removal.
SELECT COUNT(*)                                                                               AS removed,
       COUNT(*) FILTER (WHERE status = 'converted')                                           AS removed_converted,
       COUNT(*) FILTER (WHERE status = 'converted' AND next_purchase_utc > first_removal_utc)  AS bought_after_first_removal,
       COUNT(*) FILTER (WHERE status = 'converted' AND next_purchase_utc = first_removal_utc)  AS bought_same_second_as_first_removal,
       COUNT(*) FILTER (WHERE status = 'converted' AND next_purchase_utc < first_removal_utc)  AS bought_before_first_removal,
       COUNT(*) FILTER (WHERE status = 'abandoned')                                           AS removed_abandoned,
       COUNT(*) FILTER (WHERE status = 'abandoned'
                           OR (status = 'converted' AND next_purchase_utc > first_removal_utc)) AS removed_before_any_purchase,
       ROUND(100.0 * COUNT(*) FILTER (WHERE status = 'converted' AND next_purchase_utc > first_removal_utc)
             / NULLIF(COUNT(*) FILTER (WHERE status = 'abandoned'
                           OR (status = 'converted' AND next_purchase_utc > first_removal_utc)), 0), 4)
                                                                                              AS conversion_after_removal_pct
FROM q__ab_pairs WHERE eligible AND removed_in_window;

-- name: rm_timing
-- Time from the first cart to the first removal (removed pairs): when an intervention could still act.
SELECT COUNT(*)                                                   AS removed,
       ROUND(quantile_cont(removal_delay_s, 0.25) / 60.0, 3)      AS p25_minutes,
       ROUND(quantile_cont(removal_delay_s, 0.50) / 60.0, 3)      AS p50_minutes,
       ROUND(quantile_cont(removal_delay_s, 0.75) / 60.0, 3)      AS p75_minutes,
       ROUND(quantile_cont(removal_delay_s, 0.90) / 60.0, 3)      AS p90_minutes,
       COUNT(*) FILTER (WHERE removal_delay_s = 0)                 AS same_second_as_cart
FROM q__ab_pairs WHERE eligible AND removed_in_window;

-- name: rm_by_price_band
SELECT price_band_order, price_band, COUNT(*) AS eligible,
       COUNT(*) FILTER (WHERE removed_in_window)                                         AS removed,
       ROUND(100.0 * COUNT(*) FILTER (WHERE removed_in_window) / COUNT(*), 4)            AS removal_rate_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE removed_in_window AND status = 'converted')
             / NULLIF(COUNT(*) FILTER (WHERE removed_in_window), 0), 4)                  AS conversion_if_removed_pct
FROM q__ab_pairs WHERE eligible GROUP BY 1, 2 ORDER BY 1;

-- name: rm_by_category
SELECT category_order, category_segment, COUNT(*) AS eligible,
       COUNT(*) FILTER (WHERE removed_in_window)                                         AS removed,
       ROUND(100.0 * COUNT(*) FILTER (WHERE removed_in_window) / COUNT(*), 4)            AS removal_rate_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE removed_in_window AND status = 'converted')
             / NULLIF(COUNT(*) FILTER (WHERE removed_in_window), 0), 4)                  AS conversion_if_removed_pct
FROM q__ab_pairs WHERE eligible GROUP BY 1, 2 ORDER BY 1;

-- name: rm_by_brand
SELECT brand_order, brand_segment, COUNT(*) AS eligible,
       COUNT(*) FILTER (WHERE removed_in_window)                                         AS removed,
       ROUND(100.0 * COUNT(*) FILTER (WHERE removed_in_window) / COUNT(*), 4)            AS removal_rate_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE removed_in_window AND status = 'converted')
             / NULLIF(COUNT(*) FILTER (WHERE removed_in_window), 0), 4)                  AS conversion_if_removed_pct
FROM q__ab_pairs WHERE eligible GROUP BY 1, 2 ORDER BY 1;

-- name: _ab_user_index
SELECT user_id, CAST(ROW_NUMBER() OVER (ORDER BY user_id) - 1 AS BIGINT) AS u_pos
FROM (SELECT DISTINCT user_id FROM q__ab_pairs WHERE eligible);

-- name: _ab_user_counts
-- Bootstrap bases per user (eligible pairs only).
SELECT i.u_pos,
       COUNT(*)                                                                AS elig,
       COUNT(*) FILTER (WHERE status = 'abandoned')                           AS aband,
       COUNT(*) FILTER (WHERE removed_in_window)                               AS rem,
       COUNT(*) FILTER (WHERE removed_in_window AND status = 'converted')     AS rem_conv,
       COUNT(*) FILTER (WHERE NOT removed_in_window)                           AS norem,
       COUNT(*) FILTER (WHERE NOT removed_in_window AND status = 'converted') AS norem_conv,
       COUNT(*) FILTER (WHERE removed_in_window AND (status = 'abandoned'
                            OR (status = 'converted' AND next_purchase_utc > first_removal_utc))) AS rem_first,
       COUNT(*) FILTER (WHERE removed_in_window AND status = 'converted'
                            AND next_purchase_utc > first_removal_utc)                     AS rem_first_conv
FROM q__ab_pairs p JOIN q__ab_user_index i USING (user_id)
WHERE p.eligible GROUP BY i.u_pos;

-- name: _ab_user_segment_counts
-- Per user x segment, for each family (segments partition the pairs, so "others" = total - segment).
SELECT i.u_pos, 'category' AS family, category_order AS seg_order, category_segment AS segment,
       COUNT(*) AS elig, COUNT(*) FILTER (WHERE status = 'abandoned') AS aband, COUNT(*) FILTER (WHERE removed_in_window) AS rem
FROM q__ab_pairs p JOIN q__ab_user_index i USING (user_id) WHERE p.eligible GROUP BY ALL
UNION ALL
SELECT i.u_pos, 'brand', brand_order, brand_segment,
       COUNT(*), COUNT(*) FILTER (WHERE status = 'abandoned'), COUNT(*) FILTER (WHERE removed_in_window)
FROM q__ab_pairs p JOIN q__ab_user_index i USING (user_id) WHERE p.eligible GROUP BY ALL
UNION ALL
SELECT i.u_pos, 'price_band', price_band_order, price_band,
       COUNT(*), COUNT(*) FILTER (WHERE status = 'abandoned'), COUNT(*) FILTER (WHERE removed_in_window)
FROM q__ab_pairs p JOIN q__ab_user_index i USING (user_id) WHERE p.eligible GROUP BY ALL;

-- name: _ab_user_month_counts
SELECT i.u_pos, cart_month_utc, COUNT(*) AS elig, COUNT(*) FILTER (WHERE status = 'abandoned') AS aband
FROM q__ab_pairs p JOIN q__ab_user_index i USING (user_id) WHERE p.eligible GROUP BY ALL;
