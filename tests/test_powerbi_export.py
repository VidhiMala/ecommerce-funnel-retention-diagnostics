"""Tests for src/powerbi_export.py (Day 10).

The export reads only the published aggregate CSVs in reports/ (committed to the repository),
so these tests run on the real published outputs in CI: no raw data or Parquet is involved.
Tampering tests copy reports/ to a temporary folder and change one value.
"""
import shutil
from pathlib import Path

import pandas as pd
import pytest

from src import config, pipeline
from src import powerbi_export as pe

NEEDED = ["day04_kpis", "day05_funnel", "day06_abandonment", "day06_measurements", "day07_retention",
          "day08_propensity", "day09_recovery"]
pytestmark = pytest.mark.skipif(not all((config.REPORTS_DIR / d).is_dir() for d in NEEDED),
                                reason="published report CSVs not present")


def _copy_reports(tmp_path: Path) -> Path:
    dst = tmp_path / "reports"
    for d in NEEDED:
        shutil.copytree(config.REPORTS_DIR / d, dst / d)
    return dst


def _edit(path: Path, row_sel: dict, col: str, new: str) -> None:
    df = pe.read_text_csv(path)
    mask = pd.Series(True, index=df.index)
    for k, v in row_sel.items():
        mask &= df[k] == v
    assert mask.sum() == 1
    df.loc[mask, col] = new
    df.to_csv(path, index=False, lineterminator="\n")


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    out = tmp_path_factory.mktemp("pbi")
    ok, results = pe.export(config.REPORTS_DIR, out, report=None, commit="abc1234")
    return ok, results, out


def test_export_of_published_outputs_passes_every_validation(exported):
    ok, results, out = exported
    assert ok, [c.name for c in results if not c.ok]
    assert len(results) >= 55
    v = pd.read_csv(out / "data" / "00_validations.csv")
    assert (v.result == "PASS").all()


def test_every_table_has_a_typed_query_and_a_schema(exported):
    _, _, out = exported
    tables = sorted(p.stem for p in (out / "data").glob("*.csv") if p.stem not in ("_schema", "00_validations"))
    schema = pd.read_csv(out / "data" / "_schema.csv")
    assert sorted(schema.table.unique()) == tables
    m = (out / "model" / "power_query.m").read_text(encoding="utf-8")
    for t in tables:
        assert f"// ===== {t} =====" in m
        assert f'Web.Contents(DataRoot & "{t}.csv")' in m
    assert "raw.githubusercontent.com/VidhiMala/ecommerce-funnel-retention-diagnostics/abc1234/powerbi/data/" in m
    assert '"en-US"' in m


def test_export_is_deterministic_and_matches_the_committed_files(exported, tmp_path):
    _, _, out = exported
    ok, _ = pe.export(config.REPORTS_DIR, tmp_path / "again", report=None, commit="abc1234")
    assert ok
    for p in sorted((out / "data").glob("*.csv")) + [out / "model" / "measures.dax", out / "model" / "measures.csv"]:
        rel = p.relative_to(out)
        assert p.read_bytes() == (tmp_path / "again" / rel).read_bytes(), rel
        committed = pe.OUT_DIR / rel
        if committed.exists():          # the committed export must be in sync with the published outputs
            assert committed.read_bytes() == p.read_bytes(), f"powerbi/{rel} is stale: rerun the export"


def test_values_are_copied_exactly_and_percentages_shifted_exactly(exported):
    _, _, out = exported
    assert pe._pct("75.7773") == "0.757773"
    assert pe._pct("-7.86") == "-0.0786"
    assert pe._pct("") == ""
    assert pe._bp("0.075") == "750" and pe._bp("0.001") == "10"
    with pytest.raises(ValueError):
        pe._bp("0.00001")
    ov = pe.read_text_csv(config.REPORTS_DIR / "day04_kpis" / "kpi_overview.csv").iloc[0]
    hm = pd.read_csv(out / "data" / "headline_metrics.csv", dtype=str, keep_default_na=False).set_index("metric_id")
    assert hm.loc["observed_revenue", "value"] == ov.est_revenue
    assert hm.loc["purchasing_sessions", "label"] == "Purchasing sessions"
    assert "not orders" in hm.loc["purchasing_sessions", "caveat"]
    assert hm.loc["observed_revenue", "label"] == "Observed revenue"


def test_periods_distinguish_the_dataset_from_the_recovery_analysis(exported):
    _, _, out = exported
    per = pd.read_csv(out / "data" / "dim_period.csv").set_index("period_key")
    assert "1 Oct 2019 – 31 Jan 2020" in per.loc["dataset", "label"]
    assert "1 Oct 2019 – 17 Jan 2020" in per.loc["recovery", "label"]


