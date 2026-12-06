-- =============================================================================
-- 15_rfm_segments.sql
-- Business question: Which customer groups carry the revenue, and which are lapsing?
-- Approved decisions (2026-12-06, docs/metric_definitions.md §3d):
--   D7-4 TIE-SAFE quintile scores for Recency and Monetary, in exact integer arithmetic:
--          score = 1 + LEAST(4, (5 * (RANK() - 1)) // (N - 1))
--        RANK() gives identical values the same rank, so identical values ALWAYS get identical
--        scores (ties can make score groups unequal in size; that is accepted and reported).
--        R: ranked from oldest to most recent purchase (5 = most recent).
--        M: ranked from lowest to highest revenue (5 = highest).
--        F: purchasing sessions 1, 2, 3, 4+ -> score 1-4 (quintiles fail: most buyers buy once).
--   D7-5 six segments, rules applied in this order (first match wins), so they partition buyers:
--        Champions        F >= 3 AND R >= 4 AND M >= 4
--        Loyal            F >= 3 AND R >= 3
--        Potential Loyal  F  = 2 AND R >= 3
--        Recent One-time  F  = 1 AND R >= 3
--        At Risk          F >= 2 AND R <= 2
--        Lost             F  = 1 AND R <= 2   (the remaining buyers)
--   Scores are RELATIVE to this store's buyers in Oct 2019 - Jan 2020, not absolute standards.
-- =============================================================================

-- name: _rfm_scored
WITH n AS (SELECT COUNT(*) AS n FROM q__rfm_base),
s AS (
    SELECT b.*,
           1 + LEAST(4, COALESCE((5 * (RANK() OVER (ORDER BY recency_days DESC) - 1)) // NULLIF(n.n - 1, 0), 0)) AS r_score,
           CAST(LEAST(frequency, 4) AS INTEGER)                                                              AS f_score,
           1 + LEAST(4, COALESCE((5 * (RANK() OVER (ORDER BY monetary ASC) - 1)) // NULLIF(n.n - 1, 0), 0))     AS m_score
    FROM q__rfm_base b, n
)
SELECT s.*,
       CASE WHEN f_score >= 3 AND r_score >= 4 AND m_score >= 4 THEN 'Champions'
            WHEN f_score >= 3 AND r_score >= 3                  THEN 'Loyal'
            WHEN f_score  = 2 AND r_score >= 3                  THEN 'Potential Loyal'
            WHEN f_score  = 1 AND r_score >= 3                  THEN 'Recent One-time'
            WHEN f_score >= 2 AND r_score <= 2                  THEN 'At Risk'
            ELSE 'Lost' END AS segment,
       CASE WHEN f_score >= 3 AND r_score >= 4 AND m_score >= 4 THEN 1
            WHEN f_score >= 3 AND r_score >= 3                  THEN 2
            WHEN f_score  = 2 AND r_score >= 3                  THEN 3
            WHEN f_score  = 1 AND r_score >= 3                  THEN 4
            WHEN f_score >= 2 AND r_score <= 2                  THEN 5
            ELSE 6 END AS segment_order
FROM s;

-- name: rfm_score_bounds
-- The value range behind each score (shows where ties moved a boundary).
SELECT 'R' AS score_type, r_score AS score, COUNT(*) AS buyers,
       CAST(MIN(recency_days) AS DECIMAL(18,2)) AS min_value, CAST(MAX(recency_days) AS DECIMAL(18,2)) AS max_value,
       1 AS ord
FROM q__rfm_scored GROUP BY r_score
UNION ALL
SELECT 'F', f_score, COUNT(*), MIN(frequency), MAX(frequency), 2 FROM q__rfm_scored GROUP BY f_score
UNION ALL
SELECT 'M', m_score, COUNT(*), MIN(monetary), MAX(monetary), 3 FROM q__rfm_scored GROUP BY m_score
ORDER BY ord, score;

-- name: rfm_segments
WITH t AS (SELECT COUNT(*) AS buyers, SUM(monetary) AS revenue FROM q__rfm_scored),
seg AS (SELECT * FROM (VALUES
    (1, 'Champions',       'F >= 3 AND R >= 4 AND M >= 4'),
    (2, 'Loyal',           'F >= 3 AND R >= 3 (not Champions)'),
    (3, 'Potential Loyal', 'F = 2 AND R >= 3'),
    (4, 'Recent One-time', 'F = 1 AND R >= 3'),
    (5, 'At Risk',         'F >= 2 AND R <= 2'),
    (6, 'Lost',            'F = 1 AND R <= 2')) v(segment_order, segment, rule))
SELECT seg.segment_order, seg.segment, seg.rule,
       COUNT(s.user_id)                                                AS buyers,
       ROUND(100.0 * COUNT(s.user_id) / t.buyers, 4)                   AS share_of_buyers_pct,
       COALESCE(SUM(s.monetary), 0)                                    AS revenue,
       ROUND(100.0 * COALESCE(SUM(s.monetary), 0) / t.revenue, 4)      AS share_of_revenue_pct,
       ROUND(SUM(s.monetary) / NULLIF(COUNT(s.user_id), 0), 2)         AS revenue_per_buyer,
       ROUND(AVG(s.recency_days), 2)                                   AS mean_recency_days,
       ROUND(AVG(s.frequency), 4)                                      AS mean_purchasing_sessions
FROM seg CROSS JOIN t LEFT JOIN q__rfm_scored s ON s.segment = seg.segment
GROUP BY seg.segment_order, seg.segment, seg.rule, t.buyers, t.revenue ORDER BY 1;

-- name: rfm_rf_grid
-- Buyers and revenue by Recency x Frequency score (for the dashboard heat map).
SELECT r_score, f_score, COUNT(*) AS buyers, SUM(monetary) AS revenue
FROM q__rfm_scored GROUP BY 1, 2 ORDER BY 1, 2;
