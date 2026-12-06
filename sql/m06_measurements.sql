-- =============================================================================
-- m06_measurements.sql  -  Day 6, step 6.1: READ-ONLY measurements (no thresholds chosen)
-- Purpose: measure the real data so the user can decide D6-1..D6-5:
--   M1/M2 cart -> purchase delay, same user AND product (cart events; first cart per user x product)
--   M3    cart -> next valid purchase of ANY product (user level)
--   M4    meaning of merged duplicate removals (copies vs carts since the previous removal)
--   M5    price movement between cart and purchase / end of data (leakage valuation price)
--   M6    remove-from-cart feasibility (upgrade 1A)
--   M7    price-change feasibility (upgrade 1B)
-- Purchase matching rule (user requirement): a cart is converted ONLY by a VALID purchase
--   (price > 0, as in A2) of the same user and product STRICTLY AFTER the cart time.
--   Earlier purchases never count. Same-second purchases are NOT counted (order unknowable at
--   1-second resolution) and are reported separately. Computed two independent ways (ASOF join;
--   join + MIN), which must agree for every cart.
-- Censoring: a cart is eligible for window W only if it has W of follow-up before the last event
--   in the data. The window list below is a DISPLAY GRID for the distribution, not a threshold.
-- Not used for any approved metric. Tables starting with "_" are internal and not exported.
-- =============================================================================

-- name: _period
SELECT MIN(event_time) AS data_start_utc, MAX(event_time) AS data_end_utc FROM events;

-- name: _windows
-- Display grid only (the user chooses any window from the measured distribution).
SELECT * FROM (VALUES
    (1, '1 hour',   3600),      (2, '6 hours',  21600),    (3, '12 hours', 43200),
    (4, '1 day',    86400),     (5, '2 days',   172800),   (6, '3 days',   259200),
    (7, '7 days',   604800),    (8, '14 days',  1209600),  (9, '21 days',  1814400),
    (10, '30 days', 2592000),   (11, '45 days', 3888000),  (12, '60 days', 5184000)
) t(window_order, window_label, window_s);

-- name: _purchases
SELECT user_id, product_id, event_time, price
FROM events WHERE event_type = 'purchase' AND is_valid_price;

-- name: _carts
-- Unit A: every deduplicated cart event (rows without a session included: they have a user).
SELECT ROW_NUMBER() OVER (ORDER BY user_id, product_id, event_time, session_key NULLS FIRST, price) AS cart_id,
       user_id, product_id, session_key, has_session, event_time AS cart_utc, price AS cart_price,
       is_valid_price AS cart_price_valid, event_copies
FROM events WHERE event_type = 'cart';

-- name: _match_asof
-- Method A: nearest valid purchase of the same user and product STRICTLY after the cart.
SELECT c.cart_id, p.event_time AS next_purchase_utc, p.price AS purchase_price
FROM q__carts c
ASOF LEFT JOIN q__purchases p
  ON c.user_id = p.user_id AND c.product_id = p.product_id AND p.event_time > c.cart_utc;

-- name: _match_join
-- Method B (independent): join every later purchase, keep the earliest.
SELECT c.cart_id, MIN(p.event_time) AS next_purchase_utc
FROM q__carts c
LEFT JOIN q__purchases p
  ON c.user_id = p.user_id AND c.product_id = p.product_id AND p.event_time > c.cart_utc
GROUP BY c.cart_id;

-- name: _cart_outcomes
WITH flags AS (
    SELECT c.cart_id,
           bool_or(p.event_time = c.cart_utc) AS same_second_purchase,
           bool_or(p.event_time < c.cart_utc) AS earlier_purchase
    FROM q__carts c JOIN q__purchases p ON c.user_id = p.user_id AND c.product_id = p.product_id
    WHERE p.event_time <= c.cart_utc
    GROUP BY c.cart_id
)
SELECT c.*, a.next_purchase_utc, a.purchase_price,
       date_diff('second', c.cart_utc, a.next_purchase_utc)          AS delay_s,
       date_diff('second', c.cart_utc, (SELECT data_end_utc FROM q__period)) AS followup_s,
       COALESCE(f.same_second_purchase, false)                        AS same_second_purchase,
       COALESCE(f.earlier_purchase, false)                            AS earlier_purchase
