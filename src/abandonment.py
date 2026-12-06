"""
abandonment.py - Day 6, step 6.3: cart abandonment, revenue leakage, cart removals (SQL 09-11).

Approved decisions (2026-12-06; docs/metric_definitions.md §3c):
  D6-1 unit = first cart per user x product      D6-2 window = 14 days, complete follow-up only
  D6-3 merged copies are not units               D6-4 value at cart price (+ latest valid price)
  D6-5 removals (1A) implemented; price changes (1B) await two thresholds from the user
  D6-6 segment comparisons are pair vs pair (each carted pair has exactly one segment), never
       session "touched vs rest"; user-clustered bootstrap, BH, F7 (>= 1 pp AND significant)
Censored carts (follow-up < 14 days) are NEVER classified as abandoned.

Outputs (only if every validation passes): reports/day06_abandonment/*.csv and
reports/day06_abandonment_report.md. Reads data/processed/events_clean only.

Usage:   python -m src.abandonment          (or: python -m src.pipeline --steps verify,abandonment)
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from src import config, stats
from src.audit_raw import _display_path, df_to_markdown
from src.clean import OUTPUT_NAME, Check, _ordered, _tidy
from src.day06_measure import connect
from src.kpis import SQL_DIR, run_sql_files

SQL_FILES = ["09_cart_abandonment.sql", "10_revenue_leakage.sql", "11_cart_removals.sql"]
WINDOW_DAYS = 14                         # approved D6-2 (2026-12-06); asserted against the SQL
FAMILIES = ["category", "price_band", "brand"]
NO_BAND = "no valid price"               # products without a valid price can never convert: not tested


def _one(con, sql):
    return con.execute(sql).fetchone()[0]


# --------------------------------------------------------------------------- validation

def validate_sql(con, dirs: dict[str, Path | None]) -> list[Check]:
    checks: list[Check] = []
    add = lambda n, e, a: checks.append(Check(n, e, a))  # noqa: E731
    P = "q__ab_pairs"

    add("window = approved 14 days (D6-2)", WINDOW_DAYS, _one(con, "SELECT window_days FROM q__ab_params"))
    add("unit B: one first cart per user x product", _one(con, "SELECT COUNT(*) FROM (SELECT DISTINCT user_id, product_id FROM events WHERE event_type = 'cart')"),
        _one(con, f"SELECT COUNT(*) FROM {P}"))
    add("unit B: no pair lost in segment joins", _one(con, "SELECT COUNT(*) FROM q__ab_first_carts"), _one(con, f"SELECT COUNT(*) FROM {P}"))
    add("unit B: first cart is the earliest cart of its pair", 0, _one(con, f"""
        SELECT COUNT(*) FROM {P} p JOIN events e ON e.user_id = p.user_id AND e.product_id = p.product_id
        WHERE e.event_type = 'cart' AND e.event_time < p.cart_utc"""))

    # matching (strictly later, same user and product, earliest; two independent methods)
    add("matching: method A (ASOF) = method B (join + MIN) for every pair", 0, _one(con, """
        SELECT COUNT(*) FROM q__ab_match_asof a JOIN q__ab_match_join b USING (user_id, product_id)
        WHERE a.next_purchase_utc IS DISTINCT FROM b.next_purchase_utc"""))
    add("matching: no matched purchase at or before the first cart", 0, _one(con, f"""
        SELECT COUNT(*) FROM {P} WHERE next_purchase_utc IS NOT NULL AND next_purchase_utc <= cart_utc"""))
    add("matching: the match is the earliest later valid purchase", 0, _one(con, f"""
        SELECT COUNT(*) FROM {P} p JOIN q__ab_purchases u ON u.user_id = p.user_id AND u.product_id = p.product_id
        WHERE u.event_time > p.cart_utc AND (p.next_purchase_utc IS NULL OR u.event_time < p.next_purchase_utc)"""))

    # status: censoring never classified; partition; window logic
    add("status: converted + abandoned + censored = all first carts", _one(con, f"SELECT COUNT(*) FROM {P}"),
        _one(con, f"SELECT COUNT(*) FILTER (WHERE status IN ('converted', 'abandoned', 'censored')) FROM {P}"))
    add("censoring: every classified pair has >= 14 days of follow-up", 0, _one(con, f"""
        SELECT COUNT(*) FROM {P}, q__ab_params w WHERE status IN ('converted', 'abandoned') AND followup_s < w.window_s"""))
    add("censoring: every pair with < 14 days of follow-up is censored (never abandoned)", 0, _one(con, f"""
        SELECT COUNT(*) FROM {P}, q__ab_params w WHERE followup_s < w.window_s AND status <> 'censored'"""))
    add("converted: purchase strictly after the cart and within 14 days", 0, _one(con, f"""
        SELECT COUNT(*) FROM {P}, q__ab_params w WHERE status = 'converted' AND NOT (delay_s > 0 AND delay_s <= w.window_s)"""))
    add("abandoned: no valid purchase of the product within 14 days", 0, _one(con, f"""
        SELECT COUNT(*) FROM {P}, q__ab_params w WHERE status = 'abandoned' AND delay_s IS NOT NULL AND delay_s <= w.window_s"""))
    add("bought-after-window pairs are a subset of abandoned", 0, _one(con, f"""
        SELECT COUNT(*) FROM {P} WHERE bought_after_window AND status <> 'abandoned'"""))

    # removals
    add("removals: only eligible pairs, at/after the cart, within 14 days", 0, _one(con, f"""
        SELECT COUNT(*) FROM {P}, q__ab_params w WHERE removed_in_window
           AND NOT (eligible AND removal_delay_s >= 0 AND removal_delay_s <= w.window_s)"""))
    add("removals: first removal is the earliest at/after the cart", 0, _one(con, f"""
        SELECT COUNT(*) FROM {P} p JOIN events e ON e.user_id = p.user_id AND e.product_id = p.product_id
        WHERE e.event_type = 'remove_from_cart' AND e.event_time >= p.cart_utc
          AND (p.first_removal_utc IS NULL OR e.event_time < p.first_removal_utc)"""))
    add("removals: 2x2 table sums to eligible pairs", True, _one(con, """
        SELECT removed_converted + removed_abandoned + not_removed_converted + not_removed_abandoned = eligible
           AND removed_then_bought_after_removal <= removed_converted FROM q_rm_summary"""))
    add("removal order: after + same second + before = removed and converted", True, _one(con, """
        SELECT bought_after_first_removal + bought_same_second_as_first_removal + bought_before_first_removal = removed_converted
           AND removed_converted + removed_abandoned = removed FROM q_rm_purchase_order"""))
    add("removal order: reconciles with rm_summary (removed, converted, bought after removal)", True, _one(con, """
        SELECT o.removed = s.removed AND o.removed_converted = s.removed_converted
           AND o.bought_after_first_removal = s.removed_then_bought_after_removal
        FROM q_rm_purchase_order o, q_rm_summary s"""))
    add("removal order: removed before any purchase = bought after removal + abandoned", True, _one(con, """
        SELECT removed_before_any_purchase = bought_after_first_removal + removed_abandoned FROM q_rm_purchase_order"""))

    # segment tables reconcile with the summary
    tot = _one(con, "SELECT eligible || '/' || abandoned FROM q_ab_summary")
    for t in ["ab_by_price_band", "ab_by_category", "ab_by_brand"]:
        add(f"{t}: eligible / abandoned sum to the summary", tot, _one(con, f"SELECT SUM(eligible) || '/' || SUM(abandoned) FROM q_{t}"))
    add("ab_by_month: eligible / abandoned sum to the summary", tot,
        _one(con, "SELECT SUM(eligible) || '/' || SUM(abandoned) FROM q_ab_by_month"))
    for t in ["rm_by_price_band", "rm_by_category", "rm_by_brand"]:
        add(f"{t}: eligible / removed sum to the summary", _one(con, "SELECT eligible || '/' || removed FROM q_rm_summary"),
            _one(con, f"SELECT SUM(eligible) || '/' || SUM(removed) FROM q_{t}"))

    # leakage
    add("leakage: valued + excluded = abandoned pairs", _one(con, "SELECT abandoned FROM q_ab_summary"),
        _one(con, "SELECT valued_pairs + excluded_pairs_nonvalid_cart_price FROM q_lk_summary"))
    add("leakage: values non-negative (cart and latest price)", True,
        _one(con, "SELECT COALESCE(leakage_at_cart_price, 0) >= 0 AND COALESCE(leakage_at_latest_price, 0) >= 0 FROM q_lk_summary"))
    for t in ["lk_by_price_band", "lk_by_category", "lk_by_brand", "lk_by_month"]:
        add(f"{t}: cart-price and latest-price leakage sum to the total (exact)", _one(con, """
            SELECT COALESCE(leakage_at_cart_price, 0) || '/' || COALESCE(leakage_at_latest_price, 0) FROM q_lk_summary"""),
            _one(con, f"""SELECT COALESCE(SUM(leakage_at_cart_price), 0) || '/' || COALESCE(SUM(leakage_at_latest_price), 0) FROM q_{t}"""))
    add("leakage: bought-after-window value <= total leakage", True, _one(con, """
        SELECT COALESCE(value_bought_after_window_at_cart_price, 0) <= COALESCE(leakage_at_cart_price, 0) FROM q_lk_summary"""))

    # reconciliation with earlier days (real-data runs)
    d4, d5, d6 = dirs.get("day4"), dirs.get("day5"), dirs.get("day6m")
    if d4 is not None and (d4 / "category_top10.csv").is_file():
        for fam, col, m in [("category", "category_group", "q__ab_category_map"), ("brand", "brand_group", "q__ab_brand_map")]:
            d = pd.read_csv(d4 / f"{fam}_top10.csv", dtype={col: str})
            ranked4 = sorted(set(d.loc[~d[col].isin(["other", "unknown"]), col]))
            ranked6 = sorted({r[0] for r in con.execute(f"SELECT DISTINCT segment FROM {m}").fetchall()} - {"other", "unknown"})
            add(f"Day 4: {fam} top-10 segments identical", ranked4, ranked6)
    if d5 is not None and (d5 / "price_band_products.csv").is_file():
        add("Day 5: products per price band identical", _one(con, f"""
            SELECT string_agg(segment || '=' || products, ' ' ORDER BY segment) FROM read_csv('{d5.as_posix()}/price_band_products.csv')"""),
            _one(con, """SELECT string_agg(seg || '=' || n, ' ' ORDER BY seg) FROM (
                SELECT COALESCE('band_' || band, 'no valid price') AS seg, COUNT(*) AS n FROM q__ab_product_band GROUP BY 1)"""))
        add("Day 5: users with a cart = Day 5 user funnel", _one(con, f"SELECT users_with_cart FROM read_csv('{d5.as_posix()}/user_stage_reach.csv')"),
            _one(con, "SELECT users_with_a_cart FROM q_ab_summary"))
    if d6 is not None and (d6 / "m1_summary.csv").is_file():
        add("Day 6.1 measurements: first carts and converted-by-data-end (unit B)", _one(con, f"""
            SELECT carts || '/' || converted_by_data_end FROM read_csv('{d6.as_posix()}/m1_summary.csv') WHERE unit LIKE 'first cart%'"""),
            _one(con, f"SELECT COUNT(*) || '/' || COUNT(*) FILTER (WHERE next_purchase_utc IS NOT NULL) FROM {P}"))
    return checks


# --------------------------------------------------------------------------- statistics

def build_rates(con):
    """Bases per user and rates (abandonment, removal, conversion by removal, segments, months)."""
    n_users = _one(con, "SELECT COUNT(*) FROM q__ab_user_index")
    bases: list[stats.Base] = []

    def add_base(name, idx, val):
        idx, val = np.asarray(idx), np.asarray(val, dtype=float)
        keep = val != 0
        bases.append(stats.Base(name, idx[keep], val[keep]))

    u = con.execute("SELECT * FROM q__ab_user_counts ORDER BY u_pos").fetchnumpy()
    for c in ["elig", "aband", "rem", "rem_conv", "norem", "norem_conv", "rem_first", "rem_first_conv"]:
        add_base(f"u_{c}", u["u_pos"], u[c])
    rates: list[stats.Rate] = []
    R = lambda n, num, den, g: rates.append(stats.Rate(n, num, den, g))  # noqa: E731
    R("abandonment_rate", {"u_aband": 1}, {"u_elig": 1}, "overall")
    R("removal_rate", {"u_rem": 1}, {"u_elig": 1}, "overall")
    R("conversion_if_removed", {"u_rem_conv": 1}, {"u_rem": 1}, "overall")
    R("conversion_if_not_removed", {"u_norem_conv": 1}, {"u_norem": 1}, "overall")
    pairs = [("conversion: removed vs not removed", 2, 3, "removal:conversion")]
    # temporally ordered (added 2026-12-06): only pairs whose first removal came before any purchase
    R("conversion_after_removal", {"u_rem_first_conv": 1}, {"u_rem_first": 1}, "overall")
    pairs.append(("conversion: removed before any purchase vs not removed", 4, 3, "removal:conversion_ordered"))
    untested: list[str] = []

    seg = con.execute("SELECT * FROM q__ab_user_segment_counts ORDER BY family, seg_order, u_pos").df()
    for fam in FAMILIES:
        f = seg[(seg.family == fam) & (seg.segment != NO_BAND)]
        tot = f.groupby("u_pos")[["elig", "aband", "rem"]].sum().reset_index()
        n_seg = f.segment.nunique()
        if n_seg < 2:                    # no "other segments" exist: a comparison is undefined, not zero
            untested.append(f"{fam}: {n_seg} testable segment(s), no segment-vs-others comparison possible")
        for c in ["elig", "aband", "rem"]:
            add_base(f"{fam}:T:{c}", tot.u_pos.to_numpy(), tot[c].to_numpy())
        for x, d in f.groupby(["seg_order", "segment"], sort=True):
            label = x[1]
            for c in ["elig", "aband", "rem"]:
                add_base(f"{fam}:{label}:{c}", d.u_pos.to_numpy(), d[c].to_numpy())
            for metric, k in [("abandonment_rate", "aband"), ("removal_rate", "rem")]:
                R(f"{fam}:{label}:{metric}", {f"{fam}:{label}:{k}": 1}, {f"{fam}:{label}:elig": 1}, f"{fam}:{metric}")
                if n_seg < 2:
                    continue
                R(f"{fam}:{label}:{metric}_others", {f"{fam}:T:{k}": 1, f"{fam}:{label}:{k}": -1},
                  {f"{fam}:T:elig": 1, f"{fam}:{label}:elig": -1}, f"{fam}:{metric}")
                pairs.append((f"{fam} {label}: {metric.replace('_', ' ')} vs other segments", len(rates) - 2, len(rates) - 1,
                              f"{fam}:{metric}"))

    mo = con.execute("SELECT * FROM q__ab_user_month_counts ORDER BY cart_month_utc, u_pos").df()
    months = sorted(mo.cart_month_utc.unique())
    for m in months:
        d = mo[mo.cart_month_utc == m]
        add_base(f"m{m}:elig", d.u_pos.to_numpy(), d.elig.to_numpy())
        add_base(f"m{m}:aband", d.u_pos.to_numpy(), d.aband.to_numpy())
        R(f"abandonment_rate_{m}", {f"m{m}:aband": 1}, {f"m{m}:elig": 1}, "monthly")
    names = [r.name for r in rates]
    for a, b in zip(months[:-1], months[1:]):
        pairs.append((f"abandonment rate {b} vs {a}", names.index(f"abandonment_rate_{b}"), names.index(f"abandonment_rate_{a}"),
                      "monthly:abandonment_rate"))
    have = {b.name for b in bases}
    for r in rates:
        for nm in list(r.num) + list(r.den):
            if nm not in have:
                bases.append(stats.Base(nm, np.array([], dtype=np.int64), np.array([])))
                have.add(nm)
    return bases, rates, pairs, n_users, untested


def validate_stats(summary, comps, invalid, ones_ok, repro_ok, point_sql: dict) -> list[Check]:
    c: list[Check] = []
    add = lambda n, e, a: c.append(Check(n, e, a))  # noqa: E731
    add("rates: valid per user (0 <= numerator <= denominator)", [], invalid)
    add("bootstrap: all-ones weights reproduce the exact totals", True, ones_ok)
    add("bootstrap: first batch identical when re-run with the same seed", True, repro_ok)
    add("bootstrap: no failed replicates", 0, int(summary.nan_replicates.sum()))
    add("bootstrap: CI bounds finite, low <= high, within [0, 1]", 0, int((~(
        np.isfinite(summary.ci_low) & np.isfinite(summary.ci_high) & (summary.ci_low <= summary.ci_high)
        & summary.ci_low.between(0, 1) & summary.ci_high.between(0, 1))).sum()))
    if len(comps):
        lp, la = comps.log10_p_value, comps.log10_p_adj_bh
        add("comparisons: log10 p valid; BH-adjusted >= raw", 0, int((~(
            np.isfinite(lp) & np.isfinite(la) & (lp <= 0) & (la <= 0) & (la >= lp - 1e-12))).sum()))
        add("comparisons: 'meaningful' = BH-significant AND |difference| >= 1 pp", 0, int((comps.meaningful != (
            (la < np.log10(stats.ALPHA)) & (comps.diff_pp.abs() >= stats.PRACTICAL_PP))).sum()))
        shown = [stats.format_p(v) for v in list(comps.p_value) + list(comps.p_adj_bh)]
        add("report: no p-value displayed as zero", 0, sum(1 for t in shown if t.replace("0", "").replace(".", "") == ""))
    s = summary.set_index("metric")
    for name, v in point_sql.items():
        add(f"point estimate = SQL table: {name}", round(v, 4) if v is not None else None,
            round(100 * s.loc[name, "rate"], 4) if name in s.index and pd.notna(s.loc[name, "rate"]) else None)
    return c


# --------------------------------------------------------------------------- report

SECTIONS = [
    ("2. Cart abandonment: overall (first cart per user × product, 14-day window)", "ab_summary"),
    ("2. Abandonment by cart month (UTC)", "ab_by_month"),
    ("2. Abandonment by price band", "ab_by_price_band"),
    ("2. Abandonment by category", "ab_by_category"),
    ("2. Abandonment by brand", "ab_by_brand"),
    ("2. When converting carts convert (within the window)", "ab_conversion_timing"),
    ("3. Revenue leakage: value of abandoned carts (at risk, not recoverable)", "lk_summary"),
    ("3. Leakage by price band", "lk_by_price_band"),
    ("3. Leakage by category", "lk_by_category"),
    ("3. Leakage by brand", "lk_by_brand"),
    ("3. Leakage by cart month (UTC)", "lk_by_month"),
    ("4. Cart removals (upgrade 1A): overall", "rm_summary"),
    ("4. Removed carts: purchase BEFORE vs AFTER the removal (temporal order)", "rm_purchase_order"),
    ("4. Time from first cart to first removal", "rm_timing"),
    ("4. Removals by price band", "rm_by_price_band"),
    ("4. Removals by category", "rm_by_category"),
    ("4. Removals by brand", "rm_by_brand"),
]

READING = """
## How to read this report commercially
These notes explain what each measure can and can't support. The **specific findings and recommendations** for this store are written in `reports/day06_findings.md` **after** the real results have been reviewed, so that no recommendation comes before the evidence.

