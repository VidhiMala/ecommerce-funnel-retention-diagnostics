"""
Tests for sql/19, src/recovery.py and src/recovery_workbook.py.  SYNTHETIC data only (never project results).

Part A - hand-worked fixture (SQL logic; every expected value derived by hand below).
Part B - scenario arithmetic checked by hand.
Part C - random fixture with same-day cart bursts, run through Day 4 KPIs and Day 6 abandonment first so the
         reconciliation checks run for real; then the full Day 9 step incl. the workbook (lint + LibreOffice
         recalculation when installed), reproducibility, stale outputs, failure path, report wording.

Part A fixture (UTC). Last event 2020-01-31 12:00:00, so a 14-day follow-up needs a cart at or before
2020-01-17 12:00:00. Prices: p1 10.00, p2 8.00, p3 5.00, p4 7.00, p5 0 (never positive), p6 6.00, p7 4.00,
p8 3.00, p9 2.00, p10 1.50. Due time = cart + 1 h.
  u1  cart p1 Oct 1 10:00, purchase 11:00:00 (exactly at due)          -> bought within the first hour
  u2  cart p2 Oct 1 10:00, removal 11:00:00 (exactly at due)           -> removed by due: EXCLUDED (abandoned, 8.00)
  u3  cart p3 Oct 2 10:00, removal 11:00:01 (due + 1 s)                -> candidate, abandoned (5.00)
  u4  cart p4 Oct 3 10:00, purchase 11:00:01 (due + 1 s)               -> candidate, bought later anyway (7.00)
  u5  cart p5 Oct 4 10:00 at price 0                                   -> candidate, abandoned, value 0 (band 6)
  u6  one UTC due day (Oct 5), send at the LAST due time 15:00:
        p6  cart 08:00 (due 09:00), purchase 12:00                     -> per cart: bought later; bundle: DROPPED (bought before send)
        p7  cart 09:00 (due 10:00), removal 11:00                      -> per cart: abandoned 4.00; bundle: DROPPED (removed before send)
        p8  cart 12:00 (due 13:00)                                     -> listed, abandoned 3.00, waits 2 h
        p10 cart 13:00 (due 14:00), removal 15:00:00 (= send)          -> per cart: abandoned 1.50; bundle: DROPPED (at send counts)
        p9  cart 14:00 (due 15:00), purchase Oct 6 10:00               -> listed, bought later anyway 2.00
  u7  cart p3 Oct 7 10:00 (due Oct 7 11:00)                            -> message 1 (alone), abandoned 5.00
      cart p1 Oct 7 23:30 (due Oct 8 00:30) and p2 Oct 8 09:00 (due 10:00)
                                                                       -> message 2 (due day Oct 8, not cart day), sent 10:00;
                                                                          p1 waits 9.5 h; both abandoned (10.00, 8.00)
  u8  cart p4 2020-01-17 12:00:01                                      -> censored, not eligible
  u9  view p1 2020-01-31 12:00:00                                      -> data end
Totals: 13 eligible; 1 bought in the first hour; 1 removed in it; 11 candidates.
Per cart:      11 contacted = 3 bought later (7+6+2 = 15.00) + 8 abandoned (5+0+4+3+1.5+5+10+8 = 36.50, 7 valued); 11 messages.
Daily bundle:  6 messages; dropped 1 bought + 2 removed; 8 listed = 2 bought later (9.00) + 6 abandoned (31.00, 5 valued).
Reference: 4 valid purchases in 4 sessions (1.0 per session); revenue 10 + 7 + 6 + 2 = 25.00.
"""
import hashlib
import shutil
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
import pytest

from src import abandonment, config, kpis, recovery, stats
from src import recovery_workbook as rw
from src.clean import Check
from src.kpis import SQL_DIR, run_sql_files
from tests.test_abandonment import _random_rows
from tests.test_funnel import _clean, sid

PRICE = {1: "10.00", 2: "8.00", 3: "5.00", 4: "7.00", 5: "0", 6: "6.00", 7: "4.00", 8: "3.00", 9: "2.00", 10: "1.50"}
HAS_SOFFICE = shutil.which("soffice") is not None or shutil.which("libreoffice") is not None


def E(t, ev, p, u, s):
    return f"{t} UTC,{ev},{p},{10 + p % 2},,b{p % 3},{PRICE[p]},{u},{sid(s)}"


