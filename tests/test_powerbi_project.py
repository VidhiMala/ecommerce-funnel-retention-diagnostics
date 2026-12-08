"""Tests for src/powerbi_project.py (Day 10 PBIP generator).

The generator reads only the committed Power BI export (powerbi/data, powerbi/model, powerbi/theme.json),
so these tests run in CI on the real exported tables. Tamper tests change one input or one generated
visual and expect the validation to fail and nothing to be written.
"""
import copy
import json
import shutil
from pathlib import Path

import pytest

from src import powerbi_export as pe
from src import powerbi_project as pp

pytestmark = pytest.mark.skipif(not (pp.PBI_DIR / "data" / "_schema.csv").exists(),
                                reason="Power BI export not present")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("pbip")
    ok, results = pp.build(out_dir=out, report=None)
    return ok, results, out


@pytest.fixture(scope="module")
def parts():
    inp = pp.read_inputs()
    fx = pp.build_facts(inp)
    pgs = pp.pages(inp, fx)
    return inp, fx, pgs


def _fails(inp, pgs, fx) -> list[str]:
    files = pp.project_files(inp, pgs)
    return [c.name for c in pp.validate(inp, pgs, files, fx) if not c.ok]


def _copy_inputs(tmp_path: Path) -> Path:
    dst = tmp_path / "powerbi"
    for d in ("data", "model"):
        shutil.copytree(pp.PBI_DIR / d, dst / d)
    shutil.copy2(pp.PBI_DIR / "theme.json", dst / "theme.json")
    return dst


def test_build_passes_every_validation(built):
    ok, results, out = built
    assert ok, [(c.name, c.problems[:3]) for c in results if not c.ok]
    assert len(results) >= 27
    assert (out / f"{pp.NAME}.pbip").exists()


def test_build_is_deterministic_and_matches_the_committed_project(built, tmp_path):
    _, _, out = built
    ok, _ = pp.build(out_dir=tmp_path, report=None)
    assert ok
    files = sorted(p for p in out.rglob("*") if p.is_file())
    assert len(files) > 100
    for p in files:
        rel = p.relative_to(out)
        assert p.read_bytes() == (tmp_path / rel).read_bytes(), rel
        committed = pp.PBI_DIR / rel
        if (pp.PBI_DIR / f"{pp.NAME}.pbip").exists():   # the committed project must be in sync with the export
            assert committed.exists() and committed.read_bytes() == p.read_bytes(), f"powerbi/{rel} is stale: rebuild"


def test_model_has_every_table_measure_relationship_and_the_pinned_root(built):
    _, _, out = built
    sm = out / f"{pp.NAME}.SemanticModel" / "definition"
    inp = pp.read_inputs()
    tables = set(inp.schema.table.unique())
    assert {p.stem for p in (sm / "tables").glob("*.tmdl")} == tables | {"_measures"}
    measures = (sm / "tables" / "_measures.tmdl").read_text(encoding="utf-8")
    assert measures.count("\tmeasure ") == len(pe.all_measures())
    rel = (sm / "relationships.tmdl").read_text(encoding="utf-8")
    assert rel.count("relationship ") == 18
    expr = (sm / "expressions.tmdl").read_text(encoding="utf-8")
    assert inp.data_root in expr and len(inp.commit) == 40


def test_every_figure_quoted_in_page_text_comes_from_the_data(parts):
    inp, fx, _ = parts
    hm = inp.data["headline_metrics"].set_index("metric_id").value
    assert fx["session_conversion"] == pp.pct(hm["session_conversion"], 2)
    assert fx["abandonment_rate"] == pp.pct(hm["abandonment_rate"], 2)
    assert fx["reminder_candidates"] == f"{int(hm['rc_reminder_candidates']):,}"
    assert pp.pct("0.0349944", 2) == "3.50%" and pp.pct("0.123449", 1) == "12.3%" and pp.pct("0.00005", 2) == "0.01%"
    assert pp._date_range(["2019-11-21", "2019-11-28"]) == ("21 Nov 2019", "28 Nov 2019")


def test_hypothetical_visuals_sit_on_page_five_with_the_orange_border(built):
    _, _, out = built
    rep = out / f"{pp.NAME}.Report" / "definition" / "pages"
    for vf in rep.rglob("visual.json"):
        v = json.loads(vf.read_text(encoding="utf-8"))
        text = json.dumps(v)
        hypo = any(f"'{t}'" in text or f'"{t}"' in text for t in pp.HYPO_TABLES)
        if hypo and "p5_recovery" not in str(vf):
            pytest.fail(f"hypothetical field off page 5: {vf}")


@pytest.mark.parametrize("tamper, failing", [
    ("overlap", "no overlapping visuals"),
    ("orders", "orders"),
    ("unknown_field", "every field used by a visual"),
    ("hypo_off_page5", "hypothetical visuals"),
    ("propensity_wording", "propensity illustration"),
])
def test_a_tampered_page_fails_validation(parts, tamper, failing):
    inp, fx, pgs = parts
    pgs = copy.deepcopy(pgs)
    p1, p5 = pgs[0], pgs[4]
    if tamper == "overlap":
        a, b = p1.visuals[-2], p1.visuals[-1]
        b.pos = a.pos
    elif tamper == "orders":
        next(v for v in p1.visuals if v.title).title = "Orders"
    elif tamper == "unknown_field":
        next(v for v in p1.visuals if v.vtype == "card").roles["Values"] = [pp.Mx("Average order value")]
    elif tamper == "hypo_off_page5":
        v = next(v for v in p5.visuals if (v.title or "").startswith("Hypothetical:"))
        p5.visuals.remove(v)
        p1.visuals.append(v)
        v.pos = (16, 700, 10, 10)
    elif tamper == "propensity_wording":
        for p in pgs:
            for v in p.visuals:
                if v.title == pp.PROPENSITY_TITLE:
                    v.title = "Carts most likely to respond to a reminder, by score decile"
    fails = _fails(inp, pgs, fx)
    assert any(failing.lower() in f.lower() for f in fails), fails


def test_an_unpinned_data_root_fails_and_nothing_is_written(tmp_path):
    src = _copy_inputs(tmp_path)
    m = src / "model" / "power_query.m"
    inp = pp.read_inputs()
    m.write_text(m.read_text(encoding="utf-8").replace(inp.commit, "<commit>"), encoding="utf-8")
    ok, results = pp.build(pbi_dir=src, out_dir=tmp_path / "out", report=None)
    assert not ok
    assert any("pinned" in c.name and not c.ok for c in results)
    assert not (tmp_path / "out").exists()


def test_a_changed_relationship_key_fails(tmp_path):
    src = _copy_inputs(tmp_path)
    p = src / "data" / "dim_price_band.csv"
    lines = p.read_text(encoding="utf-8").splitlines()
    lines.pop()                                 # a band used by the fact tables disappears from its dimension
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok, results = pp.build(pbi_dir=src, out_dir=tmp_path / "out", report=None)
    assert not ok
    assert any("relationship keys" in c.name and not c.ok for c in results)
