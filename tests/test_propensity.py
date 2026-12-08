"""
Tests for sql/17-18 and src/propensity.py.  SYNTHETIC data only (never project results).

Part A - hand-worked fixture: population, labels, splits and every feature of two carts derived by hand.
Part B - point-in-time: removing every event after a cart's scoring time changes none of its features, and
         adding events after it changes nothing (an event exactly AT the scoring time does count).
Part C - planted-signal fixture through Day 6 and the full Day 8 step: validations incl. Day 6 reconciliation,
         the model finds the planted signal (a misaligned feature/label join would not), reproducibility,
         stale outputs, failure path, report wording.
Part D - unit tests of the metric, threshold, calibration, frozen-map and decile helpers.

Part A fixture (UTC). Data end = 2020-01-31 12:00:00, so the last carts with a 14-day follow-up are at
2020-01-17 12:00:00. Products: p1-p4 category 10, p5-p9 category 20; brands p1 'a', p2 'b', p3 none, others 'c'.
  u1  S10 Oct 10 08:00 view p3, 08:05 purchase p3 (4.00)          -> before every window
      S13 Oct 18 12:59:59 view p4                                  -> session start 1 s before K's window
      S12 Oct 18 13:00:00 view p3, 13:01 cart p3, 13:02 purchase p3 (5.00)
                                                                   -> u1 x p3 bought within the hour: NOT scored
      S16 Oct 30 13:00 view p9
      S11 Nov 1 11:50 view p1, 11:55 view p5, 11:58 view p1, 12:00 CART p1 (10.00) = K, 12:10 cart p5,
          12:20 remove p5, 12:30 remove p1, 13:00:00 view p6 (= K's scoring time), 13:00:01 view p7 and remove p5
      S14 Nov 1 13:00:01 view p8;  S15 Nov 3 12:00 purchase p1      -> K positive (48 h after the cart)
  u2  views p1 Oct 18 12:59:59 and 13:00:00;  u3 purchases p1 Oct 25 (10.00) and Oct 26 (price 0)
  u4  cart p1 Nov 1 13:00:01 (train, negative)
  u5  cart p2 Nov 5 10:00, purchase 11:00:00 (exactly 1 h)        -> bought by the scoring time: NOT scored
  u6  cart p2 Nov 5 10:00, purchase 11:00:01 (1 h + 1 s)          -> scored, positive
  u7  cart p2 Nov 6 10:00, purchase Nov 20 10:00:00 (exactly 14 d) -> positive
  u8  cart p2 Nov 6 10:00, purchase Nov 20 10:00:01                -> negative
  u9  cart p2 + purchase in the same second (Nov 7)               -> scored, negative
  u10 purchase p2 Nov 7, cart p2 Nov 8                             -> scored, negative (earlier purchase ignored)
  u11 cart Oct 10 (history only) · u12 Nov 20 (gap) · u13 Nov 16 23:59:59 (train) · u14 Nov 17 00:00 (gap)
  u15 Dec 1 00:00 (validation) · u16 cart p3 Dec 17 23:59:59, purchase Dec 20 (validation, positive)
  u17 Dec 18 00:00 (gap) · u18 Jan 1 00:00 (test) · u19 Jan 17 12:00:00 (test) · u20 Jan 17 12:00:01 (censored)
  u21 S211 Nov 9 10:00 view p4; cart p4 Nov 10 10:00 WITHOUT a session (train, negative)
Totals: 21 first carts, 20 eligible, 2 bought within the hour, 18 scored, 4 positive.
Sets: history 1, train 10 (3 positive), gap 3, validation 2 (1 positive), test 2 (0 positive).
"""
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import average_precision_score, roc_auc_score

from src import abandonment, config, propensity
from src import clean as clean_mod
from src.clean import Check, _parquet_rel
from src.kpis import SQL_DIR, run_sql_files
from tests.test_funnel import _clean, sid

CAT = {**{p: 10 for p in range(1, 5)}, **{p: 20 for p in range(5, 10)}}
BRAND = {1: "a", 2: "b", 3: "", **{p: "c" for p in range(4, 10)}}
FILES = {"2019-10": "2019-Oct.csv", "2019-11": "2019-Nov.csv", "2019-12": "2019-Dec.csv", "2020-01": "2020-Jan.csv"}


def E(t, ev, p, price, u, s):
    session = "" if s is None else sid(s)
    return f"{t} UTC,{ev},{p},{CAT[p]},,{BRAND[p]},{price},{u},{session}"


