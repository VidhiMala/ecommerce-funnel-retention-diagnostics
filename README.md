# E-commerce Funnel & Retention Diagnostics

> 🚧 Work in progress: Days 1–9 complete on real data; Day 10 (Power BI dashboard) in progress: the dashboard is generated as a Power BI Project (model, measures, six pages and checks); waiting for the refresh and the 96/96 reconciliation in Power BI Desktop. Executive summary will be added once the analysis is complete.

End-to-end analysis of real e-commerce clickstream data (REES46 cosmetics store, Oct 2019 – Jan 2020):
conversion funnel, cart abandonment, cohort retention, RFM segmentation, purchase-propensity modelling,
revenue-recovery scenarios and an A/B test plan.

**Stack:** Python · DuckDB · SQL · pandas · SciPy/Statsmodels · scikit-learn · Excel · Power BI

## Repository structure
```
data/raw/         raw monthly CSVs (not committed)
data/processed/   cleaned Parquet (not committed)
src/              Python pipeline modules
sql/              business SQL queries
notebooks/        exploration only
tests/            data-quality tests (pytest)
excel/            what-if recovery model
powerbi/          dashboard: generated Power BI Project (.pbip), its data (powerbi/data), Power Query + DAX (powerbi/model), theme, checks script (powerbi/tools)
reports/          profiles, figures, insights report
docs/             plans and metric definitions
```

## Reproduce

Requires Python 3.11 or 3.12. Commands are for Windows PowerShell; on macOS/Linux activate with `source .venv/bin/activate`.

