"""
Tests for sql/09-11 and src/abandonment.py.  SYNTHETIC data only (never project results).

Part A - hand-worked fixture (SQL logic; every expected value derived by hand below).
Part B - medium random fixture, run through Day 4 KPIs, Day 5 funnel and Day 6.1 measurements
         first, so the reconciliation checks against earlier phases run for real; then the full
         abandonment step (bootstrap), reproducibility, stale outputs and the failure path.

Part A fixture (UTC). Last event in the data: 2020-01-31 12:00:00, so a 14-day follow-up needs a
cart at or before 2020-01-17 12:00:00. Categories: p1-p5 -> 10, p6-p10 -> 20. Brands: p1-p4 'a',
p5-p8 'b', p9-p10 none ('unknown').
  u1  cart p1 Oct 1 10:00 (10.00); purchase Oct 15 10:00:00 (exactly 14 d)  -> converted
  u2  cart p2 Oct 1 10:00 (8.00);  purchase Oct 15 10:00:01 (14 d + 1 s)    -> abandoned, bought after window
  u3  cart p3 2020-01-17 12:00:00 (5.00): follow-up exactly 14 d, no purchase -> eligible, abandoned
  u4  cart p3 2020-01-17 12:00:01: follow-up 1 s short                      -> CENSORED, never abandoned
  u5  purchase p4 Oct 2 (7.00), THEN cart p4 Oct 3                           -> abandoned (earlier purchase ignored)
  u6  cart p5 Oct 4 10:00 (2.50) + purchase in the same second only          -> abandoned (same second ignored)
  u7  cart p6 Oct 5 at price 0 (p6 never has a positive price)               -> abandoned, excluded from value
  u8  cart p7 Oct 6 10:00 (6.00); removal 10:05 (2 merged copies); purchase Oct 7 10:00
                                                                            -> removed (once) and converted after removal
  u9  cart p8 Oct 6 10:00 (4.00); removal 11:00                              -> removed, abandoned
  u10 cart p9 Oct 1 10:00 (3.00); removal Oct 20 (19 d later)                -> abandoned; removal outside window ignored
  u11 removal p1 Oct 1 09:00; carts p1 Oct 2 10:00 and Oct 3 10:00; purchase Oct 10 10:00
                                                                            -> first cart Oct 2, converted after 8 d;
                                                                               removal before the cart ignored
  u12 views p2 at 9.00 (Nov 1) and p10 at 2.00 (Jan 31 12:00)                -> latest valid price of p2 = 9.00
Totals: 11 first carts; 1 censored; 10 eligible; 3 converted; 7 abandoned (70%).
Leakage at cart price 8+5+7+2.5+4+3 = 29.50 over 6 valued pairs (+1 excluded); latest price 30.50.
Removals: 2 of 10 (u8, u9); conversion if removed 1/2, if not removed 2/8.
"""
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src import abandonment, config, day06_measure, funnel, kpis
from src import clean as clean_mod
from src.clean import Check
from src.kpis import SQL_DIR, run_sql_files
from tests.test_funnel import _clean, sid

CAT = {**{p: 10 for p in range(1, 6)}, **{p: 20 for p in range(6, 11)}}
BRAND = {**{p: "a" for p in range(1, 5)}, **{p: "b" for p in range(5, 9)}, 9: "", 10: ""}


def E(t, ev, p, price, u, s):
    return f"{t} UTC,{ev},{p},{CAT[p]},,{BRAND[p]},{price},{u},{sid(s)}"


