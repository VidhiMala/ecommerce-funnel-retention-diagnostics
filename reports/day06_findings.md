# Day 6 Findings: Cart Abandonment, Value at Risk and Cart Removals

**Source:** `reports/day06_abandonment_report.md` + `reports/day06_abandonment/*.csv` (51/51 validations) and `reports/day06_measurements_report.md` + `reports/day06_measurements/*.csv` (27/27), commit `01c89d2`, real data. Definitions and approved decisions D6-1..D6-6: `docs/metric_definitions.md` §3c.

**Labels:**
- **[O]** observed: copied from an output CSV
- **[D]** derived: simple arithmetic on those figures
- **[I]** interpretation: a reading of the numbers, **not** a proven cause

**Conventions:**
- Money is in the dataset's own currency, with no FX conversion.
- All times are UTC.
- Confidence intervals come from the user-clustered bootstrap (B = 1,000).
- "Meaningful" means Benjamini–Hochberg-significant **and** a difference of at least 1 percentage point.

**Cross-phase reconciliation passed** [O]:
- Day 4 top-10 category and brand lists
- Day 5 products per price band (6/6 bands) and users with a cart (338,112)
- Day 6.1 first carts and converted-by-data-end (3,597,742 / 917,467)

---

## Executive summary
1. **About three in four fully observed carts are abandoned.** Of 3,170,427 first carts with 14 days of follow-up, **75.78%** (95% CI 75.55–76.02%) weren't bought within 14 days [O].
2. **Buying is fast or not at all.** Of the carts that converted, **54.75%** did so within 1 hour and **79.55%** within 1 day [D]. In the measurement grid, 93.72% of all conversions seen within 60 days had already happened by day 14 [O].
3. **The value at risk is large, but it's an upper bound, not lost revenue.**
   - Abandoned carts are worth **12,951,064.86** at cart-time prices [O].
   - That is 3.42× the value of carts that did convert (3,791,459.60) [D], and about 2.5× the store's total estimated revenue for the period (Day 4: 5,141,266.90) [D].
   - [I] Many carts work as wishlists or comparison lists, so most of this value was never likely to become revenue.
4. **Value at risk is concentrated in expensive products.** The top price band holds **11.19% of abandoned carts but 44.18% of the value at risk** [D/O].
5. **Removal is common and strongly associated with not buying.** **40.91%** of eligible carts are removed within 14 days [O]. Only **6.42%** of carts removed before any purchase are bought afterwards, against **36.16%** of carts never removed [O]. This is an association, not an effect of removing (§6).

---

## 1. Measurement in one paragraph
- **Unit:** the first time a user carts a product (user × product), 3,597,742 pairs [O].
- **Conversion:** a valid purchase of the same product by the same user strictly **after** the cart, within 14 days.
- **Right-censoring:** carts from the last 14 days of data (after about 2020-01-17) can't be observed for 14 days. These **427,315 carts (11.88%)** are **censored**: reported, never counted as abandoned [O/D].
- **Classified:** the remaining **3,170,427** carts [O].

## 2. Abandonment rate
| | Eligible | Converted ≤ 14 d | Abandoned | Rate |
|---|---|---|---|---|
| All [O] | 3,170,427 | 767,962 | 2,402,465 | **75.78%** (CI 75.55–76.02%) |
| Oct 2019 [O] | 938,248 | 214,831 | 723,417 | 77.10% |
| Nov 2019 [O] | 1,037,926 | 267,447 | 770,479 | **74.23%** |
| Dec 2019 [O] | 726,824 | 174,940 | 551,884 | 75.93% |
| Jan 2020 [O] (467,429 of 894,744 carts eligible) | 467,429 | 110,744 | 356,685 | 76.31% |

**Observed:**
- **November has the lowest rate.** It's 2.87 pp below October (meaningful), and December is 1.70 pp above November (meaningful) [O].
- January vs December (+0.38 pp) is not meaningful [O].

[I] November contains the observed late-November traffic peak (Day 4). No cause is claimed: the data can't separate promotions, seasonality or shopper mix.

**Product-level abandonment overstates lost customers** [O/D]:
- At the cart-event level, **27.30%** of carts are followed within 14 days by a purchase of the **same** product, but **45.11%** by a purchase of **any** product by the same user (Day 6.1, M1/M3).
- [I] Many "abandoned" products sit in sessions where the shopper bought something else: substitutes, or basket editing. A product left behind is not the same as a customer lost.

**Clustering matters** [O]: the design effect of the abandonment rate is 23.53. Treating carts as independent would make the interval about 4.9× too narrow [D].

