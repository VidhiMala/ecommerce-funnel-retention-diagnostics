"""
powerbi_export.py - Day 10: reshape the published, validated CSVs into Power BI tables.

    python -m src.powerbi_export              # writes powerbi/data/ and powerbi/model/ if every check passes
    python -m src.pipeline --steps powerbi

Inputs: ONLY the published aggregate CSVs in reports/day04_kpis ... reports/day09_recovery
(already validated by their own runners). This step never reads the raw CSVs, the Parquet
or any DuckDB file, and it calculates no new metric:
  * values are copied as TEXT, byte for byte;
  * percentage columns (*_pct, 0-100) become fractions (0-1) by an exact decimal shift
    (Decimal.scaleb(-2)), so Power BI can format them as percentages;
  * keys are renamed to one name per dimension (month_key, band_order, policy_key, ...);
  * one-row summary files are stacked into headline_metrics (one row per figure, with its
    kind: observed / derived / hypothetical, its period and its caveat).

It also generates, from the same specification:
  * powerbi/model/power_query.m   - one typed Power Query per table, reading from the DataRoot parameter
  * powerbi/model/measures.dax    - every DAX measure as a DAX query (DEFINE MEASURE ... EVALUATE the
                                    reconciliation table), for Power BI Desktop's DAX query view
  * powerbi/model/measures.csv    - measure name, page, format string, description, expression length
                                    (non-blank characters: run_checks.ps1 compares it with the engine's copy)
  * powerbi/data/pbi_checks.csv   - the reconciliation checks for the dashboard's "About & Checks" page:
                                    each DAX measure under a fixed filter vs the value in the source CSV

Validations (publish only if all pass): every copied value equals its source; every fact key exists
in its dimension; additive facts add up to the published totals; the Day 9 formulas, re-run from the
exported base table, reproduce every published scenario, band scenario and sensitivity cell; a Python
mirror of every DAX measure reproduces every reconciliation check from the exported tables alone; the
DAX references resolve; labels never call purchasing sessions orders; no absolute paths.
"""
from __future__ import annotations

import argparse
import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Callable

import pandas as pd

from src import config

OUT_DIR = config.PROJECT_ROOT / "powerbi"
REPORT = config.REPORTS_DIR / "day10_powerbi_export_report.md"
REPO_PATH = "VidhiMala/ecommerce-funnel-retention-diagnostics"   # public repo (DataRoot default)

D04, D05, D06, D06M, D07, D08, D09 = ("day04_kpis", "day05_funnel", "day06_abandonment", "day06_measurements",
                                      "day07_retention", "day08_propensity", "day09_recovery")

# ============================================================================ text transforms

def _pct(s: str) -> str:
    """0-100 percentage text -> 0-1 fraction text, exact (decimal point shift, no float)."""
    return "" if s == "" else format(Decimal(s).scaleb(-2), "f")


def _neg(s: str) -> str:
    return "" if s == "" else format(-Decimal(s), "f")


def _bp(s: str) -> str:
    """Fraction text -> integer key in basis points (0.075 -> 750). Exact; refuses non-integers."""
    v = Decimal(s) * 10000
    if v != v.to_integral_value():
        raise ValueError(f"{s} is not a whole number of basis points")
    return str(int(v))


TRANSFORM: dict[str, Callable[[str], str]] = {"copy": lambda s: s, "pct": _pct, "neg": _neg, "bp": _bp}


def _pct_label(v) -> str:
    return format((Decimal(str(v)) * 100).normalize(), "f") + "%"


def _date_label(s: str) -> str:
    d = datetime.strptime(s[:10], "%Y-%m-%d")
    return f"{d.day} {d:%b %Y}"


# ============================================================================ build helpers

@dataclass
class Prov:
    """Where an exported column came from (re-checked against the source file after the build)."""
    table: str
    out_on: list[str]
    rel: str
    src_on: list[str]
    cols: dict[str, tuple[str, str]]        # out_col -> (src_col, mode)
    where: dict[str, str] | None = None
    derive: dict[str, Callable[[pd.DataFrame], pd.Series]] | None = None
    block: dict[str, str] | None = None     # stacked tables: compare only the rows of this block


@dataclass
class Build:
    reports: Path
    prov: list[Prov] = field(default_factory=list)
    _cache: dict[str, pd.DataFrame] = field(default_factory=dict)

    def src(self, rel: str) -> pd.DataFrame:
        if rel not in self._cache:
            self._cache[rel] = read_text_csv(self.reports / f"{rel}.csv")
        return self._cache[rel].copy()

    def base(self, table: str, rel: str, keys: dict[str, str], where: dict | None = None,
             derive: dict | None = None) -> pd.DataFrame:
        """Rows of the new table = rows of a source file (optionally filtered); keys renamed src -> out."""
        s = _prepare(self.src(rel), where, derive)
        out = s[list(keys)].rename(columns=keys).reset_index(drop=True)
        self.prov.append(Prov(table, list(keys.values()), rel, list(keys), {}, where, derive))
        return out

    def attach(self, table: str, out: pd.DataFrame, on: dict[str, str], rel: str, cols: dict[str, tuple[str, str]],
               where: dict | None = None, derive: dict | None = None, required: bool = True,
               block: dict | None = None) -> pd.DataFrame:
        """Left-join source columns onto `out` (on = {out_key: src_key}); cols = {out_col: (src_col, mode)}."""
        s = _prepare(self.src(rel), where, derive)
        src_on = list(on.values())
        if s.duplicated(src_on).any():
            raise ValueError(f"{rel}: key {src_on} is not unique")
        add = pd.DataFrame({k: s[k] for k in src_on})
        for oc, (sc, mode) in cols.items():
            add[oc] = s[sc].map(TRANSFORM[mode])
        add = add.rename(columns={v: k for k, v in on.items()})
        m = out.merge(add, on=list(on), how="left", validate="m:1", indicator=True)
        if required and (m["_merge"] != "both").any():
            raise ValueError(f"{table}: {int((m['_merge'] != 'both').sum())} rows found no match in {rel}")
        self.prov.append(Prov(table, list(on), rel, src_on, cols, where, derive, block))
        return m.drop(columns="_merge").fillna("")