FROM q__carts c
JOIN q__match_asof a USING (cart_id)
LEFT JOIN flags f USING (cart_id);

-- name: _first_carts
-- Unit B: the FIRST cart of each user x product (ties -> lowest cart_id); its outcome is that
-- cart's next valid purchase strictly after it.
SELECT * FROM (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY user_id, product_id ORDER BY cart_utc, cart_id) AS rn,
              COUNT(*) OVER (PARTITION BY user_id, product_id) AS cart_events_for_pair
    FROM q__cart_outcomes
) WHERE rn = 1;

-- name: m1_summary
SELECT * FROM (
    SELECT 1 AS ord, 'cart events (unit A)' AS unit, COUNT(*) AS carts,
           COUNT(*) FILTER (WHERE has_session)                  AS with_session,
           COUNT(*) FILTER (WHERE next_purchase_utc IS NOT NULL) AS converted_by_data_end,
           ROUND(100.0 * COUNT(*) FILTER (WHERE next_purchase_utc IS NOT NULL) / COUNT(*), 4) AS converted_by_data_end_pct,
           COUNT(*) FILTER (WHERE same_second_purchase AND next_purchase_utc IS NULL) AS only_same_second_purchase_not_counted,
           COUNT(*) FILTER (WHERE earlier_purchase)              AS with_earlier_purchase_not_counted,
           COUNT(*) FILTER (WHERE NOT cart_price_valid)          AS cart_price_not_valid
    FROM q__cart_outcomes
    UNION ALL
    SELECT 2, 'first cart per user x product (unit B)', COUNT(*), COUNT(*) FILTER (WHERE has_session),
           COUNT(*) FILTER (WHERE next_purchase_utc IS NOT NULL),
           ROUND(100.0 * COUNT(*) FILTER (WHERE next_purchase_utc IS NOT NULL) / COUNT(*), 4),
           COUNT(*) FILTER (WHERE same_second_purchase AND next_purchase_utc IS NULL),
           COUNT(*) FILTER (WHERE earlier_purchase), COUNT(*) FILTER (WHERE NOT cart_price_valid)
    FROM q__first_carts
) ORDER BY ord;

-- name: m1_delay_grid_cart_events
-- For each window: eligible carts (follow-up >= window), converted within it, rate; and the share of
-- conversions seen within the LONGEST window that had already happened by this window
-- (computed on carts eligible for the longest window, so every row uses the same carts).
WITH w AS (SELECT * FROM q__windows), mx AS (SELECT MAX(window_s) AS wmax FROM q__windows)
SELECT w.window_order, w.window_label,
       COUNT(*) FILTER (WHERE o.followup_s >= w.window_s)                                   AS eligible_carts,
       COUNT(*) FILTER (WHERE o.followup_s >= w.window_s AND o.delay_s <= w.window_s)       AS converted_within,
       ROUND(100.0 * COUNT(*) FILTER (WHERE o.followup_s >= w.window_s AND o.delay_s <= w.window_s)
             / NULLIF(COUNT(*) FILTER (WHERE o.followup_s >= w.window_s), 0), 4)            AS conversion_within_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE o.followup_s >= mx.wmax AND o.delay_s <= w.window_s)
             / NULLIF(COUNT(*) FILTER (WHERE o.followup_s >= mx.wmax AND o.delay_s <= mx.wmax), 0), 4)
                                                                                            AS share_of_longest_window_conversions_pct
FROM w, mx, q__cart_outcomes o
GROUP BY w.window_order, w.window_label ORDER BY w.window_order;

-- name: m1_delay_grid_first_carts
WITH w AS (SELECT * FROM q__windows), mx AS (SELECT MAX(window_s) AS wmax FROM q__windows)
SELECT w.window_order, w.window_label,
       COUNT(*) FILTER (WHERE o.followup_s >= w.window_s)                                   AS eligible_carts,
       COUNT(*) FILTER (WHERE o.followup_s >= w.window_s AND o.delay_s <= w.window_s)       AS converted_within,
       ROUND(100.0 * COUNT(*) FILTER (WHERE o.followup_s >= w.window_s AND o.delay_s <= w.window_s)
             / NULLIF(COUNT(*) FILTER (WHERE o.followup_s >= w.window_s), 0), 4)            AS conversion_within_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE o.followup_s >= mx.wmax AND o.delay_s <= w.window_s)
             / NULLIF(COUNT(*) FILTER (WHERE o.followup_s >= mx.wmax AND o.delay_s <= mx.wmax), 0), 4)
                                                                                            AS share_of_longest_window_conversions_pct