ROWS = {
    "2019-Oct.csv": [
        E("2019-10-01 10:00:00", "cart", 1, 1, 101), E("2019-10-01 11:00:00", "purchase", 1, 1, 102),
        E("2019-10-01 10:00:00", "cart", 2, 2, 201), E("2019-10-01 11:00:00", "remove_from_cart", 2, 2, 201),
        E("2019-10-02 10:00:00", "cart", 3, 3, 301), E("2019-10-02 11:00:01", "remove_from_cart", 3, 3, 301),
        E("2019-10-03 10:00:00", "cart", 4, 4, 401), E("2019-10-03 11:00:01", "purchase", 4, 4, 402),
        E("2019-10-04 10:00:00", "cart", 5, 5, 501),
        E("2019-10-05 08:00:00", "cart", 6, 6, 601), E("2019-10-05 12:00:00", "purchase", 6, 6, 602),
        E("2019-10-05 09:00:00", "cart", 7, 6, 601), E("2019-10-05 11:00:00", "remove_from_cart", 7, 6, 601),
        E("2019-10-05 12:00:00", "cart", 8, 6, 603),
        E("2019-10-05 13:00:00", "cart", 10, 6, 603), E("2019-10-05 15:00:00", "remove_from_cart", 10, 6, 603),
        E("2019-10-05 14:00:00", "cart", 9, 6, 603), E("2019-10-06 10:00:00", "purchase", 9, 6, 604),
        E("2019-10-07 10:00:00", "cart", 3, 7, 701),
        E("2019-10-07 23:30:00", "cart", 1, 7, 702), E("2019-10-08 09:00:00", "cart", 2, 7, 703),
    ],
    "2019-Nov.csv": [E("2019-11-01 10:00:00", "view", 1, 9, 901)],
    "2019-Dec.csv": [E("2019-12-01 10:00:00", "view", 2, 9, 902)],
    "2020-Jan.csv": [E("2020-01-17 12:00:01", "cart", 4, 8, 801), E("2020-01-31 12:00:00", "view", 1, 9, 903)],
}


