"""
Tests for src/day06_measure.py + sql/m06_measurements.sql.  SYNTHETIC data only.

Hand-worked fixture (UTC; data ends 2020-01-31 23:00:00):
  u1  purchase p1 Oct 1 09:00, then cart p1 Oct 2       -> NOT converted (earlier purchase never counts)
  u2  cart p2 Oct 3 10:00; purchase same second; purchases Oct 5 and Oct 7
                                                        -> converted by the Oct 5 purchase (delay 48 h)
  u3  cart p3 Oct 6 10:00; purchase of p4 at 11:00      -> product: not converted; user level: 1 h
  u4  carts p5 Oct 7 and Oct 8; purchase p5 Oct 10      -> unit A delays 72 h and 48 h; unit B 72 h
  u5  cart p6 Jan 31 22:30                              -> 30 min of follow-up: eligible for no window
  u6  session: cart p7 10:00, cart 10:01, removal x2 10:02, cart 10:03, removal x1 10:04, removal x3 10:05
                                                        -> copies = carts, copies = carts, no cart since previous
  u7  removal p8 Oct 1 00:05 with no cart               -> removal without any earlier cart (first 7 days)
  u8  cart p9 Oct 15 10:00, removal 10:05, purchase Oct 16 10:00
                                                        -> converted after removal (delay exactly 24 h)
  u9  p10 viewed at 10.00 (Nov 1) then 12.00 (Nov 5, Dec 10, Jan 31) -> one +20% price change
  u10 cart p11 Oct 20 10:00 + purchase in the same second only -> NOT converted, reported as same-second
"""
import hashlib
from pathlib import Path

import pandas as pd
import pytest

from src import day06_measure
from src.clean import Check
from tests.test_funnel import _clean, sid

E = lambda t, ev, p, price, u, s: f"{t} UTC,{ev},{p},1,,b,{price},{u},{sid(s) if s else ''}"  # noqa: E731

ROWS = {
    "2019-Oct.csv": [
        E("2019-10-01 09:00:00", "purchase", 1, "5.00", 1, 101),
        E("2019-10-02 10:00:00", "cart", 1, "5.00", 1, 102),
        E("2019-10-03 10:00:00", "cart", 2, "4.00", 2, 201),
        E("2019-10-03 10:00:00", "purchase", 2, "4.00", 2, 201),
        E("2019-10-05 10:00:00", "purchase", 2, "4.00", 2, 202),
        E("2019-10-07 10:00:00", "purchase", 2, "4.00", 2, 203),
        E("2019-10-06 10:00:00", "cart", 3, "3.00", 3, 301),
        E("2019-10-06 11:00:00", "purchase", 4, "6.00", 3, 301),
        E("2019-10-07 10:00:00", "cart", 5, "2.00", 4, 401),
        E("2019-10-08 10:00:00", "cart", 5, "2.00", 4, 402),
        E("2019-10-10 10:00:00", "purchase", 5, "2.00", 4, 403),
        E("2019-10-12 10:00:00", "cart", 7, "7.00", 6, 601),
        E("2019-10-12 10:01:00", "cart", 7, "7.00", 6, 601),
        E("2019-10-12 10:02:00", "remove_from_cart", 7, "7.00", 6, 601),
        E("2019-10-12 10:02:00", "remove_from_cart", 7, "7.00", 6, 601),     # merged: 2 copies
        E("2019-10-12 10:03:00", "cart", 7, "7.00", 6, 601),
        E("2019-10-12 10:04:00", "remove_from_cart", 7, "7.00", 6, 601),
        E("2019-10-12 10:05:00", "remove_from_cart", 7, "7.00", 6, 601),
        E("2019-10-12 10:05:00", "remove_from_cart", 7, "7.00", 6, 601),
        E("2019-10-12 10:05:00", "remove_from_cart", 7, "7.00", 6, 601),     # merged: 3 copies
        E("2019-10-01 00:05:00", "remove_from_cart", 8, "8.00", 7, 701),
        E("2019-10-15 10:00:00", "cart", 9, "9.00", 8, 801),
        E("2019-10-15 10:05:00", "remove_from_cart", 9, "9.00", 8, 801),
        E("2019-10-20 10:00:00", "cart", 11, "1.50", 10, 1001),
        E("2019-10-20 10:00:00", "purchase", 11, "1.50", 10, 1001),
    ],
    "2019-Nov.csv": [
        E("2019-11-01 10:00:00", "view", 10, "10.00", 9, 901),
        E("2019-11-05 10:00:00", "view", 10, "12.00", 9, 902),
    ],
    "2019-Dec.csv": [E("2019-12-10 10:00:00", "view", 10, "12.00", 9, 903)],
    "2020-Jan.csv": [
        E("2020-01-31 22:30:00", "cart", 6, "3.50", 5, 501),
        E("2020-01-31 23:00:00", "view", 10, "12.00", 9, 904),
    ],
}
ROWS["2019-Oct.csv"].append(E("2019-10-16 10:00:00", "purchase", 9, "9.00", 8, 802))


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("m6")
    mp = pytest.MonkeyPatch()
    clean_dir = _clean(tmp, ROWS, mp)
    mp.undo()
    ok = day06_measure.run_measurements(clean_dir, tmp / "r.md", tmp / "c", {}, tmp_dir=tmp / "t")
    read = lambda n: pd.read_csv(tmp / "c" / f"{n}.csv")  # noqa: E731
    return dict(ok=ok, tmp=tmp, clean_dir=clean_dir, read=read)