ROWS = {
    "2019-Oct.csv": [
        E("2019-10-01 10:00:00", "cart", 1, "10.00", 1, 101),
        E("2019-10-15 10:00:00", "purchase", 1, "10.00", 1, 102),
        E("2019-10-01 10:00:00", "cart", 2, "8.00", 2, 201),
        E("2019-10-15 10:00:01", "purchase", 2, "8.00", 2, 202),
        E("2019-10-02 09:00:00", "purchase", 4, "7.00", 5, 501),
        E("2019-10-03 10:00:00", "cart", 4, "7.00", 5, 502),
        E("2019-10-04 10:00:00", "cart", 5, "2.50", 6, 601),
        E("2019-10-04 10:00:00", "purchase", 5, "2.50", 6, 601),
        E("2019-10-05 10:00:00", "cart", 6, "0", 7, 701),
        E("2019-10-06 10:00:00", "cart", 7, "6.00", 8, 801),
        E("2019-10-06 10:05:00", "remove_from_cart", 7, "6.00", 8, 801),
        E("2019-10-06 10:05:00", "remove_from_cart", 7, "6.00", 8, 801),     # merged: 2 copies, 1 removal
        E("2019-10-07 10:00:00", "purchase", 7, "6.00", 8, 802),
        E("2019-10-06 10:00:00", "cart", 8, "4.00", 9, 901),
        E("2019-10-06 11:00:00", "remove_from_cart", 8, "4.00", 9, 901),
        E("2019-10-01 10:00:00", "cart", 9, "3.00", 10, 1001),
        E("2019-10-20 10:00:00", "remove_from_cart", 9, "3.00", 10, 1002),
        E("2019-10-01 09:00:00", "remove_from_cart", 1, "10.00", 11, 1101),
        E("2019-10-02 10:00:00", "cart", 1, "10.00", 11, 1102),
        E("2019-10-03 10:00:00", "cart", 1, "10.00", 11, 1103),
        E("2019-10-10 10:00:00", "purchase", 1, "10.00", 11, 1104),
    ],
    "2019-Nov.csv": [E("2019-11-01 10:00:00", "view", 2, "9.00", 12, 1201)],
    "2019-Dec.csv": [E("2019-12-01 10:00:00", "view", 10, "2.00", 12, 1202)],
    "2020-Jan.csv": [
        E("2020-01-17 12:00:00", "cart", 3, "5.00", 3, 301),
        E("2020-01-17 12:00:01", "cart", 3, "5.00", 4, 401),
        E("2020-01-31 12:00:00", "view", 10, "2.00", 12, 1203),
    ],
}


