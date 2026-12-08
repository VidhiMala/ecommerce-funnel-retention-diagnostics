"""
recovery_workbook.py - builds and checks the Day 9 Excel what-if workbook (excel/recovery_what_if.xlsx).

The workbook is built ONLY from the Day 9 tables (reports/day09_recovery/*.csv, written by src/recovery.py),
so it can be rebuilt without the data:   python -m src.recovery_workbook

Design
  * Every model output is a live Excel formula driven by named input cells; nothing is pasted as a result.
  * OBSERVED data (green), hypothetical ASSUMPTIONS (blue on yellow, editable) and DERIVED formulas (black)
    are kept on separate sheets / clearly labelled rows. Every page says the scenarios are hypothetical.
  * A Checks sheet recomputes the internal identities and compares every formula with the value Python
    computed independently (src/recovery.py) at the default inputs.
Verification (verify_workbook): formula lint (no hard-coded numbers except 0 and 1, no #REF!, every input used,
  no absolute paths) and, when LibreOffice is installed, a headless recalculation for BOTH message policies
  whose every result must equal Python's value and whose Checks sheet must read ALL CHECKS PASS.
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from src import config
from src import recovery as rc
from src.clean import Check

CSV_TABLES = ["rc_population", "rc_totals", "rc_base", "rc_bundle_profile", "rc_reference", "assumptions", "scenarios",
              "scenarios_by_band", "sens_rate_x_cost", "sens_rate_x_discount", "sens_rate_x_margin", "base_ci"]
LABEL = rc.POLICY_LABEL
TOL = 1e-9
BANNER = "HYPOTHETICAL SCENARIOS: recovered carts and revenue are what-if arithmetic on assumed rates, NOT actual or forecast revenue."

# ----------------------------------------------------------------------------------------------- styles
NAVY, WHITE = "1F3864", "FFFFFF"
F_TITLE = Font(name="Calibri", size=16, bold=True, color=NAVY)
F_SUB = Font(name="Calibri", size=11, italic=True, color="595959")
F_HDR = Font(name="Calibri", size=11, bold=True, color=WHITE)
F_BOLD = Font(name="Calibri", size=11, bold=True)
F_INPUT = Font(name="Calibri", size=11, bold=True, color="0000FF")
F_OBS = Font(name="Calibri", size=11, color="375623")
F_BANNER = Font(name="Calibri", size=11, bold=True, color="9C0006")
FILL_HDR = PatternFill("solid", fgColor=NAVY)
FILL_INPUT = PatternFill("solid", fgColor="FFF2CC")
FILL_OBS = PatternFill("solid", fgColor="E2EFDA")
FILL_DER = PatternFill("solid", fgColor="DDEBF7")
FILL_BANNER = PatternFill("solid", fgColor="FCE4D6")
FILL_SECTION = PatternFill("solid", fgColor="D9E1F2")
THIN = Side(style="thin", color="BFBFBF")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
FMT_INT, FMT_MONEY, FMT_PCT, FMT_PCT2, FMT_X = "#,##0", "#,##0.00", "0.0%", "0.00%", "#,##0.00"
TYPE_FILL = {"Observed": FILL_OBS, "Assumption": FILL_INPUT, "Derived": FILL_DER}


def _cell(ws, ref, value=None, font=None, fill=None, fmt=None, border=True, align=None):
    c = ws[ref]
    if value is not None:
        c.value = value
    if font:
        c.font = font
    if fill:
        c.fill = fill
    if fmt:
        c.number_format = fmt
    if border:
        c.border = BOX
    if align:
        c.alignment = align
    return c


def _hdr(ws, row: int, col: int, labels: list[str]):
    for i, t in enumerate(labels):
        c = ws.cell(row=row, column=col + i, value=t)
        c.font, c.fill, c.border = F_HDR, FILL_HDR, BOX
        c.alignment = Alignment(wrap_text=True, vertical="center")


def _title(ws, title: str, sub: str, banner: bool = True):
    ws["A1"].value, ws["A1"].font = title, F_TITLE
    ws["A2"].value, ws["A2"].font = sub, F_SUB
    if banner:
        ws.merge_cells("A3:H3")
        _cell(ws, "A3", BANNER, F_BANNER, FILL_BANNER, border=False, align=Alignment(wrap_text=True))
        ws.row_dimensions[3].height = 30


def _name(wb, name: str, sheet: str, ref: str):
    wb.defined_names[name] = DefinedName(name, attr_text=f"'{sheet}'!{ref}")


def _widths(ws, widths: dict):
    for col, w in widths.items():
        ws.column_dimensions[col].width = w


def _protect(ws):
    ws.protection.sheet = True
    ws.protection.formatCells = False
    ws.protection.formatColumns = False


def _unlock(c):
    c.protection = Protection(locked=False)


# ----------------------------------------------------------------------------------------------- data in/out

def tables_for_workbook(out: dict) -> dict[str, pd.DataFrame]:
    return {k: out[k] for k in CSV_TABLES}


def load_tables(csv_dir: Path) -> dict[str, pd.DataFrame]:
    missing = [k for k in CSV_TABLES if not (csv_dir / f"{k}.csv").exists()]
    if missing:
        raise FileNotFoundError(f"{missing} not found: run `python -m src.recovery` first")
    return {k: pd.read_csv(csv_dir / f"{k}.csv") for k in CSV_TABLES}


def _py(v):
    """Python value as Excel shows it (NaN -> the formula's text)."""
    return None if (isinstance(v, float) and not np.isfinite(v)) else float(v)


# ----------------------------------------------------------------------------------------------- sheets

def _readme(wb):
    ws = wb.active
    ws.title = "README"
    _title(ws, "Cart-Recovery What-If Model", "E-commerce Funnel & Retention Diagnostics · Day 9 · REES46 cosmetics store, "
           "carts Oct 2019 – Jan 2020 (UTC) · dataset currency, no FX conversion")
    lines = [
        ("What it answers", None),
        ("", "If a reminder were sent one hour after a product is carted, how many otherwise-abandoned carts might it recover, "
             "what might that be worth, what would it cost, and what recovery rate is needed to break even?"),
        ("How to use it", None),
        ("1.", "On Inputs, choose the message policy and edit the blue cells (recovery rates, message cost, discount, margin)."),
        ("2.", "Read the three scenarios on Scenarios, the price-band view on By_Band and the grids on Sensitivity."),
        ("3.", "Checks must read ALL CHECKS PASS. Comparisons with Python apply to the default inputs and are marked "
               "SKIPPED once an input is changed; the internal identities always apply."),
        ("Three kinds of figures", None),
        ("Observed", "Measured in the data (green). Counts and values of carts; 95% intervals are whole-user bootstrap intervals "
                     "and describe sampling variation only."),
        ("Assumption", "Hypothetical and editable (blue on yellow). The dataset has no reminder, cost or margin data."),
        ("Derived", "Formulas combining the two (black on blue tags). Recovered revenue is hypothetical, never actual revenue."),
        ("Key definitions", None),
        ("Reminder candidate", "A Day 6 first cart (user × product, complete 14-day follow-up) still unbought and not removed "
                               "one hour after carting (its due time)."),
        ("Daily bundle", "A user's candidates whose due times fall on the same UTC day share ONE message, sent at that day's last due "
                         "time (every listed cart is at least 1 hour old). Carts bought or removed before the send are dropped. "
                         "Per cart: one message per candidate at its own due time."),
        ("Bought later anyway", "A contacted cart bought within 14 days without any reminder in the data. Never counted as recovered; "
                                "it still receives the message and any discount."),
        ("Recovery rate", "The incremental share of otherwise-abandoned contacted carts that a reminder would turn into a purchase "
                          "within 14 days. Hypothetical: only a randomised test can measure it (Day 11 A/B plan)."),
        ("Recovered carts", "Recovery rate × abandoned contacted carts. The primary unit. A cart is one product, not an order."),
        ("Purchasing-session equivalent", "Recovered carts ÷ products per purchasing session (Day 4 proxy). A rough proxy only: "
                                          "a purchasing session is not a confirmed order."),
        ("Net contribution", "Gross margin × recovered revenue − message cost − discount cost."),
        ("Break-even rate", "The recovery rate at which net contribution is zero."),
        ("Not in this workbook", None),
        ("", "Purchase-propensity scores (Day 8) are not used to estimate any reminder effect: they rank who buys without a "
             "reminder, not who a reminder persuades. Targeting_Illustration shows Day 8 test deciles for context only."),
        ("Source", None),
        ("", "Built by `python -m src.recovery_workbook` from reports/day09_recovery/*.csv (written by `python -m src.recovery`). "
             "Excel recalculates every formula on opening."),
    ]
    r = 5
    for a, b in lines:
        if b is None:
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=3)
            _cell(ws, f"A{r}", a, F_BOLD, FILL_SECTION)
        else:
            _cell(ws, f"A{r}", a, F_BOLD if a else None, TYPE_FILL.get(a), border=False, align=WRAP)
            ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=3)
            _cell(ws, f"B{r}", b, border=False, align=WRAP)
            ws.row_dimensions[r].height = 15 * max(1, int(len(b) / 95) + 1)
        r += 1
    _cell(ws, f"A{r + 1}", "Colour key", F_BOLD, border=False)
    for i, (t, font, fill) in enumerate([("Input (editable)", F_INPUT, FILL_INPUT), ("Observed data", F_OBS, FILL_OBS),
                                         ("Derived formula", None, FILL_DER)]):
        _cell(ws, f"B{r + 2 + i}", t, font, fill)
    _widths(ws, {"A": 30, "B": 95, "C": 20})
    _protect(ws)


