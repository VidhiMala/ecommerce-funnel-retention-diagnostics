# Day 5 Findings: Conversion Funnel

**Source:** `reports/day05_funnel_report.md` and `reports/day05_funnel/*.csv` (commit `0f8642e`; 63/63 validations passed on the real data). Definitions: `docs/metric_definitions.md` §3b.

**Labels:**
- **[O]** observed: copied from the report
- **[D]** derived: simple arithmetic on report figures
- **[I]** interpretation: a reading of the numbers, **not** a proven cause

No causes are claimed for any pattern (project rule D4). All times UTC. Uncertainty comes from the user-clustered bootstrap (B = 1,000). "Meaningful" = Benjamini–Hochberg-significant **and** |difference| ≥ 1 percentage point (F7).

---

## 1. Headline conversion
- **Sessions** [O]: 126,503 of 3,614,959 sessions contain a valid purchase: **3.4994%** (95% CI 3.4485–3.5475%), identical to Day 4.
- **Users** [O]: 92,652 of 1,341,499 visitors bought: **6.9066%** (95% CI 6.8666–6.9501%).
- **Clustering matters at session level, not at user level** [O]. Design effects: 6.88 for session conversion and **33.26 for session view → cart**, against about 1 for user-level rates. Treating sessions as independent would have produced intervals several times too narrow.
- **Robust to unusual sessions** [O/D]. Leaving out sessions over 24 h, or the top 0.1% of sessions by event count (threshold 140 events), changes session conversion by at most **0.04 percentage points** (3.4994% → 3.4596% / 3.4605%).

## 2. Where sessions drop out
**Nested (presence-based) funnel** [O], the primary view:

| Step | Sessions | Conversion | Drop-off |
|---|---|---|---|
| view | 3,411,359 | | |
| view + cart | 642,898 | **18.85%** | 81.15% |
| view + cart + valid purchase | 86,873 | **13.51%** | 86.49% |

- The **largest loss in absolute numbers is view → cart**: 2,768,461 sessions view but never cart, against 556,025 that cart but don't buy [D]. **In percentage terms, cart → purchase has the higher drop-off** (86.49% vs 81.15%) [O].
- **Most sessions are very short** [D]. **63.40%** of sessions have a single event, and **76.36%** view without carting or buying [O].
- **The chronological funnel (alongside) is close to the nested one** [O]: 3,411,359 → 591,848 → 82,330 (17.35%, then 13.91%).
- **Order** [O]. Of the 86,873 nested converters:
  - **82,330 (94.77%) contain a genuine view → cart → purchase sequence**
  - only 58,158 (66.95%) are in strict first-occurrence order
  - 28,222 have their first cart before their first view; 660 have their first purchase before their first cart

  [I] So most nested converters did follow the funnel sequence; first-occurrence order understates this.

## 3. Purchases that bypass the funnel within a session
- **31.33% of purchasing sessions (39,630) fall outside the nested funnel** [O/D]: 18.60% have no cart event in the session and 25.04% no view.
- **The breakdown by path adds up exactly** [D]: 86,873 + 7,948 + 16,097 + 15,585 = 126,503.
- **Not explained by the data starting on Oct 1** [O]. Sessions that began on the first day show **lower** bypass shares than later days (purchase without cart 15.86% vs 18.63%; cart without view 12.84% vs 19.75%).
- [I] Two readings are consistent with this, and the data can't tell them apart:
  - carts carried over from earlier sessions
  - stages not logged within a session (Day 2 audit DQ-07)

## 4. Session vs user conversion, and cross-session buying
- **Users convert their carts far more often than sessions do** [O]. User cart → purchase (nested) is **28.81%**, against 13.51% at session level.
- **Carting users and their outcomes** [O/D] (337,551 users with a cart in a session):

| Group | Users | Share of carting users |
|---|---|---|
| Bought in the same session as a cart (within-session) | 78,381 | 23.22% |
| Bought in a later session (**ordered recovery**, primary) | 57,454 | **17.02%** |
| Bought in a different session, at any time (unordered) | 61,408 | 18.19% |
| Any purchase at all (**carting buyers**) | 91,808 | **27.20%** [D] |

