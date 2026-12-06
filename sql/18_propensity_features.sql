-- =============================================================================
-- 18_propensity_features.sql
-- Point-in-time features for every scored cart in q__pm_carts (sql/17).
-- Approved decisions (2026-12-06, docs/metric_definitions.md §3e): D8-4.
-- RULE: every feature uses ONLY events with event_time <= s, the scoring time (cart + 1 hour).
--   History windows are fixed: [s - 14 days, s], both ends inclusive, so October and January carts
--   are described on the same scale. Rows of the cleaned data are counted once (merged duplicate
--   copies count once: C1 / D6-3). No outcome column is read here.
-- Technique: cumulative counts per product / user / session start, looked up with ASOF joins at
--   s and just before the window start (count in window = count(<= s) - count(< s - 14 d)).
--   tests/test_propensity.py proves that removing every event after s changes no feature value,
--   and src/propensity.py recomputes a sample of rows independently in pandas.
-- Requires: events view, q__pm_carts.
-- =============================================================================

-- name: _pf_product_cum
SELECT product_id, event_time,
       SUM(SUM(CASE WHEN event_type = 'view' THEN 1 ELSE 0 END)) OVER w                        AS cum_views,
       SUM(SUM(CASE WHEN event_type = 'cart' THEN 1 ELSE 0 END)) OVER w                        AS cum_carts,
       SUM(SUM(CASE WHEN event_type = 'purchase' AND is_valid_price THEN 1 ELSE 0 END)) OVER w AS cum_purchases
FROM events
WHERE event_type IN ('view', 'cart', 'purchase')                 -- removals are not counted per product
  AND product_id IN (SELECT DISTINCT product_id FROM q__pm_carts)
GROUP BY product_id, event_time
WINDOW w AS (PARTITION BY product_id ORDER BY event_time ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW);

-- name: _pf_user_cum
SELECT user_id, event_time,
       SUM(SUM(CASE WHEN event_type = 'cart' THEN 1 ELSE 0 END)) OVER w             AS cum_carts,
       SUM(SUM(CASE WHEN event_type = 'remove_from_cart' THEN 1 ELSE 0 END)) OVER w AS cum_removals,
       SUM(SUM(CASE WHEN event_type = 'purchase' AND is_valid_price
                    THEN CAST(price AS DECIMAL(18,2)) ELSE 0 END)) OVER w           AS cum_revenue
FROM events
WHERE event_type IN ('cart', 'remove_from_cart', 'purchase')     -- views are not counted per user
  AND user_id IN (SELECT DISTINCT user_id FROM q__pm_carts)
GROUP BY user_id, event_time
WINDOW w AS (PARTITION BY user_id ORDER BY event_time ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW);

-- name: _pf_sessions
-- Sessions of scored users: start = first event; purchasing occasion = first valid purchase (A2).
SELECT user_id, session_key, MIN(event_time) AS start_utc,
       MIN(event_time) FILTER (WHERE event_type = 'purchase' AND is_valid_price) AS first_buy_utc
FROM events
WHERE has_session AND user_id IN (SELECT DISTINCT user_id FROM q__pm_carts)
GROUP BY 1, 2;