def test_checks_cover_blank_rules_and_every_page(exported):
    _, _, out = exported
    c = pd.read_csv(out / "data" / "pbi_checks.csv")
    assert set(c.page) == {1, 2, 3, 4, 5}
    assert c.check_id.is_unique
    blank = set(c[c.expect_blank == 1].measure)
    assert {"Buyers", "Abandonment rate", "Removal rate", "Recovered carts", "Recovered revenue CI low"} <= blank


def test_mirror_applies_the_dax_rules(exported):
    _, _, out = exported
    tables = {p.stem: pd.read_csv(p, dtype=str, keep_default_na=False) for p in (out / "data").glob("*.csv")
              if p.stem not in ("_schema", "00_validations")}
    m = pe.Mirror(tables, pd.read_csv(out / "data" / "_schema.csv"))
    assert m.evaluate("Buyers", {"month": ["2019-10", "2019-11"]}) is None            # distinct counts don't add
    assert m.evaluate("Visitors", {}) == 1341499 != m.t["f_month_kpi"].visitors.sum()
    assert m.evaluate("Recovered carts", {"rate_bp": [100]}) is None                   # needs one policy
    assert m.evaluate("Recovered revenue CI low", {"policy": ["daily_bundle"], "rate_bp": [200]}) is None
    assert m.evaluate("Recovered revenue CI low", {"policy": ["daily_bundle"], "rate_bp": [300]}) is not None
    assert m.evaluate("Abandonment rate", {"band": [5], "month": ["2020-01"]}) is None


@pytest.mark.parametrize("rel, sel, col, new, failing", [
    ("day04_kpis/monthly_kpis.csv", {"month_utc": "2019-11"}, "est_revenue", "1530831.07", "months add up"),
    ("day06_abandonment/rates_with_ci.csv", {"metric": "abandonment_rate_2020-01"}, "rate", "0.76", "Python mirror"),
    ("day09_recovery/scenarios.csv", {"policy": "daily_bundle", "scenario": "moderate"}, "net_contribution", "77670.5",
     "Day 9 formulas"),
    ("day04_kpis/brand_top10.csv", {"brand_group": "runail"}, "est_revenue", "287160.37", "f_brand revenue"),
])
def test_a_changed_source_value_is_caught_and_nothing_is_published(tmp_path, rel, sel, col, new, failing):
    rep = _copy_reports(tmp_path)
    _edit(rep / rel, sel, col, new)
    out = tmp_path / "out"
    ok, results = pe.export(rep, out, report=None)
    assert not ok
    assert any(failing in c.name for c in results if not c.ok), [c.name for c in results if not c.ok]
    assert not out.exists()


def test_stale_files_are_removed_on_publish(tmp_path):
    out = tmp_path / "out"
    (out / "data").mkdir(parents=True)
    (out / "data" / "old_table.csv").write_text("x\n1\n")
    (out / "theme.json").write_text("{}")
    ok, _ = pe.export(config.REPORTS_DIR, out, report=None)
    assert ok
    assert not (out / "data" / "old_table.csv").exists()
    assert (out / "theme.json").exists()            # files outside data/ and model/ are never touched


def test_dax_lint_catches_unknown_references(monkeypatch, exported):
    _, _, out = exported
    schema = pd.read_csv(out / "data" / "_schema.csv")
    assert pe.dax_lint(schema) == []
    monkeypatch.setattr(pe, "MEASURES", pe.MEASURES + [("Bad", "1", "", "SUM ( f_daily[nope] ) + [Missing]", "")])
    errs = pe.dax_lint(schema)
    assert any("f_daily[nope]" in e for e in errs) and any("[Missing]" in e for e in errs)


def test_every_measure_is_far_below_the_length_desktop_truncated():
    """Regression, Power BI Desktop 2026-12-11: the single-SWITCH [Check actual] (11,045 characters) was compiled
    from its first 8,192 characters only and failed with "The syntax for '' is incorrect"."""
    lengths = {n: len(e) for n, _p, _f, e, _d in pe.all_measures()}
    assert max(lengths.values()) <= pe.MAX_MEASURE_CHARS < 8192
    assert pe.CHECK_PART_CHARS <= pe.MAX_MEASURE_CHARS


