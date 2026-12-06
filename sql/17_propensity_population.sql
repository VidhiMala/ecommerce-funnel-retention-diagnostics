-- =============================================================================
-- 17_propensity_population.sql
-- Business question: Which carts are still unbought one hour after carting, and which of them are
--   bought later within the 14-day window? (Day 8 purchase-propensity population, label and split.)
-- Approved decisions (2026-12-06, docs/metric_definitions.md §3e):
--   D8-1 unit = the Day 6 unit: FIRST cart of each user x product (D6-1), 14-day window (D6-2),
--        merged duplicate copies are not units (D6-3). Requires sql/09 (same connection).
--   D8-2 scoring time s = cart time + 1 hour. SCORED carts = Day 6 eligible carts (complete 14-day
--        follow-up) with NO valid purchase of the same user x product in (cart, cart + 1 h].
--        Positive = first valid purchase of the pair in (cart + 1 h, cart + 14 d]; negative = none.
--        Purchases before, or in the same second as, the cart never count (Day 6 rule).
--   D8-3 chronological split by cart time (UTC), end dates exclusive:
--          history only  before 2019-10-15     (fills the 14-day feature windows; never fitted)
--          train         2019-10-15 .. 2019-11-16
--          gap           2019-11-17 .. 2019-11-30   (unused)
--          validation    2019-12-01 .. 2019-12-17
--          gap           2019-12-18 .. 2019-12-31   (unused)
--          test          2020-01-01 .. 2020-01-17   (last carts with complete follow-up)
--        Each set's 14-day outcomes end before the next set starts. No random split.
-- =============================================================================

-- name: _pm_params
SELECT 3600                                  AS score_delay_s,
       (SELECT window_s FROM q__ab_params)   AS window_s,
       14 * 86400                            AS lookback_s,
       TIMESTAMP '2019-10-15 00:00:00'       AS train_start,
       TIMESTAMP '2019-11-17 00:00:00'       AS train_end,
       TIMESTAMP '2019-12-01 00:00:00'       AS val_start,
       TIMESTAMP '2019-12-18 00:00:00'       AS val_end,
       TIMESTAMP '2020-01-01 00:00:00'       AS test_start,
       TIMESTAMP '2020-01-18 00:00:00'       AS test_end;

-- name: _pm_population
-- Every Day 6 eligible first cart, with the Day 8 status (method A: built on sql/09).
SELECT p.user_id, p.product_id, p.cart_utc, p.delay_s, p.status,
       COALESCE(p.delay_s <= pm.score_delay_s, FALSE)                          AS bought_by_score,
       COALESCE(p.status = 'converted' AND p.delay_s > pm.score_delay_s, FALSE) AS label,
       CASE WHEN p.cart_utc <  pm.train_start                              THEN 'history only'
            WHEN p.cart_utc >= pm.train_start AND p.cart_utc < pm.train_end THEN 'train'
            WHEN p.cart_utc >= pm.val_start   AND p.cart_utc < pm.val_end   THEN 'validation'
            WHEN p.cart_utc >= pm.test_start  AND p.cart_utc < pm.test_end  THEN 'test'
            ELSE 'gap' END                                                       AS split
FROM q__ab_pairs p, q__pm_params pm
WHERE p.eligible;

-- name: _pm_label_check
-- Method B (independent of sql/09): first cart = earliest cart time of the pair; the next valid
-- purchase strictly after it by join + MIN; the 1-hour and 14-day rules written as intervals.
WITH fc AS (
    SELECT user_id, product_id, MIN(event_time) AS cart_utc FROM events WHERE event_type = 'cart' GROUP BY 1, 2
),
nx AS (
    SELECT fc.user_id, fc.product_id, fc.cart_utc, MIN(e.event_time) AS next_buy_utc
    FROM fc LEFT JOIN events e
      ON e.event_type = 'purchase' AND e.is_valid_price
     AND e.user_id = fc.user_id AND e.product_id = fc.product_id AND e.event_time > fc.cart_utc
    GROUP BY 1, 2, 3
)
SELECT user_id, product_id, cart_utc,
       COALESCE(next_buy_utc <= cart_utc + INTERVAL 1 HOUR, FALSE)                                         AS bought_by_score,
       COALESCE(next_buy_utc > cart_utc + INTERVAL 1 HOUR AND next_buy_utc <= cart_utc + INTERVAL 14 DAY, FALSE) AS label