def _inputs(wb, t):
    ws = wb.create_sheet("Inputs")
    _title(ws, "Inputs (hypothetical assumptions)", "Edit the blue cells only. Defaults were approved on 2026-12-08 as illustrative "
           "values; none is observed business data.")
    _hdr(ws, 5, 1, ["Input", "Value", "Default", "Unit", "Kind", "Meaning"])
    rows = [("in_policy", "Message policy", LABEL[rc.PRIMARY], "list", "Decision (D9-6)",
             "Daily bundle (one message per user per UTC due day) or Per cart (one message per cart)."),
            ("in_r_cons", "Recovery rate: conservative", rc.SCENARIOS["conservative"], "%", "Assumption",
             "Share of otherwise-abandoned contacted carts bought because of the reminder."),
            ("in_r_mod", "Recovery rate: moderate", rc.SCENARIOS["moderate"], "%", "Assumption", "As above."),
            ("in_r_opt", "Recovery rate: optimistic", rc.SCENARIOS["optimistic"], "%", "Assumption", "As above."),
            ("in_cost", "Cost per message", rc.ASSUMPTIONS["cost_per_message"], "currency", "Assumption",
             "Cost of sending one reminder. No cost data in the dataset."),
            ("in_discount", "Discount rate", rc.ASSUMPTIONS["discount_rate"], "%", "Assumption",
             "Discount on every purchase after a reminder, including carts bought anyway."),
            ("in_margin", "Gross margin", rc.ASSUMPTIONS["gross_margin"], "%", "Assumption",
             "Gross margin on recovered revenue. No margin data in the dataset.")]
    fmt = {"%": FMT_PCT, "currency": "0.000", "list": "@"}
    for i, (name, label, val, unit, kind, meaning) in enumerate(rows):
        r = 6 + i
        _cell(ws, f"A{r}", label, F_BOLD)
        c = _cell(ws, f"B{r}", val, F_INPUT, FILL_INPUT, fmt[unit])
        _unlock(c)
        _cell(ws, f"C{r}", val, Font(color="808080"), fmt=fmt[unit])
        _cell(ws, f"D{r}", unit)
        _cell(ws, f"E{r}", kind, fill=TYPE_FILL.get(kind))
        _cell(ws, f"F{r}", meaning, align=WRAP)
        _name(wb, name, "Inputs", f"$B${r}")
        _name(wb, "def_" + name[3:], "Inputs", f"$C${r}")
    dv = DataValidation(type="list", formula1=f'"{LABEL["daily_bundle"]},{LABEL["per_cart"]}"', allow_blank=False)
    dv.error, dv.prompt = "Choose Daily bundle or Per cart.", "Message policy"
    ws.add_data_validation(dv)
    dv.add("B6")
    pct = DataValidation(type="decimal", operator="between", formula1="0", formula2="1")
    pct.error = "Enter a share between 0% and 100%."
    ws.add_data_validation(pct)
    for r in [7, 8, 9, 11, 12]:
        pct.add(f"B{r}")
    nonneg = DataValidation(type="decimal", operator="greaterThanOrEqual", formula1="0")
    ws.add_data_validation(nonneg)
    nonneg.add("B10")
    _cell(ws, "A15", "Why these are assumptions", F_BOLD, FILL_SECTION)
    notes = ["The data record what shoppers did without any known reminder programme, so the effect of a reminder is unknown.",
             "Recovery rates of 1% / 3% / 5% are illustrative bounds, chosen before seeing any result; the Scenarios sheet shows the "
             "relative uplift each implies on the carts bought anyway, as a plausibility check.",
             "Replace them with measured values once the Day 11 randomised test has run."]
    for i, n in enumerate(notes):
        ws.merge_cells(start_row=16 + i, start_column=1, end_row=16 + i, end_column=6)
        _cell(ws, f"A{16 + i}", n, border=False, align=WRAP)
    _widths(ws, {"A": 30, "B": 16, "C": 14, "D": 10, "E": 18, "F": 70})
    ws.freeze_panes = "A6"
    _protect(ws)


METRIC_LABEL = {"contacted_carts": "Contacted carts", "organic_later": "Bought later anyway", "abandoned": "Abandoned (contacted)",
                "value_abandoned": "Abandoned value", "value_organic_later": "Value of carts bought anyway", "messages": "Messages"}


