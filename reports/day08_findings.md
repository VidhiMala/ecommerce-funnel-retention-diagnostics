# Day 8 Findings: Purchase Propensity of Unbought Carts

**Sources:**
- `reports/day08_propensity_report.md` + `reports/day08_propensity/*.csv`: 41/41 validations, real data, commit `c3a0759`.
- `reports/day08_diagnostics_report.md` + `reports/day08_diagnostics/*.csv`: 6/6 validations, read-only.
- Approved decisions D8-1..D8-8 and safeguards: `docs/metric_definitions.md` §3e.

**Labels:**
- **[O]** observed: copied from an output CSV
- **[D]** derived: simple arithmetic on those figures
- **[I]** interpretation: a reading of the numbers, **not** a proven cause

**Conventions:**
- Money is in the dataset's own currency, with no FX conversion.
- All times are UTC.
- A **cart** is the first cart of a user × product (the Day 6 unit).
- Confidence intervals are 95% percentile intervals from a whole-user Poisson bootstrap (B = 1,000, seed 20191001).

**Cross-phase reconciliation passed** [O]:
- Eligible first carts: 3,170,427 = Day 6 eligible.
- Bought within the first hour: 420,487 = Day 6 conversions within 1 hour.
- Bought later: 347,475 = Day 6 conversions within 14 days (767,962) − 420,487.

**Extra cross-checks for this note** [D], all pass:
- Scored + bought in the first hour = eligible.
- Positives + negatives = scored carts.
- The not-bought carts (2,402,465) equal Day 6's abandoned carts.
- The five sets sum to 2,749,940 carts and 347,475 positives.
- Train + validation + test = the 1,646,465 feature rows.
- The deciles sum to the test totals: 406,711 carts, 50,026 later purchases, cart value 2,181,799.80.
- Every rate in this note was recomputed from its counts.
- The diagnostics reproduce the published set sizes, feature means and validation PR-AUC exactly, and the session-duration decomposition holds for every cart.

---

## Executive summary
1. **The model ranks unbought carts well enough to be useful, not perfectly.**
   - On the untouched January test set it scores a PR-AUC of **0.2766** (95% CI 0.2669–0.2872) against a base rate of **12.30%** [O]. That is **2.25×** the base rate (CI 2.18–2.33) [O].
   - ROC-AUC is **0.7438** (CI 0.7353–0.7519) [O].
2. **Gains are concentrated:**
   - The top 10% of test carts are bought later at **33.35%**, against **1.63%** for the bottom 10% [O].
   - The top 20% of carts hold **46.17%**, and the top 30% hold **60.58%**, of all later purchases [O].
3. **Gradient boosting was selected under the pre-agreed rule.** It beat logistic regression on validation PR-AUC by **0.0350** (0.2768 vs 0.2418), above the 0.01 margin [D].
   - Isotonic calibration did **not** improve the cross-fitted Brier score, so raw probabilities are used [O].
   - On test, the mean prediction per decile is within 1.2 pp of the observed rate [D].
4. **The strongest signal is removing the product within the first hour.**
   - Holding everything else at its observed values, the mean prediction drops from **17.39% to 4.13%** when the product was removed [O].
   - This is a predictive association, **not** a cause.
5. **The session-duration "shift" is a measurement artefact, not a change in behaviour, and it does not threaten the model's ranking.**
   - The mean doubles from 592.37 min (train) to 1,182.59 min (validation) [O]. 83.4% of that gap comes from the longest 1% of sessions [D].
   - The longest sessions are session IDs that have stayed open since the first day of data, so they can only get older as the calendar moves on (§5).
   - PSI is **0.0023** [O]. Capping the tail at the training 99th percentile changes validation PR-AUC by **−0.00004** [O].
   - One residual effect: carts in sessions open **more than 7 days** (1.52% of validation carts) are **over-predicted by 3.82 pp** [O].
6. **Propensity is not persuadability.** The score estimates who is likely to buy **without** a new intervention. It doesn't show who a reminder would change. High-score carts may buy anyway. Measuring that needs the randomised test in the Day 11 A/B plan.

---

## 1. Business question and modelling population
**Question:** one hour after a product is added to the cart and not yet bought, how likely is it to be bought within the 14-day window? The score is for **prioritising and forecasting** recoverable carts.