@pytest.fixture(scope="module")
def sqlres(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("rcA")
    mp = pytest.MonkeyPatch()
    clean_dir = _clean(tmp, ROWS, mp)
    mp.undo()
    con = recovery.connect(clean_dir, tmp / "t")
    run_sql_files(con, SQL_DIR, recovery.SQL_FILES)
    yield dict(con=con, tmp=tmp, clean_dir=clean_dir)
    con.close()


def one(con, name):
    return con.execute(f"SELECT * FROM q_{name}").df().iloc[0]


def df(con, name):
    return con.execute(f"SELECT * FROM q_{name}").df()


# ------------------------------------------------------------------ Part A: SQL logic

def test_all_sql_validations_pass(sqlres):
    checks = recovery.validate_sql(sqlres["con"], {})
    assert [c.name for c in checks if not c.passed] == []
    assert len(checks) >= 20


def test_population_partition(sqlres):
    p = one(sqlres["con"], "rc_population")
    assert (p.eligible_first_carts, p.bought_within_first_hour, p.removed_within_first_hour) == (13, 1, 1)
    assert (p.removed_then_bought_later, p.removed_abandoned, float(p.removed_abandoned_value)) == (0, 1, 8.0)
    assert (p.reminder_candidates, p.bundle_dropped_bought_before_send, p.bundle_dropped_removed_before_send) == (11, 1, 2)
    assert (p.bundle_listed_carts, p.bundle_messages, p.users_with_a_candidate) == (8, 6, 5)


def test_boundaries_at_due_time(sqlres):
    c = df(sqlres["con"], "_rc_carts").set_index(["user_id", "product_id"])
    assert c.loc[(1, 1), "bought_by_due"] and not c.loc[(1, 1), "removed_by_due"]       # purchase exactly at due
    assert c.loc[(2, 2), "removed_by_due"]                                               # removal exactly at due
    assert not c.loc[(3, 3), "removed_by_due"] and not c.loc[(4, 4), "bought_by_due"]    # due + 1 s
    assert (8, 4) not in c.index                                                         # censored
    assert not c.loc[(5, 5), "cart_price_valid"] and float(c.loc[(5, 5), "value"]) == 0.0
    assert c.loc[(5, 5), "price_band_order"] == 6


def test_totals_both_policies(sqlres):
    t = df(sqlres["con"], "rc_totals").set_index("policy")
    assert list(t.index) == ["daily_bundle", "per_cart"]
    pc, db = t.loc["per_cart"], t.loc["daily_bundle"]
    assert (pc.contacted_carts, pc.organic_later, pc.abandoned, pc.abandoned_valued) == (11, 3, 8, 7)
    assert (float(pc.value_abandoned), float(pc.value_organic_later), float(pc.messages)) == (36.5, 15.0, 11.0)
    assert (db.contacted_carts, db.organic_later, db.abandoned, db.abandoned_valued) == (8, 2, 6, 5)
    assert (float(db.value_abandoned), float(db.value_organic_later), float(db.messages)) == (31.0, 9.0, 6.0)
    assert (pc.users_contacted, db.users_contacted) == (5, 5)


def test_daily_bundle_send_times_and_drops(sqlres):
    b = df(sqlres["con"], "_rc_bundle").set_index(["user_id", "product_id"])
    send = {k: str(v) for k, v in b.send_utc.items()}
    assert {send[(6, p)] for p in (6, 7, 8, 9, 10)} == {"2019-10-05 15:00:00"}
    assert b.loc[(6, 6), "bought_before_send"] and not b.loc[(6, 6), "listed"]
    assert b.loc[(6, 7), "removed_before_send"] and b.loc[(6, 10), "removed_before_send"]  # removal AT send counts
    assert b.loc[(6, 8), "listed"] and b.loc[(6, 8), "wait_s"] == 7200
    assert b.loc[(6, 9), "listed"] and b.loc[(6, 9), "wait_s"] == 0                         # latest due: never dropped
    # u7: grouped by DUE day, not cart day
    assert str(b.loc[(7, 3), "send_utc"]) == "2019-10-07 11:00:00"
    assert str(b.loc[(7, 1), "send_utc"]) == str(b.loc[(7, 2), "send_utc"]) == "2019-10-08 10:00:00"
    assert b.loc[(7, 1), "wait_s"] == 9.5 * 3600


def test_message_shares(sqlres):
    c = df(sqlres["con"], "_rc_contacts")
    db = c[c.policy == "daily_bundle"].set_index(["user_id", "product_id"]).message_share
    assert db[(6, 8)] == db[(6, 9)] == db[(7, 1)] == db[(7, 2)] == 0.5
    assert db[(3, 3)] == db[(4, 4)] == db[(5, 5)] == db[(7, 3)] == 1.0
    assert (c[c.policy == "per_cart"].message_share == 1.0).all()
    u = df(sqlres["con"], "_rc_user")
    assert u.groupby("policy").messages.sum().to_dict() == {"daily_bundle": 6.0, "per_cart": 11.0}


def test_message_allocation_is_exact(sqlres):
    sc = one(sqlres["con"], "_rc_share_check")
    assert (sc.messages_not_summing_to_1, sc.policies_segment_sum_differs, sc.share_sum_type) == (0, 0, "DECIMAL(38,18)")
    # a 3-cart and a 7-cart message: 1/k is not exact in binary or decimal, yet each message sums to exactly 1
    from decimal import Decimal
    con = sqlres["con"]
    con.execute("""CREATE OR REPLACE TEMP TABLE t_k AS SELECT 1 AS user_id, DATE '2019-10-01' AS due_day, range AS product_id
                   FROM range(3) UNION ALL SELECT 2, DATE '2019-10-01', range FROM range(7)""")
    got = con.execute("""SELECT user_id, SUM(CASE WHEN pos < k THEN unit ELSE CAST(1 AS DECIMAL(38,18)) - (k - 1) * unit END)
                         FROM (SELECT *, COUNT(*) OVER w AS k, ROW_NUMBER() OVER (w ORDER BY product_id) AS pos,
                                      CAST(1.0 / COUNT(*) OVER w AS DECIMAL(38,18)) AS unit
                               FROM t_k WINDOW w AS (PARTITION BY user_id, due_day)) GROUP BY 1 ORDER BY 1""").fetchall()
    assert got == [(1, Decimal(1)), (2, Decimal(1))]
    naive = con.execute("SELECT SUM(1.0 / 3) FROM range(3000000)").fetchone()[0]      # the DOUBLE sum this replaces
    assert naive != 1000000.0


def test_bundle_profile(sqlres):
    p = one(sqlres["con"], "rc_bundle_profile")
    assert (p.messages, p.max_carts_per_message, p.p50_carts_per_message) == (6, 2, 1)
    assert p.mean_carts_per_message == round(8 / 6, 4) and p.single_cart_messages_pct == round(400 / 6, 4)
    assert p.listed_carts_sent_at_own_due_time_pct == 75.0 and p.max_wait_hours == 9.5


def test_reference_and_base(sqlres):
    r = one(sqlres["con"], "rc_reference")
    assert (r.valid_purchase_events, r.purchasing_sessions, r.products_per_purchasing_session) == (4, 4, 1.0)
    assert float(r.est_revenue_all_months) == 25.0 and (r.window_days, r.send_delay_s) == (14, 3600)
    assert (r.day6_eligible, r.day6_within_1_hour, r.day6_abandoned, float(r.day6_value_at_risk)) == (13, 1, 9, 44.5)
    b = df(sqlres["con"], "rc_base")
    assert set(b.cart_month_utc) == {"2019-10"}
    assert b[b.policy == "daily_bundle"].messages.sum() == 6.0
    assert b[(b.policy == "per_cart") & (b.price_band_order == 6)].abandoned.sum() == 1


def test_method_b_detects_tampering(sqlres):
    con = sqlres["con"]
    con.execute("CREATE OR REPLACE TEMP TABLE q__rc_bundle_check_keep AS SELECT * FROM q__rc_bundle_check")
    try:
        con.execute("UPDATE q__rc_bundle_check SET listed = NOT listed WHERE user_id = 6 AND product_id = 8")
        res = {c.name: c.passed for c in recovery.validate_sql(con, {})}
        assert res["daily bundle: send times and listed flags = independent group-then-join computation (method B)"] is False
    finally:
        con.execute("CREATE OR REPLACE TEMP TABLE q__rc_bundle_check AS SELECT * FROM q__rc_bundle_check_keep")


def test_published_reconciliation_detects_mismatch(sqlres, tmp_path):
    d6, d8 = tmp_path / "d6", tmp_path / "d8"
    d6.mkdir()
    d8.mkdir()
    pd.DataFrame([{"eligible": 13, "abandoned": 9}]).to_csv(d6 / "ab_summary.csv", index=False)
    pd.DataFrame([{"within_1_hour": 1}]).to_csv(d6 / "ab_conversion_timing.csv", index=False)
    pd.DataFrame([{"leakage_at_cart_price": 44.5}]).to_csv(d6 / "lk_summary.csv", index=False)
    pd.DataFrame([{"scored_carts": 12, "bought_later_within_window": 3}]).to_csv(d8 / "pm_population.csv", index=False)
    res = {c.name: c.passed for c in recovery.validate_sql(sqlres["con"], {"day6": d6, "day8": d8})}
    assert res["Day 6 published: eligible / within 1 hour / abandoned / value at risk"] is True
    assert res["Day 8 published: scored carts = candidates + removed within the hour; bought later = per-cart + removed-then-bought"] is True
    pd.DataFrame([{"scored_carts": 13, "bought_later_within_window": 3}]).to_csv(d8 / "pm_population.csv", index=False)
    pd.DataFrame([{"leakage_at_cart_price": 44.49}]).to_csv(d6 / "lk_summary.csv", index=False)
    res = {c.name: c.passed for c in recovery.validate_sql(sqlres["con"], {"day6": d6, "day8": d8})}
    assert res["Day 6 published: eligible / within 1 hour / abandoned / value at risk"] is False
    assert res["Day 8 published: scored carts = candidates + removed within the hour; bought later = per-cart + removed-then-bought"] is False


# ------------------------------------------------------------------ Part B: scenario arithmetic

def test_scenario_formulas_by_hand():
    b = {"abandoned": 6, "organic_later": 2, "value_abandoned": 31.0, "value_organic_later": 9.0, "messages": 6.0}
    s = recovery.scenario(b, r=0.03, c=0.01, d=0.0, m=0.30, pps=1.0, revenue=25.0)
    assert s["recovered_carts"] == pytest.approx(0.18) and s["recovered_revenue"] == pytest.approx(0.93)
    assert s["message_cost"] == pytest.approx(0.06) and s["discount_cost"] == 0.0
    assert s["gross_margin_on_recovered"] == pytest.approx(0.279) and s["net_contribution"] == pytest.approx(0.219)
    assert s["break_even_rate"] == pytest.approx(0.06 / (0.3 * 31.0))
    assert s["implied_relative_uplift"] == pytest.approx(0.09) and s["share_of_total_revenue"] == pytest.approx(0.93 / 25)
    assert s["return_on_cost"] == pytest.approx(0.219 / 0.06) and s["cost_per_recovered_cart"] == pytest.approx(0.06 / 0.18)
    # with a discount: every purchase after a reminder pays it, incl. carts bought anyway
    d = recovery.scenario(b, r=0.05, c=0.01, d=0.10, m=0.30, pps=2.0, revenue=25.0)
    assert d["discount_cost"] == pytest.approx(0.10 * (9.0 + 0.05 * 31.0)) and d["purchasing_session_equivalent"] == pytest.approx(0.15)
    assert d["break_even_rate"] == pytest.approx((0.06 + 0.9) / (0.2 * 31.0))
    assert np.isnan(recovery.scenario(b, 0.05, 0.01, 0.4, 0.3, 1.0, 25.0)["break_even_rate"])   # margin <= discount: unreachable


def test_money_bootstrap_is_exact_to_the_cent_in_float64_but_not_float32():
    """The failure seen in the full-scale benchmark: ~10^6 users with cent values summing to ~10^7.
    float32 accumulation (adequate for Days 5-8 integer counts) drifts by far more than a cent."""
    rng = np.random.default_rng(1)
    n = 1_200_000
    idx = np.arange(n)
    val = np.round(rng.uniform(0.5, 20.0, n), 2)
    bases = [stats.Base("daily_bundle|all|value_abandoned", idx, val),
             stats.Base("daily_bundle|all|abandoned", idx, np.ones(n))]
    m64, index, point = recovery.build_matrix64(bases, n)
    s64 = recovery.bootstrap_sums64(m64, B=4, seed=7, batch=4)
    assert recovery.exact_cents_check(bases, index, n, s64, seed=7, batch=4) < 0.005
    assert np.allclose(recovery.bootstrap_sums64(m64, B=1, weights_one=True)[0], point, rtol=1e-12, atol=1e-9)
    m32, index32, _ = stats.build_matrix(bases, n)
    s32 = stats.bootstrap_base_sums(m32, B=4, seed=7, batch=4)
    assert recovery.exact_cents_check(bases, index32, n, s32, seed=7, batch=4) > 0.005
    assert np.array_equal(stats.poisson_weights(np.random.default_rng(7), 5, 2),
                          stats.poisson_weights(np.random.default_rng(7), 5, 2))   # same stream in both paths


def test_scenario_tables_shapes():
    tot = pd.DataFrame([{"policy": p, "abandoned": 6, "organic_later": 2, "value_abandoned": 31.0, "value_organic_later": 9.0,
                         "messages": 6.0, "contacted_carts": 8} for p in recovery.POLICIES])
    band = pd.DataFrame([{"policy": p, "price_band_order": 1, "price_band": "band_1", "abandoned": 6, "organic_later": 2,
                          "value_abandoned": 31.0, "value_organic_later": 9.0, "messages": 6.0} for p in recovery.POLICIES])
    t = recovery.scenario_tables(tot, band, 1.0, 25.0)
    assert len(t["scenarios"]) == 6 and len(t["scenarios_by_band"]) == 6
    assert len(t["sens_rate_x_cost"]) == 2 * len(recovery.GRID_RATES) * len(recovery.GRID_COSTS)
    assert len(t["sens_rate_x_margin"]) == 2 * len(recovery.GRID_RATES) * len(recovery.GRID_MARGINS)


# ------------------------------------------------------------------ Part C: full step

def _rows_with_bursts(seed=5):
    """Day 6 random fixture plus users with several carts due on the same UTC day (bundles), incl. drops."""
    rows = _random_rows(n_users=2000, seed=seed)
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2019-10-02")
    files = {"2019-10": "2019-Oct.csv", "2019-11": "2019-Nov.csv", "2019-12": "2019-Dec.csv", "2020-01": "2020-Jan.csv"}
    s = 900000
    for u in range(5001, 5301):
        day = start + pd.Timedelta(days=int(rng.integers(0, 100)))
        for k in range(int(rng.integers(2, 6))):
            prod = int(rng.integers(1, 90))
            t = day + pd.Timedelta(seconds=int(rng.integers(0, 22 * 3600)))
            s += 1
            price = "0" if prod == 7 else f"{(prod % 23) * 1.5 + 0.5:.2f}"
            ev = []
            ev.append((t, "cart"))
            x = rng.random()
            if x < 0.2:
                ev.append((t + pd.Timedelta(seconds=int(rng.integers(3601, 6 * 3600))), "purchase"))
            elif x < 0.35:
                ev.append((t + pd.Timedelta(seconds=int(rng.integers(3601, 6 * 3600))), "remove_from_cart"))
            elif x < 0.45:
                ev.append((t + pd.Timedelta(seconds=int(rng.integers(60, 3600))), "purchase"))
            for ts, e in ev:
                if ts <= pd.Timestamp("2020-01-31 23:59:59"):
                    rows[files[ts.strftime("%Y-%m")]].append(
                        f"{ts:%Y-%m-%d %H:%M:%S} UTC,{e},{prod},{2000 + prod % 12},,br{prod % 14},{price},{u},{sid(s)}")
    return rows


DECILES = pd.DataFrame({"decile": range(1, 11), "carts": [100] * 10, "bought_later": [30, 20, 15, 12, 10, 8, 6, 4, 3, 2],
                        "mean_predicted_pct": [31, 21, 15, 12, 10, 8, 6, 4, 3, 2],
                        "value_not_bought_at_cart_price": [700.0, 800, 850, 880, 900, 920, 940, 960, 970, 980]})


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("rcB")
    mp = pytest.MonkeyPatch()
    clean_dir = _clean(tmp, _rows_with_bursts(), mp)
    mp.undo()
    assert kpis.run_kpis(clean_dir, tmp / "k.md", tmp / "d4", None)
    assert abandonment.run_abandonment(clean_dir, tmp / "a.md", tmp / "d6", {}, B=20, batch=10, tmp_dir=tmp / "t")
    (tmp / "d8").mkdir()
    DECILES.to_csv(tmp / "d8" / "test_deciles.csv", index=False)
    dirs = {"day4": tmp / "d4", "day6": tmp / "d6", "day8": tmp / "d8"}
    ok = recovery.run_recovery(clean_dir, tmp / "r1.md", tmp / "c1", dirs, workbook=tmp / "x1" / "w.xlsx", B=100, batch=25,
                               tmp_dir=tmp / "t", work_dir=tmp / "w")
    return dict(ok=ok, tmp=tmp, clean_dir=clean_dir, dirs=dirs)


def _hashes(d: Path):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.glob("*.csv"))}


