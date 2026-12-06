"""
propensity.py - Day 8: purchase propensity of carts still unbought one hour after carting (SQL 17-18).

Approved decisions (2026-12-06; docs/metric_definitions.md §3e):
  D8-1 unit = the Day 6 first cart per user x product; 14-day window; carts without complete follow-up excluded
  D8-2 scored exactly 1 hour after the cart; only carts not bought by then
  D8-3 chronological split: train 2019-10-15..11-16, validation 12-01..12-17, test 2020-01-01..01-17, with gaps
       so that each set's outcomes end before the next set starts. No random split anywhere.
  D8-4 point-in-time features (event_time <= scoring time), fixed 14-day history windows; top-20 categories
       and brands and all preprocessing fitted on TRAINING rows only, then frozen
  D8-5 logistic regression vs HistGradientBoostingClassifier; logistic regression is kept unless boosting
       improves validation PR-AUC by >= 0.01
  D8-6 no resampling (no SMOTE) and no class weights: probabilities keep their meaning
  D8-7 isotonic calibration and the F1-maximising threshold are chosen on VALIDATION data only; the test set
       is evaluated ONCE, by the selected model only; whole-user bootstrap CIs (users repeat across sets)
  D8-8 interpretability: logistic coefficients, permutation importance and partial dependence (validation)
Purchase propensity is NOT reminder persuadability: a high-propensity cart may be bought anyway. Uplift needs
an experiment (Day 11 A/B plan). Nothing here claims an effect of reminders.

Outputs (only if every validation passes): reports/day08_propensity/*.csv, reports/day08_propensity_report.md
and the fitted model in data/interim/propensity_model.pkl (git-ignored). Reads data/processed/events_clean only.

Usage:   python -m src.propensity          (or: python -m src.pipeline --steps verify,propensity)
"""
from __future__ import annotations

import argparse
import pickle
import re
import sys
import time
import warnings
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.exceptions import ConvergenceWarning
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, precision_recall_curve, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler

from src import config, stats
from src.audit_raw import _display_path, df_to_markdown
from src.clean import OUTPUT_NAME, Check, _ordered, _tidy
from src.day06_measure import connect
from src.kpis import SQL_DIR, parse_named_queries, run_sql_files

SQL_FILES = ["09_cart_abandonment.sql", "17_propensity_population.sql", "18_propensity_features.sql"]
PUBLIC_SQL = ["pm_population", "pm_split_summary"]
SPLITS = ["train", "validation", "test"]

# --- model inputs (D8-4): 22 raw features -----------------------------------------------------------------
LOG_FEATURES = ["cart_price", "prod_views_14d", "prod_carts_14d", "prod_purchases_14d", "user_removals_in_hour",
                "sess_views", "sess_carts", "sess_distinct_viewed", "sess_minutes", "user_sessions_14d",
                "user_purchasing_sessions_14d", "user_revenue_14d", "user_carts_14d", "user_removals_14d",
                "days_since_prev_session"]                    # log1p, then standardised (fitted on train)
BINARY_FEATURES = ["cart_price_valid", "removed_in_hour", "user_bought_14d"]   # 0/1, passed through
CATEGORICAL = ["category_group", "brand_group", "hour_block", "weekday"]      # one-hot, fixed level lists
RAW_FEATURES = LOG_FEATURES + BINARY_FEATURES + CATEGORICAL
EVENT_FEATURES = [f for f in LOG_FEATURES + BINARY_FEATURES if f not in ("cart_price", "cart_price_valid")]
HOUR_BLOCKS = ["00-03", "04-07", "08-11", "12-15", "16-19", "20-23"]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
TOP_K = 20                                                    # D8-4: top-20 categories and brands (train)

# --- models (D8-5) ----------------------------------------------------------------------------------------
LR_C = (0.01, 0.1, 1.0)
LR_MAX_ITER = 2000
HGB_LEARNING_RATES = (0.1,)
HGB_LEAVES = (15, 31, 63)
HGB_CHECKPOINTS = (100, 200, 300)                             # boosting iterations evaluated on validation
HGB_MIN_LEAF = 100
GB_MARGIN = 0.01                                              # D8-5: boosting must win by >= 0.01 PR-AUC
LR_NAME, GB_NAME = "logistic regression", "gradient boosting"

# --- interpretation and checks ----------------------------------------------------------------------------
PERM_REPEATS = 5
PERM_MAX_ROWS = 50_000
PD_TOP = 3
PD_MAX_ROWS = 20_000
VERIFY_PER_SPLIT = 100                                        # rows per set recomputed independently in pandas
SEED = stats.DEFAULT_SEED


def _one(con, sql):
    return con.execute(sql).fetchone()[0]


# tables the validations read after the SQL has run (all public q_<name> tables are always kept)
KEEP_INTERNAL = {"_ab_params", "_pm_params", "_pm_population", "_pm_label_check", "_pm_carts", "_pm_features"}


def run_sql_freeing(con, sql_dir: Path, files: list[str], keep: set[str] = KEEP_INTERNAL) -> list[str]:
    """Same as kpis.run_sql_files, but each internal table (name starting with '_') is dropped right after the
    last query that reads it, unless the validations need it. Results are identical; peak memory is lower."""
    queries = [(n, q) for f in files for n, q in parse_named_queries((sql_dir / f).read_text(encoding="utf-8"))]
    names = [n for n, _ in queries]
    if len(set(names)) != len(names):
        raise ValueError("duplicate query names")
    last_use = {n: max([i for i, (_, q) in enumerate(queries) if re.search(rf"\bq_{re.escape(n)}\b", q)], default=-1)
                for n in names}
    for i, (name, q) in enumerate(queries):
        con.execute(f"CREATE OR REPLACE TEMP TABLE q_{name} AS {q}")
        for n in names[: i + 1]:
            if n.startswith("_") and n not in keep and last_use[n] <= i:
                con.execute(f"DROP TABLE IF EXISTS q_{n}")
    return names


# =========================================================================== SQL-level validation