| Step | Carts | Source |
|---|---|---|
| Day 6 eligible first carts (complete 14-day follow-up) | 3,170,427 | [O] |
| − bought within the first hour (cart, cart + 1 h] | 420,487 (13.26% of eligible) | [O] / [D] |
| = **scored carts** (still unbought at scoring time s = cart + 1 h) | **2,749,940** | [O] |
| of which bought later, in (cart + 1 h, cart + 14 d] = positive | 347,475 (**12.64%**) | [O] |
| of which not bought within 14 days = negative | 2,402,465 | [O] |

[I] An hour after carting, most of the quick conversions have already happened: the Day 6 median delay was 0.741 h. The remaining carts are a hard population, with about 1 in 8 bought later.

## 2. Chronological split (no random split)
Each set's 14-day outcomes end before the next set starts. The gaps are never used.

| Set | Cart dates (UTC, end exclusive) | Carts | Users | Bought later | Rate |
|---|---|---|---|---|---|
| history only (fills feature windows) | Oct 1 – Oct 15 | 403,781 | 89,553 | 45,749 | 11.33% |
| **train** | Oct 15 – Nov 17 | 839,169 | 83,986 | 109,558 | 13.06% |
| gap | Nov 17 – Dec 1 and Dec 18 – Jan 1 | 699,694 | 80,948 | 92,728 | 13.25% |
| **validation** | Dec 1 – Dec 18 | 400,585 | 49,260 | 49,414 | 12.34% |
| **test** (scored once, at the end) | Jan 1 – Jan 18 | 406,711 | 48,614 | 50,026 | 12.30% |

All figures [O].

[I] The gaps keep the Nov 21–28 peak and the Dec 26–Jan 1 trough (Day 4) out of fitting and evaluation. The model is therefore judged on "ordinary" weeks. It was not tested on peak trading.

## 3. Model selection rationale
- **Features:** 22 raw features, all computed from events at or before s, with fixed 14-day windows (§3e).
  - The category and brand groupings (top 20 by training carts) and the scaling were fitted on training rows only, then frozen.
  - No class weighting or resampling, so probabilities keep their meaning.
- **Validation PR-AUC (best of each family)** [O]:
  - Logistic regression C = 1.0: **0.2418** (the three C values are within 0.0001).
  - Gradient boosting (learning rate 0.1, 15 leaves, 200 iterations): **0.2768**.
  - The difference is **+0.0350** ≥ 0.01, so boosting was kept under D8-5 [D].
  - Boosting also had the better validation Brier score: 0.09912 vs 0.10152 [O].
- **Calibration** [O]:
  - Raw validation Brier 0.099120; isotonic cross-fitted on the two halves of validation 0.099127.
  - Isotonic did not lower it, so **no calibrator** is used.
- **Threshold** (F1-maximising on validation) [O]:
  - Threshold **0.1896** flags 23.76% of validation carts.
  - At that threshold: precision 26.53%, recall 51.10%, F1 0.3493.
  - [I] This is a statistical reference point, not a business threshold: reminder cost and margin are unknown.

## 4. Test performance (one evaluation, frozen model and threshold)
| Metric | Estimate | 95% CI |
|---|---|---|
| PR-AUC | **0.2766** | 0.2669–0.2872 |
| Base rate (bought later) | 12.30% | 11.91%–12.68% |
| PR-AUC ÷ base rate | **2.25** | 2.18–2.33 |
| ROC-AUC | **0.7438** | 0.7353–0.7519 |
| Brier score | 0.0985 | 0.0958–0.1011 |
| Precision at 0.1896 | 27.42% | 26.60%–28.30% |
| Recall at 0.1896 | 49.86% | 48.65%–51.11% |
| F1 at 0.1896 | 0.3538 | 0.3454–0.3633 |
| Carts flagged | 22.36% | 21.89%–22.83% |

All figures [O]: 406,711 test carts from 48,614 users.

[I] Test PR-AUC (0.2766) is almost the same as validation (0.2768) [O]. On this evidence, performance held up from December to January. This is a reported outcome, not a basis for any change: the test set was never used to choose anything.

## 5. Decile and gains analysis (test; decile 1 = highest scores)
| Decile | Later-purchase rate | Mean predicted | Lift | Cumulative share of later purchases | Cart value per cart [D] | Not-bought value |
|---|---|---|---|---|---|---|
| 1 | **33.35%** | 34.55% | 2.71 | 27.11% | 3.95 | 106,911.83 |
| 2 | 23.44% | 23.30% | 1.91 | 46.17% | 4.38 | 136,069.26 |
| 3 | 17.72% | 17.86% | 1.44 | 60.58% | 4.61 | 154,542.26 |
| 4 | 13.97% | 14.18% | 1.14 | 71.94% | 5.14 | 181,429.96 |
| 5 | 10.55% | 11.26% | 0.86 | 80.51% | 5.44 | 199,320.23 |
| 6 | 8.52% | 8.61% | 0.69 | 87.44% | 5.92 | 221,881.52 |
| 7 | 5.97% | 6.41% | 0.49 | 92.29% | 6.01 | 230,624.84 |
| 8 | 4.69% | 4.61% | 0.38 | 96.11% | 6.03 | 234,576.25 |
| 9 | 3.15% | 3.18% | 0.26 | 98.67% | 6.24 | 246,108.18 |
| 10 | **1.63%** | 1.62% | 0.13 | 100.00% | 5.92 | 236,901.88 |

