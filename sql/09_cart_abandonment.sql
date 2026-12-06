-- =============================================================================
-- 09_cart_abandonment.sql
-- Business question: Of the products shoppers put in their cart, how many are abandoned,
--   where does abandonment concentrate, and how quickly do converting carts convert?
-- Approved decisions (2026-12-06, docs/metric_definitions.md §3c):
--   D6-1 unit = FIRST cart of each user x product (unit B).
--   D6-2 window = 14 days. Only carts with a COMPLETE 14-day follow-up before the last event in the
--        data are classified; all others are "censored" and are NEVER counted as abandoned.
--   Conversion = a VALID purchase (price > 0) of the same user and product STRICTLY AFTER the first
--        cart, within 14 days (inclusive). Earlier and same-second purchases never count.
--   D6-3 merged duplicate copies are not units (each user x product pair counts once).
--   D6-6 segments partition the carted pairs (each pair has exactly one category, brand and price
--        band), so segment comparisons are pair vs pair, not session "touched vs rest".
-- Segments follow the Day 4/5 rules: top 10 categories / brands by estimated revenue, 'other',
--   'unknown' brand; price bands = product median positive price, quintiles across products.
-- Tables starting with "_" are internal (shared with sql/10 and sql/11).
-- =============================================================================

-- name: _ab_params
SELECT 14 AS window_days, 14 * 86400 AS window_s;

-- name: _ab_period
SELECT MAX(event_time) AS data_end_utc FROM events;

-- name: _ab_purchases
SELECT user_id, product_id, event_time, price FROM events WHERE event_type = 'purchase' AND is_valid_price;

-- name: _ab_first_carts
-- Unit B. Tie-break identical to sql/m06 (time, session NULLS FIRST, price).
SELECT * EXCLUDE (rn) FROM (
    SELECT user_id, product_id, event_time AS cart_utc, price AS cart_price, is_valid_price AS cart_price_valid,
           category_id, brand, session_key,
           ROW_NUMBER() OVER (PARTITION BY user_id, product_id
                              ORDER BY event_time, session_key NULLS FIRST, price) AS rn,
           COUNT(*) OVER (PARTITION BY user_id, product_id) AS cart_events_for_pair
    FROM events WHERE event_type = 'cart'
) WHERE rn = 1;

-- name: _ab_match_asof
-- Method A: earliest valid purchase of the same user and product strictly after the first cart.
SELECT f.user_id, f.product_id, p.event_time AS next_purchase_utc, p.price AS purchase_price
FROM q__ab_first_carts f
ASOF LEFT JOIN q__ab_purchases p
  ON f.user_id = p.user_id AND f.product_id = p.product_id AND p.event_time > f.cart_utc;

-- name: _ab_match_join
-- Method B (independent): join every later purchase, keep the earliest.
SELECT f.user_id, f.product_id, MIN(p.event_time) AS next_purchase_utc
FROM q__ab_first_carts f
LEFT JOIN q__ab_purchases p
  ON f.user_id = p.user_id AND f.product_id = p.product_id AND p.event_time > f.cart_utc
GROUP BY 1, 2;

-- name: _ab_first_removal
-- Earliest removal of the same user x product AT or AFTER the first cart (copies ignored: D6-3).
SELECT f.user_id, f.product_id, r.event_time AS first_removal_utc
FROM q__ab_first_carts f
ASOF LEFT JOIN (SELECT user_id, product_id, event_time FROM events WHERE event_type = 'remove_from_cart') r
  ON f.user_id = r.user_id AND f.product_id = r.product_id AND r.event_time >= f.cart_utc;

-- name: _ab_category_map
WITH rev AS (
    SELECT category_id, SUM(CAST(price AS DECIMAL(18,2))) FILTER (WHERE event_type = 'purchase' AND is_valid_price) AS r
    FROM events GROUP BY category_id
),
ranked AS (SELECT category_id, ROW_NUMBER() OVER (ORDER BY r DESC, category_id) AS rnk FROM rev WHERE r > 0)
SELECT rev.category_id,
       CASE WHEN ranked.rnk <= 10 THEN CAST(rev.category_id AS VARCHAR) ELSE 'other' END AS segment,
       CASE WHEN ranked.rnk <= 10 THEN ranked.rnk ELSE 11 END                              AS segment_order
FROM rev LEFT JOIN ranked USING (category_id);

