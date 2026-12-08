# Project memory: E-commerce Funnel & Retention Diagnostics

> **New session? Start here.** Read this whole file, then `docs/upgrade_plan.md`. Check **Status** at the bottom for the next step, greet the user with where we are, and continue. Don't redo finished steps.

This file carries the project context between sessions. Read it first; update **Status** at the end of every working day.

## Goal
An end-to-end data analytics portfolio project on real REES46 e-commerce clickstream data (Oct 2019 – Jan 2020). Analyses: business KPIs, conversion funnel, cart abandonment, cohort retention, RFM, revenue recovery scenarios, recommendations.

## Roles and rules
- Claude acts as senior Data Analyst, mentor and coding assistant. **The user builds the project**: Claude explains each module, the user runs it locally, and Claude verifies the output and debugs.
- Work step by step. Test each module before moving on.
- Never assume the data's structure: inspect the real files first.
- **Never fabricate data, results, statistics or insights.** Every number comes from real outputs.
- Code must be modular, documented, and bounded in memory: DuckDB for scanning, Parquet for storage.
- Python and DuckDB are the single source of metrics; Excel and Power BI read the exported tables.
- Depth and business insight over complexity.
- **Ask the user clarifying questions whenever an answer would change the work** (data choices, metric definitions, assumptions, tool access, presentation preferences). Don't guess silently; state any assumption explicitly.

## Stack
Python (pandas, numpy, scipy, statsmodels, scikit-learn), DuckDB, SQL, Excel, Power BI, Git/GitHub.

## Deliverables
1. Python pipeline (`python -m src.pipeline`) + pytest data-quality tests
2. 15+ SQL business queries in `sql/`
3. Excel what-if recovery model
4. 4-page Power BI dashboard (+ PDF export and GIF walkthrough)
5. Insights report with an executive one-pager and limitations
6. Public GitHub repo with README
7. **(DS)** Cart-session purchase-propensity model: logistic regression baseline vs gradient boosting, time-based split, calibration, feature importance, linked to recovery scenarios
8. **(PA)** A/B test plan for the top recommendation: hypothesis, primary metric, guardrails, power/sample-size calculation

## Timeline: deadline **2026-12-20**, full scope (user decision 2026-12-06)
History: originally 12 days ending Nov 27 (Day 1 = 2026-11-16). Extended on 2026-11-24 to Dec 5 (Option A). The Dec 5 deadline was missed with Day 5 complete, and the user set a **new deadline of 2026-12-20** on 2026-12-06. **Full scope and quality standards are kept: nothing removed or simplified.**
"Deployed" means: a public GitHub repo with CI, a README with the executive summary, the dashboard (PDF + GIF, plus Publish to web if allowed), a live Streamlit app, and a reproducible pipeline.
Every day ends with commit + push and an update to Status below. **Real data first:** every analysis day ends with the user's real-data run and Claude's verification; synthetic fixtures are only for tests. **No analytical threshold is assumed: each is chosen from real-data measurements and approved by the user.**

| Day | Dates | Tasks | Status |
|---|---|---|---|
| 1 | Nov 16 | GitHub repo; venv; download Oct–Jan; run profiler; data dictionary | ✅ |
| 2 | Nov 17–18 | Quality audit | ✅ |
| 3 | Nov 18 | Cleaning rules → Parquet → cleaning log; pipeline; tests; CI; metric definitions; data manifest | ✅ |
| 4 | Nov 24–27 | SQL 01–04: KPIs and trends, top categories/brands | ✅ real data 47/47 (33d4f57) |
| 5 | Nov 27–Dec 6 | SQL 05–08: session/user funnels, chronological funnel, cross-session recovery, monthly, segment funnels; user-clustered bootstrap | ✅ real data 63/63 (0f8642e); findings `reports/day05_findings.md` |
| 6 | Dec 7–8 | Measure cart → purchase delay and duplicate-copy semantics (read-only) → decide abandonment window and leakage valuation → SQL 09–11: cart abandonment, revenue leakage, differentiating analysis (1A / 1B) | ✅ real data 51/51 (01c89d2); findings `reports/day06_findings.md` |
| 7 | Dec 9–10 | SQL 12–16: cohort retention, repeat purchase, RFM segments + profiles | ✅ real data 41/41 (00c62a6); findings `reports/day07_findings.md` |
| 8 | Dec 11–12 | Propensity model: features, time split, logistic vs gradient boosting, calibration, importance | real run 41/41 (user-reported 2026-12-08); outputs + diagnostics to push, then findings |
| 9 | Dec 13 | Bootstrap CIs on recovery; export tables; Excel what-if model; reconciliation check | |
| 10 | Dec 14–15 | Power BI 4-page dashboard | |
| 11 | Dec 16–17 | Insights report, executive one-pager, limitations, A/B test plan; README | |
| 12 | Dec 18 | Streamlit app + deploy; PDF + GIF; Publish to web; v1.0 release candidate | |
| — | Dec 19–20 | **Buffer + final review**; v1.0 release | |