EVENTS = [
    # u1
    ("2019-10-10 08:00:00", "view", 3, "5.00", 1, 110), ("2019-10-10 08:05:00", "purchase", 3, "4.00", 1, 110),
    ("2019-10-18 12:59:59", "view", 4, "6.00", 1, 113),
    ("2019-10-18 13:00:00", "view", 3, "5.00", 1, 112), ("2019-10-18 13:01:00", "cart", 3, "5.00", 1, 112),
    ("2019-10-18 13:02:00", "purchase", 3, "5.00", 1, 112),
    ("2019-10-30 13:00:00", "view", 9, "2.00", 1, 116),
    ("2019-11-01 11:50:00", "view", 1, "10.00", 1, 111), ("2019-11-01 11:55:00", "view", 5, "3.00", 1, 111),
    ("2019-11-01 11:58:00", "view", 1, "10.00", 1, 111), ("2019-11-01 12:00:00", "cart", 1, "10.00", 1, 111),
    ("2019-11-01 12:10:00", "cart", 5, "3.00", 1, 111), ("2019-11-01 12:20:00", "remove_from_cart", 5, "3.00", 1, 111),
    ("2019-11-01 12:30:00", "remove_from_cart", 1, "10.00", 1, 111), ("2019-11-01 13:00:00", "view", 6, "2.00", 1, 111),
    ("2019-11-01 13:00:01", "view", 7, "2.00", 1, 111), ("2019-11-01 13:00:01", "remove_from_cart", 5, "3.00", 1, 111),
    ("2019-11-01 13:00:01", "view", 8, "2.00", 1, 114),
    ("2019-11-03 12:00:00", "purchase", 1, "10.00", 1, 115),
    # other users touching p1
    ("2019-10-18 12:59:59", "view", 1, "10.00", 2, 21), ("2019-10-18 13:00:00", "view", 1, "10.00", 2, 21),
    ("2019-10-25 10:00:00", "purchase", 1, "10.00", 3, 31), ("2019-10-26 10:00:00", "purchase", 1, "0", 3, 31),
    ("2019-11-01 13:00:01", "cart", 1, "10.00", 4, 41),
    # 1-hour and 14-day boundaries, same-second and earlier purchases
    ("2019-11-05 10:00:00", "cart", 2, "8.00", 5, 51), ("2019-11-05 11:00:00", "purchase", 2, "8.00", 5, 51),
    ("2019-11-05 10:00:00", "cart", 2, "8.00", 6, 61), ("2019-11-05 11:00:01", "purchase", 2, "8.00", 6, 62),
    ("2019-11-06 10:00:00", "cart", 2, "8.00", 7, 71), ("2019-11-20 10:00:00", "purchase", 2, "8.00", 7, 72),
    ("2019-11-06 10:00:00", "cart", 2, "8.00", 8, 81), ("2019-11-20 10:00:01", "purchase", 2, "8.00", 8, 82),
    ("2019-11-07 10:00:00", "cart", 2, "8.00", 9, 91), ("2019-11-07 10:00:00", "purchase", 2, "8.00", 9, 91),
    ("2019-11-07 09:00:00", "purchase", 2, "8.00", 10, 101), ("2019-11-08 10:00:00", "cart", 2, "8.00", 10, 102),
    # split boundaries
    ("2019-10-10 10:00:00", "cart", 2, "8.00", 11, 111_1), ("2019-11-20 10:00:00", "cart", 2, "8.00", 12, 121),
    ("2019-11-16 23:59:59", "cart", 2, "8.00", 13, 131), ("2019-11-17 00:00:00", "cart", 2, "8.00", 14, 141),
    ("2019-12-01 00:00:00", "cart", 2, "8.00", 15, 151),
    ("2019-12-17 23:59:59", "cart", 3, "5.00", 16, 161), ("2019-12-20 10:00:00", "purchase", 3, "5.00", 16, 162),
    ("2019-12-18 00:00:00", "cart", 3, "5.00", 17, 171), ("2020-01-01 00:00:00", "cart", 3, "5.00", 18, 181),
    ("2020-01-17 12:00:00", "cart", 3, "5.00", 19, 191), ("2020-01-17 12:00:01", "cart", 3, "5.00", 20, 201),
    # cart without a session
    ("2019-11-09 10:00:00", "view", 4, "6.00", 21, 211), ("2019-11-10 10:00:00", "cart", 4, "6.00", 21, None),
    # data end
    ("2020-01-31 12:00:00", "view", 4, "6.00", 22, 221),
]


def _rows(events):
    rows = {f: [] for f in FILES.values()}
    for t, ev, p, price, u, s in events:
        rows[FILES[t[:7]]].append(E(t, ev, p, price, u, s))
    return rows