def validate_sql(con, dirs: dict[str, Path | None]) -> list[Check]:
    checks: list[Check] = []
    add = lambda n, e, a: checks.append(Check(n, e, a))  # noqa: E731
    pop = con.execute("SELECT * FROM q_pm_population").df().iloc[0]

    # population and label (D8-1, D8-2)
    add("population: sql/09-based rule = independent recomputation (every eligible cart: scored flag and label)", 0, _one(con, """
        SELECT COUNT(*) FROM q__pm_population a FULL JOIN q__pm_label_check b USING (user_id, product_id)
        WHERE a.user_id IS NULL OR b.user_id IS NULL OR a.cart_utc <> b.cart_utc
           OR a.bought_by_score <> b.bought_by_score OR (NOT a.bought_by_score AND a.label <> b.label)"""))
    add("population: eligible = scored + bought within the first hour", int(pop.eligible_first_carts),
        int(pop.scored_carts + pop.bought_within_first_hour))
    add("population: eligible first carts = this run's Day 6 eligible carts", _one(con, "SELECT eligible FROM q_ab_summary"),
        int(pop.eligible_first_carts))
    add("population: bought within the first hour = this run's Day 6 conversions within 1 hour",
        int(_one(con, "SELECT COALESCE(MAX(within_1_hour), 0) FROM q_ab_conversion_timing")), int(pop.bought_within_first_hour))
    add("labels: positives = Day 6 conversions within 14 days - conversions within 1 hour",
        int(_one(con, "SELECT converted_within_window FROM q_ab_summary")
            - _one(con, "SELECT COALESCE(MAX(within_1_hour), 0) FROM q_ab_conversion_timing")), int(pop.bought_later_within_window))
    add("population: no scored cart has a valid purchase of the pair in (cart, cart + 1 h]", 0, _one(con, """
        SELECT COUNT(*) FROM q__pm_population p JOIN events e
          ON e.event_type = 'purchase' AND e.is_valid_price AND e.user_id = p.user_id AND e.product_id = p.product_id
         AND e.event_time > p.cart_utc AND e.event_time <= p.cart_utc + INTERVAL 1 HOUR
        WHERE NOT p.bought_by_score"""))
    add("population: every scored cart has a complete 14-day follow-up", 0, _one(con, """
        SELECT COUNT(*) FROM q__pm_population WHERE cart_utc + INTERVAL 14 DAY > (SELECT MAX(event_time) FROM events)"""))
    add("parameters: 1-hour scoring delay, 14-day window = Day 6 window, 14-day lookback", "3600/1209600/1209600", _one(con, """
        SELECT score_delay_s || '/' || window_s || '/' || lookback_s FROM q__pm_params"""))

    # chronological split (D8-3)
    add("splits: every model cart lies inside its set's period", 0, _one(con, """
        SELECT COUNT(*) FROM q__pm_carts c, q__pm_params p WHERE NOT (
            (c.split = 'train'      AND c.cart_utc >= p.train_start AND c.cart_utc < p.train_end) OR
            (c.split = 'validation' AND c.cart_utc >= p.val_start   AND c.cart_utc < p.val_end)   OR
            (c.split = 'test'       AND c.cart_utc >= p.test_start  AND c.cart_utc < p.test_end))"""))
    add("splits: each set's 14-day outcomes end before the next set starts (train < validation < test)", True, _one(con, """
        SELECT bool_and(ok) FROM (
            SELECT MAX(cart_utc) FILTER (WHERE split = 'train') + INTERVAL 14 DAY < (SELECT val_start FROM q__pm_params)
               AND MAX(cart_utc) FILTER (WHERE split = 'validation') + INTERVAL 14 DAY < (SELECT test_start FROM q__pm_params) AS ok
            FROM q__pm_carts)"""))
    add("splits: training feature windows start on or after the first day of data", 0, _one(con, """
        SELECT COUNT(*) FROM q__pm_carts WHERE split = 'train' AND window_start_utc < (SELECT MIN(event_time) FROM events)"""))
    add("splits: no user x product pair in two sets", 0, _one(con, """
        SELECT COUNT(*) FROM (SELECT user_id, product_id FROM q__pm_carts GROUP BY 1, 2 HAVING COUNT(*) > 1)"""))
    add("splits: set sizes sum to the scored carts", int(pop.scored_carts), _one(con, "SELECT SUM(scored_carts) FROM q_pm_split_summary"))

    # features (D8-4)
    add("features: one row per model cart", _one(con, "SELECT COUNT(*) FROM q__pm_carts"), _one(con, "SELECT COUNT(*) FROM q__pm_features"))
    feat_cols = LOG_FEATURES + BINARY_FEATURES + ["hour_block", "weekday", "category_id"]
    add("features: no missing values", 0, _one(con, "SELECT " + " + ".join(
        f"COUNT(*) FILTER (WHERE {c} IS NULL)" for c in feat_cols) + " FROM q__pm_features"))
    add("features: counts and values non-negative", 0, _one(con, "SELECT COUNT(*) FROM q__pm_features WHERE " + " OR ".join(
        f"{c} < 0" for c in LOG_FEATURES + BINARY_FEATURES)))
    add("features: windows include the cart itself (user carts >= 1, product carts >= 1)", 0, _one(con, """
        SELECT COUNT(*) FROM q__pm_features WHERE user_carts_14d < 1 OR prod_carts_14d < 1"""))
    add("features: product removed in the first hour implies >= 1 user removal in the first hour", 0, _one(con, """
        SELECT COUNT(*) FROM q__pm_features WHERE removed_in_hour = 1 AND user_removals_in_hour < 1"""))
    add("features: session features are zero exactly when the cart has no session", 0, _one(con, """
        SELECT COUNT(*) FROM q__pm_features WHERE (session_key IS NULL) <> (sess_carts = 0)"""))
    add("features: days since previous session within [0, 14]; flags are 0/1", 0, _one(con, """
        SELECT COUNT(*) FROM q__pm_features WHERE days_since_prev_session < 0 OR days_since_prev_session > 14
           OR cart_price_valid NOT IN (0, 1) OR removed_in_hour NOT IN (0, 1) OR user_bought_14d NOT IN (0, 1)"""))

    # reconciliation with the committed Day 6 outputs (real-data runs)
    d6 = dirs.get("day6")
    if d6 is not None and (d6 / "ab_summary.csv").is_file() and (d6 / "ab_conversion_timing.csv").is_file():
        s = pd.read_csv(d6 / "ab_summary.csv").iloc[0]
        t = pd.read_csv(d6 / "ab_conversion_timing.csv").iloc[0]
        add("Day 6: eligible first carts", int(s.eligible), int(pop.eligible_first_carts))
        add("Day 6: scored carts = eligible - converted within 1 hour", int(s.eligible - t.within_1_hour), int(pop.scored_carts))
        add("Day 6: positives = converted within 14 days - converted within 1 hour",
            int(s.converted_within_window - t.within_1_hour), int(pop.bought_later_within_window))
    return checks


# =========================================================================== independent feature check

