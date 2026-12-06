# Day 7 Findings: Cohort Retention, Repeat Purchase and RFM Segments

**Source:** `reports/day07_retention_report.md` + `reports/day07_retention/*.csv` (41/41 validations), commit `00c62a6`, real data. Definitions and approved decisions D7-1..D7-5: `docs/metric_definitions.md` §3d.

**Labels:**
- **[O]** observed: copied from an output CSV
- **[D]** derived: simple arithmetic on those figures
- **[I]** interpretation: a reading of the numbers, **not** a proven cause

**Conventions:**
- Money is in the dataset's own currency, with no FX conversion.
- All times are UTC.
- A **buyer** is a user with at least one valid purchase.
- A **purchasing session** (order proxy, A2) is a session with at least one valid purchase. It is **not** a verified order count.
- Confidence intervals are Wilson 95% intervals, because each buyer counts once in each rate.
- "Meaningful" means Benjamini–Hochberg-significant **and** a difference of at least 1 percentage point.

**Cross-phase reconciliation passed** [O]:
- **Day 4:** buyers 92,652; purchasing sessions 126,503; estimated revenue 5,141,266.90; monthly buyers 25,762 / 31,524 / 25,613 / 28,220.
- **Day 5:** products per price band (6/6 bands).

**Extra cross-checks for this note** [D], all pass:
- Segments, frequency groups, the R×F grid and the price-band mix each sum to 92,652 buyers and 5,141,266.90 exactly.
- Segment purchase rows sum to Day 4's 1,044,133 valid purchase events.
- Returning buyers in each month equal the sum of that month's retention cells.
- Each segment's top-3 categories are Day 4's top-3 categories, and their revenue across segments sums to Day 4's category revenue.

---

## Executive summary
1. **Most customers buy once.** **79.94%** of the 92,652 buyers had exactly one purchasing session in the four months. They still bring **54.58%** of revenue [O].
2. **Repeat buyers are worth more than twice their share.** The 20.06% of buyers with 2+ purchasing sessions bring **45.42%** of revenue [D].
3. **Headline repeat rate: 14.06% of buyers buy again within 30 days** (95% CI 13.81–14.32%). That rate covers 72,496 buyers with a full 30 days of follow-up [O]. Section 3 explains why 30 days is the headline window.
4. **Champions are 5.39% of buyers but 20.67% of revenue** [O], or **3.84×** the average revenue per buyer [D].
   - The largest revenue block is **Recent One-time** buyers: 29.68% of revenue [O].
   - One-time buyers whose only purchase is older (**Lost**) bring another 24.90% [O].
5. **Value comes from frequency, not basket size.** Champions spend 5.63× more per buyer than Recent One-time buyers [D]. That is 4.44× as many purchasing sessions, but only 1.27× the value per session [D].
6. **Month-1 retention is lower for later cohorts:** 18.49% (Oct) → 9.78% (Nov) → 8.52% (Dec) [O]. Both steps are meaningful [O].
   - [I] The cohorts aren't like-for-like, because of left-censoring and the holiday season (§2). This doesn't show that customer quality fell.

---

## 1. Measurement in one paragraph
- **Cohort:** the month of a buyer's **first observed** valid purchase. Purchases before October 2019 are not in the data, so the October cohort includes existing customers (left-censored).
- **Retention cell:** the share of a cohort with a valid purchase in a later **calendar** month. Each cell is a separate month, not a running total.
- **Repeat:** a second purchasing session strictly after the first. In the window grid, a buyer counts only if the whole window lies inside the data (right-censoring). Censored buyers are reported, never counted as non-repeaters.
- **RFM:**
  - **R** (recency) is calendar days from the last purchase to the end of the data.
  - **F** (frequency) is purchasing sessions: 1, 2, 3 and 4+.
  - **M** (monetary) is A1 revenue.
  - R and M use tie-safe quintiles: identical values always get the same score.

## 2. Cohort retention
| Cohort | Buyers | Month +1 | Month +2 | Month +3 |
|---|---:|---:|---:|---:|
| 2019-10 | 25,762 | **18.49%** (18.02–18.97) | 12.78% (12.38–13.20) | 13.19% (12.79–13.61) |
| 2019-11 | 26,761 | **9.78%** (9.43–10.14) | 10.15% (9.79–10.52) | not observed |
| 2019-12 | 19,702 | **8.52%** (8.14–8.91) | not observed | not observed |
| 2020-01 | 20,427 | not observed | not observed | not observed |

All figures are [O]; the brackets are 95% CIs. A rate counts only the cohort's buyers who purchased again in that calendar month.

**Month-1 retention tests** [O]:
- November vs October cohort: **−8.71 pp** (CI −9.30 to −8.11), p < 0.0001. Meaningful.
- December vs November cohort: **−1.27 pp** (CI −1.79 to −0.74), p < 0.0001. Meaningful.

**Why the October cohort looks strongest** [I]:
- **Left-censoring.** "First observed in October" includes established customers who bought before the data starts. They are more likely to return.
- **Calendar effects.** October's month +1 is November, which has the observed Nov 21–28 peak (Day 4). November's and December's month +1 fall in or after the Dec 26–Jan 1 trough.
- The data can't separate these explanations. Treat the decline as **descriptive, not a trend in customer quality**.

