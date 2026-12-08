-- =============================================================================
-- 19_recovery_base.sql
-- Business question: Which abandoned carts could a reminder reach, how many would be bought anyway,
--   and how many messages would it take? (OBSERVED inputs of the Day 9 what-if model.)
-- Approved decisions (2026-12-08, docs/metric_definitions.md §3f):
--   D9-1 a reminder becomes due at cart + 1 hour (the Day 8 scoring time), for Day 6 eligible first
--        carts (complete 14-day follow-up) still unbought at that moment;
--   D9-2 carts whose product was removed by the due time are excluded (removal at or before it);
--   D9-3 recovery applies ONLY to contacted carts that were otherwise abandoned; carts bought later
--        anyway are reported separately and never counted as recovered (no rate is assumed here);
--   D9-6 message unit, two policies computed from the same candidates:
--        per_cart      one message per candidate cart, sent at its due time;
--        daily_bundle  a user's candidates whose due times fall on the same UTC day share ONE message,
--                      sent at the LAST due time of that day (every listed cart is >= 1 hour old; the
--                      newest exactly 1 hour). Candidates bought or removed between their own due time
--                      and the send time are dropped from the message (their outcome is already known).
--                      The candidate with the latest due time is never dropped, so every message lists
--                      >= 1 cart. Each listed cart carries 1/k of its message (k = carts listed), so the
--                      message shares of any segment add up to whole messages overall. Shares are EXACT
--                      decimals (DECIMAL(38,18)): 1/k rounded to 18 places, and the last listed cart of a
--                      message (highest product_id) takes the exact remainder, so every message sums to
--                      exactly 1 and decimal sums never drift (summing 1/k as DOUBLE over ~10^6 carts does).
--   Values: cart-time price, valid prices only (D6-4); a non-valid price counts as a cart with value 0.
-- Boundaries: "by" a time = at or before it (a purchase or removal exactly at the due / send time counts).
-- Requires the internal tables of sql/09 (same connection). Nothing here is hypothetical.
-- =============================================================================

-- name: _rc_params
SELECT 3600 AS send_delay_s, (SELECT window_s FROM q__ab_params) AS window_s;

-- name: _rc_carts
-- Every Day 6 eligible first cart with its state at its own due time (method A: built on sql/09).
SELECT p.user_id, p.product_id, p.cart_utc, p.cart_month_utc, p.price_band, p.price_band_order, p.status,
       p.cart_price_valid,
       CASE WHEN p.cart_price_valid THEN CAST(p.cart_price AS DECIMAL(18,2)) ELSE 0 END  AS value,
       p.next_purchase_utc, p.first_removal_utc, p.delay_s, p.removal_delay_s,
       p.cart_utc + to_seconds(pm.send_delay_s)                                         AS due_utc,
       COALESCE(p.delay_s <= pm.send_delay_s, FALSE)                                    AS bought_by_due,
       NOT COALESCE(p.delay_s <= pm.send_delay_s, FALSE)
           AND COALESCE(p.removal_delay_s <= pm.send_delay_s, FALSE)                    AS removed_by_due
FROM q__ab_pairs p, q__rc_params pm
WHERE p.eligible;

