# Metric Definitions

Single source of truth for every metric in the SQL, Python, Excel and Power BI layers.
Base table: `data/processed/events_clean/`, as described in `docs/cleaning_rules.md`.

**Status labels:**
- ✅ **Approved:** decided by the project owner (date given).
- 🟡 **Proposed:** a default to confirm when the related analysis day starts. Not final.
- ⏳ **Pending:** options listed below; **no decision yet**.

---

## 1. Approved definitions (2026-11-16, amended 2026-11-18)

### 1.1 Time zone ✅
All timestamps stay in UTC (the raw data carries a `UTC` suffix). Every time-based chart and table is labelled "UTC". No local-time conversion.

### 1.2 Estimated purchase revenue ✅ (A1)
Sum of `price` over `purchase` events where `price > 0`, assuming one unit per purchase row (no `quantity` column).
- Rows with `price ≤ 0` are excluded from this metric but **kept and flagged** (`is_valid_price = false`). The excluded record count and their summed value are always reported separately.
- Merged duplicate purchase events (C1) are counted **once**. The duplicate purchase rows and their value are reported separately. `event_copies` is kept for traceability.
- **Duplicate purchase copies (real data, Day 3): 793 in total.** 789 have a valid price and are worth 3,194.81; A1 revenue leaves them out, and they're reported as `dup_purchase_copies_excluded` / `dup_purchase_value_excluded`. The other **4** have a price ≤ 0; they're already inside the 92 non-positive purchase rows (`nonpositive_purchase_rows`). The overview shows the total as `dup_purchase_copies_all` (approved R3, 2026-11-24).
- SQL: `SUM(price) FILTER (WHERE event_type = 'purchase' AND is_valid_price)` on the clean table.
- Currency: as in the source data. No FX conversion.

### 1.3 Purchasing sessions ✅ (A2)
Number of distinct `session_key` values (`user_id` + `user_session`) containing **at least one valid purchase** (`price > 0`).
- This is a **proxy for orders, not an exact order count**: the dataset has no order ID. Every table and chart using it says so.
- Month: the month (UTC) of the session's **first valid purchase**.

---

## 2. Approved data conventions (cleaning rules, 2026-11-18)

| Convention | Definition |
|---|---|
| Raw event count | `SUM(event_copies)`: equals the original CSV rows (16,536,158 in total) |
| Deduplicated event count | `COUNT(*)` on the clean table: identical raw rows counted once (C1) |
| Valid price | `is_valid_price` (= `price > 0`). Non-positive prices are excluded from revenue, price bands, average order value, cart-leakage values and price-change analysis (C4). |
| Session | `session_key` = `user_id:user_session`. Rows without a session (`has_session = false`) are excluded from session metrics only (C6, C7). Sessions are not re-split by inactivity. |
| Event month | The month (UTC) of the event itself (C7) |
| Brand | `brand`, after single-brand fill (C8). Missing values are shown as "unknown" in exported tables. Every brand-level result states its coverage. |
| Category | `category_id` for event-level analysis; `primary_category_id` for product-level analysis (C9). Categories are identified by ID; `category_code` covers too few rows to use. |
| Funnel approach | Stage flags per **session** and per **user**. **No product-level funnel** (C11). |

---

## 3. Business performance metrics ✅ (approved 2026-11-24, decisions D1–D4)

| Metric | Definition | SQL |
|---|---|---|
| Visitors | Distinct `user_id` with ≥ 1 event in the period | `01`, `02` |
| Buyers | Distinct `user_id` with ≥ 1 valid purchase in the period | `01`, `02` |
| Average order value (proxy) | Estimated purchase revenue ÷ purchasing sessions. Always labelled a proxy. | `01`, `02` |
| Revenue per visitor | Estimated purchase revenue ÷ visitors | `01`, `02` |
| Session conversion | Purchasing sessions ÷ sessions (sessions with a `session_key`). **D1:** period total on Day 4; monthly trend on Day 5. | `01` |
| User conversion | Buyers ÷ visitors, over a stated period. **D1:** as above. | `01` |
| Activity counts (D2) | Deduplicated events `COUNT(*)` by default; raw events `SUM(event_copies)` shown alongside | `01`, `02` |
| Rankings (D3) | Top 10 categories (`category_id`) and brands (`brand`) by estimated revenue; the rest grouped as "other"; missing brand is a separate, never-ranked "unknown" row. Ties go to the lower ID / alphabetical brand. | `04` |
| Observed periods (D4) | 2019-11-21 to 2019-11-28 "observed peak" and 2019-12-26 to 2020-01-01 "observed trough" (dates from the Day 2 audit) are labels only. **No cause is claimed.** | `02` |

**Time attribution** (as used in SQL `02` and `03`):
- Events, revenue, visitors and buyers belong to the period in which the event happened (approved C7).
- Purchasing sessions belong to the period of the session's first valid purchase (approved A2).
- ✅ **Sessions belong to the period of the session's first event.** This follows the A2 rule so that monthly sessions add up exactly to the total. Approved 2026-11-24.
- Visitors and buyers are distinct counts: they **do not add up** across periods.

## 3a. Day 4 output column dictionary (approved 2026-11-24)

Output tables: `reports/day04_kpis/*.csv`, from `sql/01`–`sql/04`. **Additive** means the rows add up to the period total. Distinct counts are **not additive**: never sum them across rows (Excel / Power BI: use the period totals).