@pytest.fixture(scope="module")
def sqlres(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("abA")
    mp = pytest.MonkeyPatch()
    clean_dir = _clean(tmp, ROWS, mp)
    mp.undo()
    con = abandonment.connect(clean_dir, tmp / "t")
    run_sql_files(con, SQL_DIR, abandonment.SQL_FILES)
    yield dict(con=con, tmp=tmp, clean_dir=clean_dir)
    con.close()


def one(con, name):
    return con.execute(f"SELECT * FROM q_{name}").df().iloc[0]


def df(con, name):
    return con.execute(f"SELECT * FROM q_{name}").df()


# ------------------------------------------------------------------ Part A: SQL logic

def test_all_sql_validations_pass(sqlres):
    checks = abandonment.validate_sql(sqlres["con"], {})
    assert [c.name for c in checks if not c.passed] == []
    assert len(checks) >= 30


def test_summary_and_censoring(sqlres):
    s = one(sqlres["con"], "ab_summary")
    assert (s.first_carts, s.censored_not_classified, s.eligible) == (11, 1, 10)
    assert (s.converted_within_window, s.abandoned, s.abandoned_but_bought_after_window) == (3, 7, 1)
    assert s.abandonment_rate_pct == 70.0 and s.window_days == 14
    assert (s.users_with_a_cart, s.users_with_an_eligible_cart) == (11, 10)


def test_pair_statuses(sqlres):
    p = df(sqlres["con"], "_ab_pairs").set_index("user_id")
    assert p.loc[1, "status"] == "converted" and p.loc[1, "delay_s"] == 14 * 86400      # boundary: <= 14 d
    assert p.loc[2, "status"] == "abandoned" and p.loc[2, "delay_s"] == 14 * 86400 + 1 and p.loc[2, "bought_after_window"]
    assert p.loc[3, "status"] == "abandoned" and p.loc[3, "followup_s"] == 14 * 86400 and p.loc[3, "eligible"]
    assert p.loc[4, "status"] == "censored" and not p.loc[4, "eligible"]                  # never abandoned
    assert p.loc[5, "status"] == "abandoned" and pd.isna(p.loc[5, "next_purchase_utc"])   # earlier purchase ignored
    assert p.loc[6, "status"] == "abandoned" and pd.isna(p.loc[6, "next_purchase_utc"])   # same second ignored
    assert p.loc[11, "status"] == "converted" and str(p.loc[11, "cart_utc"]) == "2019-10-02 10:00:00"
    assert p.loc[11, "delay_s"] == 8 * 86400 and p.loc[11, "cart_events_for_pair"] == 2
    assert not p.loc[[1, 3, 4, 5, 6, 7, 11], "bought_after_window"].any()


def test_both_matching_methods_agree(sqlres):
    con = sqlres["con"]
    a = con.execute("SELECT user_id, product_id, next_purchase_utc FROM q__ab_match_asof ORDER BY 1, 2").df()
    b = con.execute("SELECT user_id, product_id, next_purchase_utc FROM q__ab_match_join ORDER BY 1, 2").df()
    pd.testing.assert_frame_equal(a, b)
    assert a.next_purchase_utc.notna().sum() == 4                                         # u1, u2, u8, u11


def test_conversion_timing(sqlres):
    t = one(sqlres["con"], "ab_conversion_timing")
    assert t.converted_within_window == 3 and t.p50_hours == 192.0                        # delays 1 d, 8 d, 14 d
    assert (t.within_1_hour, t.within_1_day, t.within_7_days) == (0, 1, 1)


def test_by_month(sqlres):
    m = df(sqlres["con"], "ab_by_month").set_index("cart_month_utc")
    assert list(m.index) == ["2019-10", "2020-01"]
    assert (m.loc["2019-10", "eligible"], m.loc["2019-10", "abandoned"], m.loc["2019-10", "converted_within_window"]) == (9, 6, 3)
    assert (m.loc["2020-01", "eligible"], m.loc["2020-01", "abandoned"], m.loc["2020-01", "censored_not_classified"]) == (1, 1, 1)


def test_segments(sqlres):
    con = sqlres["con"]
    c = df(con, "ab_by_category").set_index("category_segment")
    assert (c.loc["10", "eligible"], c.loc["10", "abandoned"], c.loc["10", "censored_not_classified"]) == (6, 4, 1)
    assert (c.loc["20", "eligible"], c.loc["20", "abandoned"]) == (4, 3)
    b = df(con, "ab_by_brand").set_index("brand_segment")
    assert b.loc["unknown", "brand_order"] == 12 and b.loc["unknown", "eligible"] == 1      # u10 (p9 has no brand)
    pb = df(con, "ab_by_price_band").set_index("price_band")
    assert pb.loc["no valid price", "eligible"] == 1 and pb.loc["no valid price", "price_band_order"] == 6
    # positive product medians 2, 2.5, 3, 4, 5, 6, 7, 8, 10 (9 values, positions 0-8): quantile_cont at
    # 0.2/0.4/0.6/0.8 = positions 1.6/3.2/4.8/6.4 -> cut points 2.8 / 4.2 / 5.8 / 7.4
    bands = con.execute("SELECT product_id, band FROM q__ab_product_band ORDER BY 1").df()
    assert bands.band.fillna(0).astype(int).tolist() == [5, 5, 3, 4, 1, 0, 4, 2, 2, 1]      # 0 = no valid price (p6)


def test_leakage(sqlres):
    con = sqlres["con"]
    lk = one(con, "lk_summary")
    assert (lk.abandoned_pairs, lk.valued_pairs, lk.excluded_pairs_nonvalid_cart_price) == (7, 6, 1)
    assert float(lk.leakage_at_cart_price) == 29.50 and float(lk.leakage_at_latest_price) == 30.50  # p2: 8 -> 9
    assert float(lk.excluded_value_nonvalid_cart_price) == 0.0
    assert (lk.valued_pairs_bought_after_window, float(lk.value_bought_after_window_at_cart_price)) == (1, 8.0)
    assert float(lk.converted_within_window_value_at_cart_price) == 26.0                   # 10 + 6 + 10
    assert round(float(lk.mean_value_per_valued_pair), 4) == round(29.5 / 6, 4)
    c = df(con, "lk_by_category").set_index("category_segment")
    assert float(c.loc["10", "leakage_at_cart_price"]) == 22.5 and float(c.loc["20", "leakage_at_cart_price"]) == 7.0
    assert abs(c.share_of_leakage_pct.sum() - 100) < 1e-3
    m = df(con, "lk_by_month").set_index("cart_month_utc")
    assert float(m.loc["2020-01", "leakage_at_cart_price"]) == 5.0                          # u3 only (u4 censored)


def test_removals(sqlres):
    con = sqlres["con"]
    r = one(con, "rm_summary")
    assert (r.eligible, r.removed, r.removal_rate_pct) == (10, 2, 20.0)
    assert (r.removed_converted, r.removed_abandoned, r.not_removed_converted, r.not_removed_abandoned) == (1, 1, 2, 6)
    assert (r.conversion_if_removed_pct, r.conversion_if_not_removed_pct) == (50.0, 25.0)
    assert r.removed_then_bought_after_removal == 1
    o = one(con, "rm_purchase_order")
    assert (o.removed, o.removed_converted, o.bought_after_first_removal, o.bought_same_second_as_first_removal,
            o.bought_before_first_removal, o.removed_abandoned, o.removed_before_any_purchase) == (2, 1, 1, 0, 0, 1, 2)
    assert o.conversion_after_removal_pct == 50.0
    t = one(con, "rm_timing")
    assert (t.removed, t.p50_minutes, t.same_second_as_cart) == (2, 32.5, 0)              # 5 and 60 minutes
    p = df(con, "_ab_pairs").set_index("user_id")
    assert str(p.loc[10, "first_removal_utc"]) == "2019-10-20 10:00:00" and not p.loc[10, "removed_in_window"]
    assert pd.isna(p.loc[11, "first_removal_utc"])                                         # removal before cart ignored


def test_removal_temporal_order(tmp_path, monkeypatch):
    """Converted-and-removed pairs split by order: purchase after, before, or in the same second as the removal.
    Extra users on top of the base fixture:
      u13 cart p1 Nov 1 10:00, purchase Nov 2 10:00, removal Nov 3 10:00 -> bought BEFORE the removal
      u14 cart p2 Nov 1 10:00, removal and purchase both Nov 1 11:00     -> SAME SECOND
    Removed pairs: u8 (after), u9 (abandoned), u13 (before), u14 (same second)."""
    rows = {k: list(v) for k, v in ROWS.items()}
    rows["2019-Nov.csv"] += [
        E("2019-11-01 10:00:00", "cart", 1, "10.00", 13, 1301),
        E("2019-11-02 10:00:00", "purchase", 1, "10.00", 13, 1302),
        E("2019-11-03 10:00:00", "remove_from_cart", 1, "10.00", 13, 1303),
        E("2019-11-01 10:00:00", "cart", 2, "8.00", 14, 1401),
        E("2019-11-01 11:00:00", "remove_from_cart", 2, "8.00", 14, 1401),
        E("2019-11-01 11:00:00", "purchase", 2, "8.00", 14, 1401),
    ]
    con = abandonment.connect(_clean(tmp_path, rows, monkeypatch), tmp_path / "t")
    try:
        run_sql_files(con, SQL_DIR, abandonment.SQL_FILES)
        assert [c.name for c in abandonment.validate_sql(con, {}) if not c.passed] == []
        r, o = one(con, "rm_summary"), one(con, "rm_purchase_order")
        u = con.execute("SELECT SUM(rem_first), SUM(rem_first_conv) FROM q__ab_user_counts").fetchone()
    finally:
        con.close()
    assert (r.removed, r.removed_converted, r.removed_then_bought_after_removal) == (4, 3, 1)
    assert (o.bought_after_first_removal, o.bought_before_first_removal, o.bought_same_second_as_first_removal) == (1, 1, 1)
    assert (o.removed_abandoned, o.removed_before_any_purchase, o.conversion_after_removal_pct) == (1, 2, 50.0)
    assert r.conversion_if_removed_pct == 75.0                     # either order: overstates conversion after removal
    assert tuple(int(v) for v in u) == (2, 1)


def test_bootstrap_bases(sqlres):
    con = sqlres["con"]
    u = con.execute("SELECT SUM(elig), SUM(aband), SUM(rem), SUM(rem_conv), SUM(norem), SUM(norem_conv) "
                    "FROM q__ab_user_counts").fetchone()
    assert tuple(int(v) for v in u) == (10, 7, 2, 1, 8, 2)
    seg = con.execute("SELECT family, SUM(elig), SUM(aband) FROM q__ab_user_segment_counts GROUP BY 1 ORDER BY 1").fetchall()
    assert [(f, int(e), int(a)) for f, e, a in seg] == [("brand", 10, 7), ("category", 10, 7), ("price_band", 10, 7)]
    bases, rates, pairs, n_users, untested = abandonment.build_rates(con)
    assert n_users == 10 and untested == []
    names = [r.name for r in rates]
    assert "price_band:no valid price:abandonment_rate" not in names                       # never tested
    assert len({p[0] for p in pairs}) == len(pairs)


def test_single_segment_family_is_reported_not_tested(tmp_path, monkeypatch):
    rows = {k: [r for r in v if ",20,,b," not in r and ",20,,," not in r] for k, v in ROWS.items()}
    rows["2020-Jan.csv"].append(E("2020-01-31 12:00:00", "view", 5, "2.50", 12, 1203))  # keep the data end
    clean_dir = _clean(tmp_path, rows, monkeypatch)
    con = abandonment.connect(clean_dir, tmp_path / "t")
    try:
        run_sql_files(con, SQL_DIR, abandonment.SQL_FILES)
        _, rates, pairs, _, untested = abandonment.build_rates(con)
    finally:
        con.close()
    assert any(u.startswith("category: 1 testable segment") for u in untested)
    assert not any(p[3].startswith("category:") for p in pairs)


def test_reconciliation_detects_mismatch(sqlres, tmp_path):
    d5 = tmp_path / "d5"
    d5.mkdir()
    (d5 / "price_band_products.csv").write_text(
        "segment,segment_order,products,min_median_price,max_median_price\nband_1,1,99,0,0\n", encoding="utf-8")
    (d5 / "user_stage_reach.csv").write_text("visitors,users_with_view,users_with_cart,buyers,user_conversion_pct\n12,1,11,6,1\n",
                                             encoding="utf-8")
    res = {c.name: c.passed for c in abandonment.validate_sql(sqlres["con"], {"day5": d5})}
    assert res["Day 5: products per price band identical"] is False
    assert res["Day 5: users with a cart = Day 5 user funnel"] is True


def test_missing_data_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError, match="run `python -m src.clean` first"):
        abandonment.run_abandonment(tmp_path / "nothing", tmp_path / "r.md", tmp_path / "c", {}, tmp_dir=tmp_path / "t")