## 3. Conversion timing
| Measure [O] | Value |
|---|---|
| Median delay, cart → purchase (converted ≤ 14 d) | **0.74 h** (≈ 44 min) |
| p25 / p75 / p90 | 0.22 h / 15.76 h / 87.59 h |
| Converted within 1 hour / 1 day / 7 days | 420,487 / 610,883 / 730,459 of 767,962 |
| Share of 60-day conversions already seen by 7 / 14 / 30 days (Day 6.1 M1) | 89.05% / **93.72%** / 97.71% |

- **The 14-day window captures most, but not all, eventual conversions** [O/D]. **51,220 abandoned carts (2.13%)** were bought after day 14, worth 241,150.27 (1.86% of the value at risk). So the window slightly overstates true loss.
- [I] Organic conversion is mostly same-session or same-day. Anything aimed at recovering carts would act on the minority that hasn't converted after the first day. Whether a reminder at that point changes behaviour can only be shown by an experiment.

## 4. Cart value at risk (revenue leakage)
| Measure | Value |
|---|---|
| Abandoned carts with a valid cart price [O] | 2,399,009 (3,456 with a non-valid price excluded, value 0.00) |
| Value at cart-time price (primary) [O] | **12,951,064.86** |
| Value at each product's latest price (sensitivity) [O] | 13,233,563.12 (+2.18%) [D] |
| Mean value per abandoned cart [O] | 5.40 |
| Value of carts that converted within 14 d, for context [O] | 3,791,459.60 |

**Why this is not recoverable revenue** [I]:
- Cart value assumes one unit per cart and that every abandoned cart would otherwise have been bought.
- Abandoned value is 3.42× converted value and about 2.5× total estimated revenue [D]. Recovering even a modest share would be large relative to actual sales, which shows the figure is a ceiling.
- A realistic recovery estimate needs an assumed recovery rate. That belongs to the Day 9 what-if model and must be validated by the Day 11 A/B test.

**Valuation is robust to price changes** [D]: using latest prices changes the total by only 2.18%.

**By month** [O]: November carries the most value at risk (4,034,804.35), then October (3,955,519.79). January (1,948,366.21) is lower partly because 427,315 of its carts are censored.

## 5. Price bands
Bands are quintiles of product median price (Day 5): band 1 is 0.05–2.29 and band 5 is 9.52–327.78.

| Band | Abandonment [O] | vs other bands [O] | Removal rate [O] | Share of abandoned carts [D] | Share of value at risk [O] | Mean value [D] |
|---|---|---|---|---|---|---|
| 1 (cheapest) | **72.48%** | −4.88 pp, meaningful | 37.69% | 30.93% | 7.25% | 1.27 |
| 2 | 77.49% | +2.29 pp, meaningful | 43.08% | 25.92% | 14.70% | 3.06 |
| 3 | 77.73% | +2.33 pp, meaningful | 43.32% | 16.85% | 14.68% | 4.70 |
| 4 | 77.60% | +2.13 pp, meaningful | 42.31% | 15.11% | 19.19% | 6.86 |
| 5 (most expensive) | 76.19% | +0.47 pp, not meaningful | 39.89% | 11.19% | **44.18%** | 21.31 |

**Observed:**
- **Abandonment doesn't rise steadily with price.** Only the cheapest band stands out (lower); bands 2–4 are about equal, and band 5 is not meaningfully different from the others [O].
- **Value at risk follows price, not abandonment rate.** Band 5 has the fewest abandoned carts but the most value [D].

[I] Price-band differences are associations. Cheap items may be bought on impulse or as add-ons, but the data can't show why. The price-change analysis (upgrade 1B) was deferred (user decision 2026-12-06), so these figures say nothing about how shoppers respond to a price change.

## 6. Categories and brands
Category IDs have no readable names: `category_code` is about 98% empty (Day 1).

- **Value concentration differs by segment** [O/D]:
  - Category `1487580006300255120` (Day 4 average price 92.66) holds **0.39% of abandoned carts but 7.23% of the value at risk** (mean 99.74). Its abandonment rate is 79.63% (+3.87 pp, meaningful).
  - Brand **strong** has 0.09% of abandoned carts but 3.10% of the value (mean 191.02). Abandonment is 81.08% (+5.30 pp, meaningful), on a small base of 2,600 eligible carts (CI of the difference 3.79–6.81 pp).
- **Highest abandonment** [O]:
  - Category `1487580005595612013`: 80.89% (+5.36 pp), with the highest category removal rate, 47.20% (+6.61 pp).
  - Brand **masura**: 79.76% (+4.18 pp), with the highest brand removal rate, 47.72% (+7.15 pp).
- **Lowest abandonment** [O]:
  - Brands runail 73.86%, estel 73.75%, uno 73.81% and jessnail 73.98% (each about −1.8 to −2.1 pp, meaningful).
  - Category `1487580005268456287`: 73.97% (−1.85 pp).
- **The long tail carries most of the value** [O]: categories outside the top 10 hold 67.23% of the value at risk. Brands outside the top 10 hold 31.12%, and carts with no brand hold 39.85%.

