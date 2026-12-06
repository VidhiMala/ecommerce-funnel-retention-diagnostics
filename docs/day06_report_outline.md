# Day 6 Report Design: Cart Abandonment, Revenue Leakage, Removals and Pricing

**Status:** design only (agreed scope, 2026-12-06). **No numbers, thresholds or definitions are fixed here.**
- Every threshold (abandonment unit, window, copy handling, valuation price, 1A / 1B) is decided by the user from the step 6.1 measurements (`reports/day06_measurements_report.md`).
- Every figure in the final report comes from the real-data run of SQL 09–11.

**User requirement (2026-12-06):** the final report must give **actionable business interpretation**, not only statistics. It must explain the commercial implications of abandonment, pricing and product removals, while keeping the project rules:
- observed vs interpretation labelled
- no causes claimed without evidence
- uncertainty shown (user-clustered bootstrap)
- limitations stated

---

## Planned structure of `reports/day06_abandonment_report.md`

### 1. Executive summary (one screen)
- Three to five findings, each written as *what we saw → what it means commercially → what to do or test next*.
- Each finding carries its number, its 95% CI, and an evidence label (observed / interpretation).
- One line on the size of the opportunity, with its stated assumptions (leakage is an **upper bound on value at risk**, not recoverable revenue).

### 2. Cart abandonment: how big, and where
- The abandonment rate under the approved unit and window (D6-1 / D6-2), with the censored carts reported separately.
- The same rate by month, price band, category and brand. Segments are compared with each other, given the engagement limitation found on Day 5.
- **Business interpretation:**
  - which carts are *truly* lost vs merely *slow* (bought later; Day 5 recovery)
  - what that implies for timing reminders: the measured delay distribution shows when buying usually happens and when it stops
  - where abandonment concentrates (segments worth attention first)

### 3. Revenue leakage: what is at stake
- Value of abandoned carts, using the approved copy rule (D6-3) and valuation price (D6-4). Shown as a range under the alternatives where the user asks.
- Split by segment and by month. The concentration of value (how much of the leakage a few segments carry) is shown for prioritisation.
- **Business interpretation:**
  - leakage is value **at risk**, not value recoverable
  - a recovery estimate needs an assumed recovery rate: that belongs to the Day 9 Excel what-if model and the Day 11 A/B test plan, not here
  - which segments combine high leakage with low conversion (candidates for intervention)

### 4. Product removals (upgrade 1A, if chosen)
- How often carted products are removed, how fast, and what happens next: bought later, bought something else, or left.
- Removal rates by price band, category and brand.
- **Business interpretation:** removal as a signal (price hesitation, comparison shopping, basket editing), with the data's limits stated. Removal timing tells you when an intervention could reach the shopper before the item leaves the cart.

### 5. Pricing (upgrade 1B, if chosen)
- Conversion around price changes with enough activity on both sides (the minimum chosen from M7), increases vs decreases. A descriptive before/after, with the confounders stated (seasonality, promotion mix, the November peak).
- **Business interpretation:** where price movement and conversion move together, framed as hypotheses for a controlled test (Day 11 A/B plan), **not** as an estimated price elasticity.

### 6. Recommendations and what to test
- A short, prioritised list. Each item names: the action, the segment, the metric to move, the evidence behind it, and how to test it (link to the Day 11 A/B plan).
- Explicitly separates *ready to act on* from *needs a test first*.

### 7. Limitations
- No order ID or quantity.
- Abandonment is at product × user level, without cross-device identity.
- Data ends 2020-01-31 (censoring).
- Store-specific data from 2019–2020.
- Interpretation labels stated: no causal claims.

### 8. Validations
- The full table of validation results (the run stops on any failure, as on Days 3–5).