def _observed(wb, t) -> dict:
    ws = wb.create_sheet("Observed")
    _title(ws, "Observed data (from the data; not editable)", "Source: reports/day09_recovery/*.csv, written by "
           "`python -m src.recovery` (SQL 09, 10, 19). Values at cart-time price. 95% CIs: whole-user bootstrap, sampling only.",
           banner=False)
    pos = {}
    # A. totals per policy
    _cell(ws, "A4", "A. Totals per message policy", F_BOLD, FILL_SECTION)
    cols = ["Policy", "Contacted carts", "Bought later anyway", "Abandoned (contacted)", "Abandoned with a valid price",
            "Abandoned value", "Value of carts bought anyway", "Messages", "Users contacted"]
    keys = [None, "contacted_carts", "organic_later", "abandoned", "abandoned_valued", "value_abandoned", "value_organic_later",
            "messages", "users_contacted"]
    _hdr(ws, 5, 1, cols)
    tot = t["rc_totals"].set_index("policy")
    for i, p in enumerate(rc.POLICIES):
        r = 6 + i
        _cell(ws, f"A{r}", LABEL[p], F_OBS, FILL_OBS)
        for j, k in enumerate(keys[1:]):
            col = get_column_letter(2 + j)
            _cell(ws, f"{col}{r}", float(tot.loc[p, k]), F_OBS, FILL_OBS, FMT_MONEY if "value" in k else FMT_INT)
    for j, k in enumerate(keys):
        col = get_column_letter(1 + j)
        _name(wb, "obs_" + ("policy" if k is None else k), "Observed", f"${col}$6:${col}$7")
    # B. bootstrap CIs
    _cell(ws, "A10", "B. Bootstrap 95% confidence intervals of the totals (sampling only)", F_BOLD, FILL_SECTION)
    _hdr(ws, 11, 1, ["Key", "Policy", "Metric", "Estimate", "95% CI low", "95% CI high"])
    ci = t["base_ci"]
    ci = ci[ci.group.astype(str) == "all"]
    r = 12
    for p in rc.POLICIES:
        for k in rc.METRICS:
            row = ci[(ci.policy == p) & (ci.metric == k)].iloc[0]
            _cell(ws, f"A{r}", f"{LABEL[p]}|{k}", Font(color="808080"))
            _cell(ws, f"B{r}", LABEL[p], F_OBS, FILL_OBS)
            _cell(ws, f"C{r}", METRIC_LABEL[k], F_OBS, FILL_OBS)
            f = FMT_MONEY if "value" in k else FMT_INT
            for col, v in zip("DEF", [row.estimate, row.ci_low, row.ci_high]):
                _cell(ws, f"{col}{r}", float(v), F_OBS, FILL_OBS, f)
            r += 1
    _name(wb, "ci_key", "Observed", f"$A$12:$A${r - 1}")
    _name(wb, "ci_low", "Observed", f"$E$12:$E${r - 1}")
    _name(wb, "ci_high", "Observed", f"$F$12:$F${r - 1}")
    # C. reference figures
    r += 1
    _cell(ws, f"A{r}", "C. Reference figures (Day 4 / Day 6 definitions)", F_BOLD, FILL_SECTION)
    ref = t["rc_reference"].iloc[0]
    items = [("ref_pps", "Products per purchasing session (Day 4 A2 proxy; not per order)", ref.products_per_purchasing_session, "0.0000"),
             ("ref_valid_purchases", "Valid purchase events, all months", ref.valid_purchase_events, FMT_INT),
             ("ref_purchasing_sessions", "Purchasing sessions (A2), all months", ref.purchasing_sessions, FMT_INT),
             ("ref_revenue", "Estimated purchase revenue (A1), Oct 2019 – Jan 2020", ref.est_revenue_all_months, FMT_MONEY),
             ("ref_day6_eligible", "Day 6 eligible first carts", ref.day6_eligible, FMT_INT),
             ("ref_day6_within_1h", "Day 6 conversions within 1 hour", ref.day6_within_1_hour, FMT_INT),
             ("ref_day6_abandoned", "Day 6 abandoned carts", ref.day6_abandoned, FMT_INT),
             ("ref_day6_value", "Day 6 value at risk (cart price; an upper bound)", ref.day6_value_at_risk, FMT_MONEY),
             (None, "First eligible cart (UTC)", str(ref.first_eligible_cart_utc), "@"),
             (None, "Last eligible cart (UTC)", str(ref.last_eligible_cart_utc), "@"),
             (None, "Outcome window (days)", ref.window_days, FMT_INT),
             (None, "Reminder due after (seconds)", ref.send_delay_s, FMT_INT)]
    for name, label, v, f in items:
        r += 1
        _cell(ws, f"A{r}", label)
        _cell(ws, f"B{r}", v if f == "@" else float(v), F_OBS, FILL_OBS, f)
        if name:
            _name(wb, name, "Observed", f"$B${r}")
    # D. population partition
    r += 2
    _cell(ws, f"A{r}", "D. From eligible carts to contacted carts", F_BOLD, FILL_SECTION)
    pop = t["rc_population"].iloc[0]
    for k, label in [("eligible_first_carts", "Eligible first carts (Day 6)"), ("bought_within_first_hour", "Bought within the first hour"),
                     ("removed_within_first_hour", "Removed within the first hour (excluded, D9-2)"),
                     ("removed_then_bought_later", "   of which bought later"), ("removed_abandoned", "   of which abandoned"),
                     ("removed_abandoned_value", "   abandoned value of removed carts"),
                     ("reminder_candidates", "Reminder candidates (= per-cart contacted carts)"),
                     ("bundle_dropped_bought_before_send", "Daily bundle: bought between due time and send"),
                     ("bundle_dropped_removed_before_send", "Daily bundle: removed between due time and send"),
                     ("bundle_listed_carts", "Daily bundle: listed (contacted) carts"), ("bundle_messages", "Daily bundle: messages"),
                     ("users_with_a_candidate", "Users with a candidate")]:
        r += 1
        _cell(ws, f"A{r}", label)
        _cell(ws, f"B{r}", float(pop[k]), F_OBS, FILL_OBS, FMT_MONEY if "value" in k else FMT_INT)
        _name(wb, "pop_" + k, "Observed", f"$B${r}")
    # E. bundle profile
    r += 2
    _cell(ws, f"A{r}", "E. How the daily bundle behaves", F_BOLD, FILL_SECTION)
    prof = t["rc_bundle_profile"].iloc[0]
    for k in prof.index:
        r += 1
        _cell(ws, f"A{r}", k.replace("_", " "))
        _cell(ws, f"B{r}", float(prof[k]), F_OBS, FILL_OBS, "#,##0.0000" if not float(prof[k]).is_integer() else FMT_INT)
    # F. base table
    r += 2
    _cell(ws, f"A{r}", "F. Base table: policy × cart month × price band (the By_Band sheet sums this)", F_BOLD, FILL_SECTION)
    r += 1
    bcols = ["Policy", "Cart month (UTC)", "Band order", "Price band", "Contacted carts", "Bought later anyway",
             "Abandoned (contacted)", "Abandoned with a valid price", "Abandoned value", "Value of carts bought anyway", "Messages"]
    bkeys = ["policy", "cart_month_utc", "price_band_order", "price_band", "contacted_carts", "organic_later", "abandoned",
             "abandoned_valued", "value_abandoned", "value_organic_later", "messages"]
    _hdr(ws, r, 1, bcols)
    first = r + 1
    for row in t["rc_base"].itertuples(index=False):
        r += 1
        for j, k in enumerate(bkeys):
            v = getattr(row, k)
            v = LABEL[v] if k == "policy" else (str(v) if k in ("cart_month_utc", "price_band") else float(v))
            f = FMT_MONEY if "value" in k else ("#,##0.000" if k == "messages" else ("@" if isinstance(v, str) else FMT_INT))
            _cell(ws, f"{get_column_letter(1 + j)}{r}", v, F_OBS, FILL_OBS, f)
    for j, k in enumerate(bkeys):
        col = get_column_letter(1 + j)
        _name(wb, "base_" + {"cart_month_utc": "month", "price_band_order": "band_order", "price_band": "band"}.get(k, k),
              "Observed", f"${col}${first}:${col}${r}")
    pos["bands"] = (t["rc_base"][["price_band_order", "price_band"]].drop_duplicates().sort_values("price_band_order")
                    .price_band.tolist())
    _widths(ws, {"A": 62, "B": 18, "C": 28, "D": 16, "E": 16, "F": 16, "G": 16, "H": 16, "I": 16, "J": 16, "K": 12})
    ws.freeze_panes = "A4"
    _protect(ws)
    return pos


SCEN_COLS = {"conservative": "C", "moderate": "D", "optimistic": "E"}
SCEN_RATE = {"conservative": "in_r_cons", "moderate": "in_r_mod", "optimistic": "in_r_opt"}