-- name: _rc_bundle
-- Daily-bundle send time per candidate (method A: window MAX over the user's due day).
WITH c AS (
    SELECT *, CAST(due_utc AS DATE) AS due_day,
           MAX(due_utc) OVER (PARTITION BY user_id, CAST(due_utc AS DATE)) AS send_utc
    FROM q__rc_carts WHERE NOT bought_by_due AND NOT removed_by_due
),
f AS (
    SELECT *, date_diff('second', due_utc, send_utc)                                    AS wait_s,
           COALESCE(delay_s <= date_diff('second', cart_utc, send_utc), FALSE)           AS bought_before_send,
           NOT COALESCE(delay_s <= date_diff('second', cart_utc, send_utc), FALSE)
               AND COALESCE(removal_delay_s <= date_diff('second', cart_utc, send_utc), FALSE) AS removed_before_send
    FROM c
)
SELECT *, NOT bought_before_send AND NOT removed_before_send AS listed
FROM f;

-- name: _rc_bundle_check
-- Method B (independent): groups first, then join; purchase and removal compared as timestamps.
WITH cand AS (SELECT * FROM q__rc_carts WHERE NOT bought_by_due AND NOT removed_by_due),
g AS (SELECT user_id, CAST(due_utc AS DATE) AS due_day, MAX(due_utc) AS send_utc FROM cand GROUP BY 1, 2)
SELECT c.user_id, c.product_id, g.send_utc,
       NOT (COALESCE(c.next_purchase_utc <= g.send_utc, FALSE) OR COALESCE(c.first_removal_utc <= g.send_utc, FALSE)) AS listed
FROM cand c JOIN g ON g.user_id = c.user_id AND g.due_day = CAST(c.due_utc AS DATE);

-- name: _rc_contacts
-- One row per contacted cart and policy. organic = bought later anyway (status converted, after the
-- message); abandoned = no valid purchase within 14 days. message_share = this cart's part of a message.
SELECT 'per_cart' AS policy, user_id, product_id, cart_month_utc, price_band, price_band_order,
       status = 'converted' AS organic, status = 'abandoned' AS abandoned, cart_price_valid, value,
       CAST(1 AS DECIMAL(38,18)) AS message_share
FROM q__rc_carts WHERE NOT bought_by_due AND NOT removed_by_due
UNION ALL
SELECT 'daily_bundle', user_id, product_id, cart_month_utc, price_band, price_band_order, organic, abandoned,
       cart_price_valid, value,
       CASE WHEN pos < k THEN unit ELSE CAST(1 AS DECIMAL(38,18)) - (k - 1) * unit END
FROM (SELECT *, status = 'converted' AS organic, status = 'abandoned' AS abandoned,
             COUNT(*) OVER (PARTITION BY user_id, due_day)                                AS k,
             ROW_NUMBER() OVER (PARTITION BY user_id, due_day ORDER BY product_id)        AS pos,
             CAST(1.0 / COUNT(*) OVER (PARTITION BY user_id, due_day) AS DECIMAL(38,18))  AS unit
      FROM q__rc_bundle WHERE listed);

-- name: _rc_share_check
-- Exact (decimal) checks of the message allocation: every daily-bundle message sums to exactly 1; per
-- policy, the shares summed by cart month x price band equal the policy total exactly.
WITH msg AS (SELECT c.user_id, b.due_day, SUM(c.message_share) AS s
        FROM q__rc_contacts c JOIN q__rc_bundle b USING (user_id, product_id)
        WHERE c.policy = 'daily_bundle' GROUP BY 1, 2),
seg AS (SELECT policy, SUM(s) AS by_segment FROM (SELECT policy, SUM(message_share) AS s FROM q__rc_contacts
                                                  GROUP BY policy, cart_month_utc, price_band_order) GROUP BY 1),
tot AS (SELECT policy, SUM(message_share) AS total FROM q__rc_contacts GROUP BY 1)
SELECT (SELECT COUNT(*) FROM msg WHERE s <> 1)                                            AS messages_not_summing_to_1,
       (SELECT COUNT(*) FROM seg JOIN tot USING (policy) WHERE by_segment <> total)       AS policies_segment_sum_differs,
       (SELECT typeof(SUM(message_share)) FROM q__rc_contacts)                            AS share_sum_type;

-- name: _rc_user
-- Per user, policy and price band: the bases of the whole-user bootstrap.
SELECT policy, user_id, price_band_order,
       COUNT(*)                                                      AS contacted_carts,
       COUNT(*) FILTER (WHERE organic)                               AS organic_later,
       COUNT(*) FILTER (WHERE abandoned)                             AS abandoned,
       COALESCE(SUM(value) FILTER (WHERE abandoned), 0)              AS value_abandoned,
       COALESCE(SUM(value) FILTER (WHERE organic), 0)                AS value_organic_later,
       SUM(message_share)                                            AS messages
FROM q__rc_contacts GROUP BY 1, 2, 3;

-- name: _rc_status_check
-- Method B for the 1-hour partition (independent of sql/09): first cart = earliest cart time of the
-- pair; next valid purchase strictly after it and first removal at or after it by join + MIN; the
-- 1-hour and 14-day rules as intervals; eligible = cart + 14 days <= last event.
WITH fc AS (SELECT user_id, product_id, MIN(event_time) AS cart_utc FROM events WHERE event_type = 'cart' GROUP BY 1, 2),
nx AS (
    SELECT fc.user_id, fc.product_id, fc.cart_utc,
           MIN(e.event_time) FILTER (WHERE e.event_type = 'purchase' AND e.is_valid_price AND e.event_time > fc.cart_utc) AS buy_utc,
           MIN(e.event_time) FILTER (WHERE e.event_type = 'remove_from_cart' AND e.event_time >= fc.cart_utc)            AS rm_utc
    FROM fc LEFT JOIN events e ON e.user_id = fc.user_id AND e.product_id = fc.product_id
                              AND e.event_type IN ('purchase', 'remove_from_cart')
    GROUP BY 1, 2, 3
),
s AS (
    SELECT *, COALESCE(buy_utc <= cart_utc + INTERVAL 1 HOUR, FALSE) AS bought_by_due,
           COALESCE(buy_utc <= cart_utc + INTERVAL 14 DAY, FALSE)    AS bought_in_window
    FROM nx WHERE cart_utc + INTERVAL 14 DAY <= (SELECT MAX(event_time) FROM events)
)
SELECT COUNT(*)                                                                          AS eligible,
       COUNT(*) FILTER (WHERE bought_by_due)                                             AS bought_by_due,
       COUNT(*) FILTER (WHERE NOT bought_by_due AND COALESCE(rm_utc <= cart_utc + INTERVAL 1 HOUR, FALSE)) AS removed_by_due,
       COUNT(*) FILTER (WHERE NOT bought_by_due AND NOT COALESCE(rm_utc <= cart_utc + INTERVAL 1 HOUR, FALSE)
                        AND bought_in_window)                                           AS organic_later,
       COUNT(*) FILTER (WHERE NOT bought_by_due AND NOT COALESCE(rm_utc <= cart_utc + INTERVAL 1 HOUR, FALSE)
                        AND NOT bought_in_window)                                       AS abandoned
FROM s;

-- name: rc_population
-- From eligible first carts to contacted carts, for both message policies.
WITH c AS (SELECT * FROM q__rc_carts), b AS (SELECT * FROM q__rc_bundle)
SELECT (SELECT COUNT(*) FROM c)                                                           AS eligible_first_carts,
       (SELECT COUNT(*) FROM c WHERE bought_by_due)                                      AS bought_within_first_hour,
       (SELECT COUNT(*) FROM c WHERE removed_by_due)                                     AS removed_within_first_hour,
       (SELECT COUNT(*) FROM c WHERE removed_by_due AND status = 'converted')            AS removed_then_bought_later,
       (SELECT COUNT(*) FROM c WHERE removed_by_due AND status = 'abandoned')            AS removed_abandoned,
       (SELECT ROUND(COALESCE(SUM(value), 0), 2) FROM c WHERE removed_by_due AND status = 'abandoned') AS removed_abandoned_value,
       (SELECT COUNT(*) FROM b)                                                          AS reminder_candidates,
       (SELECT COUNT(*) FROM b WHERE bought_before_send)                                 AS bundle_dropped_bought_before_send,
       (SELECT COUNT(*) FROM b WHERE removed_before_send)                                AS bundle_dropped_removed_before_send,
       (SELECT COUNT(*) FROM b WHERE listed)                                             AS bundle_listed_carts,
       (SELECT COUNT(DISTINCT (user_id, due_day)) FROM b)                                AS bundle_messages,
       (SELECT COUNT(DISTINCT user_id) FROM b)                                           AS users_with_a_candidate;

-- name: rc_totals
-- OBSERVED bases per message policy.
SELECT policy,
       COUNT(*)                                                            AS contacted_carts,
       COUNT(*) FILTER (WHERE organic)                                     AS organic_later,
       COUNT(*) FILTER (WHERE abandoned)                                   AS abandoned,
       COUNT(*) FILTER (WHERE abandoned AND cart_price_valid)              AS abandoned_valued,
       ROUND(COALESCE(SUM(value) FILTER (WHERE abandoned), 0), 2)          AS value_abandoned,
       ROUND(COALESCE(SUM(value) FILTER (WHERE organic), 0), 2)            AS value_organic_later,
       SUM(message_share)                                                  AS messages,
       COUNT(DISTINCT user_id)                                             AS users_contacted
FROM q__rc_contacts GROUP BY 1 ORDER BY CASE policy WHEN 'daily_bundle' THEN 1 ELSE 2 END;

-- name: rc_base
-- OBSERVED bases per policy x cart month x price band (the Excel model's data table).
SELECT policy, cart_month_utc, price_band_order, price_band,
       COUNT(*)                                                            AS contacted_carts,
       COUNT(*) FILTER (WHERE organic)                                     AS organic_later,
       COUNT(*) FILTER (WHERE abandoned)                                   AS abandoned,
       COUNT(*) FILTER (WHERE abandoned AND cart_price_valid)              AS abandoned_valued,
       ROUND(COALESCE(SUM(value) FILTER (WHERE abandoned), 0), 2)          AS value_abandoned,
       ROUND(COALESCE(SUM(value) FILTER (WHERE organic), 0), 2)            AS value_organic_later,
       SUM(message_share)                                                  AS messages
FROM q__rc_contacts GROUP BY 1, 2, 3, 4
ORDER BY CASE policy WHEN 'daily_bundle' THEN 1 ELSE 2 END, 2, 3;

-- name: rc_bundle_profile
-- How the daily bundle behaves: carts per message and the wait between a cart's due time and the send.
WITH m AS (SELECT user_id, due_day, COUNT(*) FILTER (WHERE listed) AS k FROM q__rc_bundle GROUP BY 1, 2),
w AS (SELECT wait_s / 3600.0 AS h FROM q__rc_bundle WHERE listed)
SELECT (SELECT COUNT(*) FROM m)                                                 AS messages,
       (SELECT ROUND(AVG(k), 4) FROM m)                                         AS mean_carts_per_message,
       (SELECT quantile_disc(k, 0.5) FROM m)                                    AS p50_carts_per_message,
       (SELECT quantile_disc(k, 0.9) FROM m)                                    AS p90_carts_per_message,
       (SELECT MAX(k) FROM m)                                                   AS max_carts_per_message,
       (SELECT ROUND(100.0 * COUNT(*) FILTER (WHERE k = 1) / COUNT(*), 4) FROM m) AS single_cart_messages_pct,
       (SELECT ROUND(100.0 * COUNT(*) FILTER (WHERE h = 0) / COUNT(*), 4) FROM w) AS listed_carts_sent_at_own_due_time_pct,
       (SELECT ROUND(quantile_cont(h, 0.5), 4) FROM w)                          AS p50_wait_hours,
       (SELECT ROUND(quantile_cont(h, 0.9), 4) FROM w)                          AS p90_wait_hours,
       (SELECT ROUND(MAX(h), 4) FROM w)                                         AS max_wait_hours;

-- name: rc_reference
-- OBSERVED reference figures used by the model (A1 revenue and A2 purchasing sessions, as Day 4; Day 6
-- totals of this run, so the workbook can reconcile its own partition).
SELECT (SELECT COUNT(*) FROM events WHERE event_type = 'purchase' AND is_valid_price)               AS valid_purchase_events,
       (SELECT COUNT(DISTINCT session_key) FROM events
         WHERE event_type = 'purchase' AND is_valid_price AND has_session)                             AS purchasing_sessions,
       ROUND((SELECT COUNT(*) FROM events WHERE event_type = 'purchase' AND is_valid_price)
             / (SELECT COUNT(DISTINCT session_key) FROM events
                 WHERE event_type = 'purchase' AND is_valid_price AND has_session), 6)                AS products_per_purchasing_session,
       (SELECT ROUND(SUM(CAST(price AS DECIMAL(18,2))), 2) FROM events
         WHERE event_type = 'purchase' AND is_valid_price)                                             AS est_revenue_all_months,
       (SELECT MIN(cart_utc) FROM q__rc_carts)                                                          AS first_eligible_cart_utc,
       (SELECT MAX(cart_utc) FROM q__rc_carts)                                                          AS last_eligible_cart_utc,
       (SELECT window_s FROM q__rc_params) // 86400                                                     AS window_days,
       (SELECT send_delay_s FROM q__rc_params)                                                          AS send_delay_s,
       (SELECT eligible FROM q_ab_summary)                                                              AS day6_eligible,
       (SELECT within_1_hour FROM q_ab_conversion_timing)                                               AS day6_within_1_hour,
       (SELECT abandoned FROM q_ab_summary)                                                             AS day6_abandoned,
       (SELECT leakage_at_cart_price FROM q_lk_summary)                                                 AS day6_value_at_risk;
