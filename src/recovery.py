"""
recovery.py - Day 9: cart-recovery scenarios (what-if) on the Day 6 abandoned-cart population (SQL 19).

Approved decisions (2026-12-08; docs/metric_definitions.md §3f):
  D9-1 reminder due at cart + 1 hour, for Day 6 eligible first carts still unbought then
  D9-2 carts removed by the due time are excluded
  D9-3 recovery = INCREMENTAL purchases among otherwise-abandoned contacted carts; carts bought later
       anyway are never counted as recovered; one rate for every band; recovered carts valued at cart price
  D9-4 hypothetical recovery rates 1% / 3% / 5%; sensitivity grid 0.5%-10%
  D9-5 recovered CARTS are the primary unit; purchasing-session equivalents are a rough proxy only
       (products per purchasing session, Day 4), never orders
  D9-6 message unit: daily bundle (primary) or per cart (switch); rules in sql/19
  D9-7 cost per message 0.01, discount 0%, gross margin 30%: ILLUSTRATIVE assumptions, editable in Excel
  D9-8 observed window only (no annualising)      D9-9 Day 8 deciles: test-period illustration only
  D9-10 Power BI exports on Day 10                 D9-11 the workbook (aggregates only) is committed

Three kinds of figures are kept apart everywhere:
  OBSERVED      counts and values from the data (SQL 19), with whole-user bootstrap CIs (sampling only)
  ASSUMPTION    recovery rate, message cost, discount, margin: hypothetical, chosen by the user
  DERIVED       arithmetic combining the two (recovered carts, hypothetical recovered revenue, costs, net)
Nothing here is actual revenue, and no propensity score is used to claim a reminder effect.

Outputs (only if every validation passes): reports/day09_recovery/*.csv, reports/day09_recovery_report.md
and excel/recovery_what_if.xlsx (built and checked by src/recovery_workbook.py).

Usage:   python -m src.recovery          (or: python -m src.pipeline --steps recovery)
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from src import config, stats
from src.audit_raw import _display_path, df_to_markdown
from src.clean import OUTPUT_NAME, Check, _tidy
from src.day06_measure import connect
from src.kpis import SQL_DIR, run_sql_files

SQL_FILES = ["09_cart_abandonment.sql", "10_revenue_leakage.sql", "19_recovery_base.sql"]
PUBLIC_SQL = ["rc_population", "rc_totals", "rc_base", "rc_bundle_profile", "rc_reference"]
POLICIES = ["daily_bundle", "per_cart"]
POLICY_LABEL = {"daily_bundle": "Daily bundle", "per_cart": "Per cart"}
PRIMARY = "daily_bundle"
METRICS = ["contacted_carts", "organic_later", "abandoned", "value_abandoned", "value_organic_later", "messages"]
BAND_ORDERS = [1, 2, 3, 4, 5, 6]
VALUE_METRICS = ["value_abandoned", "value_organic_later"]     # money (2 decimals): bootstrapped to the cent

# --- ASSUMPTIONS (hypothetical; approved 2026-12-08 as illustrative, editable in Excel) -------------------
SCENARIOS = {"conservative": 0.01, "moderate": 0.03, "optimistic": 0.05}          # D9-4
ASSUMPTIONS = {"cost_per_message": 0.01, "discount_rate": 0.0, "gross_margin": 0.30}  # D9-7
GRID_RATES = (0.005, 0.01, 0.02, 0.03, 0.04, 0.05, 0.075, 0.10)
GRID_COSTS = (0.0, 0.001, 0.005, 0.01, 0.02, 0.05)
GRID_DISCOUNTS = (0.0, 0.05, 0.10)
GRID_MARGINS = (0.20, 0.30, 0.40, 0.50, 0.60)
OUTPUTS = ["recovered_carts", "purchasing_session_equivalent", "recovered_revenue", "implied_relative_uplift",
           "share_of_total_revenue", "message_cost", "discount_cost", "total_cost", "gross_margin_on_recovered",
           "net_contribution", "return_on_cost", "cost_per_recovered_cart", "break_even_rate"]


def _one(con, sql):
    return con.execute(sql).fetchone()[0]


# =========================================================================== scenario arithmetic

def scenario(b: dict, r: float, c: float, d: float, m: float, pps: float, revenue: float) -> dict:
    """The what-if formulas (identical to the workbook). b = OBSERVED bases of one policy (or band):
    abandoned A, organic_later O, value_abandoned V, value_organic_later VO, messages M.
    r = recovery rate, c = cost per message, d = discount rate, m = gross margin (ASSUMPTIONS)."""
    A, O, V, VO, M = (float(b[k]) for k in ["abandoned", "organic_later", "value_abandoned", "value_organic_later", "messages"])
    rec, rv = r * A, r * V
    msg, disc = c * M, d * (VO + rv)
    cost = msg + disc
    gm = m * rv
    net = gm - cost
    nan = float("nan")
    return {"recovery_rate": r, "recovered_carts": rec, "purchasing_session_equivalent": rec / pps,
            "recovered_revenue": rv, "implied_relative_uplift": rec / O if O > 0 else nan,
            "share_of_total_revenue": rv / revenue, "message_cost": msg, "discount_cost": disc, "total_cost": cost,
            "gross_margin_on_recovered": gm, "net_contribution": net,
            "return_on_cost": net / cost if cost > 0 else nan,
            "cost_per_recovered_cart": cost / rec if rec > 0 else nan,
            "break_even_rate": (msg + d * VO) / ((m - d) * V) if (m > d and V > 0) else nan}


def scenario_tables(totals: pd.DataFrame, by_band: pd.DataFrame, pps: float, revenue: float) -> dict[str, pd.DataFrame]:
    """All DERIVED tables at the default ASSUMPTIONS (scenarios, by band, three sensitivity grids)."""
    c, d, m = (ASSUMPTIONS[k] for k in ["cost_per_message", "discount_rate", "gross_margin"])
    tot = totals.set_index("policy")
    rows = [{"policy": p, "scenario": s, **scenario(tot.loc[p], r, c, d, m, pps, revenue)}
            for p in POLICIES for s, r in SCENARIOS.items()]
    band_rows = [{"policy": p, "price_band_order": int(row["price_band_order"]), "price_band": row["price_band"], "scenario": s,
                  **scenario(row, r, c, d, m, pps, revenue)}
                 for p in POLICIES for row in by_band[by_band.policy == p].to_dict("records") for s, r in SCENARIOS.items()]
    grids = {}
    for name, axis, key in [("sens_rate_x_cost", GRID_COSTS, "c"), ("sens_rate_x_discount", GRID_DISCOUNTS, "d"),
                            ("sens_rate_x_margin", GRID_MARGINS, "m")]:
        g = []
        for p in POLICIES:
            for r in GRID_RATES:
                for v in axis:
                    kw = {"c": c, "d": d, "m": m, key: v}
                    out = scenario(tot.loc[p], r, kw["c"], kw["d"], kw["m"], pps, revenue)
                    g.append({"policy": p, "recovery_rate": r, {"c": "cost_per_message", "d": "discount_rate",
                              "m": "gross_margin"}[key]: v, "net_contribution": out["net_contribution"],
                              "break_even_rate": out["break_even_rate"]})
        grids[name] = pd.DataFrame(g)
    return {"scenarios": pd.DataFrame(rows), "scenarios_by_band": pd.DataFrame(band_rows), **grids}


def assumptions_table() -> pd.DataFrame:
    rows = [{"assumption": f"recovery_rate_{s}", "value": r, "kind": "hypothetical",
             "meaning": "incremental share of otherwise-abandoned contacted carts bought because of the reminder"}
            for s, r in SCENARIOS.items()]
    rows += [{"assumption": "cost_per_message", "value": ASSUMPTIONS["cost_per_message"], "kind": "hypothetical",
              "meaning": "cost of sending one reminder (dataset currency); no cost data in the dataset"},
             {"assumption": "discount_rate", "value": ASSUMPTIONS["discount_rate"], "kind": "hypothetical",
              "meaning": "discount on every purchase after a reminder, incl. carts bought anyway"},
             {"assumption": "gross_margin", "value": ASSUMPTIONS["gross_margin"], "kind": "hypothetical",
              "meaning": "gross margin on recovered revenue; no margin data in the dataset"},
             {"assumption": "primary_message_policy", "value": PRIMARY, "kind": "decision (D9-6)",
              "meaning": "daily bundle: one message per user per UTC due day, sent at that day's last due time"}]
    for name, axis in [("grid_recovery_rate", GRID_RATES), ("grid_cost_per_message", GRID_COSTS),
                       ("grid_discount_rate", GRID_DISCOUNTS), ("grid_gross_margin", GRID_MARGINS)]:
        rows.append({"assumption": name, "value": " | ".join(f"{v:g}" for v in axis), "kind": "sensitivity grid",
                     "meaning": "values shown in the sensitivity tables"})
    return pd.DataFrame(rows)


# =========================================================================== validations (SQL)

def validate_sql(con, dirs: dict[str, Path | None]) -> list[Check]:
    checks: list[Check] = []
    add = lambda n, e, a: checks.append(Check(n, e, a))  # noqa: E731
    pop = con.execute("SELECT * FROM q_rc_population").df().iloc[0]
    tot = con.execute("SELECT * FROM q_rc_totals").df().set_index("policy")
    add("parameters: reminder due 1 hour after the cart; 14-day window = Day 6 window", "3600/14",
        f"{_one(con, 'SELECT send_delay_s FROM q__rc_params')}/{_one(con, 'SELECT window_s FROM q__rc_params') // 86400}")

    # partition and policies
    add("partition: eligible = bought within the first hour + removed within it + reminder candidates",
        int(pop.eligible_first_carts), int(pop.bought_within_first_hour + pop.removed_within_first_hour + pop.reminder_candidates))
    add("per-cart policy: contacted carts = reminder candidates; messages = contacted carts",
        f"{int(pop.reminder_candidates)}/{float(pop.reminder_candidates):.6f}",
        f"{int(tot.loc['per_cart', 'contacted_carts'])}/{float(tot.loc['per_cart', 'messages']):.6f}")
    add("daily bundle: listed carts = candidates - bought before send - removed before send",
        int(pop.reminder_candidates - pop.bundle_dropped_bought_before_send - pop.bundle_dropped_removed_before_send),
        int(pop.bundle_listed_carts))
    add("daily bundle: contacted carts = listed carts", int(pop.bundle_listed_carts), int(tot.loc["daily_bundle", "contacted_carts"]))
    add("daily bundle: message shares add up to whole messages (one per user x UTC due day)",
        f"{float(pop.bundle_messages):.6f}", f"{float(tot.loc['daily_bundle', 'messages']):.6f}")
    sc = con.execute("SELECT * FROM q__rc_share_check").df().iloc[0]
    add("message allocation (exact decimals): every bundle message sums to exactly 1; segment sums = policy totals exactly",
        "0/0/DECIMAL(38,18)", f"{int(sc.messages_not_summing_to_1)}/{int(sc.policies_segment_sum_differs)}/{sc.share_sum_type}")
    add("daily bundle: every message lists >= 1 cart", 0,
        _one(con, "SELECT COUNT(*) FROM (SELECT user_id, due_day FROM q__rc_bundle GROUP BY 1, 2 HAVING COUNT(*) FILTER (WHERE listed) = 0)"))
    add("daily bundle: send time = the last due time of the user's UTC day; every cart waits [0, 24 h) and is >= 1 hour old", 0,
        _one(con, """SELECT COUNT(*) FROM q__rc_bundle WHERE send_utc < due_utc OR wait_s >= 86400
                     OR CAST(send_utc AS DATE) <> due_day OR send_utc < cart_utc + INTERVAL 1 HOUR"""))
    add("daily bundle: no listed cart was bought or removed by its send time", 0,
        _one(con, """SELECT COUNT(*) FROM q__rc_bundle WHERE listed AND (COALESCE(next_purchase_utc <= send_utc, FALSE)
                     OR COALESCE(first_removal_utc <= send_utc, FALSE))"""))
    add("daily bundle: send times and listed flags = independent group-then-join computation (method B)", 0,
        _one(con, """SELECT COUNT(*) FROM q__rc_bundle a FULL JOIN q__rc_bundle_check b USING (user_id, product_id)
                     WHERE a.send_utc IS DISTINCT FROM b.send_utc OR a.listed IS DISTINCT FROM b.listed"""))
    for p in POLICIES:
        add(f"{p}: contacted carts = bought later anyway + abandoned", int(tot.loc[p, "contacted_carts"]),
            int(tot.loc[p, "organic_later"] + tot.loc[p, "abandoned"]))
        base = con.execute(f"SELECT * FROM q_rc_base WHERE policy = '{p}'").df()
        add(f"{p}: the base table (month x band) sums to the policy totals",
            "/".join(f"{tot.loc[p, k]:.6f}" for k in METRICS), "/".join(f"{base[k].sum():.6f}" for k in METRICS))
        add(f"{p}: valued abandoned carts <= abandoned carts; all counts and values >= 0", 0,
            int((base.abandoned_valued > base.abandoned).sum() + (base[METRICS] < 0).to_numpy().sum()))
    add("daily bundle: contacted carts <= per-cart contacted carts (bundling only drops carts)", True,
        bool((tot.loc["daily_bundle", ["contacted_carts", "organic_later", "abandoned"]]
              <= tot.loc["per_cart", ["contacted_carts", "organic_later", "abandoned"]]).all()))

    # independent recomputation of the 1-hour partition (method B, from the events)
    b = con.execute("SELECT * FROM q__rc_status_check").df().iloc[0]
    add("method B (independent of sql/09): eligible / bought in the first hour / removed in it / bought later / abandoned",
        "/".join(str(int(v)) for v in [pop.eligible_first_carts, pop.bought_within_first_hour, pop.removed_within_first_hour,
                                         tot.loc["per_cart", "organic_later"], tot.loc["per_cart", "abandoned"]]),
        "/".join(str(int(b[k])) for k in ["eligible", "bought_by_due", "removed_by_due", "organic_later", "abandoned"]))

    # reconciliation with this run's Day 6 tables (sql/09, sql/10)
    ab = con.execute("SELECT * FROM q_ab_summary").df().iloc[0]
    tim = con.execute("SELECT * FROM q_ab_conversion_timing").df().iloc[0]
    lk = con.execute("SELECT * FROM q_lk_summary").df().iloc[0]
    pc = tot.loc["per_cart"]
    add("Day 6 (this run): eligible first carts", int(ab.eligible), int(pop.eligible_first_carts))
    add("Day 6 (this run): bought within the first hour = conversions within 1 hour", int(tim.within_1_hour),
        int(pop.bought_within_first_hour))
    add("Day 6 (this run): abandoned = per-cart abandoned + removed-within-the-hour abandoned", int(ab.abandoned),
        int(pc.abandoned + pop.removed_abandoned))
    add("Day 6 (this run): converted - within 1 hour = per-cart bought later + removed-then-bought-later",
        int(ab.converted_within_window - tim.within_1_hour), int(pc.organic_later + pop.removed_then_bought_later))
    add("Day 6 (this run): value at risk = per-cart abandoned value + removed abandoned value (cents)",
        int(round(float(lk.leakage_at_cart_price) * 100)), int(round((float(pc.value_abandoned) + float(pop.removed_abandoned_value)) * 100)))
    band_sql = """SELECT price_band_order, SUM(value) AS v FROM q__rc_carts WHERE status = 'abandoned' GROUP BY 1"""
    month_sql = """SELECT cart_month_utc, SUM(value) AS v FROM q__rc_carts WHERE status = 'abandoned' GROUP BY 1"""
    lkb = con.execute("SELECT price_band_order, leakage_at_cart_price FROM q_lk_by_price_band").df()
    lkm = con.execute("SELECT cart_month_utc, leakage_at_cart_price FROM q_lk_by_month").df()
    vb = con.execute(band_sql).df().merge(lkb, on="price_band_order", how="outer").fillna(0)
    vm = con.execute(month_sql).df().merge(lkm, on="cart_month_utc", how="outer").fillna(0)
    add("Day 6 (this run): abandoned value by price band and by month = Day 6 leakage tables (cents)", 0,
        int((np.rint(vb.v.astype(float) * 100) != np.rint(vb.leakage_at_cart_price.astype(float) * 100)).sum()
            + (np.rint(vm.v.astype(float) * 100) != np.rint(vm.leakage_at_cart_price.astype(float) * 100)).sum()))

    # reconciliation with published outputs of earlier days (when given)
    d6 = dirs.get("day6")
    if d6 is not None and (d6 / "ab_summary.csv").exists():
        s6 = pd.read_csv(d6 / "ab_summary.csv").iloc[0]
        t6 = pd.read_csv(d6 / "ab_conversion_timing.csv").iloc[0]
        l6 = pd.read_csv(d6 / "lk_summary.csv").iloc[0]
        add("Day 6 published: eligible / within 1 hour / abandoned / value at risk",
            f"{int(s6.eligible)}/{int(t6.within_1_hour)}/{int(s6.abandoned)}/{float(l6.leakage_at_cart_price):.2f}",
            f"{int(pop.eligible_first_carts)}/{int(pop.bought_within_first_hour)}/{int(pc.abandoned + pop.removed_abandoned)}/"
            f"{float(pc.value_abandoned) + float(pop.removed_abandoned_value):.2f}")
    d8 = dirs.get("day8")
    if d8 is not None and (d8 / "pm_population.csv").exists():
        p8 = pd.read_csv(d8 / "pm_population.csv").iloc[0]
        add("Day 8 published: scored carts = candidates + removed within the hour; bought later = per-cart + removed-then-bought",
            f"{int(p8.scored_carts)}/{int(p8.bought_later_within_window)}",
            f"{int(pop.reminder_candidates + pop.removed_within_first_hour)}/{int(pc.organic_later + pop.removed_then_bought_later)}")
    d4 = dirs.get("day4")
    ref = con.execute("SELECT * FROM q_rc_reference").df().iloc[0]
    if d4 is not None and (d4 / "kpi_overview.csv").exists():
        k4 = pd.read_csv(d4 / "kpi_overview.csv").iloc[0]
        add("Day 4 published: valid purchase events / purchasing sessions / estimated revenue",
            f"{int(k4.valid_purchase_events)}/{int(k4.purchasing_sessions)}/{float(k4.est_revenue):.2f}",
            f"{int(ref.valid_purchase_events)}/{int(ref.purchasing_sessions)}/{float(ref.est_revenue_all_months):.2f}")
    return checks


# =========================================================================== bootstrap (sampling uncertainty of OBSERVED bases)

def build_bases(user: pd.DataFrame) -> tuple[list[stats.Base], int]:
    """One sparse per-user base per policy x group (all, band 1..6) x metric."""
    users = np.sort(user.user_id.unique())
    pos = pd.Series(np.arange(len(users)), index=users)
    bases = []
    for p in POLICIES:
        u = user[user.policy == p]
        groups = [("all", u.groupby("user_id")[METRICS].sum())]
        groups += [(f"band{o}", u[u.price_band_order == o].groupby("user_id")[METRICS].sum()) for o in BAND_ORDERS]
        for g, t in groups:
            for k in METRICS:
                bases.append(stats.Base(f"{p}|{g}|{k}", pos[t.index].to_numpy(), t[k].to_numpy(np.float64)))
    return bases, len(users)


def build_matrix64(bases: list[stats.Base], n_users: int) -> tuple:
    """As stats.build_matrix, but FLOAT64. Day 9 bases include money totals of ~10^7 with cents, which
    float32 (24-bit mantissa, used by Days 5-8 for integer counts only) cannot hold to the cent."""
    from scipy import sparse
    rows = np.concatenate([np.full(len(b.idx), i, dtype=np.int32) for i, b in enumerate(bases)])
    cols = np.concatenate([b.idx for b in bases]).astype(np.int32)
    vals = np.concatenate([b.val for b in bases]).astype(np.float64)
    m = sparse.csr_matrix((vals, (rows, cols)), shape=(len(bases), n_users))
    m.sum_duplicates()
    m.sort_indices()
    totals = np.array([b.val.sum() for b in bases], dtype=np.float64)
    return m, {b.name: i for i, b in enumerate(bases)}, totals


def bootstrap_sums64(matrix, B: int, seed: int = stats.DEFAULT_SEED, batch: int = stats.DEFAULT_BATCH,
                     weights_one: bool = False) -> np.ndarray:
    """(B x n_bases) whole-user Poisson-bootstrap sums in FLOAT64. Same random stream as
    stats.bootstrap_base_sums (same seed -> same weights); the weights are integers, cast exactly."""
    n_users = matrix.shape[1]
    rng = np.random.default_rng(seed)
    out = np.empty((B, matrix.shape[0]))
    done = 0
    while done < B:
        b = min(batch, B - done)
        w = np.ones((n_users, b)) if weights_one else stats.poisson_weights(rng, n_users, b).astype(np.float64)
        out[done:done + b] = (matrix @ w).T
        done += b
    return out


def exact_cents_check(bases: list[stats.Base], index: dict, n_users: int, sums: np.ndarray, seed: int, batch: int) -> float:
    """Recompute the first bootstrap batch in EXACT integer arithmetic (money in integer cents, counts as
    integers, integer Poisson weights from the same stream) and return the largest absolute difference, in
    currency units, between the float64 replicate sums and the exact ones (messages are fractional: excluded)."""
    from scipy import sparse
    keep = [b for b in bases if not b.name.endswith("|messages")]
    rows = np.concatenate([np.full(len(b.idx), i, dtype=np.int64) for i, b in enumerate(keep)])
    cols = np.concatenate([b.idx for b in keep]).astype(np.int64)
    scale = np.concatenate([np.full(len(b.idx), 100 if b.name.split("|")[2] in VALUE_METRICS else 1) for b in keep])
    ints = np.rint(np.concatenate([b.val for b in keep]) * scale).astype(np.int64)
    m = sparse.csr_matrix((ints, (rows, cols)), shape=(len(keep), n_users), dtype=np.int64)
    w = stats.poisson_weights(np.random.default_rng(seed), n_users, batch).astype(np.int64)
    exact = (m @ w).T                                                        # int64, exact
    div = np.array([100.0 if b.name.split("|")[2] in VALUE_METRICS else 1.0 for b in keep])
    cols_f = [index[b.name] for b in keep]
    return float(np.max(np.abs(sums[:batch, cols_f] - exact / div))) if len(keep) else 0.0


def base_cis(index: dict, totals: np.ndarray, sums: np.ndarray) -> pd.DataFrame:
    lo, hi = np.percentile(sums, [100 * stats.ALPHA / 2, 100 * (1 - stats.ALPHA / 2)], axis=0)
    rows = []
    for name, i in index.items():
        p, g, k = name.split("|")
        rows.append({"policy": p, "group": "all" if g == "all" else int(g[4:]), "metric": k, "estimate": totals[i],
                     "ci_low": lo[i], "ci_high": hi[i]})
    out = pd.DataFrame(rows)
    out["group"] = out.group.astype(str)
    return out


def scenario_cis(index: dict, sums: np.ndarray, pps: float, revenue: float) -> pd.DataFrame:
    """Percentile CIs of the derived outputs at the default ASSUMPTIONS, from the bootstrap replicates
    (the outputs are linear in the observed bases). They reflect SAMPLING only, never the assumptions."""
    c, d, m = (ASSUMPTIONS[k] for k in ["cost_per_message", "discount_rate", "gross_margin"])
    rows = []
    for p in POLICIES:
        col = {k: sums[:, index[f"{p}|all|{k}"]] for k in METRICS}
        for s, r in SCENARIOS.items():
            out = {"recovered_carts": r * col["abandoned"], "recovered_revenue": r * col["value_abandoned"],
                   "total_cost": c * col["messages"] + d * (col["value_organic_later"] + r * col["value_abandoned"])}
            out["net_contribution"] = m * r * col["value_abandoned"] - out["total_cost"]
            for k, v in out.items():
                lo, hi = np.percentile(v, [100 * stats.ALPHA / 2, 100 * (1 - stats.ALPHA / 2)])
                rows.append({"policy": p, "scenario": s, "output": k, "ci_low": lo, "ci_high": hi})
    return pd.DataFrame(rows)


# =========================================================================== validations (derived)

def validate_derived(t: dict, totals: pd.DataFrame, by_band: pd.DataFrame, cis: pd.DataFrame, scis: pd.DataFrame,
                     ones_ok: bool, repro_ok: bool, pps: float, revenue: float) -> list[Check]:
    checks: list[Check] = []
    add = lambda n, e, a: checks.append(Check(n, e, a))  # noqa: E731
    sc, sb = t["scenarios"], t["scenarios_by_band"]
    c, d, m = (ASSUMPTIONS[k] for k in ["cost_per_message", "discount_rate", "gross_margin"])
    tot = totals.set_index("policy")
    # independent aggregation path: totals from rc_totals vs the sum of the band rows
    keys = ["recovered_carts", "recovered_revenue", "message_cost", "discount_cost", "total_cost", "net_contribution"]
    worst = 0.0
    for p in POLICIES:
        for s in SCENARIOS:
            a = sc[(sc.policy == p) & (sc.scenario == s)].iloc[0]
            bsum = sb[(sb.policy == p) & (sb.scenario == s)][keys].sum()
            worst = max(worst, max(abs(a[k] - bsum[k]) / max(1.0, abs(a[k])) for k in keys))
    add("scenarios: totals = sum over price bands (independent aggregation path; relative difference < 1e-9)", True, bool(worst < 1e-9))
    # closed-form checks
    ok_be, ok_cap, ok_mono, ok_org = True, True, True, True
    for p in POLICIES:
        b = tot.loc[p]
        be = scenario(b, 0.0, c, d, m, pps, revenue)["break_even_rate"]
        if np.isfinite(be):
            ok_be &= abs(scenario(b, be, c, d, m, pps, revenue)["net_contribution"]) <= 1e-6 * max(1.0, float(b.value_abandoned))
        rows = sc[sc.policy == p].set_index("scenario")
        ok_cap &= bool((rows.recovered_revenue <= float(b.value_abandoned) + 1e-9).all() and (rows.recovered_carts <= float(b.abandoned)).all())
        ok_mono &= bool(rows.loc["conservative", "recovered_revenue"] <= rows.loc["moderate", "recovered_revenue"]
                        <= rows.loc["optimistic", "recovered_revenue"])
        g = t["sens_rate_x_cost"]
        g = g[g.policy == p]
        for r in GRID_RATES:
            ok_mono &= bool(np.all(np.diff(g[g.recovery_rate == r].sort_values("cost_per_message").net_contribution) <= 1e-9))
        ok_org &= bool(np.isclose(rows.recovered_carts, [r * float(b.abandoned) for r in rows.recovery_rate]).all())
    add("break-even: net contribution at the break-even rate = 0", True, bool(ok_be))
    add("caps: recovered carts <= abandoned contacted carts; recovered revenue <= their value", True, bool(ok_cap))
    add("monotonic: revenue rises with the recovery rate; net falls as the message cost rises", True, bool(ok_mono))
    add("recovery applies to abandoned carts only (carts bought anyway are never counted as recovered)", True, bool(ok_org))
    # bootstrap
    add("bootstrap: all weights = 1 reproduces the observed totals (float64; relative 1e-12)", True, bool(ones_ok))
    add("bootstrap: replicates reproducible with the fixed seed", True, bool(repro_ok))
    add("bootstrap: base CIs finite and low <= high", 0, int((~np.isfinite(cis.ci_low) | ~np.isfinite(cis.ci_high) | (cis.ci_low > cis.ci_high)).sum()))
    add("bootstrap: scenario CIs finite and low <= high", 0, int((~np.isfinite(scis.ci_low) | ~np.isfinite(scis.ci_high) | (scis.ci_low > scis.ci_high)).sum()))
    est = cis[cis.group == "all"].set_index(["policy", "metric"]).estimate
    add("bootstrap: point estimates = SQL totals", True,
        bool(all(abs(est[(p, k)] - float(tot.loc[p, k])) <= 1e-6 * max(1.0, abs(float(tot.loc[p, k]))) for p in POLICIES for k in METRICS)))
    bb = by_band.set_index(["policy", "price_band_order"])
    bcis = cis[cis.group != "all"].assign(o=lambda x: x.group.astype(int)).set_index(["policy", "o", "metric"]).estimate
    add("bootstrap: band point estimates = band totals", True,
        bool(all(abs(bcis.get((p, o, k), 0.0) - float(bb.loc[(p, o), k] if (p, o) in bb.index else 0.0)) <= 1e-6 * max(1.0, abs(bcis.get((p, o, k), 0.0)))
                 for p in POLICIES for o in BAND_ORDERS for k in METRICS)))
    return checks


# =========================================================================== report

READING = """
## How to read this report
- **OBSERVED**: counts and values measured in the data (SQL 19). Intervals are whole-user bootstrap 95% CIs and
  describe **sampling variation only**.