def read_text_csv(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def _prepare(s: pd.DataFrame, where: dict | None, derive: dict | None) -> pd.DataFrame:
    if derive:
        for k, f in derive.items():
            s[k] = f(s)
        s = s[(s[list(derive)] != "").all(axis=1)]        # rows that are not of this kind (e.g. other metrics)
    if where:
        for k, v in where.items():
            s = s[s[k] == v]
    return s


def _month_from_metric(prefix: str) -> Callable[[pd.DataFrame], pd.Series]:
    """rates_with_ci 'metric' like 'session_conversion_2019-10' -> '2019-10' (else '')."""
    pat = re.compile(rf"^{re.escape(prefix)}_(\d{{4}}-\d{{2}})$")
    return lambda s: s["metric"].map(lambda m: (pat.match(m).group(1) if pat.match(m) else ""))


def _band_from_metric(rate: str) -> Callable[[pd.DataFrame], pd.Series]:
    """'price_band:band_5:purchase_rate' -> '5' (else '')."""
    pat = re.compile(rf"^price_band:band_(\d+):{re.escape(rate)}$")
    return lambda s: s["metric"].map(lambda m: (pat.match(m).group(1) if pat.match(m) else ""))


# ============================================================================ the tables

FUNNEL_KEYS = {("session", "nested"): "Sessions · nested (presence)",
               ("session", "chronological"): "Sessions · chronological",
               ("user", "nested"): "Users · nested (presence)"}
POLICY_LABEL = {"daily_bundle": ("Daily bundle", "One reminder per user per UTC day, listing that day's carts (Day 9 primary policy)"),
                "per_cart": ("Per cart", "One reminder per cart")}
SCENARIO_ORDER = ["conservative", "moderate", "optimistic"]
LEVERS = [("cost", "Cost per message", "sens_rate_x_cost", "cost_per_message", "grid_cost_per_message", "cost_per_message"),
          ("discount", "Discount rate", "sens_rate_x_discount", "discount_rate", "grid_discount_rate", "discount_rate"),
          ("margin", "Gross margin", "sens_rate_x_margin", "gross_margin", "grid_gross_margin", "gross_margin")]


def build_tables(reports: Path) -> tuple[dict[str, pd.DataFrame], list[Prov]]:
    b = Build(reports)
    t: dict[str, pd.DataFrame] = {}

    # ---------------------------------------------------------------- dimensions
    dm = b.base("dim_month", f"{D04}/monthly_kpis", {"month_utc": "month_key"})
    dm["month_order"] = [str(i + 1) for i in range(len(dm))]
    dm["month_label"] = dm.month_key.map(lambda k: datetime.strptime(k, "%Y-%m").strftime("%b %Y"))
    dm["month_start"] = dm.month_key + "-01"
    t["dim_month"] = dm

    dd = b.base("dim_date", f"{D04}/daily_kpis", {"day_utc": "date"})
    dd = b.attach("dim_date", dd, {"date": "day_utc"}, f"{D04}/daily_kpis",
                  {"weekday_utc": ("weekday_utc", "copy"), "observed_period": ("observed_period", "copy")})
    dd.insert(1, "month_key", dd.date.str[:7])
    t["dim_date"] = dd

    pb = b.base("dim_price_band", f"{D05}/price_band_products", {"segment_order": "band_order", "segment": "band_key"})
    pb = b.attach("dim_price_band", pb, {"band_order": "segment_order"}, f"{D05}/price_band_products",
                  {"products": ("products", "copy"), "min_median_price": ("min_median_price", "copy"),
                   "max_median_price": ("max_median_price", "copy")})
    pb["band_short"] = [f"Band {o}" if k.startswith("band_") else "No valid price" for o, k in zip(pb.band_order, pb.band_key)]
    pb["band_label"] = [f"Band {o}: {lo}–{hi}" if lo else "No valid price"
                        for o, lo, hi in zip(pb.band_order, pb.min_median_price, pb.max_median_price)]
    t["dim_price_band"] = pb

    a = b.src(f"{D09}/assumptions").set_index("assumption")["value"]
    pol = pd.DataFrame({"policy_key": list(POLICY_LABEL)})
    pol["policy_order"] = [str(i + 1) for i in range(len(pol))]
    pol["policy_label"] = pol.policy_key.map(lambda k: POLICY_LABEL[k][0])
    pol["policy_description"] = pol.policy_key.map(lambda k: POLICY_LABEL[k][1])
    pol["is_primary"] = (pol.policy_key == a["primary_message_policy"]).map({True: "1", False: "0"})
    t["dim_policy"] = pol

    sc = pd.DataFrame({"scenario_key": SCENARIO_ORDER, "scenario_order": ["1", "2", "3"]})
    sc = b.attach("dim_scenario", sc, {"scenario_key": "scenario"}, f"{D09}/assumptions",
                  {"recovery_rate": ("value", "copy"), "rate_bp": ("value", "bp")},
                  derive={"scenario": lambda s: s["assumption"].map(lambda x: x[len("recovery_rate_"):] if x.startswith("recovery_rate_") else "")})
    sc["scenario_label"] = [f"{k.capitalize()} ({_pct_label(r)})" for k, r in zip(sc.scenario_key, sc.recovery_rate)]
    t["dim_scenario"] = sc

    seg = b.base("dim_rfm_segment", f"{D07}/rfm_segments", {"segment_order": "segment_order", "segment": "segment",
                                                           "rule": "rule"})
    t["dim_rfm_segment"] = seg

    # parameter tables (disconnected): the Day 9 sensitivity-grid values, defaults = Day 9 defaults
    defaults = {"cost": a["cost_per_message"], "discount": a["discount_rate"], "margin": a["gross_margin"],
                "rate": a["recovery_rate_conservative"]}
    def param(name: str, grid_key: str, dkey: str, label: Callable[[Decimal], str], extra: set[str] = frozenset()):
        vals = sorted({*a[grid_key].split(" | "), *extra}, key=Decimal)
        p = pd.DataFrame({"key_bp": [_bp(v) for v in vals], "value": vals})
        p["label"] = [label(Decimal(v)) for v in vals]
        p["is_default"] = [("1" if Decimal(v) == Decimal(defaults[dkey]) else "0") for v in vals]
        return p
    pr = param("rate", "grid_recovery_rate", "rate", _pct_label,
               {a[f"recovery_rate_{s}"] for s in SCENARIO_ORDER})
    pr.columns = ["rate_bp", "rate", "rate_label", "is_default"]
    pr["is_published_scenario"] = pr.rate_bp.isin(sc.rate_bp).map({True: "1", False: "0"})
    t["p_recovery_rate"] = pr
    pc = param("cost", "grid_cost_per_message", "cost", lambda v: f"{v:.3f}")
    pc.columns = ["cost_key", "cost_per_message", "cost_label", "is_default"]
    t["p_cost"] = pc
    pdn = param("discount", "grid_discount_rate", "discount", _pct_label)
    pdn.columns = ["discount_bp", "discount_rate", "discount_label", "is_default"]
    t["p_discount"] = pdn
    pm = param("margin", "grid_gross_margin", "margin", _pct_label)
    pm.columns = ["margin_bp", "gross_margin", "margin_label", "is_default"]
    t["p_margin"] = pm

    # periods (labels built from dates in the outputs)
    ov = b.src(f"{D04}/kpi_overview").iloc[0]
    rr = b.src(f"{D09}/rc_reference").iloc[0]
    ab = b.src(f"{D06}/ab_summary").iloc[0]
    sp = b.src(f"{D08}/pm_split_summary").set_index("split")
    data_end = _date_label(ov.period_end_utc)
    per = [("dataset", ov.period_start_utc, ov.period_end_utc,
            f"Dataset: {_date_label(ov.period_start_utc)} – {data_end} (UTC)"),
           ("abandonment", rr.first_eligible_cart_utc, rr.last_eligible_cart_utc,
            f"Eligible first carts: {_date_label(rr.first_eligible_cart_utc)} – {_date_label(rr.last_eligible_cart_utc)} "
            f"(UTC), each followed for {ab.window_days} days, to {data_end}"),
           ("recovery", rr.first_eligible_cart_utc, rr.last_eligible_cart_utc,
            f"Recovery analysis: first carts {_date_label(rr.first_eligible_cart_utc)} – "
            f"{_date_label(rr.last_eligible_cart_utc)} (UTC), each followed for {rr.window_days} days"),
           ("propensity_test", sp.loc["test", "first_cart_utc"], sp.loc["test", "last_cart_utc"],
            f"Propensity test set: carts {_date_label(sp.loc['test', 'first_cart_utc'])} – "
            f"{_date_label(sp.loc['test', 'last_cart_utc'])} (UTC)"),
           ("rfm_snapshot", ov.period_start_utc, ov.period_end_utc,
            f"RFM snapshot at the end of the data ({data_end}); purchases {_date_label(ov.period_start_utc)} – {data_end}")]
    t["dim_period"] = pd.DataFrame(per, columns=["period_key", "start_utc", "end_utc", "label"])

    # ---------------------------------------------------------------- headline metrics
    t["headline_metrics"] = build_headline(b)

    # ---------------------------------------------------------------- page 1
    fd = b.base("f_daily", f"{D04}/daily_kpis", {"day_utc": "date"})
    t["f_daily"] = b.attach("f_daily", fd, {"date": "day_utc"}, f"{D04}/daily_kpis",
                            {c: (c, "copy") for c in ["est_revenue", "purchasing_sessions", "sessions",
                                                       "valid_purchase_events"]})

    fm = b.base("f_month_kpi", f"{D04}/monthly_kpis", {"month_utc": "month_key"})
    fm = b.attach("f_month_kpi", fm, {"month_key": "month_utc"}, f"{D04}/monthly_kpis",
                  {**{c: (c, "copy") for c in ["visitors", "buyers", "sessions", "purchasing_sessions", "est_revenue",
                                               "valid_purchase_events", "aov_proxy", "views_dedup", "carts_dedup",
                                               "removes_dedup", "purchases_dedup"]},
                   "revenue_mom": ("revenue_mom_pct", "pct"), "visitors_mom": ("visitors_mom_pct", "pct"),
                   "purchasing_sessions_mom": ("purchasing_sessions_mom_pct", "pct")})
    fm = b.attach("f_month_kpi", fm, {"month_key": "month_utc"}, f"{D05}/monthly_session_funnel",
                  {"sessions_d5": ("sessions", "copy"), "sessions_with_view": ("sessions_with_view", "copy"),
                   "sessions_with_cart": ("sessions_with_cart", "copy"),
                   "purchasing_sessions_session_month": ("purchasing_sessions", "copy"),
                   "view_cart_sessions": ("view_cart_sessions", "copy"),
                   "view_cart_purchase_sessions": ("view_cart_purchase_sessions", "copy"),
                   "session_conversion": ("session_conversion_pct", "pct"), "view_to_cart": ("view_to_cart_pct", "pct"),
                   "cart_to_purchase_nested": ("cart_to_purchase_nested_pct", "pct")})
    fm = b.attach("f_month_kpi", fm, {"month_key": "month_utc"}, f"{D05}/monthly_user_funnel",
                  {"visitors_d5": ("visitors", "copy"), "buyers_d5": ("buyers", "copy"),
                   "users_with_view": ("users_with_view", "copy"), "users_with_cart": ("users_with_cart", "copy"),
                   "user_conversion": ("user_conversion_pct", "pct")})
    for pre in ["session_conversion", "user_conversion"]:
        fm = b.attach("f_month_kpi", fm, {"month_key": "mk"}, f"{D05}/rates_with_ci",
                      {f"{pre}_ci_low": ("ci_low", "copy"), f"{pre}_ci_high": ("ci_high", "copy")},
                      derive={"mk": _month_from_metric(pre)}, where=None)
    t["f_month_kpi"] = fm

    br = b.base("f_brand", f"{D06}/ab_by_brand", {"brand_order": "brand_order", "brand_segment": "brand"})
    br = b.attach("f_brand", br, {"brand": "brand_group"}, f"{D04}/brand_top10",
                  {"revenue_rank": ("rank", "copy"), "brands_in_row": ("brands_in_row", "copy"),
                   "est_revenue": ("est_revenue", "copy"), "revenue_share": ("revenue_share_pct", "pct"),
                   "share_of_known_brand_revenue": ("share_of_known_brand_revenue_pct", "pct"),
                   "valid_purchase_events": ("valid_purchase_events", "copy"),
                   "purchasing_sessions": ("purchasing_sessions", "copy")})
    br = b.attach("f_brand", br, {"brand": "brand_segment"}, f"{D06}/ab_by_brand",
                  {"eligible": ("eligible", "copy"), "converted_within_window": ("converted_within_window", "copy"),
                   "abandoned": ("abandoned", "copy"), "abandonment_rate": ("abandonment_rate_pct", "pct")})
    br = b.attach("f_brand", br, {"brand": "brand_segment"}, f"{D06}/lk_by_brand",
                  {"leakage_at_cart_price": ("leakage_at_cart_price", "copy"),
                   "share_of_leakage": ("share_of_leakage_pct", "pct")})
    br = b.attach("f_brand", br, {"brand": "brand_segment"}, f"{D06}/rm_by_brand",
                  {"removed": ("removed", "copy"), "removal_rate": ("removal_rate_pct", "pct")})
    br["brand_label"] = br.brand.map(lambda s: {"other": "Other brands", "unknown": "Unknown brand"}.get(s, s))
    t["f_brand"] = br

    # ---------------------------------------------------------------- page 2
    rows = []
    for (unit, method), rel, cnt in [(("session", "nested"), "session_nested_funnel", "sessions"),
                                     (("session", "chronological"), "session_chronological_funnel", "sessions"),
                                     (("user", "nested"), "user_nested_funnel", "users")]:
        f = b.base("f_funnel_stage", f"{D05}/{rel}", {"stage_order": "stage_order"})
        f = b.attach("f_funnel_stage", f, {"stage_order": "stage_order"}, f"{D05}/{rel}", block={"funnel_key": FUNNEL_KEYS[(unit, method)]},
                     cols=
                     {"stage": ("stage", "copy"), "count": (cnt, "copy"),
                      "conversion_from_previous": ("conversion_from_previous_pct", "pct"),
                      "dropoff_from_previous": ("dropoff_from_previous_pct", "pct"),
                      "conversion_from_first_stage": ("conversion_from_view_pct", "pct")})
        f.insert(0, "funnel_key", FUNNEL_KEYS[(unit, method)])
        f.insert(1, "unit", unit)
        f.insert(2, "method", method)
        rows.append(f)
    t["f_funnel_stage"] = pd.concat(rows, ignore_index=True)

    bf = b.base("f_band_funnel", f"{D05}/price_band_funnel", {"segment_order": "band_order"})
    bf = b.attach("f_band_funnel", bf, {"band_order": "segment_order"}, f"{D05}/price_band_funnel",
                  {c: (c, "copy") for c in ["sessions_touched", "users_touched", "sessions_cart_in_segment",
                                            "sessions_purchase_in_segment", "rest_sessions"]}
                  | {"cart_rate": ("cart_rate_pct", "pct"), "purchase_rate": ("purchase_rate_pct", "pct"),
                     "rest_cart_rate": ("rest_cart_rate_pct", "pct"), "rest_purchase_rate": ("rest_purchase_rate_pct", "pct")})
    for rate in ["purchase_rate", "purchase_rate_rest"]:
        bf = b.attach("f_band_funnel", bf, {"band_order": "bo"}, f"{D05}/rates_with_ci",
                      {f"{rate}_ci_low": ("ci_low", "copy"), f"{rate}_ci_high": ("ci_high", "copy")},
                      derive={"bo": _band_from_metric(rate)})
    t["f_band_funnel"] = bf

    # ---------------------------------------------------------------- page 3
    am = b.base("f_abandon_month", f"{D06}/ab_by_month", {"cart_month_utc": "month_key"})
    am = b.attach("f_abandon_month", am, {"month_key": "cart_month_utc"}, f"{D06}/ab_by_month",
                  {**{c: (c, "copy") for c in ["first_carts", "censored_not_classified", "eligible",
                                               "converted_within_window", "abandoned"]},
                   "abandonment_rate": ("abandonment_rate_pct", "pct")})
    am = b.attach("f_abandon_month", am, {"month_key": "mk"}, f"{D06}/rates_with_ci",
                  {"abandonment_rate_ci_low": ("ci_low", "copy"), "abandonment_rate_ci_high": ("ci_high", "copy")},
                  derive={"mk": _month_from_metric("abandonment_rate")})
    am = b.attach("f_abandon_month", am, {"month_key": "cart_month_utc"}, f"{D06}/lk_by_month",
                  {c: (c, "copy") for c in ["valued_pairs", "leakage_at_cart_price", "leakage_at_latest_price"]})
    t["f_abandon_month"] = am

    ab_b = b.base("f_abandon_band", f"{D06}/ab_by_price_band", {"price_band_order": "band_order"})
    ab_b = b.attach("f_abandon_band", ab_b, {"band_order": "price_band_order"}, f"{D06}/ab_by_price_band",
                    {**{c: (c, "copy") for c in ["eligible", "converted_within_window", "abandoned",
                                                 "censored_not_classified"]},
                     "abandonment_rate": ("abandonment_rate_pct", "pct")})
    for rate in ["abandonment_rate", "removal_rate"]:
        ab_b = b.attach("f_abandon_band", ab_b, {"band_order": "bo"}, f"{D06}/rates_with_ci",
                        {f"{rate}_ci_low": ("ci_low", "copy"), f"{rate}_ci_high": ("ci_high", "copy")},
                        derive={"bo": _band_from_metric(rate)}, required=False)
    ab_b = b.attach("f_abandon_band", ab_b, {"band_order": "price_band_order"}, f"{D06}/lk_by_price_band",
                    {"valued_pairs": ("valued_pairs", "copy"), "leakage_at_cart_price": ("leakage_at_cart_price", "copy"),
                     "share_of_leakage": ("share_of_leakage_pct", "pct"),
                     "leakage_at_latest_price": ("leakage_at_latest_price", "copy")})
    # conversion_if_removed_pct is deliberately NOT exported: it counts purchases before the removal too (Day 6)
    ab_b = b.attach("f_abandon_band", ab_b, {"band_order": "price_band_order"}, f"{D06}/rm_by_price_band",
                    {"eligible_rm": ("eligible", "copy"), "removed": ("removed", "copy"),
                     "removal_rate": ("removal_rate_pct", "pct")})
    t["f_abandon_band"] = ab_b

    dc = b.base("f_delay_curve", f"{D06M}/m1_delay_grid_first_carts", {"window_order": "window_order"})
    t["f_delay_curve"] = b.attach("f_delay_curve", dc, {"window_order": "window_order"}, f"{D06M}/m1_delay_grid_first_carts",
                                  {"window_label": ("window_label", "copy"), "eligible_carts": ("eligible_carts", "copy"),
                                   "converted_within": ("converted_within", "copy"),
                                   "conversion_within": ("conversion_within_pct", "pct"),
                                   "share_of_longest_window_conversions": ("share_of_longest_window_conversions_pct", "pct")})

    # ---------------------------------------------------------------- page 4
    co = b.base("f_cohort", f"{D07}/cohort_retention", {"cohort_month": "cohort_month_key", "month_offset": "month_offset"})
    co = b.attach("f_cohort", co, {"cohort_month_key": "cohort_month", "month_offset": "month_offset"},
                  f"{D07}/cohort_retention",
                  {"calendar_month_key": ("calendar_month", "copy"), "cohort_buyers": ("cohort_buyers", "copy"),
                   "retained_buyers": ("retained_buyers", "copy"), "retention": ("retention_pct", "pct")})
    co = b.attach("f_cohort", co, {"cohort_month_key": "cm", "month_offset": "mo"}, f"{D07}/rates_with_ci",
                  {"retention_ci_low": ("ci_low", "copy"), "retention_ci_high": ("ci_high", "copy")},
                  derive={"cm": lambda s: s.metric.str.extract(r"^retention (\d{4}-\d{2}) \+\d+$")[0].fillna(""),
                          "mo": lambda s: s.metric.str.extract(r"^retention \d{4}-\d{2} \+(\d+)$")[0].fillna("")},
                  required=False)
    co["offset_label"] = co.month_offset.map(lambda o: f"Month +{o}")
    co["cohort_label"] = co.cohort_month_key.map(lambda k: datetime.strptime(k, "%Y-%m").strftime("%b %Y") + " cohort")
    t["f_cohort"] = co

    rw = b.base("f_repeat_window", f"{D07}/repeat_window_grid", {"window_days": "window_days"})
    rw = b.attach("f_repeat_window", rw, {"window_days": "window_days"}, f"{D07}/repeat_window_grid",
                  {"window_order": ("window_order", "copy"), "eligible_buyers": ("eligible_buyers", "copy"),
                   "repeated_within": ("repeated_within", "copy"), "repeat_rate": ("repeat_rate_pct", "pct"),
                   "censored_not_counted": ("censored_not_counted", "copy")})
    rw = b.attach("f_repeat_window", rw, {"window_days": "wd"}, f"{D07}/rates_with_ci",
                  {"repeat_rate_ci_low": ("ci_low", "copy"), "repeat_rate_ci_high": ("ci_high", "copy")},
                  derive={"wd": lambda s: s.metric.str.extract(r"^repeat within (\d+) days$")[0].fillna("")})
    rw["window_label"] = rw.window_days + " days"
    t["f_repeat_window"] = rw

    rs = b.base("f_rfm_segment", f"{D07}/rfm_segments", {"segment_order": "segment_order"})
    rs = b.attach("f_rfm_segment", rs, {"segment_order": "segment_order"}, f"{D07}/rfm_segments",
                  {**{c: (c, "copy") for c in ["buyers", "revenue", "revenue_per_buyer", "mean_recency_days",
                                               "mean_purchasing_sessions"]},
                   "share_of_buyers": ("share_of_buyers_pct", "pct"), "share_of_revenue": ("share_of_revenue_pct", "pct")})
    rs = b.attach("f_rfm_segment", rs, {"segment_order": "segment_order"}, f"{D07}/segment_profiles",
                  {"buyers_profile": ("buyers", "copy"), "purchasing_sessions": ("purchasing_sessions", "copy"),
                   "revenue_per_purchasing_session": ("aov_proxy", "copy"),
                   "median_revenue_per_buyer": ("median_revenue_per_buyer", "copy")})
    t["f_rfm_segment"] = rs

    mix = b.base("f_rfm_band_mix", f"{D07}/segment_price_band_mix", {"segment_order": "segment_order",
                                                                    "price_band_order": "band_order"})
    t["f_rfm_band_mix"] = b.attach("f_rfm_band_mix", mix, {"segment_order": "segment_order", "band_order": "price_band_order"},
                                   f"{D07}/segment_price_band_mix",
                                   {"valid_purchase_events": ("valid_purchase_events", "copy"), "revenue": ("revenue", "copy"),
                                    "share_of_segment_revenue": ("share_of_segment_revenue_pct", "pct")})

    g = b.base("f_rfm_rf_grid", f"{D07}/rfm_rf_grid", {"r_score": "r_score", "f_score": "f_score"})
    g = b.attach("f_rfm_rf_grid", g, {"r_score": "r_score", "f_score": "f_score"}, f"{D07}/rfm_rf_grid",
                 {"buyers": ("buyers", "copy"), "revenue": ("revenue", "copy")})
    g = b.attach("f_rfm_rf_grid", g, {"f_score": "f_score"}, f"{D07}/rfm_frequency_distribution",
                 {"f_sessions": ("purchasing_sessions", "copy")})
    g["r_label"] = "R" + g.r_score
    g["f_label"] = "F" + g.f_sessions
    t["f_rfm_rf_grid"] = g

    # ---------------------------------------------------------------- page 5
    pop = b.src(f"{D09}/rc_population").iloc[0]
    flow = pd.DataFrame({"step_order": ["1", "2", "3"],
                         "step": ["Eligible first carts", "Bought within 1 hour (no reminder needed)",
                                  "Removed within 1 hour (excluded)"],
                         "metric": ["eligible_first_carts", "bought_within_first_hour", "removed_within_first_hour"],
                         "mode": ["copy", "neg", "neg"]})
    flow["carts"] = [TRANSFORM[m](pop[c]) for c, m in zip(flow.metric, flow["mode"])]
    flow["kind"] = "observed"
    t["f_recovery_flow"] = flow.drop(columns=["metric", "mode"])

    rb = b.base("f_recovery_base", f"{D09}/rc_base", {"policy": "policy_key", "cart_month_utc": "month_key",
                                                     "price_band_order": "band_order"})
    t["f_recovery_base"] = b.attach("f_recovery_base", rb, {"policy_key": "policy", "month_key": "cart_month_utc",
                                                            "band_order": "price_band_order"}, f"{D09}/rc_base",
                                    {c: (c, "copy") for c in ["contacted_carts", "organic_later", "abandoned",
                                                              "abandoned_valued", "value_abandoned",
                                                              "value_organic_later", "messages"]})

    outs = ["recovered_carts", "purchasing_session_equivalent", "recovered_revenue", "implied_relative_uplift",
            "share_of_total_revenue", "message_cost", "discount_cost", "total_cost", "gross_margin_on_recovered",
            "net_contribution", "return_on_cost", "cost_per_recovered_cart", "break_even_rate"]
    fs = b.base("f_scenario", f"{D09}/scenarios", {"policy": "policy_key", "scenario": "scenario_key"})
    fs = b.attach("f_scenario", fs, {"policy_key": "policy", "scenario_key": "scenario"}, f"{D09}/scenarios",
                  {"recovery_rate": ("recovery_rate", "copy"), "rate_bp": ("recovery_rate", "bp"),
                   **{c: (c, "copy") for c in outs}})
    for o in ["recovered_carts", "recovered_revenue", "total_cost", "net_contribution"]:
        fs = b.attach("f_scenario", fs, {"policy_key": "policy", "scenario_key": "scenario"}, f"{D09}/scenario_ci",
                      {f"{o}_ci_low": ("ci_low", "copy"), f"{o}_ci_high": ("ci_high", "copy")}, where={"output": o})
    t["f_scenario"] = fs

    fsb = b.base("f_scenario_band", f"{D09}/scenarios_by_band", {"policy": "policy_key", "price_band_order": "band_order",
                                                               "scenario": "scenario_key"})
    t["f_scenario_band"] = b.attach("f_scenario_band", fsb, {"policy_key": "policy", "band_order": "price_band_order",
                                                             "scenario_key": "scenario"}, f"{D09}/scenarios_by_band",
                                    {"recovery_rate": ("recovery_rate", "copy"), "rate_bp": ("recovery_rate", "bp"),
                                     **{c: (c, "copy") for c in outs}})

    sens = []
    for i, (lever, label, rel, col, _grid, _a) in enumerate(LEVERS):
        s = b.base("f_sensitivity", f"{D09}/{rel}", {"policy": "policy_key", "recovery_rate": "recovery_rate", col: "lever_value"})
        s = b.attach("f_sensitivity", s, {"policy_key": "policy", "recovery_rate": "recovery_rate", "lever_value": col},
                     f"{D09}/{rel}", block={"lever": label},
                     cols={"rate_bp": ("recovery_rate", "bp"), "lever_key": (col, "bp"),
                           "net_contribution": ("net_contribution", "copy"), "break_even_rate": ("break_even_rate", "copy")})
        s.insert(0, "lever", label)
        s.insert(1, "lever_order", str(i + 1))
        sens.append(s)
    sens = pd.concat(sens, ignore_index=True)
    lab = {"cost": dict(zip(pc.cost_key, pc.cost_label)), "discount": dict(zip(pdn.discount_bp, pdn.discount_label)),
           "margin": dict(zip(pm.margin_bp, pm.margin_label))}
    sens["lever_value_label"] = [lab[LEVERS[int(o) - 1][0]][k] for o, k in zip(sens.lever_order, sens.lever_key)]
    sens["rate_label"] = sens.rate_bp.map(dict(zip(pr.rate_bp, pr.rate_label)))
    t["f_sensitivity"] = sens

    de = b.base("f_propensity_decile", f"{D08}/test_deciles", {"decile": "decile"})
    t["f_propensity_decile"] = b.attach("f_propensity_decile", de, {"decile": "decile"}, f"{D08}/test_deciles",
                                        {"carts": ("carts", "copy"), "bought_later": ("bought_later", "copy"),
                                         "later_purchase_rate": ("later_purchase_rate_pct", "pct"),
                                         "mean_predicted": ("mean_predicted_pct", "pct"), "lift": ("lift", "copy"),
                                         "share_of_bought_later": ("share_of_bought_later_pct", "pct"),
                                         "cumulative_share_of_bought_later": ("cumulative_share_of_bought_later_pct", "pct"),
                                         "cumulative_share_of_carts": ("cumulative_share_of_carts_pct", "pct"),
                                         "value_at_cart_price": ("value_at_cart_price", "copy"),
                                         "value_not_bought_at_cart_price": ("value_not_bought_at_cart_price", "copy")})
    t["f_propensity_decile"]["decile_label"] = "D" + t["f_propensity_decile"].decile

    t["_measures"] = pd.DataFrame({"about": ["Home table for the DAX measures (hide this column)"]})
    return t, b.prov


# ============================================================================ headline metrics
# (metric_id, page, label, source, selector, column, mode, unit, kind, period, caveat)
# selector: dict of source column -> value picking exactly one row ({} for one-row files).
# For rates_with_ci / test_metrics sources the CI columns are copied too.

NOT_ORDERS = "Purchasing sessions are not orders: the data has no order ID, so a session with ≥1 valid purchase is used as a proxy."
REVENUE_NOTE = ("Observed revenue = sum of positive purchase prices, one unit per purchase row (the data has no quantity "
                "column). Currency as in source data.")
HYPO = "Hypothetical: an assumption, not measured campaign data."

HEADLINE = [
    # --- page 1
    ("observed_revenue", 1, "Observed revenue", f"{D04}/kpi_overview", {}, "est_revenue", "copy", "money", "observed", "dataset", REVENUE_NOTE),
    ("visitors", 1, "Visitors", f"{D04}/kpi_overview", {}, "visitors", "copy", "count", "observed", "dataset", "Distinct users with any event."),
    ("buyers", 1, "Buyers", f"{D04}/kpi_overview", {}, "buyers", "copy", "count", "observed", "dataset", "Distinct users with ≥1 valid purchase."),
    ("sessions", 1, "Sessions", f"{D04}/kpi_overview", {}, "sessions", "copy", "count", "observed", "dataset", ""),
    ("purchasing_sessions", 1, "Purchasing sessions", f"{D04}/kpi_overview", {}, "purchasing_sessions", "copy", "count", "observed", "dataset", NOT_ORDERS),
    ("valid_purchase_events", 1, "Valid purchase events", f"{D04}/kpi_overview", {}, "valid_purchase_events", "copy", "count", "observed", "dataset", "Purchase rows with a positive price."),
    ("revenue_per_purchasing_session", 1, "Revenue per purchasing session", f"{D04}/kpi_overview", {}, "aov_proxy", "copy", "money", "derived", "dataset", "Observed revenue ÷ purchasing sessions. Not an average order value. " + NOT_ORDERS),
    ("session_conversion", 1, "Session conversion", f"{D05}/rates_with_ci", {"metric": "session_conversion"}, "rate", "copy", "fraction", "derived", "dataset", "Purchasing sessions ÷ sessions. 95% CI: user-clustered bootstrap."),
    ("user_conversion", 1, "User conversion", f"{D05}/rates_with_ci", {"metric": "user_conversion"}, "rate", "copy", "fraction", "derived", "dataset", "Buyers ÷ visitors."),
    ("nonpositive_purchase_rows", 6, "Purchase rows with a non-positive price (excluded from revenue)", f"{D04}/kpi_overview", {}, "nonpositive_purchase_rows", "copy", "count", "observed", "dataset", "Kept and flagged in the data; reported separately."),
    ("nonpositive_purchase_value", 6, "Their summed value (excluded from revenue)", f"{D04}/kpi_overview", {}, "nonpositive_purchase_value", "copy", "money", "observed", "dataset", ""),
    # --- page 2
    ("cross_session_recovery", 2, "Carting users who bought in a later session", f"{D05}/rates_with_ci", {"metric": "recovery_ordered_rate"}, "rate", "copy", "fraction", "derived", "dataset", "Ordered cross-session recovery: of carting users, the share who bought in a different, later session."),
    ("carting_users", 2, "Carting users", f"{D05}/recovery_summary", {}, "carting_users", "copy", "count", "observed", "dataset", ""),
    ("ordered_cross_session_recovered", 2, "Users recovered in a later session", f"{D05}/recovery_summary", {}, "ordered_cross_session_recovered", "copy", "count", "observed", "dataset", ""),
    # --- page 3
    ("first_carts", 3, "First carts (user × product)", f"{D06}/ab_summary", {}, "first_carts", "copy", "count", "observed", "dataset", ""),
    ("censored_carts", 3, "Carts with under 14 days of follow-up (not classified)", f"{D06}/ab_summary", {}, "censored_not_classified", "copy", "count", "observed", "abandonment", "Censored carts are never counted as abandoned."),
    ("eligible_first_carts", 3, "Eligible first carts", f"{D06}/ab_summary", {}, "eligible", "copy", "count", "observed", "abandonment", ""),
    ("converted_within_window", 3, "Bought within 14 days", f"{D06}/ab_summary", {}, "converted_within_window", "copy", "count", "observed", "abandonment", "Same user and product, strictly after the cart."),
    ("abandoned_carts", 3, "Abandoned carts", f"{D06}/ab_summary", {}, "abandoned", "copy", "count", "observed", "abandonment", ""),
    ("abandonment_rate", 3, "Cart abandonment rate", f"{D06}/rates_with_ci", {"metric": "abandonment_rate"}, "rate", "copy", "fraction", "derived", "abandonment", "Not bought within 14 days. 95% CI: user-clustered bootstrap."),
    ("bought_after_window", 3, "Abandoned carts bought after day 14", f"{D06}/ab_summary", {}, "abandoned_but_bought_after_window", "copy", "count", "observed", "abandonment", "Counted as abandoned under the 14-day rule."),
    ("value_at_risk", 3, "Value at risk (cart-time price)", f"{D06}/lk_summary", {}, "leakage_at_cart_price", "copy", "money", "observed", "abandonment", "Upper bound: the cart-time price of every abandoned first cart. Not lost revenue: many carts would never have been bought."),
    ("value_at_risk_latest_price", 3, "Value at risk (latest valid price)", f"{D06}/lk_summary", {}, "leakage_at_latest_price", "copy", "money", "observed", "abandonment", "Price sensitivity of the same carts."),
    ("removal_rate", 3, "Carts removed after carting", f"{D06}/rates_with_ci", {"metric": "removal_rate"}, "rate", "copy", "fraction", "derived", "abandonment", ""),
    ("removed_carts", 3, "Removed carts", f"{D06}/rm_summary", {}, "removed", "copy", "count", "observed", "abandonment", ""),
    ("conversion_after_removal", 3, "Bought after removing", f"{D06}/rates_with_ci", {"metric": "conversion_after_removal"}, "rate", "copy", "fraction", "derived", "abandonment", "Purchase strictly after the first removal. Association, not cause."),
    ("conversion_if_not_removed", 3, "Bought, never removed", f"{D06}/rates_with_ci", {"metric": "conversion_if_not_removed"}, "rate", "copy", "fraction", "derived", "abandonment", "Association, not cause."),
    ("bought_before_first_removal", 3, "Removed carts bought before their first removal", f"{D06}/rm_purchase_order", {}, "bought_before_first_removal", "copy", "count", "observed", "abandonment", "Not counted as bought after removal."),
    ("median_hours_to_purchase", 3, "Median time from cart to purchase (converted carts)", f"{D06}/ab_conversion_timing", {}, "p50_hours", "copy", "hours", "derived", "abandonment", ""),
    ("converted_within_1_hour", 3, "Converted carts bought within 1 hour", f"{D06}/ab_conversion_timing", {}, "within_1_hour", "copy", "count", "observed", "abandonment", ""),
    # --- page 4
    ("one_time_buyer_share", 4, "Buyers with one purchasing session", f"{D07}/rfm_frequency_distribution", {"f_score": "1"}, "share_of_buyers_pct", "pct", "fraction", "derived", "rfm_snapshot", ""),
    ("one_time_revenue_share", 4, "Their share of revenue", f"{D07}/rfm_frequency_distribution", {"f_score": "1"}, "share_of_revenue_pct", "pct", "fraction", "derived", "rfm_snapshot", ""),
    ("repeat_30d", 4, "Second purchasing session within 30 days", f"{D07}/rates_with_ci", {"metric": "repeat within 30 days"}, "rate", "copy", "fraction", "derived", "dataset", "Buyers with 30 days observable after their first purchase."),
    ("repeat_30d_eligible", 4, "Buyers observable for 30 days", f"{D07}/repeat_window_grid", {"window_days": "30"}, "eligible_buyers", "copy", "count", "observed", "dataset", ""),
    ("median_days_to_second", 4, "Median days to the second purchasing session", f"{D07}/repeat_summary", {}, "p50_days_to_second", "copy", "days", "derived", "dataset", "Among buyers who came back."),
    ("retention_oct_m1", 4, "October cohort: bought again in month +1", f"{D07}/rates_with_ci", {"metric": "retention 2019-10 +1"}, "rate", "copy", "fraction", "derived", "dataset", "First-observed purchase cohorts (left-censored: buyers before Oct 2019 are unknown)."),
    # --- page 5
    ("rc_eligible_first_carts", 5, "Eligible first carts", f"{D09}/rc_population", {}, "eligible_first_carts", "copy", "count", "observed", "recovery", ""),
    ("rc_bought_within_first_hour", 5, "Bought within 1 hour", f"{D09}/rc_population", {}, "bought_within_first_hour", "copy", "count", "observed", "recovery", "Bought before a reminder would be due."),
    ("rc_removed_within_first_hour", 5, "Removed within 1 hour", f"{D09}/rc_population", {}, "removed_within_first_hour", "copy", "count", "observed", "recovery", "Excluded: the shopper actively removed the product."),
    ("rc_removed_abandoned_value", 5, "Value of removed-and-abandoned carts (excluded)", f"{D09}/rc_population", {}, "removed_abandoned_value", "copy", "money", "observed", "recovery", ""),
    ("rc_reminder_candidates", 5, "Reminder candidates", f"{D09}/rc_population", {}, "reminder_candidates", "copy", "count", "observed", "recovery", ""),
    ("rc_users_with_a_candidate", 5, "Users with a candidate cart", f"{D09}/rc_population", {}, "users_with_a_candidate", "copy", "count", "observed", "recovery", ""),
    ("rc_bundle_dropped_bought", 5, "Bundle: carts bought before the send time", f"{D09}/rc_population", {}, "bundle_dropped_bought_before_send", "copy", "count", "observed", "recovery", ""),
    ("rc_bundle_dropped_removed", 5, "Bundle: carts removed before the send time", f"{D09}/rc_population", {}, "bundle_dropped_removed_before_send", "copy", "count", "observed", "recovery", ""),
    ("rc_bundle_listed_carts", 5, "Bundle: carts listed in a message", f"{D09}/rc_population", {}, "bundle_listed_carts", "copy", "count", "observed", "recovery", ""),
    ("rc_carts_per_message_p50", 5, "Carts per bundled message (median)", f"{D09}/rc_bundle_profile", {}, "p50_carts_per_message", "copy", "number", "derived", "recovery", ""),
    ("rc_carts_per_message_p90", 5, "Carts per bundled message (90th percentile)", f"{D09}/rc_bundle_profile", {}, "p90_carts_per_message", "copy", "number", "derived", "recovery", ""),
    ("rc_single_cart_messages", 5, "Bundled messages listing one cart", f"{D09}/rc_bundle_profile", {}, "single_cart_messages_pct", "pct", "fraction", "derived", "recovery", ""),
    ("rc_wait_hours_p50", 5, "Wait from due time to send (median hours)", f"{D09}/rc_bundle_profile", {}, "p50_wait_hours", "copy", "hours", "derived", "recovery", ""),
    ("rc_wait_hours_p90", 5, "Wait from due time to send (90th percentile hours)", f"{D09}/rc_bundle_profile", {}, "p90_wait_hours", "copy", "hours", "derived", "recovery", ""),
    ("products_per_purchasing_session", 5, "Valid purchase rows per purchasing session", f"{D09}/rc_reference", {}, "products_per_purchasing_session", "copy", "number", "derived", "dataset", "Used only for the rough purchasing-session equivalent. " + NOT_ORDERS),
    ("total_observed_revenue", 5, "Observed revenue, all months (denominator)", f"{D09}/rc_reference", {}, "est_revenue_all_months", "copy", "money", "observed", "dataset", REVENUE_NOTE),
    ("default_cost_per_message", 5, "Cost per message (default)", f"{D09}/assumptions", {"assumption": "cost_per_message"}, "value", "copy", "money", "hypothetical", "recovery", HYPO + " No cost data in the dataset."),
    ("default_discount_rate", 5, "Discount rate (default)", f"{D09}/assumptions", {"assumption": "discount_rate"}, "value", "copy", "fraction", "hypothetical", "recovery", HYPO),
    ("default_gross_margin", 5, "Gross margin (default)", f"{D09}/assumptions", {"assumption": "gross_margin"}, "value", "copy", "fraction", "hypothetical", "recovery", HYPO + " No margin data in the dataset."),
    ("test_pr_auc", 5, "Propensity model: test PR-AUC", f"{D08}/test_metrics", {"metric": "pr_auc"}, "estimate", "copy", "number", "derived", "propensity_test", "Ranks carts by the chance of a later purchase WITHOUT any reminder."),
    ("test_base_rate", 5, "Test carts bought later (base rate)", f"{D08}/test_metrics", {"metric": "base_rate"}, "estimate", "copy", "fraction", "derived", "propensity_test", ""),
    ("test_roc_auc", 5, "Propensity model: test ROC-AUC", f"{D08}/test_metrics", {"metric": "roc_auc"}, "estimate", "copy", "number", "derived", "propensity_test", ""),
]
CI_SOURCES = {f"{D05}/rates_with_ci": ("ci_low", "ci_high"), f"{D06}/rates_with_ci": ("ci_low", "ci_high"),
              f"{D07}/rates_with_ci": ("ci_low", "ci_high"), f"{D08}/test_metrics": ("ci_low", "ci_high")}


def _select(df: pd.DataFrame, sel: dict, rel: str) -> pd.Series:
    for k, v in sel.items():
        df = df[df[k] == v]
    if len(df) != 1:
        raise ValueError(f"{rel} {sel}: {len(df)} rows, expected 1")
    return df.iloc[0]


def build_headline(b: Build) -> pd.DataFrame:
    rows = []
    for mid, page, label, rel, sel, col, mode, unit, kind, period, caveat in HEADLINE:
        r = _select(b.src(rel), sel, rel)
        lo, hi = ((TRANSFORM[mode](r[CI_SOURCES[rel][0]]), TRANSFORM[mode](r[CI_SOURCES[rel][1]])) if rel in CI_SOURCES
                  else ("", ""))
        rows.append({"metric_id": mid, "page": str(page), "label": label, "value": TRANSFORM[mode](r[col]),
                     "ci_low": lo, "ci_high": hi, "unit": unit, "kind": kind, "period_key": period, "caveat": caveat,
                     "source": f"{rel}.csv : {col}" + (f" ({', '.join(f'{k}={v}' for k, v in sel.items())})" if sel else "")})
    return pd.DataFrame(rows)


# ============================================================================ schema (column types)

DATE_COLS = {"date", "month_start"}
TEXT_COLS = {"month_key", "calendar_month_key", "cohort_month_key", "policy_key", "scenario_key", "band_key", "brand",
             "lever_value_label", "start_utc", "end_utc"}


def infer_type(name: str, values: pd.Series) -> str:
    if name in DATE_COLS:
        return "date"
    if name in TEXT_COLS:
        return "text"
    v = values[values != ""]
    if len(v) == 0:
        return "number"
    if v.str.fullmatch(r"-?\d+").all():
        return "int"
    if v.str.fullmatch(r"-?\d+(\.\d+)?([eE]-?\d+)?").all():
        return "number"
    return "text"


def schema_of(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    return pd.DataFrame([{"table": n, "column": c, "type": infer_type(c, df[c])}
                         for n, df in tables.items() for c in df.columns])


# ============================================================================ DAX measures
# (name, page, format, expression, description). Expressions reference only exported tables.

HL = "LOOKUPVALUE ( headline_metrics[{col}], headline_metrics[metric_id], \"{mid}\" )"


def _hl(mid: str, col: str = "value") -> str:
    return HL.format(col=col, mid=mid)


def _band_month_switch(band_expr: str, month_expr: str) -> str:
    return (f"SWITCH ( TRUE (), [Price band filtered] && [Month filtered], BLANK (), "
            f"[Price band filtered], {band_expr}, {month_expr} )")


def _default(table: str, col: str) -> str:
    return f"CALCULATE ( MAX ( {table}[{col}] ), REMOVEFILTERS ( {table} ), {table}[is_default] = 1 )"


def _selected(table: str, col: str) -> str:
    return f"VAR d = {_default(table, col)} RETURN SELECTEDVALUE ( {table}[{col}], d )"


F_MONEY, F_COUNT, F_PCT, F_PCT1, F_NUM, F_TEXT, F_RATE3 = "#,0.00", "#,0", "0.00%", "0.0%", "#,0.00", "", "0.000%"

MEASURES: list[tuple[str, str, str, str, str]] = [
    # ---- helpers
    ("Months in context", "all", F_COUNT, "COUNTROWS ( VALUES ( dim_month[month_key] ) )", "Number of months in the filter context."),
    ("All months in context", "all", F_TEXT, "[Months in context] = COUNTROWS ( ALL ( dim_month ) )", "TRUE when no month filter applies."),
    ("Month filtered", "all", F_TEXT, "ISFILTERED ( dim_month )", "TRUE when a month is selected (slicer or axis)."),
    ("Price band filtered", "all", F_TEXT, "ISFILTERED ( dim_price_band )", "TRUE when a price band is selected (slicer or axis)."),
    ("Dataset period", "all", F_TEXT, "LOOKUPVALUE ( dim_period[label], dim_period[period_key], \"dataset\" )", "Header text."),
    ("Abandonment period", "3", F_TEXT, "LOOKUPVALUE ( dim_period[label], dim_period[period_key], \"abandonment\" )", "Header text."),
    ("Recovery period", "5", F_TEXT, "LOOKUPVALUE ( dim_period[label], dim_period[period_key], \"recovery\" )", "Header text."),
    ("Propensity test period", "5", F_TEXT, "LOOKUPVALUE ( dim_period[label], dim_period[period_key], \"propensity_test\" )", "Caption text."),
    ("RFM snapshot period", "4", F_TEXT, "LOOKUPVALUE ( dim_period[label], dim_period[period_key], \"rfm_snapshot\" )", "Caption text."),
    # ---- page 1
    ("Observed revenue", "1", F_MONEY, "SUM ( f_month_kpi[est_revenue] )", REVENUE_NOTE),
    ("Purchasing sessions", "1", F_COUNT, "SUM ( f_month_kpi[purchasing_sessions] )", NOT_ORDERS + " Months = month of the first valid purchase."),
    ("Sessions", "1", F_COUNT, "SUM ( f_month_kpi[sessions] )", "Months = month of the session's first event."),
    ("Visitors", "1", F_COUNT, f"SWITCH ( TRUE (), [All months in context], {_hl('visitors')}, [Months in context] = 1, SUM ( f_month_kpi[visitors] ) )",
     "Distinct users. BLANK for a partial multi-month selection: distinct counts can't be added across months."),
    ("Buyers", "1", F_COUNT, f"SWITCH ( TRUE (), [All months in context], {_hl('buyers')}, [Months in context] = 1, SUM ( f_month_kpi[buyers] ) )",
     "Distinct buyers. BLANK for a partial multi-month selection."),
    ("Session conversion", "1", F_PCT, "DIVIDE ( SUM ( f_month_kpi[purchasing_sessions_session_month] ), [Sessions] )",
     "Purchasing sessions ÷ sessions, both by the session's first-event month (Day 5)."),
    ("Session conversion CI low", "1", F_PCT, f"SWITCH ( TRUE (), [All months in context], {_hl('session_conversion', 'ci_low')}, [Months in context] = 1, SUM ( f_month_kpi[session_conversion_ci_low] ) )", "95% CI (bootstrap)."),
    ("Session conversion CI high", "1", F_PCT, f"SWITCH ( TRUE (), [All months in context], {_hl('session_conversion', 'ci_high')}, [Months in context] = 1, SUM ( f_month_kpi[session_conversion_ci_high] ) )", "95% CI (bootstrap)."),
    ("User conversion", "1", F_PCT, "DIVIDE ( [Buyers], [Visitors] )", "Buyers ÷ visitors."),
    ("Revenue per purchasing session", "1", F_MONEY, "DIVIDE ( [Observed revenue], [Purchasing sessions] )", "Not an average order value. " + NOT_ORDERS),
    ("Revenue change vs previous month", "1", F_PCT1, "IF ( [Months in context] = 1, SUM ( f_month_kpi[revenue_mom] ) )", "Month-on-month change (Day 4)."),
    ("Daily observed revenue", "1", F_MONEY, "SUM ( f_daily[est_revenue] )", "By UTC day."),
    ("Daily purchasing sessions", "1", F_COUNT, "SUM ( f_daily[purchasing_sessions] )", "By UTC day of the first valid purchase."),
    ("Brand observed revenue", "1", F_MONEY, "SUM ( f_brand[est_revenue] )", "Whole period."),
    ("Daily bar colour", "1", F_TEXT, "IF ( LEN ( SELECTEDVALUE ( dim_date[observed_period] ) ) = 0, \"#84B9F3\", \"#1757AC\" )",
     "Formatting only: darker bars mark the observed peak and trough days."),
    ("Brand revenue share", "1", F_PCT1, "DIVIDE ( [Brand observed revenue], CALCULATE ( [Brand observed revenue], REMOVEFILTERS ( f_brand ) ) )", "Share of observed revenue."),
    # ---- page 2
    ("Funnel count", "2", F_COUNT, "IF ( HASONEVALUE ( f_funnel_stage[funnel_key] ), SUM ( f_funnel_stage[count] ) )", "Sessions or users reaching the stage."),
    ("Funnel step conversion", "2", F_PCT1, "IF ( HASONEVALUE ( f_funnel_stage[funnel_key] ) && HASONEVALUE ( f_funnel_stage[stage_order] ), SUM ( f_funnel_stage[conversion_from_previous] ) )", "From the previous stage."),
    ("Funnel step drop-off", "2", F_PCT1, "IF ( HASONEVALUE ( f_funnel_stage[funnel_key] ) && HASONEVALUE ( f_funnel_stage[stage_order] ), SUM ( f_funnel_stage[dropoff_from_previous] ) )", "Lost from the previous stage."),
    ("Funnel conversion from first stage", "2", F_PCT, "IF ( HASONEVALUE ( f_funnel_stage[funnel_key] ) && HASONEVALUE ( f_funnel_stage[stage_order] ), SUM ( f_funnel_stage[conversion_from_first_stage] ) )", "From the view stage."),
    ("View to cart", "2", F_PCT1, "DIVIDE ( SUM ( f_month_kpi[view_cart_sessions] ), SUM ( f_month_kpi[sessions_with_view] ) )", "Sessions with a view that also have a cart (nested)."),
    ("Cart to purchase", "2", F_PCT1, "DIVIDE ( SUM ( f_month_kpi[view_cart_purchase_sessions] ), SUM ( f_month_kpi[view_cart_sessions] ) )", "Nested: view + cart sessions that also have a valid purchase."),
    ("Price band purchase rate", "2", F_PCT, "IF ( HASONEVALUE ( dim_price_band[band_order] ), DIVIDE ( SUM ( f_band_funnel[sessions_purchase_in_segment] ), SUM ( f_band_funnel[sessions_touched] ) ) )",
     "Sessions touching the band that bought in it. Bands overlap (a session can touch several), so there is no total."),
    ("Price band purchase rate CI low", "2", F_PCT, "IF ( HASONEVALUE ( dim_price_band[band_order] ), SUM ( f_band_funnel[purchase_rate_ci_low] ) )", "95% CI."),
    ("Price band purchase rate CI high", "2", F_PCT, "IF ( HASONEVALUE ( dim_price_band[band_order] ), SUM ( f_band_funnel[purchase_rate_ci_high] ) )", "95% CI."),
    ("Rest of sessions purchase rate", "2", F_PCT, "IF ( HASONEVALUE ( dim_price_band[band_order] ), SUM ( f_band_funnel[rest_purchase_rate] ) )", "Sessions not touching the band."),
    ("Cross-session recovery rate", "2", F_PCT1, _hl("cross_session_recovery"), "Of carting users, the share who bought in a different, later session."),
    # ---- page 3
    ("Eligible carts", "3", F_COUNT, _band_month_switch("SUM ( f_abandon_band[eligible] )", "SUM ( f_abandon_month[eligible] )"), "First carts with 14 days of follow-up. BLANK if both a band and a month are selected (no band × month table)."),
    ("Bought within 14 days", "3", F_COUNT, _band_month_switch("SUM ( f_abandon_band[converted_within_window] )", "SUM ( f_abandon_month[converted_within_window] )"), ""),
    ("Abandoned carts", "3", F_COUNT, _band_month_switch("SUM ( f_abandon_band[abandoned] )", "SUM ( f_abandon_month[abandoned] )"), ""),
    ("Abandonment rate", "3", F_PCT, "DIVIDE ( [Abandoned carts], [Eligible carts] )", "Not bought within 14 days."),
    ("Abandonment rate CI low", "3", F_PCT, "SWITCH ( TRUE (), [Price band filtered] && [Month filtered], BLANK (), [Price band filtered], IF ( HASONEVALUE ( dim_price_band[band_order] ), SUM ( f_abandon_band[abandonment_rate_ci_low] ) ), [Month filtered], IF ( HASONEVALUE ( dim_month[month_key] ), SUM ( f_abandon_month[abandonment_rate_ci_low] ) ), " + _hl("abandonment_rate", "ci_low") + " )", "95% CI."),
    ("Abandonment rate CI high", "3", F_PCT, "SWITCH ( TRUE (), [Price band filtered] && [Month filtered], BLANK (), [Price band filtered], IF ( HASONEVALUE ( dim_price_band[band_order] ), SUM ( f_abandon_band[abandonment_rate_ci_high] ) ), [Month filtered], IF ( HASONEVALUE ( dim_month[month_key] ), SUM ( f_abandon_month[abandonment_rate_ci_high] ) ), " + _hl("abandonment_rate", "ci_high") + " )", "95% CI."),
    ("Value at risk", "3", F_MONEY, _band_month_switch("SUM ( f_abandon_band[leakage_at_cart_price] )", "SUM ( f_abandon_month[leakage_at_cart_price] )"), "Upper bound at cart-time price; not lost revenue."),
    ("Share of value at risk", "3", F_PCT1, "DIVIDE ( [Value at risk], CALCULATE ( [Value at risk], REMOVEFILTERS ( dim_price_band ), REMOVEFILTERS ( dim_month ) ) )", ""),
    ("Removal rate", "3", F_PCT1, "IF ( NOT ( [Month filtered] ), DIVIDE ( SUM ( f_abandon_band[removed] ), SUM ( f_abandon_band[eligible_rm] ) ) )", "Published by price band only (BLANK when a month is selected)."),
    ("Removal rate CI low", "3", F_PCT, "SWITCH ( TRUE (), [Month filtered], BLANK (), [Price band filtered], IF ( HASONEVALUE ( dim_price_band[band_order] ), SUM ( f_abandon_band[removal_rate_ci_low] ) ), " + _hl("removal_rate", "ci_low") + " )", "95% CI."),
    ("Removal rate CI high", "3", F_PCT, "SWITCH ( TRUE (), [Month filtered], BLANK (), [Price band filtered], IF ( HASONEVALUE ( dim_price_band[band_order] ), SUM ( f_abandon_band[removal_rate_ci_high] ) ), " + _hl("removal_rate", "ci_high") + " )", "95% CI."),
    ("Bought after removing", "3", F_PCT1, _hl("conversion_after_removal"), "Purchase strictly after the first removal. Association, not cause."),
    ("Bought after removing CI low", "3", F_PCT, _hl("conversion_after_removal", "ci_low"), "95% CI."),
    ("Bought after removing CI high", "3", F_PCT, _hl("conversion_after_removal", "ci_high"), "95% CI."),
    ("Bought, never removed", "3", F_PCT1, _hl("conversion_if_not_removed"), "Association, not cause."),
    ("Bought, never removed CI low", "3", F_PCT, _hl("conversion_if_not_removed", "ci_low"), "95% CI."),
    ("Bought, never removed CI high", "3", F_PCT, _hl("conversion_if_not_removed", "ci_high"), "95% CI."),
    ("Median hours to purchase", "3", "0.00", _hl("median_hours_to_purchase"), "Converted carts only."),
    ("Bought within window", "3", F_PCT1, "IF ( HASONEVALUE ( f_delay_curve[window_order] ), SUM ( f_delay_curve[conversion_within] ) )", "Censoring-aware: each window uses the carts with that much follow-up."),
    ("Brand abandonment rate", "3", F_PCT1, "DIVIDE ( SUM ( f_brand[abandoned] ), SUM ( f_brand[eligible] ) )", ""),
    ("Brand value at risk", "3", F_MONEY, "SUM ( f_brand[leakage_at_cart_price] )", "Upper bound."),
    ("Brand share of value at risk", "3", F_PCT1, "DIVIDE ( [Brand value at risk], CALCULATE ( [Brand value at risk], REMOVEFILTERS ( f_brand ) ) )", ""),
    # ---- page 4
    ("Retention rate", "4", F_PCT1, "IF ( HASONEVALUE ( f_cohort[cohort_month_key] ) && HASONEVALUE ( f_cohort[month_offset] ), DIVIDE ( SUM ( f_cohort[retained_buyers] ), SUM ( f_cohort[cohort_buyers] ) ) )", "Cohort buyers who bought again in the month."),
    ("Retention CI low", "4", F_PCT, "IF ( HASONEVALUE ( f_cohort[cohort_month_key] ) && HASONEVALUE ( f_cohort[month_offset] ), SUM ( f_cohort[retention_ci_low] ) )", "95% CI."),
    ("Retention CI high", "4", F_PCT, "IF ( HASONEVALUE ( f_cohort[cohort_month_key] ) && HASONEVALUE ( f_cohort[month_offset] ), SUM ( f_cohort[retention_ci_high] ) )", "95% CI."),
    ("Repeat purchase rate", "4", F_PCT1, "IF ( HASONEVALUE ( f_repeat_window[window_days] ), DIVIDE ( SUM ( f_repeat_window[repeated_within] ), SUM ( f_repeat_window[eligible_buyers] ) ) )", "Second purchasing session within the window, among buyers observable that long."),
    ("Repeat purchase rate CI low", "4", F_PCT, "IF ( HASONEVALUE ( f_repeat_window[window_days] ), SUM ( f_repeat_window[repeat_rate_ci_low] ) )", "95% CI."),
    ("Repeat purchase rate CI high", "4", F_PCT, "IF ( HASONEVALUE ( f_repeat_window[window_days] ), SUM ( f_repeat_window[repeat_rate_ci_high] ) )", "95% CI."),
    ("Repeat within 30 days", "4", F_PCT1, _hl("repeat_30d"), ""),
    ("One-time buyer share", "4", F_PCT1, _hl("one_time_buyer_share"), "Buyers with exactly one purchasing session."),
    ("One-time buyers' revenue share", "4", F_PCT1, _hl("one_time_revenue_share"), ""),
    ("Median days to second purchase", "4", "0.0", _hl("median_days_to_second"), "Among buyers who came back."),
    ("October cohort month +1 retention", "4", F_PCT1, _hl("retention_oct_m1"), ""),
    ("Segment buyers", "4", F_COUNT, "SUM ( f_rfm_segment[buyers] )", ""),
    ("Segment revenue", "4", F_MONEY, "SUM ( f_rfm_segment[revenue] )", ""),
    ("Share of buyers", "4", F_PCT1, "DIVIDE ( [Segment buyers], CALCULATE ( [Segment buyers], REMOVEFILTERS ( dim_rfm_segment ) ) )", ""),
    ("Share of revenue", "4", F_PCT1, "DIVIDE ( [Segment revenue], CALCULATE ( [Segment revenue], REMOVEFILTERS ( dim_rfm_segment ) ) )", ""),
    ("Revenue per buyer", "4", F_MONEY, "DIVIDE ( [Segment revenue], [Segment buyers] )", ""),
    ("Segment revenue share by price band", "4", F_PCT1, "DIVIDE ( SUM ( f_rfm_band_mix[revenue] ), CALCULATE ( SUM ( f_rfm_band_mix[revenue] ), REMOVEFILTERS ( dim_price_band ) ) )", "Within each segment."),
    ("R x F buyers", "4", F_COUNT, "SUM ( f_rfm_rf_grid[buyers] )", ""),
    # ---- page 5: observed bases
    ("Flow carts", "5", F_COUNT, "SUM ( f_recovery_flow[carts] )", "Waterfall: eligible first carts to reminder candidates (observed)."),
    ("Policy selected", "5", F_TEXT, "HASONEVALUE ( dim_policy[policy_key] )", "Exactly one message policy."),
    ("Recovery base available", "5", F_TEXT, "[Policy selected] && NOT ( [Month filtered] )", "Scenarios were published overall and by price band, not by month."),
    ("Contacted carts", "5", F_COUNT, "IF ( [Recovery base available], SUM ( f_recovery_base[contacted_carts] ) )", "Observed."),
    ("Carts bought anyway", "5", F_COUNT, "IF ( [Recovery base available], SUM ( f_recovery_base[organic_later] ) )", "Observed: contacted carts bought within 14 days anyway."),
    ("Abandoned contacted carts", "5", F_COUNT, "IF ( [Recovery base available], SUM ( f_recovery_base[abandoned] ) )", "Observed."),
    ("Abandoned contacted value", "5", F_MONEY, "IF ( [Recovery base available], SUM ( f_recovery_base[value_abandoned] ) )", "Observed, cart-time price (upper bound)."),
    ("Value bought anyway", "5", F_MONEY, "IF ( [Recovery base available], SUM ( f_recovery_base[value_organic_later] ) )", "Observed."),
    ("Messages", "5", F_COUNT, "IF ( [Recovery base available], SUM ( f_recovery_base[messages] ) )", "Observed count under the policy (bundled shares add up to whole messages)."),
    # ---- page 5: assumptions
    ("Selected recovery rate", "5", F_PCT1, _selected("p_recovery_rate", "rate"), HYPO + " Default: the conservative scenario."),
    ("Selected recovery rate bp", "5", F_COUNT, _selected("p_recovery_rate", "rate_bp"), "Key of the selected rate."),
    ("Selected cost per message", "5", "0.000", _selected("p_cost", "cost_per_message"), HYPO),
    ("Selected discount rate", "5", F_PCT1, _selected("p_discount", "discount_rate"), HYPO),
    ("Selected gross margin", "5", F_PCT1, _selected("p_margin", "gross_margin"), HYPO),
    ("Assumptions at defaults", "5", F_TEXT,
     f"[Selected cost per message] = {_default('p_cost', 'cost_per_message')} && [Selected discount rate] = {_default('p_discount', 'discount_rate')} && [Selected gross margin] = {_default('p_margin', 'gross_margin')}",
     "TRUE at the Day 9 default cost, discount and margin."),
    ("At a published scenario", "5", F_TEXT,
     "VAR rb = [Selected recovery rate bp] RETURN [Policy selected] && NOT ( [Price band filtered] ) && NOT ( [Month filtered] ) && [Assumptions at defaults] && NOT ( ISEMPTY ( FILTER ( ALL ( dim_scenario ), dim_scenario[rate_bp] = rb ) ) )",
     "TRUE when the inputs equal one of the three published scenarios (the only ones with CIs)."),
    # ---- page 5: hypothetical outputs (Day 9 formulas)
    ("Recovered carts", "5", F_COUNT, "[Selected recovery rate] * [Abandoned contacted carts]", "HYPOTHETICAL: rate × abandoned contacted carts. Not actual purchases."),
    ("Recovered revenue", "5", F_MONEY, "[Selected recovery rate] * [Abandoned contacted value]", "HYPOTHETICAL: rate × their cart-time value. Not actual or forecast revenue."),
    ("Purchasing-session equivalent", "5", F_COUNT, f"DIVIDE ( [Recovered carts], {_hl('products_per_purchasing_session')} )", "HYPOTHETICAL rough proxy. " + NOT_ORDERS),
    ("Implied relative uplift", "5", F_PCT1, "DIVIDE ( [Recovered carts], [Carts bought anyway] )", "Plausibility check: recovered carts ÷ carts bought anyway."),
    ("Share of observed revenue", "5", F_PCT, f"DIVIDE ( [Recovered revenue], {_hl('total_observed_revenue')} )", "HYPOTHETICAL recovered revenue ÷ all observed revenue."),
    ("Message cost", "5", F_MONEY, "[Selected cost per message] * [Messages]", "HYPOTHETICAL."),
    ("Discount cost", "5", F_MONEY, "[Selected discount rate] * ( [Value bought anyway] + [Recovered revenue] )", "HYPOTHETICAL: the discount also goes to carts bought anyway."),
    ("Total cost", "5", F_MONEY, "[Message cost] + [Discount cost]", "HYPOTHETICAL."),
    ("Gross margin on recovered", "5", F_MONEY, "[Selected gross margin] * [Recovered revenue]", "HYPOTHETICAL."),
    ("Net contribution", "5", F_MONEY, "[Gross margin on recovered] - [Total cost]", "HYPOTHETICAL: margin on recovered revenue minus costs."),
    ("Return on cost", "5", "0.00", "DIVIDE ( [Net contribution], [Total cost] )", "HYPOTHETICAL."),
    ("Cost per recovered cart", "5", F_MONEY, "DIVIDE ( [Total cost], [Recovered carts] )", "HYPOTHETICAL."),
    ("Break-even recovery rate", "5", F_RATE3,
     "VAR m = [Selected gross margin] VAR d = [Selected discount rate] RETURN IF ( m > d, DIVIDE ( [Selected cost per message] * [Messages] + d * [Value bought anyway], ( m - d ) * [Abandoned contacted value] ) )",
     "Recovery rate at which net contribution = 0, given the assumptions."),
]
for _o, _lab in [("recovered_carts", "Recovered carts"), ("recovered_revenue", "Recovered revenue"),
                 ("total_cost", "Total cost"), ("net_contribution", "Net contribution")]:
    for _side in ["low", "high"]:
        MEASURES.append((f"{_lab} CI {_side}", "5", F_COUNT if _o == "recovered_carts" else F_MONEY,
                         f"VAR rb = [Selected recovery rate bp] RETURN IF ( [At a published scenario], "
                         f"CALCULATE ( MAX ( f_scenario[{_o}_ci_{_side}] ), f_scenario[rate_bp] = rb ) )",
                         "95% CI (sampling only), shown only at a published scenario."))
MEASURES += [
    ("Scenario CI note", "5", F_TEXT,
     "IF ( [At a published scenario], \"95% CI: whole-user bootstrap (sampling uncertainty only, not the assumptions).\", "
     "\"No CI: custom assumptions. CIs exist only for the three published scenarios at the default cost, discount and margin.\" )", "Card subtitle."),
    ("Sensitivity net contribution", "5", F_MONEY,
     "IF ( HASONEVALUE ( dim_policy[policy_key] ) && HASONEVALUE ( f_sensitivity[lever] ) && HASONEVALUE ( f_sensitivity[rate_bp] ) && HASONEVALUE ( f_sensitivity[lever_key] ), SUM ( f_sensitivity[net_contribution] ) )",
     "HYPOTHETICAL: published Day 9 grid (other assumptions at defaults)."),
    ("Sensitivity break-even rate", "5", F_RATE3,
     "IF ( HASONEVALUE ( dim_policy[policy_key] ) && HASONEVALUE ( f_sensitivity[lever] ) && HASONEVALUE ( f_sensitivity[lever_key] ), MAX ( f_sensitivity[break_even_rate] ) )",
     "HYPOTHETICAL."),
    # ---- page 5: propensity illustration
    ("Decile later purchase rate", "5", F_PCT1, "DIVIDE ( SUM ( f_propensity_decile[bought_later] ), SUM ( f_propensity_decile[carts] ) )",
     "Observed on the test set: carts bought later WITHOUT any reminder. Not reminder persuadability."),
    ("Decile mean predicted", "5", F_PCT1, "IF ( HASONEVALUE ( f_propensity_decile[decile] ), SUM ( f_propensity_decile[mean_predicted] ) )", "Model score (test set)."),
    ("Cumulative share of later purchases", "5", F_PCT1, "IF ( HASONEVALUE ( f_propensity_decile[decile] ), SUM ( f_propensity_decile[cumulative_share_of_bought_later] ) )", ""),
]


def _ci_label(low: str, high: str, fmt: str) -> str:
    """Card subtitle text from two existing CI measures (formatting only; BLANK when either bound is BLANK)."""
    return (f"VAR l = {low} VAR h = {high} RETURN IF ( NOT ( ISBLANK ( l ) ) && NOT ( ISBLANK ( h ) ), "
            f"\"95% CI \" & FORMAT ( l, \"{fmt}\" ) & \" – \" & FORMAT ( h, \"{fmt}\" ) )")


def _scenario_ci_label(lab: str, fmt: str) -> str:
    return (f"IF ( [At a published scenario], {_ci_label(f'[{lab} CI low]', f'[{lab} CI high]', fmt)}, "
            f"\"No CI: custom assumptions\" )")


# Display labels: card subtitles that show existing CIs and shares as text. Formatting only: no new figure.
LABEL_DESC = "Display text only (card subtitle); built from existing measures, no new figure."
MEASURES += [
    ("Session conversion CI label", "1", F_TEXT, _ci_label("[Session conversion CI low]", "[Session conversion CI high]", "0.00%"), LABEL_DESC),
    ("Abandonment rate CI label", "3", F_TEXT, _ci_label("[Abandonment rate CI low]", "[Abandonment rate CI high]", "0.00%"), LABEL_DESC),
    ("Repeat within 30 days CI label", "4", F_TEXT, _ci_label(_hl("repeat_30d", "ci_low"), _hl("repeat_30d", "ci_high"), "0.0%"), LABEL_DESC),
    ("October cohort month +1 retention CI label", "4", F_TEXT,
     _ci_label(_hl("retention_oct_m1", "ci_low"), _hl("retention_oct_m1", "ci_high"), "0.0%"), LABEL_DESC),
    ("One-time buyers subtitle", "4", F_TEXT,
     "\"of buyers · they bring \" & FORMAT ( [One-time buyers' revenue share], \"0.0%\" ) & \" of observed revenue\"", LABEL_DESC),
    ("Recovered carts subtitle", "5", F_TEXT,
     "IF ( NOT ( ISBLANK ( [Purchasing-session equivalent] ) ), \"≈ \" & FORMAT ( [Purchasing-session equivalent], \"#,0\" ) "
     "& \" purchasing sessions (rough proxy, not orders)\" )", LABEL_DESC),
    ("Recovered revenue CI label", "5", F_TEXT, _scenario_ci_label("Recovered revenue", "#,0.00"), LABEL_DESC),
    ("Net contribution CI label", "5", F_TEXT, _scenario_ci_label("Net contribution", "#,0.00"), LABEL_DESC),
    ("Sensitivity cell colour", "5", F_TEXT,
     "VAR x = [Sensitivity net contribution] RETURN IF ( NOT ( ISBLANK ( x ) ), SWITCH ( TRUE (), x < 0, \"#FBD5D5\", x = 0, \"#EFEFEF\", \"#D3E5FB\" ) )",
     "Formatting only: diverging cell colour (red below 0, grey at 0, blue above)."),
]


# ============================================================================ reconciliation checks
# (check_id, page, description, measure, filters, expected)
# filters: dict key -> list of values (see FILTER_COLUMNS); expected: ("csv", rel, selector, column, mode, rounded) or ("blank",)

FILTER_COLUMNS = {"month": ("dim_month[month_key]", "text"), "band": ("dim_price_band[band_order]", "int"),
                  "policy": ("dim_policy[policy_key]", "text"), "segment": ("dim_rfm_segment[segment]", "text"),
                  "brand": ("f_brand[brand]", "text"), "rate_bp": ("p_recovery_rate[rate_bp]", "int"),
                  "cost_key": ("p_cost[cost_key]", "int"), "discount_bp": ("p_discount[discount_bp]", "int"),
                  "margin_bp": ("p_margin[margin_bp]", "int"), "funnel": ("f_funnel_stage[funnel_key]", "text"),
                  "stage": ("f_funnel_stage[stage_order]", "int"), "cohort": ("f_cohort[cohort_month_key]", "text"),
                  "offset": ("f_cohort[month_offset]", "int"), "repeat_days": ("f_repeat_window[window_days]", "int"),
                  "delay_window": ("f_delay_curve[window_order]", "int"), "decile": ("f_propensity_decile[decile]", "int"),
                  "lever": ("f_sensitivity[lever]", "text"), "lever_key": ("f_sensitivity[lever_key]", "int"),
                  "sens_rate": ("f_sensitivity[rate_bp]", "int")}
RESET_TABLES = ["dim_month", "dim_date", "dim_price_band", "dim_policy", "dim_scenario", "dim_rfm_segment", "p_recovery_rate",
                "p_cost", "p_discount", "p_margin", "f_funnel_stage", "f_brand", "f_cohort", "f_repeat_window",
                "f_delay_curve", "f_propensity_decile", "f_sensitivity"]

R5 = f"{D05}/rates_with_ci"
R6 = f"{D06}/rates_with_ci"
R7 = f"{D07}/rates_with_ci"
SN = f"{D09}/scenarios"
NESTED, CHRONO, USERS = FUNNEL_KEYS[("session", "nested")], FUNNEL_KEYS[("session", "chronological")], FUNNEL_KEYS[("user", "nested")]
B, PC = "daily_bundle", "per_cart"


def _csv(rel, sel, col, mode="copy", rounded=False):
    return ("csv", rel, sel, col, mode, rounded)


CHECKS = [
    ("C101", 1, "Observed revenue, all months = Day 4 total", "Observed revenue", {}, _csv(f"{D04}/kpi_overview", {}, "est_revenue")),
    ("C102", 1, "Observed revenue, Nov 2019", "Observed revenue", {"month": ["2019-11"]}, _csv(f"{D04}/monthly_kpis", {"month_utc": "2019-11"}, "est_revenue")),
    ("C103", 1, "Purchasing sessions, all months", "Purchasing sessions", {}, _csv(f"{D04}/kpi_overview", {}, "purchasing_sessions")),
    ("C104", 1, "Purchasing sessions, Jan 2020", "Purchasing sessions", {"month": ["2020-01"]}, _csv(f"{D04}/monthly_kpis", {"month_utc": "2020-01"}, "purchasing_sessions")),
    ("C105", 1, "Visitors, all months = distinct total (not the sum of months)", "Visitors", {}, _csv(f"{D04}/kpi_overview", {}, "visitors")),
    ("C106", 1, "Buyers, all months = distinct total", "Buyers", {}, _csv(f"{D04}/kpi_overview", {}, "buyers")),
    ("C107", 1, "Buyers, Dec 2019", "Buyers", {"month": ["2019-12"]}, _csv(f"{D04}/monthly_kpis", {"month_utc": "2019-12"}, "buyers")),
    ("C108", 1, "Buyers, Oct + Nov 2019 = BLANK (distinct counts don't add)", "Buyers", {"month": ["2019-10", "2019-11"]}, ("blank",)),
    ("C109", 1, "Session conversion, all months", "Session conversion", {}, _csv(R5, {"metric": "session_conversion"}, "rate")),
    ("C110", 1, "Session conversion, Nov 2019", "Session conversion", {"month": ["2019-11"]}, _csv(R5, {"metric": "session_conversion_2019-11"}, "rate")),
    ("C111", 1, "User conversion, all months", "User conversion", {}, _csv(R5, {"metric": "user_conversion"}, "rate")),
    ("C112", 1, "User conversion, Jan 2020", "User conversion", {"month": ["2020-01"]}, _csv(R5, {"metric": "user_conversion_2020-01"}, "rate")),
    ("C113", 1, "Revenue per purchasing session (Day 4 rounds to 2 dp)", "Revenue per purchasing session", {}, _csv(f"{D04}/kpi_overview", {}, "aov_proxy", rounded=True)),
    ("C114", 1, "Daily observed revenue adds up to the total", "Daily observed revenue", {}, _csv(f"{D04}/kpi_overview", {}, "est_revenue")),
    ("C115", 1, "Brand rows add up to the total", "Brand observed revenue", {}, _csv(f"{D04}/kpi_overview", {}, "est_revenue")),
    ("C116", 1, "Revenue change vs previous month, Nov 2019", "Revenue change vs previous month", {"month": ["2019-11"]}, _csv(f"{D04}/monthly_kpis", {"month_utc": "2019-11"}, "revenue_mom_pct", "pct")),
    ("C117", 1, "Session conversion CI low, all months", "Session conversion CI low", {}, _csv(R5, {"metric": "session_conversion"}, "ci_low")),
    ("C118", 1, "Brand revenue share, runail (Day 4 rounds to 4 dp)", "Brand revenue share", {"brand": ["runail"]}, _csv(f"{D04}/brand_top10", {"brand_group": "runail"}, "revenue_share_pct", "pct", True)),
    ("C201", 2, "Funnel: sessions, nested, stage 3", "Funnel count", {"funnel": [NESTED], "stage": [3]}, _csv(f"{D05}/session_nested_funnel", {"stage_order": "3"}, "sessions")),
    ("C202", 2, "Funnel: sessions, chronological, stage 2", "Funnel count", {"funnel": [CHRONO], "stage": [2]}, _csv(f"{D05}/session_chronological_funnel", {"stage_order": "2"}, "sessions")),
    ("C203", 2, "Funnel: users, nested, stage 3", "Funnel count", {"funnel": [USERS], "stage": [3]}, _csv(f"{D05}/user_nested_funnel", {"stage_order": "3"}, "users")),
    ("C204", 2, "Funnel step conversion: sessions, nested, stage 2", "Funnel step conversion", {"funnel": [NESTED], "stage": [2]}, _csv(f"{D05}/session_nested_funnel", {"stage_order": "2"}, "conversion_from_previous_pct", "pct")),
    ("C205", 2, "View to cart, all months", "View to cart", {}, _csv(R5, {"metric": "session_view_to_cart_nested"}, "rate")),
    ("C206", 2, "Cart to purchase, all months", "Cart to purchase", {}, _csv(R5, {"metric": "session_cart_to_purchase_nested"}, "rate")),
    ("C207", 2, "View to cart, Oct 2019 (Day 5 rounds to 4 dp)", "View to cart", {"month": ["2019-10"]}, _csv(f"{D05}/monthly_session_funnel", {"month_utc": "2019-10"}, "view_to_cart_pct", "pct", True)),
    ("C208", 2, "Price band 5 purchase rate", "Price band purchase rate", {"band": [5]}, _csv(R5, {"metric": "price_band:band_5:purchase_rate"}, "rate")),
    ("C209", 2, "Price band 5: rest of sessions purchase rate", "Rest of sessions purchase rate", {"band": [5]}, _csv(f"{D05}/price_band_funnel", {"segment_order": "5"}, "rest_purchase_rate_pct", "pct")),
    ("C210", 2, "Cross-session recovery rate", "Cross-session recovery rate", {}, _csv(R5, {"metric": "recovery_ordered_rate"}, "rate")),
    ("C211", 2, "Price band 2 purchase rate CI high", "Price band purchase rate CI high", {"band": [2]}, _csv(R5, {"metric": "price_band:band_2:purchase_rate"}, "ci_high")),
    ("C301", 3, "Eligible first carts", "Eligible carts", {}, _csv(f"{D06}/ab_summary", {}, "eligible")),
    ("C302", 3, "Abandonment rate, all", "Abandonment rate", {}, _csv(R6, {"metric": "abandonment_rate"}, "rate")),
    ("C303", 3, "Abandonment rate, band 5", "Abandonment rate", {"band": [5]}, _csv(R6, {"metric": "price_band:band_5:abandonment_rate"}, "rate")),
    ("C304", 3, "Abandonment rate, Jan 2020", "Abandonment rate", {"month": ["2020-01"]}, _csv(R6, {"metric": "abandonment_rate_2020-01"}, "rate")),
    ("C305", 3, "Abandonment rate, band 5 AND Jan 2020 = BLANK (no band × month table)", "Abandonment rate", {"band": [5], "month": ["2020-01"]}, ("blank",)),
    ("C306", 3, "Value at risk, all", "Value at risk", {}, _csv(f"{D06}/lk_summary", {}, "leakage_at_cart_price")),
    ("C307", 3, "Value at risk, Dec 2019", "Value at risk", {"month": ["2019-12"]}, _csv(f"{D06}/lk_by_month", {"cart_month_utc": "2019-12"}, "leakage_at_cart_price")),
    ("C308", 3, "Share of value at risk, band 5 (Day 6 rounds to 4 dp)", "Share of value at risk", {"band": [5]}, _csv(f"{D06}/lk_by_price_band", {"price_band_order": "5"}, "share_of_leakage_pct", "pct", True)),
    ("C309", 3, "Removal rate, all", "Removal rate", {}, _csv(R6, {"metric": "removal_rate"}, "rate")),
    ("C310", 3, "Removal rate, band 2", "Removal rate", {"band": [2]}, _csv(R6, {"metric": "price_band:band_2:removal_rate"}, "rate")),
    ("C311", 3, "Removal rate with a month selected = BLANK", "Removal rate", {"month": ["2019-11"]}, ("blank",)),
    ("C312", 3, "Bought after removing", "Bought after removing", {}, _csv(R6, {"metric": "conversion_after_removal"}, "rate")),
    ("C313", 3, "Bought, never removed", "Bought, never removed", {}, _csv(R6, {"metric": "conversion_if_not_removed"}, "rate")),
    ("C314", 3, "Abandonment rate CI high, all", "Abandonment rate CI high", {}, _csv(R6, {"metric": "abandonment_rate"}, "ci_high")),
    ("C315", 3, "Abandonment rate CI low, band 1", "Abandonment rate CI low", {"band": [1]}, _csv(R6, {"metric": "price_band:band_1:abandonment_rate"}, "ci_low")),
    ("C316", 3, "Bought within 14 days (delay curve)", "Bought within window", {"delay_window": [8]}, _csv(f"{D06M}/m1_delay_grid_first_carts", {"window_order": "8"}, "conversion_within_pct", "pct")),
    ("C317", 3, "Brand rows add up to the overall abandonment rate", "Brand abandonment rate", {}, _csv(R6, {"metric": "abandonment_rate"}, "rate")),
    ("C318", 3, "Brand abandonment rate, runail (Day 6 rounds to 4 dp)", "Brand abandonment rate", {"brand": ["runail"]}, _csv(f"{D06}/ab_by_brand", {"brand_segment": "runail"}, "abandonment_rate_pct", "pct", True)),
    ("C319", 3, "Median hours to purchase", "Median hours to purchase", {}, _csv(f"{D06}/ab_conversion_timing", {}, "p50_hours")),
    ("C320", 3, "Abandoned carts, Oct 2019", "Abandoned carts", {"month": ["2019-10"]}, _csv(f"{D06}/ab_by_month", {"cart_month_utc": "2019-10"}, "abandoned")),
    ("C401", 4, "Retention, Oct 2019 cohort, month +1", "Retention rate", {"cohort": ["2019-10"], "offset": [1]}, _csv(R7, {"metric": "retention 2019-10 +1"}, "rate")),
    ("C402", 4, "Retention, Nov 2019 cohort, month +2", "Retention rate", {"cohort": ["2019-11"], "offset": [2]}, _csv(R7, {"metric": "retention 2019-11 +2"}, "rate")),
    ("C403", 4, "Repeat purchase rate, 30 days", "Repeat purchase rate", {"repeat_days": [30]}, _csv(R7, {"metric": "repeat within 30 days"}, "rate")),
    ("C404", 4, "Repeat purchase rate, 60 days", "Repeat purchase rate", {"repeat_days": [60]}, _csv(R7, {"metric": "repeat within 60 days"}, "rate")),
    ("C405", 4, "Share of buyers, Champions (Day 7 rounds to 4 dp)", "Share of buyers", {"segment": ["Champions"]}, _csv(f"{D07}/rfm_segments", {"segment": "Champions"}, "share_of_buyers_pct", "pct", True)),
    ("C406", 4, "Share of revenue, Champions (Day 7 rounds to 4 dp)", "Share of revenue", {"segment": ["Champions"]}, _csv(f"{D07}/rfm_segments", {"segment": "Champions"}, "share_of_revenue_pct", "pct", True)),
    ("C407", 4, "Segments add up to all buyers", "Segment buyers", {}, _csv(f"{D04}/kpi_overview", {}, "buyers")),
    ("C408", 4, "Segments add up to observed revenue", "Segment revenue", {}, _csv(f"{D04}/kpi_overview", {}, "est_revenue")),
    ("C409", 4, "Lost: band 5 share of segment revenue (Day 7 rounds to 4 dp)", "Segment revenue share by price band", {"segment": ["Lost"], "band": [5]}, _csv(f"{D07}/segment_price_band_mix", {"segment": "Lost", "price_band_order": "5"}, "share_of_segment_revenue_pct", "pct", True)),
    ("C410", 4, "R × F grid adds up to all buyers", "R x F buyers", {}, _csv(f"{D04}/kpi_overview", {}, "buyers")),
    ("C411", 4, "One-time buyer share", "One-time buyer share", {}, _csv(f"{D07}/rfm_frequency_distribution", {"f_score": "1"}, "share_of_buyers_pct", "pct")),
    ("C412", 4, "Revenue per buyer, Champions (Day 7 rounds to 2 dp)", "Revenue per buyer", {"segment": ["Champions"]}, _csv(f"{D07}/rfm_segments", {"segment": "Champions"}, "revenue_per_buyer", rounded=True)),
    ("C413", 4, "Repeat purchase rate CI low, 7 days", "Repeat purchase rate CI low", {"repeat_days": [7]}, _csv(R7, {"metric": "repeat within 7 days"}, "ci_low")),
    ("C414", 4, "Median days to second purchase", "Median days to second purchase", {}, _csv(f"{D07}/repeat_summary", {}, "p50_days_to_second")),
    ("C501", 5, "Waterfall ends at the reminder candidates", "Flow carts", {}, _csv(f"{D09}/rc_population", {}, "reminder_candidates")),
    ("C502", 5, "Messages, daily bundle", "Messages", {"policy": [B]}, _csv(f"{D09}/rc_totals", {"policy": B}, "messages")),
    ("C503", 5, "Messages, per cart", "Messages", {"policy": [PC]}, _csv(f"{D09}/rc_totals", {"policy": PC}, "messages")),
    ("C504", 5, "Abandoned contacted carts, daily bundle", "Abandoned contacted carts", {"policy": [B]}, _csv(f"{D09}/rc_totals", {"policy": B}, "abandoned")),
    ("C505", 5, "Recovered carts, bundle, 1%", "Recovered carts", {"policy": [B], "rate_bp": [100]}, _csv(SN, {"policy": B, "scenario": "conservative"}, "recovered_carts")),
    ("C506", 5, "Recovered revenue, bundle, 3%", "Recovered revenue", {"policy": [B], "rate_bp": [300]}, _csv(SN, {"policy": B, "scenario": "moderate"}, "recovered_revenue")),
    ("C507", 5, "Net contribution, bundle, 5%", "Net contribution", {"policy": [B], "rate_bp": [500]}, _csv(SN, {"policy": B, "scenario": "optimistic"}, "net_contribution")),
    ("C508", 5, "Net contribution, per cart, 3%", "Net contribution", {"policy": [PC], "rate_bp": [300]}, _csv(SN, {"policy": PC, "scenario": "moderate"}, "net_contribution")),
    ("C509", 5, "Break-even rate, bundle, defaults", "Break-even recovery rate", {"policy": [B]}, _csv(SN, {"policy": B, "scenario": "conservative"}, "break_even_rate")),
    ("C510", 5, "Break-even rate, per cart, defaults", "Break-even recovery rate", {"policy": [PC]}, _csv(SN, {"policy": PC, "scenario": "conservative"}, "break_even_rate")),
    ("C511", 5, "Break-even rate, bundle, 5% discount", "Break-even recovery rate", {"policy": [B], "discount_bp": [500]}, _csv(f"{D09}/sens_rate_x_discount", {"policy": B, "recovery_rate": "0.01", "discount_rate": "0.05"}, "break_even_rate")),
    ("C512", 5, "Net contribution, bundle, 7.5%, cost 0.05", "Net contribution", {"policy": [B], "rate_bp": [750], "cost_key": [500]}, _csv(f"{D09}/sens_rate_x_cost", {"policy": B, "recovery_rate": "0.075", "cost_per_message": "0.05"}, "net_contribution")),
    ("C513", 5, "Net contribution, per cart, 2%, margin 50%", "Net contribution", {"policy": [PC], "rate_bp": [200], "margin_bp": [5000]}, _csv(f"{D09}/sens_rate_x_margin", {"policy": PC, "recovery_rate": "0.02", "gross_margin": "0.5"}, "net_contribution")),
    ("C514", 5, "Recovered revenue, bundle, band 5, 3%", "Recovered revenue", {"policy": [B], "band": [5], "rate_bp": [300]}, _csv(f"{D09}/scenarios_by_band", {"policy": B, "price_band_order": "5", "scenario": "moderate"}, "recovered_revenue")),
    ("C515", 5, "Net contribution, bundle, band 1, 1%", "Net contribution", {"policy": [B], "band": [1], "rate_bp": [100]}, _csv(f"{D09}/scenarios_by_band", {"policy": B, "price_band_order": "1", "scenario": "conservative"}, "net_contribution")),
    ("C516", 5, "Purchasing-session equivalent, bundle, 1%", "Purchasing-session equivalent", {"policy": [B], "rate_bp": [100]}, _csv(SN, {"policy": B, "scenario": "conservative"}, "purchasing_session_equivalent")),
    ("C517", 5, "Share of observed revenue, bundle, 5%", "Share of observed revenue", {"policy": [B], "rate_bp": [500]}, _csv(SN, {"policy": B, "scenario": "optimistic"}, "share_of_total_revenue")),
    ("C518", 5, "Return on cost, bundle, 1%", "Return on cost", {"policy": [B], "rate_bp": [100]}, _csv(SN, {"policy": B, "scenario": "conservative"}, "return_on_cost")),
    ("C519", 5, "Cost per recovered cart, per cart, 5%", "Cost per recovered cart", {"policy": [PC], "rate_bp": [500]}, _csv(SN, {"policy": PC, "scenario": "optimistic"}, "cost_per_recovered_cart")),
    ("C520", 5, "Implied relative uplift, bundle, 3%", "Implied relative uplift", {"policy": [B], "rate_bp": [300]}, _csv(SN, {"policy": B, "scenario": "moderate"}, "implied_relative_uplift")),
    ("C521", 5, "Recovered revenue CI low, bundle, 3%", "Recovered revenue CI low", {"policy": [B], "rate_bp": [300]}, _csv(f"{D09}/scenario_ci", {"policy": B, "scenario": "moderate", "output": "recovered_revenue"}, "ci_low")),
    ("C522", 5, "Net contribution CI high, per cart, 1%", "Net contribution CI high", {"policy": [PC], "rate_bp": [100]}, _csv(f"{D09}/scenario_ci", {"policy": PC, "scenario": "conservative", "output": "net_contribution"}, "ci_high")),
    ("C523", 5, "No CI at a custom rate (2%)", "Recovered revenue CI low", {"policy": [B], "rate_bp": [200]}, ("blank",)),
    ("C524", 5, "No CI at a custom cost (0.02)", "Net contribution CI low", {"policy": [B], "rate_bp": [100], "cost_key": [200]}, ("blank",)),
    ("C525", 5, "Recovered carts with both policies = BLANK", "Recovered carts", {"rate_bp": [100]}, ("blank",)),
    ("C526", 5, "Recovered carts with a month selected = BLANK", "Recovered carts", {"policy": [B], "month": ["2019-11"]}, ("blank",)),
    ("C527", 5, "Default recovery rate = conservative scenario", "Recovered carts", {"policy": [B]}, _csv(SN, {"policy": B, "scenario": "conservative"}, "recovered_carts")),
    ("C528", 5, "Total cost CI high, bundle, 5%", "Total cost CI high", {"policy": [B], "rate_bp": [500]}, _csv(f"{D09}/scenario_ci", {"policy": B, "scenario": "optimistic", "output": "total_cost"}, "ci_high")),
    ("C529", 5, "Sensitivity grid cell: bundle, 0.5%, cost 0.001", "Sensitivity net contribution", {"policy": [B], "lever": ["Cost per message"], "sens_rate": [50], "lever_key": [10]}, _csv(f"{D09}/sens_rate_x_cost", {"policy": B, "recovery_rate": "0.005", "cost_per_message": "0.001"}, "net_contribution")),
    ("C530", 5, "Sensitivity break-even: per cart, margin 40%", "Sensitivity break-even rate", {"policy": [PC], "lever": ["Gross margin"], "lever_key": [4000]}, _csv(f"{D09}/sens_rate_x_margin", {"policy": PC, "recovery_rate": "0.01", "gross_margin": "0.4"}, "break_even_rate")),
    ("C531", 5, "Propensity decile 1: carts bought later", "Decile later purchase rate", {"decile": [1]}, _csv(f"{D08}/test_deciles", {"decile": "1"}, "later_purchase_rate_pct", "pct")),
    ("C532", 5, "Propensity deciles add up to the test base rate", "Decile later purchase rate", {}, _csv(f"{D08}/test_metrics", {"metric": "base_rate"}, "estimate")),
    ("C533", 5, "Top 3 deciles: share of later purchases", "Cumulative share of later purchases", {"decile": [3]}, _csv(f"{D08}/test_deciles", {"decile": "3"}, "cumulative_share_of_bought_later_pct", "pct")),
]


def _dax_lit(v, kind: str) -> str:
    return str(int(v)) if kind == "int" else '"' + str(v) + '"'


def check_dax(filters: dict) -> list[str]:
    out = []
    for k, vals in filters.items():
        col, kind = FILTER_COLUMNS[k]
        out.append(f"TREATAS ( {{ {', '.join(_dax_lit(v, kind) for v in vals)} }}, {col} )")
    return out


# Power BI Desktop compiled only the first 8,192 characters of the original single-SWITCH [Check actual]
# (11,045 characters): the engine reported "The syntax for '' is incorrect" with the expression cut at
# exactly 8,192 characters (reports/day10_powerbi_desktop_checks/measure_status.csv, 2026-12-11). Every
# measure is therefore kept far below that length, and [Check actual] dispatches to short part measures.
MAX_MEASURE_CHARS = 4000     # hard limit checked by dax_lint and src/powerbi_project.py (observed cut: 8,192)
CHECK_PART_CHARS = 3000      # target length of one "Check actual part" measure

# Power BI Desktop 2.160 (model saved at compatibility level 1606) rejected all six check measures with
# "The syntax for 'id' is incorrect" when their variable was named `id` (user's Desktop run, 2026-12-17).
# The check id is therefore held in a descriptive variable, and dax_lint refuses `id` and DAX keywords as
# variable names in every measure.
CHECK_VAR = "selected_check"
FORBIDDEN_VAR_NAMES = {
    "id", "var", "return", "define", "evaluate", "measure", "column", "table", "function", "order", "by", "asc",
    "desc", "start", "at", "true", "false", "not", "and", "or", "in", "if", "switch", "blank", "values", "all",
    "filter", "calculate", "selectedvalue", "date", "time", "year", "month", "day", "hour", "minute", "second",
    "value", "currency", "integer", "boolean", "string", "double", "decimal", "datetime", "variant", "scalar",
}


def _check_branches() -> list[tuple[str, str]]:
    out = []
    for cid, _p, _d, measure, filters, _e in CHECKS:
        f = check_dax(filters)
        out.append((cid, f"CALCULATE ( [{measure}], {', '.join(f)} )" if f else f"[{measure}]"))
    return out


def _part_dax(branches: list[tuple[str, str]]) -> str:
    resets = ", ".join(f"REMOVEFILTERS ( {t} )" for t in RESET_TABLES)
    body = ",\n            ".join(f'"{cid}", {expr}' for cid, expr in branches)
    return (f"VAR {CHECK_VAR} = SELECTEDVALUE ( pbi_checks[check_id] )\nRETURN\n    CALCULATE (\n        SWITCH ( {CHECK_VAR},\n            {body}\n        ),\n"
            f"        {resets}\n    )")


def check_actual_parts() -> list[list[tuple[str, str]]]:
    """The checks in id order, cut into consecutive groups whose part measure stays under CHECK_PART_CHARS."""
    parts: list[list[tuple[str, str]]] = [[]]
    for br in _check_branches():
        if parts[-1] and len(_part_dax(parts[-1] + [br])) > CHECK_PART_CHARS:
            parts.append([])
        parts[-1].append(br)
    return parts


def check_part_name(k: int) -> str:
    return f"Check actual part {k}"


def check_actual_dax() -> str:
    """Dispatch on the check id (format Cddd, so text order = id order) to the part that holds it."""
    v = CHECK_VAR
    arms = [f'{v} >= "{p[0][0]}" && {v} <= "{p[-1][0]}", [{check_part_name(k)}]' for k, p in enumerate(check_actual_parts(), 1)]
    return (f"VAR {v} = SELECTEDVALUE ( pbi_checks[check_id] )\nRETURN\n    SWITCH ( TRUE (),\n        "
            + ",\n        ".join(arms) + "\n    )")


CHECK_MEASURES = [
    ("Check actual", "6", "General", check_actual_dax(), "The DAX measure under the check's filters."),
    *[(check_part_name(k), "6", "General", _part_dax(p), f"Helper of [Check actual]: checks {p[0][0]}-{p[-1][0]}.")
      for k, p in enumerate(check_actual_parts(), 1)],
    ("Check status", "6", F_TEXT,
     "VAR a = [Check actual] VAR e = SELECTEDVALUE ( pbi_checks[expected] ) VAR tol = SELECTEDVALUE ( pbi_checks[tolerance] ) "
     "RETURN IF ( SELECTEDVALUE ( pbi_checks[expect_blank] ) = 1, IF ( ISBLANK ( a ), \"PASS\", \"FAIL\" ), "
     "IF ( NOT ( ISBLANK ( a ) ) && ABS ( a - e ) <= tol, \"PASS\", \"FAIL\" ) )", "PASS / FAIL."),
    ("Checks passed", "6", F_COUNT, "SUMX ( pbi_checks, IF ( [Check status] = \"PASS\", 1, 0 ) )", ""),
    ("Checks total", "6", F_COUNT, "COUNTROWS ( pbi_checks )", ""),
    ("Check status colour", "6", F_TEXT, "IF ( [Check status] = \"PASS\", \"#0AAC23\", \"#DC3C3D\" )", "Formatting only."),
    ("Checks summary", "6", F_TEXT,
     "FORMAT ( [Checks passed], \"0\" ) & \" of \" & FORMAT ( [Checks total], \"0\" ) & IF ( [Checks passed] = [Checks total], "
     "\" reconciliation checks pass\", \" checks pass: FIX BEFORE PUBLISHING\" )", "Card on the About & Checks page."),
]


def all_measures():
    return MEASURES + CHECK_MEASURES


# ============================================================================ expected values for the checks

def _decimals(s: str) -> int:
    return len(s.split(".")[1]) if "." in s else 0


def build_checks(b_reports: Path) -> pd.DataFrame:
    cache: dict[str, pd.DataFrame] = {}
    rows = []
    for cid, page, desc, measure, filters, exp in CHECKS:
        if exp[0] == "blank":
            expected, blank, tol, src = "", "1", "0", "expected BLANK"
        else:
            _, rel, sel, col, mode, rounded = exp
            if rel not in cache:
                cache[rel] = read_text_csv(b_reports / f"{rel}.csv")
            raw = _select(cache[rel], sel, rel)[col]
            expected = TRANSFORM[mode](raw)
            e = abs(float(expected))
            tol = 1e-9 * max(1.0, e)
            if rounded:   # the source column is rounded: allow half a unit of its last decimal (after the shift)
                tol = max(tol, 0.5 * 10 ** -(_decimals(raw) + (2 if mode == "pct" else 0)))
            blank, tol = "0", repr(tol)
            src = f"{rel}.csv : {col}" + (f" ({', '.join(f'{k}={v}' for k, v in sel.items())})" if sel else "")
        rows.append({"check_id": cid, "page": str(page), "description": desc, "measure": measure,
                     "filters": "; ".join(f"{k} = {', '.join(map(str, v))}" for k, v in filters.items()) or "(none)",
                     "expected": expected, "expect_blank": blank, "tolerance": tol, "source": src})
    return pd.DataFrame(rows)


# ============================================================================ Python mirror of the DAX measures
# Evaluates every measure from the EXPORTED tables only, with the same rules as the DAX. Used to prove
# that the exported tables + measure logic reproduce every published value before Power BI is opened.

class Mirror:
    def __init__(self, tables: dict[str, pd.DataFrame], schema: pd.DataFrame):
        self.t = {}
        types = {(r.table, r.column): r.type for r in schema.itertuples()}
        for n, df in tables.items():
            d = df.copy()
            for c in d.columns:
                if types[(n, c)] in ("int", "number"):
                    d[c] = pd.to_numeric(d[c].where(d[c] != "", None), errors="raise").astype(float)
            self.t[n] = d
        self.hl = self.t["headline_metrics"].set_index("metric_id")

    # ---- context helpers
    def rows(self, table: str, f: dict, keys: dict[str, str]) -> pd.DataFrame:
        """Rows of `table` after the filters in f whose key maps to a column of this table (keys: filter -> column)."""
        d = self.t[table]
        for k, col in keys.items():
            if k in f:
                vals = f[k]
                d = d[d[col].isin([float(v) for v in vals] if d[col].dtype == float else vals)]
        return d

    @staticmethod
    def one(f: dict, k: str) -> bool:
        return k in f and len(f[k]) == 1

    def months(self, f) -> int:
        return len(f["month"]) if "month" in f else len(self.t["dim_month"])

    def h(self, mid: str, col: str = "value") -> float:
        return float(self.hl.loc[mid, col])

    def sel(self, f, table, key_col, filt, val_col):
        p = self.t[table]
        if filt in f:
            r = p[p[key_col] == float(f[filt][0])]
            if len(f[filt]) == 1:
                return float(r[val_col].iloc[0])
        return float(p[p.is_default == 1][val_col].iloc[0])

    # ---- measures
    def evaluate(self, m: str, f: dict):  # noqa: C901 (a flat dispatch mirrors the DAX list)
        T = self.t
        M = {"month": "month_key"}
        mk = lambda: self.rows("f_month_kpi", f, M)
        allm = self.months(f) == len(T["dim_month"])
        div = lambda a, b: (None if (a is None or b is None or b == 0) else a / b)
        bandf, monthf = "band" in f, "month" in f
        if m == "Observed revenue": return mk().est_revenue.sum()
        if m == "Purchasing sessions": return mk().purchasing_sessions.sum()
        if m == "Sessions": return mk().sessions.sum()
        if m in ("Visitors", "Buyers"):
            col = m.lower()
            return self.h(col) if allm else (mk()[col].sum() if self.months(f) == 1 else None)
        if m == "Session conversion": return div(mk().purchasing_sessions_session_month.sum(), mk().sessions.sum())
        if m == "Session conversion CI low":
            return self.h("session_conversion", "ci_low") if allm else (mk().session_conversion_ci_low.sum() if self.months(f) == 1 else None)
        if m == "User conversion": return div(self.evaluate("Buyers", f), self.evaluate("Visitors", f))
        if m == "Revenue per purchasing session": return div(mk().est_revenue.sum(), mk().purchasing_sessions.sum())
        if m == "Revenue change vs previous month": return mk().revenue_mom.sum() if self.months(f) == 1 else None
        if m == "Daily observed revenue":
            d = T["f_daily"]
            return (d[d.date.str[:7].isin(f["month"])] if monthf else d).est_revenue.sum()
        if m == "Brand observed revenue": return self.rows("f_brand", f, {"brand": "brand"}).est_revenue.sum()
        if m == "Brand revenue share": return div(self.evaluate("Brand observed revenue", f), T["f_brand"].est_revenue.sum())
        if m in ("Funnel count", "Funnel step conversion"):
            if not self.one(f, "funnel"): return None
            d = self.rows("f_funnel_stage", f, {"funnel": "funnel_key", "stage": "stage_order"})
            if m == "Funnel count": return d["count"].sum()
            return d.conversion_from_previous.sum() if self.one(f, "stage") else None
        if m == "View to cart": return div(mk().view_cart_sessions.sum(), mk().sessions_with_view.sum())
        if m == "Cart to purchase": return div(mk().view_cart_purchase_sessions.sum(), mk().view_cart_sessions.sum())
        if m.startswith("Price band purchase rate") or m == "Rest of sessions purchase rate":
            if not self.one(f, "band"): return None
            d = self.rows("f_band_funnel", f, {"band": "band_order"})
            return {"Price band purchase rate": div(d.sessions_purchase_in_segment.sum(), d.sessions_touched.sum()),
                    "Price band purchase rate CI high": d.purchase_rate_ci_high.sum(),
                    "Rest of sessions purchase rate": d.rest_purchase_rate.sum()}[m]
        if m == "Cross-session recovery rate": return self.h("cross_session_recovery")
        ab_cols = {"Eligible carts": "eligible", "Abandoned carts": "abandoned", "Value at risk": "leakage_at_cart_price"}
        if m in ab_cols:
            if bandf and monthf: return None
            if bandf: return self.rows("f_abandon_band", f, {"band": "band_order"})[ab_cols[m]].sum()
            return self.rows("f_abandon_month", f, M)[ab_cols[m]].sum()
        if m == "Abandonment rate": return div(self.evaluate("Abandoned carts", f), self.evaluate("Eligible carts", f))
        if m.startswith("Abandonment rate CI"):
            side = "ci_low" if m.endswith("low") else "ci_high"
            if bandf and monthf: return None
            if bandf: return self.rows("f_abandon_band", f, {"band": "band_order"})[f"abandonment_rate_{side}"].sum() if self.one(f, "band") else None
            if monthf: return self.rows("f_abandon_month", f, M)[f"abandonment_rate_{side}"].sum() if self.one(f, "month") else None
            return self.h("abandonment_rate", side)
        if m == "Share of value at risk":
            return div(self.evaluate("Value at risk", f), T["f_abandon_month"].leakage_at_cart_price.sum())
        if m == "Removal rate":
            if monthf: return None
            d = self.rows("f_abandon_band", f, {"band": "band_order"})
            return div(d.removed.sum(), d.eligible_rm.sum())
        if m == "Bought after removing": return self.h("conversion_after_removal")
        if m == "Bought, never removed": return self.h("conversion_if_not_removed")
        if m == "Median hours to purchase": return self.h("median_hours_to_purchase")
        if m == "Bought within window":
            return self.rows("f_delay_curve", f, {"delay_window": "window_order"}).conversion_within.sum() if self.one(f, "delay_window") else None
        if m == "Brand abandonment rate":
            d = self.rows("f_brand", f, {"brand": "brand"})
            return div(d.abandoned.sum(), d.eligible.sum())
        if m == "Retention rate":
            if not (self.one(f, "cohort") and self.one(f, "offset")): return None
            d = self.rows("f_cohort", f, {"cohort": "cohort_month_key", "offset": "month_offset"})
            return div(d.retained_buyers.sum(), d.cohort_buyers.sum())
        if m.startswith("Repeat purchase rate"):
            if not self.one(f, "repeat_days"): return None
            d = self.rows("f_repeat_window", f, {"repeat_days": "window_days"})
            return div(d.repeated_within.sum(), d.eligible_buyers.sum()) if m == "Repeat purchase rate" else d.repeat_rate_ci_low.sum()
        if m == "Median days to second purchase": return self.h("median_days_to_second")
        if m == "One-time buyer share": return self.h("one_time_buyer_share")
        orders = self._seg_orders(f) if "segment" in f else list(T["dim_rfm_segment"].segment_order.astype(float))
        seg = lambda: T["f_rfm_segment"][T["f_rfm_segment"].segment_order.isin(orders)]
        if m == "Segment buyers": return seg().buyers.sum()
        if m == "Segment revenue": return seg().revenue.sum()
        if m == "Share of buyers": return div(seg().buyers.sum(), T["f_rfm_segment"].buyers.sum())
        if m == "Share of revenue": return div(seg().revenue.sum(), T["f_rfm_segment"].revenue.sum())
        if m == "Revenue per buyer": return div(seg().revenue.sum(), seg().buyers.sum())
        if m == "Segment revenue share by price band":
            d = T["f_rfm_band_mix"][T["f_rfm_band_mix"].segment_order.isin(orders)]
            num = d[d.band_order.isin([float(v) for v in f["band"]])] if bandf else d
            return div(num.revenue.sum(), d.revenue.sum())
        if m == "R x F buyers": return T["f_rfm_rf_grid"].buyers.sum()
        if m == "Flow carts": return T["f_recovery_flow"].carts.sum()
        # ---- page 5
        base_ok = self.one(f, "policy") and not monthf
        rb = lambda col: (self.rows("f_recovery_base", f, {"policy": "policy_key", "band": "band_order"})[col].sum()
                          if base_ok else None)
        r = self.sel(f, "p_recovery_rate", "rate_bp", "rate_bp", "rate")
        c = self.sel(f, "p_cost", "cost_key", "cost_key", "cost_per_message")
        dd = self.sel(f, "p_discount", "discount_bp", "discount_bp", "discount_rate")
        mm = self.sel(f, "p_margin", "margin_bp", "margin_bp", "gross_margin")
        A, O, V, VO, Msg = (rb(k) for k in ["abandoned", "organic_later", "value_abandoned", "value_organic_later", "messages"])
        mul = lambda x, y: None if (x is None or y is None) else x * y
        rec, rv = mul(r, A), mul(r, V)
        msg = mul(c, Msg)
        disc = None if VO is None else dd * (VO + rv)
        cost = None if msg is None else msg + disc
        gm = mul(mm, rv)
        net = None if gm is None else gm - cost
        if m == "Messages": return Msg
        if m == "Abandoned contacted carts": return A
        if m == "Recovered carts": return rec
        if m == "Recovered revenue": return rv
        if m == "Net contribution": return net
        if m == "Purchasing-session equivalent": return div(rec, self.h("products_per_purchasing_session"))
        if m == "Share of observed revenue": return div(rv, self.h("total_observed_revenue"))
        if m == "Return on cost": return div(net, cost)
        if m == "Cost per recovered cart": return div(cost, rec)
        if m == "Implied relative uplift": return div(rec, O)
        if m == "Break-even recovery rate":
            return div(c * Msg + dd * VO, (mm - dd) * V) if (mm > dd and base_ok) else None
        if " CI " in m:
            defaults = all(self.sel({}, t, k, k, v) == self.sel(f, t, k, k, v) for t, k, v in
                           [("p_cost", "cost_key", "cost_per_message"), ("p_discount", "discount_bp", "discount_rate"),
                            ("p_margin", "margin_bp", "gross_margin")])
            rbp = self.sel(f, "p_recovery_rate", "rate_bp", "rate_bp", "rate_bp")
            ok = (self.one(f, "policy") and not bandf and not monthf and defaults
                  and rbp in set(T["dim_scenario"].rate_bp))
            if not ok: return None
            out = {"Recovered carts": "recovered_carts", "Recovered revenue": "recovered_revenue",
                   "Total cost": "total_cost", "Net contribution": "net_contribution"}[m.split(" CI ")[0]]
            side = m.split(" CI ")[1]
            d = self.rows("f_scenario", f, {"policy": "policy_key"})
            return float(d[d.rate_bp == rbp][f"{out}_ci_{side}"].max())
        if m in ("Sensitivity net contribution", "Sensitivity break-even rate"):
            d = self.rows("f_sensitivity", f, {"policy": "policy_key", "lever": "lever", "lever_key": "lever_key",
                                               "sens_rate": "rate_bp"})
            if m == "Sensitivity net contribution":
                return d.net_contribution.sum() if all(self.one(f, k) for k in ["policy", "lever", "sens_rate", "lever_key"]) else None
            return d.break_even_rate.max() if all(self.one(f, k) for k in ["policy", "lever", "lever_key"]) else None
        if m == "Decile later purchase rate":
            d = self.rows("f_propensity_decile", f, {"decile": "decile"})
            return div(d.bought_later.sum(), d.carts.sum())
        if m == "Cumulative share of later purchases":
            return self.rows("f_propensity_decile", f, {"decile": "decile"}).cumulative_share_of_bought_later.sum() if self.one(f, "decile") else None
        raise KeyError(f"no mirror for measure {m!r}")

    def _seg_orders(self, f) -> list:
        s = self.t["dim_rfm_segment"]
        return list(s[s.segment.isin(f["segment"])].segment_order.astype(float))


# ============================================================================ generated model files

def power_query(schema: pd.DataFrame, commit: str) -> str:
    mtype = {"int": "Int64.Type", "number": "type number", "date": "type date", "text": "type text"}
    lines = ["// Power Query (M) for every table. GENERATED by src/powerbi_export.py: do not edit by hand.",
             "// 1) Home > Transform data > Manage Parameters > New parameter:",
             "//      Name: DataRoot   Type: Text   Current value:",
             f"//      https://raw.githubusercontent.com/{REPO_PATH}/{commit}/powerbi/data/",
             "//    (keep the trailing slash; the commit pins the exact data version).",
             "// 2) For each table below: New Source > Blank Query > Advanced Editor, paste the block,",
             "//    and rename the query to the table name shown in its header line.",
             "// Columns are typed with culture en-US, so decimals load correctly on any Windows locale.", ""]
    for name, g in schema.groupby("table", sort=False):
        cols = list(g.itertuples())
        nonnum = [c.column for c in cols if c.type != "text"]
        typed = ", ".join(f'{{"{c.column}", {mtype[c.type]}}}' for c in cols)
        lines += [f"// ===== {name} =====",
                  "let",
                  f'    Source = Csv.Document(Web.Contents(DataRoot & "{name}.csv"), [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),',
                  "    Headers = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),",
                  ("    Blanks = Table.ReplaceValue(Headers, \"\", null, Replacer.ReplaceValue, {"
                   + ", ".join(f'"{c}"' for c in nonnum) + "}),") if nonnum else "    Blanks = Headers,",
                  f"    Typed = Table.TransformColumnTypes(Blanks, {{{typed}}}, \"en-US\")",
                  "in",
                  "    Typed", ""]
    return "\n".join(lines)


def measures_dax() -> str:
    out = ["// DAX measures. GENERATED by src/powerbi_export.py: do not edit by hand.",
           "// The generated Power BI project (powerbi/ecommerce_funnel_retention.pbip) already contains every measure.",
           "// Optional cross-check: Power BI Desktop > DAX query view > paste all > Run (the result is the reconciliation",
           "// table). Do NOT click 'Update model with changes': the project's measures are the source of truth.",
           "// The full check against the open model is powerbi/tools/run_checks.ps1.",
           "DEFINE"]
    for name, _page, _fmt, expr, _desc in all_measures():
        body = expr.replace("\n", "\n        ")
        out.append(f"    MEASURE '_measures'[{name}] =\n        {body}")
    out += ["EVALUATE",
            "    SELECTCOLUMNS ( pbi_checks, \"check_id\", pbi_checks[check_id], \"description\", pbi_checks[description],",
            "        \"expected\", pbi_checks[expected], \"actual\", [Check actual], \"status\", [Check status] )",
            "ORDER BY [check_id]",
            "EVALUATE",
            "    ROW ( \"summary\", [Checks summary] )", ""]
    return "\n".join(out)


def nonblank_chars(expr: str) -> int:
    """Length of an expression ignoring whitespace (indentation and line endings differ between TMDL and the engine)."""
    return len(re.sub(r"\s", "", expr))


def measures_table() -> pd.DataFrame:
    return pd.DataFrame([{"measure": n, "page": p, "format_string": f or "(text / boolean: leave as is)",
                          "description": d, "expression_nonblank_chars": nonblank_chars(e)}
                         for n, p, f, e, d in all_measures()])


# ============================================================================ validations

@dataclass
class Check:
    name: str
    expected: object
    actual: object

    @property
    def ok(self) -> bool:
        return self.expected == self.actual


def _dsum(s: pd.Series) -> Decimal:
    return sum((Decimal(v) for v in s if v != ""), Decimal(0))


def dax_lint(schema: pd.DataFrame) -> list[str]:
    """Static checks of the generated DAX: measure references resolve, table[column] references exist,
    brackets balance, every check has a branch."""
    names = {n for n, *_ in all_measures()}
    cols = {(r.table, r.column) for r in schema.itertuples()}
    tables = set(schema.table)
    errs = []
    for n, _p, _f, expr, _d in all_measures():
        text = re.sub(r'"[^"]*"', '""', expr)
        for ref in re.findall(r"(?<![\w'\]])\[([^\]]+)\]", text):
            if ref not in names:
                errs.append(f"{n}: unknown measure [{ref}]")
        for tb, c in re.findall(r"\b([a-z_][a-z0-9_]*)\[([^\]]+)\]", text):
            if (tb, c) not in cols:
                errs.append(f"{n}: unknown column {tb}[{c}]")
        for tb in re.findall(r"(?:REMOVEFILTERS|ALL|VALUES|COUNTROWS|ISFILTERED)\s*\(\s*([a-z_][a-z0-9_]*)\s*\)", text):
            if tb not in tables:
                errs.append(f"{n}: unknown table {tb}")
        if text.count("(") != text.count(")") or text.count("{") != text.count("}"):
            errs.append(f"{n}: unbalanced brackets")
    exprs = {n: e for n, _p, _f, e, _d in all_measures()}
    for n, e in exprs.items():
        declared = re.findall(r"\bVAR\s+([A-Za-z_][A-Za-z0-9_]*)\s*=", e)
        if len(declared) != len(re.findall(r"\bVAR\b", e)):
            errs.append(f"{n}: a VAR declaration does not have the form 'VAR name ='")
        for v in declared:
            if v.lower() in FORBIDDEN_VAR_NAMES:
                errs.append(f"{n}: variable name '{v}' is a DAX keyword or was rejected by Power BI Desktop")
            if v.lower() in tables:
                errs.append(f"{n}: variable name '{v}' is also a table name")
            if not re.search(rf"\b{v}\b", re.sub(rf"\bVAR\s+{v}\s*=", "", e)):
                errs.append(f"{n}: variable '{v}' is declared but never used")
        if len(e) > MAX_MEASURE_CHARS:
            errs.append(f"{n}: expression is {len(e)} characters (limit {MAX_MEASURE_CHARS}; Desktop cut one at 8,192)")
    parts = check_actual_parts()
    branch_ids = [cid for k in range(1, len(parts) + 1)
                  for cid in re.findall(r'^\s*"(C\d{3})", ', exprs[check_part_name(k)], re.M)]
    if branch_ids != [c[0] for c in CHECKS]:
        errs.append("Check actual parts: branches differ from the check list (each check exactly once, in order)")
    if re.findall(r"\[(Check actual part \d+)\]", exprs["Check actual"]) != [check_part_name(k) for k in range(1, len(parts) + 1)]:
        errs.append("Check actual: does not dispatch to every part exactly once")
    for cid, *_rest in CHECKS:
        if _rest[2] not in names:
            errs.append(f"{cid}: unknown measure {_rest[2]}")
    return errs


LABEL_COLUMNS = {"label", "month_label", "band_label", "band_short", "policy_label", "policy_description", "scenario_label",
                 "stage", "funnel_key", "step", "lever", "description", "brand_label", "window_label", "cohort_label",
                 "offset_label"}
PATH_PAT = re.compile(r"(?:\b[A-Za-z]:\\|/home/|/Users/|\\Users\\|@[a-z0-9-]+\.[a-z]{2,})", re.I)


def validate(t: dict[str, pd.DataFrame], prov: list[Prov], reports: Path, schema: pd.DataFrame,
             checks: pd.DataFrame, generated: dict[str, str]) -> list[Check]:
    out: list[Check] = []
    add = lambda n, e, a: out.append(Check(n, e, a))
    src = lambda rel: read_text_csv(reports / f"{rel}.csv")

    # 1. dimensions
    add("dim_month: 4 months, contiguous Oct 2019 - Jan 2020", ["2019-10", "2019-11", "2019-12", "2020-01"], list(t["dim_month"].month_key))
    dd = pd.to_datetime(t["dim_date"].date)
    add("dim_date: 123 contiguous UTC days", (123, True), (len(dd), bool((dd.diff().dropna() == pd.Timedelta(days=1)).all())))
    add("dim_price_band: bands 1-5 + no valid price", ["1", "2", "3", "4", "5", "6"], list(t["dim_price_band"].band_order))
    add("dim_rfm_segment: six segments", 6, len(t["dim_rfm_segment"]))
    add("parameter tables: exactly one default each", [1, 1, 1, 1],
        [int((t[p].is_default == "1").sum()) for p in ["p_recovery_rate", "p_cost", "p_discount", "p_margin"]])
    add("default recovery rate = conservative scenario rate", t["dim_scenario"].set_index("scenario_key").loc["conservative", "rate_bp"],
        t["p_recovery_rate"].set_index("is_default").loc["1", "rate_bp"])

    # 2. every copied value equals its source (fresh read; exact text / exact decimal shift)
    bad = 0
    compared = 0
    for p in prov:
        if not p.cols:
            continue
        s = _prepare(src(p.rel), p.where, p.derive)
        exp = pd.DataFrame({o: s[k] for o, k in zip(p.out_on, p.src_on)})
        for oc, (sc, mode) in p.cols.items():
            exp[oc] = s[sc].map(TRANSFORM[mode])
        tab = t[p.table]
        for k, v in (p.block or {}).items():      # stacked tables: compare within the matching block
            tab = tab[tab[k] == v]
        m = tab.merge(exp, on=p.out_on, how="left", suffixes=("", "__src"), indicator=True)
        bad += int((m["_merge"] != "both").sum()) if not p.where and not p.derive else 0
        m = m[m["_merge"] == "both"]
        for oc in p.cols:
            compared += len(m)
            bad += int((m[oc] != m[f"{oc}__src"]).sum())
    add("every copied value equals its source CSV (text identical, or exact decimal shift for percentages)", 0, bad)
    add("values compared against the sources", True, compared > 2000)

    # 3. keys exist in their dimensions
    def keys_ok(fact, col, dim, dcol):
        return set(t[fact][col]) - {""} <= set(t[dim][dcol])
    pairs = [("f_month_kpi", "month_key", "dim_month", "month_key"), ("f_abandon_month", "month_key", "dim_month", "month_key"),
             ("f_recovery_base", "month_key", "dim_month", "month_key"), ("f_cohort", "cohort_month_key", "dim_month", "month_key"),
             ("dim_date", "month_key", "dim_month", "month_key"), ("f_daily", "date", "dim_date", "date"),
             ("f_band_funnel", "band_order", "dim_price_band", "band_order"), ("f_abandon_band", "band_order", "dim_price_band", "band_order"),
             ("f_rfm_band_mix", "band_order", "dim_price_band", "band_order"), ("f_recovery_base", "band_order", "dim_price_band", "band_order"),
             ("f_scenario_band", "band_order", "dim_price_band", "band_order"), ("f_recovery_base", "policy_key", "dim_policy", "policy_key"),
             ("f_scenario", "policy_key", "dim_policy", "policy_key"), ("f_scenario_band", "policy_key", "dim_policy", "policy_key"),
             ("f_sensitivity", "policy_key", "dim_policy", "policy_key"), ("f_scenario", "scenario_key", "dim_scenario", "scenario_key"),
             ("f_scenario_band", "scenario_key", "dim_scenario", "scenario_key"), ("f_rfm_segment", "segment_order", "dim_rfm_segment", "segment_order"),
             ("f_rfm_band_mix", "segment_order", "dim_rfm_segment", "segment_order"), ("f_sensitivity", "rate_bp", "p_recovery_rate", "rate_bp")]
    add("every fact key exists in its dimension (20 relationships)", [], [f"{a}.{b}" for a, b, c, d in pairs if not keys_ok(a, b, c, d)])
    lev = t["f_sensitivity"]
    add("every sensitivity lever value is a slicer value", True,
        set(lev[lev.lever_order == "1"].lever_key) <= set(t["p_cost"].cost_key)
        and set(lev[lev.lever_order == "2"].lever_key) <= set(t["p_discount"].discount_bp)
        and set(lev[lev.lever_order == "3"].lever_key) <= set(t["p_margin"].margin_bp))

    # 4. additive facts add up to the published totals (exact decimals)
    ov = src(f"{D04}/kpi_overview").iloc[0]
    fm, fdaily = t["f_month_kpi"], t["f_daily"]
    for c in ["est_revenue", "purchasing_sessions", "sessions", "valid_purchase_events"]:
        add(f"months add up to the Day 4 total: {c}", Decimal(ov[c]), _dsum(fm[c]))
        add(f"days add up to the Day 4 total: {c}", Decimal(ov[c]), _dsum(fdaily[c]))
    add("Day 5 purchasing sessions by session month add up to the total", Decimal(ov.purchasing_sessions), _dsum(fm.purchasing_sessions_session_month))
    add("Day 4 and Day 5 monthly sessions agree", list(fm.sessions), list(fm.sessions_d5))
    add("Day 4 and Day 5 monthly visitors and buyers agree", (list(fm.visitors), list(fm.buyers)), (list(fm.visitors_d5), list(fm.buyers_d5)))
    add("months do NOT add up to distinct visitors (why Visitors is not a SUM)", True, _dsum(fm.visitors) != Decimal(ov.visitors))
    ab = src(f"{D06}/ab_summary").iloc[0]
    lk = src(f"{D06}/lk_summary").iloc[0]
    rm = src(f"{D06}/rm_summary").iloc[0]
    for fact in ["f_abandon_month", "f_abandon_band", "f_brand"]:
        for c in ["eligible", "converted_within_window", "abandoned"]:
            add(f"{fact} adds up to Day 6: {c}", Decimal(ab[c]), _dsum(t[fact][c]))
        add(f"{fact} adds up to Day 6 value at risk", Decimal(lk.leakage_at_cart_price), _dsum(t[fact].leakage_at_cart_price))
    add("f_abandon_band removals add up to Day 6", (Decimal(rm.eligible), Decimal(rm.removed)),
        (_dsum(t["f_abandon_band"].eligible_rm), _dsum(t["f_abandon_band"].removed)))
    add("f_brand revenue adds up to the Day 4 total", Decimal(ov.est_revenue), _dsum(t["f_brand"].est_revenue))
    for fact in ["f_rfm_segment", "f_rfm_rf_grid"]:
        add(f"{fact} adds up to buyers and revenue", (Decimal(ov.buyers), Decimal(ov.est_revenue)),
            (_dsum(t[fact].buyers), _dsum(t[fact].revenue)))
    add("f_rfm_segment: Day 7 segment and profile buyers agree", list(t["f_rfm_segment"].buyers), list(t["f_rfm_segment"].buyers_profile))
    add("f_rfm_band_mix adds up to observed revenue", Decimal(ov.est_revenue), _dsum(t["f_rfm_band_mix"].revenue))
    co = t["f_cohort"]
    add("cohorts: month +0 retains every cohort buyer; cohorts add up to buyers", (True, Decimal(ov.buyers)),
        (bool((co[co.month_offset == "0"].retained_buyers == co[co.month_offset == "0"].cohort_buyers).all()),
         _dsum(co[co.month_offset == "0"].cohort_buyers)))
    pop = src(f"{D09}/rc_population").iloc[0]
    add("recovery waterfall ends at the reminder candidates", Decimal(pop.reminder_candidates), _dsum(t["f_recovery_flow"].carts))
    tot = src(f"{D09}/rc_totals").set_index("policy")
    for p in ["daily_bundle", "per_cart"]:
        base = t["f_recovery_base"][t["f_recovery_base"].policy_key == p]
        add(f"f_recovery_base adds up to rc_totals ({p}; counts and money exact)",
            [Decimal(tot.loc[p, c]) for c in ["contacted_carts", "organic_later", "abandoned", "value_abandoned", "value_organic_later"]],
            [_dsum(base[c]) for c in ["contacted_carts", "organic_later", "abandoned", "value_abandoned", "value_organic_later"]])
        add(f"f_recovery_base messages add up to rc_totals ({p}; 6 decimals, as Day 9)", f"{float(tot.loc[p, 'messages']):.6f}",
            f"{float(_dsum(base.messages)):.6f}")
    tm = src(f"{D08}/test_metrics").set_index("metric")
    de = t["f_propensity_decile"]
    add("deciles add up to the test set", Decimal(tm.loc["pr_auc", "test_carts"]), _dsum(de.carts))

    # 5. the Day 9 formulas re-run from the exported base reproduce every published scenario, band row and grid cell
    mirror = Mirror(t, schema)
    worst = 0.0
    n = 0
    def cmp(pub, got):
        nonlocal worst, n
        if pub == "" or got is None:
            ok = (pub == "") == (got is None)
            worst = max(worst, 0.0 if ok else float("inf"))
        else:
            worst = max(worst, abs(float(pub) - got) / max(1.0, abs(float(pub))))
        n += 1
    meas = {"recovered_carts": "Recovered carts", "recovered_revenue": "Recovered revenue", "net_contribution": "Net contribution",
            "purchasing_session_equivalent": "Purchasing-session equivalent", "share_of_total_revenue": "Share of observed revenue",
            "return_on_cost": "Return on cost", "cost_per_recovered_cart": "Cost per recovered cart",
            "implied_relative_uplift": "Implied relative uplift", "break_even_rate": "Break-even recovery rate"}
    for r in t["f_scenario"].itertuples():
        for col, mname in meas.items():
            cmp(getattr(r, col), mirror.evaluate(mname, {"policy": [r.policy_key], "rate_bp": [r.rate_bp]}))
    for r in t["f_scenario_band"].itertuples():
        for col in ["recovered_carts", "recovered_revenue", "net_contribution", "break_even_rate"]:
            cmp(getattr(r, col), mirror.evaluate(meas[col], {"policy": [r.policy_key], "band": [r.band_order], "rate_bp": [r.rate_bp]}))
    key = {"1": "cost_key", "2": "discount_bp", "3": "margin_bp"}
    for r in t["f_sensitivity"].itertuples():
        f = {"policy": [r.policy_key], "rate_bp": [r.rate_bp], key[r.lever_order]: [r.lever_key]}
        cmp(r.net_contribution, mirror.evaluate("Net contribution", f))
        cmp(r.break_even_rate, mirror.evaluate("Break-even recovery rate", f))
    add("Day 9 formulas from the exported base reproduce every scenario, band and grid value (relative 1e-9)",
        (True, len(t["f_scenario"]) * len(meas) + len(t["f_scenario_band"]) * 4 + len(t["f_sensitivity"]) * 2), (worst <= 1e-9, n))
    add("scenario tables complete: 2 policies x 3 scenarios; x 6 bands; 224 grid cells",
        (6, 36, 224), (len(t["f_scenario"]), len(t["f_scenario_band"]), len(t["f_sensitivity"])))

    # 6. the DAX mirror reproduces every reconciliation check from the exported tables alone
    fails = []
    for row, (cid, _p, _d, measure, filters, _e) in zip(checks.itertuples(), CHECKS):
        got = mirror.evaluate(measure, {k: list(v) for k, v in filters.items()})
        if row.expect_blank == "1":
            if got is not None:
                fails.append(f"{cid} expected BLANK, got {got}")
        elif got is None or abs(got - float(row.expected)) > float(row.tolerance):
            fails.append(f"{cid} expected {row.expected}, got {got}")
    add(f"Python mirror of the DAX measures passes all {len(CHECKS)} reconciliation checks", [], fails)
    add("reconciliation checks cover all five analytical pages", ["1", "2", "3", "4", "5"], sorted(set(checks.page)))

    # 7. generated DAX and M
    add("DAX: every measure / column / table reference resolves; brackets balance", [], dax_lint(schema))
    add("Power Query: one query per exported table", sorted(t), sorted(re.findall(r"// ===== (\S+) =====", generated["power_query.m"])))

    # 8. headline metrics
    hm = t["headline_metrics"]
    add("headline metrics: unique ids, known kinds and periods", (True, True, True),
        (hm.metric_id.is_unique, set(hm.kind) <= {"observed", "derived", "hypothetical"},
         set(hm.period_key) <= set(t["dim_period"].period_key)))
    add("every hypothetical headline is labelled as such in its caveat", True,
        all("Hypothetical" in c for c in hm[hm.kind == "hypothetical"].caveat))

    # 9. wording and privacy
    bad_words = []
    for n_, df in t.items():
        for c in df.columns:
            if c in LABEL_COLUMNS:
                for v in df[c]:
                    if re.search(r"\borders?\b|\bAOV\b|estimated revenue", v, re.I):
                        bad_words.append(f"{n_}.{c}: {v}")
    for name, _p, _f, _e, _d in all_measures():
        if re.search(r"\borders?\b|\bAOV\b|estimated revenue", name, re.I):
            bad_words.append(f"measure: {name}")
    add("labels never call purchasing sessions orders (no 'order', 'AOV', 'estimated revenue')", [], bad_words)
    leaks = [f"{n_}" for n_, df in t.items() if df.apply(lambda col: col.str.contains(PATH_PAT)).any().any()]
    leaks += [k for k, v in generated.items() if PATH_PAT.search(v)]
    add("no absolute paths or e-mail addresses in any output", [], leaks)
    return out


# ============================================================================ run

def export(reports: Path = config.REPORTS_DIR, out_dir: Path = OUT_DIR, report: Path | None = REPORT,
           commit: str = "<commit>") -> tuple[bool, list[Check]]:
    tables, prov = build_tables(reports)
    checks = build_checks(reports)
    tables["pbi_checks"] = checks
    schema = schema_of(tables)
    generated = {"power_query.m": power_query(schema, commit), "measures.dax": measures_dax()}
    results = validate(tables, prov, reports, schema, checks, generated)
    ok = all(c.ok for c in results)
    vtab = pd.DataFrame([{"validation": c.name, "expected": str(c.expected), "actual": str(c.actual),
                          "result": "PASS" if c.ok else "FAIL"} for c in results])
    if report is not None:
        write_report(report, tables, results, ok)
    if not ok:
        return False, results
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "data").mkdir()
        (tmp / "model").mkdir()
        for name, df in tables.items():
            df.to_csv(tmp / "data" / f"{name}.csv", index=False, lineterminator="\n")
        schema.to_csv(tmp / "data" / "_schema.csv", index=False, lineterminator="\n")
        vtab.to_csv(tmp / "data" / "00_validations.csv", index=False, lineterminator="\n")
        for k, v in generated.items():
            (tmp / "model" / k).write_text(v, encoding="utf-8", newline="\n")
        measures_table().to_csv(tmp / "model" / "measures.csv", index=False, lineterminator="\n")
        out_dir.mkdir(parents=True, exist_ok=True)
        for sub in ["data", "model"]:          # replace whole folders: no stale files from earlier runs
            if (out_dir / sub).exists():
                shutil.rmtree(out_dir / sub)
            shutil.copytree(tmp / sub, out_dir / sub)
    return True, results


def write_report(path: Path, tables: dict, results: list[Check], ok: bool) -> None:
    n_ok = sum(c.ok for c in results)
    lines = ["# Day 10: Power BI export", "",
             f"**Validation: {'PASS' if ok else 'FAILED'} ({n_ok}/{len(results)} checks).** "
             + ("Tables published to `powerbi/data/`, model files to `powerbi/model/`." if ok else "Nothing was published."), "",
             "Inputs: the published CSVs in `reports/day04_kpis` … `reports/day09_recovery` only (no raw data, no Parquet). "
             "No metric is recalculated: values are copied as text; percentages become fractions by an exact decimal shift.", "",
             "## Validations", "", "| # | Validation | Result |", "|---|---|---|"]
    for i, c in enumerate(results, 1):
        detail = "" if c.ok else f" (expected {c.expected}, got {c.actual})"
        lines.append(f"| {i} | {c.name}{detail} | {'PASS' if c.ok else 'FAIL'} |")
    lines += ["", "## Tables", "", "| Table | Rows | Columns |", "|---|---|---|"]
    for n, df in tables.items():
        lines.append(f"| `{n}` | {len(df)} | {len(df.columns)} |")
    lines += ["", f"DAX measures: {len(all_measures())}. Reconciliation checks: {len(CHECKS)}.", ""]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    p.add_argument("--reports", default=str(config.REPORTS_DIR))
    p.add_argument("--out", default=str(OUT_DIR))
    p.add_argument("--commit", default="<commit>", help="commit that holds powerbi/data (written into power_query.m)")
    a = p.parse_args(argv)
    ok, results = export(Path(a.reports), Path(a.out), REPORT, a.commit)
    n_ok = sum(c.ok for c in results)
    for c in results:
        if not c.ok:
            print(f"FAIL: {c.name}\n  expected {c.expected}\n  actual   {c.actual}")
    print(f"Power BI export validation {'PASS' if ok else 'FAILED'}: {n_ok}/{len(results)} checks.")
    if not ok:
        sys.exit("Power BI export validation FAILED - nothing published.")


if __name__ == "__main__":
    main()
