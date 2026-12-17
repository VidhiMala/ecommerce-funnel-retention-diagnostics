"""Day 10: generate the Power BI project (PBIP: TMDL semantic model + PBIR report) from the validated export.

Usage:
    python -m src.powerbi_project                 # build, validate, publish powerbi/ecommerce_funnel_retention.*
    python -m src.powerbi_project --schemas DIR   # also validate every JSON file against Microsoft's published schemas

Inputs (nothing else is read):
    powerbi/data/*.csv and _schema.csv    the validated export (src/powerbi_export.py)
    powerbi/model/power_query.m           the typed M queries and the pinned data commit
    src/powerbi_export.py                 the measure list (expressions, formats, descriptions)
    powerbi/theme.json                    the report theme

Outputs (replaced as a whole, and only if every validation passes):
    powerbi/ecommerce_funnel_retention.pbip            open this in Power BI Desktop
    powerbi/ecommerce_funnel_retention.SemanticModel/  TMDL: 33 tables, DataRoot, 18 relationships, every measure
    powerbi/ecommerce_funnel_retention.Report/         PBIR: the six pages of docs/powerbi_guide.md
    reports/day10_powerbi_project_report.md            validation report

No number is calculated here. Text that quotes a figure takes it from the exported tables at build time
(see build_facts), so the page text can never drift from the data.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pandas as pd

from src import config
from src import powerbi_export as pe

NAME = "ecommerce_funnel_retention"
PBI_DIR = config.PROJECT_ROOT / "powerbi"
REPORT = config.REPORTS_DIR / "day10_powerbi_project_report.md"
REPO_URL = f"https://github.com/{pe.REPO_PATH}"
THEME_FILE = "FunnelRetentionTheme.json"
NS = uuid.UUID("6f1c2d3e-4b5a-4c6d-8e7f-90a1b2c3d4e5")      # fixed namespace: identical ids on every build

MS = "https://developer.microsoft.com/json-schemas/fabric"
SCHEMA = {
    "pbip": f"{MS}/pbip/pbipProperties/1.0.0/schema.json",
    "pbir": f"{MS}/item/report/definitionProperties/2.0.0/schema.json",
    "pbism": f"{MS}/item/semanticModel/definitionProperties/1.0.0/schema.json",
    "editor": f"{MS}/item/semanticModel/editorSettings/1.0.0/schema.json",
    "platform": f"{MS}/gitIntegration/platformProperties/2.0.0/schema.json",
    "version": f"{MS}/item/report/definition/versionMetadata/1.0.0/schema.json",
    "report": f"{MS}/item/report/definition/report/3.0.0/schema.json",
    "pages": f"{MS}/item/report/definition/pagesMetadata/1.0.0/schema.json",
    "page": f"{MS}/item/report/definition/page/2.0.0/schema.json",
    "visual": f"{MS}/item/report/definition/visualContainer/2.4.0/schema.json",
}
VERSIONS = {"visual": "2.4.0", "page": "2.0.0", "report": "3.0.0"}
W, H = 1280, 720

BLUE, BLUE_DARK, BLUE_LIGHT = "#257DE0", "#1757AC", "#84B9F3"
ORANGE, ORANGE_FILL = "#F47230", "#FDE3D5"
TEXT, GREY = "#191919", "#666666"
GREY_BAR, GREEN, PURPLE = "#9AA3AE", "#00B894", "#6A4CE2"
BAND_COLOURS = ["#CCE3FD", "#84B9F3", "#257DE0", "#1757AC", "#0F4A96", "#BBBBBB"]


def uid(*parts: str) -> str:
    return str(uuid.uuid5(NS, "/".join(parts)))


# ============================================================================ model definition

RELATIONSHIPS = [  # (many table, many column, one table, one column): all one-to-many, single direction
    ("f_month_kpi", "month_key", "dim_month", "month_key"),
    ("f_abandon_month", "month_key", "dim_month", "month_key"),
    ("f_recovery_base", "month_key", "dim_month", "month_key"),
    ("dim_date", "month_key", "dim_month", "month_key"),
    ("f_daily", "date", "dim_date", "date"),
    ("f_band_funnel", "band_order", "dim_price_band", "band_order"),
    ("f_abandon_band", "band_order", "dim_price_band", "band_order"),
    ("f_rfm_band_mix", "band_order", "dim_price_band", "band_order"),
    ("f_recovery_base", "band_order", "dim_price_band", "band_order"),
    ("f_scenario_band", "band_order", "dim_price_band", "band_order"),
    ("f_recovery_base", "policy_key", "dim_policy", "policy_key"),
    ("f_scenario", "policy_key", "dim_policy", "policy_key"),
    ("f_scenario_band", "policy_key", "dim_policy", "policy_key"),
    ("f_sensitivity", "policy_key", "dim_policy", "policy_key"),
    ("f_scenario", "scenario_key", "dim_scenario", "scenario_key"),
    ("f_scenario_band", "scenario_key", "dim_scenario", "scenario_key"),
    ("f_rfm_segment", "segment_order", "dim_rfm_segment", "segment_order"),
    ("f_rfm_band_mix", "segment_order", "dim_rfm_segment", "segment_order"),
]

SORT_BY = {  # (table, column) -> sort-by column (docs/powerbi_guide.md §3)
    ("dim_month", "month_label"): "month_order", ("dim_price_band", "band_label"): "band_order",
    ("dim_price_band", "band_short"): "band_order", ("dim_policy", "policy_label"): "policy_order",
    ("dim_scenario", "scenario_label"): "scenario_order", ("dim_rfm_segment", "segment"): "segment_order",
    ("f_funnel_stage", "stage"): "stage_order", ("f_delay_curve", "window_label"): "window_order",
    ("f_repeat_window", "window_label"): "window_order", ("f_cohort", "offset_label"): "month_offset",
    ("f_cohort", "cohort_label"): "cohort_month_key", ("f_recovery_flow", "step"): "step_order",
    ("f_sensitivity", "lever"): "lever_order", ("f_sensitivity", "lever_value_label"): "lever_key",
    ("f_sensitivity", "rate_label"): "rate_bp", ("p_recovery_rate", "rate_label"): "rate_bp",
    ("p_cost", "cost_label"): "cost_key", ("p_discount", "discount_label"): "discount_bp",
    ("p_margin", "margin_label"): "margin_bp", ("f_propensity_decile", "decile_label"): "decile",
    ("f_brand", "brand_label"): "brand_order",
}

COLUMN_FORMATS = {
    **{("f_scenario", c): "#,0.00" for c in ["recovered_carts", "recovered_revenue", "recovered_revenue_ci_low",
                                            "recovered_revenue_ci_high", "net_contribution", "net_contribution_ci_low",
                                            "net_contribution_ci_high", "recovered_carts_ci_low", "recovered_carts_ci_high"]},
    ("f_scenario", "break_even_rate"): "0.000%",
    ("f_rfm_segment", "revenue_per_purchasing_session"): "#,0.00", ("f_rfm_segment", "median_revenue_per_buyer"): "#,0.00",
    ("f_rfm_segment", "mean_recency_days"): "0.0", ("f_rfm_segment", "mean_purchasing_sessions"): "0.00",
    ("p_cost", "cost_label"): "0.000", ("headline_metrics", "value"): "#,0.00",
}
VISIBLE_NUMERIC = set(COLUMN_FORMATS) | {("pbi_checks", "page"), ("pbi_checks", "expected"), ("f_funnel_stage", "stage_order")}

HIDDEN_MEASURES = {"Months in context", "All months in context", "Month filtered", "Price band filtered", "Policy selected",
                   "Recovery base available", "Selected recovery rate bp", "Assumptions at defaults",
                   "At a published scenario", "Daily bar colour", "Check status colour", "Sensitivity cell colour",
                   *(pe.check_part_name(k) for k in range(1, len(pe.check_actual_parts()) + 1))}
FOLDERS = {"all": "0 Periods and helpers", "1": "1 Executive overview", "2": "2 Conversion funnel", "3": "3 Cart abandonment",
           "4": "4 Customer analytics", "5": "5 Recovery opportunities", "6": "6 Checks"}

HYPO_TABLES = {"f_scenario", "f_scenario_band", "f_sensitivity", "p_recovery_rate", "p_cost", "p_discount", "p_margin",
               "dim_scenario"}
HYPO_MEASURES = {
    "Selected recovery rate", "Selected cost per message", "Selected discount rate", "Selected gross margin",
    "Recovered carts", "Recovered revenue", "Purchasing-session equivalent", "Implied relative uplift",
    "Share of observed revenue", "Message cost", "Discount cost", "Total cost", "Gross margin on recovered",
    "Net contribution", "Return on cost", "Cost per recovered cart", "Break-even recovery rate", "Scenario CI note",
    "Sensitivity net contribution", "Sensitivity break-even rate", "Recovered carts subtitle", "Recovered revenue CI label",
    "Net contribution CI label", "Sensitivity cell colour",
    *{f"{x} CI {s}" for x in ["Recovered carts", "Recovered revenue", "Total cost", "Net contribution"] for s in ["low", "high"]}}


def hidden_column(t: str, c: str, typ: str) -> bool:
    if (t, c) in VISIBLE_NUMERIC:
        return False
    if c == "funnel_key":
        return False                                   # the funnel slicer's label
    if re.search(r"(_key|_order|_bp)$", c) or c.endswith(("_d5", "_profile")) or c in {
            "is_default", "about", "eligible_rm", "is_primary", "is_published_scenario", "tolerance", "expect_blank",
            "filters", "measure", "start_utc", "end_utc"}:
        return True
    return typ in ("int", "number") and t.startswith(("f_", "p_", "headline"))


# ============================================================================ inputs

@dataclass
class Inputs:
    schema: pd.DataFrame
    data: dict[str, pd.DataFrame]          # every table as text (exact values)
    m_blocks: dict[str, str]
    commit: str
    data_root: str
    theme: dict


def read_inputs(pbi_dir: Path = PBI_DIR) -> Inputs:
    schema = pd.read_csv(pbi_dir / "data" / "_schema.csv", dtype=str, keep_default_na=False)
    data = {t: pd.read_csv(pbi_dir / "data" / f"{t}.csv", dtype=str, keep_default_na=False) for t in schema.table.unique()}
    m = (pbi_dir / "model" / "power_query.m").read_text(encoding="utf-8")
    blocks = dict(re.findall(r"// ===== (\w+) =====\n(let\n.*?\n    Typed)\n", m, re.S))
    root = re.search(r"//\s+(https://raw\.githubusercontent\.com/\S+/powerbi/data/)", m)
    root = root.group(1) if root else ""
    commit = re.search(r"/([0-9a-f]{40}|<commit>)/powerbi/data/$", root)
    theme = json.loads((pbi_dir / "theme.json").read_text(encoding="utf-8"))
    return Inputs(schema, data, blocks, commit.group(1) if commit else "", root, theme)


# ============================================================================ facts quoted in page text

def _d(v: str) -> Decimal:
    return Decimal(v)


def pct(v: str, places: int) -> str:
    return f"{(_d(v) * 100).quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)}%"


def count(v: str) -> str:
    return f"{int(_d(v)):,}"


def _date_range(dates: pd.Series) -> tuple[str, str]:
    d = pd.to_datetime(dates)
    lo, hi = d.min(), d.max()
    mon = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]   # locale- and OS-independent
    return tuple(f"{x.day} {mon[x.month - 1]} {x.year}" for x in (lo, hi))


def build_facts(inp: Inputs) -> dict[str, str]:
    """Every figure the page text quotes, formatted from the exported tables (no hand-typed numbers)."""
    hm = inp.data["headline_metrics"].set_index("metric_id").value
    band = inp.data["f_abandon_band"].set_index("band_order")
    brand = inp.data["f_brand"].set_index("brand")
    delay = inp.data["f_delay_curve"].set_index("window_label")
    base = inp.data["f_recovery_base"]
    msgs = base.groupby("policy_key").messages.apply(lambda s: sum(_d(v) for v in s))
    dd = inp.data["dim_date"]
    peak = _date_range(dd[dd.observed_period.str.startswith("observed peak")].date)
    trough = _date_range(dd[dd.observed_period.str.startswith("observed trough")].date)
    return {
        "session_conversion": pct(hm["session_conversion"], 2), "user_conversion": pct(hm["user_conversion"], 2),
        "abandonment_rate": pct(hm["abandonment_rate"], 2), "band5_value_share": pct(band.loc["5", "share_of_leakage"], 2),
        "one_time_share": pct(hm["one_time_buyer_share"], 2), "one_time_revenue_share": pct(hm["one_time_revenue_share"], 2),
        "unknown_brand_share": pct(brand.loc["unknown", "revenue_share"], 1),
        "other_brands_share": pct(brand.loc["other", "revenue_share"], 1),
        "recovered_users": count(hm["ordered_cross_session_recovered"]), "carting_users": count(hm["carting_users"]),
        "message_reduction": pct(str(1 - msgs["daily_bundle"] / msgs["per_cart"]), 2),
        "d14_share_of_60d": pct(delay.loc["14 days", "share_of_longest_window_conversions"], 1),
        "censored_carts": count(hm["censored_carts"]), "bought_before_removal": count(hm["bought_before_first_removal"]),
        "reminder_candidates": count(hm["rc_reminder_candidates"]),
        "default_cost": str(_d(hm["default_cost_per_message"]).quantize(Decimal("0.001"))),
        "default_discount": pct(hm["default_discount_rate"], 0), "default_margin": pct(hm["default_gross_margin"], 0),
        "peak_start": peak[0].split(" ")[0] if peak[0].split(" ")[1:] == peak[1].split(" ")[1:] else peak[0],
        "peak_end": peak[1],
        "trough_start": trough[0], "trough_end": trough[1],
    }


# ============================================================================ TMDL

def q(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) else "'" + name.replace("'", "''") + "'"


TMDL_TYPE = {"int": "int64", "number": "double", "date": "dateTime", "text": "string"}


def tmdl_table(t: str, cols: pd.DataFrame, m_block: str, measures: list) -> str:
    out = [f"table {q(t)}", f"\tlineageTag: {uid('table', t)}", ""]
    for name, page, fmt, expr, desc in measures:
        if desc:
            out.append(f"\t/// {desc}")
        lines = expr.split("\n")
        if len(lines) == 1:
            out.append(f"\tmeasure {q(name)} = {expr}")
        else:
            out.append(f"\tmeasure {q(name)} =")
            out += [f"\t\t\t{ln}" for ln in lines]
        if fmt:
            out.append(f"\t\tformatString: {fmt}")
        if name in HIDDEN_MEASURES:
            out.append("\t\tisHidden")
        out.append(f"\t\tdisplayFolder: {FOLDERS[page]}")
        out += [f"\t\tlineageTag: {uid('measure', name)}", ""]
    for c in cols.itertuples():
        out += [f"\tcolumn {q(c.column)}", f"\t\tdataType: {TMDL_TYPE[c.type]}"]
        fmt = COLUMN_FORMATS.get((t, c.column)) or ("yyyy-mm-dd" if c.type == "date" else None)
        if fmt:
            out.append(f"\t\tformatString: {fmt}")
        if hidden_column(t, c.column, c.type):
            out.append("\t\tisHidden")
        out.append(f"\t\tlineageTag: {uid('column', t, c.column)}")
        out.append(f"\t\tsummarizeBy: {'none' if c.type in ('int', 'number') else 'none'}")
        out.append(f"\t\tsourceColumn: {c.column}")
        if (t, c.column) in SORT_BY:
            out.append(f"\t\tsortByColumn: {q(SORT_BY[(t, c.column)])}")
        out.append("")
        out.append("\t\tannotation SummarizationSetBy = User")
        if c.type == "date":
            out.append("")
            out.append("\t\tannotation UnderlyingDateTimeDataType = Date")
        out.append("")
    out += [f"\tpartition {q(t)} = m", "\t\tmode: import", "\t\tsource ="]
    out += [f"\t\t\t\t{ln}" for ln in m_block.split("\n")]
    out += ["", "\tannotation PBI_ResultType = Table", ""]
    return "\n".join(out)


def tmdl_files(inp: Inputs) -> dict[str, str]:
    tables = list(inp.schema.table.unique())
    files = {
        "definition/database.tmdl": "database\n\tcompatibilityLevel: 1567\n",
        "definition/model.tmdl": "\n".join(
            ["model Model", "\tculture: en-US", "\tdefaultPowerBIDataSourceVersion: powerBI_V3", "\tsourceQueryCulture: en-US",
             "\tdataAccessOptions", "\t\tlegacyRedirects", "\t\treturnErrorValuesAsNull", "",
             "\tannotation __PBI_TimeIntelligenceEnabled = 0", "",
             "\tannotation PBI_QueryOrder = " + json.dumps(["DataRoot"] + tables, separators=(",", ":")), ""]
            + [f"ref table {q(t)}" for t in tables] + [""]),
        "definition/expressions.tmdl": "\n".join([
            f'expression DataRoot = "{inp.data_root}" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]',
            f"\tlineageTag: {uid('expression', 'DataRoot')}", "", "\tannotation PBI_ResultType = Text", ""]),
        "definition/relationships.tmdl": "\n".join(
            sum(([f"relationship {uid('rel', a, b, c, d)}", f"\tfromColumn: {q(a)}.{q(b)}", f"\ttoColumn: {q(c)}.{q(d)}", ""]
                 for a, b, c, d in RELATIONSHIPS), [])),
    }
    for t in tables:
        cols = inp.schema[inp.schema.table == t]
        meas = pe.all_measures() if t == "_measures" else []
        files[f"definition/tables/{t}.tmdl"] = tmdl_table(t, cols, inp.m_blocks.get(t, ""), meas)
    return files


# ============================================================================ PBIR helpers

def lit(v) -> dict:
    if isinstance(v, bool):
        s = "true" if v else "false"
    elif isinstance(v, (int, float)):
        s = f"{float(v):g}D"
    else:
        s = "'" + str(v).replace("'", "''") + "'"
    return {"expr": {"Literal": {"Value": s}}}


def solid(colour: str) -> dict:
    return {"solid": {"color": lit(colour)}}


@dataclass(frozen=True)
class F:
    """A field: a measure (table '_measures') or a column."""
    table: str
    name: str
    measure: bool = False

    @property
    def ref(self) -> str:
        return f"{self.table}.{self.name}"

    def expr(self, source: str | None = None) -> dict:
        src = {"Source": source} if source else {"Entity": self.table}
        return {("Measure" if self.measure else "Column"): {"Expression": {"SourceRef": src}, "Property": self.name}}


def Mx(name: str) -> F:
    return F("_measures", name, True)


def Cx(table: str, col: str) -> F:
    return F(table, col)


def measure_fill(m: F, metadata: str | None = None) -> dict:
    sel = {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}
    if metadata:
        sel["metadata"] = metadata
    return {"properties": {"fill": {"solid": {"color": {"expr": m.expr()}}}}, "selector": sel}


def _qlit(v) -> dict:
    return {"Literal": {"Value": f"{v}L" if isinstance(v, int) else "'" + str(v).replace("'", "''") + "'"}}


def query_filter(f: F, cond: str, values: list) -> dict:
    col = {"Column": {"Expression": {"SourceRef": {"Source": "s"}}, "Property": f.name}}
    if cond in ("in", "not in"):
        c = {"In": {"Expressions": [col], "Values": [[_qlit(v)] for v in values]}}
        c = {"Not": {"Expression": c}} if cond == "not in" else c
    else:
        c = {"Comparison": {"ComparisonKind": {">=": 2, "<=": 4, "=": 0}[cond], "Left": col, "Right": _qlit(values[0])}}
    return {"Version": 2, "From": [{"Name": "s", "Entity": f.table, "Type": 0}], "Where": [{"Condition": c}]}


def run(text: str, size: float = 10, bold: bool = False, colour: str = TEXT, url: str | None = None,
        font: str = "Segoe UI") -> dict:
    style = {"fontFamily": font, "fontSize": f"{size:g}pt", "color": colour}
    if bold:
        style["fontWeight"] = "bold"
    r = {"value": text, "textStyle": style}
    if url:
        r["url"] = url
    return r


def para(*runs: dict, align: str = "left") -> dict:
    return {"textRuns": list(runs), "horizontalTextAlignment": align}


@dataclass
class V:
    name: str
    vtype: str
    pos: tuple
    roles: dict = field(default_factory=dict)        # role -> [F | (F, display name)]
    title: str | None = None
    subtitle: str | F | None = None
    alt: str = ""
    hypo: bool = False
    chrome: bool = True                              # white card + border (False: plain text on the page)
    objects: dict = field(default_factory=dict)
    filters: list = field(default_factory=list)      # (F, cond, values)
    sort: list = field(default_factory=list)         # (F, "Ascending" | "Descending")
    paragraphs: list | None = None
    fill: str | None = None
    padding: int | None = None

    def fields(self) -> list[F]:
        out = []
        for items in self.roles.values():
            out += [i[0] if isinstance(i, tuple) else i for i in items]
        if isinstance(self.subtitle, F):
            out.append(self.subtitle)
        out += [f for f, *_ in self.filters] + [f for f, _ in self.sort]
        out += _fields_in(self.objects)
        return out

    def texts(self) -> list[str]:
        t = [self.title or "", self.subtitle if isinstance(self.subtitle, str) else "", self.alt]
        for items in self.roles.values():
            t += [i[1] for i in items if isinstance(i, tuple)]
        for p in self.paragraphs or []:
            t += [r["value"] for r in p["textRuns"]]
        return t

    def to_json(self, z: int, tab: int) -> dict:
        x, y, w, h = self.pos
        vis: dict = {"visualType": self.vtype}
        if self.roles:
            qs = {}
            for role, items in self.roles.items():
                projs = []
                for it in items:
                    f, disp = (it if isinstance(it, tuple) else (it, None))
                    p = {"field": f.expr(), "queryRef": f.ref, "nativeQueryRef": f.name}
                    if disp:
                        p["displayName"] = disp
                    projs.append(p)
                qs[role] = {"projections": projs}
            vis["query"] = {"queryState": qs}
            if self.sort:
                vis["query"]["sortDefinition"] = {"sort": [{"field": f.expr(), "direction": d} for f, d in self.sort],
                                                  "isDefaultSort": False}
        objs = dict(self.objects)
        if self.paragraphs is not None:
            objs["general"] = [{"properties": {"paragraphs": self.paragraphs}}]
        if objs:
            vis["objects"] = objs
        vco: dict = {"general": [{"properties": {"altText": lit(self.alt)}}]}
        if self.title:
            vco["title"] = [{"properties": {"show": lit(True), "text": lit(self.title), "titleWrap": lit(True),
                                            "fontSize": lit(9 if self.vtype == "slicer" else 11)}}]
        else:
            vco["title"] = [{"properties": {"show": lit(False)}}]
        if self.subtitle is not None:
            text = {"expr": self.subtitle.expr()} if isinstance(self.subtitle, F) else lit(self.subtitle)
            vco["subTitle"] = [{"properties": {"show": lit(True), "text": text, "titleWrap": lit(True),
                                               "fontSize": lit(9), "fontColor": solid(GREY)}}]
        if not self.chrome:
            vco["background"] = [{"properties": {"show": lit(False)}}]
            vco["border"] = [{"properties": {"show": lit(False)}}]
            vco["visualHeader"] = [{"properties": {"show": lit(False)}}]
        elif self.fill:
            vco["background"] = [{"properties": {"show": lit(True), "color": solid(self.fill), "transparency": lit(0)}}]
            vco["border"] = [{"properties": {"show": lit(False)}}]
            vco["visualHeader"] = [{"properties": {"show": lit(False)}}]
        if self.padding is not None:
            vco["padding"] = [{"properties": {"top": lit(self.padding), "bottom": lit(self.padding),
                                              "left": lit(8), "right": lit(8)}}]
        if self.hypo:
            vco["border"] = [{"properties": {"show": lit(True), "color": solid(ORANGE), "width": lit(2), "radius": lit(6)}}]
        vis["visualContainerObjects"] = vco
        vis["drillFilterOtherVisuals"] = True
        out = {"$schema": SCHEMA["visual"], "name": self.name,
               "position": {"x": x, "y": y, "z": z, "height": h, "width": w, "tabOrder": tab}, "visual": vis}
        if self.filters:
            out["filterConfig"] = {"filters": [
                {"name": f"{self.name}_f{i}", "field": f.expr(), "type": "Categorical" if c in ("in", "not in") else "Advanced",
                 "filter": query_filter(f, c, vals), "howCreated": "User"} for i, (f, c, vals) in enumerate(self.filters)]}
        return out


def _fields_in(obj) -> list[F]:
    """Measures used for conditional formatting inside objects."""
    out = []
    if isinstance(obj, dict):
        if "Measure" in obj and isinstance(obj["Measure"], dict) and "Property" in obj["Measure"]:
            src = obj["Measure"]["Expression"]["SourceRef"]
            if "Entity" in src:
                out.append(F(src["Entity"], obj["Measure"]["Property"], True))
        for v in obj.values():
            out += _fields_in(v)
    elif isinstance(obj, list):
        for v in obj:
            out += _fields_in(v)
    return out


# ---------------------------------------------------------------------------- visual builders

def textbox(name, pos, paragraphs, alt, fill=None) -> V:
    return V(name, "textbox", pos, paragraphs=paragraphs, alt=alt, chrome=bool(fill), fill=fill)


def card(name, pos, measure: F, title: str, subtitle: str | F | None, alt: str, hypo=False, size=20) -> V:
    return V(name, "card", pos, roles={"Values": [measure]}, title=title, subtitle=subtitle, alt=alt, hypo=hypo,
             objects={"labels": [{"properties": {"labelDisplayUnits": lit(1), "fontSize": lit(size), "color": solid(TEXT)}}],
                      "categoryLabels": [{"properties": {"show": lit(False)}}]})


def period_card(measure: str) -> V:
    v = card("hdr_period", (616, 6, 648, 28), Mx(measure), None, None, f"Period covered by this page ({measure}).", size=9)
    v.chrome = False
    return v


def slicer(name, pos, f: F, display: str, alt: str, mode="Dropdown", single=False, strict=False, default=None,
           horizontal=False, title=None, hypo=False) -> V:
    general = {}
    if horizontal:
        general["orientation"] = lit(1)
    if default is not None:
        general["filter"] = {"filter": query_filter(f, "in", [default])}
    objs = {"data": [{"properties": {"mode": lit(mode)}}],
            "selection": [{"properties": {"singleSelect": lit(single), "strictSingleSelect": lit(strict)}}],
            "header": [{"properties": {"show": lit(title is None and mode == "Dropdown"), "fontSize": lit(9)}}],
            "items": [{"properties": {"fontSize": lit(9)}}]}
    if general:
        objs["general"] = [{"properties": general}]
    v = V(name, "slicer", pos, roles={"Values": [(f, display)]}, title=title, alt=alt, hypo=hypo, objects=objs)
    v.padding = 4
    return v


def axes(labels=True, legend=False) -> dict:
    return {"labels": [{"properties": {"show": lit(labels)}}],
            "legend": [{"properties": {"show": lit(legend), "position": lit("Top")}}],
            "categoryAxis": [{"properties": {"showAxisTitle": lit(False)}}],
            "valueAxis": [{"properties": {"showAxisTitle": lit(False), "gridlineColor": solid("#E3E5E8")}}]}


def colour_all(c: str) -> list:
    return [{"properties": {"fill": solid(c)}}]


def series_colours(pairs: list[tuple[str, str]]) -> list:
    return [{"properties": {"fill": solid(c)}, "selector": {"metadata": f"_measures.{m}"}} for m, c in pairs]


def category_colours(f: F, pairs: list[tuple[str, str]]) -> list:
    return [{"properties": {"fill": solid(c)}, "selector": {"data": [{"scopeId": {"Comparison": {
        "ComparisonKind": 0, "Left": f.expr(), "Right": {"Literal": {"Value": "'" + v + "'"}}}}}]}} for v, c in pairs]


def gradient(m: F, lo: str, hi: str) -> list:
    rule = {"FillRule": {"Input": m.expr(), "FillRule": {"linearGradient2": {
        "min": {"color": {"Literal": {"Value": f"'{lo}'"}}}, "max": {"color": {"Literal": {"Value": f"'{hi}'"}}},
        "nullColoringStrategy": {"strategy": {"Literal": {"Value": "'noColor'"}}}}}}}
    return [{"properties": {"backColor": {"solid": {"color": {"expr": rule}}}},
             "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": m.ref}}]


def no_totals() -> dict:
    return {"subTotals": [{"properties": {"rowSubtotals": lit(False), "columnSubtotals": lit(False)}}]}


def footer(text: str) -> V:
    return textbox("ftr", (16, 698, 1248, 20), [para(run(text, 8, colour=GREY))], "Page footer: sources and caveats.")


def header(title: str, question: str, period: str) -> list[V]:
    return [textbox("hdr_title", (16, 4, 592, 32), [para(run(title, 18, font="Segoe UI Semibold"))], f"Page title: {title}."),
            textbox("hdr_question", (16, 36, 1248, 26), [para(run(question, 11, colour=GREY))], "The question this page answers."),
            period_card(period)]


# ============================================================================ pages

@dataclass
class Page:
    name: str
    display: str
    visuals: list[V]
    no_filter: list[tuple[str, str]] = field(default_factory=list)   # (source visual, target visual)


NOT_ORDERS_SHORT = "Purchasing sessions are not orders (the data has no order ID)."
PROPENSITY_TITLE = "Illustration: share of carts bought later without any reminder, by model score decile (test set)"
PROPENSITY_CAPTION = ("No reminders were sent in this data. A high score means a cart was likely to be bought anyway; it does "
                      "not mean a reminder would change the outcome. Which carts a reminder actually persuades can only be "
                      "measured by a randomised test (Day 11 A/B plan).")
BANNER = ("HYPOTHETICAL SCENARIOS. Recovery rates, message cost, discount and margin are assumptions, not measured campaign "
          "results. Recovered carts and revenue are what-if arithmetic, not actual or forecast revenue.")


def page1(fx: dict) -> Page:
    month = Cx("dim_month", "month_label")
    cw, cy = (1248 - 4 * 8) / 5, 132
    xs = [16 + i * (cw + 8) for i in range(5)]
    v = header("Executive overview", "How large is the business, and how did it move over the four months?", "Dataset period")
    v += [
        slicer("sl_month", (16, 72, 220, 52), month, "Month (UTC)", "Month filter for the cards and the revenue charts."),
        textbox("note_distinct", (244, 72, 612, 52), [para(run(
            "Visitors and buyers are distinct counts: they show for one month or all months only.", 9, colour=GREY))],
            "Note on distinct counts."),
        card("c_revenue", (xs[0], cy, cw, 88), Mx("Observed revenue"), "Observed revenue",
             "Positive purchase prices · one unit per row · currency as in source data",
             "Card: observed revenue for the selected months."),
        card("c_visitors", (xs[1], cy, cw, 88), Mx("Visitors"), "Visitors", "Distinct users",
             "Card: distinct visitors (blank for a partial multi-month selection)."),
        card("c_buyers", (xs[2], cy, cw, 88), Mx("Buyers"), "Buyers", "Distinct users with a valid purchase",
             "Card: distinct buyers (blank for a partial multi-month selection)."),
        card("c_psessions", (xs[3], cy, cw, 88), Mx("Purchasing sessions"), "Purchasing sessions",
             "Sessions with ≥1 valid purchase · not orders (no order ID in the data)",
             "Card: purchasing sessions, which are not orders."),
        card("c_sessconv", (xs[4], cy, cw, 88), Mx("Session conversion"), "Session conversion",
             Mx("Session conversion CI label"), "Card: session conversion with its 95% confidence interval."),
        V("ch_daily", "clusteredColumnChart", (16, 228, 816, 260),
          roles={"Category": [(Cx("dim_date", "date"), "Date (UTC)")], "Y": [Mx("Daily observed revenue")],
                 "Tooltips": [Mx("Daily purchasing sessions")]},
          title="Daily observed revenue (UTC)",
          subtitle=(f"Darker bars: observed peak {fx['peak_start']}–{fx['peak_end']} and trough {fx['trough_start']} – "
                    f"{fx['trough_end']} (labelled from the data; no cause assumed)."),
          alt="Column chart of observed revenue per UTC day; darker bars mark the observed peak and trough.",
          objects={**axes(labels=False), "dataPoint": [measure_fill(Mx("Daily bar colour"))]}),
        V("ch_monthly", "clusteredColumnChart", (840, 228, 424, 260),
          roles={"Category": [(month, "Month")], "Y": [Mx("Observed revenue")],
                 "Tooltips": [Mx("Revenue change vs previous month"), Mx("Purchasing sessions"),
                              Mx("Revenue per purchasing session")]},
          title="Monthly observed revenue (UTC)", subtitle="Tooltip: change vs previous month, purchasing sessions",
          alt="Column chart of observed revenue per month.", sort=[(month, "Ascending")],
          objects={**axes(), "dataPoint": colour_all(BLUE)}),
        V("ch_brands", "clusteredBarChart", (16, 496, 624, 196),
          roles={"Category": [(Cx("f_brand", "brand_label"), "Brand")], "Y": [Mx("Brand observed revenue")],
                 "Tooltips": [Mx("Brand revenue share")]},
          title="Top 10 brands by observed revenue (whole period)",
          subtitle=f"Brand unknown: {fx['unknown_brand_share']} of revenue · all other brands: {fx['other_brands_share']}.",
          alt="Bar chart of the ten named brands with the most observed revenue.",
          filters=[(Cx("f_brand", "brand"), "not in", ["other", "unknown"])],
          sort=[(Mx("Brand observed revenue"), "Descending")], objects={**axes(), "dataPoint": colour_all(BLUE)}),
        textbox("tx_findings", (648, 496, 616, 196), [
            para(run("Key findings", 11, bold=True)),
            para(run("Conversion: ", 10, bold=True), run(f"{fx['session_conversion']} of sessions include a valid purchase, and "
                                                          f"{fx['user_conversion']} of visitors buy.", 10)),
            para(run("Carts: ", 10, bold=True), run(f"{fx['abandonment_rate']} of eligible first carts aren't bought within 14 "
                                                    f"days. The highest price band (band 5) holds {fx['band5_value_share']} of "
                                                    "the value at risk.", 10)),
            para(run("Customers: ", 10, bold=True), run(f"{fx['one_time_share']} of buyers made one purchasing session; "
                                                        f"together they bring {fx['one_time_revenue_share']} of observed "
                                                        "revenue.", 10))],
            "Key findings: conversion, cart abandonment and one-time buyers.", fill="#FFFFFF"),
        footer("Source: reports/day04_kpis, day05_funnel. Purchasing sessions are not orders (no order ID in the data). "
               "Times in UTC. Currency as in source data."),
    ]
    return Page("p1_overview", "Executive overview", v, [("sl_month", "ch_brands")])


def page2(fx: dict) -> Page:
    fk, month = Cx("f_funnel_stage", "funnel_key"), Cx("dim_month", "month_label")
    band = Cx("dim_price_band", "band_label")
    v = header("Conversion funnel", "Where do sessions drop out between viewing, carting and buying?", "Dataset period")
    v += [
        slicer("sl_funnel", (16, 72, 640, 52), fk, "Funnel view", "Choose the funnel definition.", mode="Basic",
               single=True, strict=True, default=pe.FUNNEL_KEYS[("session", "nested")], horizontal=True),
        slicer("sl_month", (664, 72, 200, 52), month, "Month (UTC)", "Month filter for the monthly step-rate chart."),
        textbox("note_month", (872, 72, 392, 52), [para(run("The month filter applies to the monthly step-rate chart only.",
                                                            9, colour=GREY))], "Note on the month filter."),
        V("ch_funnel", "funnel", (16, 132, 640, 292),
          roles={"Category": [(Cx("f_funnel_stage", "stage"), "Stage")], "Y": [Mx("Funnel count")],
                 "Tooltips": [Mx("Funnel step conversion"), Mx("Funnel step drop-off"), Mx("Funnel conversion from first stage")]},
          title="Funnel for the selected view",
          subtitle=("Nested (presence): a session counts at a stage if it has those events at all. Chronological: each "
                    "step happens at or after the previous one."),
          alt="Funnel of sessions or users reaching each stage for the selected funnel view.",
          sort=[(Cx("f_funnel_stage", "stage"), "Ascending")],
          objects={"labels": [{"properties": {"show": lit(True)}}], "percentBarLabel": [{"properties": {"show": lit(True)}}],
                   "dataPoint": colour_all(BLUE)}),
        card("c_xsession", (664, 132, 600, 132), Mx("Cross-session recovery rate"), "Cross-session recovery",
             f"of carting users bought in a different, later session ({fx['recovered_users']} of {fx['carting_users']})",
             "Card: share of carting users who bought in a later, different session.", size=24),
        V("mx_methods", "pivotTable", (664, 272, 600, 152),
          roles={"Rows": [(Cx("f_funnel_stage", "stage_order"), "Stage")], "Columns": [(fk, "Funnel")],
                 "Values": [Mx("Funnel count")]},
          title="Does the order of steps matter? Sessions per stage",
          subtitle="Stage 1 = view, 2 = cart, 3 = valid purchase (nested vs chronological).",
          alt="Matrix comparing session counts per stage for the nested and chronological funnels.",
          filters=[(Cx("f_funnel_stage", "unit"), "in", ["session"])], objects=no_totals()),
        V("ch_steps", "lineChart", (16, 432, 640, 260),
          roles={"Category": [(month, "Month")], "Y": [Mx("View to cart"), Mx("Cart to purchase"), Mx("Session conversion")],
                 "Tooltips": [Mx("Session conversion CI low"), Mx("Session conversion CI high")]},
          title="Step conversion by month (sessions, UTC)", subtitle="Nested session steps · 95% CI of session conversion in the tooltip",
          alt="Line chart of view-to-cart, cart-to-purchase and session conversion by month.", sort=[(month, "Ascending")],
          objects={**axes(labels=False, legend=True), "dataPoint": series_colours(
              [("View to cart", BLUE), ("Cart to purchase", GREEN), ("Session conversion", PURPLE)]),
                   "seriesLabels": [{"properties": {"show": lit(True)}}]}),
        V("ch_bands", "clusteredBarChart", (664, 432, 600, 260),
          roles={"Category": [(band, "Price band")], "Y": [Mx("Price band purchase rate"), Mx("Rest of sessions purchase rate")],
                 "Tooltips": [Mx("Price band purchase rate CI low"), Mx("Price band purchase rate CI high")]},
          title="Purchase rate: sessions touching a price band vs all other sessions",
          subtitle=("The gap mainly reflects engagement: sessions that view more products touch more bands. Not a price "
                    "effect. 95% CI in the tooltip."),
          alt="Bar chart comparing the purchase rate of sessions touching each price band with all other sessions.",
          filters=[(Cx("dim_price_band", "band_order"), "<=", [5])], sort=[(band, "Ascending")],
          objects={**axes(legend=True), "dataPoint": series_colours(
              [("Price band purchase rate", BLUE), ("Rest of sessions purchase rate", GREY_BAR)])}),
        footer("Source: reports/day05_funnel. Rates: user-clustered bootstrap 95% CIs. Purchasing sessions are not orders."),
    ]
    nf = [("sl_month", t) for t in ["ch_funnel", "c_xsession", "mx_methods", "ch_bands"]]
    nf += [("sl_funnel", t) for t in ["mx_methods", "ch_steps", "ch_bands", "c_xsession"]]
    return Page("p2_funnel", "Conversion funnel", v, nf)


def page3(fx: dict) -> Page:
    bs, month = Cx("dim_price_band", "band_short"), Cx("dim_month", "month_label")
    cw = (1248 - 4 * 8) / 5
    xs = [16 + i * (cw + 8) for i in range(5)]
    v = header("Cart abandonment", "How many carts are left behind, how much value do they hold, and what happens after a "
                                   "removal?", "Abandonment period")
    v += [
        slicer("sl_band", (16, 72, 620, 52), bs, "Price band", "Price band filter.", mode="Basic", horizontal=True),
        slicer("sl_month", (644, 72, 200, 52), month, "Cart month (UTC)", "Cart month filter."),
        textbox("note_bxm", (852, 72, 412, 52), [para(run("Pick a band or a month: the outputs have no band × month breakdown.",
                                                          9, colour=GREY))], "Note: no band by month breakdown."),
        card("c_eligible", (xs[0], 132, cw, 88), Mx("Eligible carts"), "Eligible first carts",
             "First cart per user × product with 14 days of follow-up", "Card: eligible first carts."),
        card("c_abandon", (xs[1], 132, cw, 88), Mx("Abandonment rate"), "Abandonment rate", Mx("Abandonment rate CI label"),
             "Card: share of eligible first carts not bought within 14 days, with its 95% CI."),
        card("c_var", (xs[2], 132, cw, 88), Mx("Value at risk"), "Value at risk",
             "Upper bound: cart-time price of every abandoned cart. Not lost revenue.", "Card: value at risk (upper bound)."),
        card("c_removal", (xs[3], 132, cw, 88), Mx("Removal rate"), "Removal rate", "By price band only",
             "Card: share of eligible carts removed (blank when a month is selected)."),
        card("c_median", (xs[4], 132, cw, 88), Mx("Median hours to purchase"), "Median hours to purchase",
             "Carts bought within 14 days", "Card: median hours from cart to purchase."),
        V("ch_ab_band", "clusteredColumnChart", (16, 228, 408, 228),
          roles={"Category": [(bs, "Price band")], "Y": [Mx("Abandonment rate")],
                 "Tooltips": [Mx("Abandonment rate CI low"), Mx("Abandonment rate CI high"), Mx("Eligible carts")]},
          title="Abandonment rate by price band", subtitle="95% CI in the tooltip",
          alt="Column chart of the abandonment rate per price band.", sort=[(bs, "Ascending")],
          objects={**axes(), "dataPoint": colour_all(BLUE)}),
        V("ch_var_band", "clusteredColumnChart", (432, 228, 408, 228),
          roles={"Category": [(bs, "Price band")], "Y": [Mx("Value at risk")], "Tooltips": [Mx("Share of value at risk")]},
          title="Value at risk by price band (upper bound)", subtitle="Tooltip: share of all value at risk",
          alt="Column chart of value at risk per price band.", sort=[(bs, "Ascending")],
          objects={**axes(), "dataPoint": colour_all(BLUE)}),
        V("ch_delay", "lineChart", (848, 228, 416, 228),
          roles={"Category": [(Cx("f_delay_curve", "window_label"), "Window")], "Y": [Mx("Bought within window")]},
          title="Share of carts bought within each window",
          subtitle=(f"Each window uses only carts with that much follow-up. The 14-day window catches "
                    f"{fx['d14_share_of_60d']} of the purchases seen within 60 days."),
          alt="Line chart of the share of carts bought within 1 hour to 60 days.",
          sort=[(Cx("f_delay_curve", "window_label"), "Ascending")],
          objects={**axes(labels=False), "dataPoint": colour_all(BLUE)}),
        V("ch_ab_month", "clusteredColumnChart", (16, 464, 408, 228),
          roles={"Category": [(month, "Cart month")], "Y": [Mx("Abandonment rate")],
                 "Tooltips": [Mx("Abandonment rate CI low"), Mx("Abandonment rate CI high"), Mx("Eligible carts")]},
          title="Abandonment rate by cart month",
          subtitle=(f"January: only carts up to 17 Jan have 14 days of follow-up ({fx['censored_carts']} later carts are not "
                    "classified). 95% CI in the tooltip."),
          alt="Column chart of the abandonment rate per cart month.", sort=[(month, "Ascending")],
          objects={**axes(), "dataPoint": colour_all(BLUE)}),
        V("ch_removal", "clusteredBarChart", (432, 464, 408, 228),
          roles={"Y": [Mx("Bought after removing"), Mx("Bought, never removed")],
                 "Tooltips": [Mx("Bought after removing CI low"), Mx("Bought after removing CI high"),
                              Mx("Bought, never removed CI low"), Mx("Bought, never removed CI high")]},
          title="Removed carts are rarely bought later",
          subtitle=(f"Association, not cause. Purchases strictly after the first removal; {fx['bought_before_removal']} "
                    "removed carts bought before their first removal are not counted. 95% CIs in the tooltip."),
          alt="Bar chart comparing the later purchase rate of removed and never-removed carts.",
          objects={**axes(legend=True), "dataPoint": series_colours(
              [("Bought after removing", BLUE_DARK), ("Bought, never removed", BLUE_LIGHT)])}),
        V("tb_brands", "tableEx", (848, 464, 416, 228),
          roles={"Values": [(Cx("f_brand", "brand_label"), "Brand"), (Mx("Brand abandonment rate"), "Abandonment rate"),
                            (Mx("Brand value at risk"), "Value at risk"), (Mx("Brand share of value at risk"), "Share of value at risk")]},
          title="Brands: abandonment and value at risk", subtitle="Whole period · not affected by the filters above",
          alt="Table of abandonment rate and value at risk for the top brands, other brands and unknown brand.",
          sort=[(Mx("Brand value at risk"), "Descending")],
          objects={"total": [{"properties": {"totals": lit(False)}}]}),
        footer("Source: reports/day06_abandonment, day06_measurements. First cart per user × product; abandoned = not bought "
               "within 14 days; censored carts are never counted as abandoned."),
    ]
    nf = [(s, "tb_brands") for s in ["sl_band", "sl_month"]]
    return Page("p3_abandonment", "Cart abandonment", v, nf)


def page4(fx: dict) -> Page:
    seg = Cx("dim_rfm_segment", "segment")
    cw = (1248 - 3 * 8) / 4
    xs = [16 + i * (cw + 8) for i in range(4)]
    v = header("Customer analytics", "Do buyers come back, and which customer segments carry the revenue?",
               "RFM snapshot period")
    v += [
        slicer("sl_segment", (16, 72, 840, 52), seg, "RFM segment", "RFM segment filter for the profile table and the band mix.",
               mode="Basic", horizontal=True),
        textbox("note_seg", (864, 72, 400, 52), [para(run("The segment filter applies to the profile table and the price-band "
                                                          "mix. Segment rules: About & Checks page.", 9, colour=GREY))],
                "Note on the segment filter."),
        card("c_onetime", (xs[0], 132, cw, 88), Mx("One-time buyer share"), "One-time buyers", Mx("One-time buyers subtitle"),
             "Card: share of buyers with one purchasing session and their share of revenue."),
        card("c_repeat30", (xs[1], 132, cw, 88), Mx("Repeat within 30 days"), "Repeat within 30 days",
             Mx("Repeat within 30 days CI label"), "Card: share of buyers with a second purchasing session within 30 days."),
        card("c_median2", (xs[2], 132, cw, 88), Mx("Median days to second purchase"), "Median days to second purchase",
             "Among buyers who came back", "Card: median days to the second purchasing session."),
        card("c_octm1", (xs[3], 132, cw, 88), Mx("October cohort month +1 retention"), "October cohort, month +1 retention",
             Mx("October cohort month +1 retention CI label"), "Card: October cohort buyers who bought again the next month."),
        V("mx_cohort", "pivotTable", (16, 228, 408, 228),
          roles={"Rows": [(Cx("f_cohort", "cohort_label"), "Cohort")], "Columns": [(Cx("f_cohort", "offset_label"), "Month")],
                 "Values": [(Mx("Retention rate"), "Retention")]},
          title="Cohort retention (share of cohort buyers buying again)",
          subtitle="First-observed purchase cohorts (buyers active before Oct 2019 can't be identified).",
          alt="Heatmap of monthly retention by first-purchase cohort.",
          filters=[(Cx("f_cohort", "month_offset"), ">=", [1])],
          objects={**no_totals(), "values": gradient(Mx("Retention rate"), "#EAF3FE", BLUE_LIGHT)}),
        V("ch_repeat", "clusteredColumnChart", (432, 228, 408, 228),
          roles={"Category": [(Cx("f_repeat_window", "window_label"), "Window")], "Y": [Mx("Repeat purchase rate")],
                 "Tooltips": [Mx("Repeat purchase rate CI low"), Mx("Repeat purchase rate CI high")]},
          title="Second purchasing session within N days",
          subtitle="Only buyers observable for the full window (fewer for longer windows). 95% CI in the tooltip.",
          alt="Column chart of the repeat purchase rate within 7, 14, 30 and 60 days.",
          sort=[(Cx("f_repeat_window", "window_label"), "Ascending")], objects={**axes(), "dataPoint": colour_all(BLUE)}),
        V("mx_rf", "pivotTable", (848, 228, 416, 228),
          roles={"Rows": [(Cx("f_rfm_rf_grid", "r_label"), "Recency")], "Columns": [(Cx("f_rfm_rf_grid", "f_label"), "Frequency")],
                 "Values": [(Mx("R x F buyers"), "Buyers")]},
          title="Buyers by recency (R) and frequency (F) score", subtitle="R5 = most recent · F = purchasing sessions",
          alt="Heatmap of buyers by recency score and frequency group.",
          sort=[(Cx("f_rfm_rf_grid", "r_label"), "Descending")],
          objects={**no_totals(), "values": gradient(Mx("R x F buyers"), "#EAF3FE", BLUE_LIGHT)}),
        V("ch_segments", "clusteredBarChart", (16, 464, 408, 228),
          roles={"Category": [(seg, "Segment")], "Y": [Mx("Share of buyers"), Mx("Share of revenue")]},
          title="Segments: share of buyers vs share of revenue", alt="Bar chart of each segment's share of buyers and of revenue.",
          sort=[(seg, "Ascending")],
          objects={**axes(legend=True), "dataPoint": series_colours([("Share of buyers", BLUE_LIGHT),
                                                                      ("Share of revenue", BLUE_DARK)])}),
        V("tb_profile", "tableEx", (432, 464, 520, 228),
          roles={"Values": [(seg, "Segment"), (Mx("Segment buyers"), "Buyers"), (Mx("Revenue per buyer"), "Revenue per buyer"),
                            (Cx("f_rfm_segment", "median_revenue_per_buyer"), "Median revenue per buyer"),
                            (Cx("f_rfm_segment", "revenue_per_purchasing_session"), "Revenue per purchasing session"),
                            (Cx("f_rfm_segment", "mean_recency_days"), "Mean recency (days)"),
                            (Cx("f_rfm_segment", "mean_purchasing_sessions"), "Mean purchasing sessions")]},
          title="Segment profiles", subtitle="Revenue per purchasing session is not an order value.",
          alt="Table of buyers, revenue per buyer, recency and purchasing sessions for each RFM segment.",
          sort=[(seg, "Ascending")], objects={"total": [{"properties": {"totals": lit(False)}}]}),
        V("ch_bandmix", "hundredPercentStackedBarChart", (960, 464, 304, 228),
          roles={"Category": [(seg, "Segment")], "Series": [(Cx("dim_price_band", "band_short"), "Price band")],
                 "Y": [Mx("Segment revenue share by price band")]},
          title="Revenue mix by price band", alt="100% stacked bars of each segment's revenue by price band.",
          sort=[(seg, "Ascending")],
          objects={**axes(labels=False, legend=True), "dataPoint": category_colours(
              Cx("dim_price_band", "band_short"),
              list(zip(["Band 1", "Band 2", "Band 3", "Band 4", "Band 5", "No valid price"], BAND_COLOURS)))}),
        footer("Source: reports/day07_retention. Buyer = user with ≥1 valid purchase; purchasing occasion = purchasing session "
               "(not an order)."),
    ]
    nf = [("sl_segment", t) for t in ["mx_cohort", "ch_repeat", "mx_rf", "ch_segments"]]
    return Page("p4_customers", "Customer analytics", v, nf)


def page5(fx: dict) -> Page:
    pol = Cx("dim_policy", "policy_label")
    sw = (840 - 4 * 8) / 5
    sx = [424 + i * (sw + 8) for i in range(5)]
    cw = (840 - 3 * 8) / 4
    cx = [424 + i * (cw + 8) for i in range(4)]
    v = header("Recovery opportunities", "What could a cart reminder be worth, and under which assumptions does it pay?",
               "Recovery period")
    v += [
        textbox("banner", (16, 66, 1248, 28), [para(run("HYPOTHETICAL SCENARIOS. ", 9, bold=True),
                                                    run(BANNER.split("SCENARIOS. ", 1)[1], 9))],
                "Banner: everything on the right side of this page is hypothetical.", fill=ORANGE_FILL),
        V("ch_flow", "waterfallChart", (16, 100, 400, 236),
          roles={"Category": [(Cx("f_recovery_flow", "step"), "Step")], "Y": [Mx("Flow carts")]},
          title="Which carts could get a reminder? (observed)",
          subtitle=f"Total = reminder candidates ({fx['reminder_candidates']} carts)",
          alt="Waterfall from eligible first carts to reminder candidates.",
          sort=[(Cx("f_recovery_flow", "step"), "Ascending")],
          objects={"labels": [{"properties": {"show": lit(True)}}], "legend": [{"properties": {"show": lit(False)}}],
                   "categoryAxis": [{"properties": {"showAxisTitle": lit(False)}}],
                   "valueAxis": [{"properties": {"showAxisTitle": lit(False)}}],
                   "sentimentColors": [{"properties": {"increaseFill": solid(BLUE), "decreaseFill": solid(GREY_BAR),
                                                       "totalFill": solid(BLUE_DARK)}}]}),
        V("ch_messages", "clusteredBarChart", (16, 344, 400, 150),
          roles={"Category": [(pol, "Policy")], "Y": [Mx("Messages")]},
          title="Messages needed (observed)",
          subtitle=f"The daily bundle needs {fx['message_reduction']} fewer messages than one per cart.",
          alt="Bar chart of messages needed under each policy.", sort=[(pol, "Ascending")],
          objects={**axes(), "dataPoint": colour_all(BLUE)}),
        V("ch_propensity", "clusteredColumnChart", (16, 502, 400, 150),
          roles={"Category": [(Cx("f_propensity_decile", "decile_label"), "Score decile")],
                 "Y": [Mx("Decile later purchase rate")],
                 "Tooltips": [Mx("Cumulative share of later purchases"), Mx("Decile mean predicted")]},
          title=PROPENSITY_TITLE, subtitle=Mx("Propensity test period"),
          alt="Column chart of the share of test-set carts bought later without any reminder, by model score decile.",
          sort=[(Cx("f_propensity_decile", "decile_label"), "Ascending")],
          objects={**axes(labels=False), "dataPoint": colour_all(BLUE)}),
        textbox("tx_propensity", (16, 656, 400, 40), [para(run(PROPENSITY_CAPTION, 8, colour=GREY))],
                "Caption: propensity is not reminder persuadability."),
        textbox("tx_assumptions", (424, 100, 840, 18), [para(run("Assumptions (editable)", 10, bold=True, colour=ORANGE))],
                "Panel title for the assumptions."),
        slicer("sl_policy", (sx[0], 120, sw, 44), pol, "Message policy", "Message policy.", single=True, strict=True,
               default="Daily bundle", title="Assumption: message policy", hypo=True),
        slicer("sl_rate", (sx[1], 120, sw, 44), Cx("p_recovery_rate", "rate_label"), "Recovery rate",
               "Hypothetical recovery rate.", single=True, title="Assumption: recovery rate", hypo=True),
        slicer("sl_cost", (sx[2], 120, sw, 44), Cx("p_cost", "cost_label"), "Cost per message", "Hypothetical cost per message.",
               single=True, title="Assumption: cost per message", hypo=True),
        slicer("sl_discount", (sx[3], 120, sw, 44), Cx("p_discount", "discount_label"), "Discount", "Hypothetical discount.",
               single=True, title="Assumption: discount", hypo=True),
        slicer("sl_margin", (sx[4], 120, sw, 44), Cx("p_margin", "margin_label"), "Gross margin", "Hypothetical gross margin.",
               single=True, title="Assumption: gross margin", hypo=True),
        card("c_rcarts", (cx[0], 172, cw, 100), Mx("Recovered carts"), "Hypothetical: recovered carts",
             Mx("Recovered carts subtitle"), "Card: hypothetical recovered carts at the selected assumptions.", hypo=True, size=16),
        card("c_rrev", (cx[1], 172, cw, 100), Mx("Recovered revenue"), "Hypothetical: recovered revenue",
             Mx("Recovered revenue CI label"), "Card: hypothetical recovered revenue at the selected assumptions.", hypo=True,
             size=16),
        card("c_net", (cx[2], 172, cw, 100), Mx("Net contribution"), "Hypothetical: net contribution",
             Mx("Net contribution CI label"), "Card: hypothetical net contribution at the selected assumptions.", hypo=True,
             size=16),
        card("c_breakeven", (cx[3], 172, cw, 100), Mx("Break-even recovery rate"), "Hypothetical: break-even recovery rate",
             "Recovery rate at which net contribution = 0", "Card: hypothetical break-even recovery rate.", hypo=True, size=16),
        V("tb_scenarios", "tableEx", (424, 280, 600, 160),
          roles={"Values": [(Cx("dim_scenario", "scenario_label"), "Scenario"),
                            (Cx("f_scenario", "recovered_carts"), "Carts"),
                            (Cx("f_scenario", "recovered_revenue"), "Revenue"),
                            (Cx("f_scenario", "recovered_revenue_ci_low"), "Revenue CI low"),
                            (Cx("f_scenario", "recovered_revenue_ci_high"), "Revenue CI high"),
                            (Cx("f_scenario", "net_contribution"), "Net"),
                            (Cx("f_scenario", "net_contribution_ci_low"), "Net CI low"),
                            (Cx("f_scenario", "net_contribution_ci_high"), "Net CI high"),
                            (Cx("f_scenario", "break_even_rate"), "Break-even")]},
          title="Hypothetical: the three published scenarios (95% CI = sampling only)",
          subtitle=(f"Published Day 9 defaults: cost {fx['default_cost']} per message, discount {fx['default_discount']}, "
                    f"margin {fx['default_margin']}"),
          alt="Table of the three published recovery scenarios with 95% confidence intervals.",
          sort=[(Cx("dim_scenario", "scenario_label"), "Ascending")], hypo=True,
          objects={"total": [{"properties": {"totals": lit(False)}}]}),
        V("ch_rec_band", "clusteredBarChart", (1032, 280, 232, 160),
          roles={"Category": [(Cx("dim_price_band", "band_short"), "Band")], "Y": [Mx("Recovered revenue")]},
          title="Hypothetical: recovered revenue by price band at the selected rate",
          alt="Bar chart of hypothetical recovered revenue per price band.",
          sort=[(Cx("dim_price_band", "band_short"), "Ascending")], hypo=True,
          objects={**axes(), "dataPoint": colour_all(ORANGE)}),
        slicer("sl_lever", (424, 448, 400, 36), Cx("f_sensitivity", "lever"), "Lever", "Sensitivity lever.", mode="Basic",
               single=True, strict=True, default="Cost per message", horizontal=True, title="Assumption: lever to vary",
               hypo=True),
        textbox("note_grid", (832, 448, 432, 36), [para(run("Grid cells come from the published Day 9 sensitivity grid; the "
                                                            "other assumptions stay at the defaults.", 8, colour=GREY))],
                "Note on the sensitivity grid."),
        V("mx_sens", "pivotTable", (424, 488, 840, 204),
          roles={"Rows": [(Cx("f_sensitivity", "rate_label"), "Recovery rate")],
                 "Columns": [(Cx("f_sensitivity", "lever_value_label"), "Lever value")],
                 "Values": [(Mx("Sensitivity net contribution"), "Net contribution")]},
          title=("Hypothetical: net contribution by recovery rate and lever (published Day 9 grid; other assumptions at "
                 "defaults)"),
          subtitle="Red: below 0 · grey: 0 · blue: above 0",
          alt="Matrix of hypothetical net contribution for each recovery rate and lever value.", hypo=True,
          objects={**no_totals(), "values": [{"properties": {"backColor": {"solid": {"color": {"expr": Mx(
              "Sensitivity cell colour").expr()}}}}, "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}],
                                                                   "metadata": "_measures.Sensitivity net contribution"}}]}),
        footer("Source: reports/day09_recovery, day08_propensity. Dataset: 1 Oct 2019 – 31 Jan 2020; recovery analysis: first "
               "carts 1 Oct 2019 – 17 Jan 2020. Carts are not orders. Value is at cart-time price (an upper bound). The same "
               "recovery rate is assumed for both policies."),
    ]
    nf = [("sl_policy", "ch_messages")]
    nf += [("sl_lever", t) for t in ["ch_flow", "ch_messages", "ch_propensity", "c_rcarts", "c_rrev", "c_net",
                                     "c_breakeven", "tb_scenarios", "ch_rec_band"]]
    return Page("p5_recovery", "Recovery opportunities", v, nf)


def about_paragraphs(inp: Inputs) -> list[dict]:
    rules = inp.data["dim_rfm_segment"]
    P = lambda *r: para(*r)   # noqa: E731
    out = [
        P(run("About this dashboard", 12, bold=True)),
        P(run("End-to-end analysis of REES46 e-commerce clickstream data (cosmetics shop, Kaggle), 1 Oct 2019 – 31 Jan 2020. "
              "Times are UTC; currency as in source data. Python and DuckDB calculate every figure; this report only adds "
              "published tables up or divides one by another.", 9)),
        P(run("Definitions", 10, bold=True)),
        P(run("Observed revenue: ", 9, bold=True), run("sum of positive purchase prices, one unit per purchase row (the data has "
                                                       "no quantity column).", 9)),
        P(run("Purchasing sessions: ", 9, bold=True), run("sessions with ≥1 valid purchase. They are not orders: the data has "
                                                          "no order ID.", 9)),
        P(run("Abandonment: ", 9, bold=True), run("an eligible first cart (per user × product) not bought within 14 days; carts "
                                                  "without 14 days of follow-up are never counted as abandoned.", 9)),
        P(run("Value at risk: ", 9, bold=True), run("cart-time price of every abandoned cart; an upper bound, not lost revenue.",
                                                    9)),
        P(run("Recovery scenarios: ", 9, bold=True), run("what-if arithmetic on observed abandoned carts. Recovery rate, cost, "
                                                         "discount and margin are assumptions.", 9)),
        P(run("RFM segments: ", 9, bold=True), run("; ".join(f"{r.segment} = {r.rule}" for r in rules.itertuples()) + ".", 9)),
        P(run("Limitations", 10, bold=True)),
    ]
    lims = ["No order ID or quantity column: purchasing sessions stand in for orders, and revenue assumes one unit per "
            "purchase row.", "Value at risk is an upper bound at cart-time price.", "Purchases after day 14 count as abandoned.",
            "Recovery rates, cost, discount and margin are assumptions; their CIs reflect sampling only.",
            "Propensity ranks the chance of a purchase without a reminder; it doesn't measure persuadability.",
            "Cohorts are left-censored (buyers active before Oct 2019 are unknown).", "Price bands are bands of product median price."]
    out += [P(run(f"{i}. {t}", 9)) for i, t in enumerate(lims, 1)]
    out += [P(run("Links: ", 9, bold=True), run("GitHub repository", 9, colour=BLUE, url=REPO_URL), run(" · ", 9),
              run("metric definitions", 9, colour=BLUE, url=f"{REPO_URL}/blob/main/docs/metric_definitions.md"), run(" · ", 9),
              run("findings notes", 9, colour=BLUE, url=f"{REPO_URL}/tree/main/reports"))]
    return out


def page6(inp: Inputs) -> Page:
    v = header("About & Checks", "What do the figures mean, and does the dashboard reproduce the published outputs?",
               "Dataset period")
    v += [
        textbox("tx_about", (16, 72, 620, 620), about_paragraphs(inp), "About the data, definitions and limitations.",
                fill="#FFFFFF"),
        card("c_checks", (644, 72, 620, 72), Mx("Checks summary"), "Reconciliation", None,
             "Card: how many of the reconciliation checks pass.", size=16),
        V("tb_checks", "tableEx", (644, 152, 620, 400),
          roles={"Values": [(Cx("pbi_checks", "check_id"), "Check"), (Cx("pbi_checks", "page"), "Page"),
                            (Cx("pbi_checks", "description"), "Description"), (Cx("pbi_checks", "expected"), "Expected"),
                            (Mx("Check actual"), "Actual (DAX)"), (Mx("Check status"), "Status"),
                            (Cx("pbi_checks", "source"), "Source")]},
          title="Reconciliation checks: each DAX measure under fixed filters vs the published CSV value",
          alt="Table of every reconciliation check with expected value, DAX value and PASS or FAIL status.",
          sort=[(Cx("pbi_checks", "check_id"), "Ascending")],
          objects={"total": [{"properties": {"totals": lit(False)}}],
                   "values": [{"properties": {"fontColor": {"solid": {"color": {"expr": Mx("Check status colour").expr()}}}},
                               "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}],
                                            "metadata": "_measures.Check status"}}]}),
        V("tb_periods", "tableEx", (644, 560, 410, 132),
          roles={"Values": [(Cx("dim_period", "label"), "Periods")]}, title="Periods covered",
          alt="Table of the dataset and analysis periods.", objects={"total": [{"properties": {"totals": lit(False)}}]}),
        V("tb_dq", "tableEx", (1062, 560, 202, 132),
          roles={"Values": [(Cx("headline_metrics", "label"), "Data quality"), (Cx("headline_metrics", "value"), "Value")]},
          title="Excluded purchases (price ≤ 0)", alt="Table of purchase rows with a non-positive price and their summed value.",
          filters=[(Cx("headline_metrics", "metric_id"), "in", ["nonpositive_purchase_rows", "nonpositive_purchase_value"])],
          objects={"total": [{"properties": {"totals": lit(False)}}]}),
        footer("Source: powerbi/data/pbi_checks.csv (generated from reports/day04–day09). Every check must read PASS before "
               "screenshots, PDF or publishing."),
    ]
    return Page("p6_about", "About & Checks", v)


def pages(inp: Inputs, fx: dict) -> list[Page]:
    return [page1(fx), page2(fx), page3(fx), page4(fx), page5(fx), page6(inp)]


# ============================================================================ report files

def report_files(inp: Inputs, pgs: list[Page]) -> dict[str, dict]:
    files = {
        "definition.pbir": {"$schema": SCHEMA["pbir"], "version": "4.0",
                            "datasetReference": {"byPath": {"path": f"../{NAME}.SemanticModel"}}},
        "definition/version.json": {"$schema": SCHEMA["version"], "version": "2.0.0"},
        "definition/report.json": {
            "$schema": SCHEMA["report"],
            "themeCollection": {"customTheme": {"name": THEME_FILE, "reportVersionAtImport": VERSIONS,
                                                "type": "RegisteredResources"}},
            "resourcePackages": [{"name": "RegisteredResources", "type": "RegisteredResources",
                                  "items": [{"name": THEME_FILE, "path": THEME_FILE, "type": "CustomTheme"}]}],
            "settings": {"useStylableVisualContainerHeader": True, "exportDataMode": "AllowSummarized",
                         "defaultDrillFilterOtherVisuals": True, "allowChangeFilterTypes": True, "useEnhancedTooltips": True,
                         "useDefaultAggregateDisplayName": True}},
        "definition/pages/pages.json": {"$schema": SCHEMA["pages"], "pageOrder": [p.name for p in pgs],
                                        "activePageName": pgs[0].name},
        f"StaticResources/RegisteredResources/{THEME_FILE}": inp.theme,
        ".platform": {"$schema": SCHEMA["platform"], "metadata": {"type": "Report", "displayName": NAME},
                      "config": {"version": "2.0", "logicalId": uid("item", "report")}},
    }
    for p in pgs:
        page = {"$schema": SCHEMA["page"], "name": p.name, "displayName": p.display, "displayOption": "FitToPage",
                "height": H, "width": W}
        if p.no_filter:
            page["visualInteractions"] = [{"source": s, "target": t, "type": "NoFilter"} for s, t in p.no_filter]
        files[f"definition/pages/{p.name}/page.json"] = page
        order = sorted(range(len(p.visuals)), key=lambda i: (p.visuals[i].pos[1], p.visuals[i].pos[0]))
        tab = {i: k for k, i in enumerate(order)}
        for i, vis in enumerate(p.visuals):
            files[f"definition/pages/{p.name}/visuals/{vis.name}/visual.json"] = vis.to_json(z=i * 1000, tab=tab[i] * 1000)
    return files


def project_files(inp: Inputs, pgs: list[Page]) -> dict[str, str]:
    out: dict[str, str] = {}
    dump = lambda o: json.dumps(o, indent=2, ensure_ascii=False) + "\n"   # noqa: E731
    out[f"{NAME}.pbip"] = dump({"$schema": SCHEMA["pbip"], "version": "1.0",
                                "artifacts": [{"report": {"path": f"{NAME}.Report"}}],
                                "settings": {"enableAutoRecovery": True}})
    sm = f"{NAME}.SemanticModel"
    out[f"{sm}/definition.pbism"] = dump({"$schema": SCHEMA["pbism"], "version": "4.2", "settings": {}})
    out[f"{sm}/.platform"] = dump({"$schema": SCHEMA["platform"], "metadata": {"type": "SemanticModel", "displayName": NAME},
                                   "config": {"version": "2.0", "logicalId": uid("item", "model")}})
    out[f"{sm}/.pbi/editorSettings.json"] = dump({"$schema": SCHEMA["editor"], "autodetectRelationships": False,
                                                  "relationshipImportEnabled": False, "relationshipRefreshEnabled": False,
                                                  "typeDetectionEnabled": False, "parallelQueryLoading": True,
                                                  "runBackgroundAnalysis": False})
    for k, v in tmdl_files(inp).items():
        out[f"{sm}/{k}"] = v
    for k, v in report_files(inp, pgs).items():
        out[f"{NAME}.Report/{k}"] = dump(v)
    return out


# ============================================================================ validations

@dataclass
class Check:
    name: str
    problems: list

    @property
    def ok(self) -> bool:
        return not self.problems


def _overlap(a, b) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


ORDER_WORDS = re.compile(r"\b(orders?|AOV|average order value|estimated revenue)\b", re.I)
ALLOWED_ORDER_PHRASES = re.compile(r"\bnot (?:an? )?orders?\b|\bnot an order value\b|\bstand in for orders\b|"
                                   r"\b(?:the )?order of steps\b|\border ID\b", re.I)


def validate(inp: Inputs, pgs: list[Page], files: dict[str, str], fx: dict) -> list[Check]:
    out: list[Check] = []
    add = lambda name, probs: out.append(Check(name, list(probs)))   # noqa: E731
    schema, data = inp.schema, inp.data
    tables = list(schema.table.unique())
    cols = {(r.table, r.column): r.type for r in schema.itertuples()}
    measures = {m[0] for m in pe.all_measures()}

    # --- inputs and model
    add("data root is pinned to a 40-character commit of this repository",
        [] if re.fullmatch(r"[0-9a-f]{40}", inp.commit) and inp.data_root.startswith(
            f"https://raw.githubusercontent.com/{pe.REPO_PATH}/") else [f"DataRoot = {inp.data_root!r}"])
    add("one M query per table, copied verbatim from powerbi/model/power_query.m",
        [t for t in tables if t not in inp.m_blocks or f"Web.Contents(DataRoot & \"{t}.csv\")" not in inp.m_blocks[t]]
        + [t for t in inp.m_blocks if t not in tables])
    add("every table in _schema.csv has a TMDL file with the same columns",
        [t for t in tables if f"{NAME}.SemanticModel/definition/tables/{t}.tmdl" not in files])
    add("row data present for every table", [t for t in tables if len(data[t]) == 0])
    add("18 relationships, each between existing columns",
        ([] if len(RELATIONSHIPS) == 18 and len(set(RELATIONSHIPS)) == 18 else ["count"])
        + [r for r in RELATIONSHIPS if (r[0], r[1]) not in cols or (r[2], r[3]) not in cols])
    probs = []
    for a, b, c, d in RELATIONSHIPS:
        one = data[c][d]
        if one.duplicated().any() or (one == "").any():
            probs.append(f"{c}[{d}] not unique / blank")
        many = set(data[a][b]) - {""}
        if not many <= set(one):
            probs.append(f"{a}[{b}] has keys missing from {c}[{d}]: {sorted(many - set(one))[:3]}")
        if cols[(a, b)] != cols[(c, d)]:
            probs.append(f"type mismatch {a}[{b}] vs {c}[{d}]")
    add("relationship keys: one side unique and non-blank, many side contained in it, same type", probs)
    probs = []
    for (t, c), s in SORT_BY.items():
        if (t, c) not in cols or (t, s) not in cols:
            probs.append(f"{t}[{c}] / [{s}] missing")
            continue
        if data[t].groupby(c)[s].nunique().max() > 1:
            probs.append(f"{t}[{c}] has more than one [{s}] value for a label")
    add("sort-by columns: one sort value per label (Power BI refuses the refresh otherwise)", probs)
    am = pe.all_measures()
    add("every measure from src/powerbi_export.py is in the model with its expression and format",
        [] if len(am) == len(measures) and all(f"measure {q(n)} " in files[f"{NAME}.SemanticModel/definition/tables/_measures.tmdl"]
                                               for n, *_ in am) else ["measure set differs"])
    add("hidden helper measures exist", sorted(HIDDEN_MEASURES - measures))
    add(f"every measure expression is at most {pe.MAX_MEASURE_CHARS} characters (Desktop compiled only the first 8,192 "
        "characters of a longer one)", [f"{n}: {len(e)}" for n, _p, _f, e, _d in am if len(e) > pe.MAX_MEASURE_CHARS])
    add("hypothetical measure list refers to existing measures", sorted(HYPO_MEASURES - measures))
    add("column formats refer to existing columns", [k for k in COLUMN_FORMATS if k not in cols])

    # --- report structure
    probs = []
    for p in pgs:
        names = [v.name for v in p.visuals]
        if len(names) != len(set(names)) or any(len(n) > 50 for n in names) or len(p.name) > 50:
            probs.append(f"{p.name}: duplicate or long names")
        for s, t in p.no_filter:
            if s not in names or t not in names:
                probs.append(f"{p.name}: interaction {s} -> {t} refers to a missing visual")
    add("visual and page names unique (≤ 50 characters); interactions refer to existing visuals", probs)
    probs = []
    for p in pgs:
        for v in p.visuals:
            for f in v.fields():
                if (f.measure and f.name not in measures) or (not f.measure and (f.table, f.name) not in cols):
                    probs.append(f"{p.name}/{v.name}: {f.ref}")
    add("every field used by a visual exists in the model", probs)
    probs = []
    for p in pgs:
        for v in p.visuals:
            x, y, w, h = v.pos
            if x < 0 or y < 0 or x + w > W + 1e-9 or y + h > H + 1e-9:
                probs.append(f"{p.name}/{v.name} outside the canvas")
        for i, a in enumerate(p.visuals):
            for b in p.visuals[i + 1:]:
                if _overlap(a.pos, b.pos):
                    probs.append(f"{p.name}: {a.name} overlaps {b.name}")
    add("every visual inside the 1280 × 720 canvas, no overlapping visuals", probs)
    add("every page has a title, the question, its period measure and a footer",
        [p.name for p in pgs if not {"hdr_title", "hdr_question", "hdr_period", "ftr"} <= {v.name for v in p.visuals}])
    expected_period = {"p1_overview": "Dataset period", "p2_funnel": "Dataset period", "p3_abandonment": "Abandonment period",
                       "p4_customers": "RFM snapshot period", "p5_recovery": "Recovery period", "p6_about": "Dataset period"}
    add("each page header shows its own period",
        [p.name for p in pgs if next(v for v in p.visuals if v.name == "hdr_period").roles["Values"][0].name
         != expected_period[p.name]])
    add("six pages in the planned order", [] if [p.display for p in pgs] == [
        "Executive overview", "Conversion funnel", "Cart abandonment", "Customer analytics", "Recovery opportunities",
        "About & Checks"] else [str([p.display for p in pgs])])
    add("every visual has alt text", [f"{p.name}/{v.name}" for p in pgs for v in p.visuals if not v.alt.strip()])

    # --- observed vs hypothetical
    probs = []
    for p in pgs:
        for v in p.visuals:
            hyp = any((f.measure and f.name in HYPO_MEASURES) or (not f.measure and f.table in HYPO_TABLES) for f in v.fields())
            if hyp and p.name != "p5_recovery":
                probs.append(f"{p.name}/{v.name}: hypothetical field outside page 5")
            if hyp and not v.hypo:
                probs.append(f"{p.name}/{v.name}: hypothetical field without the orange border")
            if hyp and not (v.title or "").startswith(("Hypothetical:", "Assumption:")):
                probs.append(f"{p.name}/{v.name}: title must start 'Hypothetical:' or 'Assumption:'")
            if hyp and v.pos[0] < 424:
                probs.append(f"{p.name}/{v.name}: hypothetical visual outside the right-hand panel")
            if v.hypo and not hyp and not (v.title or "").startswith("Assumption:"):
                probs.append(f"{p.name}/{v.name}: orange border on an observed visual")
    add("hypothetical visuals: page 5 right panel only, orange border, title 'Hypothetical:' / 'Assumption:'", probs)
    p5 = next(p for p in pgs if p.name == "p5_recovery")
    pv = {v.name: v for v in p5.visuals}
    add("page 5: banner and both periods (recovery in the header, dataset in the footer)",
        [] if BANNER.split("SCENARIOS. ", 1)[1] in " ".join(pv["banner"].texts())
        and "Dataset: 1 Oct 2019 – 31 Jan 2020" in " ".join(pv["ftr"].texts())
        and "recovery analysis: first carts 1 Oct 2019 – 17 Jan 2020" in " ".join(pv["ftr"].texts()) else ["missing"])
    add("propensity illustration: exact title, test-period subtitle and caption",
        [] if pv["ch_propensity"].title == PROPENSITY_TITLE and pv["ch_propensity"].subtitle == Mx("Propensity test period")
        and pv["tx_propensity"].texts()[-1] == PROPENSITY_CAPTION else ["wording differs"])
    probs = []
    for p in pgs:
        for v in p.visuals:
            for t in v.texts():
                if re.search(r"\b(persuad\w*|respond\w*)\b", t, re.I) and v.name not in {"tx_propensity", "tx_about"}:
                    probs.append(f"{p.name}/{v.name}: {t[:60]}")
    add("persuadability is only mentioned in the propensity caption and the limitations", probs)

    # --- labels and text
    probs = []
    for p in pgs:
        for v in p.visuals:
            for t in v.texts():
                if ORDER_WORDS.search(ALLOWED_ORDER_PHRASES.sub("", t)):
                    probs.append(f"{p.name}/{v.name}: {t[:70]}")
    add("no label calls purchasing sessions orders, no AOV, no 'estimated revenue'", probs)
    p1 = {v.name: v for v in pgs[0].visuals}
    add("page 1 labels: 'Observed revenue' and 'Purchasing sessions' (explained as not orders)",
        [] if p1["c_revenue"].title == "Observed revenue" and p1["c_psessions"].title == "Purchasing sessions"
        and "not orders" in p1["c_psessions"].subtitle else ["labels differ"])
    probs = []
    alltext = " ".join(t for p in pgs for v in p.visuals for t in v.texts())
    for k, val in fx.items():
        if val not in alltext:
            probs.append(f"fact {k} = {val} not used")
    add("figures quoted in page text are formatted from the exported tables", probs)
    probs = []
    for p in pgs:
        for v in p.visuals:
            for t in v.texts():
                for num in NUM.findall(t):
                    if num not in alltext_allowed(fx):
                        probs.append(f"{p.name}/{v.name}: {num}")
    add("no other figure is typed into page text", sorted(set(probs)))

    # --- files
    probs = []
    for k, v in files.items():
        if k.endswith((".json", ".pbir", ".pbism", ".pbip", ".platform")):
            try:
                json.loads(v)
            except ValueError as e:
                probs.append(f"{k}: {e}")
        if pe.PATH_PAT.search(v):
            probs.append(f"{k}: absolute path or e-mail")
    add("every JSON file parses; no absolute paths or e-mail addresses in any file", probs)
    return out


NUM = re.compile(r"(?<![A-Za-z_\d])\d+(?:[.,]\d+)*%?")
# Numbers in page text that are definitions, not results: windows (1 hour, 14 / 30 / 60 days), the period dates,
# "≥1 valid purchase", "95% CI", "net contribution = 0", score R5, list numbering, "Day 9" / "Day 11", "top 10 brands"
# (decision D3), "100% stacked".
STRUCTURAL_NUMBERS = {"0", "1", "2", "3", "4", "5", "6", "7", "9", "10", "11", "14", "17", "30", "31", "60", "95%", "100%",
                      "2019", "2020"}


def alltext_allowed(fx: dict) -> set[str]:
    allowed = set(STRUCTURAL_NUMBERS)
    for v in fx.values():
        allowed |= set(NUM.findall(v))
    return allowed


# ============================================================================ JSON schema validation (optional)

def schema_check(files: dict[str, str], schemas: Path) -> Check:
    """Validate every JSON file against Microsoft's published schemas (a local clone of microsoft/json-schemas)."""
    import jsonschema
    from referencing import Registry, Resource

    base = "https://developer.microsoft.com/json-schemas/"
    root = schemas / "fabric"

    def retrieve(uri: str):
        rel = uri[len(base):] if uri.startswith(base) else None
        if rel is None:
            raise LookupError(uri)
        return Resource.from_contents(json.loads((schemas / rel).read_text(encoding="utf-8")))

    registry = Registry(retrieve=retrieve)
    probs = []
    n = 0
    for k, v in files.items():
        if not k.endswith((".json", ".pbir", ".pbism", ".pbip", ".platform")) or "RegisteredResources" in k:
            continue
        doc = json.loads(v)
        sch = doc.get("$schema")
        if not sch:
            probs.append(f"{k}: no $schema")
            continue
        rel = sch[len(base):]
        if not (schemas / rel).exists():
            probs.append(f"{k}: schema not found locally ({rel})")
            continue
        s = json.loads((schemas / rel).read_text(encoding="utf-8"))
        validator = jsonschema.Draft7Validator(s, registry=registry) if "draft-07" in s.get("$schema", "") else \
            jsonschema.validators.validator_for(s)(s, registry=registry)
        errs = sorted(validator.iter_errors(doc), key=lambda e: list(e.path))
        probs += [f"{k}: {'/'.join(map(str, e.path))}: {e.message[:120]}" for e in errs[:3]]
        n += 1
    _ = root
    return Check(f"{n} JSON files validate against Microsoft's published schemas", probs)