def _scenarios(wb) -> dict:
    ws = wb.create_sheet("Scenarios")
    _title(ws, "Recovery scenarios", "Observed bases of the selected message policy, combined with the hypothetical inputs.")
    _cell(ws, "A4", "Message policy (from Inputs)", F_BOLD)
    _cell(ws, "C4", "=in_policy", F_BOLD, FILL_DER)
    # selected-policy block
    _hdr(ws, 6, 1, ["Observed base (selected policy)", "", "Value", "95% CI low", "95% CI high", "Type"])
    look = lambda nm: f"=INDEX({nm},MATCH(in_policy,obs_policy,0))"  # noqa: E731
    ci = lambda key, side: f'=INDEX(ci_{side},MATCH(in_policy&"|{key}",ci_key,0))'  # noqa: E731
    sel = [("sel_C", "Contacted carts", look("obs_contacted_carts"), "contacted_carts", FMT_INT),
           ("sel_O", "Bought later anyway (never counted as recovered)", look("obs_organic_later"), "organic_later", FMT_INT),
           ("sel_A", "Abandoned contacted carts", look("obs_abandoned"), "abandoned", FMT_INT),
           ("sel_V", "Abandoned value (cart price; upper bound)", look("obs_value_abandoned"), "value_abandoned", FMT_MONEY),
           ("sel_VO", "Value of carts bought anyway", look("obs_value_organic_later"), "value_organic_later", FMT_MONEY),
           ("sel_M", "Messages", look("obs_messages"), "messages", FMT_INT)]
    for i, (name, label, f, key, fmt) in enumerate(sel):
        r = 7 + i
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        _cell(ws, f"A{r}", label)
        _cell(ws, f"C{r}", f, F_OBS, FILL_OBS, fmt)
        _cell(ws, f"D{r}", ci(key, "low"), F_OBS, FILL_OBS, fmt)
        _cell(ws, f"E{r}", ci(key, "high"), F_OBS, FILL_OBS, fmt)
        _cell(ws, f"F{r}", "Observed", fill=FILL_OBS)
        _name(wb, name, "Scenarios", f"$C${r}")
        _name(wb, name + "_lo", "Scenarios", f"$D${r}")
        _name(wb, name + "_hi", "Scenarios", f"$E${r}")
    # scenario table
    _hdr(ws, 15, 1, ["Output", "", "Conservative", "Moderate", "Optimistic", "Type", "How it is calculated"])
    spec = [
        ("recovery_rate", "Recovery rate (hypothetical)", "={r}", FMT_PCT, "Assumption", "Input"),
        ("recovered_carts", "Recovered carts (primary unit)", "={r}*sel_A", FMT_INT, "Derived", "rate × abandoned contacted carts"),
        ("recovered_carts_lo", "   95% CI low (sampling only)", "={r}*sel_A_lo", FMT_INT, "Derived", "rate × CI of abandoned carts"),
        ("recovered_carts_hi", "   95% CI high (sampling only)", "={r}*sel_A_hi", FMT_INT, "Derived", ""),
        ("purchasing_session_equivalent", "Purchasing-session equivalent (rough proxy, not orders)", "={recovered_carts}/ref_pps",
         FMT_INT, "Derived", "recovered carts ÷ products per purchasing session (Day 4)"),
        ("recovered_revenue", "Recovered revenue (HYPOTHETICAL)", "={r}*sel_V", FMT_MONEY, "Derived", "rate × abandoned value"),
        ("recovered_revenue_lo", "   95% CI low (sampling only)", "={r}*sel_V_lo", FMT_MONEY, "Derived", "rate × CI of abandoned value"),
        ("recovered_revenue_hi", "   95% CI high (sampling only)", "={r}*sel_V_hi", FMT_MONEY, "Derived", ""),
        ("implied_relative_uplift", "Implied uplift on carts bought anyway (plausibility)",
         '=IF(sel_O>0,{recovered_carts}/sel_O,"n/a")', FMT_PCT, "Derived", "recovered carts ÷ carts bought later anyway"),
        ("share_of_total_revenue", "Share of total estimated revenue (plausibility)", "={recovered_revenue}/ref_revenue", FMT_PCT2,
         "Derived", "recovered revenue ÷ A1 revenue Oct–Jan"),
        ("message_cost", "Message cost", "=in_cost*sel_M", FMT_MONEY, "Derived", "cost per message × messages"),
        ("discount_cost", "Discount cost", "=in_discount*(sel_VO+{recovered_revenue})", FMT_MONEY, "Derived",
         "discount × (value bought anyway + recovered revenue)"),
        ("total_cost", "Total cost", "={message_cost}+{discount_cost}", FMT_MONEY, "Derived", ""),
        ("gross_margin_on_recovered", "Gross margin on recovered revenue", "=in_margin*{recovered_revenue}", FMT_MONEY, "Derived", ""),
        ("net_contribution", "Net contribution (HYPOTHETICAL)", "={gross_margin_on_recovered}-{total_cost}", FMT_MONEY, "Derived",
         "gross margin − total cost"),
        ("return_on_cost", "Return on cost", '=IF({total_cost}>0,{net_contribution}/{total_cost},"n/a")', FMT_PCT, "Derived",
         "net contribution ÷ total cost"),
        ("cost_per_recovered_cart", "Cost per recovered cart", '=IF({recovered_carts}>0,{total_cost}/{recovered_carts},"n/a")',
         FMT_MONEY, "Derived", ""),
        ("break_even_rate", "Break-even recovery rate",
         '=IF(AND(in_margin>in_discount,sel_V>0),(in_cost*sel_M+in_discount*sel_VO)/((in_margin-in_discount)*sel_V),"not reachable")',
         FMT_PCT2, "Derived", "rate at which net contribution = 0"),
        ("above_break_even", "Scenario above break-even?", '=IF(ISNUMBER({break_even_rate}),IF({r}>={break_even_rate},"Yes","No"),"No")',
         "@", "Derived", ""),
    ]
    rows = {key: 16 + i for i, (key, *_rest) in enumerate(spec)}
    for key, label, tmpl, fmt, kind, how in spec:
        r = rows[key]
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
        bold = key in ("recovered_carts", "recovered_revenue", "net_contribution", "break_even_rate")
        _cell(ws, f"A{r}", label, F_BOLD if bold else None)
        for s, col in SCEN_COLS.items():
            f = tmpl.replace("{r}", SCEN_RATE[s])
            for k2, r2 in rows.items():
                f = f.replace("{" + k2 + "}", f"{col}{r2}")
            _cell(ws, f"{col}{r}", f, F_BOLD if bold else None, FILL_INPUT if kind == "Assumption" else None, fmt)
        _cell(ws, f"F{r}", kind, fill=TYPE_FILL[kind])
        _cell(ws, f"G{r}", how, Font(color="595959"))
    note_r = 16 + len(spec) + 1
    notes = ["Recovered carts and revenue assume a reminder CAUSES the stated share of otherwise-abandoned carts to be bought. "
             "No data here shows that; the Day 11 randomised test would measure it.",
             "The 95% intervals cover sampling variation of the observed bases only, not uncertainty in the assumptions "
             "(use the scenarios and the Sensitivity sheet for that).",
             "Purchasing-session equivalents are a rough proxy: a purchasing session (Day 4 A2) is not a confirmed order."]
    for i, n in enumerate(notes):
        ws.merge_cells(start_row=note_r + i, start_column=1, end_row=note_r + i, end_column=7)
        _cell(ws, f"A{note_r + i}", n, border=False, align=WRAP)
        ws.row_dimensions[note_r + i].height = 30
    _widths(ws, {"A": 34, "B": 22, "C": 16, "D": 16, "E": 16, "F": 12, "G": 52})
    ws.freeze_panes = "C16"
    _protect(ws)
    return rows


def _by_band(wb, bands: list[str]) -> dict:
    ws = wb.create_sheet("By_Band")
    _title(ws, "Scenarios by price band", "Price bands = quintiles of product median price (Day 5). Messages of a daily bundle are "
           "allocated equally to the carts it lists. Same recovery rate in every band (D9-3).")
    _cell(ws, "A4", "Message policy", F_BOLD)
    _cell(ws, "B4", "=in_policy", F_BOLD, FILL_DER)
    cols = ["Price band", "Contacted carts", "Bought later anyway", "Abandoned (contacted)", "Abandoned value",
            "Value of carts bought anyway", "Messages (allocated)", "Abandoned value per message",
            "Recovered revenue: conservative", "Recovered revenue: moderate", "Recovered revenue: optimistic",
            "Net contribution: conservative", "Net contribution: moderate", "Net contribution: optimistic", "Break-even rate"]
    _hdr(ws, 6, 1, cols)
    ws.row_dimensions[6].height = 45
    sums = ["base_contacted_carts", "base_organic_later", "base_abandoned", "base_value_abandoned", "base_value_organic_later",
            "base_messages"]
    rows = {}
    for i, b in enumerate(bands):
        r = 7 + i
        rows[b] = r
        _cell(ws, f"A{r}", b, F_BOLD)
        for j, s in enumerate(sums):
            col = get_column_letter(2 + j)
            _cell(ws, f"{col}{r}", f"=SUMIFS({s},base_policy,in_policy,base_band,$A{r})", F_OBS, FILL_OBS,
                  FMT_MONEY if "value" in s else FMT_INT)
        _cell(ws, f"H{r}", f'=IF(G{r}>0,E{r}/G{r},"n/a")', fmt=FMT_MONEY)
        for col, rate in zip("IJK", ["in_r_cons", "in_r_mod", "in_r_opt"]):
            _cell(ws, f"{col}{r}", f"={rate}*E{r}", fmt=FMT_MONEY)
        for col, rate in zip("LMN", ["in_r_cons", "in_r_mod", "in_r_opt"]):
            _cell(ws, f"{col}{r}", f"=in_margin*{rate}*E{r}-in_cost*G{r}-in_discount*(F{r}+{rate}*E{r})", fmt=FMT_MONEY)
        _cell(ws, f"O{r}", f'=IF(AND(in_margin>in_discount,E{r}>0),(in_cost*G{r}+in_discount*F{r})/((in_margin-in_discount)*E{r}),"not reachable")',
              fmt=FMT_PCT2)
    tr = 7 + len(bands)
    rows["total"] = tr
    _cell(ws, f"A{tr}", "Total", F_BOLD, FILL_SECTION)
    for col in "BCDEFGIJKLMN":
        _cell(ws, f"{col}{tr}", f"=SUM({col}7:{col}{tr - 1})", F_BOLD, FILL_SECTION,
              FMT_INT if col in "BCDG" else FMT_MONEY)
    _cell(ws, f"H{tr}", f'=IF(G{tr}>0,E{tr}/G{tr},"n/a")', F_BOLD, FILL_SECTION, FMT_MONEY)
    _cell(ws, f"O{tr}", "", fill=FILL_SECTION)
    ws.conditional_formatting.add(f"L7:N{tr - 1}", CellIsRule(operator="lessThan", formula=["0"], font=Font(color="C00000")))
    _widths(ws, {get_column_letter(i): 15 for i in range(1, 16)} | {"A": 16})
    ws.freeze_panes = "B7"
    _protect(ws)
    return rows


