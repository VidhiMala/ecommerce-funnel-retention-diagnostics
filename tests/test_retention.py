"""
Tests for sql/12-16 and src/retention.py.  SYNTHETIC data only (never project results).

Part A - hand-worked fixture (SQL logic; every expected value derived by hand below).
Part B - medium random fixture run through Day 4 KPIs and Day 5 funnel first, so the cross-phase
         reconciliation checks run for real; then the full step, reproducibility, failure path.

Part A fixture (UTC; last event 2020-01-31 12:00:00 -> last data day Jan 31). Valid purchases:
  u1  Oct 5 (s11, 10.00), Oct 20 (s12, 5.00), Nov 3 (s13, 2.00), Jan 10 (s14, 3.00)  F=4  M=20  R=21 d
  u2  Oct 7 (s21, 20.00)                                                              F=1  M=20  R=116 d
  u3  Nov 1 10:00 + 10:05 in s31 (8.00 + 4.00), Dec 15 (s32, 6.00)                   F=2  M=18  R=47 d
  u4  Dec 1 10:00:00 in TWO sessions s41 (1.00) and s42 (2.00): same second          F=2  M=3   R=61 d
  u5  Jan 30 (s51, 50.00)                                                             F=1  M=50  R=1 d
  u6  one purchase at price 0 (Oct 9)                                                 -> NOT a buyer
  u7  views only (incl. the last event)                                               -> NOT a buyer
  u8  Oct 2 10:00 (s81, 7.00), Oct 9 10:00 (s82, 7.00): second exactly 7 days later   F=2  M=14  R=114 d
  u9  Oct 3 10:00 (s91, 3.00), Oct 10 10:00:01 (s92, 3.00): 7 days + 1 s              F=2  M=6   R=113 d
  u10 Nov 10 (s101), Nov 20 (s102), Dec 20 (s103), 1.00 each                          F=3  M=3   R=42 d
8 buyers, 17 purchasing sessions, revenue 134.00.
Tie-safe scores, N = 8: score = 1 + min(4, 5 * (rank - 1) // 7)
  R (oldest first): u2 1, u8 1, u9 2, u4 3, u3 3, u10 4, u1 5, u5 5
  M (lowest first): u4 = u10 = 3.00 -> both 1 (tie); u9 2; u8 3; u3 3; u1 = u2 = 20.00 -> both 4 (tie); u5 5
Segments: Champions u1 | Loyal u10 (F3 R4 but M1) | Potential Loyal u3, u4 | Recent One-time u5 |
          At Risk u8, u9 | Lost u2.
"""
import hashlib
from pathlib import Path

import pandas as pd
import pytest

from src import config, funnel, kpis, retention
from src import clean as clean_mod
from src.clean import Check
from src.kpis import SQL_DIR, run_sql_files
from tests.test_funnel import _clean, sid


def E(t, ev, p, cat, price, u, s):
    return f"{t} UTC,{ev},{p},{cat},,b{p % 3},{price},{u},{sid(s)}"


ROWS = {
    "2019-Oct.csv": [
        E("2019-10-05 10:00:00", "purchase", 1, 10, "10.00", 1, 11),
        E("2019-10-20 10:00:00", "purchase", 2, 10, "5.00", 1, 12),
        E("2019-10-07 10:00:00", "purchase", 3, 10, "20.00", 2, 21),
        E("2019-10-09 10:00:00", "purchase", 4, 10, "0", 6, 61),
        E("2019-10-02 10:00:00", "purchase", 5, 10, "7.00", 8, 81),
        E("2019-10-09 10:00:00", "purchase", 5, 10, "7.00", 8, 82),
        E("2019-10-03 10:00:00", "purchase", 6, 10, "3.00", 9, 91),
        E("2019-10-10 10:00:01", "purchase", 6, 10, "3.00", 9, 92),
    ],
    "2019-Nov.csv": [
        E("2019-11-03 10:00:00", "purchase", 7, 10, "2.00", 1, 13),
        E("2019-11-01 10:00:00", "purchase", 8, 10, "8.00", 3, 31),
        E("2019-11-01 10:05:00", "purchase", 9, 10, "4.00", 3, 31),
        E("2019-11-10 10:00:00", "purchase", 10, 10, "1.00", 10, 101),
        E("2019-11-20 10:00:00", "purchase", 10, 10, "1.00", 10, 102),
    ],
    "2019-Dec.csv": [
        E("2019-12-15 10:00:00", "purchase", 11, 10, "6.00", 3, 32),
        E("2019-12-01 10:00:00", "purchase", 12, 10, "1.00", 4, 41),
        E("2019-12-01 10:00:00", "purchase", 13, 10, "2.00", 4, 42),
        E("2019-12-20 10:00:00", "purchase", 10, 10, "1.00", 10, 103),
    ],
    "2020-Jan.csv": [
        E("2020-01-10 10:00:00", "purchase", 14, 10, "3.00", 1, 14),
        E("2020-01-30 10:00:00", "purchase", 15, 20, "50.00", 5, 51),
        E("2020-01-31 12:00:00", "view", 15, 20, "50.00", 7, 71),
    ],
}


