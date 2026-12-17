# E-commerce Funnel & Retention Diagnostics

An end-to-end data analytics project investigating customer behaviour, conversion, cart abandonment, retention and revenue-recovery opportunities using over **16.5 million e-commerce events**.

The project transforms raw clickstream data into business KPIs, statistical analyses, predictive models, an Excel scenario-planning tool and a six-page Power BI dashboard.

**Project status: Complete**

**Tech stack:** Python | SQL | DuckDB | pandas | SciPy | Statsmodels | scikit-learn | Excel | Power BI | DAX | Power Query

---

## 1. Business Problem

E-commerce businesses generate large volumes of behavioural data, but raw event counts alone do not explain:

- Where potential customers drop out of the purchase funnel.
- How frequently customers abandon their shopping carts.
- Which customers contribute the most revenue.
- Whether customers return and make repeat purchases.
- Which abandoned carts are more likely to convert.
- Whether a reminder campaign could generate additional revenue.

This project addresses these questions through a reproducible analytics workflow, from raw-data validation to business recommendations and dashboard reporting.

## 2. Dataset

**Source:** REES46 E-commerce Events History, Cosmetics Shop
**Platform:** Kaggle — `mkechinov/ecommerce-events-history-in-cosmetics-shop
**Period:** October 2019 – January 2020 (UTC)

| Dataset metric | Count |
|---|---:|
| Raw events | 16,536,158 |
| Processed events | 15,667,350 |
| Unique visitors | 1,341,499 |
| Products | 51,428 |
| Event types | 4 |

The four event types are:
- `view`
- `cart`
- `remove_from_cart`
- `purchase`

The analysis uses four monthly CSV files: October 2019, November 2019, December 2019 and January 2020.

Raw and processed datasets are not committed to the repository.

## 3. Key Business Findings

### Overall performance

Across the four-month period:

| KPI | Result |
|---|---:|
| Visitors | 1,341,499 |
| Buyers | 92,652 |
| Total sessions | 3,614,959 |
| Purchasing sessions | 126,503 |
| Estimated revenue | 5,141,266.90 |
| User conversion rate | 6.91% |
| Session conversion rate | 3.50% |
| Average order value proxy | 40.64 |

Revenue is estimated from valid purchase-event prices.

### Conversion funnel

The nested, presence-based session funnel showed:

| Funnel stage | Sessions | Conversion |
|---|---:|---:|
| View | 3,411,359 | — |
| View + cart | 642,898 | 18.85% |
| View + cart + valid purchase | 86,873 | 13.51% |

The largest absolute loss occurs between viewing and adding to cart. However, the cart-to-purchase stage has the higher percentage drop-off.

The analysis also compares nested and chronological funnels to avoid treating every session containing these events as a genuine ordered conversion journey.

### Cart abandonment

- **75.78%** of fully observed first-cart events were not followed by a purchase of the same product within 14 days.
- The result is based on 3,170,427 eligible carts.
- Abandoned carts represented approximately **12.95 million** in value at cart-time prices.
- The most expensive product-price quintile accounted for 11.19% of abandoned carts but 44.18% of their estimated value.

The value-at-risk figure is an upper-bound estimate, not actual lost revenue. A cart does not necessarily represent purchase intent.

### Customer retention and segmentation

The retention analysis uses first-observed purchase cohorts, censoring-aware repeat-purchase measurement and RFM segmentation.

Key findings:

- The 30-day repeat purchase rate was **14.06%** among buyers with complete follow-up.
- The Champions segment represented 5.39% of buyers but contributed 20.67% of revenue.
- Champions averaged 4.44 purchasing sessions per buyer, compared with 1.00 among Recent One-time buyers.

This suggests that purchase frequency is an important contributor to customer value.

### Purchase propensity modelling

A chronological machine-learning workflow compares Logistic Regression with Gradient Boosting to rank carts that remain unpurchased one hour after carting.

Key test-set results:

| Metric | Result |
|---|---:|
| Selected model | Gradient Boosting |
| PR-AUC | 0.2766 |
| Test-set baseline purchase rate | 12.30% |
| PR-AUC / baseline | 2.25x |
| ROC-AUC | 0.7438 |
| Purchase rate in top 10% of scored carts | 33.35% |

The model identifies carts with higher subsequent purchase likelihood. It does **not** establish that those customers can be persuaded by a reminder or discount.

### Cart-recovery scenario analysis

The recovery analysis evaluates a hypothetical reminder sent one hour after carting.

- 2,107,946 carts (66.49% of eligible first carts) met the individual reminder-candidate rule.
- Sending one message per user per UTC due day reduced the message count by **79.53%**.
- Hypothetical recovery rates of 1%, 3% and 5% were modelled.
- Under the default daily-bundle assumptions, the 3% scenario produced approximately 77,670 in net contribution.

These are scenario calculations, not observed campaign results or revenue forecasts. The model also demonstrates how discounts can materially change break-even economics.

---

## 4. Power BI Dashboard

The completed dashboard is delivered as a Power BI Project (`.pbip`), with a semantic model and report definition.

**Dashboard:** `powerbi/ecommerce_funnel_retention.pbip`

It contains six report pages:

| Page | Focus | Visuals |
|---|---|---:|
| Executive Overview | Overall business performance and headline KPIs | 15 |
| Conversion Funnel | Funnel progression and conversion behaviour | 12 |
| Cart Abandonment | Abandonment rates and value at risk | 18 |
| Customer Analytics | Retention, cohorts and RFM segmentation | 16 |
| Recovery Opportunities | Reminder scenarios and hypothetical economics | 24 |
| About & Checks | Definitions, methodology and validation results | 9 |

**Dashboard inventory:**
- 6 report pages
- 94 visuals
- 33 semantic-model tables
- 18 relationships
- 139 DAX measures

The Power BI model uses published Day 4–Day 9 analytical outputs. It does not independently recalculate the underlying business metrics.

### Power BI validation

The dashboard was checked against the source exports using Power BI Desktop.

| Validation | Result |
|---|---:|
| Export validations | 57/57 passed |
| PBIP project validations | 29/29 passed |
| Expected tables found | 33/33 |
| Table row counts matched | 33/33 |
| Measures compiled and ready | 139/139 |
| Relationships matched | 18/18 |
| DAX reconciliation checks | 96/96 passed |
| Independent reconciliation checks | 96/96 passed |

The Desktop validation also confirmed zero disagreements between the DAX reconciliation results and the independent comparison.

The Power BI checks script performs read-only model inventory and reconciliation checks against the model open in Power BI Desktop.

---

## 5. Technical Workflow

The project follows a staged analytics pipeline:

1. **Data acquisition and manifest verification** — download and verify the exact source files using file size, row count and SHA-256.
2. **Data profiling and quality audit** — inspect event distributions, missing values, duplicates and data-quality issues.
3. **Data cleaning** — apply documented cleaning and deduplication rules.
4. **Business KPIs** — calculate visitors, buyers, sessions, revenue and conversion metrics.
5. **Conversion funnel** — analyse session and user funnels, drop-offs and conversion patterns.
6. **Cart abandonment** — measure purchase timing, removals, censoring and estimated value at risk.
7. **Retention and RFM** — build purchase cohorts, calculate repeat purchase rates and segment customers.
8. **Purchase propensity** — construct point-in-time features, compare models and evaluate on a chronological holdout.
9. **Recovery scenarios** — model reminder strategies, message costs, hypothetical recovery and break-even points.
10. **Power BI delivery** — export analytical outputs, generate the PBIP project and reconcile dashboard measures against source data.

Statistical analysis includes user-clustered bootstrap confidence intervals and Benjamini–Hochberg correction where appropriate.

---

## 6. Repository Structure

```text
data/
    raw/                 Raw monthly CSV files (not committed)
    processed/           Cleaned Parquet data (not committed)