def _connect(clean_dir, tmp):
    return propensity.connect(clean_dir, tmp / "t")


@pytest.fixture(scope="module")
def sqlres(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("pmA")
    mp = pytest.MonkeyPatch()
    clean_dir = _clean(tmp, _rows(EVENTS), mp)
    mp.undo()
    con = _connect(clean_dir, tmp)
    run_sql_files(con, SQL_DIR, propensity.SQL_FILES)
    yield dict(con=con, tmp=tmp, clean_dir=clean_dir)
    con.close()


def df(con, name):
    return con.execute(f"SELECT * FROM q_{name}").df()


def feat(con, user, product):
    return df(con, "_pm_features").set_index(["user_id", "product_id"]).loc[(user, product)]


# ------------------------------------------------------------------ Part A: population, labels, splits, features

def test_all_sql_validations_pass(sqlres):
    checks = propensity.validate_sql(sqlres["con"], {})
    assert [c.name for c in checks if not c.passed] == []
    assert len(checks) >= 20


def test_population_and_labels(sqlres):
    p = df(sqlres["con"], "pm_population").iloc[0]
    assert (p.eligible_first_carts, p.bought_within_first_hour, p.scored_carts) == (20, 2, 18)
    assert (p.bought_later_within_window, p.not_bought_within_window, p.score_delay_s, p.window_days) == (4, 14, 3600, 14)
    pop = df(sqlres["con"], "_pm_population").set_index(["user_id", "product_id"])
    assert pop.loc[(1, 3), "bought_by_score"] and pop.loc[(5, 2), "bought_by_score"]           # 60 s and exactly 1 h
    assert not pop.loc[(6, 2), "bought_by_score"] and pop.loc[(6, 2), "label"]                  # 1 h + 1 s
    assert pop.loc[(7, 2), "label"] and not pop.loc[(8, 2), "label"]                            # 14 d vs 14 d + 1 s
    assert not pop.loc[(9, 2), "label"] and not pop.loc[(10, 2), "label"]                       # same second; earlier purchase
    assert (20, 3) not in pop.index                                                              # censored: never scored
    assert pop.loc[(1, 1), "label"] and pop.loc[(16, 3), "label"]


def test_splits(sqlres):
    s = df(sqlres["con"], "pm_split_summary").set_index("split")
    assert s.scored_carts.to_dict() == {"history only": 1, "train": 10, "validation": 2, "test": 2, "gap": 3}
    assert s.bought_later.to_dict() == {"history only": 0, "train": 3, "validation": 1, "test": 0, "gap": 0}
    c = df(sqlres["con"], "_pm_carts").set_index(["user_id", "product_id"])
    assert c.loc[(13, 2), "split"] == "train" and (14, 2) not in c.index                       # Nov 16 23:59:59 / Nov 17
    assert c.loc[(15, 2), "split"] == "validation" and c.loc[(16, 3), "split"] == "validation"
    assert (17, 3) not in c.index and c.loc[(18, 3), "split"] == "test" and c.loc[(19, 3), "split"] == "test"
    assert (11, 2) not in c.index and (12, 2) not in c.index and (1, 3) not in c.index         # history, gap, bought < 1 h
    assert str(c.loc[(1, 1), "score_utc"]) == "2019-11-01 13:00:00"
    assert str(c.loc[(1, 1), "window_start_utc"]) == "2019-10-18 13:00:00"


def test_features_of_the_rich_cart(sqlres):
    k = feat(sqlres["con"], 1, 1)
    expected = {"prod_views_14d": 3, "prod_carts_14d": 1, "prod_purchases_14d": 1, "removed_in_hour": 1,
                "user_removals_in_hour": 2, "sess_views": 4, "sess_carts": 2, "sess_distinct_viewed": 3, "sess_minutes": 70.0,
                "user_sessions_14d": 3, "user_purchasing_sessions_14d": 1, "user_revenue_14d": 5.0, "user_carts_14d": 3,
                "user_removals_14d": 2, "user_bought_14d": 1, "days_since_prev_session": 2.0, "cart_price": 10.0,
                "cart_price_valid": 1}
    assert {f: k[f] for f in expected} == expected
    assert (k.hour_block, k.weekday, k.category_id, k.brand, k.split, bool(k.label)) == ("12-15", "Friday", "10", "a", "train", True)


def test_features_of_a_cart_without_session(sqlres):
    k = feat(sqlres["con"], 21, 4)
    assert (k.sess_views, k.sess_carts, k.sess_distinct_viewed, k.sess_minutes) == (0, 0, 0, 0.0)
    assert k.days_since_prev_session == pytest.approx(25 / 24, abs=1e-12)                       # S211 started 25 h before s
    assert (k.user_sessions_14d, k.user_carts_14d, k.prod_views_14d, k.prod_carts_14d, k.removed_in_hour) == (1, 1, 1, 1, 0)
    assert pd.isna(k.session_key) and k.brand == "c"


def test_unknown_brand_and_capped_days(sqlres):
    k = feat(sqlres["con"], 19, 3)
    assert pd.isna(k.brand) and k.days_since_prev_session == 14.0 and k.user_sessions_14d == 1  # only its own session


def test_independent_recomputation_matches_and_detects_tampering(sqlres):
    con = sqlres["con"]
    feats = con.execute("SELECT * FROM q__pm_features ORDER BY split_order, cart_utc, user_id, product_id").df()
    assert [c.passed for c in propensity.verify_feature_sample(con, feats)] == [True]
    bad = feats.copy()
    bad.loc[bad.user_id == 1, "user_sessions_14d"] += 1
    res = propensity.verify_feature_sample(con, bad)
    assert not res[0].passed and "user_sessions_14d" in str(res[0].actual)


def test_freeing_runner_gives_identical_results(sqlres):
    con2 = _connect(sqlres["clean_dir"], sqlres["tmp"])
    try:
        propensity.run_sql_freeing(con2, SQL_DIR, propensity.SQL_FILES)
        order = "ORDER BY user_id, product_id"
        a = sqlres["con"].execute(f"SELECT * FROM q__pm_features {order}").df()
        b = con2.execute(f"SELECT * FROM q__pm_features {order}").df()
        left = {r[0] for r in con2.execute("SELECT table_name FROM duckdb_tables() WHERE temporary").fetchall()}
        assert [c.name for c in propensity.validate_sql(con2, {}) if not c.passed] == []
    finally:
        con2.close()
    pd.testing.assert_frame_equal(a, b)
    assert "q__pf_product_cum" not in left and "q__ab_pairs" not in left and "q__pm_features" in left


# ------------------------------------------------------------------ Part B: point-in-time (no temporal leakage)

FEATURE_COLS = propensity.LOG_FEATURES + propensity.BINARY_FEATURES + ["hour_block", "weekday", "category_id", "brand"]


def _features_with_events(clean_dir, tmp, cart_row: pd.DataFrame, events_sql: str) -> pd.Series:
    """Run sql/18 alone for one cart over a modified `events` view."""
    con = _connect(clean_dir, tmp)
    try:
        con.execute(f"CREATE OR REPLACE VIEW events AS {events_sql}")
        con.register("one_cart", cart_row)
        con.execute("CREATE TEMP TABLE q__pm_carts AS SELECT * FROM one_cart")
        run_sql_files(con, SQL_DIR, ["18_propensity_features.sql"])
        return con.execute("SELECT * FROM q__pm_features").df().iloc[0]
    finally:
        con.close()


def test_removing_all_future_events_changes_no_feature(sqlres):
    """For every model cart: features computed on the data cut at its scoring time = features on all data."""
    con, clean_dir, tmp = sqlres["con"], sqlres["clean_dir"], sqlres["tmp"]
    carts = df(con, "_pm_carts")
    full = df(con, "_pm_features").set_index(["user_id", "product_id"])
    src = _parquet_rel(clean_dir)
    assert len(carts) == 14
    for i in range(len(carts)):
        row = carts.iloc[[i]].reset_index(drop=True)
        s = row.score_utc.iloc[0]
        got = _features_with_events(clean_dir, tmp, row, f"SELECT * FROM {src} WHERE event_time <= TIMESTAMP '{s}'")
        want = full.loc[(row.user_id.iloc[0], row.product_id.iloc[0])]
        for c in FEATURE_COLS:
            assert (pd.isna(got[c]) and pd.isna(want[c])) or got[c] == want[c], (row.user_id.iloc[0], c, got[c], want[c])


def test_adding_future_events_changes_nothing_but_an_event_at_s_counts(sqlres):
    con, clean_dir, tmp = sqlres["con"], sqlres["clean_dir"], sqlres["tmp"]
    row = df(con, "_pm_carts").query("user_id == 1 and product_id == 1").reset_index(drop=True)
    want = df(con, "_pm_features").query("user_id == 1 and product_id == 1").iloc[0]
    src = _parquet_rel(clean_dir)
    base = f"(SELECT * FROM {src} WHERE user_id = 1 AND product_id = 1 AND event_type = 'cart')"

    def extra(ts, ev, **kw):
        sets = ", ".join([f"TIMESTAMP '{ts}' AS event_time", f"'{ev}' AS event_type"] + [f"{v} AS {k}" for k, v in kw.items()])
        return f"SELECT * REPLACE ({sets}) FROM {base}"
    future = [extra("2019-11-01 13:00:01", "view"), extra("2019-11-01 13:00:01", "cart"),
              extra("2019-11-01 13:00:01", "remove_from_cart"), extra("2019-11-01 13:00:01", "purchase"),
              extra("2019-11-01 13:30:00", "view", session_key="'1:new'", user_session="'new'"),
              extra("2019-11-01 13:00:01", "purchase", user_id=3, session_key="'3:x'")]
    got = _features_with_events(clean_dir, tmp, row, f"SELECT * FROM {src} UNION ALL BY NAME " + " UNION ALL BY NAME ".join(future))
    for c in FEATURE_COLS:
        assert (pd.isna(got[c]) and pd.isna(want[c])) or got[c] == want[c], c
    at_s = _features_with_events(clean_dir, tmp, row, f"SELECT * FROM {src} UNION ALL BY NAME "
                                 + extra("2019-11-01 13:00:00", "remove_from_cart"))
    assert at_s.user_removals_in_hour == want.user_removals_in_hour + 1 and at_s.user_removals_14d == want.user_removals_14d + 1


# ------------------------------------------------------------------ Part C: planted signal, full step

def _signal_rows(n_users=3000, seed=11):
    """Carts across Oct 1 - Jan 17. Planted signal: a cart removed within minutes is rarely bought later (5%),
    otherwise often (60%). 10% of carts are bought within the first hour (never scored)."""
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2019-10-01")
    rows = {f: [] for f in FILES.values()}
    n_sess = 0

    def emit(ts, ev, prod, u, s):
        cat, brand = 3000 + prod % 25, ("" if prod % 7 == 0 else f"b{prod % 23}")
        rows[FILES[ts.strftime("%Y-%m")]].append(
            f"{ts:%Y-%m-%d %H:%M:%S} UTC,{ev},{prod},{cat},,{brand},{(prod % 17) * 2 + 1.5:.2f},{u},{sid(s)}")

    for u in range(1, n_users + 1):
        for _ in range(int(rng.integers(1, 4))):
            prod = int(rng.integers(1, 80))
            t = start + pd.Timedelta(seconds=int(rng.integers(3600, 108 * 86400)))
            n_sess += 1
            emit(t - pd.Timedelta(seconds=60), "view", prod, u, n_sess)
            emit(t, "cart", prod, u, n_sess)
            removed = rng.random() < 0.4
            if removed:
                emit(t + pd.Timedelta(seconds=int(rng.integers(60, 1800))), "remove_from_cart", prod, u, n_sess)
            if rng.random() < 0.1:
                emit(t + pd.Timedelta(seconds=int(rng.integers(60, 3000))), "purchase", prod, u, n_sess)
            elif rng.random() < (0.05 if removed else 0.6):
                n_sess += 1
                emit(t + pd.Timedelta(seconds=int(rng.integers(7200, 5 * 86400))), "purchase", prod, u, n_sess)
    rows["2020-Jan.csv"].append(f"2020-01-31 12:00:00 UTC,view,1,3001,,b1,3.50,{n_users + 1},{sid(n_sess + 1)}")
    return rows


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("pmC")
    mp = pytest.MonkeyPatch()
    clean_dir = _clean(tmp, _signal_rows(), mp)
    mp.undo()
    assert abandonment.run_abandonment(clean_dir, tmp / "ab.md", tmp / "d6", {}, B=20, batch=10, tmp_dir=tmp / "t")
    dirs = {"day6": tmp / "d6"}
    ok = propensity.run_propensity(clean_dir, tmp / "r1.md", tmp / "c1", dirs, tmp_dir=tmp / "t", B=100, batch=25,
                                   model_path=tmp / "m1.pkl", work_dir=tmp / "w")
    return dict(ok=ok, tmp=tmp, clean_dir=clean_dir, dirs=dirs)


def _hashes(d: Path):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.glob("*.csv"))}