-- name: _ab_brand_map
WITH rev AS (
    SELECT brand, SUM(CAST(price AS DECIMAL(18,2))) FILTER (WHERE event_type = 'purchase' AND is_valid_price) AS r
    FROM events WHERE brand IS NOT NULL GROUP BY brand
),
ranked AS (SELECT brand, ROW_NUMBER() OVER (ORDER BY r DESC, brand) AS rnk FROM rev WHERE r > 0)
SELECT rev.brand AS brand_key,
       CASE WHEN ranked.rnk <= 10 THEN rev.brand ELSE 'other' END   AS segment,
       CASE WHEN ranked.rnk <= 10 THEN ranked.rnk ELSE 11 END       AS segment_order
FROM rev LEFT JOIN ranked USING (brand)
UNION ALL SELECT NULL, 'unknown', 12;

-- name: _ab_product_band
-- Same rule as sql/08 (Day 5): median positive price per product, quintiles across products.
WITH pp AS (SELECT product_id, median(price) FILTER (WHERE price > 0) AS median_price FROM events GROUP BY product_id),
b AS (SELECT quantile_cont(median_price, [0.2, 0.4, 0.6, 0.8]) AS b FROM pp WHERE median_price IS NOT NULL)
SELECT pp.product_id, pp.median_price,
       CASE WHEN pp.median_price IS NULL THEN NULL
            WHEN pp.median_price <= b.b[1] THEN 1 WHEN pp.median_price <= b.b[2] THEN 2
            WHEN pp.median_price <= b.b[3] THEN 3 WHEN pp.median_price <= b.b[4] THEN 4 ELSE 5 END AS band
FROM pp, b;

-- name: _ab_pairs
-- One row per first cart (user x product) with its outcome, status and segments.
WITH last_price AS (
    SELECT product_id, arg_max(price, event_time) AS last_valid_price FROM events WHERE is_valid_price GROUP BY 1
),
x AS (
    SELECT f.user_id, f.product_id, f.cart_utc, strftime(f.cart_utc, '%Y-%m') AS cart_month_utc,
           f.cart_price, f.cart_price_valid, f.cart_events_for_pair, lp.last_valid_price,
           m.next_purchase_utc, m.purchase_price,
           date_diff('second', f.cart_utc, m.next_purchase_utc)                       AS delay_s,
           date_diff('second', f.cart_utc, (SELECT data_end_utc FROM q__ab_period))   AS followup_s,
           r.first_removal_utc,
           date_diff('second', f.cart_utc, r.first_removal_utc)                       AS removal_delay_s,
           cm.segment AS category_segment, cm.segment_order AS category_order,
           bm.segment AS brand_segment, bm.segment_order AS brand_order,
           COALESCE('band_' || pb.band, 'no valid price') AS price_band, COALESCE(pb.band, 6) AS price_band_order
    FROM q__ab_first_carts f
    JOIN q__ab_match_asof m USING (user_id, product_id)
    JOIN q__ab_first_removal r USING (user_id, product_id)
    LEFT JOIN last_price lp USING (product_id)
    JOIN q__ab_category_map cm ON cm.category_id = f.category_id
    JOIN q__ab_brand_map bm ON f.brand IS NOT DISTINCT FROM bm.brand_key
    JOIN q__ab_product_band pb ON pb.product_id = f.product_id
)
SELECT x.*,
       x.followup_s >= p.window_s                                                       AS eligible,
       CASE WHEN x.followup_s < p.window_s THEN 'censored'
            WHEN x.delay_s IS NOT NULL AND x.delay_s <= p.window_s THEN 'converted'
            ELSE 'abandoned' END                                                         AS status,
       x.followup_s >= p.window_s AND COALESCE(x.delay_s > p.window_s, FALSE)           AS bought_after_window,
       x.followup_s >= p.window_s AND x.removal_delay_s IS NOT NULL
           AND x.removal_delay_s <= p.window_s                                           AS removed_in_window
FROM x, q__ab_params p;

-- name: ab_summary
SELECT COUNT(*)                                                         AS first_carts,
       COUNT(*) FILTER (WHERE status = 'censored')                     AS censored_not_classified,
       COUNT(*) FILTER (WHERE eligible)                                 AS eligible,
       COUNT(*) FILTER (WHERE status = 'converted')                    AS converted_within_window,
       COUNT(*) FILTER (WHERE status = 'abandoned')                    AS abandoned,
       COUNT(*) FILTER (WHERE bought_after_window)                      AS abandoned_but_bought_after_window,
       ROUND(100.0 * COUNT(*) FILTER (WHERE status = 'abandoned') / NULLIF(COUNT(*) FILTER (WHERE eligible), 0), 4) AS abandonment_rate_pct,
       COUNT(DISTINCT user_id)                                          AS users_with_a_cart,
       COUNT(DISTINCT user_id) FILTER (WHERE eligible)                  AS users_with_an_eligible_cart,
       (SELECT window_days FROM q__ab_params)                           AS window_days,
       (SELECT data_end_utc FROM q__ab_period)                          AS data_end_utc