- **Abandonment rate:** the share of *fully observed* first carts (14 days of follow-up) with no purchase of that product within 14 days. Carts added in the last 14 days of data are **censored**: they're reported, never counted as abandoned. Use segment rates to decide *where* to focus; compare segments with each other, not with "the rest of the store".
- **"Abandoned but bought after the window":** these carts came back later than 14 days. They show how much a strict window overstates true loss, and how long-lived purchase intent can be.
- **Conversion timing:** the delay distribution of carts that *did* convert shows when buying usually happens. That frames *when* a reminder could matter (before most organic conversions or after them), as a hypothesis for a test, not a proven effect.
- **Revenue leakage:** the value of abandoned carts at the price shown when they were carted. It's an **upper bound on value at risk**, not recoverable revenue: estimating recovery needs an assumed recovery rate, which belongs to the Day 9 what-if model and the Day 11 A/B test plan. The latest-price column shows how much the valuation depends on price changes after the cart.
- **Removals (1A):** a removal is an explicit "not now" signal. Compare conversion of removed vs not-removed carts, and look at how quickly removals happen: that shows whether there's a window to intervene (e.g. a reminder or alternative offer) *before* the product leaves the cart. Removal is a signal, not a cause; reasons (price, comparison shopping, basket editing) aren't observable here.
- **Temporal order of removals:** "conversion when removed" counts removal and purchase in *either* order within the 14 days. Carts bought before (or in the same second as) their first removal are conversions that a later removal can't explain, so the temporally valid measure is **conversion after removal**: among carts removed *before* any purchase, the share bought afterwards. Both the removed and the not-removed groups are defined by what happens during the whole window, so neither comparison is an effect of removing. Treat both as associations.
- **Statistics:** user-clustered bootstrap (B = 1,000, fixed seed). Segment comparisons are **segment vs the other segments' carts**; each carted product belongs to exactly one segment, so the Day 5 session-engagement bias doesn't apply. Users still differ between segments, so differences are associations, not effects. Meaningful = BH-adjusted p < 0.05 **and** \\|difference\\| ≥ 1 percentage point. p < 0.0001 is shown as "<0.0001".
- All times UTC. No causes are claimed.
"""


def _key_facts(t: dict, summary: pd.DataFrame, comps: pd.DataFrame) -> list[str]:
    """Factual sentences generated from the computed tables only (no interpretation)."""
    s, lk, rm, ro = t["ab_summary"].iloc[0], t["lk_summary"].iloc[0], t["rm_summary"].iloc[0], t["rm_purchase_order"].iloc[0]
    r = summary.set_index("metric")
    ci = lambda m: f"95% CI {100 * r.loc[m, 'ci_low']:.2f}–{100 * r.loc[m, 'ci_high']:.2f}%"  # noqa: E731
    facts = [
        f"Of {int(s.first_carts):,} first carts, {int(s.eligible):,} had the full 14-day follow-up; "
        f"{int(s.censored_not_classified):,} are censored and not classified.",
        f"Abandonment rate: **{s.abandonment_rate_pct:.2f}%** ({ci('abandonment_rate')}); "
        f"{int(s.abandoned_but_bought_after_window):,} of the {int(s.abandoned):,} abandoned carts were bought after the window.",
        f"Leakage at cart price: **{lk.leakage_at_cart_price:,.2f}** over {int(lk.valued_pairs):,} abandoned carts "
        f"(latest-price sensitivity: {lk.leakage_at_latest_price:,.2f}); "
        f"{int(lk.excluded_pairs_nonvalid_cart_price):,} carts with a non-valid cart price excluded.",
        f"Removal rate: **{rm.removal_rate_pct:.2f}%** ({ci('removal_rate')}). Conversion when removed (either order): "
        f"{rm.conversion_if_removed_pct:.2f}% vs not removed: {rm.conversion_if_not_removed_pct:.2f}%.",
        f"Of {int(ro.removed_converted):,} removed-and-converted carts, {int(ro.bought_after_first_removal):,} were bought "
        f"AFTER the first removal, {int(ro.bought_before_first_removal):,} BEFORE it and "
        f"{int(ro.bought_same_second_as_first_removal):,} in the same second. Temporally valid conversion after removal "
        f"(removal before any purchase): **{ro.conversion_after_removal_pct:.2f}%** ({ci('conversion_after_removal')}).",
    ]
    if len(comps):
        for fam in ["price_band:abandonment_rate", "category:abandonment_rate", "brand:abandonment_rate"]:
            sub = comps[(comps.family == fam) & comps.meaningful]
            facts.append(f"{fam.split(':')[0].replace('_', ' ').capitalize()} segments with a meaningful abandonment "
                         f"difference vs the other segments: {len(sub)} of {int((comps.family == fam).sum())}.")
    return facts


def write_report(path: Path, ok: bool, checks, tables, summary, comps, secs, B, seed, batch,
                 untested: list[str] | None = None) -> None:
    n_pass = sum(c.passed for c in checks)
    lines = ["# Day 6 Cart Abandonment, Revenue Leakage and Removals", "",
             "Generated by `python -m src.abandonment` from `sql/09`–`sql/11`. Approved decisions: "
             "`docs/metric_definitions.md` §3c. Report design: `docs/day06_report_outline.md`.", "",
             f"**Validation: {'PASSED' if ok else 'FAILED'}** ({n_pass}/{len(checks)} checks)"
             + ("." if ok else ": **results not published**; previous outputs left unchanged."), "",
             f"- DuckDB {duckdb.__version__} · bootstrap B = {B}, seed {seed}, batch {batch} · total {secs:,.1f}s · "
             "CSVs: `reports/day06_abandonment/`"]
    if ok:
        lines += ["", "## 1. Key facts (observed; interpretation follows in `reports/day06_findings.md`)", ""]
        lines += [f"- {f}" for f in _key_facts(tables, summary, comps)]
        show = summary.copy()
        for c in ["rate", "ci_low", "ci_high", "wilson_low", "wilson_high"]:
            show[c] = (100 * show[c]).round(4)
        lines += ["", "## Rates with user-clustered 95% confidence intervals", "",
                  df_to_markdown(show[show.group.isin(["overall", "monthly"])][[
                      "metric", "numerator", "denominator", "rate", "ci_low", "ci_high", "design_effect"]]
                      .rename(columns={"rate": "rate_pct", "ci_low": "ci_low_pct", "ci_high": "ci_high_pct"}).round(4))]
        for title, key in SECTIONS:
            lines += ["", f"## {title}", "", df_to_markdown(tables[key])]
        for fam in ["removal:conversion", "removal:conversion_ordered", "monthly:abandonment_rate", "price_band:abandonment_rate", "category:abandonment_rate",
                    "brand:abandonment_rate", "price_band:removal_rate", "category:removal_rate", "brand:removal_rate"]:
            sub = comps[comps.family == fam][["comparison", "rate_a", "rate_b", "diff_pp", "diff_ci_low_pp", "diff_ci_high_pp",
                                              "p_value", "p_adj_bh", "significant_bh", "meaningful"]].copy()
            sub[["rate_a", "rate_b"]] = (100 * sub[["rate_a", "rate_b"]]).round(4)
            sub[["diff_pp", "diff_ci_low_pp", "diff_ci_high_pp"]] = sub[["diff_pp", "diff_ci_low_pp", "diff_ci_high_pp"]].round(4)
            sub["p_value"] = sub["p_value"].map(stats.format_p)
            sub["p_adj_bh"] = sub["p_adj_bh"].map(stats.format_p)
            lines += ["", f"## Tests: {fam}", "", df_to_markdown(sub.rename(columns={"rate_a": "rate_a_pct", "rate_b": "rate_b_pct"}))]
        if untested:
            lines += ["", "## Comparisons not run", ""] + [f"- {u}" for u in untested]
        lines += [READING]
    lines += ["", "## Validations", "", df_to_markdown(pd.DataFrame([{
        "#": i, "check": c.name, "result": "PASS" if c.passed else "**FAIL**",
        "expected": str(c.expected), "actual": str(c.actual)} for i, c in enumerate(checks, start=1)]))]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- orchestration

def run_abandonment(clean_dir: Path, out_md: Path, csv_dir: Path, dirs: dict[str, Path | None],
                    B: int = stats.DEFAULT_B, seed: int = stats.DEFAULT_SEED, batch: int = stats.DEFAULT_BATCH,
                    tmp_dir: Path | None = None, sql_dir: Path = SQL_DIR) -> bool:
    t0 = time.perf_counter()
    con = connect(clean_dir, tmp_dir or (config.INTERIM_DIR / "duckdb_tmp"))
    try:
        print("running SQL 09-11 ...", file=sys.stderr, flush=True)
        names = run_sql_files(con, sql_dir, SQL_FILES)
        print("validating ...", file=sys.stderr, flush=True)
        checks = validate_sql(con, dirs)
        public = [n for n in names if not n.startswith("_")]
        tables = {n: _tidy(_ordered(con.execute(f"SELECT * FROM q_{n}").df())) for n in public}
        print("bootstrap ...", file=sys.stderr, flush=True)
        bases, rates, pairs, n_users, untested = build_rates(con)
        point_sql = {"abandonment_rate": _one(con, "SELECT abandonment_rate_pct FROM q_ab_summary"),
                     "removal_rate": _one(con, "SELECT removal_rate_pct FROM q_rm_summary"),
                     "conversion_if_removed": _one(con, "SELECT conversion_if_removed_pct FROM q_rm_summary"),
                     "conversion_if_not_removed": _one(con, "SELECT conversion_if_not_removed_pct FROM q_rm_summary"),
                     "conversion_after_removal": _one(con, "SELECT conversion_after_removal_pct FROM q_rm_purchase_order")}
    finally:
        con.close()
    matrix, index, totals = stats.build_matrix(bases, n_users)
    invalid = stats.check_rates(matrix, rates, index)
    ones_ok = bool(np.allclose(stats.bootstrap_base_sums(matrix, B=1, weights_one=True)[0], totals, rtol=1e-5, atol=1e-6))
    sums = stats.bootstrap_base_sums(matrix, B=B, seed=seed, batch=batch)
    repro_ok = bool(np.array_equal(stats.bootstrap_base_sums(matrix, B=min(batch, B), seed=seed, batch=batch), sums[:min(batch, B)]))
    boot = stats.rate_values(sums, rates, index)
    point = stats.rate_values(totals, rates, index)
    summary = stats.summarise_rates(rates, totals, boot, index)
    comps = stats.compare_rates(pairs, point, boot)
    checks += validate_stats(summary, comps, invalid, ones_ok, repro_ok, point_sql)
    ok = all(c.passed for c in checks)

    csv_dir.mkdir(parents=True, exist_ok=True)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    if ok:
        for old in csv_dir.glob("*.csv"):
            old.unlink()
        for n in public:
            tables[n].to_csv(csv_dir / f"{n}.csv", index=False)
        summary.to_csv(csv_dir / "rates_with_ci.csv", index=False)
        comps.to_csv(csv_dir / "comparisons.csv", index=False)
    pd.DataFrame([{"validation": c.name, "expected": str(c.expected), "actual": str(c.actual),
                   "result": "PASS" if c.passed else "FAIL"} for c in checks]).to_csv(csv_dir / "00_validations.csv", index=False)
    write_report(out_md, ok, checks, tables, summary, comps, time.perf_counter() - t0, B, seed, batch, untested)
    print(f"validation {'PASSED' if ok else 'FAILED'}: {sum(c.passed for c in checks)}/{len(checks)} checks. "
          f"Report: {_display_path(out_md)}", file=sys.stderr)
    return ok


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Day 6 cart abandonment, leakage and removals.")
    p.add_argument("--clean-dir", default=str(config.PROCESSED_DIR / OUTPUT_NAME))
    p.add_argument("--out", default=str(config.REPORTS_DIR / "day06_abandonment_report.md"))
    p.add_argument("--csv-dir", default=str(config.REPORTS_DIR / "day06_abandonment"))
    p.add_argument("--day4-dir", default=str(config.REPORTS_DIR / "day04_kpis"), help="'' to skip")
    p.add_argument("--day5-dir", default=str(config.REPORTS_DIR / "day05_funnel"), help="'' to skip")
    p.add_argument("--day6m-dir", default=str(config.REPORTS_DIR / "day06_measurements"), help="'' to skip")
    p.add_argument("--B", type=int, default=stats.DEFAULT_B)
    p.add_argument("--seed", type=int, default=stats.DEFAULT_SEED)
    p.add_argument("--batch", type=int, default=stats.DEFAULT_BATCH)
    a = p.parse_args(argv)
    dirs = {k: (Path(v) if v else None) for k, v in [("day4", a.day4_dir), ("day5", a.day5_dir), ("day6m", a.day6m_dir)]}
    if not run_abandonment(Path(a.clean_dir), Path(a.out), Path(a.csv_dir), dirs, B=a.B, seed=a.seed, batch=a.batch):
        sys.exit("Abandonment validation FAILED - results not published. See the report; do not proceed.")


if __name__ == "__main__":
    main()