def test_full_step_passes_with_reconciliation(full):
    v = pd.read_csv(full["tmp"] / "c1" / "00_validations.csv")
    assert full["ok"] is True, v[v.result != "PASS"].to_string()
    names = set(v.validation)
    assert {"Day 6 published: eligible / within 1 hour / abandoned / value at risk",
            "Day 4 published: valid purchase events / purchasing sessions / estimated revenue",
            "workbook lint: no hard-coded numbers in formulas (except 0 and 1)"} <= names
    if HAS_SOFFICE:
        assert any(n.startswith("workbook recalculated (Daily bundle)") for n in names)
        assert any(n.startswith("workbook recalculated (Per cart)") for n in names)
    assert (v.result == "PASS").all()


def test_bundles_exist_in_the_fixture(full):
    p = pd.read_csv(full["tmp"] / "c1" / "rc_population.csv").iloc[0]
    prof = pd.read_csv(full["tmp"] / "c1" / "rc_bundle_profile.csv").iloc[0]
    assert p.bundle_dropped_bought_before_send > 0 and p.bundle_dropped_removed_before_send > 0
    assert prof.max_carts_per_message >= 3 and prof.p90_wait_hours > 0
    t = pd.read_csv(full["tmp"] / "c1" / "rc_totals.csv").set_index("policy")
    assert t.loc["daily_bundle", "messages"] < t.loc["per_cart", "messages"]