FROM w, mx, q__first_carts o
GROUP BY w.window_order, w.window_label ORDER BY w.window_order;

-- name: m2_delay_percentiles
-- Delay among converted carts. "all converters" is biased toward short delays (late carts can
-- only convert quickly); the second scope uses only carts with the longest window of follow-up.
WITH mx AS (SELECT MAX(window_s) AS wmax FROM q__windows),
s AS (
    SELECT 'cart events (unit A)' AS unit, 'all converters (censoring-biased)' AS scope, delay_s FROM q__cart_outcomes WHERE delay_s IS NOT NULL
    UNION ALL SELECT 'cart events (unit A)', 'carts with longest-window follow-up, converted within it', o.delay_s
    FROM q__cart_outcomes o, mx WHERE o.followup_s >= mx.wmax AND o.delay_s <= mx.wmax
    UNION ALL SELECT 'first cart per user x product (unit B)', 'all converters (censoring-biased)', delay_s FROM q__first_carts WHERE delay_s IS NOT NULL
    UNION ALL SELECT 'first cart per user x product (unit B)', 'carts with longest-window follow-up, converted within it', o.delay_s
    FROM q__first_carts o, mx WHERE o.followup_s >= mx.wmax AND o.delay_s <= mx.wmax
)
SELECT unit, scope, COUNT(*) AS converted_carts,
       ROUND(quantile_cont(delay_s, 0.25) / 3600.0, 3) AS p25_hours,
       ROUND(quantile_cont(delay_s, 0.50) / 3600.0, 3) AS p50_hours,
       ROUND(quantile_cont(delay_s, 0.75) / 3600.0, 3) AS p75_hours,
       ROUND(quantile_cont(delay_s, 0.90) / 3600.0, 3) AS p90_hours,
       ROUND(quantile_cont(delay_s, 0.95) / 3600.0, 3) AS p95_hours,
       ROUND(quantile_cont(delay_s, 0.99) / 3600.0, 3) AS p99_hours
FROM s GROUP BY unit, scope ORDER BY unit, scope;

-- name: _user_next_purchase
-- M3: next valid purchase of ANY product by the same user strictly after each cart.
-- Method A: ASOF; method B (independent): window over a time RANGE starting 1 second later
-- (timestamps have 1-second resolution, so ">= t + 1s" is exactly "> t").
WITH a AS (
    SELECT c.cart_id, p.event_time AS next_any_purchase_utc
    FROM q__carts c ASOF LEFT JOIN q__purchases p ON c.user_id = p.user_id AND p.event_time > c.cart_utc
),
u AS (
    SELECT user_id, event_time, NULL::BIGINT AS cart_id, true AS is_purchase FROM q__purchases
    UNION ALL SELECT user_id, cart_utc, cart_id, false FROM q__carts
),
b AS (
    SELECT cart_id, MIN(event_time) FILTER (WHERE is_purchase) OVER (
               PARTITION BY user_id ORDER BY event_time
               RANGE BETWEEN INTERVAL 1 SECOND FOLLOWING AND UNBOUNDED FOLLOWING) AS next_any_purchase_utc_b
    FROM u
)
SELECT c.cart_id, c.cart_utc, a.next_any_purchase_utc, b.next_any_purchase_utc_b,
       date_diff('second', c.cart_utc, a.next_any_purchase_utc) AS delay_s,
       date_diff('second', c.cart_utc, (SELECT data_end_utc FROM q__period)) AS followup_s
FROM q__carts c JOIN a USING (cart_id) JOIN (SELECT * FROM b WHERE cart_id IS NOT NULL) b USING (cart_id);