def recompute_features(sample: pd.DataFrame, ue: pd.DataFrame, pe: pd.DataFrame) -> pd.DataFrame:
    """Recompute the event-derived features of `sample` directly from raw event rows (pandas filters),
    independently of the cumulative-count / ASOF method in sql/18.
    ue = every event of the sampled users; pe = every event of the sampled products."""
    by_user = {k: g for k, g in ue.groupby("user_id")}
    by_prod = {k: g for k, g in pe.groupby("product_id")}
    with_s = ue[ue.has_session]
    starts = with_s.groupby(["user_id", "session_key"]).event_time.min()
    vp = with_s[(with_s.event_type == "purchase") & with_s.is_valid_price]
    first_buys = vp.groupby(["user_id", "session_key"]).event_time.min()
    out = []
    for r in sample.itertuples(index=False):
        s, cart = r.score_utc, r.cart_utc
        w0 = s - pd.Timedelta(days=14)
        u, p = by_user[r.user_id], by_prod[r.product_id]
        pw = p[(p.event_time >= w0) & (p.event_time <= s)]
        uw = u[(u.event_time >= w0) & (u.event_time <= s)]
        hr = u[(u.event_time >= cart) & (u.event_time <= s) & (u.event_type == "remove_from_cart")]
        sess = u.iloc[0:0] if pd.isna(r.session_key) else u[(u.session_key == r.session_key) & (u.event_time <= s)]
        st = starts.xs(r.user_id, level=0) if r.user_id in starts.index.get_level_values(0) else pd.Series(dtype="datetime64[us]")
        fb = first_buys.xs(r.user_id, level=0) if r.user_id in first_buys.index.get_level_values(0) else pd.Series(dtype="datetime64[us]")
        ref = sess.event_time.min() if len(sess) else cart
        prev = st[st < ref]
        n_buy_sessions = int(((fb >= w0) & (fb <= s)).sum())
        out.append({
            "user_id": r.user_id, "product_id": r.product_id,
            "prod_views_14d": int((pw.event_type == "view").sum()),
            "prod_carts_14d": int((pw.event_type == "cart").sum()),
            "prod_purchases_14d": int(((pw.event_type == "purchase") & pw.is_valid_price).sum()),
            "removed_in_hour": int((hr.product_id == r.product_id).any()),
            "user_removals_in_hour": len(hr),
            "sess_views": int((sess.event_type == "view").sum()),
            "sess_carts": int((sess.event_type == "cart").sum()),
            "sess_distinct_viewed": int(sess.loc[sess.event_type == "view", "product_id"].nunique()),
            "sess_minutes": (sess.event_time.max() - sess.event_time.min()).total_seconds() / 60 if len(sess) else 0.0,
            "user_sessions_14d": int(((st >= w0) & (st <= s)).sum()),
            "user_purchasing_sessions_14d": n_buy_sessions,
            "user_revenue_14d": float(uw.loc[(uw.event_type == "purchase") & uw.is_valid_price, "price"].round(2).sum()),
            "user_carts_14d": int((uw.event_type == "cart").sum()),
            "user_removals_14d": int((uw.event_type == "remove_from_cart").sum()),
            "user_bought_14d": int(n_buy_sessions > 0),
            "days_since_prev_session": min(14.0, (s - prev.max()).total_seconds() / 86400) if len(prev) else 14.0,
            "hour_block": f"{4 * (cart.hour // 4):02d}-{4 * (cart.hour // 4) + 3:02d}",
            "weekday": cart.day_name(),
        })
    return pd.DataFrame(out)


def verify_feature_sample(con, feats: pd.DataFrame) -> list[Check]:
    """Independent pandas recomputation of a fixed random sample of rows from every set."""
    rng = np.random.default_rng(SEED)
    picks = [rng.choice(np.flatnonzero(feats.split.to_numpy() == sp), size=min(VERIFY_PER_SPLIT, int((feats.split == sp).sum())),
                        replace=False) for sp in SPLITS if (feats.split == sp).any()]
    if not picks:
        return [Check("features: independent pandas recomputation on a sample = SQL", "rows to check", "no rows")]
    sample = feats.iloc[np.sort(np.concatenate(picks))].reset_index(drop=True)
    con.register("pm_sample_keys", sample[["user_id", "product_id"]])
    try:
        ue = con.execute("""SELECT user_id, product_id, event_time, event_type, is_valid_price, price, session_key, has_session
                            FROM events WHERE user_id IN (SELECT DISTINCT user_id FROM pm_sample_keys)""").df()
        pe = con.execute("""SELECT product_id, event_time, event_type, is_valid_price
                            FROM events WHERE product_id IN (SELECT DISTINCT product_id FROM pm_sample_keys)""").df()
    finally:
        con.unregister("pm_sample_keys")
    rec = recompute_features(sample, ue, pe)
    cols = EVENT_FEATURES + ["hour_block", "weekday"]
    bad = {}
    for c in cols:
        a, b = sample[c].to_numpy(), rec[c].to_numpy()
        if c in ("hour_block", "weekday"):
            bad[c] = int((a != b).sum())
        else:
            bad[c] = int((~np.isclose(a.astype(float), b.astype(float), rtol=0, atol=1e-6)).sum())
    wrong = {k: v for k, v in bad.items() if v}
    return [Check(f"features: independent pandas recomputation of {len(sample)} sampled rows x {len(cols)} features = SQL",
                  "0 mismatches", "0 mismatches" if not wrong else str(wrong))]


# =========================================================================== frozen maps and preprocessing

def fit_frozen_maps(train: pd.DataFrame) -> pd.DataFrame:
    """Top-K categories and brands by number of TRAINING carts (ties: smaller id / name first). Frozen after this:
    every other category becomes 'other'; brands outside the top K become 'other', a missing brand 'unknown'."""
    cat = sorted(train.category_id.value_counts().items(), key=lambda kv: (-kv[1], int(kv[0])))
    brand = sorted(train.brand.dropna().value_counts().items(), key=lambda kv: (-kv[1], kv[0]))
    rows = [("category", i + 1, lv, int(n)) for i, (lv, n) in enumerate(cat[:TOP_K])]
    rows.append(("category", None, "other", int(sum(n for _, n in cat[TOP_K:]))))
    rows += [("brand", i + 1, lv, int(n)) for i, (lv, n) in enumerate(brand[:TOP_K])]
    rows.append(("brand", None, "other", int(sum(n for _, n in brand[TOP_K:]))))
    rows.append(("brand", None, "unknown", int(train.brand.isna().sum())))
    m = pd.DataFrame(rows, columns=["family", "rank", "level", "train_carts"])
    m["rank"] = m["rank"].astype("Int64")
    return m


def _levels(maps: pd.DataFrame, family: str) -> list[str]:
    m = maps[maps.family == family]
    top = m[m["rank"].notna()].sort_values("rank").level.tolist()
    return top + (["other"] if family == "category" else ["other", "unknown"])


def apply_maps(df: pd.DataFrame, maps: pd.DataFrame) -> pd.DataFrame:
    """Map raw ids to the frozen levels; values outside the frozen lists become 'other' (never NaN)."""
    out = df.copy()
    cl, bl = _levels(maps, "category"), _levels(maps, "brand")
    top_c, top_b = set(cl[:-1]), set(bl[:-2])
    out["category_group"] = pd.Categorical(np.where(out.category_id.isin(top_c), out.category_id, "other"), categories=cl)
    out["brand_group"] = pd.Categorical(np.where(out.brand.isna(), "unknown", np.where(out.brand.isin(top_b), out.brand, "other")),
                                        categories=bl)
    out["hour_block"] = pd.Categorical(out.hour_block, categories=HOUR_BLOCKS)
    out["weekday"] = pd.Categorical(out.weekday, categories=WEEKDAYS)
    for c in LOG_FEATURES + BINARY_FEATURES:
        out[c] = out[c].astype(np.float32)
    return out


def make_preprocessor(maps: pd.DataFrame) -> ColumnTransformer:
    log_pipe = Pipeline([("log1p", FunctionTransformer(np.log1p, feature_names_out="one-to-one")), ("scale", StandardScaler())])
    onehot = OneHotEncoder(categories=[_levels(maps, "category"), _levels(maps, "brand"), HOUR_BLOCKS, WEEKDAYS],
                           handle_unknown="error", sparse_output=False, dtype=np.float32)
    return ColumnTransformer([("log", log_pipe, LOG_FEATURES), ("flag", "passthrough", BINARY_FEATURES), ("cat", onehot, CATEGORICAL)],
                             sparse_threshold=0.0)


def _X(pre: ColumnTransformer, df: pd.DataFrame) -> np.ndarray:
    return np.ascontiguousarray(pre.transform(df[RAW_FEATURES]), dtype=np.float32)