def test_full_step_passes_with_day6_reconciliation(full):
    v = pd.read_csv(full["tmp"] / "c1" / "00_validations.csv")
    assert full["ok"] is True, v[v.result != "PASS"].to_string()
    assert (v.result == "PASS").all() and len(v) >= 40
    assert {"Day 6: eligible first carts", "Day 6: scored carts = eligible - converted within 1 hour",
            "Day 6: positives = converted within 14 days - converted within 1 hour"} <= set(v.validation)
    assert any(n.startswith("features: independent pandas recomputation of 300 sampled rows") for n in v.validation)
    assert not (full["tmp"] / "w" / "pm_features.parquet").exists()                              # hand-over cleaned up


def test_model_finds_the_planted_signal(full):
    t = pd.read_csv(full["tmp"] / "c1" / "test_metrics.csv").set_index("metric")
    assert t.loc["pr_auc", "estimate"] > t.loc["base_rate", "estimate"] + 0.1
    assert t.loc["pr_auc_lift_over_base_rate", "ci_low"] > 1 and t.loc["roc_auc", "estimate"] > 0.7
    coef = pd.read_csv(full["tmp"] / "c1" / "lr_coefficients.csv").set_index("feature").coefficient
    # removal -> rarely bought; the effect is shared by the correlated removal features
    assert coef["flag__removed_in_hour"] < 0 and coef["log__user_removals_in_hour"] < 0 and coef["log__user_removals_14d"] < 0
    perm = pd.read_csv(full["tmp"] / "c1" / "permutation_importance.csv")
    top3 = set(perm[(perm.model == perm.model.iloc[0]) & (perm["rank"] <= 3)].feature)
    assert top3 & {"removed_in_hour", "user_removals_in_hour", "user_removals_14d"}


