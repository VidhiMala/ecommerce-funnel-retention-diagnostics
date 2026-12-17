"""Regression tests for powerbi/tools/run_checks.ps1 (Day 10 reconciliation in Power BI Desktop).

The script talks to Power BI Desktop's Analysis Services engine through ADOMD.NET. Here a test double of
ADOMD.NET (tests/powerbi_checks_mock) answers its queries from canned responses built from the committed model
files, the exported CSVs and the Python mirror of every DAX measure. That tests the script's own logic: what it
sends, how it compares, and how it reports failures. It does not replace the run against the real engine.

Regression covered: a measure the engine could not compile is stored as the placeholder SYNTAXERROR, so the
reconciliation query failed with "Failed to resolve name 'SYNTAXERROR'" and the script stopped without saying
which measure. The script must now name the invalid measure with the engine's own message, log every query,
and still write its summary.

Needs PowerShell 7 (pwsh) and the .NET 8 SDK (both on GitHub's ubuntu-latest runners); skipped otherwise.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from src import powerbi_export as pe
from src import powerbi_project as pp

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "powerbi" / "tools" / "run_checks.ps1"
MOCK_SRC = Path(__file__).resolve().parent / "powerbi_checks_mock"


def _tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    alt = Path.home() / ".dotnet" / "tools" / name
    return str(alt) if alt.exists() else None


PWSH, DOTNET = _tool("pwsh"), _tool("dotnet")
pytestmark = pytest.mark.skipif(not (PWSH and DOTNET and (ROOT / "powerbi" / f"{pp.NAME}.pbip").exists()),
                                reason="needs pwsh, the .NET SDK and the generated Power BI project")

SYNTAX_MSG = ("MdxScript(Model) (1, 1) Failed to resolve name 'SYNTAXERROR'. "
              "It is not a valid table, variable, or function name.")


def responses(variant: str) -> list:
    schema = pd.read_csv(ROOT / "powerbi/data/_schema.csv", dtype=str, keep_default_na=False)
    tables = list(schema.table.unique())
    data = {t: pd.read_csv(ROOT / f"powerbi/data/{t}.csv", dtype=str, keep_default_na=False) for t in tables}
    tid = {t: i + 1 for i, t in enumerate(tables)}
    cols = [(i + 1, tid[r.table], r.column) for i, r in enumerate(schema.itertuples())]
    cid = {(schema.table[i], schema.column[i]): i + 1 for i in range(len(schema))}
    rels = [[cid[(a, b)], cid[(c, d)], True, 1, 2, 1] for a, b, c, d in pp.RELATIONSHIPS]
    root = pp.read_inputs().data_root
    mirror = pe.Mirror(data, schema)
    rec = []
    for r, (cidx, _p, _d, measure, filters, _e) in zip(data["pbi_checks"].itertuples(), pe.CHECKS):
        got = mirror.evaluate(measure, {k: list(v) for k, v in filters.items()})
        if variant == "wrong_value" and cidx == "C304":
            got = (got or 0) + 0.01
        if r.expect_blank == "1":
            st = "PASS" if got is None else "FAIL"
        else:
            st = "PASS" if got is not None and abs(got - float(r.expected)) <= float(r.tolerance) else "FAIL"
        rec.append([r.check_id, int(r.page), r.description, float(r.expected) if r.expected else None,
                    int(r.expect_blank), float(r.tolerance), got, st])
    passed = sum(x[-1] == "PASS" for x in rec)
    measures = [[m[0], 1, None, m[3].replace("\n", "\r\n")] for m in pe.all_measures()]   # engine copy: CRLF
    out = []
    if variant == "syntax_error":                       # what Power BI Desktop reported
        for m in measures:
            if m[0] == "Check status":
                m[1], m[2] = 9, "The syntax for 'e' is incorrect. (DAX(VAR a = [Check actual] VAR e = ...))."
        out += [{"match": r"SELECTCOLUMNS", "error": SYNTAX_MSG}, {"match": r"\"summary\", \[Checks summary\]", "error": SYNTAX_MSG}]
    if variant == "truncated":     # as Desktop did on 2026-12-11 to the old 11,045-character [Check actual] (cut at 8,192)
        for m in measures:
            if m[0] == "Check actual part 3":
                m[3] = m[3][:1000]
                m[1], m[2] = 5, f"The syntax for '' is incorrect. ({m[3]})."
        out += [{"match": r"SELECTCOLUMNS", "error": SYNTAX_MSG}, {"match": r"\"summary\", \[Checks summary\]", "error": SYNTAX_MSG}]
    if variant == "fails_while_ready":                  # engine says Ready, but evaluation fails
        out += [{"match": r"SELECTCOLUMNS", "error": SYNTAX_MSG},
                {"match": r"\"summary\", \[Checks summary\]", "error": SYNTAX_MSG},
                {"match": re.escape('ROW ( "v", [Check actual] )'), "error": SYNTAX_MSG}]
    out += [
        {"match": r"TMSCHEMA_TABLES", "columns": ["ID", "Name"], "types": ["l", "s"], "rows": [[tid[t], t] for t in tables]},
        {"match": r"TMSCHEMA_MEASURES", "columns": ["Name", "State", "ErrorMessage", "Expression"], "types": ["s", "l", "s", "s"],
         "rows": measures},
        {"match": r"TMSCHEMA_COLUMNS", "columns": ["ID", "TableID", "ExplicitName"], "types": ["l", "l", "s"],
         "rows": [list(c) for c in cols]},
        {"match": r"TMSCHEMA_RELATIONSHIPS", "columns": ["FromColumnID", "ToColumnID", "IsActive", "CrossFilteringBehavior",
                                                         "FromCardinality", "ToCardinality"],
         "types": ["l", "l", "b", "l", "l", "l"], "rows": rels},
        {"match": r"TMSCHEMA_EXPRESSIONS", "columns": ["Name", "Expression"], "types": ["s", "s"],
         "rows": [["DataRoot", f'"{root}" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]']]},
        {"match": r"SELECTCOLUMNS", "columns": ["pbi_checks[check_id]", "[page]", "[description]", "[expected]",
                                                "[expect_blank]", "[tolerance]", "[actual]", "[status]"],
         "types": ["s", "l", "s", "d", "l", "d", "d", "s"], "rows": rec},
        {"match": r"\"summary\", \[Checks summary\]", "columns": ["[summary]", "[passed]", "[total]"], "types": ["s", "l", "l"],
         "rows": [[f"{passed} of {len(rec)} " + ("reconciliation checks pass" if passed == len(rec)
                                                  else "checks pass: FIX BEFORE PUBLISHING"), passed, len(rec)]]},
        {"match": r"ROW \( \"v\", ", "columns": ["[v]"], "types": ["s"], "rows": [["ok"]]},
    ]
    for t in tables:
        out.append({"match": re.escape(f"COUNTROWS ( '{t}' )"), "columns": ["[n]"], "types": ["l"], "rows": [[len(data[t])]]})
    return out


@pytest.fixture(scope="module")
def mock_dll(tmp_path_factory) -> Path:
    src = tmp_path_factory.mktemp("mockadomd")
    for f in MOCK_SRC.iterdir():
        if f.suffix in (".cs", ".csproj"):
            shutil.copy2(f, src / f.name)
    out = src / "out"
    r = subprocess.run([DOTNET, "build", str(src / "MockAdomd.csproj"), "-c", "Release", "-o", str(out), "-nologo", "-v", "q"],
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout + r.stderr
    return out / "Microsoft.AnalysisServices.AdomdClient.dll"


def run(variant: str, mock_dll: Path, tmp_path: Path, *extra: str) -> tuple[int, str, Path]:
    cfg = tmp_path / f"{variant}.json"
    cfg.write_text(json.dumps(responses(variant)), encoding="utf-8")
    out = tmp_path / "out"
    env = dict(os.environ, MOCK_ADOMD=str(cfg))
    r = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File", str(SCRIPT), "-Port", "1", "-AdomdPath", str(mock_dll),
                        "-OutDir", str(out), *extra], capture_output=True, text=True, env=env, timeout=600)
    return r.returncode, r.stdout + r.stderr, out


def test_honest_model_passes_and_writes_every_output(mock_dll, tmp_path):
    code, log, out = run("honest", mock_dll, tmp_path)
    assert code == 0, log
    assert "PASS: 96 of 96 reconciliation checks pass" in log
    assert {p.name for p in out.iterdir()} == {"reconciliation.csv", "measure_status.csv", "queries.log", "summary.md"}
    status = pd.read_csv(out / "measure_status.csv")
    assert len(status) == len(pe.all_measures()) and (status.state == "Ready").all()
    assert "SELECTCOLUMNS (" in (out / "queries.log").read_text(encoding="utf-8")


def test_syntaxerror_measure_is_named_not_crashed(mock_dll, tmp_path):
    code, log, out = run("syntax_error", mock_dll, tmp_path)
    assert code == 1, log
    assert "Exception calling" not in log                         # handled, not an unhandled PowerShell exception
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "**Result: FAIL.**" in summary
    assert "Measure not valid in the engine: [Check status] SyntaxError: The syntax for 'e' is incorrect" in summary
    assert "Failed to resolve name 'SYNTAXERROR'" in summary          # the engine message is kept, with the query's purpose
    assert "Query failed (reconciliation checks)" in summary
    queries = (out / "queries.log").read_text(encoding="utf-8")
    assert "-- reconciliation checks\nEVALUATE\nSELECTCOLUMNS (" in queries and "-- FAILED: MdxScript(Model)" in queries
    status = pd.read_csv(out / "measure_status.csv", keep_default_na=False)
    assert status.set_index("measure").loc["Check status", "state"] == "SyntaxError"


def test_query_failure_with_ready_measures_probes_each_measure(mock_dll, tmp_path):
    code, log, out = run("fails_while_ready", mock_dll, tmp_path)
    assert code == 1, log
    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "Measure fails when evaluated: [Check actual]" in summary
    assert summary.count("Measure fails when evaluated") == 1        # every other measure evaluated on its own


def test_truncated_expression_is_reported(mock_dll, tmp_path):
    code, log, out = run("truncated", mock_dll, tmp_path)
    assert code == 1, log
    summary = (out / "summary.md").read_text(encoding="utf-8")
    want = pe.nonblank_chars(dict((m[0], m[3]) for m in pe.all_measures())["Check actual part 3"])
    got = pe.nonblank_chars(dict((m[0], m[3]) for m in pe.all_measures())["Check actual part 3"].replace("\n", "\r\n")[:1000])
    assert "Stored expression length differs from powerbi/model/measures.csv" in summary
    assert f"[Check actual part 3] {got} vs {want}" in summary
    assert len(re.findall(r"\] \d+ vs \d+", summary)) == 1          # only the cut one; CRLF copies are not flagged
    assert "Measure not valid in the engine: [Check actual part 3] SemanticError: The syntax for '' is incorrect" in summary
    status = pd.read_csv(out / "measure_status.csv", keep_default_na=False).set_index("measure")
    assert (status.loc["Check actual part 3", "expression_nonblank_chars"], status.loc["Check actual part 3", "expected_nonblank_chars"]) == (got, want)


def test_wrong_value_fails(mock_dll, tmp_path):
    code, log, out = run("wrong_value", mock_dll, tmp_path)
    assert code == 1 and "DAX: 95 of 96 checks pass" in log, log
    assert '"C304"' in (out / "reconciliation.csv").read_text(encoding="utf-8")


def test_show_queries_prints_each_query_before_it_is_sent(mock_dll, tmp_path):
    code, log, _ = run("honest", mock_dll, tmp_path, "-ShowQueries")
    assert code == 0, log
    i = log.index("---- query (reconciliation checks):")
    assert log.index("SELECTCOLUMNS (", i) > i
