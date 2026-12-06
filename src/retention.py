"""
retention.py - Day 7: cohort retention, repeat purchase, RFM segments and profiles (SQL 12-16).

Approved decisions (2026-12-06; docs/metric_definitions.md §3d):
  D7-1 customer = user with >= 1 valid purchase; purchase occasion = purchasing session (A2);
       value = estimated revenue (A1)
  D7-2 cohort = month of the FIRST OBSERVED valid purchase (left-censored at 2019-10-01)
  D7-3 repeat purchase: censoring-aware grid (7 / 14 / 30 / 60 days); no headline window chosen here
  D7-4 tie-safe quintile scores for R and M (identical values -> identical scores); F = 1, 2, 3, 4+
  D7-5 six segments: Champions, Loyal, Potential Loyal, Recent One-time, At Risk, Lost
Units are buyers (one row per user), so binomial Wilson intervals apply; the user-clustered
bootstrap of Days 5-6 is not needed. Deferred (not implemented): price-change analysis (1B) and the
engagement-adjusted Day 5 comparison (E1).

Outputs (only if every validation passes): reports/day07_retention/*.csv and
reports/day07_retention_report.md. Reads data/processed/events_clean only.

Usage:   python -m src.retention          (or: python -m src.pipeline --steps verify,retention)
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from scipy.stats import norm

from src import config, stats
from src.audit_raw import _display_path, df_to_markdown
from src.clean import OUTPUT_NAME, Check, _ordered, _tidy
from src.day06_measure import connect
from src.kpis import SQL_DIR, run_sql_files

SQL_FILES = ["12_cohort_retention.sql", "13_repeat_purchase.sql", "14_rfm_base.sql",
             "15_rfm_segments.sql", "16_segment_profiles.sql"]
SEGMENTS = ["Champions", "Loyal", "Potential Loyal", "Recent One-time", "At Risk", "Lost"]   # D7-5, in rule order
REPEAT_WINDOWS = [7, 14, 30, 60]                                                              # D7-3 display grid


def _one(con, sql):
    return con.execute(sql).fetchone()[0]


# --------------------------------------------------------------------------- scoring (independent check)

def tie_safe_quintile(values: pd.Series, ascending: bool) -> pd.Series:
    """Python re-implementation of the SQL rule: 1 + min(4, 5 * (rank_min - 1) // (N - 1)).
    rank_min gives tied values the same rank, so tied values always share a score."""
    n = len(values)
    rank = values.rank(method="min", ascending=ascending).astype("int64")
    if n <= 1:
        return pd.Series(1, index=values.index, dtype="int64")
    return 1 + np.minimum(4, (5 * (rank - 1)) // (n - 1))


def segment_of(r: pd.Series, f: pd.Series, m: pd.Series) -> pd.Series:
    """D7-5 rules, first match wins (independent of the SQL CASE)."""
    out = np.select(
        [(f >= 3) & (r >= 4) & (m >= 4), (f >= 3) & (r >= 3), (f == 2) & (r >= 3), (f == 1) & (r >= 3), (f >= 2) & (r <= 2)],
        SEGMENTS[:5], default="Lost")
    return pd.Series(out, index=r.index)


# --------------------------------------------------------------------------- validation

def validate_sql(con, dirs: dict[str, Path | None]) -> list[Check]:
    checks: list[Check] = []
    add = lambda n, e, a: checks.append(Check(n, e, a))  # noqa: E731
    VP = "event_type = 'purchase' AND is_valid_price"

    buyers = _one(con, f"SELECT COUNT(DISTINCT user_id) FROM events WHERE {VP}")
    revenue = _one(con, f"SELECT CAST(COALESCE(SUM(CAST(price AS DECIMAL(18,2))), 0) AS VARCHAR) FROM events WHERE {VP}")
    sessions = _one(con, f"SELECT COUNT(DISTINCT session_key) FROM events WHERE {VP} AND has_session")

    # buyers, revenue, occasions (D7-1)
    add("buyers: one RFM row per buyer (D7-1)", buyers, _one(con, "SELECT COUNT(*) FROM q__rfm_base"))
    add("buyers: every buyer has a cohort", buyers, _one(con, "SELECT COUNT(*) FROM q__rt_cohorts"))
    add("revenue: sum of monetary = A1 estimated revenue", revenue, _one(con, "SELECT CAST(SUM(monetary) AS VARCHAR) FROM q__rfm_base"))
    add("frequency: sum = A2 purchasing sessions", sessions, _one(con, "SELECT SUM(frequency) FROM q__rfm_base"))
    add("frequency: every buyer has >= 1 purchasing session", 0, _one(con, "SELECT COUNT(*) FROM q__rfm_base WHERE frequency < 1"))
    add("recency: within [0, days in data]; monetary > 0", 0, _one(con, """
        SELECT COUNT(*) FROM q__rfm_base, q__rt_params p, (SELECT CAST(MIN(event_time) AS DATE) AS d0 FROM events) s
        WHERE recency_days < 0 OR recency_days > date_diff('day', s.d0, CAST(p.data_end_utc AS DATE)) OR monetary <= 0"""))

    # cohorts and retention (D7-2)
    add("cohorts: month-0 retained = cohort size for every cohort", 0, _one(con, """
        SELECT COUNT(*) FROM q_cohort_retention WHERE month_offset = 0 AND retained_buyers <> cohort_buyers"""))
    add("cohorts: sizes sum to buyers", buyers, _one(con, "SELECT SUM(cohort_buyers) FROM q_cohort_sizes"))
    add("retention: method A (join) = method B (per-user month lists) for every cell", 0, _one(con, """
        SELECT COUNT(*) FROM q_cohort_retention a FULL JOIN q__rt_retention_check b USING (cohort_month, month_offset)
        WHERE a.retained_buyers IS DISTINCT FROM b.retained_buyers"""))
    add("retention: 0 <= retained <= cohort size", 0, _one(con, """
        SELECT COUNT(*) FROM q_cohort_retention WHERE retained_buyers < 0 OR retained_buyers > cohort_buyers"""))
    add("retention: no cell after the last month of data (right-censoring)", 0, _one(con, """
        SELECT COUNT(*) FROM q_cohort_retention, q__rt_params p WHERE calendar_month > p.last_month_utc"""))
    add("active buyers by month = distinct buyers per event month", _one(con, f"""
        SELECT string_agg(m || '=' || n, ' ' ORDER BY m) FROM (
            SELECT strftime(event_time, '%Y-%m') AS m, COUNT(DISTINCT user_id) AS n FROM events WHERE {VP} GROUP BY 1)"""),
        _one(con, "SELECT string_agg(calendar_month || '=' || active_buyers, ' ' ORDER BY calendar_month) FROM q_cohort_active_buyers_by_month"))
    add("active buyers: new + returning = active", 0, _one(con, """
        SELECT COUNT(*) FROM q_cohort_active_buyers_by_month WHERE new_buyers + returning_buyers <> active_buyers"""))

    # repeat purchase (D7-3)
    add("repeat: method A (join + MIN) = method B (ASOF) for every buyer", 0, _one(con, """
        SELECT COUNT(*) FROM q__rt_second_join a FULL JOIN q__rt_second_asof b USING (user_id)
        WHERE a.second_utc IS DISTINCT FROM b.second_utc"""))
    add("repeat: second occasion strictly after the first", 0, _one(con, """
        SELECT COUNT(*) FROM q__rt_repeat WHERE second_utc IS NOT NULL AND second_utc <= first_utc"""))
    add("repeat: the second occasion is the earliest later one", 0, _one(con, """
        SELECT COUNT(*) FROM q__rt_repeat r JOIN q__rt_occasions o USING (user_id)
        WHERE o.occasion_utc > r.first_utc AND (r.second_utc IS NULL OR o.occasion_utc < r.second_utc)"""))
    add("repeat: repeated by data end + same-second-only = buyers with 2+ occasions", True, _one(con, """
        SELECT repeated_by_data_end + second_occasion_same_second_only = buyers_with_2plus_occasions FROM q_repeat_summary"""))
    add("repeat grid: eligible never increases with the window; 0 <= repeated <= eligible", True, _one(con, """
        SELECT bool_and(ok) FROM (SELECT repeated_within <= eligible_buyers AND repeated_within >= 0
            AND eligible_buyers <= COALESCE(LAG(eligible_buyers) OVER (ORDER BY window_days), eligible_buyers) AS ok
            FROM q_repeat_window_grid)"""))
    add("repeat grid: eligible + censored = buyers with a purchasing session", 0, _one(con, """
        SELECT COUNT(*) FROM q_repeat_window_grid, q_repeat_summary s
        WHERE eligible_buyers + censored_not_counted <> s.buyers_with_purchasing_session"""))

    # scores and segments (D7-4, D7-5)
    add("scores: R and M in 1..5, F in 1..4", 0, _one(con, """
        SELECT COUNT(*) FROM q__rfm_scored WHERE r_score NOT BETWEEN 1 AND 5 OR m_score NOT BETWEEN 1 AND 5 OR f_score NOT BETWEEN 1 AND 4"""))
    add("scores: tie-safe (identical recency -> identical R; identical monetary -> identical M)", 0, _one(con, """
        SELECT (SELECT COUNT(*) FROM (SELECT recency_days FROM q__rfm_scored GROUP BY 1 HAVING COUNT(DISTINCT r_score) > 1))
             + (SELECT COUNT(*) FROM (SELECT monetary FROM q__rfm_scored GROUP BY 1 HAVING COUNT(DISTINCT m_score) > 1))"""))
    add("scores: monotonic (more recent never lower R; more revenue never lower M)", 0, _one(con, """
        SELECT (SELECT COUNT(*) FROM (SELECT MIN(r_score) AS mn, LAG(MAX(r_score)) OVER (ORDER BY recency_days DESC) AS prev_mx
                                      FROM q__rfm_scored GROUP BY recency_days) WHERE mn < prev_mx)
             + (SELECT COUNT(*) FROM (SELECT MIN(m_score) AS mn, LAG(MAX(m_score)) OVER (ORDER BY monetary) AS prev_mx
                                      FROM q__rfm_scored GROUP BY monetary) WHERE mn < prev_mx)"""))
    add("segments: exactly the six approved segments", SEGMENTS,
        [r[0] for r in con.execute("SELECT segment FROM q_rfm_segments ORDER BY segment_order").fetchall()])
    add("segments: partition the buyers (one segment each; counts sum to buyers)", f"{buyers}/{buyers}", _one(con, """
        SELECT (SELECT COUNT(DISTINCT user_id) FROM q__rfm_scored WHERE segment IS NOT NULL) || '/' ||
               (SELECT SUM(buyers) FROM q_rfm_segments)"""))
    add("segments: revenue sums exactly to A1 revenue", revenue, _one(con, "SELECT CAST(SUM(revenue) AS VARCHAR) FROM q_rfm_segments"))
    add("rf grid and frequency table sum to buyers and revenue", f"{buyers}/{revenue}/{buyers}/{revenue}", _one(con, """
        SELECT (SELECT SUM(buyers) FROM q_rfm_rf_grid) || '/' || (SELECT SUM(revenue) FROM q_rfm_rf_grid) || '/' ||
               (SELECT SUM(buyers) FROM q_rfm_frequency_distribution) || '/' || (SELECT SUM(revenue) FROM q_rfm_frequency_distribution)"""))

    # profiles
    add("profiles: buyers, sessions and revenue per segment = rfm_segments", 0, _one(con, """
        SELECT COUNT(*) FROM q_rfm_segments s LEFT JOIN q_segment_profiles p USING (segment_order)
        WHERE s.buyers > 0 AND (p.buyers IS DISTINCT FROM s.buyers OR p.revenue IS DISTINCT FROM s.revenue)"""))
    add("profiles: purchasing sessions sum to A2", sessions, _one(con, "SELECT SUM(purchasing_sessions) FROM q_segment_profiles"))
    add("profiles: price-band revenue sums to each segment's revenue (exact)", 0, _one(con, """
        SELECT COUNT(*) FROM q_rfm_segments s LEFT JOIN (SELECT segment_order, SUM(revenue) r FROM q_segment_price_band_mix GROUP BY 1) m
        USING (segment_order) WHERE s.buyers > 0 AND m.r IS DISTINCT FROM s.revenue"""))
    add("profiles: purchase rows = valid purchase events", _one(con, f"SELECT COUNT(*) FROM events WHERE {VP}"),
        _one(con, "SELECT SUM(valid_purchase_events) FROM q_segment_profiles"))

    # reconciliation with earlier days (real-data runs)
    d4, d5 = dirs.get("day4"), dirs.get("day5")
    if d4 is not None and (d4 / "kpi_overview.csv").is_file():
        o = pd.read_csv(d4 / "kpi_overview.csv").iloc[0]
        add("Day 4: buyers", int(o.buyers), buyers)
        add("Day 4: purchasing sessions (A2)", int(o.purchasing_sessions), sessions)
        add("Day 4: estimated revenue (A1) = segment revenue total", f"{o.est_revenue:.2f}",
            _one(con, "SELECT CAST(SUM(revenue) AS VARCHAR) FROM q_rfm_segments"))
    if d4 is not None and (d4 / "monthly_kpis.csv").is_file():
        m = pd.read_csv(d4 / "monthly_kpis.csv", dtype={"month_utc": str})
        add("Day 4: monthly buyers = active buyers by month", " ".join(f"{a}={b}" for a, b in zip(m.month_utc, m.buyers)),
            _one(con, "SELECT string_agg(calendar_month || '=' || active_buyers, ' ' ORDER BY calendar_month) FROM q_cohort_active_buyers_by_month"))
    if d5 is not None and (d5 / "price_band_products.csv").is_file():
        add("Day 5: products per price band identical", _one(con, f"""
            SELECT string_agg(segment || '=' || products, ' ' ORDER BY segment) FROM read_csv('{d5.as_posix()}/price_band_products.csv')"""),
            _one(con, """SELECT string_agg(seg || '=' || n, ' ' ORDER BY seg) FROM (
                SELECT COALESCE('band_' || band, 'no valid price') AS seg, COUNT(*) AS n FROM q__rt_product_band GROUP BY 1)"""))
    return checks


def validate_scores(scored: pd.DataFrame) -> list[Check]:
    """Independent Python recomputation of scores and segments from the RFM base values."""
    r = tie_safe_quintile(scored.recency_days, ascending=False)
    m = tie_safe_quintile(scored.monetary_cents, ascending=True)
    f = scored.frequency.clip(upper=4)
    seg = segment_of(r, f, m)
    return [
        Check("scores: SQL R / F / M scores = independent Python recomputation (pandas rank)", 0,
              int(((r != scored.r_score) | (f != scored.f_score) | (m != scored.m_score)).sum())),
        Check("segments: SQL segment = independent Python rule evaluation", 0, int((seg != scored.segment).sum())),
    ]


# --------------------------------------------------------------------------- statistics (buyers are independent units)

def build_stats(tables: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    rows = []
    for r in tables["cohort_retention"].itertuples():
        if r.month_offset >= 1:
            rows.append(("retention", f"retention {r.cohort_month} +{r.month_offset}", r.retained_buyers, r.cohort_buyers))
    for r in tables["repeat_window_grid"].itertuples():
        rows.append(("repeat", f"repeat within {r.window_days} days", r.repeated_within, r.eligible_buyers))
    df = pd.DataFrame(rows, columns=["group", "metric", "numerator", "denominator"])
    k, n = df.numerator.to_numpy(float), df.denominator.to_numpy(float)
    df["rate"] = np.where(n > 0, k / np.where(n > 0, n, 1), np.nan)
    df["ci_low"], df["ci_high"] = stats.wilson_ci(k, n)

    # month-1 retention, adjacent cohorts (two independent groups of buyers): two-proportion z, BH, F7
    m1 = tables["cohort_retention"].query("month_offset == 1").reset_index(drop=True)
    comps = []
    for a, b in zip(m1.index[1:], m1.index[:-1]):
        ka, na, kb, nb = m1.retained_buyers[a], m1.cohort_buyers[a], m1.retained_buyers[b], m1.cohort_buyers[b]
        pa, pb = ka / na, kb / nb
        se = np.sqrt(pa * (1 - pa) / na + pb * (1 - pb) / nb)
        z = (pa - pb) / se if se > 0 else np.nan
        h = norm.ppf(1 - stats.ALPHA / 2) * se
        comps.append({"comparison": f"month-1 retention: cohort {m1.cohort_month[a]} vs {m1.cohort_month[b]}",
                      "family": "cohort:month1_retention", "rate_a": pa, "rate_b": pb, "diff_pp": 100 * (pa - pb),
                      "diff_ci_low_pp": 100 * (pa - pb - h), "diff_ci_high_pp": 100 * (pa - pb + h), "se_pp": 100 * se, "z": z})
    c = pd.DataFrame(comps)
    if len(c):
        c["log10_p_value"] = stats.log10_two_sided_p(c.z)
        c["log10_p_adj_bh"] = stats.bh_adjust_log10(c.log10_p_value.to_numpy())
        with np.errstate(under="ignore"):
            c["p_value"], c["p_adj_bh"] = 10.0 ** c.log10_p_value, 10.0 ** c.log10_p_adj_bh
        c["significant_bh"] = c.log10_p_adj_bh < np.log10(stats.ALPHA)
        c["meaningful"] = c.significant_bh & (c.diff_pp.abs() >= stats.PRACTICAL_PP)
    return df, c


def validate_stats(rates: pd.DataFrame, comps: pd.DataFrame) -> list[Check]:
    c: list[Check] = []
    ok = np.isfinite(rates.ci_low) & np.isfinite(rates.ci_high) & (rates.ci_low <= rates.rate) & (rates.rate <= rates.ci_high) \
        & rates.ci_low.between(0, 1) & rates.ci_high.between(0, 1)
    c.append(Check("Wilson CIs: finite, contain the estimate, within [0, 1]", 0, int((~ok).sum())))
    if len(comps):
        lp, la = comps.log10_p_value, comps.log10_p_adj_bh
        c.append(Check("comparisons: SE > 0; log10 p valid; BH-adjusted >= raw", 0, int((~(
            (comps.se_pp > 0) & np.isfinite(lp) & np.isfinite(la) & (lp <= 0) & (la <= 0) & (la >= lp - 1e-12))).sum())))
        c.append(Check("comparisons: 'meaningful' = BH-significant AND |difference| >= 1 pp", 0, int((comps.meaningful != (
            (la < np.log10(stats.ALPHA)) & (comps.diff_pp.abs() >= stats.PRACTICAL_PP))).sum())))
        shown = [stats.format_p(v) for v in list(comps.p_value) + list(comps.p_adj_bh)]
        c.append(Check("report: no p-value displayed as zero", 0, sum(1 for t in shown if t.replace("0", "").replace(".", "") == "")))
    return c


# --------------------------------------------------------------------------- report

SECTIONS = [
    ("2. First-observed purchase cohorts", "cohort_sizes"),
    ("2. Cohort retention (buyers purchasing again in calendar month cohort + offset)", "cohort_retention"),
    ("2. New vs returning buyers per month (UTC)", "cohort_active_buyers_by_month"),
    ("3. Repeat purchase: summary", "repeat_summary"),
    ("3. Repeat purchase within N days of the first purchase (censoring-aware)", "repeat_window_grid"),
    ("4. RFM inputs", "rfm_base_summary"),
    ("4. Purchase frequency (purchasing sessions in the observed period)", "rfm_frequency_distribution"),
    ("4. Score boundaries (tie-safe quintiles for R and M)", "rfm_score_bounds"),
    ("4. RFM segments", "rfm_segments"),
    ("4. Recency × frequency grid", "rfm_rf_grid"),
    ("5. Segment profiles", "segment_profiles"),
    ("5. Segment revenue by price band", "segment_price_band_mix"),
    ("5. Top 3 categories per segment (by revenue)", "segment_top_categories"),
]

READING = """
## How to read this report
The **specific findings** are written in `reports/day07_findings.md` **after** the real results have been reviewed.

- **First-observed purchase cohorts:** the data start on 2019-10-01. A "new" October buyer may have bought before October, so the October cohort mixes new and existing customers (left-censoring). Later cohorts are cleaner but have fewer months observed.
- **Right-censoring:** each cohort is followed only to January 2020, so the table is a triangle; the January cohort has no follow-up month. Repeat rates in the window grid count only buyers with the full window observed.
- **Purchase occasion:** a purchasing session (A2), not a verified order. Repeat = a second purchasing session strictly later than the first.
- **RFM scores are relative** to this store's buyers in a 4-month period. Tie-safe quintiles: identical values always share a score, so score groups can be unequal in size (see the score boundaries). Frequency is scored 1 / 2 / 3 / 4+ because most buyers buy once.
- **Segments describe, they don't predict:** a buyer in "Lost" may simply buy rarely. Segment differences are associations; no causes are claimed.
- **Statistics:** buyers are independent units, so Wilson 95% intervals are used. Adjacent cohorts' month-1 retention is compared with two-proportion z-tests, Benjamini–Hochberg within the family; meaningful = BH-adjusted p < 0.05 **and** \\|difference\\| ≥ 1 percentage point. p < 0.0001 is shown as "<0.0001".
- All times UTC. Money in the dataset's currency.
"""


def _key_facts(t: dict, rates: pd.DataFrame) -> list[str]:
    """Factual sentences from the computed tables only (no interpretation)."""
    b, rs, fq = t["rfm_base_summary"].iloc[0], t["repeat_summary"].iloc[0], t["rfm_frequency_distribution"]
    one = fq[fq.f_score == 1].iloc[0] if (fq.f_score == 1).any() else None
    facts = [f"{int(b.buyers):,} buyers, {int(b.purchasing_sessions):,} purchasing sessions, estimated revenue "
             f"{float(b.revenue):,.2f}; mean {b.mean_frequency:.2f} purchasing sessions per buyer."]
    if one is not None:
        facts.append(f"{one.share_of_buyers_pct:.2f}% of buyers made exactly one purchasing session; they account for "
                     f"{one.share_of_revenue_pct:.2f}% of revenue.")
    facts.append(f"{int(rs.repeated_by_data_end):,} buyers ({rs.repeated_by_data_end_pct:.2f}%) made a second purchasing session "
                 f"by the end of the data (not censoring-adjusted; see the window grid).")
    for r in rates[rates.group == "repeat"].itertuples():
        facts.append(f"{r.metric.capitalize()}: **{100 * r.rate:.2f}%** (95% CI {100 * r.ci_low:.2f}–{100 * r.ci_high:.2f}%) "
                     f"of {int(r.denominator):,} buyers with the full window observed.")
    for s in t["rfm_segments"].itertuples():
        facts.append(f"{s.segment}: {int(s.buyers):,} buyers ({s.share_of_buyers_pct:.2f}%), "
                     f"{s.share_of_revenue_pct:.2f}% of revenue.")
    return facts


def write_report(path: Path, ok: bool, checks, tables, rates, comps, secs) -> None:
    n_pass = sum(c.passed for c in checks)
    lines = ["# Day 7 Cohort Retention, Repeat Purchase and RFM Segments", "",
             "Generated by `python -m src.retention` from `sql/12`–`sql/16`. Approved decisions: "
             "`docs/metric_definitions.md` §3d.", "",
             f"**Validation: {'PASSED' if ok else 'FAILED'}** ({n_pass}/{len(checks)} checks)"
             + ("." if ok else ": **results not published**; previous outputs left unchanged."), "",
             f"- DuckDB {duckdb.__version__} · total {secs:,.1f}s · CSVs: `reports/day07_retention/`"]
    if ok:
        lines += ["", "## 1. Key facts (observed; interpretation follows in `reports/day07_findings.md`)", ""]
        lines += [f"- {f}" for f in _key_facts(tables, rates)]
        show = rates.copy()
        for c in ["rate", "ci_low", "ci_high"]:
            show[c] = (100 * show[c]).round(4)
        lines += ["", "## Rates with Wilson 95% confidence intervals", "",
                  df_to_markdown(show.rename(columns={"rate": "rate_pct", "ci_low": "ci_low_pct", "ci_high": "ci_high_pct"}))]
        for title, key in SECTIONS:
            lines += ["", f"## {title}", "", df_to_markdown(tables[key])]
        if len(comps):
            sub = comps[["comparison", "rate_a", "rate_b", "diff_pp", "diff_ci_low_pp", "diff_ci_high_pp",
                         "p_value", "p_adj_bh", "significant_bh", "meaningful"]].copy()
            sub[["rate_a", "rate_b"]] = (100 * sub[["rate_a", "rate_b"]]).round(4)
            sub[["diff_pp", "diff_ci_low_pp", "diff_ci_high_pp"]] = sub[["diff_pp", "diff_ci_low_pp", "diff_ci_high_pp"]].round(4)
            sub["p_value"], sub["p_adj_bh"] = sub.p_value.map(stats.format_p), sub.p_adj_bh.map(stats.format_p)
            lines += ["", "## Tests: cohort:month1_retention", "",
                      df_to_markdown(sub.rename(columns={"rate_a": "rate_a_pct", "rate_b": "rate_b_pct"}))]
        lines += [READING]
    lines += ["", "## Validations", "", df_to_markdown(pd.DataFrame([{
        "#": i, "check": c.name, "result": "PASS" if c.passed else "**FAIL**",
        "expected": str(c.expected), "actual": str(c.actual)} for i, c in enumerate(checks, start=1)]))]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- orchestration

def run_retention(clean_dir: Path, out_md: Path, csv_dir: Path, dirs: dict[str, Path | None],
                  tmp_dir: Path | None = None, sql_dir: Path = SQL_DIR) -> bool:
    t0 = time.perf_counter()
    con = connect(clean_dir, tmp_dir or (config.INTERIM_DIR / "duckdb_tmp"))
    try:
        print("running SQL 12-16 ...", file=sys.stderr, flush=True)
        names = run_sql_files(con, sql_dir, SQL_FILES)
        print("validating ...", file=sys.stderr, flush=True)
        checks = validate_sql(con, dirs)
        public = [n for n in names if not n.startswith("_")]
        tables = {n: _tidy(_ordered(con.execute(f"SELECT * FROM q_{n}").df())) for n in public}
        scored = con.execute("""SELECT user_id, recency_days, frequency, CAST(monetary * 100 AS BIGINT) AS monetary_cents,
                                       r_score, f_score, m_score, segment FROM q__rfm_scored ORDER BY user_id""").df()
    finally:
        con.close()
    checks += validate_scores(scored)
    rates, comps = build_stats(tables)
    checks += validate_stats(rates, comps)
    ok = all(c.passed for c in checks)

    csv_dir.mkdir(parents=True, exist_ok=True)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    if ok:
        for old in csv_dir.glob("*.csv"):
            old.unlink()
        for n in public:
            tables[n].to_csv(csv_dir / f"{n}.csv", index=False)
        rates.to_csv(csv_dir / "rates_with_ci.csv", index=False)
        comps.to_csv(csv_dir / "comparisons.csv", index=False)
    pd.DataFrame([{"validation": c.name, "expected": str(c.expected), "actual": str(c.actual),
                   "result": "PASS" if c.passed else "FAIL"} for c in checks]).to_csv(csv_dir / "00_validations.csv", index=False)
    write_report(out_md, ok, checks, tables, rates, comps, time.perf_counter() - t0)
    print(f"validation {'PASSED' if ok else 'FAILED'}: {sum(c.passed for c in checks)}/{len(checks)} checks. "
          f"Report: {_display_path(out_md)}", file=sys.stderr)
    return ok


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Day 7 cohort retention, repeat purchase and RFM segments.")
    p.add_argument("--clean-dir", default=str(config.PROCESSED_DIR / OUTPUT_NAME))
    p.add_argument("--out", default=str(config.REPORTS_DIR / "day07_retention_report.md"))
    p.add_argument("--csv-dir", default=str(config.REPORTS_DIR / "day07_retention"))
    p.add_argument("--day4-dir", default=str(config.REPORTS_DIR / "day04_kpis"), help="'' to skip")
    p.add_argument("--day5-dir", default=str(config.REPORTS_DIR / "day05_funnel"), help="'' to skip")
    a = p.parse_args(argv)
    dirs = {k: (Path(v) if v else None) for k, v in [("day4", a.day4_dir), ("day5", a.day5_dir)]}
    if not run_retention(Path(a.clean_dir), Path(a.out), Path(a.csv_dir), dirs):
        sys.exit("Retention validation FAILED - results not published. See the report; do not proceed.")


if __name__ == "__main__":
    main()
