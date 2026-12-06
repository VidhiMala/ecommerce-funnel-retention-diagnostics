"""
day06_measure.py - Day 6, step 6.1: READ-ONLY measurements for the abandonment decisions.

Nothing here defines an approved metric or chooses a threshold. It measures the real data so the
user can decide D6-1..D6-5 (unit, window, duplicate copies, valuation price, upgrade 1A/1B):

  M1/M2  cart -> purchase delay for the SAME user and product (every cart event; first cart per
         user x product), with censoring-aware conversion over a display grid of windows
  M3     cart -> next valid purchase of ANY product by the same user
  M4     what merged duplicate removals look like (copies vs carts since the previous removal)
  M5     price movement between the cart and the purchase / end of data
  M6     remove-from-cart feasibility (upgrade 1A)
  M7     price-change feasibility (upgrade 1B)

Purchase matching (user requirement 2026-12-06): a cart is converted only by a VALID purchase
(price > 0) of the same user and product STRICTLY AFTER the cart. Earlier purchases never count;
same-second purchases are not counted and are reported separately. Matching is computed two
independent ways and must agree for every cart.

Reads data/processed/events_clean (never writes data). Outputs, only if every check passes:
reports/day06_measurements/*.csv and reports/day06_measurements_report.md.

Usage (project root, venv active):   python -m src.day06_measure
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import duckdb
import pandas as pd

from src import config
from src.audit_raw import _display_path, _sql_str, df_to_markdown
from src.clean import OUTPUT_NAME, Check, _ordered, _parquet_rel, _tidy
from src.kpis import SQL_DIR, run_sql_files

SQL_FILES = ["m06_measurements.sql"]
GRIDS = ["m1_delay_grid_cart_events", "m1_delay_grid_first_carts", "m3_user_level_delay_grid"]


def connect(clean_dir: Path, tmp_dir: Path) -> duckdb.DuckDBPyConnection:
    """In-memory DuckDB over the cleaned Parquet, memory-bounded, spilling to tmp_dir if needed."""
    if not any(clean_dir.rglob("*.parquet")):
        raise FileNotFoundError(f"No cleaned data in {_display_path(clean_dir)}; run `python -m src.clean` first.")
    tmp_dir.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    con.execute(f"SET memory_limit = {_sql_str(config.DUCKDB_MEMORY_LIMIT)}")
    con.execute(f"SET temp_directory = {_sql_str(tmp_dir.as_posix())}")
    con.execute("SET preserve_insertion_order = false")
    con.execute(f"CREATE VIEW events AS SELECT * FROM {_parquet_rel(clean_dir)}")
    return con


def _one(con, sql):
    return con.execute(sql).fetchone()[0]


def validate(con, day_dirs: dict[str, Path | None]) -> list[Check]:
    checks: list[Check] = []
    add = lambda n, e, a: checks.append(Check(n, e, a))  # noqa: E731

    # --- purchase matching (user requirement): strictly later, same user and product ---------
    add("carts: one outcome row per deduplicated cart event", _one(con, "SELECT COUNT(*) FROM events WHERE event_type = 'cart'"),
        _one(con, "SELECT COUNT(*) FROM q__cart_outcomes"))
    add("matching: method A (ASOF) = method B (join + MIN) for every cart", 0, _one(con, """
        SELECT COUNT(*) FROM q__match_asof a JOIN q__match_join b USING (cart_id)
        WHERE a.next_purchase_utc IS DISTINCT FROM b.next_purchase_utc"""))
    add("matching: no matched purchase at or before its cart (earlier / same-second never count)", 0, _one(con, """
        SELECT COUNT(*) FROM q__cart_outcomes WHERE next_purchase_utc IS NOT NULL AND next_purchase_utc <= cart_utc"""))
    add("matching: every matched purchase is a valid purchase of the same user and product", 0, _one(con, """
        SELECT COUNT(*) FROM q__cart_outcomes o WHERE o.next_purchase_utc IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM events e WHERE e.event_type = 'purchase' AND e.is_valid_price AND e.user_id = o.user_id
              AND e.product_id = o.product_id AND e.event_time = o.next_purchase_utc)"""))
    add("matching: the match is the EARLIEST later purchase (no valid purchase between cart and match)", 0, _one(con, """
        SELECT COUNT(*) FROM q__cart_outcomes o JOIN q__purchases p ON p.user_id = o.user_id AND p.product_id = o.product_id
        WHERE p.event_time > o.cart_utc AND (o.next_purchase_utc IS NULL OR p.event_time < o.next_purchase_utc)"""))
    add("matching: delay > 0 seconds for every converted cart", 0, _one(con, """
        SELECT COUNT(*) FROM q__cart_outcomes WHERE next_purchase_utc IS NOT NULL AND delay_s <= 0"""))
    add("unit B: one first cart per user x product", _one(con, "SELECT COUNT(*) FROM (SELECT DISTINCT user_id, product_id FROM q__carts)"),
        _one(con, "SELECT COUNT(*) FROM q__first_carts"))
    add("unit B: first cart is the earliest cart of its pair", 0, _one(con, """
        SELECT COUNT(*) FROM q__first_carts f JOIN q__carts c USING (user_id, product_id) WHERE c.cart_utc < f.cart_utc"""))
    add("user level: method A (ASOF) = method B (time-range window) for every cart", 0, _one(con, """
        SELECT COUNT(*) FROM q__user_next_purchase WHERE next_any_purchase_utc IS DISTINCT FROM next_any_purchase_utc_b"""))
    add("user level: next any-product purchase is never later than next same-product purchase", 0, _one(con, """
        SELECT COUNT(*) FROM q__cart_outcomes o JOIN q__user_next_purchase u USING (cart_id)
        WHERE o.next_purchase_utc IS NOT NULL AND (u.next_any_purchase_utc IS NULL OR u.next_any_purchase_utc > o.next_purchase_utc)"""))

    # --- censoring-aware grids -----------------------------------------------------------------
    for g in GRIDS:
        rate_col = "any_purchase_within_pct" if g.startswith("m3") else "conversion_within_pct"
        add(f"{g}: eligible carts never increase with the window", True, _one(con, f"""
            SELECT bool_and(eligible_carts <= prev) FROM (SELECT eligible_carts,
                   LAG(eligible_carts) OVER (ORDER BY window_order) AS prev FROM q_{g}) WHERE prev IS NOT NULL"""))
        add(f"{g}: converted <= eligible; rates within [0, 100]", 0, _one(con, f"""
            SELECT COUNT(*) FROM q_{g} WHERE converted_within > eligible_carts OR NOT ({rate_col} BETWEEN 0 AND 100)"""))
        add(f"{g}: share of longest-window conversions never decreases and reaches 100", True, _one(con, f"""
            SELECT bool_and(s >= prev) AND (SELECT share_of_longest_window_conversions_pct FROM q_{g}
                                             ORDER BY window_order DESC LIMIT 1) = 100
            FROM (SELECT share_of_longest_window_conversions_pct AS s,
                         LAG(share_of_longest_window_conversions_pct) OVER (ORDER BY window_order) AS prev FROM q_{g})
            WHERE prev IS NOT NULL"""))

    # --- removals, prices, price changes ---------------------------------------------------------
    n_rem = _one(con, "SELECT COUNT(*) FROM events WHERE event_type = 'remove_from_cart'")
    add("M4: same-session rows = removals with a session; same-user rows = all removals",
        f"{_one(con, 'SELECT COUNT(*) FROM q__removes WHERE has_session')}/{n_rem}", _one(con, """
        SELECT COALESCE(SUM(removal_rows) FILTER (WHERE scope = 'same session'), 0) || '/' ||
               COALESCE(SUM(removal_rows) FILTER (WHERE scope = 'same user (any session)'), 0)
        FROM q_m4_remove_copies_vs_carts"""))
    add("M6: removal rows = deduplicated removals; with + without earlier cart = all", f"{n_rem}/{n_rem}", _one(con, """
        SELECT removal_rows || '/' || (with_earlier_or_same_time_cart + without_any_earlier_cart_in_data)
        FROM q_m6_removal_feasibility"""))
    add("M6: removed pairs: converted-after-last-removal <= removed-and-converted <= removed <= first carts", True, _one(con, """
        SELECT converted_after_last_removal <= removed_and_converted AND removed_and_converted <= removed_after_first_cart
           AND removed_after_first_cart <= first_carts FROM q_m6_removed_pairs"""))
    add("M5: carts compared = first carts with a valid cart price", _one(con, "SELECT COUNT(*) FROM q__first_carts WHERE cart_price_valid"),
        _one(con, "SELECT SUM(carts) FROM q_m5_price_movement"))
    add("M7: products with a price change <= products with 2+ distinct valid prices", True, _one(con, """
        SELECT (SELECT products_with_a_change FROM q_m7_price_change_summary) <=
               (SELECT COUNT(*) FROM (SELECT product_id FROM events WHERE is_valid_price GROUP BY 1 HAVING COUNT(DISTINCT price) > 1))"""))
    add("M7: stricter minimums never qualify more changes", True, _one(con, """
        SELECT COALESCE(bool_and(x <= prev), true) FROM (SELECT changes_meeting_minimum_both_sides AS x,
               LAG(changes_meeting_minimum_both_sides) OVER (PARTITION BY d_days ORDER BY min_views) AS prev
               FROM q_m7_price_change_feasibility) WHERE prev IS NOT NULL"""))

    # --- reconciliation with earlier days (real-data runs) --------------------------------------
    d3, d4 = day_dirs.get("day3"), day_dirs.get("day4")
    if d4 is not None and (d4 / "event_counts.csv").is_file():
        add("Day 4: deduplicated cart and removal events", _one(con, f"""
            SELECT string_agg(event_type || '=' || events_dedup, ' ' ORDER BY event_type)
            FROM read_csv('{d4.as_posix()}/event_counts.csv') WHERE event_type IN ('cart', 'remove_from_cart')"""),
            _one(con, """SELECT string_agg(event_type || '=' || n, ' ' ORDER BY event_type) FROM (
                SELECT event_type, COUNT(*) AS n FROM events WHERE event_type IN ('cart', 'remove_from_cart') GROUP BY 1)"""))
    if d3 is not None and (d3 / "02_c1_duplicates.csv").is_file():
        add("Day 3: merged extra removal copies (raw - deduplicated)", _one(con, f"""
            SELECT CAST(extra_raw_rows_merged AS BIGINT) FROM read_csv('{d3.as_posix()}/02_c1_duplicates.csv')
            WHERE event_type = 'remove_from_cart'"""),
            _one(con, "SELECT SUM(event_copies) - COUNT(*) FROM q__removes"))
    return checks


SECTIONS = [
    ("M1. Cart → purchase of the same product: summary", "m1_summary"),
    ("M1. Conversion within each window: every cart event (unit A)", "m1_delay_grid_cart_events"),
    ("M2. Conversion within each window: first cart per user × product (unit B)", "m1_delay_grid_first_carts"),
    ("M2. Delay percentiles among converted carts (hours)", "m2_delay_percentiles"),
    ("M3. Cart → next valid purchase of ANY product by the same user", "m3_user_level_delay_grid"),
    ("M4. Merged duplicate removals vs carts since the previous removal", "m4_remove_copies_vs_carts"),
    ("M5. Price movement after the first cart (valuation price)", "m5_price_movement"),
    ("M6. Removals (upgrade 1A feasibility)", "m6_removal_feasibility"),
    ("M6. First carts later removed", "m6_removed_pairs"),
    ("M7. Price changes (upgrade 1B feasibility): summary", "m7_price_change_summary"),
    ("M7. Price changes with enough activity on both sides", "m7_price_change_feasibility"),
]

NOTES = """
## How to read these measurements
- **No threshold has been chosen.** The window list (1 hour … 60 days) and the minimum counts in M7 are a **display grid** for the distributions. The decisions D6-1 to D6-5 are yours, made from these numbers.
- **Matching rule:** a cart counts as converted only by a **valid purchase of the same user and product strictly after the cart**. Purchases before the cart never count. Purchases in the same second are not counted (the order can't be known at 1-second resolution) and are reported separately (`only_same_second_purchase_not_counted`). The matching is computed two independent ways, which agree for every cart.
- **Censoring:** a cart counts for a window only if the data continues for that whole window after the cart. `share_of_longest_window_conversions_pct` uses the same carts for every row, so it shows how quickly conversions arrive.
- **Units:** *unit A* = every deduplicated cart event; *unit B* = the first cart of each user × product.
- **M4:** "copies = carts" means the merged identical removals equal the number of cart events of that product since the previous removal. That is consistent with one removal logged per unit; it isn't proof.
- **M7:** daily price = median valid price of the product that day. A change = a day whose price differs from the product's previous priced day.
- All times UTC. Descriptive measurements only; no causes are claimed.

## What each measurement informs (decisions pending)
| Decision | Measured input |
|---|---|
| D6-1 unit of abandonment | M1 vs M2: how unit A and unit B differ in size and conversion |
| D6-2 abandonment window | M1 / M2 / M3 grids: where further days add few conversions, and the cost in censored carts |
| D6-3 copies as units in leakage | M4: how often merged removal copies equal the carts they could remove |
| D6-4 valuation price | M5: how often and how much the price moves after the cart |
| D6-5 upgrade 1A / 1B | M6 (removal coverage and outcomes) and M7 (price changes with enough activity) |
"""


def write_report(path: Path, ok: bool, checks, tables: dict, secs: float) -> None:
    n_pass = sum(c.passed for c in checks)
    lines = ["# Day 6 Measurements (read-only, step 6.1)", "",
             "Generated by `python -m src.day06_measure` from `sql/m06_measurements.sql`. **Measurements only: no "
             "threshold or definition has been chosen.**", "",
             f"**Validation: {'PASSED' if ok else 'FAILED'}** ({n_pass}/{len(checks)} checks)"
             + ("." if ok else ": **results not published**; previous outputs left unchanged."), "",
             f"- DuckDB {duckdb.__version__} · run time {secs:,.1f}s · CSVs: `reports/day06_measurements/`"]
    if ok:
        for title, key in SECTIONS:
            lines += ["", f"## {title}", "", df_to_markdown(tables[key])]
        lines += [NOTES]
    lines += ["", "## Validations", "", df_to_markdown(pd.DataFrame([{
        "#": i, "check": c.name, "result": "PASS" if c.passed else "**FAIL**",
        "expected": str(c.expected), "actual": str(c.actual)} for i, c in enumerate(checks, start=1)]))]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_measurements(clean_dir: Path, out_md: Path, csv_dir: Path, day_dirs: dict[str, Path | None],
                     tmp_dir: Path | None = None, sql_dir: Path = SQL_DIR) -> bool:
    t0 = time.perf_counter()
    con = connect(clean_dir, tmp_dir or (config.INTERIM_DIR / "duckdb_tmp"))
    try:
        print("running measurement SQL ...", file=sys.stderr, flush=True)
        names = run_sql_files(con, sql_dir, SQL_FILES)
        print("validating ...", file=sys.stderr, flush=True)
        checks = validate(con, day_dirs)
        ok = all(c.passed for c in checks)
        public = [n for n in names if not n.startswith("_")]
        tables = {n: _tidy(_ordered(con.execute(f"SELECT * FROM q_{n}").df())) for n in public}
        csv_dir.mkdir(parents=True, exist_ok=True)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        if ok:
            for old in csv_dir.glob("*.csv"):      # publish a complete, current set
                old.unlink()
            for n in public:
                tables[n].to_csv(csv_dir / f"{n}.csv", index=False)
        pd.DataFrame([{"validation": c.name, "expected": str(c.expected), "actual": str(c.actual),
                       "result": "PASS" if c.passed else "FAIL"} for c in checks]).to_csv(csv_dir / "00_validations.csv", index=False)
        write_report(out_md, ok, checks, tables, time.perf_counter() - t0)
        print(f"validation {'PASSED' if ok else 'FAILED'}: {sum(c.passed for c in checks)}/{len(checks)} checks. "
              f"Report: {_display_path(out_md)}", file=sys.stderr)
        return ok
    finally:
        con.close()


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Day 6 read-only measurements.")
    p.add_argument("--clean-dir", default=str(config.PROCESSED_DIR / OUTPUT_NAME))
    p.add_argument("--out", default=str(config.REPORTS_DIR / "day06_measurements_report.md"))
    p.add_argument("--csv-dir", default=str(config.REPORTS_DIR / "day06_measurements"))
    p.add_argument("--day3-dir", default=str(config.REPORTS_DIR / "day03_cleaning"), help="'' to skip")
    p.add_argument("--day4-dir", default=str(config.REPORTS_DIR / "day04_kpis"), help="'' to skip")
    a = p.parse_args(argv)
    dirs = {"day3": Path(a.day3_dir) if a.day3_dir else None, "day4": Path(a.day4_dir) if a.day4_dir else None}
    if not run_measurements(Path(a.clean_dir), Path(a.out), Path(a.csv_dir), dirs):
        sys.exit("Measurement validation FAILED - results not published. See the report.")


if __name__ == "__main__":
    main()