def test_outputs_and_rules(full):
    c = full["tmp"] / "c1"
    sel = pd.read_csv(c / "model_selection.csv")
    assert len(sel) == len(propensity.LR_C) + len(propensity.HGB_LEARNING_RATES) * len(propensity.HGB_LEAVES) * len(propensity.HGB_CHECKPOINTS)
    best = sel[sel.best_of_family].set_index("model").val_pr_auc
    expected = propensity.GB_NAME if best[propensity.GB_NAME] - best[propensity.LR_NAME] >= 0.01 else propensity.LR_NAME
    assert sel[sel.selected].model.tolist() == [expected]
    d = pd.read_csv(c / "test_deciles.csv")
    split = pd.read_csv(c / "pm_split_summary.csv").set_index("split")
    assert d.decile.tolist() == list(range(1, 11)) and d.carts.sum() == split.loc["test", "scored_carts"]
    assert d.bought_later.sum() == split.loc["test", "bought_later"] and abs(d.cumulative_share_of_bought_later_pct.iloc[-1] - 100) < 1e-9
    maps = pd.read_csv(c / "frozen_maps.csv")
    assert maps.groupby("family").train_carts.sum().tolist() == [split.loc["train", "scored_carts"]] * 2
    assert maps["rank"].max() == propensity.TOP_K
    cal = pd.read_csv(c / "calibration.csv").iloc[0]
    assert cal.validation_rows == split.loc["validation", "scored_carts"]
    assert (full["tmp"] / "m1.pkl").exists()