Unlike Day 5, these comparisons don't suffer from the session-engagement bias: each cart belongs to exactly one segment and is compared with carts in the other segments. [I] They still compare **different shoppers**, so a segment's higher abandonment may reflect who shops it rather than the products.

## 7. Cart removals
| Measure [O] | Value |
|---|---|
| Eligible carts removed within 14 days | 1,296,885 (**40.91%**, CI 40.58–41.21%) |
| Time from cart to first removal: p25 / median / p75 / p90 | 7.6 min / **48.4 min** / 41.4 h / 155.2 h [D for h] |
| Abandoned carts that were explicitly removed | 1,206,397 (50.21% of abandoned) [D] |

**Temporal ordering (why 90,488 ≠ 82,756)** [O]:
- 90,488 removed carts converted within 14 days, but in **either order**.
- **82,756 were bought after their first removal**, **7,732 (8.54%) before it** [D], and 0 in the same second.
- For those 7,732 carts, the removal came **after** the purchase, so it can't have played any part in the decision to buy.
- The temporally valid measure counts only carts removed **before any purchase** (1,289,153). Of these, **6.42%** (CI 6.31–6.54%) were bought afterwards.
- The mixed-order figure (6.98%) is kept in the report for transparency but shouldn't be quoted as "removed carts that came back".

**Removed vs not removed** [O]: 6.42% vs 36.16%, a difference of −29.74 pp (CI −30.11 to −29.39).

**Correlation, not causation** [I]:
- Removing doesn't *cause* a lost sale; it is a signal of a decision already being made.
- Both groups are defined by what happens over the whole 14 days, so the comparison looks ahead. Carts bought within minutes (54.75% of conversions happen within 1 hour) have little time to be removed, which makes the "not removed" group look better almost by construction.
- Removal reasons (price, comparison shopping, basket editing) aren't recorded.

[I] Half of all removals happen within about 48 minutes of carting, usually in the same visit. Any response to a removal would mostly have to happen in that session.

## 8. What the evidence supports: next steps to test, not proven actions
Each item is a hypothesis for the Day 11 A/B test plan, prioritised by the size of what's at stake. None is an estimated effect.

| Hypothesis | Evidence behind it | How it would be tested |
|---|---|---|
| Recovery effort should target high-value carts first | Band 5 has 11.19% of abandoned carts but 44.18% of the value; category `…6300255120` has 0.39% of carts and 7.23% of the value | Randomised reminder vs control within band 5; primary metric: 14-day product conversion |
| Reminder timing should follow the organic window | 79.55% of conversions happen within 1 day; 95.12% within 7 days | Compare reminder timings in a test (e.g. after day 1 vs later), not a fixed assumption |
| In-session removal is the moment to act | Median removal after 48.4 min; only 6.42% of pre-purchase removals are bought later | Test an in-session alternative or price prompt at removal against no prompt |
| Report abandonment with its window and censoring | 427,315 carts censored; 2.13% of "abandoned" carts bought after day 14 | Process change: always state unit, window and censored count |

## 9. Limitations
- **Right-censoring:** 427,315 first carts (11.88%), mostly from January, have less than 14 days of follow-up. They're excluded, never treated as abandoned. January's rate covers only its first ~17 days of carts.
- **14-day window:** a convention chosen from the measured delay distribution. 6.28% of conversions seen within 60 days happen after day 14 [D: 100 − 93.72], so some abandoned carts are just slow purchases (51,220 seen in the data).
- **Unit and value:** one unit per user × product, at cart-time price. There's no quantity or order ID, so the value at risk is an upper bound.
- **Substitution:** product-level abandonment ignores purchases of other products (45.11% of carts are followed by some purchase within 14 days vs 27.30% by the same product).
- **Identity:** a user ID can't be linked across devices or accounts, so cross-device purchases look like abandonment.
- **Associations only:**
  - segment and removal differences compare different shoppers and carts
  - removal comparisons condition on later events
  - no experiment was run
- **Not covered (deferred by the user, 2026-12-06):** how conversion responds to price changes (upgrade 1B); the engagement-adjusted Day 5 segment comparison (E1). Both remain documented limitations.
- **Scope:** one cosmetics store, Oct 2019–Jan 2020, including the November peak and the Christmas period; results may not generalise.

## 10. Interview talking points
- **Censoring:** why carts without full follow-up are excluded rather than counted as abandoned, and what the window still misses (2.13% bought later).
- **Temporal ordering:** "conversion when removed" mixed both orders (7,732 purchases before removal). The ordered rate (6.42%) is the defensible one, and it is still only an association.
- **Value at risk vs recoverable revenue:** 12.95M at risk against 5.14M total revenue shows why a recovery rate must come from an experiment, not an assumption.
- **Clustering:** a design effect of about 23.5 at cart level, so naive intervals would be about 4.9× too narrow.
