-- =============================================================================
-- 10_revenue_leakage.sql
-- Business question: What is the value of abandoned carts, and where is it concentrated?
-- Approved decisions (2026-12-06, docs/metric_definitions.md §3c):
--   Scope: ABANDONED first carts only (status from sql/09: complete 14-day follow-up, no valid
--          purchase of the same product within 14 days). Censored carts are never included.
--   D6-3: each user x product pair counts once (merged duplicate copies are not units).
--   D6-4: primary value = price at the first cart (valid prices only, > 0);
--         sensitivity = the product's latest valid price in the data.
--   Abandoned pairs with a non-valid cart price are excluded from value and reported separately.
-- Leakage is value AT RISK, not recoverable revenue: no recovery rate is assumed here.
-- Abandoned carts that were bought after the window are shown separately (the window is strict).
-- Requires the internal tables of sql/09 (same connection).
-- =============================================================================

-- name: lk_summary
SELECT COUNT(*)                                                                           AS abandoned_pairs,
       COUNT(*) FILTER (WHERE cart_price_valid)                                           AS valued_pairs,
       ROUND(SUM(CAST(cart_price AS DECIMAL(18,2))) FILTER (WHERE cart_price_valid), 2)   AS leakage_at_cart_price,
       ROUND(SUM(CAST(last_valid_price AS DECIMAL(18,2))) FILTER (WHERE cart_price_valid), 2) AS leakage_at_latest_price,
       COUNT(*) FILTER (WHERE NOT cart_price_valid)                                       AS excluded_pairs_nonvalid_cart_price,
       COALESCE(ROUND(SUM(CAST(cart_price AS DECIMAL(18,2))) FILTER (WHERE NOT cart_price_valid), 2), 0) AS excluded_value_nonvalid_cart_price,
       COUNT(*) FILTER (WHERE bought_after_window AND cart_price_valid)                   AS valued_pairs_bought_after_window,
       COALESCE(ROUND(SUM(CAST(cart_price AS DECIMAL(18,2))) FILTER (WHERE bought_after_window AND cart_price_valid), 2), 0)
                                                                                          AS value_bought_after_window_at_cart_price,
       ROUND(AVG(cart_price) FILTER (WHERE cart_price_valid), 4)                          AS mean_value_per_valued_pair,
       (SELECT ROUND(SUM(CAST(cart_price AS DECIMAL(18,2))) FILTER (WHERE status = 'converted' AND cart_price_valid), 2)
        FROM q__ab_pairs)                                                                 AS converted_within_window_value_at_cart_price
FROM q__ab_pairs WHERE status = 'abandoned';

-- name: lk_by_price_band
SELECT price_band_order, price_band,
       COUNT(*) FILTER (WHERE cart_price_valid)                                           AS valued_pairs,
       ROUND(SUM(CAST(cart_price AS DECIMAL(18,2))) FILTER (WHERE cart_price_valid), 2)   AS leakage_at_cart_price,
       ROUND(100.0 * SUM(cart_price) FILTER (WHERE cart_price_valid)
             / SUM(SUM(cart_price) FILTER (WHERE cart_price_valid)) OVER (), 4)           AS share_of_leakage_pct,
       ROUND(SUM(CAST(last_valid_price AS DECIMAL(18,2))) FILTER (WHERE cart_price_valid), 2) AS leakage_at_latest_price
FROM q__ab_pairs WHERE status = 'abandoned' GROUP BY 1, 2 ORDER BY 1;

-- name: lk_by_category
SELECT category_order, category_segment,
       COUNT(*) FILTER (WHERE cart_price_valid)                                           AS valued_pairs,
       ROUND(SUM(CAST(cart_price AS DECIMAL(18,2))) FILTER (WHERE cart_price_valid), 2)   AS leakage_at_cart_price,
       ROUND(100.0 * SUM(cart_price) FILTER (WHERE cart_price_valid)
             / SUM(SUM(cart_price) FILTER (WHERE cart_price_valid)) OVER (), 4)           AS share_of_leakage_pct,
       ROUND(SUM(CAST(last_valid_price AS DECIMAL(18,2))) FILTER (WHERE cart_price_valid), 2) AS leakage_at_latest_price
FROM q__ab_pairs WHERE status = 'abandoned' GROUP BY 1, 2 ORDER BY 1;

-- name: lk_by_brand
SELECT brand_order, brand_segment,
       COUNT(*) FILTER (WHERE cart_price_valid)                                           AS valued_pairs,
       ROUND(SUM(CAST(cart_price AS DECIMAL(18,2))) FILTER (WHERE cart_price_valid), 2)   AS leakage_at_cart_price,
       ROUND(100.0 * SUM(cart_price) FILTER (WHERE cart_price_valid)
             / SUM(SUM(cart_price) FILTER (WHERE cart_price_valid)) OVER (), 4)           AS share_of_leakage_pct,
       ROUND(SUM(CAST(last_valid_price AS DECIMAL(18,2))) FILTER (WHERE cart_price_valid), 2) AS leakage_at_latest_price
FROM q__ab_pairs WHERE status = 'abandoned' GROUP BY 1, 2 ORDER BY 1;

-- name: lk_by_month
SELECT cart_month_utc,
       COUNT(*) FILTER (WHERE cart_price_valid)                                           AS valued_pairs,
       ROUND(SUM(CAST(cart_price AS DECIMAL(18,2))) FILTER (WHERE cart_price_valid), 2)   AS leakage_at_cart_price,
       ROUND(SUM(CAST(last_valid_price AS DECIMAL(18,2))) FILTER (WHERE cart_price_valid), 2) AS leakage_at_latest_price
FROM q__ab_pairs WHERE status = 'abandoned' GROUP BY 1 ORDER BY 1;