def test_passes_and_report(run):
    assert run["ok"] is True
    rep = (run["tmp"] / "r.md").read_text(encoding="utf-8")
    assert "**Validation: PASSED**" in rep and "No threshold has been chosen" in rep and "/home/" not in rep


def test_earlier_and_same_second_purchases_never_convert(run):
    s = run["read"]("m1_summary").set_index("unit")
    a = s.loc["cart events (unit A)"]
    assert (a.carts, a.converted_by_data_end) == (11, 4)                    # u2, u4 x2, u8
    assert a.with_earlier_purchase_not_counted == 1                          # u1
    assert a.only_same_second_purchase_not_counted == 1                      # u10
    b = s.loc["first cart per user x product (unit B)"]
    assert (b.carts, b.converted_by_data_end) == (8, 3)


def test_matching_details(run):
    con = day06_measure.connect(run["clean_dir"], run["tmp"] / "t2")
    try:
        from src.kpis import SQL_DIR, run_sql_files
        run_sql_files(con, SQL_DIR, day06_measure.SQL_FILES)
        o = con.execute("SELECT user_id, product_id, cart_utc, next_purchase_utc, delay_s FROM q__cart_outcomes").df()
    finally:
        con.close()
    by = {(r.user_id, str(r.cart_utc)): r for r in o.itertuples()}
    assert pd.isna(by[(1, "2019-10-02 10:00:00")].next_purchase_utc)        # earlier purchase ignored
    assert by[(2, "2019-10-03 10:00:00")].delay_s == 48 * 3600              # earliest LATER purchase (not Oct 7)
    assert pd.isna(by[(3, "2019-10-06 10:00:00")].next_purchase_utc)        # other product ignored
    assert by[(4, "2019-10-07 10:00:00")].delay_s == 72 * 3600 and by[(4, "2019-10-08 10:00:00")].delay_s == 48 * 3600
    assert by[(8, "2019-10-15 10:00:00")].delay_s == 24 * 3600
    assert pd.isna(by[(10, "2019-10-20 10:00:00")].next_purchase_utc)       # same second ignored


def test_censoring_grid(run):
    g = run["read"]("m1_delay_grid_cart_events").set_index("window_label")
    assert g.loc["1 hour", "eligible_carts"] == 10                           # u5 has only 30 min of follow-up
    assert g.loc["1 day", "converted_within"] == 1                           # u8 at exactly 24 h counts (<=)
    assert g.loc["3 days", "converted_within"] == 4
    assert g.share_of_longest_window_conversions_pct.iloc[-1] == 100
    u = run["read"]("m3_user_level_delay_grid").set_index("window_label")
    assert u.loc["1 hour", "converted_within"] == 1                          # u3 bought another product after 1 h


def test_removal_copies(run):
    m = run["read"]("m4_remove_copies_vs_carts")
    sess = m[m.scope == "same session"].set_index(["removal_copies", "relation"]).removal_rows.to_dict()
    assert sess == {("1 copy", "copies = carts"): 2, ("1 copy", "no cart since previous removal"): 1,
                    ("2+ copies (merged)", "copies = carts"): 1, ("2+ copies (merged)", "no cart since previous removal"): 1}


def test_removal_feasibility(run):
    r = run["read"]("m6_removal_feasibility").iloc[0]
    assert (r.removal_rows, r.raw_removal_events) == (5, 8)
    assert (r.with_earlier_or_same_time_cart, r.without_any_earlier_cart_in_data, r.without_cart_in_first_7_days) == (4, 1, 1)
    assert r.purchased_same_product_after_removal == 1
    p = run["read"]("m6_removed_pairs").iloc[0]
    assert (p.first_carts, p.removed_after_first_cart, p.removed_and_converted, p.converted_after_last_removal) == (8, 2, 1, 1)


def test_price_change(run):
    s = run["read"]("m7_price_change_summary").iloc[0]
    assert (s.price_changes, s.products_with_a_change, s.increases, s.decreases) == (1, 1, 1, 0)
    assert s.median_abs_change_pct == 20.0


def test_price_movement(run):
    m = run["read"]("m5_price_movement")
    assert list(m.carts) == [3, 5] and m.price_differs.sum() == 0


def _hashes(d: Path):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(d.glob("*.csv"))}


def test_reproducible(run):
    tmp = run["tmp"]
    assert day06_measure.run_measurements(run["clean_dir"], tmp / "r2.md", tmp / "c2", {}, tmp_dir=tmp / "t")
    assert _hashes(tmp / "c") == _hashes(tmp / "c2")


def test_failure_publishes_nothing_and_keeps_previous(run, monkeypatch):
    tmp = run["tmp"]
    keep = tmp / "cf"
    keep.mkdir()
    (keep / "previous.csv").write_text("kept\n", encoding="utf-8")
    monkeypatch.setattr(day06_measure, "validate", lambda con, d: [Check("forced failure", 1, 2)])
    assert day06_measure.run_measurements(run["clean_dir"], tmp / "rf.md", keep, {}, tmp_dir=tmp / "t") is False
    assert sorted(p.name for p in keep.glob("*.csv")) == ["00_validations.csv", "previous.csv"]
    assert "**Validation: FAILED**" in (tmp / "rf.md").read_text(encoding="utf-8")


def test_missing_data_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError, match="run `python -m src.clean` first"):
        day06_measure.connect(tmp_path / "nothing", tmp_path / "t")