GRIDS = [("sens_rate_x_cost", "Net contribution: recovery rate × cost per message", "Cost per message →", rc.GRID_COSTS, "0.000",
          "=in_margin*$B{r}*sel_V-{h}*sel_M-in_discount*(sel_VO+$B{r}*sel_V)",
          '=IF(AND(in_margin>in_discount,sel_V>0),({h}*sel_M+in_discount*sel_VO)/((in_margin-in_discount)*sel_V),"not reachable")',
          "discount and margin from Inputs"),
         ("sens_rate_x_discount", "Net contribution: recovery rate × discount rate", "Discount rate →", rc.GRID_DISCOUNTS, FMT_PCT,
          "=in_margin*$B{r}*sel_V-in_cost*sel_M-{h}*(sel_VO+$B{r}*sel_V)",
          '=IF(AND(in_margin>{h},sel_V>0),(in_cost*sel_M+{h}*sel_VO)/((in_margin-{h})*sel_V),"not reachable")',
          "message cost and margin from Inputs"),
         ("sens_rate_x_margin", "Net contribution: recovery rate × gross margin", "Gross margin →", rc.GRID_MARGINS, FMT_PCT,
          "={h}*$B{r}*sel_V-in_cost*sel_M-in_discount*(sel_VO+$B{r}*sel_V)",
          '=IF(AND({h}>in_discount,sel_V>0),(in_cost*sel_M+in_discount*sel_VO)/(({h}-in_discount)*sel_V),"not reachable")',
          "message cost and discount from Inputs")]


def _sensitivity(wb) -> dict:
    ws = wb.create_sheet("Sensitivity")
    _title(ws, "Sensitivity: net contribution (hypothetical)", "Selected message policy. Blue axis values are editable. "
           "Red = loss, green = gain. The last row of each grid is the break-even recovery rate.")
    pos, r0 = {}, 5
    for name, title, axis_label, axis, afmt, cell_f, be_f, note in GRIDS:
        ws.merge_cells(start_row=r0, start_column=1, end_row=r0, end_column=2 + len(axis))
        _cell(ws, f"A{r0}", f"{title}   ({note})", F_BOLD, FILL_SECTION)
        hr = r0 + 1
        _cell(ws, f"A{hr}", axis_label, F_BOLD)
        _cell(ws, f"B{hr}", "Recovery rate ↓", F_HDR, FILL_HDR)
        heads = {}
        for j, v in enumerate(axis):
            col = get_column_letter(3 + j)
            c = _cell(ws, f"{col}{hr}", v, F_INPUT, FILL_INPUT, afmt)
            _unlock(c)
            heads[v] = col
        cells = {}
        for i, rate in enumerate(rc.GRID_RATES):
            r = hr + 1 + i
            c = _cell(ws, f"B{r}", rate, F_INPUT, FILL_INPUT, FMT_PCT)
            _unlock(c)
            for v, col in heads.items():
                _cell(ws, f"{col}{r}", cell_f.replace("{r}", str(r)).replace("{h}", f"{col}${hr}"), fmt=FMT_MONEY)
                cells[(rate, v)] = f"{col}{r}"
        last = hr + len(rc.GRID_RATES)
        ber = last + 1
        _cell(ws, f"B{ber}", "Break-even rate", F_BOLD, FILL_SECTION)
        bes = {}
        for v, col in heads.items():
            _cell(ws, f"{col}{ber}", be_f.replace("{h}", f"{col}${hr}"), F_BOLD, FILL_SECTION, FMT_PCT2)
            bes[v] = f"{col}{ber}"
        rng = f"C{hr + 1}:{get_column_letter(2 + len(axis))}{last}"
        ws.conditional_formatting.add(rng, ColorScaleRule(start_type="min", start_color="F8696B", mid_type="num", mid_value=0,
                                                          mid_color="FFFFFF", end_type="max", end_color="63BE7B"))
        pos[name] = {"cells": cells, "be": bes, "axis_row": hr, "axis_cols": heads, "rate_rows": (hr + 1, last)}
        r0 = ber + 3
    _widths(ws, {"A": 22, "B": 16} | {get_column_letter(i): 14 for i in range(3, 10)})
    _protect(ws)
    return pos


def _charts(wb, srows: dict, brows: dict, bands: list[str]):
    ws = wb.create_sheet("Charts")
    _title(ws, "Charts", "All charts follow the inputs and the selected message policy.")
    _hdr(ws, 5, 1, ["Recovery rate", "Recovered revenue (hypothetical)", "Net contribution (hypothetical)"])
    for i in range(21):
        r = 6 + i
        _cell(ws, f"A{r}", i * 0.005, fmt=FMT_PCT)
        _cell(ws, f"B{r}", f"=A{r}*sel_V", fmt=FMT_MONEY)
        _cell(ws, f"C{r}", f"=in_margin*A{r}*sel_V-in_cost*sel_M-in_discount*(sel_VO+A{r}*sel_V)", fmt=FMT_MONEY)
    sc = wb["Scenarios"]
    bar = BarChart()
    bar.type, bar.style, bar.title = "col", 10, "Recovered revenue by scenario (hypothetical)"
    bar.y_axis.title, bar.y_axis.numFmt = "Dataset currency", "#,##0"
    r = srows["recovered_revenue"]
    bar.add_data(Reference(sc, min_col=3, max_col=5, min_row=r, max_row=r), from_rows=True, titles_from_data=False)
    bar.set_categories(Reference(sc, min_col=3, max_col=5, min_row=15, max_row=15))
    bar.legend, bar.height, bar.width = None, 7.5, 14
    ws.add_chart(bar, "E5")
    line = LineChart()
    line.title, line.style = "Net contribution vs recovery rate (hypothetical)", 12
    line.y_axis.title, line.x_axis.title, line.y_axis.numFmt = "Net contribution", "Recovery rate", "#,##0"
    line.add_data(Reference(ws, min_col=3, min_row=5, max_row=26), titles_from_data=True)
    line.set_categories(Reference(ws, min_col=1, min_row=6, max_row=26))
    line.x_axis.number_format = "0.0%"
    line.x_axis.tickLblPos = "low"
    line.legend, line.height, line.width = None, 7.5, 14
    ws.add_chart(line, "E21")
    bb = wb["By_Band"]
    bar2 = BarChart()
    bar2.type, bar2.style, bar2.title = "col", 10, "Abandoned value per message, by price band (observed)"
    last = 6 + len(bands)
    bar2.add_data(Reference(bb, min_col=8, min_row=7, max_row=last), titles_from_data=False)
    bar2.set_categories(Reference(bb, min_col=1, min_row=7, max_row=last))
    bar2.legend, bar2.height, bar2.width = None, 7.5, 14
    ws.add_chart(bar2, "E37")
    _widths(ws, {"A": 14, "B": 20, "C": 20})
    _protect(ws)