def test_report_wording_and_privacy(full):
    rep = (full["tmp"] / "r1.md").read_text(encoding="utf-8")
    assert "**Validation: PASSED**" in rep and "/home/" not in rep and "/tmp/" not in rep
    assert "Purchase propensity is not reminder persuadability" in rep and "Day 11 A/B plan" in rep
    assert "bootstrap B = 100, seed 20191001, batch 25" in rep and "reports/day08_findings.md" in rep


def test_full_step_reproducible_and_removes_stale_outputs(full):
    tmp = full["tmp"]
    (tmp / "c2").mkdir(exist_ok=True)
    stale = tmp / "c2" / "old_table.csv"
    stale.write_text("old\n", encoding="utf-8")
    assert propensity.run_propensity(full["clean_dir"], tmp / "r2.md", tmp / "c2", full["dirs"], tmp_dir=tmp / "t", B=100, batch=25,
                                     model_path=None, work_dir=tmp / "w")
    assert not stale.exists()
    assert _hashes(tmp / "c1") == _hashes(tmp / "c2")


def test_session_duration_diagnostics_are_read_only_and_reconcile(full):
    """src/day08_diagnostics.py: reproduces the published means and validation PR-AUC, never reads test labels,
    and changes no published Day 8 output."""
    from src import day08_diagnostics as dg
    tmp = full["tmp"]
    before = _hashes(tmp / "c1")
    assert dg.run(full["clean_dir"], tmp / "c1", tmp / "m1.pkl", tmp / "dg.md", tmp / "dg", tmp_dir=tmp / "t", work_dir=tmp / "w")
    assert _hashes(tmp / "c1") == before
    v = pd.read_csv(tmp / "dg" / "00_validations.csv")
    assert (v.result == "PASS").all() and len(v) == 6
    d = pd.read_csv(tmp / "dg" / "sess_minutes_distribution.csv").set_index("set")
    means = pd.read_csv(tmp / "c1" / "feature_means.csv").set_index("feature")
    assert d.loc["train", "mean"] == pytest.approx(means.loc["sess_minutes", "train_mean"], rel=1e-6)
    assert d.loc["validation", "mean"] == pytest.approx(means.loc["sess_minutes", "validation_mean"], rel=1e-6)
    assert (d["p50"] <= d["p99"]).all() and (d["p99"] <= d["max"]).all()
    rb = pd.read_csv(tmp / "dg" / "sess_minutes_label_rate_by_band.csv")
    assert set(rb.split) == {"train", "validation"}                                              # no test labels
    split = pd.read_csv(tmp / "c1" / "pm_split_summary.csv").set_index("split")
    assert rb.groupby("split").bought_later.sum().to_dict() == {s: split.loc[s, "bought_later"] for s in ["train", "validation"]}
    eff = pd.read_csv(tmp / "dg" / "sess_minutes_model_effect.csv")
    sel = pd.read_csv(tmp / "c1" / "model_selection.csv")
    assert eff.scenario.iloc[0] == "as published (validation)" and len(eff) == 5
    assert set(pd.read_csv(tmp / "dg" / "feature_drift_psi.csv").feature) == set(propensity.LOG_FEATURES)
    rep = (tmp / "dg.md").read_text(encoding="utf-8")
    assert "**Validation: PASSED**" in rep and "/home/" not in rep and "/tmp/" not in rep
    assert sel.selected.sum() == 1