FROM q__ab_pairs;

-- name: ab_by_month
-- Cart month (UTC) of the first cart. Late-January carts are censored (incomplete follow-up).
SELECT cart_month_utc,
       COUNT(*)                                        AS first_carts,
       COUNT(*) FILTER (WHERE status = 'censored')    AS censored_not_classified,
       COUNT(*) FILTER (WHERE eligible)                AS eligible,
       COUNT(*) FILTER (WHERE status = 'converted')   AS converted_within_window,
       COUNT(*) FILTER (WHERE status = 'abandoned')   AS abandoned,
       ROUND(100.0 * COUNT(*) FILTER (WHERE status = 'abandoned') / NULLIF(COUNT(*) FILTER (WHERE eligible), 0), 4) AS abandonment_rate_pct
FROM q__ab_pairs GROUP BY 1 ORDER BY 1;

-- name: ab_by_price_band
SELECT price_band_order, price_band,
       COUNT(*) FILTER (WHERE eligible)                AS eligible,
       COUNT(*) FILTER (WHERE status = 'converted')   AS converted_within_window,
       COUNT(*) FILTER (WHERE status = 'abandoned')   AS abandoned,
       ROUND(100.0 * COUNT(*) FILTER (WHERE status = 'abandoned') / NULLIF(COUNT(*) FILTER (WHERE eligible), 0), 4) AS abandonment_rate_pct,
       COUNT(*) FILTER (WHERE status = 'censored')    AS censored_not_classified
FROM q__ab_pairs GROUP BY 1, 2 ORDER BY 1;

-- name: ab_by_category
SELECT category_order, category_segment,
       COUNT(*) FILTER (WHERE eligible)                AS eligible,
       COUNT(*) FILTER (WHERE status = 'converted')   AS converted_within_window,
       COUNT(*) FILTER (WHERE status = 'abandoned')   AS abandoned,
       ROUND(100.0 * COUNT(*) FILTER (WHERE status = 'abandoned') / NULLIF(COUNT(*) FILTER (WHERE eligible), 0), 4) AS abandonment_rate_pct,
       COUNT(*) FILTER (WHERE status = 'censored')    AS censored_not_classified
FROM q__ab_pairs GROUP BY 1, 2 ORDER BY 1;

-- name: ab_by_brand
SELECT brand_order, brand_segment,
       COUNT(*) FILTER (WHERE eligible)                AS eligible,
       COUNT(*) FILTER (WHERE status = 'converted')   AS converted_within_window,
       COUNT(*) FILTER (WHERE status = 'abandoned')   AS abandoned,
       ROUND(100.0 * COUNT(*) FILTER (WHERE status = 'abandoned') / NULLIF(COUNT(*) FILTER (WHERE eligible), 0), 4) AS abandonment_rate_pct,
       COUNT(*) FILTER (WHERE status = 'censored')    AS censored_not_classified
FROM q__ab_pairs GROUP BY 1, 2 ORDER BY 1;

-- name: ab_conversion_timing
-- When converting carts convert (within the window): informs reminder timing.
SELECT COUNT(*)                                                    AS converted_within_window,
       ROUND(quantile_cont(delay_s, 0.25) / 3600.0, 3)             AS p25_hours,
       ROUND(quantile_cont(delay_s, 0.50) / 3600.0, 3)             AS p50_hours,
       ROUND(quantile_cont(delay_s, 0.75) / 3600.0, 3)             AS p75_hours,
       ROUND(quantile_cont(delay_s, 0.90) / 3600.0, 3)             AS p90_hours,
       COUNT(*) FILTER (WHERE delay_s <= 3600)                      AS within_1_hour,
       COUNT(*) FILTER (WHERE delay_s <= 86400)                     AS within_1_day,
       COUNT(*) FILTER (WHERE delay_s <= 7 * 86400)                 AS within_7_days
FROM q__ab_pairs WHERE status = 'converted';