# ------------------------------------------------------------------ Part B: full pipeline

def _random_rows(n_users=2500, seed=7):
    """Carts with later purchases (0-30 days), removals and price changes, across Oct-Jan."""
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2019-10-01")
    end = pd.Timestamp("2020-01-31 23:59:59")
    files = {"2019-10": "2019-Oct.csv", "2019-11": "2019-Nov.csv", "2019-12": "2019-Dec.csv", "2020-01": "2020-Jan.csv"}
    rows = {f: [] for f in files.values()}
    n_sess = 0

    def emit(ts, ev, prod, u, s):
        if ts > end:
            return
        cat, brand = 2000 + prod % 12, ("" if prod % 6 == 0 else f"br{prod % 14}")
        base = (prod % 23) * 1.5 + 0.5
        price = "0" if prod == 7 else f"{base * (1.1 if (prod % 4 == 0 and ts >= pd.Timestamp('2019-12-01')) else 1):.2f}"
        rows[files[ts.strftime("%Y-%m")]].append(f"{ts:%Y-%m-%d %H:%M:%S} UTC,{ev},{prod},{cat},,{brand},{price},{u},{sid(s)}")

    for u in range(1, n_users + 1):
        for _ in range(int(rng.integers(0, 4))):                   # browse-only sessions (no cart)
            n_sess += 1
            t = start + pd.Timedelta(seconds=int(rng.integers(0, 123 * 86400)))
            for k in range(int(rng.integers(1, 4))):
                emit(t + pd.Timedelta(seconds=30 * k), "view", int(rng.integers(1, 90)), u, n_sess)
        for _ in range(int(rng.integers(0 if u % 3 == 0 else 1, 5))):
            prod = int(rng.integers(1, 90))
            t = start + pd.Timedelta(seconds=int(rng.integers(0, 123 * 86400)))
            n_sess += 1
            s = n_sess
            emit(t - pd.Timedelta(seconds=60), "view", prod, u, s)
            emit(t, "cart", prod, u, s)
            if rng.random() < 0.3:
                emit(t + pd.Timedelta(seconds=int(rng.integers(1, 5 * 86400))), "cart", prod, u, s)
            removed = rng.random() < 0.15 + 0.1 * (prod % 3)
            if removed:
                emit(t + pd.Timedelta(seconds=int(rng.exponential(3600))), "remove_from_cart", prod, u, s)
            if rng.random() < (0.15 if removed else 0.25 + 0.05 * (prod % 4)):
                delay = int(rng.integers(30, 1800)) if rng.random() < 0.5 else int(rng.integers(3600, 30 * 86400))
                n_sess += 1
                emit(t + pd.Timedelta(seconds=delay), "purchase", prod, u, n_sess)
            if rng.random() < 0.03:
                emit(t, "purchase", prod, u, s)                    # same second: never a conversion
    return rows


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("abB")
    mp = pytest.MonkeyPatch()
    clean_dir = _clean(tmp, _random_rows(), mp)
    mp.undo()
    # earlier phases on the same data, so every reconciliation check runs
    assert kpis.run_kpis(clean_dir, tmp / "k.md", tmp / "d4", None)
    assert funnel.run_funnel(clean_dir, tmp / "f.md", tmp / "d5", day4_dir=tmp / "d4", B=20, batch=10, work_dir=tmp / "w")
    assert day06_measure.run_measurements(clean_dir, tmp / "m.md", tmp / "d6m", {}, tmp_dir=tmp / "t")
    dirs = {"day4": tmp / "d4", "day5": tmp / "d5", "day6m": tmp / "d6m"}
    ok = abandonment.run_abandonment(clean_dir, tmp / "r1.md", tmp / "c1", dirs, B=200, batch=50, tmp_dir=tmp / "t")
    return dict(ok=ok, tmp=tmp, clean_dir=clean_dir, dirs=dirs)