Rates, predictions, lifts, shares and values are [O]. Value per cart is [D]: value at cart price ÷ carts.

- **Concentration** [D]: the top 3 deciles are 30% of carts, buy later at 24.84%, and hold 60.58% of later purchases.
- **Calibration on test** [D]:
  - The largest decile gap between mean prediction and observed rate is +1.20 pp, in decile 1.
  - Overall, mean prediction is 12.56% against 12.30% observed.
- **Value runs the other way** [D]:
  - High-propensity carts are cheaper: 3.95 per cart in decile 1 vs 6.24 in decile 9.
  - The top 3 deciles hold only **20.40%** (397,523.35) of the 1,948,366.21 test cart value that was not bought.
  - [I] Ranking by propensity and ranking by money at risk point to different carts.
  - "Not-bought value" is valued at cart price, so it is an **upper bound**, as in Day 6.

## 6. Most important features and what they mean for the business
Permutation importance measures the drop in validation PR-AUC when one feature is shuffled (50,000 validation rows, 5 repeats).

Top 5 for the selected boosting model [O]:

| Rank | Feature | PR-AUC drop | Mean prediction across the feature (validation, partial dependence) [O] |
|---|---|---|---|
| 1 | `removed_in_hour`: this product removed in the first hour | 0.0967 | not removed **17.39%** → removed **4.13%** |
| 2 | `sess_minutes`: length of the cart's session up to s | 0.0552 | 7.41% at 0.73 min → 18.97% at 70.25 min → 18.93% at 139.88 min (plateau) |
| 3 | `user_removals_in_hour`: all removals by the user in the first hour | 0.0402 | 10.90% at 0 → 15.12% at 1 → 16.27% at 27 |
| 4 | `user_sessions_14d`: the user's sessions in the past 14 days | 0.0229 | – |
| 5 | `sess_carts`: carts in the cart's session up to s | 0.0209 | – |

Logistic regression gives the same top three, in the order removed / user removals / session minutes [O]. Its strongest coefficient is the removal flag: −2.12, odds ratio 0.12 [O]. Coefficients are from the C = 1.0 model and are conditional on the other features.

[I] Business reading. These are associations, not causes:
- **Removing this product is the clearest "no".**
  - It matches Day 6: carts bought after a removal converted at 6.42%, vs 36.16% for carts never removed.
  - A first-hour removal probably signals a decision against the product, so a reminder may add little here. Only a test can tell.
- **Removing *other* products goes with higher propensity.**
  - With this product's own removal held fixed, more removals of other items in the hour raise the prediction.
  - Cart editing looks like active comparison shopping, not abandonment.
- **Longer sessions (up to about an hour) go with higher propensity**, then the curve flattens.
  - Engaged browsing is associated with coming back to buy.
  - The very long tail of this feature is mostly session-ID age, not browsing time (§7). The model doesn't depend on that tail.
- Price, category, brand, hour and weekday add little once behaviour is known. Each one's PR-AUC drop is ≤ 0.0025 [O].

## 7. Session-duration investigation (read-only; nothing retrained, test labels not used)
**What was flagged:** the mean `sess_minutes` was 592.37 in training and 1,182.59 in validation [O]. It is 1,967.95 on test (features only) [O].

**Evidence 1: the typical session did not change.**

| | Train | Validation | Test |
|---|---|---|---|
| Median | 22.98 | 21.85 | 22.93 |
| 90th percentile | 94.87 | 87.85 | 90.92 |
| 95th percentile | 155.32 | 135.05 | 143.26 |
| Share over 24 h | 2.24% | 1.95% | 2.08% |
| Share over 7 days | 1.61% | 1.52% | 1.74% |
| **99th percentile** | **25,267.90** | **70,709.72** | **120,326.44** |
| **Max** | **67,601.32** (46.9 d) | **111,873.38** (77.7 d) | **155,936.13** (108.3 d) |