| Column | Table(s) | Definition | Additive across rows? |
|---|---|---|---|
| `est_revenue` | all | Estimated purchase revenue (A1) for the row | ✅ |
| `valid_purchase_events` | most | Purchase events with price > 0, merged duplicates once (= units at one per row) | ✅ |
| `events_dedup` / `events_raw` | overview, trends, event_counts | `COUNT(*)` / `SUM(event_copies)` (D2) | ✅ |
| `sessions` / `sessions_started` | trends, weekday × hour | Sessions counted in the period of their first event | ✅ (over time periods) |
| `purchasing_sessions` | overview, trends, weekday × hour | A2, counted in the period of the first valid purchase | ✅ over time periods · ❌ in category/brand tables |
| `visitors`, `buyers` | overview, trends, category/brand | Distinct users with any event / a valid purchase | ❌ |
| `distinct_products_purchased` | category, brand | Distinct products with ≥ 1 valid purchase in the row. **Not units.** A product listed under 2+ category IDs counts in each of those category rows. *(Renamed from `products_sold`, R1.)* | ❌ |
| `avg_price` | category, brand | `est_revenue ÷ valid_purchase_events`: the average price per unit bought, **not** an order value | — |
| `aov_proxy` | overview, monthly | `est_revenue ÷ purchasing_sessions` (proxy; see limitation below) | — |
| `revenue_per_visitor` | overview, monthly | `est_revenue ÷ visitors` | — |
| `revenue_share_pct` | weekday × hour, weekday, hour, category, brand | Row revenue ÷ **all** revenue in the table (brand table: **includes** the "unknown" row) | ✅ (≈100, rounding) |
| `share_of_known_brand_revenue_pct` | brand | Row revenue ÷ revenue **with a known brand**; empty for "unknown" *(R2)* | ✅ over known-brand rows |
| `est_revenue_from_filled_brand` | brand | The part of `est_revenue` whose brand was filled by C8 (missing in the raw data, filled from the product's single known brand). Always 0 for "unknown". | ✅ |
| `categories_in_row` / `brands_in_row` | category, brand | How many categories / brands the row covers (1 for ranked rows; more for "other") | ✅ |
| `dup_purchase_copies_all` | overview | Every merged duplicate purchase copy, at any price *(R3)* | — |
| `dup_purchase_copies_excluded`, `dup_purchase_value_excluded` | overview | Valid-price duplicate copies, and their value, left out of A1 revenue | — |
| `nonpositive_purchase_rows`, `nonpositive_purchase_value` | overview | Raw purchase rows with price ≤ 0, and their value (C4), reported separately | — |
| `n_days_utc` | weekday | Times each weekday occurs between the first and last event date (UTC), used for per-day averages | — |
| `observed_period` | daily | D4 label for the observed peak / trough; **no cause claimed** | — |
| `*_mom_pct` | monthly | Month-over-month change; empty when the previous month is 0 or absent | — |

**Reading the category and brand tables:**
- **Brand shares have two denominators.** `revenue_share_pct` sizes a brand against the whole business, including "unknown". `share_of_known_brand_revenue_pct` compares brands with each other. Missing brands carried about 40% of raw purchase revenue before the C8 fill (audit: 2,067,326.61), so the two can differ a lot, and "unknown" may be the largest single row. It is never ranked.
- **"Other"** contains only categories / brands **with** revenue. Categories and brands without valid purchases are counted only in `brand_coverage`.
- **Categories** are numeric store-taxonomy IDs. A readable `category_code` exists for few of them, and some of those are non-cosmetic (e.g. `appliances.environment.vacuum`).
- **Revenue rankings** show sales volume, not conversion performance (Day 5).

**Limitation: monthly AOV.** `aov_proxy` in the monthly table divides revenue by **event month** by purchasing sessions by **month of first valid purchase**. Sessions with valid purchases in two months (**670** in the Day 3 real data) put second-month revenue over a session counted in the earlier month, so monthly AOV is approximate. The **period-level** AOV has no such mismatch.

## 3b. Day 5 funnel ✅ (approved 2026-11-24 and 2026-11-27)

Implemented in `sql/05`–`sql/08` and `src/funnel.py`; statistics in `src/stats.py`.
Approvals: F1–F7 (2026-11-24); N1–N7, R, S and four corrections to the method (2026-11-27); two final corrections (2026-11-27). Where a later decision amends an earlier one, both are shown.

### Decisions

| ID | Decision |
|---|---|
| F1 | **Session stage flags are independent** ("at least one"): V = any view, C = any cart, P = any **valid** purchase (A2). A flag is set only by its own event type, never inferred. |
| F2 | **User-level funnel:** the same flags per user, for the whole period and per calendar month |
| F3 | **Segment funnels:** denominator = sessions that **touched** the segment (any event of a product in it); stages = cart / valid purchase **in** the segment |
| F4 | **Price bands** (as corrected 2026-11-27): (1) each product's **median positive price** over its deduplicated events; (2) quintile boundaries (20/40/60/80th percentiles) **across products**, one weight per product; (3) band *k* if boundary *k−1* < median ≤ boundary *k*, so identical medians share a band; (4) products with no positive price go in "no valid price": reported, never banded, excluded from tests. Events inherit their product's band. |
| F5 | **Segments:** top 10 categories / brands by estimated revenue (same rule as Day 4); every other category or known brand → "other"; missing brand → "unknown" (never ranked) |
| F6 | ~~Wilson CI; chi-square across segments; z-tests~~ **Superseded by S (2026-11-27)**: the user-clustered bootstrap below. Wilson intervals are kept only as a naive reference. |
| F7 | **Meaningful** = BH-adjusted p < 0.05 **and** \|difference\| ≥ **1 percentage point**. Both shown. |
| N1 | Three views: **stage reach** (share of all sessions), **nested (presence-based) funnel** V → V∩C → V∩C∩P (**primary**, so conversion + drop-off = 100%), and the **8-way path breakdown**. *(Renamed 2026-11-27 from "strict nested funnel": it checks event **presence**, not order. Values unchanged.)* |
| N2 | View and cart count at any price; purchase needs price > 0 |
| N3 | The primary funnel ignores order. **Chronological session funnel alongside it** (approved 2026-11-27): view → a cart at or after the session's first view → a valid purchase at or after that cart; same-second ties count as ordered. Diagnostic, relabelled **first-occurrence order**: share of V∩C∩P sessions with first view ≤ first cart ≤ first purchase, shown next to the count of sessions with **any** chronological path (first-occurrence order is stricter). |
| N4 | **Monthly session funnel:** each session, with all its flags, belongs to the month of its **first event** |
| N5 | User funnel over the whole period and calendar months; rows without a session are included at user level |
| N6 | Sensitivity (nothing removed): without sessions over 24 h; without the top 0.1% of sessions by events; first-day (2019-10-01) check |
| N7 / S | **User-clustered Poisson bootstrap**, B = 1,000, seed 20191001. **95% percentile CIs**; tests = Wald z with the **bootstrap SE**; **Benjamini–Hochberg** (q = 0.05) within each family; **no omnibus chi-square** |
| R | **Cross-session recovery: ordered is primary, unordered shown alongside** (see below) |

### Definitions

| Metric | Definition |
|---|---|
| Session conversion | \|P\| ÷ all sessions: identical to Day 4 |
| Nested view → cart | \|V∩C\| ÷ \|V\| (presence-based) |
| Nested cart → purchase | \|V∩C∩P\| ÷ \|V∩C\| (presence-based) |
| Nested view → purchase | \|V∩C∩P\| ÷ \|V\| (presence-based) |
| Chronological view → cart | Sessions with a cart **at or after the first view** ÷ sessions with a view |
| Chronological cart → purchase | Sessions with a valid purchase **at or after the earliest cart that follows the first view** ÷ sessions with such a cart. An ordered view ≤ cart ≤ purchase path exists exactly when this holds. Same-second ties are ordered. A subset of the nested funnel at every stage; product-agnostic. |
| Chronological view → purchase | Chronological stage 3 ÷ sessions with a view |
| Drop-off at a stage | 100% − that stage's conversion |
| Cart → purchase, any view (F1 rate) | \|C∩P\| ÷ \|C\| |
| Purchases outside the nested funnel | \|P \ (V∩C)\| ÷ \|P\| |
| User conversion | buyers ÷ visitors (identical to Day 4); user nested (presence-based) rates as above, per user |
| **Carting users** | Users with ≥ 1 cart event **in a session**. A cart only in a row without a session doesn't count, because recovery needs sessions. |
| Within-session buyers | Carting users with ≥ 1 session containing both a cart and a valid purchase |
| **Unordered cross-session buyers** | Carting users with a cart in session *s₁* and a valid purchase in a **different** session *s₂* (`session_key` differs; same `user_id`) |
| **Ordered cross-session recovered** (primary) | As unordered, **and** the purchase is at or after the cart: first cart time in *s₁* ≤ last valid purchase time in *s₂* |
| Recovery rates | Each group ÷ carting users. **Ordered ⊆ unordered.** Lower bound: carts near 2020-01-31 have little time to be recovered. |
| Recovery identity | carting buyers = within-session buyers + unordered cross-session buyers − (users in both) |
| Monthly reconciliation | P(first-event month *m*) − P(first-purchase month *m*) = incoming(*m*) − outgoing(*m*). Incoming = purchasing sessions with first event in *m* but first valid purchase in another month; outgoing = first valid purchase in *m* but first event in another month. Σ incoming = Σ outgoing, so the totals are equal. |
| Segment rate (X) | Sessions touching X with a cart / valid purchase **in X** ÷ sessions touching X |
| Rest rate (X) | Sessions in the family **not** touching X with a cart / valid purchase on any family segment ÷ those sessions. Same bootstrap weights as X. |
| Design effect | (bootstrap SE)² ÷ naive binomial variance: how much clustering by user widens uncertainty |

### Validation (any failure stops `src/funnel.py`; nothing is published)
- **Matches Day 4:**
  - sessions, purchasing sessions, visitors, buyers, session and user conversion
  - monthly sessions, visitors, buyers, and purchasing sessions by first purchase
  - the top-10 category and brand lists
- **Consistency:**
  - each path breakdown adds up to its total
  - nested and chronological funnels never increase, and conversion + drop-off = 100%
- **Chronological funnel:**
  - two independent computations of "an ordered path exists" agree for every session (earliest cart after the first view ≤ last valid purchase; any cart within [first view, last valid purchase])
  - every chronological stage is a subset of the nested stage
  - first-occurrence order ≤ chronological path ≤ nested converters
- **Recovery:**
  - unordered and ordered are **each** computed two independent ways, and the two agree for every user
  - ordered ⊆ unordered
  - the recovery identity above holds
- **Monthly:** the identity above holds in every month; Σ incoming = Σ outgoing; totals equal
- **Price bands:**
  - boundaries strictly increasing
  - one band per product
  - banded + "no valid price" = all products
  - "no valid price" = products without a positive price
  - each band agrees with its product's median
- **Segments:** rates between 0% and 100%; segment sessions ≤ family sessions; category and brand families cover every session
- **Bootstrap** (corrected 2026-11-27: there is *no* requirement that the estimate lie inside its interval):
  - every rate is valid for each user
  - all-ones weights reproduce the exact totals
  - re-running the first batch with the same seed gives identical results
  - no failed resamples
  - interval bounds are finite, low ≤ high, and within [0, 1]
  - standard errors > 0
  - log10 p-values finite and ≤ 0; log10 BH-adjusted ≥ log10 raw
  - log-space BH = statsmodels wherever p is representable
  - no p-value is displayed as an exact-looking zero
  - the "meaningful" flag follows F7
  - point estimates equal the SQL tables

### Day 5 output column dictionary (`reports/day05_funnel/`)

| File / column | Meaning |
|---|---|
| `session_stage_reach`, `user_stage_reach` | Stage reach (view A). `session_conversion_pct` / `user_conversion_pct` match Day 4. |
| `session_nested_funnel`, `user_nested_funnel` | Nested (presence-based) funnel, view B, primary: `conversion_from_previous_pct`, `dropoff_from_previous_pct`, `conversion_from_view_pct` *(renamed from `*_strict_funnel`)* |
| `session_chronological_funnel` | Chronological session funnel, same columns (alongside the primary) |
| `session_paths`, `user_paths` | All V/C/P combinations present; `share_pct` of the total |
| `session_funnel_metrics` | Supporting counts: purchases outside the nested funnel (`purchasing_sessions_outside_nested_funnel`), without cart / view, cart sessions with a removal, single-event sessions |
| `order_diagnostic` | Among nested-funnel converters: `in_first_occurrence_order` (+ `_pct`; renamed from `in_time_order`), `purchase_before_first_cart`, `cart_before_first_view`, `with_chronological_path` (+ `_pct`) |
| `recovery_summary` | Carting users, carting buyers, within-session, unordered, ordered, overlap, rates |
| `monthly_session_funnel` | By first-event month: counts and rates, plus `purchasing_sessions_by_first_purchase`, `incoming`, `outgoing`, `difference` |
| `monthly_user_funnel` | Users active in each month and their stages |
| `category_funnel`, `brand_funnel`, `price_band_funnel` | Per segment: `sessions_touched`, `users_touched`, cart / purchase counts and rates, `rest_*` rates. **Not additive across rows.** |
| `price_band_boundaries`, `price_band_products`, `price_band_no_valid_price_sessions` | Band edges, products per band, and sessions touching unbanded products |
| `sensitivity`, `start_of_data_check` | N6 checks |
| `rates_with_ci.csv` | Every rate: `numerator`, `denominator`, `rate`, `ci_low`/`ci_high` (clustered percentile), `se_boot`, `wilson_low`/`wilson_high` (naive), `design_effect` |
| `comparisons.csv` | Every test: `diff_pp`, `diff_ci_low_pp`/`diff_ci_high_pp`, `se_boot_pp`, `z`, **`log10_p_value`, `log10_p_adj_bh`** (exact, computed in log space), `p_value`, `p_adj_bh` (= 10^log10, kept for compatibility; **underflow to 0.0 below ~1e-308**, i.e. \|z\| > ~37.5), `significant_bh` (decided on the log10 values), `meaningful` |
| *(display rule)* | In reports, raw and adjusted p-values < 0.0001 are shown as **"<0.0001"**, otherwise to 4 significant figures. A rounded or underflowed zero is never displayed. |

## 3c. Day 6 cart abandonment, revenue leakage and removals ✅ (approved 2026-12-06, D6-1..D6-6)

Implemented in `sql/09_cart_abandonment.sql`, `sql/10_revenue_leakage.sql`, `sql/11_cart_removals.sql` and `src/abandonment.py` (pipeline step `abandonment`). The evidence behind each decision is the read-only step 6.1 run (`python -m src.day06_measure`, `reports/day06_measurements_report.md`).

### Decisions (user, 2026-12-06)
| # | Decision |
|---|---|
| D6-1 | **Unit = first cart per user × product** (unit B). Later carts of the same pair are not new units (`cart_events_for_pair` keeps the count). Tie-break for same-second carts: session key (NULL first), then price, the same as step 6.1. |
| D6-2 | **Window = 14 days.** A first cart is **eligible** only if the data continue for ≥ 14 days after it (`followup_s` ≥ 1,209,600 s, measured to the last event in the data). Every other cart is **censored**: reported, **never classified as abandoned** and never valued as leakage. |
| D6-3 | **Merged duplicate copies are not units.** Each user × product pair counts once; a removal with several merged copies is one removal; leakage counts one unit per pair. |
| D6-4 | **Value at the price of the first cart** (valid prices only, > 0), primary. **Sensitivity:** the product's latest valid price in the data. Abandoned pairs with a non-valid cart price are excluded from value and reported separately (count and value). |
| D6-5 | **Upgrade 1A (removals) implemented** as the priority. 1B (price changes) is supplementary and needs two more decisions first (see "Pending for 1B" below). |
| D6-6 | **Segment comparisons are pair vs pair:** each carted pair belongs to exactly one category, brand and price band, so "segment X vs the other segments" compares disjoint sets of carts and avoids the Day 5 session-engagement bias. Products without a valid price ("no valid price" band) can never convert and are reported but never tested. A family with fewer than 2 testable segments has no comparison (listed under "Comparisons not run"). |

### Definitions
- **Conversion** (user requirement 2026-12-06): a **valid** purchase (price > 0) of the **same user and product strictly after** the first cart, within 14 days (inclusive: exactly 14 days converts, 14 days + 1 s doesn't). Earlier purchases and same-second purchases **never** count. The match is the earliest later valid purchase, computed two independent ways (ASOF join; join + MIN) that must agree for every pair.
- **Status** of each first cart: `censored` (follow-up < 14 days) · `converted` · `abandoned` (eligible, no valid purchase of the product within 14 days). `bought_after_window` = abandoned but bought later in the data; it shows how far a strict window overstates true loss.
- **Abandonment rate** = abandoned / eligible.
- **Revenue leakage** = sum of first-cart prices of abandoned pairs (D6-4). It is **value at risk, an upper bound, not recoverable revenue**: no recovery rate is assumed (that belongs to the Day 9 what-if model and the Day 11 A/B plan).
- **Removal (1A):** a `remove_from_cart` of the same user and product **at or after** the first cart and within its 14 days (eligible pairs only). Removals before the first cart, or after the window, are ignored. `removed_then_bought_after_removal` = removed pairs converted by a purchase after the first removal.
- **Temporal order of removed pairs** (added 2026-12-06 after the real-data review): `conversion_if_removed_pct` counts removal and purchase in **either order** within the window. Some converted pairs were bought **before** (or in the **same second** as) their first removal, so the removal came after the conversion. `rm_purchase_order` splits the removed-and-converted pairs into after / before / same second. The **temporally valid** rate is `conversion_after_removal_pct` = bought strictly after the first removal ÷ pairs removed before any purchase (bought after removal + abandoned). Both removed and not-removed groups are defined over the whole window (they condition on later events), so every removal comparison is an **association, not an effect of removing**.
- **Segments:** the Day 4/5 rules (top 10 categories / brands by estimated revenue, 'other', 'unknown' brand; price bands = product-median positive price, quintiles across products). Month = UTC month of the first cart.
- **Statistics:** the Day 5 method (§3b S): user-clustered Poisson bootstrap, B = 1,000, seed 20191001; percentile CIs; Wald tests with bootstrap SE; log-space p-values; BH within each family; meaningful = BH-adjusted p < 0.05 **and** |difference| ≥ 1 pp (F7). Families: removed vs not removed (conversion, either order); removed before any purchase vs not removed (`removal:conversion_ordered`); adjacent cart months; segment vs other segments for abandonment and removal rates.

### Validation (any failure stops `src/abandonment.py`; nothing is published)
51 checks on the full run (46 without the earlier-phase outputs), including:
- **Unit:** the window is 14; one first cart per carted user × product; no pair lost in joins; the first cart is the earliest.
- **Matching:** methods A and B agree; no match at or before the cart; the match is the earliest later valid purchase.
- **Censoring and status:**
  - every classified pair has ≥ 14 days of follow-up, and every pair with less is censored
  - statuses partition the pairs
  - converted delays are within (0, 14 d]
  - abandoned pairs have no purchase within the window
  - bought-after-window pairs are a subset of abandoned
- **Removals:** removals at or after the cart and within the window, eligible pairs only; the first removal is the earliest; the 2×2 table sums to eligible; the temporal-order split (after + same second + before) sums to removed-and-converted and reconciles with `rm_summary`.
- **Additivity:** month and segment tables sum to the summary; leakage tables sum exactly (DECIMAL) to the total; valued + excluded = abandoned.
- **Reconciliation:** Day 4 top-10 category and brand lists; Day 5 products per price band and users with a cart; Day 6.1 first carts and converted-by-data-end (unit B). Each runs whenever those outputs exist.
- **Bootstrap:** the same checks as Day 5 (valid rates, all-ones reproduction, seed reproducibility, no failed replicates, finite CIs within [0, 1], log-space p-values, F7 flag, no p-value shown as zero, point estimates = SQL).

### Day 6 output column dictionary (`reports/day06_abandonment/`)
| File | Content |
|---|---|
| `ab_summary` | `first_carts`, `censored_not_classified`, `eligible`, `converted_within_window`, `abandoned`, `abandoned_but_bought_after_window`, `abandonment_rate_pct`, users, `window_days`, `data_end_utc` |
| `ab_by_month`, `ab_by_price_band`, `ab_by_category`, `ab_by_brand` | The same counts per first-cart month / segment (additive across rows) |
| `ab_conversion_timing` | Delay percentiles (hours) of converting carts; `within_1_hour`, `within_1_day`, `within_7_days` |
| `lk_summary` | `abandoned_pairs`, `valued_pairs`, `leakage_at_cart_price`, `leakage_at_latest_price`, excluded non-valid-price pairs and value, value bought after the window, mean value per pair, converted value (context) |
| `lk_by_*` | Leakage per segment / month, `share_of_leakage_pct` |
| `rm_summary` | Removed × converted 2×2, `removal_rate_pct`, `conversion_if_removed_pct`, `conversion_if_not_removed_pct`, `removed_then_bought_after_removal` |
| `rm_purchase_order` | Removed pairs by order: `bought_after_first_removal`, `bought_same_second_as_first_removal`, `bought_before_first_removal`, `removed_abandoned`, `removed_before_any_purchase`, `conversion_after_removal_pct` (temporally valid) |
| `rm_timing` | Minutes from the first cart to the first removal (percentiles), `same_second_as_cart` |
| `rm_by_*` | Removal rate and conversion-if-removed per segment |
| `rates_with_ci.csv`, `comparisons.csv` | As in Day 5 (§3b column dictionary) |

### D6-6 proposal: engagement-adjusted segment comparison for Day 5 (⏸ **deferred by the user 2026-12-06**: not implemented; the Day 5 engagement caveat stays a documented limitation)
The Day 5 tests compare sessions that *touched* a segment with sessions that didn't. Sessions that touch more products touch more segments, so almost every segment "beats the rest" (Day 5 findings §6). Day 5 outputs stay unchanged; any adjusted comparison would be an **additional** table. Options:
- **E1 (recommended): pair-level funnel.**
  - Unit = user × product first view.
  - Cart rate = share of viewed pairs later carted; purchase rate = share of carted pairs bought (the Day 6 matching rule).
  - Each pair has one segment, so segments partition the data and are compared with the other segments, as on Day 6.
  - No new threshold is needed.
- **E2: session strata.**
  - Keep the session unit, stratify by engagement (distinct products viewed in the session) and report a directly standardised difference.
  - Needs stratum cut-offs chosen from measurements (a new decision).
- **E3: within-session.**
  - Restrict to sessions touching ≥ 2 segments and compare segments within the same session.
  - Cleanest control, but the smallest and least representative sample.

### 1B (price changes) (⏸ **deferred by the user 2026-12-06**: not implemented; a documented limitation)
The step 6.1 measurement M7 defines a change as a day whose median valid price differs from the product's previous priced day, and shows feasibility on a display grid (D = 7 or 14 days; minimum views / purchases 10/1, 50/5, 100/10 on each side). Before 1B can run, the user must choose:
1. **D**, the days before and after each change.
2. **The minimum activity on each side**, below which a change is left out.
3. Optionally, a minimum size of change (|change %|) to ignore rounding-level moves.

The analysis would then be a descriptive before/after conversion comparison (increases vs decreases), with confounders stated (seasonality, the November peak, promotions). It is not a price elasticity.

## 3d. Day 7 cohort retention, repeat purchase and RFM ✅ (approved 2026-12-06, D7-1..D7-5)

Implemented in `sql/12_cohort_retention.sql`–`sql/16_segment_profiles.sql` and `src/retention.py` (pipeline step `retention`).

### Decisions (user, 2026-12-06)
| # | Decision |
|---|---|
| D7-1 | **Customer (buyer)** = user with ≥ 1 valid purchase (price > 0), as Day 4 `buyers`. **Purchase occasion** = purchasing session (A2). **Value** = estimated purchase revenue (A1). |
| D7-2 | **Cohort** = UTC month of the buyer's **first observed** valid purchase, labelled a *first-observed purchase cohort*. The data start on 2019-10-01, so the October cohort also contains customers who bought before October (left-censoring); this is stated, not corrected. |
| D7-3 | **Repeat purchase** = a second purchasing session **strictly after** the first (same-second sessions are not a repeat and are reported). Shown as a **censoring-aware grid** (7 / 14 / 30 / 60 days): for each window only buyers with at least that many days of data after their first purchase are counted. The headline window is chosen at the findings stage. |
| D7-4 | **Tie-safe quintile scores** for Recency and Monetary, in exact integer arithmetic: `score = 1 + min(4, 5 × (rank − 1) ÷ (N − 1))` (integer division), with `rank` = SQL `RANK()` (ties share the lowest rank). **Identical values always get identical scores**; ties can make score groups unequal in size (shown in `rfm_score_bounds`). R: 5 = most recent. M: 5 = highest revenue. **Frequency** = purchasing sessions scored 1, 2, 3, 4+. |
| D7-5 | **Six segments**, rules applied in order (first match wins), so every buyer is in exactly one: **Champions** F ≥ 3, R ≥ 4, M ≥ 4 · **Loyal** F ≥ 3, R ≥ 3 · **Potential Loyal** F = 2, R ≥ 3 · **Recent One-time** F = 1, R ≥ 3 · **At Risk** F ≥ 2, R ≤ 2 · **Lost** F = 1, R ≤ 2. R ≤ 2 (the least recent ~40% of buyers) means "lapsed". |

### Definitions
- **Recency** = whole UTC calendar days from the buyer's last valid purchase to the last day of data (2020-01-31).
- **Frequency** = purchasing sessions within Oct 2019–Jan 2020; **Monetary** = A1 revenue in the same period. Scores are **relative** to this store's buyers in this period.
- **Retention cell** = buyers of cohort *c* with ≥ 1 valid purchase in calendar month *c + k*. Cells after January 2020 are not produced (right-censoring, a triangle).
- **New vs returning buyers per month:** new = month 0 of their cohort; returning = a later month. Active buyers per month equal Day 4 monthly `buyers`.
- **Statistics:** buyers are independent units, so **Wilson** 95% intervals are used (the user-clustered bootstrap of Days 5–6 is for units nested within users). Month-1 retention of adjacent cohorts is compared with two-proportion z-tests, Benjamini–Hochberg within the family, F7 (meaningful = BH-adjusted p < 0.05 and |difference| ≥ 1 pp).

### Validation (any failure stops `src/retention.py`; nothing is published)
41 checks on the full run (36 without the earlier-phase outputs), including:
- **Totals:** one row per buyer; monetary sums to A1 revenue; frequency sums to A2 purchasing sessions; every buyer has ≥ 1 purchasing session.
- **Cohorts:** sizes sum to buyers; month-0 retention = cohort size; retention computed two independent ways (join vs per-user month lists); no cell after the data; active buyers per month = distinct buyers per month.
- **Repeat:** second purchase computed two ways (join + MIN, ASOF); strictly after the first; the earliest later one; censoring-aware grid consistent.
- **Scores and segments:** valid ranges; tie-safe (no value with two scores); monotonic; the SQL scores and segments equal an **independent Python recomputation**; exactly the six approved segments; **segments partition the buyers and their revenue sums exactly to A1**.
- **Profiles:** per-segment buyers, sessions and revenue match; price-band revenue sums exactly to each segment.
- **Reconciliation:** Day 4 buyers, purchasing sessions, estimated revenue and monthly buyers; Day 5 products per price band.
- **Statistics:** Wilson bounds valid; test p-values in log space; F7 flag; no p-value shown as zero.

### Day 7 output column dictionary (`reports/day07_retention/`)
| File | Content |
|---|---|
| `cohort_sizes` | `cohort_month`, `cohort_buyers`, share, `months_observed_after_first` |
| `cohort_retention` | Long format: `cohort_month`, `month_offset`, `calendar_month`, `cohort_buyers`, `retained_buyers`, `retention_pct` |
| `cohort_active_buyers_by_month` | `active_buyers` (= Day 4 monthly buyers), `new_buyers`, `returning_buyers`, `returning_share_pct` |
| `repeat_summary` | Buyers with a purchasing session, with 2+ occasions, repeated by data end, same-second-only, days to second purchase (percentiles; not censoring-adjusted) |
| `repeat_window_grid` | Per window: `eligible_buyers`, `repeated_within`, `repeat_rate_pct`, `censored_not_counted` |
| `rfm_base_summary`, `rfm_frequency_distribution` | Totals and distributions of R, F, M; buyers and revenue by frequency |
| `rfm_score_bounds` | Value range and buyers behind each R / F / M score |
| `rfm_segments` | Per segment: rule, buyers, revenue, shares, revenue per buyer, mean recency and frequency |
| `rfm_rf_grid` | Buyers and revenue by R × F score |
| `segment_profiles`, `segment_price_band_mix`, `segment_top_categories` | Per segment: AOV proxy, purchase rows per session, products, revenue mix by price band, top 3 categories |
| `rates_with_ci.csv`, `comparisons.csv` | Wilson CIs for retention cells and repeat windows; month-1 retention tests |

## 3e. Day 8 purchase-propensity model ✅ (approved 2026-12-06, D8-1..D8-8 + user safeguards)

Implemented in `sql/17_propensity_population.sql`, `sql/18_propensity_features.sql` and `src/propensity.py` (pipeline step `propensity`). Code tested on synthetic data only; real-data results come from the user's run.

### Decisions (user, 2026-12-06)
| # | Decision |
|---|---|
| D8-1 | **Option A: abandoned-cart propensity.** Unit = the Day 6 unit: **first cart per user × product** (D6-1), 14-day window (D6-2), merged duplicate copies are not units (D6-3). |
| D8-2 | **Scoring time s = cart time + 1 hour.** Scored carts = Day 6 eligible carts (complete 14-day follow-up) **not bought by s**. **Positive** = first valid purchase of the same user × product in (cart + 1 h, cart + 14 d]; **negative** = none. Purchases before, or in the same second as, the cart never count. |
| D8-3 | **Chronological split by cart time (UTC), end dates exclusive. No random split.** History only < 2019-10-15 (fills feature windows, never fitted) · **train** 2019-10-15 → 2019-11-17 · gap 2019-11-17 → 2019-12-01 · **validation** 2019-12-01 → 2019-12-18 · gap 2019-12-18 → 2020-01-01 · **test** 2020-01-01 → 2020-01-18 (last carts with complete follow-up). Each set's 14-day outcomes end before the next set starts. |
| D8-4 | **No temporal leakage.** Every event-derived feature uses only events with `event_time <= s`. Category and brand mappings (top 20 by training carts + `other` + `unknown`) and preprocessing (log1p + standard scaling, one-hot with fixed levels) are **fitted on training rows only and frozen**. |
| D8-5 | **Models:** logistic regression (C ∈ {0.01, 0.1, 1}) vs `HistGradientBoostingClassifier` (learning rate 0.1, max leaf nodes {15, 31, 63}, iterations {100, 200, 300}, min samples per leaf 100, fixed seed). **Logistic regression is kept unless boosting improves validation PR-AUC by ≥ 0.01.** |
| D8-6 | **No SMOTE or class weighting**: probabilities keep their meaning. |
| D8-7 | **Calibration and threshold on validation only.** Isotonic calibration is adopted only if it lowers the Brier score when cross-fitted on the two chronological halves of validation; the final calibrator is then fitted on all of validation. Threshold = the F1-maximising value on validation (ties → the highest threshold). **The test set is scored once, at the end**, with the frozen model, calibrator and threshold. |
| D8-8 | **Whole-user Poisson bootstrap** (B = 1,000, seed 20191001) for every test metric, because a user can have several carts. Percentile 95% intervals. |
| Safeguard | **Purchase propensity is not reminder persuadability.** The model estimates who is likely to buy *without* a new intervention. It never shows that high-propensity carts gain most from a reminder (they may buy anyway). Which carts respond to a reminder can only be measured by a randomised test (Day 11 A/B plan). |

### Features (22 raw; window = [s − 14 d, s], both ends inclusive)
| Group | Features |
|---|---|
| Cart | `cart_price` (price ≤ 0 → 0, with flag `cart_price_valid`), category group, brand group, `hour_block` (4-hour UTC block), `weekday` |
| Product (all users) | `prod_views_14d`, `prod_carts_14d`, `prod_purchases_14d` (valid purchases) |
| First hour | `removed_in_hour` (this product removed in [cart, s]), `user_removals_in_hour` |
| Cart's session (up to s) | `sess_views`, `sess_carts`, `sess_distinct_viewed`, `sess_minutes` (0 when the cart has no session) |
| User history | `user_sessions_14d` (sessions started in the window), `user_purchasing_sessions_14d`, `user_bought_14d`, `user_revenue_14d` (A1), `user_carts_14d`, `user_removals_14d`, `days_since_prev_session` (capped at 14) |

### Validation (any failure stops `src/propensity.py`; nothing is published, no model saved)
41 checks on the full run (38 without the Day 6 outputs), including:
- **Population and labels:** the sql/09-based rule equals an independent recomputation (join + MIN, interval arithmetic) for every eligible cart; eligible = scored + bought in the first hour; no scored cart bought in (cart, s]; complete follow-up.
- **Day 6 reconciliation:** eligible first carts; scored = eligible − converted within 1 hour; positives = converted within 14 days − converted within 1 hour (both from this run and from `reports/day06_abandonment/`).
- **Splits:** carts inside their periods; outcomes end before the next set; no pair in two sets; sizes sum.
- **Features:** one row per cart, no missing values, valid ranges; **an independent pandas recomputation of 300 sampled rows** (100 per set) equals the SQL. Tests also prove that **removing every event after s changes no feature**, and that adding future events changes nothing.
- **Model hygiene:** frozen maps and scaling fitted on training rows only; rows used per stage (fit = train; selection, calibration, threshold = validation; test once); logistic regression converged; D8-5 rule applied; calibration rule; threshold checked against scikit-learn's PR curve; vectorised metrics = scikit-learn; finite CIs; deciles sum to test totals.

### Day 8 output column dictionary (`reports/day08_propensity/`)
| File | Content |
|---|---|
| `pm_population`, `pm_split_summary` | Eligible, bought in the first hour, scored carts, later purchases; per set: period, carts, positives, users, outcome end |
| `frozen_maps`, `feature_means` | Category / brand levels fitted on training carts; feature means in train vs validation (drift check) |
| `model_selection` | Every setting with validation PR-AUC, ROC-AUC, Brier; best of each family; the selected model |
| `calibration`, `threshold` | Brier before / after cross-fitted isotonic and the decision; the validation threshold with its precision, recall, F1, flagged share |
| `test_metrics` | Test PR-AUC, base rate, PR-AUC lift, ROC-AUC, Brier, precision, recall, F1, flagged share, each with a whole-user bootstrap CI |
| `test_deciles` | Test carts by score decile: later-purchase rate, mean prediction, lift, cumulative capture, cart value (bought / not bought) |
| `lr_coefficients`, `permutation_importance`, `partial_dependence` | Logistic coefficients and odds ratios; PR-AUC drop when each raw feature is shuffled (validation); mean prediction over a feature grid for the top 3 |

## 3f. Day 9 cart-recovery scenarios and Excel what-if model ✅ (approved 2026-12-08, D9-1..D9-11 with the user's modifications)

Implemented in `sql/19_recovery_base.sql`, `src/recovery.py` (pipeline step `recovery`) and `src/recovery_workbook.py` (builds `excel/recovery_what_if.xlsx`). Code tested on synthetic data only; real-data results come from the user's run.

**Three kinds of figures are kept apart everywhere:** OBSERVED (counts and values from the data, with whole-user bootstrap CIs that cover sampling only) · ASSUMPTION (hypothetical, editable) · DERIVED (arithmetic combining the two). **Recovered revenue is hypothetical, never actual or forecast revenue.** Purchase propensity (Day 8) is never used to claim a reminder effect.

### Decisions (user, 2026-12-08)
| # | Decision |
|---|---|
| D9-1 | A reminder becomes **due at cart + 1 hour** (the Day 8 scoring time), for **Day 6 eligible first carts** (first cart per user × product, complete 14-day follow-up) **not bought by then**. "By" = at or before. |
| D9-2 | Carts whose product was **removed by the due time are excluded** (removal at or before it). |
| D9-3 | **Recovery = incremental purchases among otherwise-abandoned contacted carts.** Contacted carts bought later anyway (within 14 days, no reminder in the data) are reported separately and **never counted as recovered**; they still receive the message and any discount. One rate for every price band; recovered carts valued at cart-time price (an upper bound, as Day 6). |
| D9-4 | Hypothetical recovery rates **1% / 3% / 5%** (conservative / moderate / optimistic); sensitivity grid 0.5%–10%. |
| D9-5 | **Recovered carts are the primary unit** (a cart = one product). **Purchasing-session equivalents** = recovered carts ÷ products per purchasing session (Day 4: valid purchase events ÷ A2 purchasing sessions) are shown separately as a **rough proxy, not orders**: a purchasing session is not a confirmed order. |
| D9-6 | **Message unit.** Primary: **daily bundle**. Switch: **per cart**. Rules below; the SQL message count and every scenario use the same definition. |
| D9-7 | Cost per message **0.01**, discount **0%**, gross margin **30%**: **illustrative assumptions**, labelled hypothetical, editable in Excel; sensitivity grids rate × cost, rate × discount, rate × margin. |
| D9-8 | Observed window only (carts 1 Oct 2019 – 17 Jan 2020); **no annualising**. |
| D9-9 | Day 8 test deciles appear as a **test-period illustration only** (sheet `Targeting_Illustration`); they feed no scenario. |
| D9-10 | Power BI exports on Day 10. |
| D9-11 | The workbook is committed (aggregates only; no row-level data). |

### D9-6 operational logic: one reminder per user per UTC day
1. Each eligible first cart has its own **due time = cart + 1 h**. It is a **candidate** if, at its due time, it was neither bought (valid purchase of the same user × product) nor removed. This keeps the 1-hour eligibility rule per cart.
2. **Grouping:** a user's candidates are grouped by the **UTC calendar day of their due time** (not of the cart time: a cart at 23:30 is due at 00:30 the next day and joins that day's message).
3. **One message per group, sent at the group's latest due time.** Every listed cart is therefore at least 1 hour old; the newest exactly 1 hour; earlier carts wait up to < 24 h (reported in `rc_bundle_profile`).
4. **Content re-check at send:** a candidate bought or removed between its own due time and the send time (at or before the send) is dropped from the message; its outcome is already known. The latest-due candidate cannot be dropped, so every message lists ≥ 1 cart.
5. **Message count** = number of (user, due day) groups. For segment tables each listed cart carries 1/k of its message (k = carts listed), so shares add up to whole messages. Shares are stored as exact decimals (1/k to 18 places; the last listed cart takes the exact remainder), so every message sums to exactly 1 and segment sums equal the total exactly at any scale.
6. **Per cart (switch):** every candidate gets its own message at its due time; messages = candidates.

### Scenario formulas (identical in Python and Excel)
Observed bases of a policy (or band): A = abandoned contacted carts, O = contacted carts bought later anyway, V = value of A at cart price, VO = value of O, M = messages. Assumptions: r = recovery rate, c = cost per message, d = discount rate, m = gross margin.

| Output | Formula |
|---|---|
| Recovered carts (primary) | r × A |
| Purchasing-session equivalent (proxy) | r × A ÷ products per purchasing session |
| Recovered revenue (hypothetical) | r × V |
| Implied uplift on carts bought anyway (plausibility) | r × A ÷ O |
| Share of total estimated revenue (plausibility) | r × V ÷ A1 revenue (Oct–Jan) |
| Message cost / discount cost / total cost | c × M / d × (VO + r × V) / sum |
| Gross margin on recovered / net contribution | m × r × V / m × r × V − total cost |
| Return on cost / cost per recovered cart | net ÷ total cost / total cost ÷ (r × A) |
| Break-even recovery rate | (c × M + d × VO) ÷ ((m − d) × V), when m > d |

CIs: whole-user Poisson bootstrap (B = 1,000, seed 20191001) of the observed bases, computed in float64 (money totals of ~10^7 with cents exceed float32 precision; the first batch of replicates is checked against an exact integer-cents recomputation); scenario CIs at the default assumptions are percentiles of the same replicates and cover **sampling only**, never the assumptions.

### Validation (any failure stops `src/recovery.py`; no CSV and no workbook is published)
- **SQL (sql/19):** parameters (1 h, 14 d); partition eligible = bought in the first hour + removed in it + candidates; per cart: contacted = candidates = messages; bundle: listed = candidates − dropped, message shares = message count, every bundle message's shares sum to exactly 1 and segment sums equal the policy totals (exact decimal check), every message lists ≥ 1 cart, send = last due time of the day, every listed cart ≥ 1 h old and waits < 24 h, no listed cart bought or removed by send; **send times and listed flags recomputed independently** (group then join, timestamps); contacted = bought later + abandoned; base table sums to totals; bundle ≤ per cart; **the 1-hour partition recomputed from the events** independently of sql/09.
- **Reconciliation:** Day 6 of this run (eligible, conversions within 1 hour, abandoned, converted − within 1 hour, value at risk in cents, by band and month); published Day 6 (`reports/day06_abandonment/`), Day 8 (`pm_population`: scored = candidates + removed in the hour; bought later) and Day 4 (`kpi_overview`: valid purchases, purchasing sessions, revenue).
- **Derived:** totals = sum over bands (independent aggregation path); net = 0 at the break-even rate; caps; monotonicity; recovery applied to abandoned carts only; bootstrap (weights = 1 reproduce totals to 1e-12, fixed-seed reproducibility, the first replicate batch equals an exact integer-cents recomputation to within half a cent, finite CIs, point estimates = SQL).
- **Workbook:** lint (no hard-coded numbers in formulas except 0 and 1, every defined name resolves, every input used, no error values or absolute paths, HYPOTHETICAL banner on every model sheet, inputs unlocked and data sheets protected). When LibreOffice is installed, the workbook is **recalculated headless for both policies**: no error values, the Checks sheet reads ALL CHECKS PASS, every scenario output equals Python. Without LibreOffice the recalculation is reported as skipped; open the workbook in Excel and check the Checks sheet.
- The workbook's own **Checks** sheet repeats the internal identities and the Day 6 reconciliation (always on) and compares every scenario, band and grid cell with Python's value at the default inputs (marked SKIPPED once an input is changed).

### Day 9 output column dictionary (`reports/day09_recovery/`)
| File | Content |
|---|---|
| `rc_population` | Eligible → bought in the first hour / removed in it (bought later, abandoned, value) → candidates → bundle drops, listed carts, messages, users |
| `rc_totals`, `rc_base` | Observed bases per policy (contacted, bought later anyway, abandoned, abandoned with a valid price, values, messages, users); the same by cart month × price band |
| `rc_bundle_profile`, `rc_reference` | Carts per message and waits; products per purchasing session, A1 revenue, eligible cart dates, window, Day 6 totals of this run |
| `assumptions` | Every hypothetical input and grid axis, labelled |
| `scenarios`, `scenarios_by_band` | Every output above per policy × scenario (× price band) at the default assumptions |
| `sens_rate_x_cost`, `sens_rate_x_discount`, `sens_rate_x_margin` | Net contribution and break-even rate over each grid, both policies |
| `base_ci`, `scenario_ci` | Bootstrap 95% CIs of the bases (all bands and per band) and of recovered carts / revenue, total cost and net contribution |

## 3g. Day 10 Power BI dashboard ✅ (plan approved 2026-12-08, P1–P8 + four corrections)

Implemented in `src/powerbi_export.py` (pipeline step `powerbi`). It writes `powerbi/data/` (the tables Power BI imports) and `powerbi/model/` (generated Power Query and DAX). The build and validation guide is `docs/powerbi_guide.md`.

**No new metric.** The export reads only the published CSVs of Days 4–9 (never raw data, Parquet or DuckDB). It copies values as text and turns `_pct` columns into fractions by an exact decimal shift. DAX only adds up additive columns and divides sums of numerators by sums of denominators. The recovery measures are the §3f formulas, unchanged.

### Decisions (user, 2026-12-08)
| # | Decision |
|---|---|
| P1 | 5 analytical pages (Executive overview, Conversion funnel, Cart abandonment, Customer analytics, Recovery opportunities) plus an **About & Checks** page. |
| P2 | Python export module + pipeline step `powerbi`; Power Query only loads typed files. |
| P3 | Claude may run the export on the published aggregate CSVs (no raw data, no Parquet). |
| P4 | Interactive recovery inputs (rate, cost per message, discount, margin, message policy) alongside the static table of the three published scenarios with their CIs. |
| P5 | The `.pbix` is committed. |
| P6 | Data loads from GitHub raw URLs pinned to a commit (`DataRoot` parameter, documented refresh). |
| P7 | The Day 8 propensity deciles appear as an **illustration** only; propensity ≠ reminder persuadability. |
| P8 | Currency labelled "as in source data" until the Kaggle page confirms it. |
| C1 | The label is **"Purchasing sessions"**, not "order proxy". Every page that shows them explains that purchasing sessions are not orders. |
| C2 | A1 is labelled **"Observed revenue"** on the dashboard (definition unchanged: positive purchase prices, one unit per purchase row). |
| C3 | Periods are kept apart: dataset **1 Oct 2019 – 31 Jan 2020**; abandonment and recovery analysis **first carts 1 Oct 2019 – 17 Jan 2020**, each followed for 14 days. |
| C4 | The propensity illustration never implies that high-propensity carts or customers are persuadable by a reminder. |

### Measure rules
- **Distinct counts (visitors, buyers) are never summed across months.** With all months: the published total. With one month: that month. Otherwise: BLANK.
- **Monthly session conversion uses Day 5's monthly table**, where sessions and purchasing sessions are both counted by the session's first-event month.
- **Abandonment:** a band *or* a month selects the matching published table; both at once give BLANK, because no band × month table exists. Removal rate is published by band only.
- **Recovery:** needs exactly one message policy; BLANK with a month filter, because scenarios were published overall and by band only. Inputs are single-select over the Day 9 grid values. Defaults: cost 0.01, discount 0%, margin 30%, and rate 1% (conservative). CIs are shown only at the three published scenarios.
- **Reconciliation:** 96 checks in `powerbi/data/pbi_checks.csv`. Each check is a DAX measure under fixed filters, compared with the value in the source CSV. The tolerance is a relative 1e-9; when the source column is rounded, it is half a unit of its last decimal. A Python mirror of every measure must pass them all before the export publishes, and Power BI must show "96 of 96" before any screenshot or publication.

### Validation (any failure stops `src/powerbi_export.py`; nothing is published)
57 checks:
- dimensions complete
- every copied value equals its source (text-identical, or an exact decimal shift)
- every fact key exists in its dimension
- additive facts add up to the Day 4, 6, 7, 8 and 9 totals (exact decimals)
- the §3f formulas re-run from the exported base reproduce every published scenario, band row and sensitivity cell
- the Python mirror passes all 96 reconciliation checks
- generated DAX references resolve
- one typed query per table
- headline kinds and periods valid
- no label says order, orders, AOV or estimated revenue
- no absolute paths or e-mail addresses

### Generated Power BI project (2026-12-08)
`src/powerbi_project.py` writes the dashboard as a Power BI Project (`powerbi/ecommerce_funnel_retention.pbip`: TMDL model + PBIR report) from the validated export only; no manual model building. It adds **no metric**. Nine **display measures** were added to the export (134 measures in total): six "… CI label" / subtitle measures that format existing measures as text for card subtitles, `Recovered carts subtitle` ("≈ N purchasing sessions (rough proxy, not orders)"), and `Sensitivity cell colour` (red < 0, grey = 0, blue > 0). Four measures were rewritten from `NOT x` to `NOT ( x )` (same logic). On 2026-12-11 the check measure `[Check actual]` was split into a short dispatcher plus five hidden `Check actual part 1`–`5` measures (139 measures in total) because Power BI Desktop compiled only the first 8,192 characters of the original 11,045-character expression; each check evaluates the same measure under the same filters as before, and every measure expression is now limited to 4,000 characters. Every check still passes: export 57/57, Python mirror 96/96. The generator's own validations (labels, periods, hypothetical visuals on page 5 only, propensity wording, no figure typed by hand, pinned `DataRoot`) must all pass before it writes anything. `powerbi/tools/run_checks.ps1` runs the 96 reconciliation checks and the model inventory in Power BI Desktop (read-only).

## 4. Cart abandonment window ✅ decided 2026-12-06: W2 with N = 14 days, unit = first cart (§3c)

*Kept for the record: the options as presented on 2026-11-18.*

**Why a choice is needed.** The audit (C11) shows carts carry over between sessions:
- 18.6% of purchasing sessions contain no cart event.
- 50.6% of purchased session–product pairs were never carted **in that session**.

So "cart without purchase in the same session" will overstate abandonment by an amount we haven't measured yet.

| Option | Definition | Strengths | Weaknesses |
|---|---|---|---|
| **W1. Session** | Session with ≥ 1 cart and no valid purchase in that session | Simple, common in web analytics, needs no window | Counts carts bought in a later session as abandoned (overstates; size unknown) |
| **W2. User × product, fixed window N days** | A cart of product P by user U is abandoned if U doesn't buy P within N days of the cart event. Only carts with a full N-day follow-up before 2020-01-31 23:59:59 UTC are counted. | Follows the cart across sessions; deals with the end of the data honestly | N must be chosen; the last N days of carts are left out of the rate |
| **W3. User × product, to end of data** | Abandoned if U never buys P by 2020-01-31 | No window to choose | Late-January carts look abandoned (end-of-data bias); periods aren't comparable |
| **W4. User, fixed window N days** | User with ≥ 1 cart and no valid purchase of any product within N days | User-level view, useful for retargeting | Ignores which product was abandoned |

**How N would be chosen (if W2/W4), based on evidence rather than picked:**
1. Measure, on the clean data, the delay from each cart event to the same user's first valid purchase of that product, among carts that do convert.
2. Show its distribution (median, p75, p90, p95) and the conversion rate within 1, 3, 7, 14 and 30 days.
3. Pick N where further days add few conversions (e.g. the smallest N covering ≥ 90–95% of the conversions observed within 30 days). Report results for other N values too, as a sensitivity check.

**Also open for Day 6:** whether cart-leakage **value** multiplies by `event_copies` on cart/remove events. That depends on whether same-second copies are per-unit logging or double-fires. A targeted check compares the number of identical remove rows with the number of earlier cart events in the session.

**Suggested next step:** run the delay measurement (read-only) at the start of Day 6, present the figures, and decide then. No abandonment metric is calculated before that decision.

---

## Change log
| Date | Change |
|---|---|
| 2026-12-11 | `[Check actual]` split into a dispatcher + 5 hidden part measures (139 measures) after Desktop truncated the 11,045-character expression at 8,192 characters; check branches, filters and expected values unchanged; export 57/57, mirror 96/96, project 29/29. No metric definition changed. |
| 2026-12-08 | Day 10 dashboard generated as a Power BI Project (`src/powerbi_project.py`); 9 display-only measures added (134 in total), 4 `NOT` expressions rewritten in the parenthesised form with identical logic; export 57/57, mirror 96/96. No metric definition changed. |
| 2026-12-08 | Day 10 Power BI plan approved (P1–P8) with four corrections (labels "Purchasing sessions" and "Observed revenue"; dataset vs recovery periods; propensity illustration wording). §3g added. No metric definition changed. |
| 2026-12-08 | Day 9 decisions D9-1..D9-11 approved with modifications (D9-5: recovered carts primary, purchasing-session equivalents a rough proxy, never orders; D9-6: one reminder per user per UTC due day, sent at the day's last due time, content re-checked at send). §3f added. |
| 2026-12-06 | Day 8 decisions D8-1..D8-8 and the user's safeguards approved; §3e added (abandoned-cart propensity scored 1 hour after carting, chronological split with gaps, point-in-time features, LR vs boosting with the 0.01 PR-AUC rule, validation-only calibration and threshold, single test evaluation, whole-user bootstrap). |
| 2026-12-06 | Day 7 decisions D7-1..D7-5 approved; §3d added (first-observed purchase cohorts, censoring-aware repeat grid, tie-safe RFM scores, six segments). 1B and E1 formally deferred (documented limitations). |
| 2026-12-06 | Real-data review: `conversion_if_removed` mixes purchase-before and purchase-after removal. Added `rm_purchase_order`, `conversion_after_removal` (bootstrap CI) and the family `removal:conversion_ordered`; 51 validations. Existing outputs unchanged (byte-identical on the full-scale synthetic set). |
| 2026-12-06 | Day 6 decisions D6-1..D6-6 approved; §3c added (abandonment, leakage, removals). §4 resolved: W2, N = 14 days, first cart per user × product, censored carts never abandoned. D6-6 proposal (E1–E3) and 1B pending decisions recorded. |
| 2026-11-16 | Approved: UTC; order proxy; estimated revenue |
| 2026-11-27 | Day 5 audit: "strict" funnel renamed **nested (presence-based)**, still primary, values unchanged. **Chronological session funnel** added alongside. Diagnostic relabelled **first-occurrence order** + chronological-path count. p-values in **log space** (log10 columns); display "<0.0001"; underflow documented. |
| 2026-11-27 | Day 5 funnel method finalised (§3b): N1–N7, R (ordered primary), S (clustered bootstrap; F6 superseded), F4 corrected (product medians → quintiles across products), recovery identity and monthly incoming/outgoing reconciliation, bootstrap checks without the inside-interval requirement. |
| 2026-11-24 | Day 4 audit follow-ups: column dictionary (§3a); duplicate-copies clarification; monthly AOV limitation; R1 `products_sold` → `distinct_products_purchased`; R2 `share_of_known_brand_revenue_pct`; R3 `dup_purchase_copies_all`. No change to revenue, purchasing-session or conversion calculations. |
| 2026-11-24 | Day 4 metrics approved (D1–D4). Session month attribution (first event) approved. Day 5 funnel decisions F1–F7 approved (F7: 1 pp + significant after correction). |
| 2026-11-18 | A1 (merged purchases counted once) and A2 (purchasing sessions, keyed, valid purchases only) approved. Cleaning conventions C1–C12 approved. Abandonment window left pending with options W1–W4. |
