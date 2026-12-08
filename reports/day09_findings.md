# Day 9 Findings: Cart-Recovery What-If Scenarios

**Sources:**
- `reports/day09_recovery_report.md` + `reports/day09_recovery/*.csv`: 46/46 validations, real data, commit `465796a`.
- `excel/recovery_what_if.xlsx`: the what-if workbook built from those CSVs.
- Approved decisions D9-1..D9-11: `docs/metric_definitions.md` §3f.

**Labels.** Every figure is tagged with what kind of number it is:
- **[O]** observed: copied from an output CSV (measured in the data).
- **[D]** derived: simple arithmetic on observed figures.
- **[H]** hypothetical: depends on an **assumed** recovery rate, message cost, discount or margin. Not measured, not a forecast.
- **[I]** interpretation: a reading of the numbers, **not** a proven cause.

**Conventions:**
- Money is in the dataset's own currency, with no FX conversion, valued at **cart-time price, one unit per cart**. This is an upper bound (Day 6).
- All times are UTC.
- A **cart** is the first cart of a user × product (the Day 6 unit). A cart is one product, **not an order**.
- Confidence intervals are 95% percentile intervals from a whole-user Poisson bootstrap (B = 1,000, seed 20191001). They cover **sampling variation of the observed bases only**, never the assumptions.

> **Nothing in this note is actual, forecast or proven revenue.** The dataset contains no reminder campaign, so the effect of a reminder is unknown. Recovery rates (1% / 3% / 5%), message cost (0.01), discount (0%) and margin (30%) are illustrative assumptions approved on 2026-12-08. Only a randomised test (Day 11 A/B plan) can measure the real recovery rate.

---

## Audit of the Day 9 outputs (done before writing this note)
- **Validations:** 46/46 PASS [O]. That is 28 SQL and reconciliation checks, 12 derived and bootstrap checks, and 6 workbook lint checks. The 6 LibreOffice recalculation checks were skipped on the user's machine because LibreOffice isn't installed there, as designed.
- **Cross-phase reconciliation** [O], all exact:
  - Day 6: eligible 3,170,427; bought within 1 hour 420,487; abandoned 2,402,465; value at risk 12,951,064.86 (to the cent).
  - Day 8: scored carts 2,749,940; later purchases 347,475.
  - Day 4: valid purchase events 1,044,133; purchasing sessions 126,503; revenue 5,141,266.90.