def test_check_actual_dispatches_each_check_to_exactly_one_part():
    import re
    exprs = {n: e for n, _p, _f, e, _d in pe.all_measures()}
    parts = pe.check_actual_parts()
    assert len(parts) >= 2
    v = pe.CHECK_VAR
    arms = re.findall(rf'{v} >= "(C\d{{3}})" && {v} <= "(C\d{{3}})", \[(Check actual part \d+)\]', exprs["Check actual"])
    assert [a[2] for a in arms] == [pe.check_part_name(k) for k in range(1, len(parts) + 1)]
    ids = [c[0] for c in pe.CHECKS]
    for cid, (cid_, measure, filters) in zip(ids, [(c[0], c[3], c[4]) for c in pe.CHECKS]):
        owners = [a[2] for a in arms if a[0] <= cid <= a[1]]           # text order of Cddd = id order
        assert len(owners) == 1, cid
        branch = re.search(rf'^\s*"{cid}", (.*?),?$', exprs[owners[0]], re.M)
        assert branch, (cid, owners)
        assert f"[{measure}]" in branch.group(1) and all(c in branch.group(1) for c, _k in
                                                         (pe.FILTER_COLUMNS[k] for k in filters))
    for k in range(1, len(parts) + 1):                                # every part keeps the filter resets
        assert all(f"REMOVEFILTERS ( {t} )" in exprs[pe.check_part_name(k)] for t in pe.RESET_TABLES)


def test_check_measures_never_use_id_as_a_variable():
    """Regression, Power BI Desktop 2026-12-17: [Check actual] and its five parts failed with
    "The syntax for 'id' is incorrect" while declaring VAR id."""
    import re
    exprs = {n: e for n, _p, _f, e, _d in pe.all_measures()}
    check_measures = ["Check actual"] + [pe.check_part_name(k) for k in range(1, len(pe.check_actual_parts()) + 1)]
    for n in check_measures:
        e = exprs[n]
        assert re.findall(r"\bVAR\s+(\w+)", e) == [pe.CHECK_VAR], n
        assert e.startswith(f"VAR {pe.CHECK_VAR} = SELECTEDVALUE ( pbi_checks[check_id] )"), n
        assert not re.search(r"\bid\b", re.sub(r"\w+\[\w+\]", "", e), re.I), n   # no bare `id` token left
    for n, e in exprs.items():
        assert not re.search(r"\bVAR\s+id\b", e, re.I), n
    assert pe.CHECK_VAR.lower() not in pe.FORBIDDEN_VAR_NAMES


@pytest.mark.parametrize("expr, message", [
    ("VAR id = 1 RETURN id", "variable name 'id'"),
    ("VAR ID = 1 RETURN ID", "variable name 'ID'"),
    ("VAR value = 1 RETURN value", "variable name 'value'"),
    ("VAR f_daily = 1 RETURN f_daily", "also a table name"),
    ("VAR unused = 1 RETURN 2", "declared but never used"),
])
def test_dax_lint_rejects_unsafe_variable_names(monkeypatch, exported, expr, message):
    _, _, out = exported
    schema = pd.read_csv(out / "data" / "_schema.csv")
    monkeypatch.setattr(pe, "MEASURES", pe.MEASURES + [("Bad var", "1", "", expr, "")])
    assert any(e.startswith("Bad var:") and message in e for e in pe.dax_lint(schema)), pe.dax_lint(schema)


def test_dax_lint_rejects_an_overlong_measure(monkeypatch, exported):
    _, _, out = exported
    schema = pd.read_csv(out / "data" / "_schema.csv")
    long_expr = " + ".join(["[Visitors]"] * 400)
    monkeypatch.setattr(pe, "MEASURES", pe.MEASURES + [("Too long", "1", "", long_expr, "")])
    assert any("Too long: expression is" in e for e in pe.dax_lint(schema))


def test_no_label_calls_purchasing_sessions_orders(exported):
    _, _, out = exported
    for p in (out / "data").glob("*.csv"):
        df = pd.read_csv(p, dtype=str, keep_default_na=False)
        for c in set(df.columns) & pe.LABEL_COLUMNS:
            assert not df[c].str.contains(r"\borders?\b|\bAOV\b", case=False, regex=True).any(), (p.name, c)


def test_pipeline_step_propagates_failure(monkeypatch):
    monkeypatch.setattr(pipeline.powerbi_export, "main", lambda argv: (_ for _ in ()).throw(SystemExit("FAILED")))
    assert pipeline.step_powerbi() is False
    monkeypatch.setattr(pipeline.powerbi_export, "main", lambda argv: None)
    assert pipeline.step_powerbi() is True