# =========================================================================== metrics (weighted, vectorised)

def _groups(score: np.ndarray):
    order = np.argsort(-score, kind="stable")
    s = score[order]
    ends = np.r_[np.flatnonzero(s[1:] != s[:-1]), len(s) - 1]
    return order, ends


def rank_metrics(score: np.ndarray, y: np.ndarray, W: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """PR-AUC (average precision) and ROC-AUC for every weight column of W (n x b); W=None -> unit weights.
    Tied scores form one threshold, as in scikit-learn. Used for the whole-user bootstrap."""
    if W is None:
        W = np.ones((len(score), 1), dtype=np.float32)
    order, ends = _groups(score)
    yo = y[order].astype(np.float64)[:, None]
    Wo = W[order].astype(np.float64)
    tp = np.cumsum(Wo * yo, axis=0)[ends]
    fp = np.cumsum(Wo * (1 - yo), axis=0)[ends]
    pos, neg = tp[-1], fp[-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        prec = np.where(tp + fp > 0, tp / (tp + fp), 0.0)
        rec, fpr = tp / pos, fp / neg
    zero = np.zeros((1, W.shape[1]))
    ap = ((rec - np.vstack([zero, rec[:-1]])) * prec).sum(axis=0)
    tpr_prev, fpr_prev = np.vstack([zero, rec[:-1]]), np.vstack([zero, fpr[:-1]])
    auc = ((fpr - fpr_prev) * (rec + tpr_prev) / 2).sum(axis=0)
    return ap, auc


def threshold_metrics(q: np.ndarray, y: np.ndarray, flag: np.ndarray, W: np.ndarray | None = None) -> dict[str, np.ndarray]:
    if W is None:
        W = np.ones((len(q), 1), dtype=np.float32)
    W = W.astype(np.float64)
    yv, fv = y.astype(np.float64)[:, None], flag.astype(np.float64)[:, None]
    tot, pos = W.sum(0), (W * yv).sum(0)
    flagged, tp = (W * fv).sum(0), (W * yv * fv).sum(0)
    with np.errstate(divide="ignore", invalid="ignore"):
        precision, recall = tp / flagged, tp / pos
        f1 = np.where(precision + recall > 0, 2 * precision * recall / (precision + recall), 0.0)
    brier = (W * ((q.astype(np.float64) - y)[:, None] ** 2)).sum(0) / tot
    return {"base_rate": pos / tot, "brier": brier, "precision": precision, "recall": recall, "f1": f1,
            "flagged_share": flagged / tot}


def f1_max_threshold(q: np.ndarray, y: np.ndarray) -> dict:
    """Threshold t maximising F1 when flagging q >= t (first maximum = highest threshold on ties)."""
    order, ends = _groups(q)
    yo = y[order].astype(np.float64)
    tp, fp = np.cumsum(yo)[ends], np.cumsum(1 - yo)[ends]
    prec, rec = tp / (tp + fp), tp / yo.sum()
    with np.errstate(divide="ignore", invalid="ignore"):
        f1 = np.where(prec + rec > 0, 2 * prec * rec / (prec + rec), 0.0)
    k = int(np.argmax(f1))
    return {"threshold": float(q[order][ends[k]]), "precision": float(prec[k]), "recall": float(rec[k]), "f1": float(f1[k]),
            "flagged_share": float((tp[k] + fp[k]) / len(q))}


def _sk(y, p) -> dict:
    return {"pr_auc": average_precision_score(y, p), "roc_auc": roc_auc_score(y, p), "brier": brier_score_loss(y, p)}


# =========================================================================== modelling (train + validation only)

def fit_candidates(Xtr, ytr, Xva, yva) -> dict:
    """Logistic regression (C grid) and gradient boosting (learning rate x leaves x iterations), every candidate
    scored on VALIDATION data. Returns the selection table and the best model of each family."""
    rows, lr_best, gb_best, lr_converged = [], None, None, True
    for C in LR_C:
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always", ConvergenceWarning)
            m = LogisticRegression(C=C, max_iter=LR_MAX_ITER).fit(Xtr, ytr)
        conv = not any(issubclass(x.category, ConvergenceWarning) for x in w) and int(np.max(m.n_iter_)) < LR_MAX_ITER
        lr_converged &= conv
        met = _sk(yva, m.predict_proba(Xva)[:, 1])
        rows.append({"model": LR_NAME, "params": f"C={C}", **{f"val_{k}": v for k, v in met.items()}})
        if lr_best is None or met["pr_auc"] > lr_best["pr_auc"]:
            lr_best = {"model": m, "params": f"C={C}", "pr_auc": met["pr_auc"], "C": C}
    for lr in HGB_LEARNING_RATES:
        for leaves in HGB_LEAVES:
            m = HistGradientBoostingClassifier(learning_rate=lr, max_leaf_nodes=leaves, max_iter=max(HGB_CHECKPOINTS),
                                               min_samples_leaf=HGB_MIN_LEAF, early_stopping=False, random_state=0).fit(Xtr, ytr)
            for it, p in enumerate(m.staged_predict_proba(Xva), start=1):
                if it in HGB_CHECKPOINTS:
                    met = _sk(yva, p[:, 1])
                    params = f"learning_rate={lr}, max_leaf_nodes={leaves}, iterations={it}"
                    rows.append({"model": GB_NAME, "params": params, **{f"val_{k}": v for k, v in met.items()}})
                    if gb_best is None or met["pr_auc"] > gb_best["pr_auc"]:
                        gb_best = {"params": params, "pr_auc": met["pr_auc"], "lr": lr, "leaves": leaves, "iterations": it}
    gb = HistGradientBoostingClassifier(learning_rate=gb_best["lr"], max_leaf_nodes=gb_best["leaves"], max_iter=gb_best["iterations"],
                                        min_samples_leaf=HGB_MIN_LEAF, early_stopping=False, random_state=0).fit(Xtr, ytr)
    gb_best["model"] = gb
    gb_best["refit_pr_auc"] = average_precision_score(yva, gb.predict_proba(Xva)[:, 1])
    selected = GB_NAME if gb_best["pr_auc"] - lr_best["pr_auc"] >= GB_MARGIN else LR_NAME
    table = pd.DataFrame(rows)
    table["best_of_family"] = [(r.model == LR_NAME and r.params == lr_best["params"]) or (r.model == GB_NAME and r.params == gb_best["params"])
                               for r in table.itertuples()]
    table["selected"] = table.best_of_family & (table.model == selected)
    return {"table": table, "lr": lr_best, "gb": gb_best, "selected": selected, "lr_converged": lr_converged}


def calibration_decision(p: np.ndarray, y: np.ndarray) -> tuple[dict, IsotonicRegression | None]:
    """Isotonic calibration on VALIDATION data, kept only if it lowers the Brier score out of sample:
    validation is split into its first and second half by cart time; each half's calibrator is scored on the
    other half (cross-fitting). If kept, the final calibrator is fitted on the whole validation set."""
    n, h = len(p), len(p) // 2
    iso = lambda: IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)  # noqa: E731
    qa = iso().fit(p[h:], y[h:]).predict(p[:h])
    qb = iso().fit(p[:h], y[:h]).predict(p[h:])
    brier_cf = float((((qa - y[:h]) ** 2).sum() + ((qb - y[h:]) ** 2).sum()) / n)
    brier_raw = float(((p - y) ** 2).mean())
    adopt = brier_cf < brier_raw
    return ({"validation_rows": n, "first_half_rows": h, "brier_uncalibrated": brier_raw, "brier_isotonic_cross_fitted": brier_cf,
             "isotonic_adopted": adopt}, iso().fit(p, y) if adopt else None)


def permutation_importance_raw(predict, X: pd.DataFrame, y: np.ndarray, model_name: str) -> pd.DataFrame:
    """Drop in validation PR-AUC when one raw feature is shuffled (categorical features as a whole)."""
    rng = np.random.default_rng(SEED)
    if len(X) > PERM_MAX_ROWS:
        keep = np.sort(rng.choice(len(X), PERM_MAX_ROWS, replace=False))
        X, y = X.iloc[keep].reset_index(drop=True), y[keep]
    base = average_precision_score(y, predict(X))
    rows = []
    for f in RAW_FEATURES:
        drops = []
        for _ in range(PERM_REPEATS):
            Xp = X.copy()
            Xp[f] = X[f].to_numpy()[rng.permutation(len(X))]
            if isinstance(X[f].dtype, pd.CategoricalDtype):
                Xp[f] = pd.Categorical(Xp[f], categories=X[f].cat.categories)
            drops.append(base - average_precision_score(y, predict(Xp)))
        rows.append({"model": model_name, "feature": f, "pr_auc_drop_mean": float(np.mean(drops)),
                     "pr_auc_drop_sd": float(np.std(drops, ddof=1)), "validation_rows": len(X), "repeats": PERM_REPEATS,
                     "baseline_validation_pr_auc": base})
    t = pd.DataFrame(rows).sort_values(["pr_auc_drop_mean", "feature"], ascending=[False, True]).reset_index(drop=True)
    t.insert(1, "rank", np.arange(1, len(t) + 1))
    return t


def partial_dependence_raw(predict, X: pd.DataFrame, features: list[str], model_name: str) -> pd.DataFrame:
    """Mean predicted probability on validation rows when a feature is set to each grid value."""
    rng = np.random.default_rng(SEED)
    if len(X) > PD_MAX_ROWS:
        X = X.iloc[np.sort(rng.choice(len(X), PD_MAX_ROWS, replace=False))].reset_index(drop=True)
    rows = []
    for rank, f in enumerate(features, start=1):
        if f in CATEGORICAL:
            grid = list(X[f].cat.categories)
        elif f in BINARY_FEATURES:
            grid = [0.0, 1.0]
        else:
            grid = sorted(set(np.quantile(X[f].to_numpy(np.float64), np.linspace(0.05, 0.95, 10), method="nearest").tolist()))
        for i, v in enumerate(grid):
            Xv = X.copy()
            Xv[f] = pd.Categorical([v] * len(X), categories=X[f].cat.categories) if f in CATEGORICAL else np.float32(v)
            rows.append({"model": model_name, "feature_rank": rank, "feature": f, "grid_order": i + 1,
                         "value": v if f in CATEGORICAL else round(float(v), 6),
                         "mean_predicted_pct": 100 * float(np.mean(predict(Xv))), "validation_rows": len(X)})
    return pd.DataFrame(rows)


# =========================================================================== the single test evaluation

def evaluate_test(q: np.ndarray, y: np.ndarray, flag: np.ndarray, users: np.ndarray, B: int, batch: int) -> pd.DataFrame:
    """Point estimates and whole-user Poisson bootstrap percentile 95% CIs (users repeat across rows)."""
    uidx, uniq = pd.factorize(users)
    ap0, auc0 = rank_metrics(q, y)
    thr0 = threshold_metrics(q, y, flag)
    point = {"pr_auc": ap0[0], "roc_auc": auc0[0], **{k: v[0] for k, v in thr0.items()}}
    point["pr_auc_lift_over_base_rate"] = point["pr_auc"] / point["base_rate"]
    rng = np.random.default_rng(SEED)
    reps, done = [], 0
    while done < B:
        b = min(batch, B - done)
        W = stats.poisson_weights(rng, len(uniq), b)[uidx]
        ap, auc = rank_metrics(q, y, W)
        thr = threshold_metrics(q, y, flag, W)
        reps.append(pd.DataFrame({"pr_auc": ap, "roc_auc": auc, **thr, "pr_auc_lift_over_base_rate": ap / thr["base_rate"]}))
        done += b
    boot = pd.concat(reps, ignore_index=True) if reps else pd.DataFrame(columns=list(point))
    order = ["pr_auc", "base_rate", "pr_auc_lift_over_base_rate", "roc_auc", "brier", "precision", "recall", "f1", "flagged_share"]
    lo = boot[order].quantile(stats.ALPHA / 2) if len(boot) else pd.Series(np.nan, index=order)
    hi = boot[order].quantile(1 - stats.ALPHA / 2) if len(boot) else pd.Series(np.nan, index=order)
    return pd.DataFrame({"metric": order, "estimate": [point[m] for m in order], "ci_low": lo.to_numpy(), "ci_high": hi.to_numpy(),
                         "bootstrap_replicates": B, "test_carts": len(q), "test_users": len(uniq)})


def decile_table(q: np.ndarray, te: pd.DataFrame) -> pd.DataFrame:
    """Test carts in ten equal groups by final score (1 = highest; ties broken by cart time, user, product)."""
    order = np.lexsort((te.product_id.to_numpy(), te.user_id.to_numpy(), te.cart_utc.to_numpy(), -q))
    n = len(q)
    dec = np.empty(n, dtype=int)
    dec[order] = 1 + (np.arange(n) * 10) // n
    y = te.label.to_numpy().astype(int)
    cents = np.rint(te.cart_price.to_numpy(np.float64) * 100).astype(np.int64)   # exact; 0 for non-valid prices (sql/18)
    d = pd.DataFrame({"decile": dec, "y": y, "q": q, "v": cents, "v0": cents * (1 - y)})
    t = d.groupby("decile").agg(carts=("y", "size"), bought_later=("y", "sum"), mean_predicted=("q", "mean"),
                                min_score=("q", "min"), max_score=("q", "max"), value_at_cart_price=("v", "sum"),
                                value_not_bought_at_cart_price=("v0", "sum")).reset_index()
    rate = y.mean()
    t["later_purchase_rate_pct"] = 100 * t.bought_later / t.carts
    t["mean_predicted_pct"] = 100 * t.mean_predicted
    t["lift"] = (t.bought_later / t.carts) / rate if rate > 0 else np.nan
    t["share_of_bought_later_pct"] = 100 * t.bought_later / max(y.sum(), 1)
    t["cumulative_share_of_bought_later_pct"] = t.share_of_bought_later_pct.cumsum()
    t["cumulative_share_of_carts_pct"] = 100 * t.carts.cumsum() / n
    for c in ("value_at_cart_price", "value_not_bought_at_cart_price"):
        t[c] = t[c] / 100
    return t[["decile", "carts", "bought_later", "later_purchase_rate_pct", "mean_predicted_pct", "lift", "share_of_bought_later_pct",
              "cumulative_share_of_bought_later_pct", "cumulative_share_of_carts_pct", "min_score", "max_score",
              "value_at_cart_price", "value_not_bought_at_cart_price"]]


# =========================================================================== orchestration of the model step

def fit_and_evaluate(sets: dict[str, pd.DataFrame], B: int, batch: int, timings: dict | None = None) -> dict:
    """sets: {'train', 'validation', 'test'} -> feature rows. The dict is emptied once mapped (memory)."""
    checks: list[Check] = []
    add = lambda n, e, a: checks.append(Check(n, e, a))  # noqa: E731
    timings = {} if timings is None else timings
    t_start = time.perf_counter()
    add("sets: train, validation and test each contain both classes", "3/3",
        f"{sum(int(d.label.nunique() == 2) for d in sets.values())}/3")
    if not checks[-1].passed:
        return {"checks": checks}

    # frozen maps and preprocessing: TRAINING rows only
    maps = fit_frozen_maps(sets["train"])
    add("frozen maps: fitted on training rows only (category and brand counts each sum to the training carts)",
        f"{len(sets['train'])}/{len(sets['train'])}",
        f"{int(maps[maps.family == 'category'].train_carts.sum())}/{int(maps[maps.family == 'brand'].train_carts.sum())}")
    tr, va, te = (apply_maps(sets[s], maps) for s in SPLITS)
    sets.clear()
    add("frozen maps: every validation and test row maps to a frozen level (no missing level)", 0,
        int(sum(d[c].isna().sum() for d in (tr, va, te) for c in CATEGORICAL)))
    add("frozen maps: at most 20 named categories and 20 named brands", True,
        bool(maps[maps.family == "category"]["rank"].notna().sum() <= TOP_K and maps[maps.family == "brand"]["rank"].notna().sum() <= TOP_K))
    pre = make_preprocessor(maps).fit(tr[RAW_FEATURES])
    scaler = pre.named_transformers_["log"].named_steps["scale"]
    add("preprocessing: scaling fitted on training rows only (scaler means = training means)", True,
        bool(np.allclose(scaler.mean_, np.log1p(tr[LOG_FEATURES].to_numpy(np.float64)).mean(axis=0), rtol=1e-4, atol=1e-5)))
    Xtr, Xva = _X(pre, tr), _X(pre, va)
    ytr, yva = tr.label.to_numpy().astype(int), va.label.to_numpy().astype(int)
    feature_names = list(pre.get_feature_names_out())

    # candidates and selection (validation)
    t1 = time.perf_counter()
    fit = fit_candidates(Xtr, ytr, Xva, yva)
    timings["model fitting and selection"] = time.perf_counter() - t1
    sel_t = fit["table"]
    add("logistic regression converged for every C", True, fit["lr_converged"])
    add("gradient boosting: the refitted final model reproduces its validation PR-AUC", True,
        bool(abs(fit["gb"]["refit_pr_auc"] - fit["gb"]["pr_auc"]) < 1e-9))
    best_lr = sel_t[sel_t.model == LR_NAME].val_pr_auc.max()
    best_gb = sel_t[sel_t.model == GB_NAME].val_pr_auc.max()
    add("model choice follows D8-5 (boosting only if validation PR-AUC is >= 0.01 higher)",
        GB_NAME if best_gb - best_lr >= GB_MARGIN else LR_NAME, fit["selected"])
    model = fit["gb"]["model"] if fit["selected"] == GB_NAME else fit["lr"]["model"]

    # calibration and threshold (validation)
    p_val = model.predict_proba(Xva)[:, 1]
    cal_info, cal = calibration_decision(p_val, yva.astype(float))
    add("calibration: isotonic kept only if it lowers the cross-fitted validation Brier score", True,
        bool(cal_info["isotonic_adopted"] == (cal_info["brier_isotonic_cross_fitted"] < cal_info["brier_uncalibrated"])))
    q_val = cal.predict(p_val) if cal is not None else p_val
    thr = f1_max_threshold(q_val, yva)
    pr, rc, th = precision_recall_curve(yva, q_val)
    f1sk = np.where(pr + rc > 0, 2 * pr * rc / np.where(pr + rc > 0, pr + rc, 1), 0)[:-1]
    add("threshold: F1-maximising on validation (independent check with scikit-learn's PR curve)", True,
        bool(abs(f1sk.max() - thr["f1"]) < 1e-12 and thr["threshold"] in set(th[np.isclose(f1sk, f1sk.max(), rtol=0, atol=1e-12)])))
    ap_v, auc_v = rank_metrics(q_val, yva)
    add("metrics: vectorised PR-AUC / ROC-AUC = scikit-learn on validation (unit weights)", True,
        bool(abs(ap_v[0] - average_precision_score(yva, q_val)) < 1e-10 and abs(auc_v[0] - roc_auc_score(yva, q_val)) < 1e-10))

    def predict_raw(model_):
        return lambda X: model_.predict_proba(_X(pre, X))[:, 1]

    def predict_final(X):
        p = model.predict_proba(_X(pre, X))[:, 1]
        return cal.predict(p) if cal is not None else p

    # interpretation (validation and training only)
    t1 = time.perf_counter()
    lr_m = fit["lr"]["model"]
    coefs = pd.DataFrame({"feature": ["(intercept)"] + feature_names,
                          "coefficient": np.r_[lr_m.intercept_, lr_m.coef_[0]]})
    coefs["odds_ratio"] = np.exp(coefs.coefficient)
    coefs["abs_coefficient"] = coefs.coefficient.abs()
    coefs.insert(0, "model", f"{LR_NAME} ({fit['lr']['params']})")
    perm = pd.concat([permutation_importance_raw(predict_raw(lr_m), va, yva, LR_NAME),
                      permutation_importance_raw(predict_raw(fit["gb"]["model"]), va, yva, GB_NAME)], ignore_index=True)
    top = perm[perm.model == fit["selected"]].sort_values("rank").feature.head(PD_TOP).tolist()
    pdp = partial_dependence_raw(predict_final, va, top, fit["selected"])
    add("interpretation: coefficients, permutation importance and partial dependence are finite", True,
        bool(np.isfinite(coefs.coefficient).all() and np.isfinite(perm.pr_auc_drop_mean).all() and np.isfinite(pdp.mean_predicted_pct).all()))
    timings["interpretation"] = time.perf_counter() - t1
    means = pd.DataFrame({"feature": LOG_FEATURES + BINARY_FEATURES,
                          "train_mean": [float(tr[c].astype(np.float64).mean()) for c in LOG_FEATURES + BINARY_FEATURES],
                          "validation_mean": [float(va[c].astype(np.float64).mean()) for c in LOG_FEATURES + BINARY_FEATURES]})

    # ------------------------------------------------------------- THE single test evaluation (selected model only)
    del Xtr
    t1 = time.perf_counter()
    q_test = predict_final(te)
    y_te = te.label.to_numpy().astype(int)
    flag = q_test >= thr["threshold"]
    test = evaluate_test(q_test, y_te, flag, te.user_id.to_numpy(), B, batch)
    deciles = decile_table(q_test, te)
    timings["test evaluation and bootstrap"] = time.perf_counter() - t1
    timings["modelling total"] = time.perf_counter() - t_start
    add("rows used: fitting = training rows; selection, calibration and threshold = validation rows; test = scored once at the end",
        f"{len(tr)}/{len(va)}/{len(va)}/{len(te)}",
        f"{int(scaler.n_samples_seen_)}/{len(p_val)}/{int(cal_info['validation_rows'])}/{len(q_test)}")
    add("test: predicted probabilities finite and within [0, 1]", 0, int((~np.isfinite(q_test) | (q_test < 0) | (q_test > 1)).sum()))
    ap_t, auc_t = rank_metrics(q_test, y_te)
    add("metrics: vectorised PR-AUC / ROC-AUC = scikit-learn on test (unit weights)", True,
        bool(abs(ap_t[0] - average_precision_score(y_te, q_test)) < 1e-10 and abs(auc_t[0] - roc_auc_score(y_te, q_test)) < 1e-10))
    ok_ci = np.isfinite(test.ci_low) & np.isfinite(test.ci_high) & (test.ci_low <= test.ci_high)
    add("bootstrap CIs: finite and low <= high for every test metric", 0, int((~ok_ci).sum()))
    add("deciles: carts, later purchases and cart value (cents) sum to the test totals",
        f"{len(te)}/{int(y_te.sum())}/{int(np.rint(te.cart_price.to_numpy(np.float64) * 100).astype(np.int64).sum())}",
        f"{int(deciles.carts.sum())}/{int(deciles.bought_later.sum())}/{int(np.rint(deciles.value_at_cart_price * 100).sum())}")

    sel_row = sel_t[sel_t.selected].iloc[0]
    thr_t = pd.DataFrame([{"selected_model": fit["selected"], "params": sel_row.params,
                           "calibration": "isotonic (validation)" if cal is not None else "none", **thr}])
    return {"checks": checks, "maps": maps, "means": means, "selection": sel_t, "calibration": pd.DataFrame([cal_info]),
            "threshold": thr_t, "test": test, "deciles": deciles, "coefs": coefs, "perm": perm, "pdp": pdp,
            "selected": fit["selected"], "params": sel_row.params,
            "artifact": {"preprocessor": pre, "model": model, "calibrator": cal, "threshold": thr["threshold"], "frozen_maps": maps,
                         "selected": fit["selected"], "params": sel_row.params, "features": RAW_FEATURES}}


# =========================================================================== report

READING = """
## How to read this report
The **specific findings** are written in `reports/day08_findings.md` **after** the real results have been reviewed.

- **Question:** of the carts still unbought one hour after carting, which are bought later within 14 days? One row = the first cart of a user × product (Day 6 unit). Carts bought within the first hour, and carts without a complete 14-day follow-up, are not scored.
- **Purchase propensity is not reminder persuadability.** A high score means the cart is *likely to be bought*, not that a reminder would change anything: many high-score carts may be bought anyway, and the carts most influenced by a reminder may sit anywhere in the ranking. Measuring that needs a randomised test (Day 11 A/B plan). Nothing here estimates an effect of reminders.
- **No leakage by construction:** features use only events at or before the scoring time (cart + 1 h), over fixed 14-day windows; the split is chronological with gaps so each set's outcomes end before the next set starts; category/brand levels and scaling are fitted on training rows and frozen. Model choice, calibration and the threshold use validation data only. The test set is scored once, by the selected model only.
- **PR-AUC** is the main ranking metric; compare it with the base rate (the PR-AUC of a random ranking). ROC-AUC is shown alongside. Precision, recall and F1 apply to the validation-chosen threshold, unchanged on test.
- **Calibration:** the decile table compares the mean predicted probability with the observed later-purchase rate per decile; Brier score summarises it.
- **Confidence intervals:** whole-user Poisson bootstrap (users can have several carts and appear in several sets), percentile 95% intervals.
- **Importance is association, not cause.** Coefficients, permutation importance and partial dependence describe what the model uses, on validation data.
- **Cart value** in the decile table is at cart-time price (Day 6 D6-4); it is an upper bound on value, not recoverable revenue.
- All times UTC. Money in the dataset's currency.
"""


def _pct(x):
    return f"{100 * x:.2f}%"


def _key_facts(res: dict, tables: dict) -> list[str]:
    pop, t = tables["pm_population"].iloc[0], res["test"].set_index("metric")
    th = res["threshold"].iloc[0]
    facts = [f"Scored carts: {int(pop.scored_carts):,} of {int(pop.eligible_first_carts):,} eligible first carts "
             f"({int(pop.bought_within_first_hour):,} were bought within the first hour); "
             f"{int(pop.bought_later_within_window):,} ({pop.later_purchase_rate_pct:.2f}%) were bought later within 14 days."]
    for r in tables["pm_split_summary"].itertuples():
        if r.split in SPLITS:
            facts.append(f"{r.split.capitalize()}: {int(r.scored_carts):,} carts, {r.later_purchase_rate_pct:.2f}% bought later.")
    facts.append(f"Selected model: **{res['selected']}** ({res['params']}); calibration: {th.calibration}; "
                 f"threshold {th.threshold:.4f} (validation F1 {th.f1:.4f}).")

    def ci(m, pct=False):
        f = _pct if pct else (lambda v: f"{v:.4f}")
        return f"{f(t.loc[m, 'estimate'])} (95% CI {f(t.loc[m, 'ci_low'])}–{f(t.loc[m, 'ci_high'])})"
    facts.append(f"Test PR-AUC {ci('pr_auc')} vs base rate {ci('base_rate', True)}; ROC-AUC {ci('roc_auc')}; Brier {ci('brier')}.")
    facts.append(f"Test at the validation threshold: precision {ci('precision', True)}, recall {ci('recall', True)}, "
                 f"F1 {ci('f1')}, carts flagged {ci('flagged_share', True)}.")
    d = res["deciles"]
    if len(d) >= 2:
        facts.append(f"Top two test deciles (20% of carts) hold {d.cumulative_share_of_bought_later_pct.iloc[1]:.2f}% of the carts "
                     f"bought later.")
    return facts


def write_report(path: Path, ok: bool, checks, tables: dict, res: dict | None, secs: float, B: int, batch: int,
                 timings: dict | None = None) -> None:
    n_pass = sum(c.passed for c in checks)
    lines = ["# Day 8 Purchase Propensity of Unbought Carts", "",
             "Generated by `python -m src.propensity` from `sql/09`, `sql/17` and `sql/18`. Approved decisions: "
             "`docs/metric_definitions.md` §3e.", "",
             f"**Validation: {'PASSED' if ok else 'FAILED'}** ({n_pass}/{len(checks)} checks)"
             + ("." if ok else ": **results not published**; previous outputs left unchanged."), "",
             f"- DuckDB {duckdb.__version__} · scikit-learn {__import__('sklearn').__version__} · total {secs:,.1f}s · "
             f"bootstrap B = {B}, seed {SEED}, batch {batch} · CSVs: `reports/day08_propensity/`"]
    if timings:
        lines += ["- Stage times: " + " · ".join(f"{k} {v:,.1f}s" for k, v in timings.items())]
    if ok and res is not None:
        lines += ["", "## 1. Key facts (observed; interpretation follows in `reports/day08_findings.md`)", ""]
        lines += [f"- {f}" for f in _key_facts(res, tables)]
        show = res["test"].copy()
        lines += ["", "## 2. Test-set evaluation (selected model, evaluated once)", "", df_to_markdown(show.round(6))]
        lines += ["", "## 3. Test deciles: gains and calibration (decile 1 = highest scores)", "", df_to_markdown(res["deciles"].round(4))]
        lines += ["", "## 4. Population", "", df_to_markdown(tables["pm_population"]),
                  "", "## 4. Chronological split", "", df_to_markdown(tables["pm_split_summary"])]
        lines += ["", "## 5. Model selection (validation)", "", df_to_markdown(res["selection"].round(6)),
                  "", "## 5. Calibration decision (validation, cross-fitted halves)", "", df_to_markdown(res["calibration"].round(6)),
                  "", "## 5. Threshold (validation)", "", df_to_markdown(res["threshold"].round(6))]
        lines += ["", "## 6. Permutation importance (validation PR-AUC drop)", "", df_to_markdown(res["perm"].round(6)),
                  "", "## 6. Partial dependence of the selected model (validation)", "", df_to_markdown(res["pdp"].round(4)),
                  "", "## 6. Logistic regression coefficients (standardised log features; one-hot levels)", "",
                  df_to_markdown(res["coefs"].sort_values("abs_coefficient", ascending=False).round(6))]
        lines += ["", "## 7. Feature means (train vs validation)", "", df_to_markdown(res["means"].round(6)),
                  "", "## 7. Frozen category and brand levels (training carts)", "", df_to_markdown(res["maps"])]
        lines += [READING]
    lines += ["", "## Validations", "", df_to_markdown(pd.DataFrame([{
        "#": i, "check": c.name, "result": "PASS" if c.passed else "**FAIL**",
        "expected": str(c.expected), "actual": str(c.actual)} for i, c in enumerate(checks, start=1)]))]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_propensity(clean_dir: Path, out_md: Path, csv_dir: Path, dirs: dict[str, Path | None], tmp_dir: Path | None = None,
                   sql_dir: Path = SQL_DIR, B: int = stats.DEFAULT_B, batch: int = stats.DEFAULT_BATCH,
                   model_path: Path | None = None, work_dir: Path | None = None) -> bool:
    """work_dir: scratch folder for the feature hand-over (default data/interim/propensity_inputs, git-ignored)."""
    t0 = time.perf_counter()
    timings: dict[str, float] = {}
    tmp_dir = tmp_dir or (config.INTERIM_DIR / "duckdb_tmp")
    work_dir = work_dir or (config.INTERIM_DIR / "propensity_inputs")
    work_dir.mkdir(parents=True, exist_ok=True)
    handover = work_dir / "pm_features.parquet"
    con = connect(clean_dir, tmp_dir)
    try:
        print("running SQL 09, 17, 18 ...", file=sys.stderr, flush=True)
        run_sql_freeing(con, sql_dir, SQL_FILES)
        print("validating population, split and features ...", file=sys.stderr, flush=True)
        checks = validate_sql(con, dirs)
        tables = {n: _tidy(_ordered(con.execute(f"SELECT * FROM q_{n}").df())) for n in PUBLIC_SQL}
        con.execute(f"COPY q__pm_features TO '{handover.as_posix()}' (FORMAT parquet)")
    finally:
        con.close()                                   # the SQL phase's memory is released before pandas
    timings["SQL and SQL validations"] = time.perf_counter() - t0
    t1 = time.perf_counter()
    feats = pd.read_parquet(handover).sort_values(["split_order", "cart_utc", "user_id", "product_id"], kind="stable")
    feats = feats.reset_index(drop=True)
    con = connect(clean_dir, tmp_dir)                 # light connection: event lookups for the sample check only
    try:
        checks += verify_feature_sample(con, feats)
    finally:
        con.close()
    handover.unlink(missing_ok=True)
    timings["independent feature check"] = time.perf_counter() - t1
    n_rows = len(feats)
    sets = {s: feats[feats.split == s].drop(columns=["session_key"]).reset_index(drop=True) for s in SPLITS}
    del feats
    res = None
    if all(c.passed for c in checks):
        print(f"modelling on {n_rows:,} carts ...", file=sys.stderr, flush=True)
        res = fit_and_evaluate(sets, B, batch, timings)
        checks += res["checks"]
    del sets
    for k, v in timings.items():
        print(f"  {k}: {v:,.1f}s", file=sys.stderr)
    ok = all(c.passed for c in checks) and res is not None and "test" in res

    csv_dir.mkdir(parents=True, exist_ok=True)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    if ok:
        for old in csv_dir.glob("*.csv"):
            old.unlink()
        for n, t in tables.items():
            t.to_csv(csv_dir / f"{n}.csv", index=False)
        outs = {"frozen_maps": res["maps"], "feature_means": res["means"], "model_selection": res["selection"],
                "calibration": res["calibration"], "threshold": res["threshold"], "test_metrics": res["test"],
                "test_deciles": res["deciles"], "lr_coefficients": res["coefs"], "permutation_importance": res["perm"],
                "partial_dependence": res["pdp"]}
        for n, t in outs.items():
            t.to_csv(csv_dir / f"{n}.csv", index=False)
        if model_path is not None:
            model_path.parent.mkdir(parents=True, exist_ok=True)
            with open(model_path, "wb") as fh:
                pickle.dump(res["artifact"], fh)
    pd.DataFrame([{"validation": c.name, "expected": str(c.expected), "actual": str(c.actual),
                   "result": "PASS" if c.passed else "FAIL"} for c in checks]).to_csv(csv_dir / "00_validations.csv", index=False)
    write_report(out_md, ok, checks, tables, res, time.perf_counter() - t0, B, batch, timings)
    print(f"validation {'PASSED' if ok else 'FAILED'}: {sum(c.passed for c in checks)}/{len(checks)} checks. "
          f"Report: {_display_path(out_md)}", file=sys.stderr)
    return ok


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Day 8 purchase-propensity model for carts unbought one hour after carting.")
    p.add_argument("--clean-dir", default=str(config.PROCESSED_DIR / OUTPUT_NAME))
    p.add_argument("--out", default=str(config.REPORTS_DIR / "day08_propensity_report.md"))
    p.add_argument("--csv-dir", default=str(config.REPORTS_DIR / "day08_propensity"))
    p.add_argument("--day6-dir", default=str(config.REPORTS_DIR / "day06_abandonment"), help="'' to skip")
    p.add_argument("--model-path", default=str(config.INTERIM_DIR / "propensity_model.pkl"), help="'' to skip saving")
    p.add_argument("--B", type=int, default=stats.DEFAULT_B)
    p.add_argument("--batch", type=int, default=stats.DEFAULT_BATCH)
    p.add_argument("--work-dir", default=str(config.INTERIM_DIR / "propensity_inputs"))
    a = p.parse_args(argv)
    dirs = {"day6": Path(a.day6_dir) if a.day6_dir else None}
    if not run_propensity(Path(a.clean_dir), Path(a.out), Path(a.csv_dir), dirs, B=a.B, batch=a.batch,
                          model_path=Path(a.model_path) if a.model_path else None, work_dir=Path(a.work_dir)):
        sys.exit("Propensity validation FAILED - results not published. See the report; do not proceed.")


if __name__ == "__main__":
    main()