def test_outputs(full):
    c = full["tmp"] / "c1"
    assert {p.name for p in c.glob("*.csv")} == {f"{n}.csv" for n in recovery.PUBLIC_SQL + [
        "assumptions", "scenarios", "scenarios_by_band", "sens_rate_x_cost", "sens_rate_x_discount", "sens_rate_x_margin",
        "base_ci", "scenario_ci"]} | {"00_validations.csv"}
    sc = pd.read_csv(c / "scenarios.csv")
    t = pd.read_csv(c / "rc_totals.csv").set_index("policy")
    for row in sc.itertuples():
        assert row.recovered_carts == pytest.approx(row.recovery_rate * t.loc[row.policy, "abandoned"])
        assert row.recovered_revenue == pytest.approx(row.recovery_rate * t.loc[row.policy, "value_abandoned"])
    ci = pd.read_csv(c / "scenario_ci.csv")
    assert (ci.ci_low <= ci.ci_high).all() and set(ci.output) == {"recovered_carts", "recovered_revenue", "total_cost",
                                                                    "net_contribution"}
    a = pd.read_csv(c / "assumptions.csv")
    assert (a[a.assumption.str.startswith("recovery_rate")].kind == "hypothetical").all()


def test_report_wording_and_privacy(full):
    rep = (full["tmp"] / "r1.md").read_text(encoding="utf-8")
    assert "**Validation: PASSED**" in rep and "bootstrap B = 100, seed 20191001, batch 25" in rep
    assert "HYPOTHETICAL SCENARIOS" in rep and "not actual revenue" in rep and "not orders" in rep
    assert "/home/" not in rep and "/tmp/" not in rep and "\\Users\\" not in rep