-- name: m3_user_level_delay_grid
WITH w AS (SELECT * FROM q__windows), mx AS (SELECT MAX(window_s) AS wmax FROM q__windows)
SELECT w.window_order, w.window_label,
       COUNT(*) FILTER (WHERE o.followup_s >= w.window_s)                                   AS eligible_carts,
       COUNT(*) FILTER (WHERE o.followup_s >= w.window_s AND o.delay_s <= w.window_s)       AS converted_within,
       ROUND(100.0 * COUNT(*) FILTER (WHERE o.followup_s >= w.window_s AND o.delay_s <= w.window_s)
             / NULLIF(COUNT(*) FILTER (WHERE o.followup_s >= w.window_s), 0), 4)            AS any_purchase_within_pct,
       ROUND(100.0 * COUNT(*) FILTER (WHERE o.followup_s >= mx.wmax AND o.delay_s <= w.window_s)
             / NULLIF(COUNT(*) FILTER (WHERE o.followup_s >= mx.wmax AND o.delay_s <= mx.wmax), 0), 4)
                                                                                            AS share_of_longest_window_conversions_pct
FROM w, mx, q__user_next_purchase o
GROUP BY w.window_order, w.window_label ORDER BY w.window_order;

-- name: _removes
SELECT ROW_NUMBER() OVER (ORDER BY user_id, product_id, event_time, session_key NULLS FIRST, price) AS remove_id,
       user_id, product_id, session_key, has_session, event_time AS remove_utc, event_copies
FROM events WHERE event_type = 'remove_from_cart';

-- name: m4_remove_copies_vs_carts
-- Do merged duplicate removals look like per-unit logging? For each removal, compare its copies with
-- the raw cart events (incl. their copies) of the same product since the PREVIOUS removal of that
-- product (or since the start), at or before the removal time. Scope: same session; same user.
WITH r AS (
    SELECT *, LAG(remove_utc) OVER (PARTITION BY session_key, product_id ORDER BY remove_utc, remove_id) AS prev_s,
              LAG(remove_utc) OVER (PARTITION BY user_id, product_id ORDER BY remove_utc, remove_id)     AS prev_u
    FROM q__removes
),
cs AS (
    SELECT r.remove_id, COALESCE(SUM(c.event_copies), 0) AS carts_since
    FROM r LEFT JOIN q__carts c ON c.session_key = r.session_key AND c.product_id = r.product_id
         AND c.cart_utc <= r.remove_utc AND (r.prev_s IS NULL OR c.cart_utc > r.prev_s)
    WHERE r.has_session GROUP BY r.remove_id
),
cu AS (
    SELECT r.remove_id, COALESCE(SUM(c.event_copies), 0) AS carts_since
    FROM r LEFT JOIN q__carts c ON c.user_id = r.user_id AND c.product_id = r.product_id
         AND c.cart_utc <= r.remove_utc AND (r.prev_u IS NULL OR c.cart_utc > r.prev_u)
    GROUP BY r.remove_id
),
j AS (
    SELECT 'same session' AS scope, r.event_copies, cs.carts_since FROM r JOIN cs USING (remove_id)
    UNION ALL SELECT 'same user (any session)', r.event_copies, cu.carts_since FROM r JOIN cu USING (remove_id)
)
SELECT scope,
       CASE WHEN event_copies = 1 THEN '1 copy' ELSE '2+ copies (merged)' END             AS removal_copies,
       CASE WHEN carts_since = 0 THEN 'no cart since previous removal'
            WHEN event_copies = carts_since THEN 'copies = carts'
            WHEN event_copies < carts_since THEN 'copies < carts'
            ELSE 'copies > carts' END                                                     AS relation,
       COUNT(*) AS removal_rows, SUM(event_copies) AS raw_removal_events
FROM j GROUP BY ALL ORDER BY scope, removal_copies, relation;

-- name: m5_price_movement
-- First carts with a valid cart price: price at the matched purchase (converted) and the product's
-- last valid price in the data, relative to the cart price.
WITH last_price AS (
    SELECT product_id, arg_max(price, event_time) AS last_valid_price
    FROM events WHERE is_valid_price GROUP BY product_id
),
f AS (SELECT o.*, l.last_valid_price FROM q__first_carts o LEFT JOIN last_price l USING (product_id) WHERE o.cart_price_valid)
SELECT 1 AS ord, 'converted first carts: purchase price vs cart price' AS comparison, COUNT(*) AS carts,
       COUNT(*) FILTER (WHERE purchase_price <> cart_price) AS price_differs,
       ROUND(100.0 * COUNT(*) FILTER (WHERE purchase_price <> cart_price) / NULLIF(COUNT(*), 0), 4) AS price_differs_pct,
       ROUND(median(100.0 * (purchase_price - cart_price) / cart_price) FILTER (WHERE purchase_price <> cart_price), 4) AS median_change_when_differs_pct,
       ROUND(SUM(cart_price), 2) AS value_at_cart_price, ROUND(SUM(purchase_price), 2) AS value_at_compared_price