-- name: _pf_start_cum
SELECT user_id, start_utc,
       SUM(COUNT(*)) OVER (PARTITION BY user_id ORDER BY start_utc ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cum_sessions
FROM q__pf_sessions GROUP BY 1, 2;

-- name: _pf_buy_cum
SELECT user_id, first_buy_utc AS buy_utc,
       SUM(COUNT(*)) OVER (PARTITION BY user_id ORDER BY first_buy_utc ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS cum_purchasing_sessions
FROM q__pf_sessions WHERE first_buy_utc IS NOT NULL GROUP BY 1, 2;

-- name: _pf_product
-- The product's activity (all users) in [s - 14 d, s].
SELECT c.user_id, c.product_id,
       COALESCE(a.cum_views, 0)     - COALESCE(b.cum_views, 0)     AS prod_views_14d,
       COALESCE(a.cum_carts, 0)     - COALESCE(b.cum_carts, 0)     AS prod_carts_14d,
       COALESCE(a.cum_purchases, 0) - COALESCE(b.cum_purchases, 0) AS prod_purchases_14d
FROM q__pm_carts c
ASOF LEFT JOIN q__pf_product_cum a ON a.product_id = c.product_id AND a.event_time <= c.score_utc
ASOF LEFT JOIN q__pf_product_cum b ON b.product_id = c.product_id AND b.event_time <  c.window_start_utc;

-- name: _pf_user
-- The user's own activity in [s - 14 d, s], and removals in the first hour [cart, s].
SELECT c.user_id, c.product_id,
       COALESCE(a.cum_carts, 0)    - COALESCE(b.cum_carts, 0)    AS user_carts_14d,
       COALESCE(a.cum_removals, 0) - COALESCE(b.cum_removals, 0) AS user_removals_14d,
       COALESCE(a.cum_revenue, 0)  - COALESCE(b.cum_revenue, 0)  AS user_revenue_14d,
       COALESCE(a.cum_removals, 0) - COALESCE(r.cum_removals, 0) AS user_removals_in_hour
FROM q__pm_carts c
ASOF LEFT JOIN q__pf_user_cum a ON a.user_id = c.user_id AND a.event_time <= c.score_utc
ASOF LEFT JOIN q__pf_user_cum b ON b.user_id = c.user_id AND b.event_time <  c.window_start_utc
ASOF LEFT JOIN q__pf_user_cum r ON r.user_id = c.user_id AND r.event_time <  c.cart_utc;

-- name: _pf_user_sessions
-- Sessions STARTED in [s - 14 d, s]; purchasing sessions whose first valid purchase is in it.
SELECT c.user_id, c.product_id,
       COALESCE(a.cum_sessions, 0)             - COALESCE(b.cum_sessions, 0)             AS user_sessions_14d,
       COALESCE(pa.cum_purchasing_sessions, 0) - COALESCE(pb.cum_purchasing_sessions, 0) AS user_purchasing_sessions_14d
FROM q__pm_carts c
ASOF LEFT JOIN q__pf_start_cum a  ON a.user_id  = c.user_id AND a.start_utc <= c.score_utc
ASOF LEFT JOIN q__pf_start_cum b  ON b.user_id  = c.user_id AND b.start_utc <  c.window_start_utc
ASOF LEFT JOIN q__pf_buy_cum   pa ON pa.user_id = c.user_id AND pa.buy_utc  <= c.score_utc
ASOF LEFT JOIN q__pf_buy_cum   pb ON pb.user_id = c.user_id AND pb.buy_utc  <  c.window_start_utc;

-- name: _pf_session
-- The cart's own session up to s (a cart without a session has no row here -> 0).
SELECT c.user_id, c.product_id,
       COUNT(*) FILTER (WHERE e.event_type = 'view')                     AS sess_views,
       COUNT(*) FILTER (WHERE e.event_type = 'cart')                     AS sess_carts,
       COUNT(DISTINCT e.product_id) FILTER (WHERE e.event_type = 'view') AS sess_distinct_viewed,
       date_diff('second', MIN(e.event_time), MAX(e.event_time)) / 60.0  AS sess_minutes,
       MIN(e.event_time)                                                 AS sess_start_utc
FROM q__pm_carts c
JOIN events e ON e.session_key = c.session_key AND e.event_time <= c.score_utc
GROUP BY 1, 2;

-- name: _pf_removed
-- This product removed from the cart in the first hour [cart, s].
SELECT c.user_id, c.product_id, COUNT(e.event_time) > 0 AS removed_in_hour
FROM q__pm_carts c
LEFT JOIN events e
  ON e.user_id = c.user_id AND e.product_id = c.product_id AND e.event_type = 'remove_from_cart'
 AND e.event_time >= c.cart_utc AND e.event_time <= c.score_utc
GROUP BY 1, 2;

-- name: _pf_prev_session
-- The user's most recent OTHER session that started before the cart's session (or before the cart,
-- if the cart has no session). Its start is known at s.
WITH r AS (
    SELECT c.user_id, c.product_id, COALESCE(s.sess_start_utc, c.cart_utc) AS ref_utc
    FROM q__pm_carts c LEFT JOIN q__pf_session s USING (user_id, product_id)
)
SELECT r.user_id, r.product_id, ps.start_utc AS prev_session_start_utc
FROM r ASOF LEFT JOIN q__pf_sessions ps ON ps.user_id = r.user_id AND ps.start_utc < r.ref_utc;

-- name: _pm_features
-- One row per scored cart of the three sets. Identifier and outcome columns first, then features.
SELECT c.user_id, c.product_id, c.cart_utc, c.score_utc, c.split, c.split_order, c.label, c.session_key,
       CAST(c.category_id AS VARCHAR)                                        AS category_id,
       c.brand,
       -- cart and product
       CASE WHEN c.cart_price_valid THEN c.cart_price ELSE 0 END             AS cart_price,   -- price <= 0 -> 0, flagged
       CAST(c.cart_price_valid AS INTEGER)                                   AS cart_price_valid,
       p.prod_views_14d, p.prod_carts_14d, p.prod_purchases_14d,
       -- first hour and the cart's session (up to s)
       CAST(rm.removed_in_hour AS INTEGER)                                   AS removed_in_hour,
       u.user_removals_in_hour,
       COALESCE(s.sess_views, 0)                                             AS sess_views,
       COALESCE(s.sess_carts, 0)                                             AS sess_carts,
       COALESCE(s.sess_distinct_viewed, 0)                                   AS sess_distinct_viewed,
       COALESCE(s.sess_minutes, 0)                                           AS sess_minutes,
       -- the user's previous 14 days
       us.user_sessions_14d, us.user_purchasing_sessions_14d,
       CAST(u.user_revenue_14d AS DOUBLE)                                    AS user_revenue_14d,
       u.user_carts_14d, u.user_removals_14d,
       CAST(us.user_purchasing_sessions_14d > 0 AS INTEGER)                  AS user_bought_14d,
       COALESCE(LEAST(14.0, date_diff('second', ps.prev_session_start_utc, c.score_utc) / 86400.0), 14.0)
                                                                             AS days_since_prev_session,
       -- time of the cart (UTC)
       printf('%02d-%02d', 4 * (hour(c.cart_utc) // 4), 4 * (hour(c.cart_utc) // 4) + 3) AS hour_block,
       dayname(c.cart_utc)                                                   AS weekday
FROM q__pm_carts c
JOIN q__pf_product p        USING (user_id, product_id)
JOIN q__pf_user u           USING (user_id, product_id)
JOIN q__pf_user_sessions us USING (user_id, product_id)
JOIN q__pf_removed rm       USING (user_id, product_id)
JOIN q__pf_prev_session ps  USING (user_id, product_id)
LEFT JOIN q__pf_session s   USING (user_id, product_id);