**Hard deadline: 2026-12-20.** Scope is fixed: if a day slips, use the buffer days first and raise it with the user before any cut. The original cut order (Streamlit → GIF → extra SQL beyond 15) applies only if the user approves a cut.

## User profile (answered 2026-11-15)
- Windows, 16 GB RAM, enough disk. Power BI Desktop is available.
- Self-rated 4.5/5 in Python, SQL, Excel and Power BI: keep explanations concise and focused on *why* and on trade-offs, not syntax basics.
- 4–6 hours a day available.
- Has GitHub, Kaggle and a work/school email (Power BI Service: try Publish to web; an org admin may have disabled it).
- Target roles: Data Analyst, Product Analyst, Data Scientist. The README and report should speak to all three.

## Decisions
- Data source: Kaggle `mkechinov/ecommerce-events-history-in-cosmetics-shop`, months Oct 2019 – Jan 2020. **Confirmed by the user.**
- Currency: report in the dataset's original currency (expected USD; verify on Kaggle page). No FX conversion: an exchange rate would add an unsourced assumption.
- Data work runs on the user's machine; the cloud session's network can't reach Kaggle.
- Upgrade plan: `docs/upgrade_plan.md` (must-do: #1, #2, #3).
- **Metric definitions, approved by the user 2026-11-16.** Copy these verbatim into `docs/metric_definitions.md` when it's created on Day 3:
  1. **Time zone:** all timestamps stay in UTC (the raw data carries a `UTC` suffix). Every time-based chart and table is labelled "UTC". No local-time conversion.
  2. **Order (proxy):** one purchasing session, i.e. a `user_session` containing ≥1 `purchase` event, counts as one order. Always state that this is a proxy, **not a verified order count**, because `order_id` is unavailable.
  3. **Estimated purchase revenue:** sum of `price` over `purchase` events where `price > 0`, assuming one unit per purchase row (no `quantity` column). Rows with `price ≤ 0` are excluded from this metric but **kept and flagged** in the dataset. The excluded record count and their summed value are always reported separately.
- **Cleaning gate (user rule, 2026-11-16):** no cleaning or modification of data until the user has seen the audit results and approved the proposed cleaning rules. Raw CSVs are never modified; cleaned output goes to new files only.
- Scope additions approved 2026-11-15: propensity model (DS) and A/B test plan (PA).
- **Deadline: 2026-12-20 with full scope** (set 2026-12-06; previously Dec 5, missed). No component is removed or simplified without the user's explicit approval.

## Status
- [x] Project plan, roadmap and upgrade plan written
- [x] `src/inspect_raw.py` written and smoke-tested (on a dummy file only)
- [x] Day 1 scaffold: folders, .gitignore, requirements.txt, README stub
- [x] Day 1: GitHub repo created: `VidhiMala/ecommerce-funnel-retention-diagnostics` (public), starter files committed
- [x] Day 1: environment set up, data downloaded (4 files, 16,536,158 rows), raw profile pushed (`reports/day01_raw_profile.txt`)
- [x] Day 1: `docs/data_dictionary.md` and `docs/data_quality_notes.md` written; every figure traced to the report
- [x] Day 1 close-out: user reviewed both docs and approved the three metric definitions. **Day 1 approved 2026-11-16.**
- [x] Day 2 step 1a: `src/config.py`, `src/audit_raw.py` (read-only audit, 11 checks) and `tests/test_audit_raw.py` (14 tests on a synthetic fixture) written. Full-scale synthetic run (16.5M rows): ~60s, peak memory ~4.3 GB at the 4 GB DuckDB limit; output deterministic across runs.
- [x] Day 2 step 1b: user ran the audit locally and pushed `reports/day02_audit_report.md` + `reports/day02_audit/` (commit fdc0492). Claude verified it: 24/24 checks pass against the Day 1 profile and for internal consistency. **Day 2 closed by the user 2026-11-18.** The cleaning rules, Parquet output and cleaning log move to Day 3.
- [x] Day 3 step 1: cleaning rules C1–C12 + A1, A2 **approved by the user 2026-11-18** (A2 wording: "purchasing sessions", not an exact order count). Step 7 (data manifest) approved.
- [x] Day 3 code (Claude, tested on synthetic data only): `docs/cleaning_rules.md`, `src/clean.py` (37 validations; output replaced only if all pass), `src/manifest.py`, `src/pipeline.py`, `docs/metric_definitions.md` (abandonment window **pending**: options W1–W4), CI workflow, README reproduction steps. Tests: 34 pass + 12 real-data tests that skip without data. Full-scale synthetic run: clean ~96s, peak ~4.3 GB.
- [x] Day 3 user run (commit 81cf6a2): manifest created; cleaning 37/37 validations PASS; 46/46 tests pass; CI green. Claude cross-checked the real outputs against the Day 2 audit: all consistent. **Day 3 closed 2026-11-18. Schedule is back on track** (Day 3 finished on its planned date).
- [x] Day 4 plan approved 2026-11-24 (D1: overall conversion on Day 4, monthly on Day 5; D2: dedup counts default + raw alongside; D3: top 10 by revenue + 'other', 'unknown' brand separate; D4: Nov 21–28 peak and Dec 26–Jan 1 trough labelled as observed only, no cause).
- [x] Day 4 code (Claude, synthetic data only): `sql/01`–`04` (10 named queries), `src/kpis.py` (40 validations incl. Day 3 reconciliation; publishes only if all pass), pipeline step `kpis`, `tests/test_kpis.py`. Full-scale synthetic: KPIs ~14s, deterministic. **Bug found by the Day 4 reconciliation and fixed in `src/clean.py`:** monthly A2 counted a NULL session group when a valid purchase had no session. Real data unaffected (no such purchases); a validation (38 total) and a regression test were added.
- [x] Day 4 audit (Claude, SQL review 2026-11-24): definitions correct. User approved docs 1–4 and code R1–R3. Implemented: `products_sold` → `distinct_products_purchased`; `share_of_known_brand_revenue_pct` (brand table); `dup_purchase_copies_all` (overview); column dictionary `docs/metric_definitions.md` §3a; report reader notes. KPI validations now 47 (original 40 unchanged + 7). Synthetic full-scale check: every pre-existing value identical. 46 tests pass + 13 real-data skips.
- [x] Day 4 user run (commit 33d4f57): KPIs 47/47 on real data; Day 3 regenerated (38/38; only the new check differs). **Day 4 completed (user, 2026-11-27).**
- [x] **Schedule:** user chose Option A on 2026-11-24: deadline extended to **2026-12-05**, full scope kept. Timeline table updated.
- [x] Day 5 plan approved 2026-11-24: F1–F7 (F7 = ≥1 pp **and** significant after BH correction) + session month attribution (first event). Recorded in `docs/metric_definitions.md` §3.
- [x] Day 5 method finalised 2026-11-27 (`docs/metric_definitions.md` §3b): N1–N7; R = ordered cross-session recovery primary, unordered alongside; S = user-clustered Poisson bootstrap B=1,000, percentile CIs, bootstrap-SE Wald tests, BH, no omnibus chi-square. User corrections: recovery by distinct users across different session_keys; monthly difference = incoming − outgoing; clustered tests; product-median price bands. Final corrections: no "estimate inside CI" check; recovery identity uses within-session + unordered − overlap, ordered ⊆ unordered.
- [x] Day 5 code (Claude, synthetic data only): `src/stats.py` (+14 unit tests, written first), `sql/05`–`08`, `src/funnel.py` (50 validations; publishes only if all pass), pipeline step `funnel`, `tests/test_funnel.py` (hand-worked SQL fixture + full-pipeline fixture). Tests: 72 pass + 14 real-data skips. Bootstrap benchmark at 1.34M users, B=1,000: first design 376 s / 8.7 GB for one batch of 20 → rebuilt as linear combinations of sparse base counts with float32 resampling: 57 s / 2.0 GB. Full funnel step on a realistic 13.8M-event synthetic set: 117 s, peak 4.24 GB (DuckDB closed before Python arrays; inputs handed over via `data/interim/funnel_inputs/`), 50/50 checks, deterministic.
- [x] Day 5 audit (user's real-data report, 2026-11-27, NOT committed): (1) the "strict" funnel checked presence, not order → renamed **nested (presence-based)**, still primary; **chronological session funnel** added (cart at/after first view, valid purchase at/after that cart; ties ordered; two independent computations); diagnostic relabelled **first-occurrence order** + `with_chronological_path`. (2) p_adj_bh "0" came from report rounding (<5e-5 → "0") and float underflow (|z| > ~37.5) → p-values now in **log space** (`log10_p_value`, `log10_p_adj_bh`), BH in log space = statsmodels where representable, display "<0.0001". Also fixed: stale CSVs from earlier runs (e.g. `session_strict_funnel.csv`) are now removed when a run publishes. Tests 81 pass + 14 real-data skips. Full-scale synthetic: 63/63 checks, all existing values identical to the committed version (p-values within 1.5e-15 relative; flags identical), Day 4 reconciliation intact, 124–161 s, peak 4.27–4.28 GB. **Not committed or pushed (user rule).**
- [x] Day 5 user run (commit 0f8642e, pushed by the user 2026-11-27): real-data funnel **63/63** validations incl. Day 4 reconciliation; code identical to the audited patches (incl. the wording fix). Claude verified it 2026-12-06: session conversion 3.4994%, user 6.9066%; nested funnel 3,411,359 → 642,898 → 86,873; chronological 591,848 → 82,330; ordered recovery 17.02% (57,454 / 337,551); monthly incoming = outgoing = 489; 769 unbanded products. Local clone synced to 0f8642e (7 duplicate local edits discarded with user approval).
- [x] **Day 5 closed 2026-12-06.** Findings: `reports/day05_findings.md`. ⚠️ Flagged there: segment-vs-rest tests mainly reflect session engagement (every price band and 11/12 brands beat their "rest"). An engagement-adjusted comparison is recommended, **pending user decision**.
- [x] Day 6 plan approved 2026-12-06. User requirements: (1) product-level conversion counts ONLY valid purchases of the same user AND product STRICTLY AFTER the cart: earlier purchases never count, same-second purchases not counted and reported separately; (2) the final Day 6 report must include actionable business interpretation (abandonment, pricing, removals): design in `docs/day06_report_outline.md`.
- [x] Day 6 step 6.1 (Claude, synthetic data only): `sql/m06_measurements.sql` + `src/day06_measure.py`. Read-only M1–M7, display grid only, no thresholds chosen. 27 checks: matching computed two independent ways (ASOF vs join+MIN; user level ASOF vs time-range window), no match at or before the cart, the match is the earliest later purchase, censoring-aware grids, reconciliation with Days 3–4. `tests/test_day06_measure.py` (11 tests, hand-worked fixture incl. earlier / same-second purchases, censoring, merged removals). Suite 92 pass + 14 real-data skips. Full-scale synthetic (13.8M events, 4.0M carts): 27/27, 19–49 s, peak ~4.2 GB, two runs byte-identical.
- [x] Day 6 step 6.1 user run (locally; measurement outputs not yet pushed) → **user approved D6-1..D6-6 on 2026-12-06**: D6-1 first cart per user × product; D6-2 14-day window, censored carts never abandoned; D6-3 merged copies not units; D6-4 cart-time price (+ latest valid price sensitivity); D6-5 1A removals priority, 1B supplementary if feasible; D6-6 pair-vs-pair segment comparisons + a proposal for Day 5. Recorded in `docs/metric_definitions.md` §3c (§4 resolved).
- [x] Day 6 step 6.3 code (Claude, synthetic data only): `sql/09`–`11`, `src/abandonment.py` (47 validations incl. Day 4 / Day 5 / Day 6.1 reconciliation; publishes only if all pass), pipeline steps `measure06` + `abandonment`, `tests/test_abandonment.py` (hand-worked fixture: 14-day boundary ±1 s, follow-up boundary ±1 s, earlier / same-second purchases, non-valid cart price, removals before / within / after the window, merged removal copies; random fixture run through Days 4, 5, 6.1 first so every reconciliation runs). Suite 111 pass + 15 real-data skips. Full-scale synthetic (13.8M events, 4.0M first carts): 47/47, ~60 s, peak 4.13–4.18 GB, two runs byte-identical. Days 1–5 code untouched (pipeline.py additive only). 1B not implemented: needs D, minimum activity (+ optional minimum change size) from the user. D6-6 proposal E1–E3 for Day 5 in §3c, pending.
- [x] Day 6 step 6.3 user run (2026-12-06, locally): **47/47 validations PASS** (reported by the user; outputs not yet pushed). User flagged: 90,488 removed-and-converted carts vs 82,756 bought after removal.
- [x] Temporal-order fix (Claude, 2026-12-06): `conversion_if_removed` counts removal and purchase in either order. The 7,732 difference = pairs bought before, or in the same second as, their first removal. Added `rm_purchase_order` (after / before / same second), the temporally valid `conversion_after_removal` (bootstrap CI) and the test family `removal:conversion_ordered`, with report wording that makes no causal reading. Validations 47 → 51. Suite 112 pass + 15 skips. Full-scale synthetic: 51/51, ~61 s, 4.20 GB; every pre-existing CSV byte-identical.
- [x] Day 6 user run (commit 01c89d2, pushed by the user 2026-12-06): abandonment **51/51**, measurements **27/27**, all cross-phase reconciliations pass (Day 4 top-10 lists, Day 5 bands and 338,112 carting users, Day 6.1 3,597,742 / 917,467). Claude verified every CSV: 3,170,427 eligible first carts, abandonment **75.7773%** (CI 75.55–76.02), 427,315 censored; median conversion delay 0.741 h; value at risk 12,951,064.86 (latest price 13,233,563.12); band 5 = 44.18% of value; removal 40.9057%; removed and converted 90,488 = 82,756 after + 7,732 before + 0 same second; conversion after removal 6.4194% vs not removed 36.1601%.
- [x] **Day 6 closed 2026-12-06.** Findings: `reports/day06_findings.md` (observed / derived / interpretation labels; hypotheses for the Day 11 A/B plan, not recommendations; value at risk is an upper bound).
- [x] Day 7 plan approved 2026-12-06: D7-1 buyer = user with ≥1 valid purchase, occasion = purchasing session (A2), value = A1; D7-2 first-observed purchase cohorts (left-censored); D7-3 censoring-aware repeat grid 7/14/30/60 d; D7-4 tie-safe quintiles for R and M, F = 1/2/3/4+; D7-5 six segments (Champions, Loyal, Potential Loyal, Recent One-time, At Risk, Lost; rules in `docs/metric_definitions.md` §3d). **1B and E1 formally deferred** (documented limitations). No CLV, clustering or churn modelling.
- [x] Day 7 code (Claude, synthetic data only): `sql/12`–`16`, `src/retention.py` (41 validations incl. Day 4 buyers / sessions / revenue / monthly buyers and Day 5 bands; independent Python recomputation of scores and segments; publishes only if all pass), pipeline step `retention`, `tests/test_retention.py` (hand-worked fixture: ties in M, 7-day boundary ±1 s, same-second second session, price-0 non-buyer, censored buyer, all six segments). Suite 127 pass + 16 real-data skips. Full-scale synthetic (606,405 buyers): 41/41, 6–27 s, peak 0.93 GB, two runs byte-identical.
- [x] Day 7 user run (commit 00c62a6, pushed by the user 2026-12-06): retention **41/41** incl. Day 4 (buyers, A2, A1, monthly buyers) and Day 5 (price bands) reconciliation. Claude cross-checked every CSV (segments, F groups, R×F grid and band mix sum to 92,652 / 5,141,266.90; purchase rows = 1,044,133; returning buyers = retention cells; top-3 categories reconcile to Day 4): month-1 retention 18.49% / 9.78% / 8.52% (Oct/Nov/Dec cohorts, both steps meaningful); repeat 7/14/30/60 d = 5.28 / 8.32 / **14.06** / 22.96% (eligible 87,242 / 82,561 / 72,496 / 53,803); one-time buyers 79.94% of buyers, 54.58% of revenue; Champions 5.39% / 20.67%; Recent One-time 43.59% / 29.68%; Lost 36.35% / 24.90%.
- [x] **Day 7 closed 2026-12-06.** Findings: `reports/day07_findings.md`. Headline repeat window: **30 days** (observed median days to second purchase 20.2; 78.25% of buyers eligible; 60 d covers only Oct–Nov + early Dec first purchases). Hypotheses H1–H3 recorded for the Day 11 A/B plan.
- [x] Day 8 plan approved 2026-12-06: D8-1..D8-8 + user safeguards (Option A abandoned-cart propensity on the Day 6 unit; score at cart + 1 h, only carts unbought by then with complete 14-day follow-up; chronological split with gaps, no random split; every feature ≤ s, frozen category/brand maps and preprocessing fitted on train; test untouched until one final evaluation; LR kept unless HGB validation PR-AUC ≥ +0.01; no SMOTE / class weights; validation-only isotonic calibration and F1 threshold; whole-user bootstrap; propensity ≠ reminder persuadability). Recorded in `docs/metric_definitions.md` §3e.
- [x] Day 8 code (Claude, synthetic data only): `sql/17`–`18`, `src/propensity.py` (41 validations incl. Day 6 eligible / scored / positive reconciliation, independent label method, independent pandas recomputation of 300 feature rows; publishes and saves the model only if all pass), pipeline step `propensity`, `tests/test_propensity.py` (hand-worked fixture: 1 h and 14 d boundaries ±1 s, same-second and earlier purchases, split boundaries, censoring, a cart without session, every feature of one rich cart derived by hand; **truncation test: cutting the data at each cart's s changes no feature**; future events added after s change nothing, an event exactly at s counts; planted-signal fixture the model must find). Suite 150 pass + 17 real-data skips. Full-scale synthetic (1.9M model carts): 41/41, 242–261 s, peak RSS 4.36–4.37 GB (DuckDB-accounted ≤ ~2.3 GB at the 4 GB limit; the rest is allocator retention during the ASOF joins), two runs byte-identical.
- [x] Day 8 real-data run (user, 2026-12-08, locally): **41/41 validations PASS**, pytest passes (reported by the user). The outputs were **not pushed**: GitHub `main` was still at 6d41248 and no computer folder was connected, so Claude could not read them. User flagged: `sess_minutes` mean 592.37 min (train) vs 1,182.59 min (validation).
- [x] Session-duration investigation (Claude, synthetic data only): `src/day08_diagnostics.py`, read-only (no training, tuning or refit; test labels never read). It re-runs SQL 09/17/18 and reconciles with the published `feature_means.csv` / `pm_split_summary.csv`; describes `sess_minutes` per set (percentiles, tail shares, mean without the top 1%); decomposes it into time before the cart + time after it (≤ 60 min by construction); PSI of every numeric feature train→validation and train→test; later-purchase rate by band (train, validation); effect on the saved model on validation rows (published, capped at training p99, fixed at training median; PR-AUC above / below p99; prediction vs observed by band). 6 checks incl. the saved model reproducing the published validation PR-AUC. Test added; suite 151 pass + 17 skips. Full-scale synthetic: 6/6, 107 s, peak RSS 4.37 GB.
- [ ] Day 8 close (user, then Claude): run `python -m src.day08_diagnostics`, push `reports/day08_propensity_report.md`, `reports/day08_propensity/`, `reports/day08_diagnostics_report.md`, `reports/day08_diagnostics/` (no data, no model). Claude then verifies every CSV, writes `reports/day08_findings.md` and marks Day 8 complete.  ← **NEXT**

## Conversation log (key points, newest last)
- **2026-11-15:**
  - Project defined: 7 analytical objectives; deliverables are the pipeline, 15+ SQL, Excel, a 4-page Power BI dashboard, the report and the repo.
  - The cloud session can't reach Kaggle or REES46, so data work runs on the user's Windows machine and the user pastes outputs back for review.
  - Dataset choice: cosmetics shop (Oct–Jan) over multi-category, because Kaggle has Oct–Jan for it, it's laptop-sized and it has `remove_from_cart` events.
  - Project rated ~6/10 as planned, ~8/10 with upgrades. Weakest areas: originality and deployability. Upgrade plan written.
  - User answers: Windows, 16 GB RAM, 4.5/5 skills, 4–6 hrs/day, has GitHub/Kaggle/work email, targets DA + PA + DS.
  - Approved additions: propensity model (DS) and A/B test plan (PA).
  - Currency: keep the dataset's original currency, no FX conversion.
  - Standing rule: ask the user whenever an answer would change the work.
- **2026-11-16 (Day 1):**
  - Scaffold created and tested: `.gitignore`, `requirements.txt` (`six` added because kaggle 2.x needs it), README stub, folders.
  - `inspect_raw.py` gained `--out` (UTF-8 report), because shell redirection on Windows breaks the table borders.
  - Kaggle CLI 2.x login is `kaggle auth login`, not `kaggle.json`.
  - User asked whether 10 days at 4–5 hrs is enough: no. User chose **12 days, full scope, finishing Nov 27**.
  - Repo created by the user: `VidhiMala/ecommerce-funnel-retention-diagnostics`. Checked it was empty before the first commit.
  - Data downloaded and profiled by the user: Oct 4,102,283 · Nov 4,635,837 · Dec 3,533,286 · Jan 4,264,752 rows; total 16,536,158. Identical 9-column schema in all files.
  - Key findings: `category_code` 98.25–98.37% null (use `category_id`); `brand` 40.45–42.84% null; min price −79.37 every month; `user_session` 0.02–0.03% null; cart events = 54–66% of views (use "ever reached" funnels, not event ratios); no `order_id` or `quantity` column; timestamps are UTC; Dec volume lower (cause to check); `remove_from_cart` exists, so upgrade 1A is feasible.
  - Proposed defaults (not yet applied): keep UTC; order = a session with ≥1 purchase; revenue = sum of price over valid purchases; exclude price ≤ 0 from revenue.
  - User reviewed and approved the data dictionary and quality notes. Approved metric definitions: UTC; order = purchasing session (proxy, not verified); revenue = positive purchase prices, 1 unit per row, non-positive prices kept and flagged and reported separately. Day 1 closed.
- **2026-11-18 (Day 2, started one day late; Day 2 was scheduled for Nov 17):**
  - `requirements-lock.txt` converted from UTF-16 (PowerShell `>`) to UTF-8; same contents. The user's versions include duckdb 2.0.0 and pandas 3.1.1.
  - The audit stages the CSVs into `data/interim/raw_stage.duckdb`: a typed copy with values unchanged (not cleaning). Raw CSVs are read-only.
  - DuckDB memory limit lowered from 6 GB to 4 GB to leave room on the 16 GB laptop.
  - Reports never print absolute paths, which keeps local user names out of the public repo.
  - Audit headline facts (verified): 0 timestamp problems, 0 near-duplicates, 0 empty strings, 0 zero-event hours; 868,808 exact-duplicate extra rows (782,059 of them `remove_from_cart`); 94 negative-price rows on 5 products that never have a positive price; 32,903 zero-price rows; 3,543 null-session rows (no purchases among them); 191 sessions with 2+ users; brand back-fillable rows 54,537; 1,614 products in 2+ category_ids; Dec 26–Jan 1 low-volume trough; raw revenue 5,144,461.71 over 1,044,922 positive-price purchase rows.
  - User approved C1–C12, A1 and A2 (purchasing sessions = `user_id`+`user_session` with ≥1 valid purchase; never called an exact order count) and the data manifest. Extra requirements: raw untouched; `SUM(event_copies)` = 16,536,158; keep raw and deduplicated counts; nothing silently discarded; revenue consistent before and after; stop on any validation failure; abandonment window not finalised without presenting options.
  - Testing found and fixed: SQL alias error; results whose order could change between runs (UNION ALL); counts printed as floats; a NaN in the data-quality test. A synthetic month-boundary bug was correctly caught by validation (output refused).
  - Day 3 real results: 15,667,350 deduplicated rows (`SUM(event_copies)` = 16,536,158); estimated purchase revenue (A1) 5,141,266.90 (raw 5,144,461.71 − 3,194.81 from 789 valid-price duplicate copies; the other 4 of the 793 duplicate purchase copies have non-positive prices); non-positive purchases 92 / −2,746.05; purchasing sessions (A2) 126,503. Splitting shared IDs and excluding non-positive purchases changed none of them, so all 126,503 contain a valid purchase. By month of first valid purchase: 29,326 / 36,377 / 28,687 / 32,113. 670 purchasing sessions have purchases in two months and are counted once. Session keys 3,614,959 (+234 from splitting 191 shared IDs). Parquet 448.1 MB.
- **2026-11-24 (Day 4):** the user approved D1–D4. Day 4 SQL, runner and tests built and pushed. The Day 4 reconciliation exposed a Day 3 monthly A2 bug (fixed, with no effect on real data). Schedule warning raised: 5 days behind.
- **2026-11-24:** user approved Option A: deadline 2026-12-05, original scope and quality kept, real-data runs prioritised. Timeline rewritten with buffers on Dec 1 and Dec 4–5.
- **2026-11-24:** user approved F1–F7 (1 pp practical threshold plus significance after correction) and session month attribution. Day 5 implementation is gated on the verified Day 4 real-data run.
- **2026-11-24:** Day 4 SQL audit done. R1–R3 and docs 1–4 approved and implemented, with calculations unchanged. The user's real Day 4 results have still not been pushed; Day 4 isn't closed until they're reviewed.
- **2026-11-27:** Day 4 declared complete by the user (real results verified: revenue 5,141,266.90, purchasing sessions 126,503, session conversion 3.4994%, user conversion 6.9066%). Day 5 method finalised and implemented. Schedule: Day 5 started 2 days late; buffer days (Dec 1, Dec 4–5) absorb it.
- **2026-12-06:** status audit (read-only) found the user's commit 0f8642e on remote with the Day 5 real results. Local synced (user-approved). Day 5 closed with a findings note. New deadline 2026-12-20, timeline rewritten. Correction recorded: monthly reassignments (incoming = outgoing = 489) measure first event vs first purchase month and are a different measure from Day 3's 670 sessions with purchases in two months.
- **2026-12-06:** Day 6 plan approved; step 6.1 measurement module built and tested (synthetic only); waiting for the user's real-data measurement run. No thresholds chosen.
- **2026-12-06:** user approved D6-1..D6-6 from the real measurements. Step 6.3 (SQL 09–11, abandonment module, tests, pipeline steps, docs §3c) built and tested on synthetic data; code pushed, real results wait for the user's run and review.
- **2026-12-06:** user's real run passed 47/47. The removed-vs-not-removed conversion mixed purchase orders → ordered split added (51 checks, existing outputs unchanged). Day 6 closure waits for the real outputs to be pushed (no computer connected to the cloud session; nothing fabricated).

- **2026-12-06:** user pushed the Day 6 real outputs (01c89d2). Claude verified every figure against the CSVs and wrote `reports/day06_findings.md`. Day 6 closed. Day 7 not started.
- **2026-12-06:** Day 7 decisions D7-1..D7-5 approved; 1B and E1 deferred. SQL 12–16, retention runner, tests and docs §3d built on synthetic data and pushed; waiting for the user's real-data run.
- **2026-12-06:** user pushed the Day 7 real outputs (00c62a6). Claude verified every CSV and wrote `reports/day07_findings.md` (30-day headline repeat window). Day 7 closed. Day 8 not started.
- **2026-12-06:** Day 8 plan approved with safeguards (D8-1..D8-8). SQL 17–18, propensity runner, tests and docs §3e built on synthetic data and pushed; waiting for the user's real-data run. No real-data figures yet.
- **2026-12-08:** user reported the real Day 8 run (41/41, pytest pass) and the `sess_minutes` train/validation mean gap. The real outputs were not on GitHub, so findings were NOT written (nothing fabricated). Read-only diagnostics module built and pushed so the investigation and the outputs arrive in one push. Day 8 stays open.