FROM f WHERE next_purchase_utc IS NOT NULL
UNION ALL
SELECT 2, 'not-converted first carts: last valid price vs cart price', COUNT(*),
       COUNT(*) FILTER (WHERE last_valid_price <> cart_price),
       ROUND(100.0 * COUNT(*) FILTER (WHERE last_valid_price <> cart_price) / NULLIF(COUNT(*), 0), 4),
       ROUND(median(100.0 * (last_valid_price - cart_price) / cart_price) FILTER (WHERE last_valid_price <> cart_price), 4),
       ROUND(SUM(cart_price), 2), ROUND(SUM(last_valid_price), 2)
FROM f WHERE next_purchase_utc IS NULL
ORDER BY ord;

-- name: m6_removal_feasibility
-- Upgrade 1A: removals relative to carts and later purchases of the same user x product.
-- Latest cart AT OR BEFORE the removal, and the first valid purchase STRICTLY AFTER it (ASOF joins).
WITH lc AS (
    SELECT r.remove_id, c.cart_utc AS last_cart_utc
    FROM q__removes r ASOF LEFT JOIN q__carts c
      ON c.user_id = r.user_id AND c.product_id = r.product_id AND r.remove_utc >= c.cart_utc
),
np AS (
    SELECT r.remove_id, p.event_time AS next_purchase_utc
    FROM q__removes r ASOF LEFT JOIN q__purchases p
      ON p.user_id = r.user_id AND p.product_id = r.product_id AND p.event_time > r.remove_utc
),
r AS (SELECT r.*, lc.last_cart_utc, np.next_purchase_utc, (SELECT data_start_utc FROM q__period) AS ds
      FROM q__removes r JOIN lc USING (remove_id) JOIN np USING (remove_id))
SELECT COUNT(*)                                                                         AS removal_rows,
       SUM(event_copies)                                                                AS raw_removal_events,
       COUNT(*) FILTER (WHERE last_cart_utc IS NOT NULL)                                AS with_earlier_or_same_time_cart,
       COUNT(*) FILTER (WHERE last_cart_utc IS NULL)                                    AS without_any_earlier_cart_in_data,
       COUNT(*) FILTER (WHERE last_cart_utc IS NULL AND remove_utc < ds + INTERVAL 7 DAY) AS without_cart_in_first_7_days,
       COUNT(*) FILTER (WHERE next_purchase_utc IS NOT NULL)                            AS purchased_same_product_after_removal,
       ROUND(quantile_cont(date_diff('second', last_cart_utc, remove_utc), 0.5) / 3600.0, 3) AS p50_hours_cart_to_removal,
       ROUND(quantile_cont(date_diff('second', last_cart_utc, remove_utc), 0.9) / 3600.0, 3) AS p90_hours_cart_to_removal
FROM r;

-- name: m6_removed_pairs
-- First carts (unit B) later removed, and their outcomes.
WITH rem AS (SELECT user_id, product_id, MIN(remove_utc) AS first_remove_utc, MAX(remove_utc) AS last_remove_utc
             FROM q__removes GROUP BY 1, 2)
SELECT COUNT(*)                                                                          AS first_carts,
       COUNT(*) FILTER (WHERE rem.first_remove_utc >= f.cart_utc)                         AS removed_after_first_cart,
       ROUND(100.0 * COUNT(*) FILTER (WHERE rem.first_remove_utc >= f.cart_utc) / COUNT(*), 4) AS removed_after_first_cart_pct,
       COUNT(*) FILTER (WHERE rem.first_remove_utc >= f.cart_utc AND f.next_purchase_utc IS NOT NULL) AS removed_and_converted,
       COUNT(*) FILTER (WHERE rem.first_remove_utc >= f.cart_utc AND f.next_purchase_utc IS NOT NULL
                          AND f.next_purchase_utc > rem.last_remove_utc)                  AS converted_after_last_removal