def test_failed_validation_publishes_nothing(full, monkeypatch):
    tmp = full["tmp"]
    keep = tmp / "cf"
    keep.mkdir(exist_ok=True)
    (keep / "previous.csv").write_text("kept\n", encoding="utf-8")
    monkeypatch.setattr(propensity, "validate_sql", lambda con, d: [Check("forced failure", 1, 2)])
    assert propensity.run_propensity(full["clean_dir"], tmp / "rf.md", keep, {}, tmp_dir=tmp / "t", B=10, batch=5,
                                     model_path=tmp / "mf.pkl", work_dir=tmp / "w") is False
    assert sorted(p.name for p in keep.glob("*.csv")) == ["00_validations.csv", "previous.csv"]
    assert not (tmp / "mf.pkl").exists()
    assert "**Validation: FAILED**" in (tmp / "rf.md").read_text(encoding="utf-8")


def test_reconciliation_detects_day6_mismatch(sqlres, tmp_path):
    d6 = tmp_path / "d6"
    d6.mkdir()
    (d6 / "ab_summary.csv").write_text("eligible,converted_within_window\n20,7\n", encoding="utf-8")
    (d6 / "ab_conversion_timing.csv").write_text("within_1_hour\n2\n", encoding="utf-8")
    res = {c.name: c.passed for c in propensity.validate_sql(sqlres["con"], {"day6": d6})}
    assert res["Day 6: eligible first carts"] is True
    assert res["Day 6: positives = converted within 14 days - converted within 1 hour"] is False


def test_missing_data_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError, match="run `python -m src.clean` first"):
        propensity.run_propensity(tmp_path / "nothing", tmp_path / "r.md", tmp_path / "c", {}, tmp_dir=tmp_path / "t",
                                  work_dir=tmp_path / "w")


# ------------------------------------------------------------------ Part D: helpers

def test_rank_metrics_equal_scikit_learn_with_ties_and_weights():
    rng = np.random.default_rng(3)
    n = 2000
    score = np.round(rng.random(n), 2)                     # many ties
    y = (rng.random(n) < 0.2 + 0.5 * score).astype(int)
    W = rng.integers(0, 4, size=(n, 3)).astype(np.float32)
    ap, auc = propensity.rank_metrics(score, y, W)
    for j in range(3):
        assert ap[j] == pytest.approx(average_precision_score(y, score, sample_weight=W[:, j]), abs=1e-10)
        assert auc[j] == pytest.approx(roc_auc_score(y, score, sample_weight=W[:, j]), abs=1e-10)
    ap1, auc1 = propensity.rank_metrics(score, y)
    assert ap1[0] == pytest.approx(average_precision_score(y, score), abs=1e-12)