def _targeting(wb, deciles: pd.DataFrame | None):
    ws = wb.create_sheet("Targeting_Illustration")
    _title(ws, "Context only: who buys anyway (Day 8 test deciles)", "Day 8 test period (carts 1–17 Jan 2020) still unbought 1 hour "
           "after carting, ranked by purchase propensity. Removed carts are INCLUDED here (Day 8 population).", banner=False)
    warn = ("Propensity ranks how likely a cart is to be bought WITHOUT a reminder. It does not show which carts a reminder would "
            "persuade: high-propensity carts may simply buy anyway. Nothing on this sheet feeds the scenarios.")
    ws.merge_cells("A3:H3")
    _cell(ws, "A3", warn, F_BANNER, FILL_BANNER, border=False, align=WRAP)
    ws.row_dimensions[3].height = 45
    if deciles is None:
        _cell(ws, "A5", "Day 8 test deciles not available (reports/day08_propensity/test_deciles.csv).", border=False)
        _protect(ws)
        return
    _hdr(ws, 5, 1, ["Decile (1 = highest)", "Carts", "Bought later anyway", "Share bought anyway", "Mean predicted",
                    "Value not bought (cart price)", "Not-bought value per cart", "Share of not-bought value"])
    n = len(deciles)
    for i, row in enumerate(deciles.itertuples(index=False)):
        r = 6 + i
        _cell(ws, f"A{r}", int(row.decile), F_OBS, FILL_OBS)
        _cell(ws, f"B{r}", float(row.carts), F_OBS, FILL_OBS, FMT_INT)
        _cell(ws, f"C{r}", float(row.bought_later), F_OBS, FILL_OBS, FMT_INT)
        _cell(ws, f"D{r}", f"=C{r}/B{r}", fmt=FMT_PCT)
        _cell(ws, f"E{r}", float(row.mean_predicted_pct) / 100, F_OBS, FILL_OBS, FMT_PCT)
        _cell(ws, f"F{r}", float(row.value_not_bought_at_cart_price), F_OBS, FILL_OBS, FMT_MONEY)
        _cell(ws, f"G{r}", f"=F{r}/B{r}", fmt=FMT_MONEY)
        _cell(ws, f"H{r}", f"=F{r}/SUM($F$6:$F${5 + n})", fmt=FMT_PCT)
    _widths(ws, {"A": 18, "B": 12, "C": 18, "D": 18, "E": 16, "F": 24, "G": 22, "H": 22})
    _protect(ws)


def _notes(wb):
    ws = wb.create_sheet("Notes")
    _title(ws, "Limitations", "Read before quoting any figure from this workbook.", banner=False)
    notes = [
        "Recovered revenue is hypothetical. It is not actual revenue, a forecast or a measured effect.",
        "Recovery rates, message cost, discount and margin are assumptions; the dataset has no reminder, cost or margin data.",
        "Abandoned value is at cart-time price with one unit per cart, so it is an upper bound (Day 6).",
        "Recovered carts are products, not orders. Purchasing-session equivalents use products per purchasing session (Day 4 A2), "
        "a proxy: a purchasing session is not a confirmed order.",
        "The same recovery rate is applied in every price band; the true effect may differ by band, product or shopper.",
        "Carts bought later anyway are never counted as recovered, but they receive the message and any discount (a cost).",
        "Daily bundle: carts due earlier in a day wait until the day's last due time (see Observed, section E for the wait).",
        "The 95% intervals cover sampling variation of the observed bases only (whole-user bootstrap), not the assumptions.",
        "The window is the observed one (carts 1 Oct 2019 – 17 Jan 2020, incl. the November peak and Christmas); no annualising.",
        "Substitution, cross-device purchases and message fatigue are not modelled.",
        "Purchase propensity (Day 8) is not reminder persuadability; it is used for context only.",
        "Only a randomised test (Day 11 A/B plan) can measure the real recovery rate.",
    ]
    for i, n in enumerate(notes):
        ws.merge_cells(start_row=4 + i, start_column=1, end_row=4 + i, end_column=2)
        _cell(ws, f"A{4 + i}", f"{i + 1}. {n}", border=False, align=WRAP)
        ws.row_dimensions[4 + i].height = 30
    _widths(ws, {"A": 110, "B": 5})
    _protect(ws)


# ----------------------------------------------------------------------------------------------- checks sheet