@pytest.fixture(scope="module")
def sqlres(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("rtA")
    mp = pytest.MonkeyPatch()
    clean_dir = _clean(tmp, ROWS, mp)
    mp.undo()
    con = retention.connect(clean_dir, tmp / "t")
    run_sql_files(con, SQL_DIR, retention.SQL_FILES)
    yield dict(con=con, tmp=tmp, clean_dir=clean_dir)
    con.close()


def df(con, name):
    return con.execute(f"SELECT * FROM q_{name}").df()


def one(con, name):
    return df(con, name).iloc[0]


# ------------------------------------------------------------------ Part A: SQL logic

def test_all_sql_validations_pass(sqlres):
    checks = retention.validate_sql(sqlres["con"], {})
    assert [c.name for c in checks if not c.passed] == []
    assert len(checks) >= 30


def test_rfm_base(sqlres):
    b = df(sqlres["con"], "_rfm_base").set_index("user_id").sort_index()
    assert list(b.index) == [1, 2, 3, 4, 5, 8, 9, 10]                       # u6 (price 0) and u7 (views) are not buyers
    assert b.frequency.to_dict() == {1: 4, 2: 1, 3: 2, 4: 2, 5: 1, 8: 2, 9: 2, 10: 3}
    assert b.recency_days.to_dict() == {1: 21, 2: 116, 3: 47, 4: 61, 5: 1, 8: 114, 9: 113, 10: 42}
    assert {k: float(v) for k, v in b.monetary.items()} == {1: 20, 2: 20, 3: 18, 4: 3, 5: 50, 8: 14, 9: 6, 10: 3}
    s = one(sqlres["con"], "rfm_base_summary")
    assert (s.buyers, s.purchasing_sessions, float(s.revenue)) == (8, 17, 134.0)


def test_tie_safe_scores_and_segments(sqlres):
    s = df(sqlres["con"], "_rfm_scored").set_index("user_id").sort_index()
    assert s.r_score.to_dict() == {1: 5, 2: 1, 3: 3, 4: 3, 5: 5, 8: 1, 9: 2, 10: 4}
    assert s.m_score.to_dict() == {1: 4, 2: 4, 3: 3, 4: 1, 5: 5, 8: 3, 9: 2, 10: 1}   # ties share a score
    assert s.f_score.to_dict() == {1: 4, 2: 1, 3: 2, 4: 2, 5: 1, 8: 2, 9: 2, 10: 3}
    assert s.segment.to_dict() == {1: "Champions", 2: "Lost", 3: "Potential Loyal", 4: "Potential Loyal",
                                   5: "Recent One-time", 8: "At Risk", 9: "At Risk", 10: "Loyal"}
    seg = df(sqlres["con"], "rfm_segments").set_index("segment")
    assert list(seg.index) == retention.SEGMENTS
    assert seg.buyers.to_dict() == {"Champions": 1, "Loyal": 1, "Potential Loyal": 2, "Recent One-time": 1, "At Risk": 2, "Lost": 1}
    assert {k: float(v) for k, v in seg.revenue.items()} == {"Champions": 20, "Loyal": 3, "Potential Loyal": 21,
                                                             "Recent One-time": 50, "At Risk": 20, "Lost": 20}


def test_python_scoring_matches_and_is_tie_safe():
    v = pd.Series([5, 5, 5, 1, 9, 9, 3, 7, 7, 7])
    sc = retention.tie_safe_quintile(v, ascending=True)
    assert sc.groupby(v).nunique().max() == 1                                # identical values -> identical score
    assert sc[v.sort_values().index].is_monotonic_increasing
    assert retention.tie_safe_quintile(pd.Series([4.0]), ascending=True).tolist() == [1]
    assert retention.tie_safe_quintile(pd.Series([2, 2, 2]), ascending=False).tolist() == [1, 1, 1]


def test_cohorts_and_retention(sqlres):
    con = sqlres["con"]
    sz = df(con, "cohort_sizes").set_index("cohort_month")
    assert sz.cohort_buyers.to_dict() == {"2019-10": 4, "2019-11": 2, "2019-12": 1, "2020-01": 1}
    assert sz.months_observed_after_first.to_dict() == {"2019-10": 3, "2019-11": 2, "2019-12": 1, "2020-01": 0}
    r = df(con, "cohort_retention")
    cells = {(x.cohort_month, x.month_offset): x.retained_buyers for x in r.itertuples()}
    assert cells == {("2019-10", 0): 4, ("2019-10", 1): 1, ("2019-10", 2): 0, ("2019-10", 3): 1,
                     ("2019-11", 0): 2, ("2019-11", 1): 2, ("2019-11", 2): 0,
                     ("2019-12", 0): 1, ("2019-12", 1): 0, ("2020-01", 0): 1}        # a triangle (right-censoring)
    a = df(con, "cohort_active_buyers_by_month").set_index("calendar_month")
    assert a.active_buyers.to_dict() == {"2019-10": 4, "2019-11": 3, "2019-12": 3, "2020-01": 2}
    assert a.new_buyers.to_dict() == {"2019-10": 4, "2019-11": 2, "2019-12": 1, "2020-01": 1}


def test_repeat_purchase(sqlres):
    con = sqlres["con"]
    s = one(con, "repeat_summary")
    assert (s.buyers_with_purchasing_session, s.buyers_with_2plus_occasions, s.repeated_by_data_end,
            s.second_occasion_same_second_only) == (8, 6, 5, 1)                       # u4: same second, not a repeat
    g = df(con, "repeat_window_grid").set_index("window_days")
    assert g.eligible_buyers.to_dict() == {7: 7, 14: 7, 30: 7, 60: 7}               # u5 (Jan 30) censored
    assert g.repeated_within.to_dict() == {7: 1, 14: 3, 30: 4, 60: 5}                # u8 at exactly 7 d counts; u9 at 7 d + 1 s doesn't
    assert g.censored_not_counted.to_dict() == {7: 1, 14: 1, 30: 1, 60: 1}
    rep = con.execute("SELECT user_id, delay_s FROM q__rt_repeat WHERE delay_s IS NOT NULL ORDER BY 1").fetchall()
    assert dict(rep) == {1: 15 * 86400, 3: 44 * 86400, 8: 7 * 86400, 9: 7 * 86400 + 1, 10: 10 * 86400}


def test_profiles(sqlres):
    con = sqlres["con"]
    p = df(con, "segment_profiles").set_index("segment")
    assert p.purchasing_sessions.sum() == 17 and float(p.revenue.sum()) == 134.0
    assert float(p.loc["Champions", "aov_proxy"]) == 5.0                             # 20.00 / 4 sessions
    assert p.loc["Potential Loyal", "valid_purchase_events"] == 5                    # u3: 3 rows, u4: 2 rows
    t = df(con, "segment_top_categories")
    rec = t[t.segment == "Recent One-time"].iloc[0]
    assert (rec.category_id, float(rec.revenue), rec.share_of_segment_revenue_pct) == ("20", 50.0, 100.0)
    mix = df(con, "segment_price_band_mix")
    assert abs(mix.groupby("segment").share_of_segment_revenue_pct.sum() - 100).max() < 1e-3


def test_reconciliation_detects_mismatch(sqlres, tmp_path):
    d4 = tmp_path / "d4"
    d4.mkdir()
    (d4 / "kpi_overview.csv").write_text("buyers,purchasing_sessions,est_revenue\n8,17,134.01\n", encoding="utf-8")
    res = {c.name: c.passed for c in retention.validate_sql(sqlres["con"], {"day4": d4})}
    assert res["Day 4: buyers"] and res["Day 4: purchasing sessions (A2)"]
    assert res["Day 4: estimated revenue (A1) = segment revenue total"] is False


def test_validate_scores_detects_mismatch():
    scored = pd.DataFrame({"recency_days": [1, 2], "frequency": [1, 1], "monetary_cents": [100, 200],
                           "r_score": [5, 1], "f_score": [1, 1], "m_score": [1, 1], "segment": ["Recent One-time", "Lost"]})
    res = {c.name: c.actual for c in retention.validate_scores(scored)}
    assert res["scores: SQL R / F / M scores = independent Python recomputation (pandas rank)"] == 1   # M of 2nd should be 5


def test_missing_data_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError, match="run `python -m src.clean` first"):
        retention.run_retention(tmp_path / "nothing", tmp_path / "r.md", tmp_path / "c", {}, tmp_dir=tmp_path / "t")