- **ASSUMPTION**: the recovery rate, message cost, discount and gross margin are **hypothetical** (approved 2026-12-08 as
  illustrative). The dataset contains no reminder, cost or margin data.
- **DERIVED**: arithmetic combining the two. **Recovered revenue is hypothetical, not actual revenue.** It assumes a
  reminder would cause the stated share of otherwise-abandoned carts to be bought, which no data here shows.
- Recovered **carts** are the primary unit. Purchasing-session equivalents divide them by products per purchasing
  session (Day 4 A2 proxy): a rough proxy, **not orders**.
- Purchase propensity (Day 8) is not used here: it ranks who buys without a reminder, not who a reminder persuades.
- The real effect of a reminder can only be measured by the randomised test in the Day 11 A/B plan.
"""


def write_report(path: Path, ok: bool, checks, tables: dict, secs: float, B: int, seed: int, batch: int,
                 wb_note: str = "") -> None:
    L = ["# Day 9 Cart-Recovery Scenarios (what-if)", "",
         "Generated by `python -m src.recovery` from `sql/09`, `sql/10` and `sql/19`. Approved decisions: "
         "`docs/metric_definitions.md` §3f.", "",
         f"**Validation: {'PASSED' if ok else 'FAILED'}** ({sum(c.passed for c in checks)}/{len(checks)} checks).", "",
         f"- runtime {secs:,.1f}s · bootstrap B = {B}, seed {seed}, batch {batch} · CSVs: `reports/day09_recovery/` · "
         f"workbook: `excel/recovery_what_if.xlsx`", ""]
    if wb_note:
        L += [f"- Workbook: {wb_note}", ""]
    L += ["> **HYPOTHETICAL SCENARIOS.** Recovered carts and revenue below are what-if arithmetic on assumed recovery rates. "
          "They are not actual or forecast revenue.", "", READING]
    if ok:
        sec = [("1. OBSERVED: from eligible carts to contacted carts", "rc_population"),
               ("2. OBSERVED: bases per message policy", "rc_totals"),
               ("3. OBSERVED: how the daily bundle behaves", "rc_bundle_profile"),
               ("4. OBSERVED: reference figures (Day 4 definitions)", "rc_reference"),
               ("5. OBSERVED: bootstrap 95% CIs of the bases (all bands)", "base_ci_all"),
               ("6. ASSUMPTIONS (hypothetical)", "assumptions"),
               ("7. DERIVED: scenarios at the default assumptions", "scenarios_view"),
               ("8. DERIVED: bootstrap 95% CIs of scenario outputs (sampling only)", "scenario_ci"),
               ("9. DERIVED: moderate scenario by price band (primary policy)", "band_view")]
        for title, key in sec:
            L += [f"## {title}", "", df_to_markdown(tables[key]), ""]
        L += ["Sensitivity grids: `sens_rate_x_cost.csv`, `sens_rate_x_discount.csv`, `sens_rate_x_margin.csv` and the "
              "**Sensitivity** sheet of the workbook (live formulas).", ""]
    L += ["## Validations", "", "| Check | Expected | Actual | Result |", "|---|---|---|---|"]
    L += [f"| {c.name} | {c.expected} | {c.actual} | {'PASS' if c.passed else 'FAIL'} |" for c in checks]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


# =========================================================================== runner

def run_recovery(clean_dir: Path, out_md: Path, csv_dir: Path, dirs: dict[str, Path | None], workbook: Path | None = None,
                 B: int = stats.DEFAULT_B, seed: int = stats.DEFAULT_SEED, batch: int = stats.DEFAULT_BATCH,
                 tmp_dir: Path | None = None, sql_dir: Path = SQL_DIR, work_dir: Path | None = None) -> bool:
    from src import recovery_workbook as rw
    t0 = time.perf_counter()
    con = connect(clean_dir, tmp_dir or (config.INTERIM_DIR / "duckdb_tmp"))
    try:
        print("running SQL 09, 10, 19 ...", file=sys.stderr, flush=True)
        run_sql_files(con, sql_dir, SQL_FILES)
        print("validating ...", file=sys.stderr, flush=True)
        checks = validate_sql(con, dirs)
        tables = {n: _tidy(con.execute(f"SELECT * FROM q_{n}").df()) for n in PUBLIC_SQL}
        user = con.execute("SELECT * FROM q__rc_user").df()
    finally:
        con.close()
    for k in ["value_abandoned", "value_organic_later", "messages"]:
        user[k] = user[k].astype(np.float64)
    totals = tables["rc_totals"].copy()
    for k in METRICS:
        totals[k] = totals[k].astype(np.float64)
    base = tables["rc_base"]
    by_band = (base.assign(**{k: base[k].astype(np.float64) for k in METRICS})
               .groupby(["policy", "price_band_order", "price_band"], as_index=False)[METRICS].sum())
    ref = tables["rc_reference"].iloc[0]
    pps, revenue = float(ref.products_per_purchasing_session), float(ref.est_revenue_all_months)

    print("bootstrap ...", file=sys.stderr, flush=True)
    bases, n_users = build_bases(user)
    del user
    matrix, index, point = build_matrix64(bases, n_users)
    ones_ok = bool(np.allclose(bootstrap_sums64(matrix, B=1, weights_one=True)[0], point, rtol=1e-12, atol=1e-9))
    sums = bootstrap_sums64(matrix, B=B, seed=seed, batch=batch)
    repro_ok = bool(np.array_equal(bootstrap_sums64(matrix, B=min(batch, B), seed=seed, batch=batch), sums[:min(batch, B)]))
    cents_err = exact_cents_check(bases, index, n_users, sums, seed, min(batch, B))
    del bases
    cis = base_cis(index, point, sums)
    scis = scenario_cis(index, sums, pps, revenue)
    derived = scenario_tables(totals, by_band, pps, revenue)
    checks += validate_derived(derived, totals, by_band, cis, scis, ones_ok, repro_ok, pps, revenue)
    checks.append(Check("bootstrap precision: first batch of replicates = exact integer recomputation (money in cents) "
                        "to within half a cent", True, bool(cents_err < 0.005)))

    out = {**tables, **derived, "assumptions": assumptions_table(), "base_ci": cis, "scenario_ci": scis}
    # workbook: built from exactly these tables, then checked (lint always; formulas recalculated if LibreOffice exists)
    wb_note = ""
    work_dir = work_dir or (config.INTERIM_DIR / "recovery_build")
    work_dir.mkdir(parents=True, exist_ok=True)
    tmp_wb = work_dir / "recovery_what_if.xlsx"
    if all(c.passed for c in checks) and workbook is not None:
        print("building and checking the workbook ...", file=sys.stderr, flush=True)
        d8 = dirs.get("day8")
        deciles = pd.read_csv(d8 / "test_deciles.csv") if d8 is not None and (d8 / "test_deciles.csv").exists() else None
        rw.build_workbook(rw.tables_for_workbook(out), tmp_wb, deciles)
        wchecks, wb_note = rw.verify_workbook(tmp_wb, out, work_dir)
        checks += wchecks
    ok = all(c.passed for c in checks)

    csv_dir.mkdir(parents=True, exist_ok=True)
    if ok:
        for old in csv_dir.glob("*.csv"):
            old.unlink()
        for n in PUBLIC_SQL + ["assumptions", "scenarios", "scenarios_by_band", "sens_rate_x_cost", "sens_rate_x_discount",
                               "sens_rate_x_margin", "base_ci", "scenario_ci"]:
            out[n].to_csv(csv_dir / f"{n}.csv", index=False)
        if workbook is not None:
            workbook.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tmp_wb, workbook)
    tmp_wb.unlink(missing_ok=True)
    pd.DataFrame([{"validation": c.name, "expected": str(c.expected), "actual": str(c.actual),
                   "result": "PASS" if c.passed else "FAIL"} for c in checks]).to_csv(csv_dir / "00_validations.csv", index=False)
    view = {**out, "base_ci_all": cis[cis.group == "all"].drop(columns="group"),
            "scenarios_view": out["scenarios"][["policy", "scenario"] + ["recovery_rate"] + OUTPUTS],
            "band_view": out["scenarios_by_band"].query("policy == @PRIMARY and scenario == 'moderate'")[
                ["price_band", "recovered_carts", "recovered_revenue", "message_cost", "net_contribution", "break_even_rate"]]}
    write_report(out_md, ok, checks, view, time.perf_counter() - t0, B, seed, batch, wb_note)
    print(f"validation {'PASSED' if ok else 'FAILED'}: {sum(c.passed for c in checks)}/{len(checks)} checks. "
          f"Report: {_display_path(out_md)}", file=sys.stderr)
    return ok


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Day 9 cart-recovery scenarios and the Excel what-if workbook.")
    p.add_argument("--clean-dir", default=str(config.PROCESSED_DIR / OUTPUT_NAME))
    p.add_argument("--out", default=str(config.REPORTS_DIR / "day09_recovery_report.md"))
    p.add_argument("--csv-dir", default=str(config.REPORTS_DIR / "day09_recovery"))
    p.add_argument("--workbook", default=str(config.PROJECT_ROOT / "excel" / "recovery_what_if.xlsx"), help="'' to skip")
    p.add_argument("--day4-dir", default=str(config.REPORTS_DIR / "day04_kpis"), help="'' to skip")
    p.add_argument("--day6-dir", default=str(config.REPORTS_DIR / "day06_abandonment"), help="'' to skip")
    p.add_argument("--day8-dir", default=str(config.REPORTS_DIR / "day08_propensity"), help="'' to skip")
    p.add_argument("--B", type=int, default=stats.DEFAULT_B)
    p.add_argument("--seed", type=int, default=stats.DEFAULT_SEED)
    p.add_argument("--batch", type=int, default=stats.DEFAULT_BATCH)
    a = p.parse_args(argv)
    dirs = {k: (Path(v) if v else None) for k, v in [("day4", a.day4_dir), ("day6", a.day6_dir), ("day8", a.day8_dir)]}
    if not run_recovery(Path(a.clean_dir), Path(a.out), Path(a.csv_dir), dirs, Path(a.workbook) if a.workbook else None,
                        B=a.B, seed=a.seed, batch=a.batch):
        sys.exit("Recovery validation FAILED - results not published. See the report; do not proceed.")


if __name__ == "__main__":
    main()