**After the first month, retention is flat, not falling** [O]:
- October cohort: 12.78% in month +2 and 13.19% in month +3.
- November cohort: 9.78% in month +1 and 10.15% in month +2.
- These differences were not tested. They show that a core of returning buyers keeps buying each month.

**Returning share of active buyers** [O]: 0% → 15.11% → 23.08% → 27.62% (Oct → Jan). Returning buyers in January: 7,793 of 28,220.
- [I] Most of this rise is **mechanical**: each later month has more earlier months in which a buyer could already have appeared. It is not evidence of improving loyalty.

## 3. Repeat purchase and the headline window
| Window | Eligible buyers | Share of buyers eligible [D] | Repeat rate [O] | 95% CI [O] | CI width [D] | Censored [O] |
|---|---:|---:|---:|---:|---:|---:|
| 7 days | 87,242 | 94.16% | 5.28% | 5.13–5.43% | 0.30 pp | 5,410 |
| 14 days | 82,561 | 89.11% | 8.32% | 8.13–8.51% | 0.38 pp | 10,091 |
| **30 days** | **72,496** | **78.25%** | **14.06%** | **13.81–14.32%** | 0.51 pp | 20,156 |
| 60 days | 53,803 | 58.07% | 22.96% | 22.60–23.31% | 0.71 pp | 38,849 |

**Headline: the 30-day repeat rate.**
- **It matches the buying cycle.** Among buyers seen to buy again, the median time to the second purchasing session is **20.2 days** and the 75th percentile is 40.4 days [O].
  - Windows of 7 and 14 days end before a typical repeat, so they understate repeat buying.
  - Those percentiles cover only repeats seen before the data ends, so they lean short. The true typical delay is, if anything, longer.
- **It keeps most buyers.** The 30-day window still covers **78.25%** of buyers [D]: every October–December first purchase (72,225) plus 271 from 1 January [D].
  - Its CI is under ±0.26 pp, so precision isn't a constraint at any window.
- **The 60-day rate is a different population.** It covers only 58.07% of buyers: October–November first purchases (52,523) plus 1,280 from early December [D]. It therefore mainly describes pre-holiday and holiday buyers.
  - It is higher than the "repeated by data end" share (20.06%) because those buyers had longer follow-up.
  - Report it as a secondary figure, never next to the 30-day rate as if both described the same buyers.

**Not chosen as the headline:**
- **"Repeated by data end", 20.06%** [O]: it mixes buyers with 4 months of follow-up and buyers with a few days, so it isn't comparable across groups.
- **No same-second repeats** [O]: 0 buyers had a second purchasing session only in the same second as their first.

## 4. The six RFM segments in business language
| Segment | Rule | Who they are [I] | Buyers [O] | % buyers [O] | % revenue [O] | Revenue / buyer [O] | Mean days since last purchase [O] |
|---|---|---|---:|---:|---:|---:|---:|
| **Champions** | F≥3, R≥4, M≥4 | Frequent, recent, high spend: the core customers | 4,993 | 5.39% | **20.67%** | 212.81 | 14.58 |
| **Loyal** | F≥3, R≥3 (not Champions) | Frequent buyers who are less recent or spend less | 1,357 | 1.46% | 3.73% | 141.31 | 47.93 |
| **Potential Loyal** | F=2, R≥3 | Second purchase made recently; could become regulars | 8,330 | 8.99% | 13.31% | 82.14 | 29.69 |
| **Recent One-time** | F=1, R≥3 | Bought once in the last ~2 months; the largest group | 40,387 | 43.59% | **29.68%** | 37.78 | 32.81 |
| **At Risk** | F≥2, R≤2 | Repeat buyers silent for 67+ days | 3,906 | 4.22% | 7.72% | 101.56 | 84.60 |
| **Lost** | F=1, R≤2 | Bought once, 67+ days ago | 33,679 | 36.35% | **24.90%** | 38.01 | 92.93 |

**What the score boundaries mean in days and money** [O]:
- R5 = 0–16 days, R4 = 17–43, R3 = 44–66, R2 = 67–90, R1 = 91–122.
- M5 = 73.02 and above, M1 = 14.27 and below.
- Ties make the score groups slightly unequal in size: 17,846 to 18,951 buyers per R score.
- [I] The scores rank buyers **against each other in this store and period**. They are not absolute standards. "Lost" and "At Risk" are labels: there is no data after January 2020 to confirm that anyone stopped buying.

## 5. Where the revenue is
- **Repeat buyers** (F≥2): 18,586 buyers (20.06%) bring 2,335,174.05 (**45.42%**) of revenue [D].
- **Frequent buyers** (F≥3): 7,089 buyers (7.65%) bring 26.69% of revenue [D].
- **Recent repeaters** (Champions + Loyal + Potential Loyal): 14,680 buyers (15.84%) bring 1,938,497.24 (**37.70%**) [D].
- **One-time buyers** (Recent One-time + Lost): 74,066 buyers (79.94%) bring 2,806,092.85 (**54.58%**) [D].
  - Each brings 0.68× the average revenue per buyer of 55.49 [D].
  - [I] They matter through their **numbers**, not their individual value.