All in minutes [O]; days [D].

- The body of the distribution is stable. Only the extreme tail grows.
- The top 1% of each set holds 70.41% / 76.90% / 70.67% of all session-minutes [O].
- Of the 590.22-minute rise in the mean from train to validation, 492.34 minutes (**83.4%**) come from each set's top 1% [D].

**Evidence 2: the length comes from before the cart, not after it** [O]:
- `sess_minutes` = (cart − session start) + (last event up to s − cart). This identity holds for every cart, and the second part is at most 60 minutes.
- Mean time after the cart is stable: 15.88 / 15.63 / 15.88 min.
- Mean time before the cart carries the whole difference: 576.79 / 1,167.71 / 1,953.20 min.
- So the long values are **sessions that started long before the cart**. The longest touch 41 / 63 / 90 different UTC days.

**Evidence 3: the tail is bounded by the start of the data.**
- In each set, the longest session must have started between 00:00 and 02:18 / 08:26 / 18:03 on **1 October 2019**, the first day of data [D]. That follows from the longest length subtracted from the last scoring time.
- Its length almost equals the time from the data start to the set's last scoring time: 47.0 / 78.0 / 109.0 days [D].

**Cause** [I], supported by the three pieces of evidence:
- A small, stable share of carts (about 1.5–1.7% in sessions over 7 days) sit in **session IDs that stay open for weeks**.
- The later a set lies in the calendar, the older those sessions can be. So the tail, and with it the mean, grows mechanically: October carts can't have sessions older than October.
- The sessions are also cut at the data start (left-censoring), so their true age is unknown.
- **It is not a change in shopper behaviour, and it is not an implementation error.** The feature is computed exactly as defined, with point-in-time events only (the hand-worked and leakage tests prove it), and the decomposition check passes.
- For these carts, the feature measures **session-ID age**, not browsing time.

**Does it affect model reliability?** Validation rows only [O]:

| Check | Result |
|---|---|
| PSI on the model's scale (log1p, training-decile bins) | 0.0023 train→validation; 0.0008 train→test: negligible (< 0.10) |
| Validation PR-AUC as published | 0.2768 |
| … with `sess_minutes` capped at the training 99th percentile | 0.2768 (change −0.00004) |
| … with `sess_minutes` fixed at the training median (23.0 min) | 0.2397 (change **−0.0371**) |
| PR-AUC on rows above the training 99th percentile (5,489 rows, base rate 14.16%) | 0.2859 |
| PR-AUC on rows at or below it (395,096 rows, base rate 12.31%) | 0.2770 |

Later-purchase rate (validation **observed** vs **predicted**) by session-length band. The training rate is shown for comparison [O]:

| Band | Validation carts | Train rate | Validation observed | Validation predicted | Gap |
|---|---|---|---|---|---|
| 0 (no session or 1 event) | 5,806 | 10.26% | 8.03% | 9.75% | +1.72 pp |
| (0, 1 min] | 18,499 | 10.62% | 9.50% | 10.68% | +1.18 pp |
| (1, 10 min] | 92,654 | 10.15% | 9.65% | 10.30% | +0.66 pp |
| (10, 60 min] | 204,955 | 12.65% | 12.19% | 12.43% | +0.24 pp |
| (1 h, 24 h] | 70,852 | 17.82% | 17.16% | 17.44% | +0.28 pp |
| (24 h, 7 d] | 1,712 | 18.88% | 15.89% | 17.52% | +1.63 pp |
| > 7 d | 6,107 | 17.66% | 13.92% | 17.74% | **+3.82 pp** |

**Conclusion** [I]:
1. **The ranking is reliable.**
   - The feature carries real signal: fixing it at the median costs 0.0371 PR-AUC. That signal sits in the normal range of minutes, not in the tail. The model's log scale and the boosted trees' binning treat every extreme value as "very long".
   - Capping the tail changes nothing. The 5,489 extreme rows are still ranked well above their base rate (PR-AUC 0.2859 vs 14.16% [O]), though with a lower lift than the rest: 2.02 vs 2.25 [D].
2. **Probabilities are slightly too high for the long-session tail.**
   - Carts in sessions over 24 h are 1.95% of validation carts [D]. They bought later at 14.35% in validation vs 18.01% in training [D].
   - The model, fitted on training, over-predicts them by 1.6–3.8 pp.
   - Overall validation over-prediction is +0.47 pp (12.81% vs 12.34%) [D], small compared with the band differences above.
3. **No model change is justified:** the frozen model stays.
   - A bounded session-activity feature is recommended for a future version (§9).