def _checks(wb, t, srows: dict, brows: dict, spos: dict, bands: list[str]) -> int:
    ws = wb.create_sheet("Checks")
    _title(ws, "Checks", "Internal identities always apply. Comparisons with Python apply to the default inputs (else SKIPPED).",
           banner=False)
    _cell(ws, "A4", "Overall", F_BOLD)
    _cell(ws, "A5", "Tolerance (relative)", F_BOLD)
    _cell(ws, "B5", TOL, fmt="0.0E+00")
    _name(wb, "chk_tol", "Checks", "$B$5")
    _cell(ws, "C5", "Absolute tolerance", F_BOLD, border=False)
    _cell(ws, "D5", rc.MSG_TOL, fmt="0.0E+00")
    _cell(ws, "E5", "message shares are rounded to 6 decimals per data row", Font(italic=True, color="595959"), border=False)
    _name(wb, "chk_abs", "Checks", "$D$5")
    _cell(ws, "A6", "Inputs at defaults?", F_BOLD)
    _hdr(ws, 8, 1, ["#", "Check", "Excel value", "Expected", "Status", "Kind"])
    items = []          # (label, excel formula, expected formula/value, kind, mode)
    tot = t["rc_totals"].set_index("policy")
    for p in rc.POLICIES:
        for k in rc.METRICS:
            items.append((f"{LABEL[p]}: base table sums to the total ({METRIC_LABEL[k]})",
                          f'=SUMIFS(base_{k},base_policy,"{LABEL[p]}")', f'=INDEX(obs_{k},MATCH("{LABEL[p]}",obs_policy,0))',
                          "Internal", "eq"))
        items.append((f"{LABEL[p]}: contacted = bought later anyway + abandoned",
                      f'=INDEX(obs_contacted_carts,MATCH("{LABEL[p]}",obs_policy,0))',
                      f'=INDEX(obs_organic_later,MATCH("{LABEL[p]}",obs_policy,0))+INDEX(obs_abandoned,MATCH("{LABEL[p]}",obs_policy,0))',
                      "Internal", "eq"))
    items += [
        ("Partition: eligible = bought in first hour + removed in it + candidates", "=pop_eligible_first_carts",
         "=pop_bought_within_first_hour+pop_removed_within_first_hour+pop_reminder_candidates", "Internal", "eq"),
        ("Per cart: contacted carts = reminder candidates", f'=INDEX(obs_contacted_carts,MATCH("{LABEL["per_cart"]}",obs_policy,0))',
         "=pop_reminder_candidates", "Internal", "eq"),
        ("Daily bundle: listed = candidates − bought before send − removed before send", "=pop_bundle_listed_carts",
         "=pop_reminder_candidates-pop_bundle_dropped_bought_before_send-pop_bundle_dropped_removed_before_send", "Internal", "eq"),
        ("Daily bundle: messages = message count", f'=INDEX(obs_messages,MATCH("{LABEL["daily_bundle"]}",obs_policy,0))',
         "=pop_bundle_messages", "Internal", "eq"),
        ("Day 6: eligible first carts", "=pop_eligible_first_carts", "=ref_day6_eligible", "Reconciliation", "eq"),
        ("Day 6: bought within the first hour = conversions within 1 hour", "=pop_bought_within_first_hour", "=ref_day6_within_1h",
         "Reconciliation", "eq"),
        ("Day 6: abandoned = per-cart abandoned + removed-and-abandoned",
         f'=INDEX(obs_abandoned,MATCH("{LABEL["per_cart"]}",obs_policy,0))+pop_removed_abandoned', "=ref_day6_abandoned",
         "Reconciliation", "eq"),
        ("Day 6: value at risk = per-cart abandoned value + removed abandoned value",
         f'=INDEX(obs_value_abandoned,MATCH("{LABEL["per_cart"]}",obs_policy,0))+pop_removed_abandoned_value', "=ref_day6_value",
         "Reconciliation", "eq"),
        ("By_Band total abandoned value = Scenarios abandoned value", f"=By_Band!E{brows['total']}", "=sel_V", "Internal", "eq"),
        ("By_Band total messages = Scenarios messages", f"=By_Band!G{brows['total']}", "=sel_M", "Internal", "eq"),
        ("By_Band total net contribution (moderate) = Scenarios", f"=By_Band!M{brows['total']}",
         f"=Scenarios!D{srows['net_contribution']}", "Internal", "eq"),
        ("Net contribution at the break-even rate = 0 (moderate inputs)",
         f"=IF(ISNUMBER(Scenarios!D{srows['break_even_rate']}),in_margin*Scenarios!D{srows['break_even_rate']}*sel_V-in_cost*sel_M"
         f"-in_discount*(sel_VO+Scenarios!D{srows['break_even_rate']}*sel_V),0)", 0, "Internal", "zero"),
    ]
    for s, col in SCEN_COLS.items():
        items.append((f"{s.title()}: recovered revenue <= abandoned value", f"=Scenarios!{col}{srows['recovered_revenue']}-sel_V", 0,
                      "Internal", "le"))
    # Python comparisons at default inputs
    sc = t["scenarios"].set_index(["policy", "scenario"])
    text = {"break_even_rate": "not reachable"}
    for s, col in SCEN_COLS.items():
        for k in ["recovery_rate"] + rc.OUTPUTS:
            vals = [sc.loc[(p, s), k] for p in rc.POLICIES]
            vals = [text.get(k, "n/a") if _py(v) is None else _py(v) for v in vals]
            items.append((f"Python = Excel: {s} · {k.replace('_', ' ')}", f"=Scenarios!{col}{srows[k]}", vals, "Python", "eq"))
    sb = t["scenarios_by_band"]
    for b in bands:
        for k, col in [("recovered_revenue", "J"), ("net_contribution", "M")]:
            vals = []
            for p in rc.POLICIES:
                m = sb[(sb.policy == p) & (sb.price_band == b) & (sb.scenario == "moderate")]
                vals.append(float(m[k].iloc[0]) if len(m) else 0.0)
            items.append((f"Python = Excel: {b} · moderate · {k.replace('_', ' ')}", f"=By_Band!{col}{brows[b]}", vals, "Python", "eq"))
    for name, *_rest in GRIDS:
        g = t[name]
        axis_key = [c for c in g.columns if c not in ("policy", "recovery_rate", "net_contribution", "break_even_rate")][0]
        for (rate, v), ref in spos[name]["cells"].items():
            vals = [float(g[(g.policy == p) & np.isclose(g.recovery_rate, rate) & np.isclose(g[axis_key], v)].net_contribution.iloc[0])
                    for p in rc.POLICIES]
            items.append((f"Python = Excel: {name} · rate {rate:g} · {axis_key} {v:g}", f"=Sensitivity!{ref}", vals, "Python", "eq"))
        for v, ref in spos[name]["be"].items():
            vals = []
            for p in rc.POLICIES:
                x = g[(g.policy == p) & np.isclose(g[axis_key], v)].break_even_rate.iloc[0]
                vals.append("not reachable" if _py(x) is None else _py(x))
            items.append((f"Python = Excel: {name} · break-even · {axis_key} {v:g}", f"=Sensitivity!{ref}", vals, "Python", "eq"))
    # default-axis flags
    axis_ok = []
    dr = 9
    for name, *_rest in GRIDS:
        p = spos[name]
        for v, col in p["axis_cols"].items():
            axis_ok.append(f"Sensitivity!{col}{p['axis_row']}=Checks!$J${dr}")
            _cell(ws, f"J{dr}", v, Font(color="808080"))
            dr += 1
        r1, r2 = p["rate_rows"]
        for i, rate in enumerate(rc.GRID_RATES):
            axis_ok.append(f"Sensitivity!B{r1 + i}=Checks!$J${dr}")
            _cell(ws, f"J{dr}", rate, Font(color="808080"))
            dr += 1
    _cell(ws, "J8", "Default grid axes", F_HDR, FILL_HDR)
    inputs_ok = ("=AND(in_r_cons=def_r_cons,in_r_mod=def_r_mod,in_r_opt=def_r_opt,in_cost=def_cost,"
                 "in_discount=def_discount,in_margin=def_margin," + ",".join(axis_ok) + ")")
    _cell(ws, "B6", inputs_ok, F_BOLD)
    _name(wb, "chk_inputs_default", "Checks", "$B$6")
    # python value columns (K = daily bundle, L = per cart)
    _cell(ws, "K8", f"Python: {LABEL['daily_bundle']}", F_HDR, FILL_HDR)
    _cell(ws, "L8", f"Python: {LABEL['per_cart']}", F_HDR, FILL_HDR)
    for i, (label, xf, exp, kind, mode) in enumerate(items):
        r = 9 + i
        _cell(ws, f"A{r}", i + 1)
        _cell(ws, f"B{r}", label)
        _cell(ws, f"C{r}", xf, fmt="#,##0.000000")
        if kind == "Python":
            _cell(ws, f"K{r}", exp[0], Font(color="808080"), fmt="#,##0.000000")
            _cell(ws, f"L{r}", exp[1], Font(color="808080"), fmt="#,##0.000000")
            _cell(ws, f"D{r}", f'=IF(in_policy="{LABEL["daily_bundle"]}",K{r},L{r})', fmt="#,##0.000000")
            _cell(ws, f"E{r}", f'=IF(NOT(chk_inputs_default),"SKIPPED (inputs changed)",IF(AND(ISNUMBER(C{r}),ISNUMBER(D{r})),'
                               f'IF(ABS(C{r}-D{r})<=chk_tol*MAX(1,ABS(D{r})),"PASS","FAIL"),IF(C{r}=D{r},"PASS","FAIL")))')
        else:
            _cell(ws, f"D{r}", exp, fmt="#,##0.000000")
            if mode == "eq":
                st = f'=IF(ABS(C{r}-D{r})<=MAX(chk_abs,chk_tol*ABS(D{r})),"PASS","FAIL")'
            elif mode == "zero":
                st = f'=IF(ABS(C{r})<=MAX(chk_abs,chk_tol*sel_V),"PASS","FAIL")'
            else:
                st = f'=IF(C{r}<=MAX(chk_abs,chk_tol*sel_V),"PASS","FAIL")'
            _cell(ws, f"E{r}", st)
        _cell(ws, f"F{r}", kind, fill=FILL_OBS if kind == "Reconciliation" else (FILL_DER if kind == "Python" else None))
    last = 8 + len(items)
    _cell(ws, "B4", f'=IF(COUNTIF(E9:E{last},"FAIL")=0,"ALL CHECKS PASS","CHECK FAILURES: see below")', F_BOLD)
    _cell(ws, "C4", f'=COUNTIF(E9:E{last},"PASS")', fmt=FMT_INT)
    _cell(ws, "D4", f'=COUNTIF(E9:E{last},"SKIPPED (inputs changed)")', fmt=FMT_INT)
    _cell(ws, "C3", "PASS", F_BOLD, border=False)
    _cell(ws, "D3", "SKIPPED", F_BOLD, border=False)
    ws.conditional_formatting.add(f"E9:E{last}", CellIsRule(operator="equal", formula=['"FAIL"'], fill=PatternFill("solid", fgColor="FFC7CE")))
    ws.conditional_formatting.add(f"E9:E{last}", CellIsRule(operator="equal", formula=['"PASS"'], fill=PatternFill("solid", fgColor="C6EFCE")))
    ws.conditional_formatting.add("B4", CellIsRule(operator="equal", formula=['"ALL CHECKS PASS"'], fill=PatternFill("solid", fgColor="C6EFCE")))
    _widths(ws, {"A": 22, "B": 78, "C": 18, "D": 18, "E": 24, "F": 15, "J": 14, "K": 18, "L": 18})
    ws.freeze_panes = "A9"
    _protect(ws)
    return len(items)


# ----------------------------------------------------------------------------------------------- build / verify