FROM nx
WHERE cart_utc + INTERVAL 14 DAY <= (SELECT MAX(event_time) FROM events);

-- name: _pm_carts
-- The scored carts of the three model sets, with the attributes of the first cart event.
-- label and split are carried along for the runner; sql/18 never reads them.
SELECT pop.user_id, pop.product_id, pop.cart_utc,
       pop.cart_utc + to_seconds(pm.score_delay_s)                                   AS score_utc,
       pop.cart_utc + to_seconds(pm.score_delay_s) - to_seconds(pm.lookback_s)       AS window_start_utc,
       pop.split,
       CASE pop.split WHEN 'train' THEN 1 WHEN 'validation' THEN 2 ELSE 3 END         AS split_order,
       pop.label,
       f.session_key, f.category_id, f.brand, f.cart_price, f.cart_price_valid
FROM q__pm_population pop
JOIN q__ab_first_carts f USING (user_id, product_id)
CROSS JOIN q__pm_params pm
WHERE NOT pop.bought_by_score AND pop.split IN ('train', 'validation', 'test');

-- name: pm_population
SELECT COUNT(*)                                                             AS eligible_first_carts,
       COUNT(*) FILTER (WHERE bought_by_score)                              AS bought_within_first_hour,
       COUNT(*) FILTER (WHERE NOT bought_by_score)                          AS scored_carts,
       COUNT(*) FILTER (WHERE NOT bought_by_score AND label)                AS bought_later_within_window,
       COUNT(*) FILTER (WHERE NOT bought_by_score AND NOT label)            AS not_bought_within_window,
       ROUND(100.0 * COUNT(*) FILTER (WHERE NOT bought_by_score AND label)
             / NULLIF(COUNT(*) FILTER (WHERE NOT bought_by_score), 0), 4)  AS later_purchase_rate_pct,
       (SELECT score_delay_s FROM q__pm_params)                             AS score_delay_s,
       (SELECT window_s FROM q__pm_params) // 86400                         AS window_days,
       (SELECT lookback_s FROM q__pm_params) // 86400                       AS lookback_days
FROM q__pm_population;

-- name: pm_split_summary
-- Scored carts per set. Periods: start inclusive, end exclusive (UTC).
WITH pm AS (SELECT * FROM q__pm_params),
s AS (
    SELECT 0 AS split_order, 'history only' AS split, NULL::TIMESTAMP AS starts_utc, train_start AS ends_before_utc FROM pm
    UNION ALL SELECT 1, 'train',      train_start, train_end FROM pm
    UNION ALL SELECT 2, 'validation', val_start,   val_end   FROM pm
    UNION ALL SELECT 3, 'test',       test_start,  test_end  FROM pm
    UNION ALL SELECT 4, 'gap',        NULL,        NULL      FROM pm
),
a AS (
    SELECT split,
           COUNT(*)                                          AS scored_carts,
           COUNT(*) FILTER (WHERE label)                     AS bought_later,
           COUNT(DISTINCT user_id)                           AS users,
           MIN(cart_utc)                                     AS first_cart_utc,
           MAX(cart_utc)                                     AS last_cart_utc,
           MAX(cart_utc) + to_seconds((SELECT window_s FROM pm)) AS last_outcome_end_utc
    FROM q__pm_population WHERE NOT bought_by_score GROUP BY 1
)
SELECT s.split_order, s.split, s.starts_utc, s.ends_before_utc,
       COALESCE(a.scored_carts, 0)                                              AS scored_carts,
       COALESCE(a.bought_later, 0)                                              AS bought_later,
       ROUND(100.0 * a.bought_later / NULLIF(a.scored_carts, 0), 4)             AS later_purchase_rate_pct,
       COALESCE(a.users, 0)                                                     AS users,
       a.first_cart_utc, a.last_cart_utc, a.last_outcome_end_utc
FROM s LEFT JOIN a USING (split)
ORDER BY s.split_order;