src/
    Python pipeline and analysis modules

sql/
    Business KPI, funnel, abandonment,
    retention, propensity and recovery queries

notebooks/
    Exploratory analysis

tests/
    Data-quality and analytical validation tests

excel/
    recovery_what_if.xlsx

powerbi/
    ecommerce_funnel_retention.pbip
    SemanticModel/
    Report/
    data/
    model/
    theme.json
    tools/

reports/
    Day 2–Day 10 reports, findings and validations

docs/
    Data dictionary, quality notes, cleaning rules,
    metric definitions, data manifest and Power BI guide
```

## 7. Reproducing the Analysis

### Requirements

- Python 3.11 or 3.12
- Windows PowerShell (commands below)
- Kaggle account and Kaggle CLI
- Power BI Desktop for dashboard inspection and Desktop validation

### Step 1: Set up the environment

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### Step 2: Download the source files

Log in to Kaggle first:

```powershell
kaggle auth login
```

Download the four monthly files:

```powershell
kaggle datasets download mkechinov/ecommerce-events-history-in-cosmetics-shop -f 2019-Oct.csv -p data/raw --unzip

kaggle datasets download mkechinov/ecommerce-events-history-in-cosmetics-shop -f 2019-Nov.csv -p data/raw --unzip

kaggle datasets download mkechinov/ecommerce-events-history-in-cosmetics-shop -f 2019-Dec.csv -p data/raw --unzip