def build_workbook(t: dict[str, pd.DataFrame], path: Path, deciles: pd.DataFrame | None = None) -> None:
    wb = openpyxl.Workbook()
    _readme(wb)
    _inputs(wb, t)
    pos = _observed(wb, t)
    srows = _scenarios(wb)
    brows = _by_band(wb, pos["bands"])
    spos = _sensitivity(wb)
    _charts(wb, srows, brows, pos["bands"])
    _targeting(wb, deciles)
    _notes(wb)
    _checks(wb, t, srows, brows, spos, pos["bands"])
    wb.calculation.fullCalcOnLoad = True
    for ws in wb.worksheets:
        ws.sheet_view.showGridLines = False
        ws.page_setup.orientation = "landscape"                      # print / PDF: one page wide per sheet
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


_ERR = ("#REF!", "#DIV/0!", "#VALUE!", "#NAME?", "#N/A", "#NUM!", "#NULL!", "Err:")


def lint_workbook(path: Path) -> list[Check]:
    wb = openpyxl.load_workbook(path)
    formulas, strings = [], []
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str):
                    (formulas if c.value.startswith("=") else strings).append((ws.title, c.coordinate, c.value))
    names = set(wb.defined_names.keys())
    bad_lit = []
    for sh, coord, f in formulas:
        g = re.sub(r'"[^"]*"', "", f)                               # string literals
        g = re.sub(r"'[^']*'!|\b[A-Za-z_]+!", "", g)                # sheet prefixes
        g = re.sub(r"\$?[A-Z]{1,3}\$?\d+", "", g)                   # cell references
        g = re.sub(r"\b[A-Za-z_][A-Za-z0-9_]*\b", "", g)            # names and functions
        lits = [x for x in re.findall(r"\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", g) if float(x) not in (0.0, 1.0)]
        if lits:
            bad_lit.append(f"{sh}!{coord}")
    unresolved = []
    for n in names:
        dn = wb.defined_names[n]
        for sheet, ref in dn.destinations:
            if sheet not in wb.sheetnames:
                unresolved.append(n)
    used = " ".join(f for _, _, f in formulas)
    unused_inputs = [n for n in names if n.startswith("in_") and not re.search(rf"\b{n}\b", used)]
    leaks = [f"{sh}!{co}" for sh, co, s in strings + formulas if re.search(r"(/home/|/Users/|\b[A-Za-z]:\\|/tmp/)", s)]
    errs = [f"{sh}!{co}" for sh, co, s in strings + formulas if any(e in s for e in _ERR)]
    banner = all(any("HYPOTHETICAL" in str(c.value) for row in wb[s].iter_rows(max_row=3) for c in row)
                 for s in ["README", "Inputs", "Scenarios", "By_Band", "Sensitivity", "Charts"])
    inputs_unlocked = all(not wb["Inputs"][f"B{r}"].protection.locked for r in range(6, 13))
    protected = all(wb[s].protection.sheet for s in ["Observed", "Scenarios", "Checks", "Inputs"])
    return [Check("workbook lint: no hard-coded numbers in formulas (except 0 and 1)", "[]", str(bad_lit[:5])),
            Check("workbook lint: every defined name points to an existing sheet", "[]", str(unresolved)),
            Check("workbook lint: every input is used by a formula", "[]", str(unused_inputs)),
            Check("workbook lint: no error values and no absolute paths", "[]/[]", f"{errs[:5]}/{leaks[:5]}"),
            Check("workbook lint: every model sheet carries the HYPOTHETICAL banner", True, banner),
            Check("workbook lint: inputs unlocked, data and model sheets protected", True, bool(inputs_unlocked and protected))]


def _recalc(path: Path, out_dir: Path) -> Path | None:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice is None:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run([soffice, "--headless", "--calc", "--convert-to", "xlsx", "--outdir", str(out_dir), str(path)],
                   capture_output=True, text=True, timeout=300, check=True)
    return out_dir / path.name


def _close(a, b) -> bool:
    if isinstance(b, str) or isinstance(a, str):
        return a == b
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= TOL * max(1.0, abs(float(b)))


def verify_workbook(path: Path, t: dict[str, pd.DataFrame], work_dir: Path) -> tuple[list[Check], str]:
    """Lint always; recalculate with LibreOffice when available (both message policies)."""
    checks = lint_workbook(path)
    if shutil.which("soffice") is None and shutil.which("libreoffice") is None:
        return checks, ("formula lint passed; recalculation skipped (LibreOffice not found). Open the workbook in Excel: "
                        "Checks must read ALL CHECKS PASS.")
    srows = {k: r for k, r in _scenario_rows().items()}
    sc = t["scenarios"].set_index(["policy", "scenario"])
    text = {"break_even_rate": "not reachable"}
    for p in rc.POLICIES:
        src = work_dir / f"policy_{p}" / path.name
        src.parent.mkdir(parents=True, exist_ok=True)
        wb = openpyxl.load_workbook(path)
        wb["Inputs"]["B6"].value = LABEL[p]
        wb.save(src)
        out = _recalc(src, work_dir / f"policy_{p}" / "recalc")
        v = openpyxl.load_workbook(out, data_only=True)
        errs = [f"{ws.title}!{c.coordinate}" for ws in v.worksheets for row in ws.iter_rows() for c in row
                if isinstance(c.value, str) and any(e in c.value for e in _ERR)]
        ck = v["Checks"]
        statuses = [ck[f"E{r}"].value for r in range(9, ck.max_row + 1) if ck[f"A{r}"].value is not None]
        checks.append(Check(f"workbook recalculated ({LABEL[p]}): no error values", "[]", str(errs[:5])))
        checks.append(Check(f"workbook recalculated ({LABEL[p]}): Checks sheet reads ALL CHECKS PASS with every check PASS",
                            f"ALL CHECKS PASS/{len(statuses)}", f"{ck['B4'].value}/{sum(s == 'PASS' for s in statuses)}"))
        s = v["Scenarios"]
        bad = []
        for scen, col in SCEN_COLS.items():
            for k in ["recovery_rate"] + rc.OUTPUTS:
                exp = sc.loc[(p, scen), k]
                exp = text.get(k, "n/a") if _py(exp) is None else _py(exp)
                if not _close(s[f"{col}{srows[k]}"].value, exp):
                    bad.append(f"{scen}:{k}")
        checks.append(Check(f"workbook recalculated ({LABEL[p]}): every scenario output = Python (read back independently)",
                            "[]", str(bad[:5])))
        shutil.rmtree(work_dir / f"policy_{p}", ignore_errors=True)
    return checks, "formula lint passed; recalculated headless in LibreOffice for both message policies; every result = Python."


def _scenario_rows() -> dict:
    """Row of every Scenarios output (the layout does not depend on the data)."""
    return _scenarios(openpyxl.Workbook())


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Build and check the Day 9 Excel what-if workbook from the Day 9 CSVs.")
    p.add_argument("--csv-dir", default=str(config.REPORTS_DIR / "day09_recovery"))
    p.add_argument("--day8-dir", default=str(config.REPORTS_DIR / "day08_propensity"), help="'' to skip")
    p.add_argument("--out", default=str(config.PROJECT_ROOT / "excel" / "recovery_what_if.xlsx"))
    p.add_argument("--work-dir", default=str(config.INTERIM_DIR / "recovery_build"))
    a = p.parse_args(argv)
    t = load_tables(Path(a.csv_dir))
    d8 = Path(a.day8_dir) if a.day8_dir else None
    deciles = pd.read_csv(d8 / "test_deciles.csv") if d8 is not None and (d8 / "test_deciles.csv").exists() else None
    work = Path(a.work_dir)
    work.mkdir(parents=True, exist_ok=True)
    tmp = work / "recovery_what_if.xlsx"
    build_workbook(t, tmp, deciles)
    checks, note = verify_workbook(tmp, t, work)
    for c in checks:
        print(f"{'PASS' if c.passed else 'FAIL'}  {c.name}", file=sys.stderr)
    if not all(c.passed for c in checks):
        tmp.unlink(missing_ok=True)
        sys.exit("Workbook checks FAILED - workbook not written.")
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(tmp, out)
    tmp.unlink(missing_ok=True)
    print(f"workbook written ({note})", file=sys.stderr)


if __name__ == "__main__":
    main()