**1. Environment**
```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

**2. Download the four raw files** (Kaggle account needed; log in once with `kaggle auth login`)
```bash
kaggle datasets download mkechinov/ecommerce-events-history-in-cosmetics-shop -f 2019-Oct.csv -p data/raw --unzip
kaggle datasets download mkechinov/ecommerce-events-history-in-cosmetics-shop -f 2019-Nov.csv -p data/raw --unzip
kaggle datasets download mkechinov/ecommerce-events-history-in-cosmetics-shop -f 2019-Dec.csv -p data/raw --unzip
kaggle datasets download mkechinov/ecommerce-events-history-in-cosmetics-shop -f 2020-Jan.csv -p data/raw --unzip
```
Only these four monthly files are in scope. Other files in the dataset are not used.

**3. Verify the files are exactly the ones analysed** (size, row count and SHA-256 in `docs/data_manifest.md`)
```bash
python -m src.manifest verify
```
If this reports a mismatch (for example a newer dataset version on Kaggle), stop: results won't be comparable.

**4. Rebuild everything** (verify → audit → clean → kpis → funnel → measure06 → abandonment → retention → propensity → recovery → powerbi; later stages are added as the project grows)
```bash
python -m src.pipeline
```

**5. Tests**
```bash
python -m pytest
```
Tests on real data skip automatically when the cleaned data isn't present.

## Documentation
| File | Contents |
|---|---|
| `docs/data_dictionary.md` | Columns, types, meaning, observed quality |
| `docs/data_quality_notes.md` | Issues found in profiling (DQ-01 to DQ-14) |
| `docs/cleaning_rules.md` | Approved cleaning rules (C1–C12, A1, A2) |
| `docs/metric_definitions.md` | Approved, proposed and pending metric definitions |
| `docs/data_manifest.md` | Exact raw files: size, rows, SHA-256 |
| `reports/day02_audit_report.md` | Raw-data audit results |
| `reports/day03_cleaning_log.md` | Cleaning results and validations |
| `sql/01`–`sql/04` | Business performance queries (KPIs, trends, weekday/hour, categories/brands) |
| `reports/day04_kpi_report.md` | Day 4 KPI results and validations |
| `sql/05`–`sql/08` | Funnel queries: session/user funnels, cross-session recovery, monthly, category/brand/price-band funnels |
| `src/stats.py` | User-clustered bootstrap, Benjamini–Hochberg, Wilson reference intervals |
| `reports/day05_funnel_report.md` | Day 5 funnel results, confidence intervals, tests and validations |
| `reports/day05_findings.md` | Day 5 findings: observed results vs interpretation, limitations |
| `sql/m06_measurements.sql`, `src/day06_measure.py` | Day 6 read-only measurements (cart→purchase delay, removals, price changes) |
| `docs/day06_report_outline.md` | Design of the Day 6 abandonment / leakage report |
| `sql/09`–`sql/11`, `src/abandonment.py` | Cart abandonment (first cart per user × product, 14-day window, censored carts never abandoned), revenue leakage (value at risk), cart removals (upgrade 1A) |
| `reports/day06_measurements_report.md` | Day 6 read-only measurements behind the abandonment decisions (delay distribution, censoring, removals, price changes) |
| `reports/day06_abandonment_report.md` | Day 6 results, confidence intervals, tests and validations (51/51 on real data) |
| `reports/day06_findings.md` | Day 6 findings: abandonment, conversion timing, value at risk, price bands, removals, hypotheses to test, limitations |
| `sql/12`–`sql/16`, `src/retention.py` | First-observed purchase cohorts and retention, censoring-aware repeat purchase, tie-safe RFM scores, six RFM segments and their profiles |
| `reports/day07_retention_report.md` | Day 7 results, confidence intervals, tests and validations (41/41 on real data) |
| `reports/day07_findings.md` | Day 7 findings: cohort retention, 30-day repeat rate, six RFM segments and their revenue, hypotheses to test, limitations |
| `sql/17`–`sql/18`, `src/propensity.py` | Abandoned-cart purchase propensity: carts still unbought 1 hour after carting, point-in-time features, chronological train / validation / test split, logistic regression vs gradient boosting, validation-only calibration and threshold, one test evaluation with whole-user bootstrap CIs |
| `reports/day08_propensity_report.md` | Day 8 results, bootstrap confidence intervals and validations (41/41 on real data) |
| `src/day08_diagnostics.py`, `reports/day08_diagnostics_report.md` | Read-only check of feature drift between the chronological sets (session duration in detail): distributions, PSI, effect on the saved model on validation rows; nothing is retrained (6/6 on real data) |
| `reports/day08_findings.md` | Day 8 findings: test PR-AUC 2.25× the base rate, gains by decile, key signals, the session-duration investigation, propensity vs reminder persuadability, limitations |
| `sql/19`, `src/recovery.py` | Cart-recovery what-if scenarios: reminder due 1 hour after carting, carts removed by then excluded, daily-bundle or per-cart messages, recovery counted only on otherwise-abandoned carts, hypothetical 1% / 3% / 5% rates, costs, break-even, sensitivity grids, whole-user bootstrap CIs of the observed bases |
| `src/recovery_workbook.py`, `excel/recovery_what_if.xlsx` | Excel what-if model built from the Day 9 tables: editable hypothetical inputs, live formulas, by-band view, sensitivity grids, charts, a Checks sheet; verified by formula lint and a headless LibreOffice recalculation |
| `reports/day09_recovery_report.md` | Day 9 results, bootstrap confidence intervals and validations (46/46 on real data) |
| `reports/day09_findings.md` | Day 9 findings: who a 1-hour reminder could reach, daily-bundle economics, hypothetical 1% / 3% / 5% scenarios, break-even and sensitivity (discounts dominate), price bands, limitations; observed vs hypothetical labelled throughout |
| `src/powerbi_export.py`, `powerbi/data/`, `powerbi/model/` | Power BI tables reshaped from the published Day 4–9 CSVs (no metric recalculated), typed Power Query, all DAX measures, and 96 reconciliation checks that each DAX measure must pass against the source CSVs |
| `src/powerbi_project.py`, `powerbi/ecommerce_funnel_retention.pbip` (+ `.SemanticModel/`, `.Report/`) | The dashboard as code: a Power BI Project (TMDL model with 33 queries, 18 relationships and 139 measures; PBIR report with six pages) generated from the export only, with its own validations (labels, periods, hypothetical visuals on page 5 only, no hand-typed figures) |
| `powerbi/tools/run_checks.ps1` | Runs the 96 reconciliation checks and the model inventory against the model open in Power BI Desktop (read-only) |
| `docs/powerbi_guide.md`, `powerbi/theme.json` | Dashboard guide: the Desktop steps, data model, relationships, measures, page layouts, observed vs hypothetical styling, QA checklist, delivery |
| `reports/day10_powerbi_export_report.md`, `reports/day10_powerbi_project_report.md` | Day 10 export validations (57/57) and project validations |

## Data
REES46 eCommerce events, cosmetics shop — Kaggle: `mkechinov/ecommerce-events-history-in-cosmetics-shop`.