FROM q__first_carts f LEFT JOIN rem USING (user_id, product_id);

-- name: _product_day
-- Upgrade 1B: daily product price (median of valid prices that day) and activity.
SELECT product_id, CAST(event_time AS DATE) AS day_utc,
       median(price) FILTER (WHERE is_valid_price)                         AS day_price,
       COUNT(*) FILTER (WHERE event_type = 'view')                         AS views,
       COUNT(*) FILTER (WHERE event_type = 'cart')                         AS carts,
       COUNT(*) FILTER (WHERE event_type = 'purchase' AND is_valid_price)  AS purchases
FROM events GROUP BY 1, 2;

-- name: _price_changes
-- A change = a day whose daily price differs from the product's previous priced day.
WITH d AS (
    SELECT *, LAG(day_price) OVER (PARTITION BY product_id ORDER BY day_utc) AS prev_price
    FROM q__product_day WHERE day_price IS NOT NULL
)
SELECT product_id, day_utc AS change_day_utc, prev_price, day_price,
       100.0 * (day_price - prev_price) / prev_price AS change_pct
FROM d WHERE prev_price IS NOT NULL AND day_price <> prev_price;

-- name: m7_price_change_feasibility
-- For each change: activity in the D days before (excluding the change day) and the D days from the
-- change day. D and the minimum counts are a DISPLAY GRID; the user chooses any cut-off.
WITH g AS (SELECT * FROM (VALUES (7), (14)) t(d_days)),
x AS (
    SELECT g.d_days, c.product_id, c.change_day_utc, c.change_pct,
           SUM(pd.views)     FILTER (WHERE pd.day_utc <  c.change_day_utc) AS views_before,
           SUM(pd.views)     FILTER (WHERE pd.day_utc >= c.change_day_utc) AS views_after,
           SUM(pd.purchases) FILTER (WHERE pd.day_utc <  c.change_day_utc) AS purchases_before,
           SUM(pd.purchases) FILTER (WHERE pd.day_utc >= c.change_day_utc) AS purchases_after
    FROM g, q__price_changes c
    JOIN q__product_day pd ON pd.product_id = c.product_id
     AND pd.day_utc >= c.change_day_utc - g.d_days AND pd.day_utc < c.change_day_utc + g.d_days
    GROUP BY g.d_days, c.product_id, c.change_day_utc, c.change_pct
),
mins AS (SELECT * FROM (VALUES (10, 1), (50, 5), (100, 10)) t(min_views, min_purchases))
SELECT x.d_days, m.min_views, m.min_purchases,
       COUNT(*)                                                                                   AS price_changes,
       COUNT(*) FILTER (WHERE COALESCE(views_before, 0) >= m.min_views AND COALESCE(views_after, 0) >= m.min_views
                          AND COALESCE(purchases_before, 0) >= m.min_purchases
                          AND COALESCE(purchases_after, 0) >= m.min_purchases)                    AS changes_meeting_minimum_both_sides,
       COUNT(DISTINCT x.product_id) FILTER (WHERE COALESCE(views_before, 0) >= m.min_views AND COALESCE(views_after, 0) >= m.min_views
                          AND COALESCE(purchases_before, 0) >= m.min_purchases
                          AND COALESCE(purchases_after, 0) >= m.min_purchases)                    AS products_meeting_minimum
FROM x, mins m GROUP BY x.d_days, m.min_views, m.min_purchases ORDER BY x.d_days, m.min_views;

-- name: m7_price_change_summary
SELECT COUNT(*)                                       AS price_changes,
       COUNT(DISTINCT product_id)                     AS products_with_a_change,
       COUNT(*) FILTER (WHERE change_pct > 0)         AS increases,
       COUNT(*) FILTER (WHERE change_pct < 0)         AS decreases,
       ROUND(median(abs(change_pct)), 4)              AS median_abs_change_pct,
       ROUND(quantile_cont(abs(change_pct), 0.9), 4)  AS p90_abs_change_pct
FROM q__price_changes;