- **Independent recomputation** (audit script, not the pipeline's code): every scenario output, all 36 price-band rows, all 224 sensitivity-grid cells and all 24 scenario CIs reproduce from `rc_totals.csv` and `rc_base.csv` with plain formulas.
  - The linear outputs' CIs equal rate × the CI of their base (recovered carts, recovered revenue, message cost).
  - Every bootstrap point estimate lies inside its own interval.
- **Workbook, recalculated here in LibreOffice for both message policies:**
  - No error values.
  - The Checks sheet reads **ALL CHECKS PASS**: 209 checks per policy, including identities, the Day 6 reconciliation and every scenario, band and grid cell against Python.
  - Every scenario output equals Python.
  - Inputs are at the approved defaults.
  - Rebuilding the workbook from the committed CSVs reproduces it cell for cell, except one text label noted below.
- **Two cosmetic artefacts, no effect on any result (no change made):**
  1. `rc_totals.csv` shows bundle messages as `431396.00000000006`. The exact decimal sum is 431,396 (an exact-decimal check passes). The tail appears only when DuckDB hands a DECIMAL(38,18) total to pandas as a float.
  2. The workbook's "First eligible cart (UTC)" label reads `2019-10-01 00:00:00`, while a rebuild from the CSV writes `2019-10-01`. No formula uses it.
- **Wording:** the generated report keeps observed, assumption and derived apart. It says recovered revenue is "not actual revenue" and session equivalents are "not orders", and it does not use propensity scores.
  - It does **not** repeat three caveats, which this note adds: value is an upper bound (§3), some "abandoned" carts are slow purchases (§9), and both message policies assume the same recovery rate (§2).
  - The report was left unchanged because it is generated output.

---

## Executive summary
1. **A reminder one hour after carting could reach about two-thirds of eligible carts.**
   - Of 3,170,427 eligible first carts, 420,487 (13.26%) are bought within the hour and 641,994 (20.25%) are removed within it [O/D].
   - That leaves **2,107,946 reminder candidates (66.49%)** from 263,911 users [O/D].
2. **Most of the value that could be reached is in candidates; a quarter is not.**
   - Candidates that end up abandoned hold 9,566,056.83, which is **73.86%** of Day 6 value at risk [D].
   - Carts removed within the first hour are excluded by design (D9-2). They hold the other **26.14%** (3,385,008.03) [D].
3. **15.4% of reminder candidates are bought later anyway.** They would receive a reminder but must not be credited to it.
   - Per cart: 324,624 of 2,107,946 [O/D]. Daily bundle: 15.60%.
   - Any blanket discount is paid on those purchases too (see 7).
4. **Bundling is the cheaper way to send.**
   - One message per user per UTC due day needs **431,396 messages instead of 2,107,946**: 4.89× fewer, −79.53% [O/D].
   - It still lists 94.96% of candidates and 95.23% of the abandoned value [D].
   - It drops 106,195 carts that were bought (7,702) or removed (98,493) before the bundled send [O].
5. **Hypothetical scenarios (daily bundle, default assumptions)** [H]:
   - Recovery rates of **1% / 3% / 5%** would mean **16,895 / 50,684 / 84,474 recovered carts**.
   - That is worth **91,093.75 / 273,281.26 / 455,468.76** at cart price.
   - Net contribution would be **23,014.17 / 77,670.42 / 132,326.67** after 4,313.96 of message cost at 30% margin.
   - These are what-if arithmetic, not expected results.
6. **Break-even is low because messages were assumed cheap.**
   - At 0.01 per message and 30% margin, the bundle breaks even at a recovery rate of **0.158%** (about 2,667 extra carts) [H].
   - Per cart, it breaks even at **0.735%** [H].
   - Break-even rises in proportion to message cost. At 0.05 per message it is 0.789% for the bundle and 3.673% per cart [H].
7. **Discounts, not messages, are the main economic risk.**
   - A 5% discount on every post-reminder purchase also pays out on the 1,419,098.74 bought anyway: **70,954.94** before any recovery [D/H].
   - That moves bundle break-even from 0.158% to **3.31%**, and at 10% to **8.03%** [H].
   - At a 3% recovery rate with a 5% discount, net contribution turns negative (−6,949) [H].
8. **Value is concentrated in expensive carts.**
   - Band 5 (top price quintile) is **11.13% of abandoned contacted carts but 44.95% of their value**. Band 1 is 32.26% of carts and 7.47% of value [D].
   - Per cart, band 1 loses money even at 3% recovery (−544.10) [H].
9. **Sampling uncertainty is small; assumption uncertainty is large.**
   - Bootstrap half-widths are about ±1.2% of the abandoned value and count [D].
   - Moving the assumed recovery rate from 1% to 5% changes recovered revenue 5× [H].
   - The scenarios' range, not the CIs, is the honest measure of uncertainty.

---

## 1. Business question and population
**Question:** if a reminder were sent **one hour after a product is carted**, how many otherwise-abandoned carts might it recover, what might that be worth and cost, and what recovery rate is needed to break even?

**Population** (Day 6 unit and 14-day window; approved D9-1, D9-2):

| Step | Carts | Share of eligible |
|---|---|---|
| Eligible first carts (complete 14-day follow-up) | 3,170,427 [O] | 100% |
| Bought within the first hour (no reminder needed) | 420,487 [O] | 13.26% [D] |
| Removed within the first hour (excluded, D9-2) | 641,994 [O] | 20.25% [D] |
| **Reminder candidates** (unbought and not removed at cart + 1 h) | **2,107,946** [O] | **66.49%** [D] |

- **Removed carts:** 96.44% of the 641,994 removed within the hour are abandoned (619,143) [D]. Only 22,851 are bought later [O].
  - They hold 3,385,008.03 of value at risk [O]. The scenarios never touch it.
  - Day 8 found first-hour removal is the strongest predictor of no later purchase. Day 8 suggested testing whether a different message, or none, works for these carts.
- **Boundaries:** "by" the due time means at or before it. A purchase or removal exactly at cart + 1 h counts, and +1 s does not (hand-tested).

## 2. Message bundling (D9-6): what it does and what it assumes
**Rule:**
- Each candidate keeps its own due time (cart + 1 h).
- A user's candidates are grouped by the **UTC day of their due time**.
- One message per group is sent at the group's **latest** due time, so every listed cart is at least 1 hour old.
- Carts bought or removed before the send are dropped.
- Each listed cart carries 1/k of its message. This is computed as exact decimals: every message sums to exactly 1 (validated).

| Daily bundle (observed) | Value |
|---|---|
| Messages | 431,396 [O] (vs 2,107,946 per cart: 4.89× fewer [D]) |
| Users contacted | 263,911 [O]: about 8.0 candidate carts and 1.6 messages per user [D] |
| Carts per message: median / 90th percentile / max | 2 / 10 / **1,275** [O] |
| Single-cart messages | 41.18% [O] |
| Wait between a cart's due time and the send: median / 90th percentile / max | 0.0914 h (about 5.5 min) / 1.5714 h / 23.9433 h [O] |
| Listed carts sent exactly at their own due time | 21.57% [O] |
| Dropped before send: bought / removed | 7,702 / 98,493 [O] |

- **Reading** [I]: carting happens in bursts. Half of listed carts wait about 5.5 minutes or less, and 90% wait under about 1.6 hours. So bundling seldom delays a reminder much, while cutting message volume by 79.53% [D].
- **The cost of bundling:**
  - The 106,195 dropped carts are not lost value in themselves: they were bought or removed before the send.
  - Bundling does leave out 93,850 carts that per-cart reminders would have reached before the removal and that were abandoned. They hold 456,681.58 of value [D].
  - That is why the bundle reaches 95.23% of the per-cart abandoned value, not 100% [D].
- **One outlier:** a single message would list **1,275 carts** [O]. The data cannot say whether this is a reseller, a tester or automation. No such users were filtered on Days 1–8 either, and the bundle counts it as one message.
- **Assumption hidden in the comparison** [I]:
  - Both policies use the **same recovery rate per cart**. A 10-cart reminder may work less well per cart than ten single reminders, or better, because it is one clear nudge.
  - So the bundle's better economics (net +12,655.37 at 3% [H]) hold **only if bundled reminders are as effective per cart**. That is a question for the A/B test.

## 3. Observed bases: what a reminder would reach

| Observed base | Daily bundle (primary) | Per cart |
|---|---|---|
| Contacted carts | 2,001,751 [O] | 2,107,946 [O] |
| … bought later anyway (never counted as recovered) | 312,279 (15.60%) [O/D] | 324,624 (15.40%) [O/D] |
| … abandoned (the only carts a reminder can recover) | 1,689,472 [O] | 1,783,322 [O] |
| Abandoned value (cart price; upper bound) | 9,109,375.25 [O] (95% CI 9,007,371.82–9,217,378.78) | 9,566,056.83 [O] (CI 9,457,742.29–9,677,927.72) |
| Value of carts bought anyway | 1,419,098.74 [O] | 1,474,236.75 [O] |
| Messages | 431,396 [O] | 2,107,946 [O] |

- **Mean value per abandoned contacted cart** (bundle): 5.39 [D].
  - Values are at cart price, one unit per cart. The data have no quantity, and some carts would have been bought at a different price, so this is an **upper bound** on recoverable value.
- **Valid prices:** 99.85% of abandoned bundle carts have a valid cart price [D]. The other 2,583 count as carts with value 0.

## 4. Hypothetical scenarios (default assumptions; all [H])
Formulas, identical in Python and Excel:
- recovered carts = r × abandoned
- recovered revenue = r × abandoned value
- message cost = c × messages
- discount cost = d × (value bought anyway + recovered revenue)
- net = m × recovered revenue − costs
- break-even r = (c × messages + d × value bought anyway) ÷ ((m − d) × abandoned value)

**Daily bundle** (cost per message 0.01, discount 0%, margin 30%):

| | Conservative (1%) | Moderate (3%) | Optimistic (5%) |
|---|---|---|---|
| Recovered carts (primary unit) | 16,894.72 | 50,684.16 | 84,473.60 |
| Purchasing-session equivalent (rough proxy, **not orders**) | 2,046.90 | 6,140.69 | 10,234.49 |
| Recovered revenue (hypothetical, cart price) | 91,093.75 | 273,281.26 | 455,468.76 |
| … 95% CI (sampling only) | 90,073.72–92,173.79 | 270,221.15–276,521.36 | 450,368.59–460,868.94 |
| Implied uplift on carts bought anyway (plausibility) | 5.41% | 16.23% | 27.05% |
| Share of all estimated revenue, Oct–Jan (plausibility) | 1.77% | 5.32% | 8.86% |
| Message cost | 4,313.96 | 4,313.96 | 4,313.96 |
| Net contribution (hypothetical) | 23,014.17 | 77,670.42 | 132,326.67 |
| Break-even recovery rate | 0.1579% | 0.1579% | 0.1579% |

**Per cart:**
- Recovered revenue: 95,660.57 / 286,981.70 / 478,302.84.
- Message cost: 21,079.46.
- Net: 7,618.71 / 65,015.05 / 122,411.39.
- Break-even: **0.7345%**.

**Reading the plausibility rows** [I]:
- At 5%, reminders would have to add **27.05%** on top of the carts users buy later anyway, and add **8.86%** to the store's estimated revenue for the period. That is a large effect for one message, so the optimistic case should be treated as an upper bound, not a target.
- **Purchasing-session equivalents** divide recovered carts by 8.25 products per purchasing session (Day 4). They are not orders. Recovered carts might be bought alone (more sessions) or together (fewer), so the true number of purchase occasions lies somewhere between the session equivalent and the cart count.
- **Return on cost** (5.33 / 18.00 / 30.67 for the bundle [H]) is high only because a message was assumed to cost 0.01. It should not be quoted as an expected return.

## 5. Uncertainty: sampling vs assumptions
- **Bootstrap** (whole-user, sampling only): half-widths are ±1.16% of abandoned carts and ±1.15% of abandoned value for the bundle [D].
  - On moderate recovered revenue that is 270,221.15–276,521.36 [O].
  - Message count is tighter (±0.63%) [D].
- **Assumptions** move the result far more:
  - 1% → 5% is a 5× range in recovered revenue [H].
  - The sensitivity grids (§6) move net contribution from positive to negative.
- **Conclusion** [I]: the observed bases are measured precisely. The uncertainty that matters is the unknown recovery rate, cost and discount. The CIs must not be read as a range for real campaign results.

## 6. Sensitivity (net contribution; other inputs at defaults; [H])
**Message cost** (daily bundle):
- Break-even rises in proportion to cost: 0.0158% at 0.001, 0.1579% at 0.01, 0.7893% at 0.05.
- At 0.05 per message and 0.5% recovery, net is −7,906.
- **Per cart** at 0.05: break-even 3.6726%. Moderate (3%) loses 19,303.

**Discount on every purchase after a reminder** (daily bundle):

| Discount | Break-even rate | Net at 3% recovery |
|---|---|---|
| 0% | 0.1579% | 77,670 |
| 5% | 3.3051% | −6,949 |
| 10% | 8.0260% | −91,568 |

- The discount is paid on recovered **and** bought-anyway purchases. The bought-anyway part alone is 70,954.94 at 5% [D/H].

**Gross margin** (daily bundle):
- Break-even is 0.2368% at 20% margin and 0.0789% at 60%.
- Margin scales the gain but does not change the sign at default cost.

**Reading** [I]: with no discount, a reminder pays for itself at a very low recovery rate. A blanket discount reverses that unless recovery is several percent. Any discount should therefore be tested separately from the reminder, and ideally targeted.

## 7. By price band (daily bundle; moderate 3% scenario; [H] unless marked)

| Price band | Abandoned carts | Share of carts | Share of value | Value per message [D] | Net at 3% | Break-even |
|---|---|---|---|---|---|---|
| band_1 (cheapest) | 544,943 [O] | 32.26% [D] | 7.47% [D] | 6.39 | 5,059.66 | 0.522% |
| band_2 | 425,850 [O] | 25.21% | 14.31% | 13.56 | 10,771.24 | 0.246% |
| band_3 | 280,978 [O] | 16.63% | 14.51% | 18.14 | 11,166.20 | 0.184% |
| band_4 | 249,513 [O] | 14.77% | 18.76% | 22.02 | 14,605.29 | 0.151% |
| band_5 (dearest) | 188,089 [O] | 11.13% | 44.95% | 52.38 | 36,068.23 | 0.064% |
| no valid price | 99 [O] | 0.01% | 0.00% | 0.00 | −0.20 | not reachable |

- Bands are quintiles of product median price (Day 5).
- A bundled message's cost is shared equally among the carts it lists.
- **Per cart, band 1 loses money at 3%** (net −544.10; break-even 3.252%) [H].
- [I] If cost per message matters, reminders pay most clearly on higher-priced carts. The same recovery rate was assumed in every band (D9-3), though the real effect may differ by price, so this is a hypothesis for the test, not a targeting rule.

## 8. The Excel what-if workbook (`excel/recovery_what_if.xlsx`)
- **Sheets:** README, Inputs, Observed, Scenarios, By_Band, Sensitivity, Charts, Targeting_Illustration, Notes, Checks.
- **Observed** data are green and protected. **Assumptions** are blue on yellow and editable, with the policy chosen from a list. Every output is a **live formula** on named inputs, and every model sheet carries a "HYPOTHETICAL" banner.
- **Checks sheet:** internal identities and the Day 6 reconciliation always apply. Comparisons with Python apply at the default inputs and show SKIPPED once an input is changed.
- **Targeting_Illustration** shows Day 8 test deciles for context only.
  - High-propensity carts are those **likely to be bought without a reminder**. Nothing on that sheet feeds a scenario, and propensity is **not** evidence that reminders persuade.

## 9. Limitations
- **Recovery rates are assumptions, not measured campaign effectiveness.** The data contain no reminders. 1% / 3% / 5% are illustrative bounds approved before any result.
- **Propensity does not establish persuadability.** Day 8 scores rank who buys without intervention. They say nothing about who a reminder would change, so they are not used to size recovery.
- **Recovered carts are not orders.** A cart is one product. Session equivalents use products per purchasing session (Day 4 A2), itself a proxy because there is no order ID.
- **Value is an upper bound:** cart-time price, one unit, no quantity data. Margin and costs are illustrative, not the store's.
- **Some "abandoned" carts are slow purchases.**
  - Day 6 found 51,220 abandoned carts (2.13%) bought after day 14 [O, Day 6].
  - A reminder that only speeds those up is not incremental revenue in the long run. This share was not split out for the contacted set.
- **Same rate everywhere:** for every band, both message policies, every month and every user. Real effects will vary, and bundled reminders may differ in effectiveness per cart.
- **Removed carts are excluded** (D9-2). 26.14% of Day 6 value at risk sits there and is outside these scenarios.
- **Not modelled:**
  - Substitution (buying a different product instead)
  - Cannibalisation of carts bought anyway
  - Message fatigue or unsubscribes
  - Cross-device purchases
  - Atypical users (e.g. the 1,275-cart message)
- **Observed window only:** carts 1 Oct 2019 – 17 Jan 2020, including the November peak and the Christmas trough. No annualising.
- **CIs describe sampling of these users and months only**, not future periods and not the assumptions.

## 10. Business interpretation and next steps (hypotheses, not proven actions)
1. **A one-hour reminder is cheap to test.**
   - With no discount and a low message cost, break-even needs only a fraction of a percent of abandoned carts recovered [H].
   - The decision should rest on a **measured** uplift, not on these scenarios.
2. **Day 11 A/B plan: randomise the reminder.**
   - Primary metric: purchase of the carted product within 14 days of the cart (Day 6/8 definition), counted per cart. Also report it per user.
   - Arms to consider:
     - no reminder vs reminder
     - daily bundle vs per-cart reminder (the bundle's cost advantage holds only if it is equally effective)
     - reminder with vs without discount (§6)
   - Stratify by **propensity decile** and **price band** to measure uplift where Day 8 and §7 suggest it differs.
   - Guardrails:
     - unsubscribes and complaints
     - removals
     - purchases of other products
     - revenue per cart
     - discount paid on carts bought anyway
   - Power the test for the **break-even** effect, not the optimistic one.
3. **Handle first-hour removals separately.** They hold a quarter of value at risk but are mostly abandoned. Test a different message, or none.
4. **Avoid blanket discounts.** About 15% of reminded carts are bought anyway. A discount on those is a pure cost that dominates the economics.
5. **Prefer the bundle operationally, if it tests as effective.** It needs 79.53% fewer messages, delays most carts only minutes, and reaches 95% of the value.

## 11. Key takeaways (for the README and interviews)
- **Separating fact from assumption:**
  - Observed bases come from the data, with tight CIs.
  - Recovery rates, costs and margins are labelled assumptions.
  - Every scenario figure is what-if arithmetic. The workbook enforces this with colours, banners and a Checks sheet.
- **Recovery counted honestly:**
  - Only otherwise-abandoned carts can be recovered.
  - The 15% bought anyway are never credited to the reminder, and they still carry message and discount cost.
- **The operational detail matters:**
  - A precise bundling rule keeps the 1-hour eligibility per cart.
  - It cuts messages 4.89×.
  - Its cost (carts dropped before the send) is measured, not assumed.
- **Economics:** break-even is 0.158% for the bundle and 0.735% per cart at default assumptions. A 5% blanket discount moves it to 3.31%.
- **Engineering rigour:**
  - Exact decimal message shares and a float64 bootstrap checked against integer cents. Both were added after a full-scale synthetic benchmark exposed precision drift.
  - Exact reconciliation to Days 4, 6 and 8.
  - The workbook is recalculated headless and every cell compared with Python.