def test_workbook_structure(full):
    wb = openpyxl.load_workbook(full["tmp"] / "x1" / "w.xlsx")
    assert wb.sheetnames == ["README", "Inputs", "Observed", "Scenarios", "By_Band", "Sensitivity", "Charts",
                             "Targeting_Illustration", "Notes", "Checks"]
    for n in ["in_policy", "in_r_cons", "in_r_mod", "in_r_opt", "in_cost", "in_discount", "in_margin", "sel_A", "sel_V", "ref_pps"]:
        assert n in wb.defined_names
    sc = wb["Scenarios"]
    formulas = [c.value for row in sc.iter_rows(min_row=16, max_row=34, min_col=3, max_col=5) for c in row]
    assert all(isinstance(f, str) and f.startswith("=") for f in formulas)           # live formulas, no pasted results
    assert wb["Inputs"]["B6"].value == "Daily bundle" and wb["Inputs"]["B8"].value == 0.03
    assert len(wb["Charts"]._charts) == 3
    assert wb["Targeting_Illustration"]["B6"].value == 100
    lint = rw.lint_workbook(full["tmp"] / "x1" / "w.xlsx")
    assert all(c.passed for c in lint), [c for c in lint if not c.passed]


def test_workbook_lint_detects_hard_coded_numbers(full, tmp_path):
    p = tmp_path / "bad.xlsx"
    wb = openpyxl.load_workbook(full["tmp"] / "x1" / "w.xlsx")
    wb["Scenarios"]["D21"].value = "=0.03*sel_V"
    wb["README"]["B40"].value = "/home/someone/file.csv"
    wb.save(p)
    res = {c.name: c.passed for c in rw.lint_workbook(p)}
    assert res["workbook lint: no hard-coded numbers in formulas (except 0 and 1)"] is False
    assert res["workbook lint: no error values and no absolute paths"] is False