- **Identity check** [O]: 91,808 = 78,381 + 61,408 − 47,981 (users in both groups).
- **Only via a different session** [D]: 13,427 carting buyers bought only in sessions without a cart, never in a cart session. 30,400 bought only within a cart session.
- [I] A session-level abandonment measure would count many eventual buyers as "abandoned". This supports defining Day 6 abandonment at user level with a measured window (W2 / W4).
- **Lower bound** [O]: recovery is a lower bound, because data ends on 2020-01-31.

## 5. Monthly pattern (observed only; no cause assumed)
- **User conversion** [O]:
  - October 6.45% → **November 8.56%** (+2.12 pp, **meaningful**)
  - November → December 6.92% (−1.64 pp, **meaningful**)
  - January 6.88% (−0.04 pp, not significant)
- **Session conversion** [O]: 3.40% → 3.85% → 3.42% → 3.32%. Every month-to-month change is BH-significant but **below 1 pp, so not meaningful** under F7.
- [I] The November rise in user conversion falls in the same month as Day 4's observed traffic peak (Nov 21–28). This is a coincidence in time only; no cause is claimed.

## 6. Price bands, brands and categories
**Price bands** [O]. Boundaries are product median prices of 2.29 / 3.97 / 5.56 / 9.51; 769 products have no positive price and aren't banded.

| | Band 1 (cheapest) | Band 2 | Band 3 | Band 4 | Band 5 (most expensive) |
|---|---|---|---|---|---|
| Cart rate | **36.40%** | 31.03% | 30.06% | 28.20% | **17.97%** |
| Purchase rate | **8.63%** | 7.13% | 7.25% | 6.97% | **4.94%** |

[I] Within the price bands, conversion is highest for the cheapest products and lowest for the most expensive. This is descriptive only: price is mixed up with category and brand.

**Ranking within each group** [O] (sessions that touched the segment):
- **Categories:** purchase rates range from 13.05% (`…456287`) to 2.22% (`…255120`) among the top 10.
- **Brands:** 10.07% (uno) and 9.99% (irisk) at the top, 2.19% (strong) at the bottom.

### ⚠️ Limitation: segment vs "rest" mostly reflects session engagement
- [D] **All 5 price bands, 11 of 12 brands and 9 of 11 categories have a higher purchase rate than their "rest"** (e.g. category "other" 4.17% vs 0.77%). All segments can't truly convert better than all others.
- [I] Under the approved design (F3), "rest" means sessions that **did not touch** the segment. Those are dominated by short sessions (63% of all sessions have a single event). Sessions that touch any given segment are, on average, longer and more engaged.
- So the **55 "meaningful" segment-vs-rest differences (of 62 tests)** mainly reflect **engagement, not segment performance**. They are **not** evidence that a segment outperforms the others.
- **Within-group comparisons** (segment against segment, as in the tables above) are the safer reading.
- **Recommendation** (needs your decision; nothing changed): add a comparison that removes the engagement effect, e.g. each segment against the average of the other segments **among sessions that touched 2+ segments**, or a model adjusting for session length. The approved segment-vs-rest tests would be kept as they are.

## 7. Supporting facts for Day 6
- **38.85%** of cart sessions also contain a remove-from-cart event (310,954 of 800,307) [O/D].
- 157,409 cart sessions (19.67%) have no view in the session [O/D].

---

## Summary
1. **Session conversion is 3.50%; user conversion 6.91%.** Session-level uncertainty is strongly clustered by user.
2. **The biggest loss in volume is view → cart** (2.77M sessions). The steepest percentage drop is cart → purchase (86.5%).
3. **94.8% of funnel converters follow a real view → cart → purchase sequence.** Even so, **31.3% of purchasing sessions skip a stage** within the session.
4. **Carts convert across sessions:** 17.0% of carting users buy in a later session. User-level cart conversion (28.8%) is double the session level (13.5%).
5. **User conversion rose meaningfully in November (+2.1 pp) and fell back in December** (observed only).
6. **Cheaper products show higher cart and purchase rates** (descriptive).
7. **Segment-vs-rest tests mostly measure engagement**; an alternative comparison is recommended for approval.