def test_threshold_metrics_and_f1_threshold():
    q = np.array([0.9, 0.8, 0.8, 0.4, 0.3, 0.1])
    y = np.array([1, 1, 0, 1, 0, 0])
    t = propensity.f1_max_threshold(q, y)
    # flag >= 0.9: P 1, R 1/3 -> F1 .5; >= 0.8: P 2/3, R 2/3 -> .667; >= 0.4: P 3/4, R 1 -> .857 (max)
    assert t["threshold"] == 0.4 and t["f1"] == pytest.approx(6 / 7) and t["flagged_share"] == pytest.approx(4 / 6)
    m = propensity.threshold_metrics(q, y, q >= 0.4)
    assert m["precision"][0] == pytest.approx(0.75) and m["recall"][0] == 1.0 and m["base_rate"][0] == 0.5
    assert m["brier"][0] == pytest.approx(np.mean((q - y) ** 2))


def test_calibration_decision():
    rng = np.random.default_rng(5)
    p_true = rng.uniform(0.02, 0.6, 20000)
    y = (rng.random(20000) < p_true).astype(float)
    info, cal = propensity.calibration_decision(np.clip(p_true + 0.3, 0, 1), y)       # badly over-predicted
    assert info["isotonic_adopted"] and cal is not None
    assert info["brier_isotonic_cross_fitted"] < info["brier_uncalibrated"]
    info2, cal2 = propensity.calibration_decision(p_true, y)                         # already calibrated
    assert not info2["isotonic_adopted"] and cal2 is None


def test_frozen_maps_and_mapping():
    cats = [str(1000 + i) for i in range(25) for _ in range(30 - i)] + ["1002"] * 1      # 25 categories
    train = pd.DataFrame({"category_id": cats, "brand": (["x", "y", None] * len(cats))[:len(cats)]})
    m = propensity.fit_frozen_maps(train)
    c = m[m.family == "category"]
    assert c["rank"].notna().sum() == 20 and c.train_carts.sum() == len(train)
    assert c.iloc[0].level == "1000" and c.iloc[1].level == "1001" and c.iloc[2].level == "1002"  # 30, 29, 28 + 1 = 29: tie -> id
    assert c[c.level == "other"].train_carts.iloc[0] == sum(30 - i for i in range(20, 25))
    b = m[m.family == "brand"].set_index("level").train_carts
    assert b["unknown"] == train.brand.isna().sum() and b["other"] == 0
    new = pd.DataFrame({"category_id": ["1000", "9999"], "brand": ["x", "zzz"], "hour_block": ["00-03", "20-23"],
                        "weekday": ["Monday", "Sunday"], **{f: [1.0, 2.0] for f in propensity.LOG_FEATURES + propensity.BINARY_FEATURES}})
    out = propensity.apply_maps(new, m)
    assert out.category_group.tolist() == ["1000", "other"] and out.brand_group.tolist() == ["x", "other"]
    assert not out[propensity.CATEGORICAL].isna().any().any()


def test_decile_table_sums_and_order():
    rng = np.random.default_rng(9)
    n = 103
    te = pd.DataFrame({"product_id": np.arange(n), "user_id": np.arange(n) % 7, "cart_utc": pd.Timestamp("2020-01-02"),
                       "label": rng.integers(0, 2, n), "cart_price": np.round(rng.uniform(0, 50, n), 2)})
    q = rng.random(n)
    d = propensity.decile_table(q, te)
    assert d.carts.sum() == n and d.bought_later.sum() == te.label.sum() and d.carts.tolist() == [11, 10, 10, 11, 10, 10, 11, 10, 10, 10]
    assert round(d.value_at_cart_price.sum(), 2) == round(te.cart_price.sum(), 2)
    assert (d.min_score.to_numpy()[:-1] >= d.max_score.to_numpy()[1:]).all()                   # decile 1 = highest scores


REAL = config.PROCESSED_DIR / clean_mod.OUTPUT_NAME


@pytest.mark.skipif(not (REAL.exists() and any(REAL.rglob("*.parquet"))), reason="cleaned data not present")
def test_real_data_propensity_sql_reconciles(tmp_path):
    """Real data: population, labels, split and feature validations (incl. Day 6 reconciliation) pass.
    The models run in `python -m src.propensity`."""
    con = propensity.connect(REAL, tmp_path / "t")
    try:
        propensity.run_sql_freeing(con, SQL_DIR, propensity.SQL_FILES)
        failed = [c.name for c in propensity.validate_sql(con, {"day6": config.REPORTS_DIR / "day06_abandonment"}) if not c.passed]
    finally:
        con.close()
    assert failed == []