@pytest.mark.skipif(not HAS_SOFFICE, reason="LibreOffice not installed")
def test_workbook_recalculates_and_follows_inputs(full, tmp_path):
    """Change inputs in a copy: Checks still ALL PASS (Python comparisons SKIPPED) and the outputs follow the formulas."""
    p = tmp_path / "edit.xlsx"
    wb = openpyxl.load_workbook(full["tmp"] / "x1" / "w.xlsx")
    wb["Inputs"]["B8"].value = 0.04
    wb["Inputs"]["B11"].value = 0.05
    wb.save(p)
    out = rw._recalc(p, tmp_path / "recalc")
    v = openpyxl.load_workbook(out, data_only=True)
    ck = v["Checks"]
    assert ck["B4"].value == "ALL CHECKS PASS" and ck["B6"].value is False and ck["D4"].value > 0
    t = pd.read_csv(full["tmp"] / "c1" / "rc_totals.csv").set_index("policy").loc["daily_bundle"]
    rows = rw._scenario_rows()
    s = recovery.scenario(t, 0.04, 0.01, 0.05, 0.30, 1.0, 1.0)
    assert v["Scenarios"][f"D{rows['net_contribution']}"].value == pytest.approx(s["net_contribution"], rel=1e-9)
    assert v["Scenarios"][f"D{rows['break_even_rate']}"].value == pytest.approx(s["break_even_rate"], rel=1e-9)