# ------------------------------------------------------------------ Part B: full pipeline

@pytest.fixture(scope="module")
def full(tmp_path_factory):
    from tests.test_abandonment import _random_rows
    tmp = tmp_path_factory.mktemp("rtB")
    mp = pytest.MonkeyPatch()
    clean_dir = _clean(tmp, _random_rows(), mp)
    mp.undo()
    assert kpis.run_kpis(clean_dir, tmp / "k.md", tmp / "d4", None)
    assert funnel.run_funnel(clean_dir, tmp / "f.md", tmp / "d5", day4_dir=tmp / "d4", B=20, batch=10, work_dir=tmp / "w")
    dirs = {"day4": tmp / "d4", "day5": tmp / "d5"}
    ok = retention.run_retention(clean_dir, tmp / "r1.md", tmp / "c1", dirs, tmp_dir=tmp / "t")
    return dict(ok=ok, tmp=tmp, clean_dir=clean_dir, dirs=dirs)


def _hashes(d: Path):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.glob("*.csv"))}


def test_full_pipeline_passes_with_reconciliation(full):
    v = pd.read_csv(full["tmp"] / "c1" / "00_validations.csv")
    assert full["ok"] is True, v[v.result != "PASS"].to_string()
    assert {"Day 4: buyers", "Day 4: purchasing sessions (A2)", "Day 4: estimated revenue (A1) = segment revenue total",
            "Day 4: monthly buyers = active buyers by month", "Day 5: products per price band identical",
            "scores: SQL R / F / M scores = independent Python recomputation (pandas rank)",
            "segments: SQL segment = independent Python rule evaluation"} <= set(v.validation)


