-- =============================================================================
-- 16_segment_profiles.sql
-- Business question: What do the RFM segments buy, and how do their baskets differ?
-- Per segment: order-proxy value (A2 purchasing sessions), revenue mix by price band (Day 5 rule)
-- and the top 3 categories by revenue. Descriptive only. Requires sql/12-15 (same connection).
-- =============================================================================

-- name: _rt_product_band
-- Same rule as sql/08 (Day 5): median positive price per product, quintiles across products.
WITH pp AS (SELECT product_id, median(price) FILTER (WHERE price > 0) AS median_price FROM events GROUP BY product_id),
b AS (SELECT quantile_cont(median_price, [0.2, 0.4, 0.6, 0.8]) AS b FROM pp WHERE median_price IS NOT NULL)
SELECT pp.product_id, pp.median_price,
       CASE WHEN pp.median_price IS NULL THEN NULL
            WHEN pp.median_price <= b.b[1] THEN 1 WHEN pp.median_price <= b.b[2] THEN 2
            WHEN pp.median_price <= b.b[3] THEN 3 WHEN pp.median_price <= b.b[4] THEN 4 ELSE 5 END AS band
FROM pp, b;

-- name: _rt_segment_purchases
SELECT s.segment_order, s.segment, e.user_id, e.product_id, e.category_id,
       COALESCE('band_' || pb.band, 'no valid price') AS price_band, COALESCE(pb.band, 6) AS price_band_order,
       CAST(e.price AS DECIMAL(18,2)) AS price
FROM events e
JOIN q__rfm_scored s USING (user_id)
JOIN q__rt_product_band pb ON pb.product_id = e.product_id
WHERE e.event_type = 'purchase' AND e.is_valid_price;

-- name: segment_profiles
WITH p AS (
    SELECT segment_order, COUNT(*) AS valid_purchase_events, COUNT(DISTINCT product_id) AS distinct_products_purchased
    FROM q__rt_segment_purchases GROUP BY 1
)
SELECT s.segment_order, s.segment,
       COUNT(*)                                                    AS buyers,
       SUM(s.frequency)                                            AS purchasing_sessions,
       SUM(s.monetary)                                             AS revenue,
       ROUND(SUM(s.monetary) / NULLIF(SUM(s.frequency), 0), 2)     AS aov_proxy,
       ROUND(1.0 * p.valid_purchase_events / NULLIF(SUM(s.frequency), 0), 3) AS purchase_rows_per_session,
       p.valid_purchase_events,
       p.distinct_products_purchased,
       ROUND(AVG(s.recency_days), 2)                               AS mean_recency_days,
       median(s.monetary)                                          AS median_revenue_per_buyer
FROM q__rfm_scored s JOIN p USING (segment_order)
GROUP BY s.segment_order, s.segment, p.valid_purchase_events, p.distinct_products_purchased ORDER BY 1;

-- name: segment_price_band_mix
SELECT segment_order, segment, price_band_order, price_band,
       COUNT(*)                                                                     AS valid_purchase_events,
       SUM(price)                                                                   AS revenue,
       ROUND(100.0 * SUM(price) / SUM(SUM(price)) OVER (PARTITION BY segment_order), 4) AS share_of_segment_revenue_pct
FROM q__rt_segment_purchases GROUP BY 1, 2, 3, 4 ORDER BY 1, 3;

-- name: segment_top_categories
WITH c AS (
    SELECT segment_order, segment, category_id, SUM(price) AS revenue, COUNT(*) AS valid_purchase_events
    FROM q__rt_segment_purchases GROUP BY 1, 2, 3
),
r AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY segment_order ORDER BY revenue DESC, category_id) AS category_rank,
           ROUND(100.0 * revenue / SUM(revenue) OVER (PARTITION BY segment_order), 4)  AS share_of_segment_revenue_pct
    FROM c
)
SELECT segment_order, segment, category_rank, CAST(category_id AS VARCHAR) AS category_id, revenue,
       share_of_segment_revenue_pct, valid_purchase_events
FROM r WHERE category_rank <= 3 ORDER BY 1, 3;