**Other drift** [O]:
- All 15 numeric features have PSI < 0.025, both train→validation and train→test. The largest are `cart_price` 0.0152 (validation) and `prod_carts_14d` 0.0222 (test).
- Several means move much more than their distributions do, for example product views in the past 14 days 148.12 → 231.19 (+56%) [D]. This is the same pattern: a heavy tail moves the mean while the bulk stays put.

## 8. Limitations
- **Association, not causation.** Every feature effect above is predictive. Removing a product, or a long session, doesn't *cause* the purchase outcome. Shared drivers (intent, price, stock) can explain both.
- **Propensity ≠ persuadability.** No reminder data exists, so the model can't say whom a reminder would change. Using the top deciles for reminders could mostly reach carts that would be bought anyway.
- **Session-ID age** (§7):
  - For about 2% of carts, `sess_minutes` measures how long a session ID has been open, not time spent.
  - It is left-censored at 1 October.
  - Those carts are over-predicted by up to 3.8 pp.
- **One season, four months.** Train is mid-October to mid-November, validation is early December, test is early January. Peak weeks and holidays sit in the gaps. Performance during peaks is unknown.
- **Mild over-prediction:** +0.47 pp on validation, +0.26 pp on test [D]. Isotonic calibration didn't help out of sample, so it wasn't applied.
- **Threshold:** the threshold maximises F1 and has no cost basis. Picking a business cut-off needs reminder cost and margin.
- **Users cross sets.** Users can appear in more than one set. The model has no user-ID feature, and the whole-user bootstrap accounts for repeated users in the test CIs. The CIs describe Jan 1–17 only, not future periods.
- **Interpretation tools have limits:**
  - Permutation importance is on a 50,000-row validation sample, and correlated features share credit.
  - Partial dependence shows average model behaviour, not individual effects.
  - Logistic coefficients come from the comparison model, not the selected one.
- **Narrow tuning grid.** Boosting was tuned over a small grid (one learning rate, 9 settings) to stay within the laptop's runtime.
- **Data limits** carried from Days 1–6: no order ID or quantity, one unit per purchase row, about 40% of brands missing, value at cart price (an upper bound).

## 9. Recommendations and next steps
These are uses and hypotheses, **not** proven actions:
1. **Use the score for prioritising and forecasting, not as proof of reminder impact.**
   - Expected later purchases per segment can be read from the deciles: test mean prediction is within 1.2 pp per decile.
   - This feeds the **Day 9 recovery scenarios**, together with the upper-bound value caveat.
2. **Day 11 A/B plan: randomise reminders within propensity strata.**
   - Primary metric: purchase of the carted product within 14 days (the Day 6/8 definition).
   - Guardrails: unsubscribes and complaints, removals, purchases of other products, revenue per cart.
   - Stratifying by decile measures **uplift by propensity**, which answers the persuadability question this model can't.
3. **Treat a first-hour removal as a separate case.** Test whether a different message, or no reminder, works better for these carts. They are bought later at about a quarter of the rate (partial dependence 4.13% vs 17.39%).
4. **Weigh propensity against value.** The top 3 deciles hold 60.58% of later purchases but only 20.40% of the not-bought value. A campaign aimed at revenue at risk would look at lower-propensity, higher-price carts, and should be judged by tested uplift.
5. **For a future model version** (not done; the frozen model is unchanged):
   - Replace `sess_minutes` with a bounded activity measure, for example minutes since the last 30-minute gap in the session, or capped at 24 h.
   - Monitor PSI and per-band calibration on each new month.
   - Refit on a rolling window.

## 10. Interview talking points
- **Leakage control:**
  - Point-in-time features, proven by a truncation test.
  - Chronological split with gaps.
  - Groupings and scaling fitted on training rows only.
  - Test scored once.
  - Labels reconciled to Day 6 exactly.
- **Model choice by a rule agreed in advance:** boosting won by 0.035 PR-AUC, above the 0.01 margin. Calibration was tried and rejected on out-of-sample evidence.
- **Results with uncertainty:** PR-AUC 2.25× the base rate (CI 2.18–2.33). The top 30% of carts hold 60.6% of later purchases.
- **The investigation:**
  - A doubled feature mean was traced to session IDs that stay open since the data start.
  - It was shown not to affect ranking (PSI 0.0023, −0.00004 PR-AUC when capped).
  - The one real residual effect was isolated: +3.8 pp over-prediction for sessions open more than 7 days.
- **Product framing:** a propensity model ranks who is likely to buy. A randomised test is needed to find whom a reminder persuades.