def _hashes(d: Path):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.glob("*.csv"))}


def test_full_pipeline_passes_with_reconciliation(full):
    v = pd.read_csv(full["tmp"] / "c1" / "00_validations.csv")
    assert full["ok"] is True, v[v.result != "PASS"].to_string()
    names = set(v.validation)
    assert {"Day 4: category top-10 segments identical", "Day 4: brand top-10 segments identical",
            "Day 5: products per price band identical", "Day 5: users with a cart = Day 5 user funnel",
            "Day 6.1 measurements: first carts and converted-by-data-end (unit B)"} <= names
    assert (v.result == "PASS").all()


def test_full_report(full):
    rep = (full["tmp"] / "r1.md").read_text(encoding="utf-8")
    assert "**Validation: PASSED**" in rep and "/home/" not in rep and "bootstrap B = 200, seed 20191001, batch 50" in rep
    assert "censored" in rep and "not recoverable revenue" in rep and "reports/day06_findings.md" in rep
    s = pd.read_csv(full["tmp"] / "c1" / "ab_summary.csv").iloc[0]
    assert s.censored_not_classified > 0 and s.abandoned_but_bought_after_window > 0
    rates = pd.read_csv(full["tmp"] / "c1" / "rates_with_ci.csv").set_index("metric")
    assert abs(100 * rates.loc["abandonment_rate", "rate"] - s.abandonment_rate_pct) < 1e-4
    o = pd.read_csv(full["tmp"] / "c1" / "rm_purchase_order.csv").iloc[0]
    assert o.bought_after_first_removal + o.bought_before_first_removal + o.bought_same_second_as_first_removal == o.removed_converted
    assert abs(100 * rates.loc["conversion_after_removal", "rate"] - o.conversion_after_removal_pct) < 1e-4
    assert "Temporal order of removals" in rep and "AFTER the first removal" in rep
    comps = pd.read_csv(full["tmp"] / "c1" / "comparisons.csv")
    assert set(comps.family) >= {"removal:conversion", "removal:conversion_ordered", "monthly:abandonment_rate", "category:abandonment_rate",
                                 "brand:removal_rate", "price_band:abandonment_rate"}
    assert not comps.comparison.str.contains("no valid price").any()
    lk = pd.read_csv(full["tmp"] / "c1" / "lk_summary.csv").iloc[0]
    assert lk.leakage_at_latest_price != lk.leakage_at_cart_price                         # price changes exist