- **Lapsed repeat buyers** (At Risk): 396,676.81 (7.72%) [O], at 1.83× the average revenue per buyer [D].
  - [I] They are the highest-value group among those not seen recently.

## 6. Segment profiles: what differs
- **Frequency drives value; basket size barely does.**
  - Purchasing sessions per buyer: Champions 4.44 vs 1.00 for one-time buyers [O].
  - Value per purchasing session (AOV proxy): 47.92 for Champions vs 37.78–44.92 for the other segments [O]. The store-wide AOV proxy is 40.64 (Day 4).
- **Champions buy slightly wider baskets.** They average 10.12 purchase rows per purchasing session vs 7.34 for Recent One-time buyers [O]. Rows are product lines, one unit each (A1).
- **The price mix is similar across segments** [O]:
  - Band 5 (most expensive products) is 38.38–45.32% of every segment's revenue.
  - One-time segments lean slightly more to band 5 (Recent One-time 45.32%, Lost 45.22%) than Champions (39.67%) and Loyal (38.38%).
  - These shares are descriptive, not tested.
- **Every segment shares the same top-3 categories**, but in a different order [O]:
  - Repeat-heavy segments (Champions, Loyal, Potential Loyal) are led by category …5511, a low-price, high-volume category: about 9–10 revenue per purchase row [D].
  - One-time and lapsed segments (Recent One-time, At Risk, Lost) are led by category …0120, a high-price category: about 87–103 per row [D].
  - [I] Repeat buying is associated with lower-price, frequently bought categories. This is an association. Category names are unavailable (`category_code` is 98% null), so the categories are identified only by ID.

## 7. What the evidence supports: hypotheses to test, not proven actions
These are inputs to the Day 11 A/B test plan, not recommendations.
- **H1 (second-purchase timing):** a reminder or offer to one-time buyers about 2–3 weeks after their first purchase would raise the 30-day repeat rate (baseline 14.06%). This timing comes from the observed median of 20.2 days to a second purchase.
- **H2 (Potential Loyal → Loyal):** the 8,330 Potential Loyal buyers are one purchase away from F=3. Whether that is cheaper than acquiring new buyers can't be judged from this data: there are no cost figures.
- **H3 (At Risk win-back):** At Risk buyers spend 101.56 per buyer [O]. That is the highest revenue per buyer among the segments not seen recently, which makes them the first candidates for a win-back test.
- No uplift is estimated here. Uplift needs an experiment (Day 11), and the data cannot show what causes a repeat purchase.

## 8. Limitations
1. **First-observed cohorts (left-censoring).**
   - The data starts on 1 October 2019, so "new buyer" can't be identified.
   - The October cohort mixes new and existing customers, which inflates its retention.
   - A buyer's first observed purchase may not be their first purchase ever, so frequency is understated for long-standing customers.
2. **Short four-month window.**
   - At most 3 months of follow-up: October cohort only. The January cohort has none.
   - The window includes Black Friday and the holiday trough, with no previous year to compare.
   - Retention, recency and "Lost" / "At Risk" labels are all bounded by 31 January 2020.
3. **Right-censoring.**
   - Repeat rates use only buyers with the full window observed, so longer windows describe earlier cohorts.
   - Time-to-second-purchase percentiles come from repeats seen before the data ends, so they lean short.
4. **Calendar-month retention.**
   - Month +1 means the next calendar month, not 30 days.
   - Example: a buyer on Oct 31 and again on Nov 1 counts as retained in month +1. A buyer on Oct 1 and again on Oct 30 does not.
   - The repeat grid measures elapsed time instead.
5. **Order and revenue proxies.**
   - A purchasing session isn't a verified order (no `order_id`).
   - Revenue assumes one unit per purchase row (no `quantity`).
6. **Relative, descriptive segments.**
   - RFM scores rank buyers within this store and period.
   - Segment differences are associations. No segment profile was tested for significance; only the cohort comparisons in §2 were.
7. **Deferred by the user (2026-12-06):**
   - price-change analysis (1B)
   - engagement-adjusted Day 5 segment comparisons (E1)
   - CLV, clustering and churn prediction are out of scope.

## 9. Interview talking points
- **"Why 30 days?"** The observed median time to a second purchase is about 20 days, and 30 days still keeps 78% of buyers with full follow-up. A 60-day rate would describe only October–November buyers.
- **"Why not compare cohorts at face value?"** The October cohort is left-censored and gets November's peak in its month +1. The test shows the difference is real in the data, but not why it happened.
- **"Where is the money?"** 20% of buyers (the repeaters) bring 45% of revenue, and Champions bring 21% at 3.8× the average value per buyer. The value comes from more purchases, not bigger baskets.
- **"How do you know the numbers are right?"** 41 automated validations must pass before anything is published. These include an independent Python recomputation of every score and segment and exact reconciliation with the Day 4 totals.