def test_rebuild_from_csvs_matches(full, tmp_path):
    out = tmp_path / "rebuilt.xlsx"
    rw.main(["--csv-dir", str(full["tmp"] / "c1"), "--day8-dir", str(full["tmp"] / "d8"), "--out", str(out),
             "--work-dir", str(tmp_path / "w")])
    a = openpyxl.load_workbook(out)
    b = openpyxl.load_workbook(full["tmp"] / "x1" / "w.xlsx")
    for ws in b.worksheets:
        va = [[c.value for c in r] for r in a[ws.title].iter_rows()]
        vb = [[c.value for c in r] for r in ws.iter_rows()]
        assert va == vb, ws.title


def test_full_step_reproducible_and_removes_stale_outputs(full):
    tmp = full["tmp"]
    (tmp / "c2").mkdir(exist_ok=True)
    stale = tmp / "c2" / "old_table.csv"
    stale.write_text("old\n", encoding="utf-8")
    assert recovery.run_recovery(full["clean_dir"], tmp / "r2.md", tmp / "c2", full["dirs"], workbook=None, B=100, batch=25,
                                 tmp_dir=tmp / "t", work_dir=tmp / "w2")
    assert not stale.exists()
    h1, h2 = _hashes(tmp / "c1"), _hashes(tmp / "c2")
    h1.pop("00_validations.csv")
    h2.pop("00_validations.csv")                                    # c1 also lists the workbook checks
    assert h1 == h2


def test_failed_validation_publishes_nothing(full, monkeypatch):
    tmp = full["tmp"]
    keep, wbp = tmp / "cf", tmp / "xf" / "w.xlsx"
    keep.mkdir(exist_ok=True)
    (keep / "previous.csv").write_text("kept\n", encoding="utf-8")
    monkeypatch.setattr(recovery, "validate_sql", lambda con, d: [Check("forced failure", 1, 2)])
    assert recovery.run_recovery(full["clean_dir"], tmp / "rf.md", keep, {}, workbook=wbp, B=10, batch=5,
                                 tmp_dir=tmp / "t", work_dir=tmp / "wf") is False
    assert sorted(p.name for p in keep.glob("*.csv")) == ["00_validations.csv", "previous.csv"]
    assert not wbp.exists()
    assert "**Validation: FAILED**" in (tmp / "rf.md").read_text(encoding="utf-8")


def test_missing_data_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError, match="run `python -m src.clean` first"):
        recovery.run_recovery(tmp_path / "nothing", tmp_path / "r.md", tmp_path / "c", {}, tmp_dir=tmp_path / "t",
                              work_dir=tmp_path / "w")


def test_real_data_recovery_sql_reconciles(tmp_path):
    """Runs only where the real cleaned data and the Day 6 outputs exist (the user's machine)."""
    clean_dir = config.PROCESSED_DIR / recovery.OUTPUT_NAME
    d6 = config.REPORTS_DIR / "day06_abandonment"
    if not clean_dir.exists() or not (d6 / "ab_summary.csv").exists():
        pytest.skip("real cleaned data not available")
    con = recovery.connect(clean_dir, tmp_path / "t")
    try:
        run_sql_files(con, SQL_DIR, recovery.SQL_FILES)
        checks = recovery.validate_sql(con, {"day6": d6, "day8": config.REPORTS_DIR / "day08_propensity",
                                             "day4": config.REPORTS_DIR / "day04_kpis"})
    finally:
        con.close()
    assert [c.name for c in checks if not c.passed] == []