def test_full_pipeline_reproducible(full):
    tmp = full["tmp"]
    assert abandonment.run_abandonment(full["clean_dir"], tmp / "r2.md", tmp / "c2", full["dirs"], B=200, batch=50,
                                       tmp_dir=tmp / "t")
    assert _hashes(tmp / "c1") == _hashes(tmp / "c2")


def test_successful_run_removes_stale_outputs(full):
    tmp = full["tmp"]
    (tmp / "c3").mkdir(exist_ok=True)
    stale = tmp / "c3" / "old_table.csv"
    stale.write_text("old\n", encoding="utf-8")
    assert abandonment.run_abandonment(full["clean_dir"], tmp / "r3.md", tmp / "c3", {}, B=20, batch=10, tmp_dir=tmp / "t")
    assert not stale.exists() and (tmp / "c3" / "ab_summary.csv").exists()


def test_failed_validation_publishes_nothing(full, monkeypatch):
    tmp = full["tmp"]
    keep = tmp / "cf"
    keep.mkdir(exist_ok=True)
    (keep / "previous.csv").write_text("kept\n", encoding="utf-8")
    monkeypatch.setattr(abandonment, "validate_sql", lambda con, d: [Check("forced failure", 1, 2)])
    assert abandonment.run_abandonment(full["clean_dir"], tmp / "rf.md", keep, {}, B=20, batch=10, tmp_dir=tmp / "t") is False
    assert sorted(p.name for p in keep.glob("*.csv")) == ["00_validations.csv", "previous.csv"]
    assert (keep / "previous.csv").read_text(encoding="utf-8") == "kept\n"
    assert "**Validation: FAILED**" in (tmp / "rf.md").read_text(encoding="utf-8")


REAL = config.PROCESSED_DIR / clean_mod.OUTPUT_NAME


@pytest.mark.skipif(not (REAL.exists() and any(REAL.rglob("*.parquet"))), reason="cleaned data not present")
def test_real_data_abandonment_sql_reconciles(tmp_path):
    """Real data: every SQL-level validation (incl. Day 4 / Day 5 / Day 6.1 reconciliation where those
    outputs exist) passes. The bootstrap runs in `python -m src.abandonment`."""
    con = abandonment.connect(REAL, tmp_path / "t")
    try:
        run_sql_files(con, SQL_DIR, abandonment.SQL_FILES)
        dirs = {"day4": config.REPORTS_DIR / "day04_kpis", "day5": config.REPORTS_DIR / "day05_funnel",
                "day6m": config.REPORTS_DIR / "day06_measurements"}
        failed = [c.name for c in abandonment.validate_sql(con, dirs) if not c.passed]
    finally:
        con.close()
    assert failed == []