# ============================================================================ build

def build(pbi_dir: Path = PBI_DIR, out_dir: Path | None = None, report: Path | None = REPORT,
          schemas: Path | None = None) -> tuple[bool, list[Check]]:
    out_dir = out_dir or pbi_dir
    inp = read_inputs(pbi_dir)
    fx = build_facts(inp)
    pgs = pages(inp, fx)
    files = project_files(inp, pgs)
    results = validate(inp, pgs, files, fx)
    if schemas is not None:
        results.append(schema_check(files, schemas))
    ok = all(c.ok for c in results)
    if report is not None:
        write_report(report, results, ok, files, pgs, schemas is not None)
    if not ok:
        return False, results
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for k, v in files.items():
            p = tmp / k
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(v, encoding="utf-8", newline="\n")
        out_dir.mkdir(parents=True, exist_ok=True)
        for item in [f"{NAME}.SemanticModel", f"{NAME}.Report"]:
            if (out_dir / item).exists():
                shutil.rmtree(out_dir / item)
            shutil.copytree(tmp / item, out_dir / item)
        shutil.copy2(tmp / f"{NAME}.pbip", out_dir / f"{NAME}.pbip")
    return True, results


def write_report(path: Path, results: list[Check], ok: bool, files: dict, pgs: list[Page], schemas_used: bool) -> None:
    n_ok = sum(c.ok for c in results)
    nvis = sum(len(p.visuals) for p in pgs)
    lines = ["# Day 10: Power BI project (PBIP)", "",
             f"**Validation: {'PASS' if ok else 'FAILED'} ({n_ok}/{len(results)} checks).** "
             + (f"Project written to `powerbi/{NAME}.pbip` (+ `.SemanticModel`, `.Report`)." if ok else "Nothing was written."),
             "", "Generated by `python -m src.powerbi_project` from the validated export only (`powerbi/data`, "
             "`powerbi/model/power_query.m`, the measure list, `powerbi/theme.json`). No figure is calculated here; text that "
             "quotes a figure takes it from the exported tables.", "",
             f"Pages: {len(pgs)} · visuals: {nvis} · files: {len(files)} · measures: {len(pe.all_measures())} · "
             f"relationships: {len(RELATIONSHIPS)}.", "",
             ("JSON schema validation: run against Microsoft's published schemas." if schemas_used else
              "JSON schema validation: not run in this build (pass `--schemas` with a clone of microsoft/json-schemas)."), "",
             "The reconciliation itself (96 checks) runs in Power BI Desktop: `powerbi/tools/run_checks.ps1`.", "",
             "## Validations", "", "| # | Validation | Result |", "|---|---|---|"]
    for i, c in enumerate(results, 1):
        detail = "" if c.ok else " — " + "; ".join(map(str, c.problems[:5]))
        lines.append(f"| {i} | {c.name}{detail} | {'PASS' if c.ok else 'FAIL'} |")
    lines += ["", "## Pages", "", "| Page | Visuals |", "|---|---|"]
    lines += [f"| {p.display} | {len(p.visuals)} |" for p in pgs]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Generate the Power BI project (PBIP) from the validated export.")
    p.add_argument("--schemas", default=None, help="local clone of microsoft/json-schemas (optional extra validation)")
    a = p.parse_args(argv)
    ok, results = build(schemas=Path(a.schemas) if a.schemas else None)
    for c in results:
        if not c.ok:
            print(f"FAIL: {c.name}\n  " + "\n  ".join(map(str, c.problems[:10])))
    print(f"Power BI project validation {'PASS' if ok else 'FAILED'}: {sum(c.ok for c in results)}/{len(results)} checks.")
    if not ok:
        sys.exit("Power BI project validation FAILED - nothing written.")


if __name__ == "__main__":
    main()