kaggle datasets download mkechinov/ecommerce-events-history-in-cosmetics-shop -f 2020-Jan.csv -p data/raw --unzip
```

Only these four monthly files are included in the analysis.

### Step 3: Verify the dataset

```powershell
python -m src.manifest verify
```

The verification checks file sizes, row counts and SHA-256 hashes against `docs/data_manifest.md`.

If verification fails, stop and investigate the mismatch before rebuilding the analysis.

### Step 4: Run the pipeline

```powershell
python -m src.pipeline
```

The pipeline runs the project's analytical stages, from data auditing and cleaning through KPI generation, funnel analysis, abandonment, retention, propensity, recovery and Power BI outputs.

### Step 5: Run tests

```powershell
python -m pytest
```

Tests requiring cleaned real data are skipped automatically when the processed dataset is unavailable.

### Step 6: Open the Power BI project

Open:

```text
powerbi/ecommerce_funnel_retention.pbip
```

For Desktop model inventory and reconciliation checks, open the project in Power BI Desktop and run:

```powershell
powershell -ExecutionPolicy Bypass -File powerbi\tools\run_checks.ps1
```

The script checks the open Desktop model and performs read-only reconciliation against the exported source data.

---

## 8. Documentation and Reports

| File | Description |
|---|---|
| `docs/data_dictionary.md` | Dataset columns, types and meanings |
| `docs/data_quality_notes.md` | Profiling issues and data-quality findings |
| `docs/cleaning_rules.md` | Approved cleaning and deduplication rules |
| `docs/metric_definitions.md` | Metric definitions and measurement decisions |
| `docs/data_manifest.md` | Raw file sizes, row counts and SHA-256 hashes |
| `reports/day02_audit_report.md` | Raw-data audit |
| `reports/day03_cleaning_log.md` | Cleaning operations and validation |
| `reports/day04_kpi_report.md` | Business performance KPIs |
| `reports/day05_funnel_report.md` | Funnel results and statistical analysis |
| `reports/day05_findings.md` | Funnel findings and limitations |
| `reports/day06_measurements_report.md` | Cart-to-purchase timing, removals and price changes |
| `reports/day06_abandonment_report.md` | Abandonment and value-at-risk analysis |
| `reports/day06_findings.md` | Abandonment findings and limitations |
| `reports/day07_retention_report.md` | Cohort retention and RFM results |
| `reports/day07_findings.md` | Retention and customer-segmentation findings |
| `reports/day08_propensity_report.md` | Model evaluation and confidence intervals |
| `reports/day08_diagnostics_report.md` | Feature-drift and model diagnostics |
| `reports/day08_findings.md` | Propensity findings and limitations |
| `reports/day09_recovery_report.md` | Reminder and recovery scenario analysis |
| `reports/day09_findings.md` | Recovery economics and sensitivity findings |
| `reports/day10_powerbi_export_report.md` | Power BI export validations |
| `reports/day10_powerbi_project_report.md` | Power BI Project generation and validations |
| `docs/powerbi_guide.md` | Dashboard structure, model and usage guide |

Additional implementation details are documented in the corresponding modules under `src/` and SQL files under `sql/`.

---

## 9. Important Methodological Limitations

The findings should be interpreted within the limits of the source data and measurement design.

- **Limited observation period:** the dataset covers four months and does not represent a full annual retail cycle.
- **No verified order identifier:** purchasing sessions and purchase events are not necessarily equivalent to unique orders.
- **Revenue estimation:** revenue is estimated from valid purchase-event prices. The dataset does not provide a verified order quantity for calculating conventional order revenue.
- **Cart abandonment:** abandonment is measured at the user–product level, not the customer level. A customer may abandon one product but purchase another.
- **Right-censoring:** carts without a complete 14-day observation window are excluded from the abandonment classification.
- **Propensity versus causality:** purchase propensity does not measure whether a reminder changes customer behaviour. A randomized experiment is needed to estimate campaign uplift.
- **Hypothetical recovery scenarios:** recovery rates, message costs, discounts and margins are assumptions, not observed campaign outcomes.
- **Historical data:** results describe the analysed 2019–2020 period and should not be treated as current store performance.

---

## 10. Project Objective

The goal was to build a complete, reproducible analytics project that connects raw behavioural data to measurable business questions.

The final deliverables include a validated analytical pipeline, statistical findings, customer segmentation, a predictive model, an interactive recovery-planning workbook and a Power BI dashboard with reconciled measures.

**The emphasis is on analytical reliability, transparent assumptions and business interpretation—not just visualisations or model accuracy.**