def test_full_report(full):
    rep = (full["tmp"] / "r1.md").read_text(encoding="utf-8")
    assert "**Validation: PASSED**" in rep and "/home/" not in rep and "first-observed" in rep.lower()
    seg = pd.read_csv(full["tmp"] / "c1" / "rfm_segments.csv")
    assert list(seg.segment) == retention.SEGMENTS and (seg.buyers > 0).all()
    k = pd.read_csv(full["tmp"] / "d4" / "kpi_overview.csv").iloc[0]
    assert seg.buyers.sum() == k.buyers and abs(seg.revenue.sum() - k.est_revenue) < 0.005
    rates = pd.read_csv(full["tmp"] / "c1" / "rates_with_ci.csv")
    assert {"retention", "repeat"} == set(rates.group)
    comps = pd.read_csv(full["tmp"] / "c1" / "comparisons.csv")
    assert len(comps) == 2 and comps.family.eq("cohort:month1_retention").all()


def test_full_pipeline_reproducible(full):
    tmp = full["tmp"]
    assert retention.run_retention(full["clean_dir"], tmp / "r2.md", tmp / "c2", full["dirs"], tmp_dir=tmp / "t")
    assert _hashes(tmp / "c1") == _hashes(tmp / "c2")


def test_successful_run_removes_stale_outputs(full):
    tmp = full["tmp"]
    (tmp / "c3").mkdir(exist_ok=True)
    stale = tmp / "c3" / "old_table.csv"
    stale.write_text("old\n", encoding="utf-8")
    assert retention.run_retention(full["clean_dir"], tmp / "r3.md", tmp / "c3", {}, tmp_dir=tmp / "t")
    assert not stale.exists() and (tmp / "c3" / "rfm_segments.csv").exists()


def test_failed_validation_publishes_nothing(full, monkeypatch):
    tmp = full["tmp"]
    keep = tmp / "cf"
    keep.mkdir(exist_ok=True)
    (keep / "previous.csv").write_text("kept\n", encoding="utf-8")
    monkeypatch.setattr(retention, "validate_sql", lambda con, d: [Check("forced failure", 1, 2)])
    assert retention.run_retention(full["clean_dir"], tmp / "rf.md", keep, {}, tmp_dir=tmp / "t") is False
    assert sorted(p.name for p in keep.glob("*.csv")) == ["00_validations.csv", "previous.csv"]
    assert "**Validation: FAILED**" in (tmp / "rf.md").read_text(encoding="utf-8")


REAL = config.PROCESSED_DIR / clean_mod.OUTPUT_NAME


@pytest.mark.skipif(not (REAL.exists() and any(REAL.rglob("*.parquet"))), reason="cleaned data not present")
def test_real_data_retention_sql_reconciles(tmp_path):
    """Real data: every SQL-level validation (incl. Day 4 / Day 5 reconciliation) passes."""
    con = retention.connect(REAL, tmp_path / "t")
    try:
        run_sql_files(con, SQL_DIR, retention.SQL_FILES)
        dirs = {"day4": config.REPORTS_DIR / "day04_kpis", "day5": config.REPORTS_DIR / "day05_funnel"}
        failed = [c.name for c in retention.validate_sql(con, dirs) if not c.passed]
    finally:
        con.close()
    assert failed == []
