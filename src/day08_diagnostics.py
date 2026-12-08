"""
day08_diagnostics.py - READ-ONLY investigation of feature distribution shift in the Day 8 model.

Question (user, 2026-12-08): `sess_minutes` averages 592.37 min in training vs 1,182.59 min in validation
(reports/day08_propensity/feature_means.csv). Why, what do the distributions and extreme values look like,
and could it affect model reliability?

What this does (nothing is trained, tuned or refitted; the test labels are never read):
  1. Re-runs sql/09, 17, 18 exactly as src/propensity.py does and checks that the per-set means reproduce
     the published feature_means.csv and the set sizes reproduce pm_split_summary.csv.
  2. Describes sess_minutes per set: zeros, percentiles, max, tail shares, mean without the top 1%.
  3. Decomposes it: sess_minutes = (cart - session start) + (last session event <= s - cart); the second part
     is at most 60 minutes by construction, so a long value means the session STARTED long before the cart.
  4. Drift of every numeric feature: population stability index (PSI) of the model's input scale
     (log1p), train -> validation and train -> test (test FEATURES only; no test labels).
  5. Later-purchase rate by sess_minutes band in train and validation (is the relationship stable?).
  6. Effect on the saved model, on VALIDATION rows only: PR-AUC as published, with sess_minutes capped at
     the training 99th percentile, and with sess_minutes fixed at the training median; PR-AUC inside the
     band above / below the training 99th percentile; mean prediction vs observed rate by band.

    python -m src.day08_diagnostics          # writes reports/day08_diagnostics_report.md + reports/day08_diagnostics/
"""
from __future__ import annotations

import argparse
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

from src import config, propensity
from src.audit_raw import df_to_markdown
from src.clean import OUTPUT_NAME, Check
from src.kpis import SQL_DIR

PCTS = [0.5, 0.75, 0.9, 0.95, 0.99, 0.999]
BANDS_MIN = [0, 1, 10, 60, 24 * 60, 7 * 24 * 60]               # band edges in minutes (descriptive only)
BAND_LABELS = ["0 (no session or 1 event)", "(0, 1]", "(1, 10]", "(10, 60]", "(1 h, 24 h]", "(24 h, 7 d]", "> 7 d"]
PSI_BINS = 10
SETS = ["train", "validation", "test"]

DIAG_SQL = """
SELECT c.user_id, c.product_id,
       date_diff('second', MIN(e.event_time), c.cart_utc) / 60.0                         AS minutes_start_to_cart,
       date_diff('second', c.cart_utc, MAX(e.event_time)) / 60.0                         AS minutes_cart_to_last,
       COUNT(DISTINCT CAST(e.event_time AS DATE))                                       AS utc_days_touched,
       COUNT(*)                                                                         AS session_events_to_s
FROM q__pm_carts c
JOIN events e ON e.session_key = c.session_key AND e.event_time <= c.score_utc
GROUP BY 1, 2, c.cart_utc
"""


def band(x: pd.Series) -> pd.Categorical:
    edges = [-np.inf] + [b + 1e-9 if b == 0 else b for b in BANDS_MIN] + [np.inf]
    return pd.cut(x, bins=edges, labels=BAND_LABELS, right=True)


def describe(feats: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for s in SETS:
        x = feats.loc[feats.split == s, "sess_minutes"].astype(np.float64)
        q = x.quantile(PCTS)
        p99 = q[0.99]
        top = x[x > p99]
        rows.append({"set": s, "carts": len(x), "mean": x.mean(), "zero_share_pct": 100 * (x == 0).mean(),
                     **{f"p{int(p * 1000) / 10:g}": q[p] for p in PCTS}, "max": x.max(),
                     "share_over_60_min_pct": 100 * (x > 60).mean(), "share_over_24_h_pct": 100 * (x > 1440).mean(),
                     "share_over_7_d_pct": 100 * (x > 10080).mean(),
                     "mean_without_top_1pct": x[x <= p99].mean(),
                     "top_1pct_share_of_total_minutes_pct": 100 * top.sum() / x.sum() if x.sum() else 0.0,
                     "mean_log1p": np.log1p(x).mean()})
    return pd.DataFrame(rows)


def decompose(feats: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for s in SETS:
        d = feats[(feats.split == s) & feats.session_key.notna()]
        rows.append({"set": s, "carts_with_session": len(d),
                     "mean_sess_minutes": d.sess_minutes.mean(),
                     "mean_minutes_start_to_cart": d.minutes_start_to_cart.mean(),
                     "mean_minutes_cart_to_last": d.minutes_cart_to_last.mean(),
                     "max_minutes_cart_to_last": d.minutes_cart_to_last.max(),
                     "share_started_over_24h_before_cart_pct": 100 * (d.minutes_start_to_cart > 1440).mean(),
                     "share_touching_2plus_utc_days_pct": 100 * (d.utc_days_touched >= 2).mean(),
                     "share_touching_8plus_utc_days_pct": 100 * (d.utc_days_touched >= 8).mean(),
                     "max_utc_days_touched": int(d.utc_days_touched.max()),
                     "median_session_events_to_s": d.session_events_to_s.median()})
    return pd.DataFrame(rows)


def psi_table(feats: pd.DataFrame) -> pd.DataFrame:
    """PSI on the log1p scale the model uses; bins = training deciles (ties merged), shares floored at 1e-6."""
    rows = []
    tr = feats[feats.split == "train"]
    for f in propensity.LOG_FEATURES:
        xt = np.log1p(tr[f].to_numpy(np.float64))
        edges = np.unique(np.quantile(xt, np.linspace(0, 1, PSI_BINS + 1)[1:-1]))
        bins = np.r_[-np.inf, edges, np.inf]
        e = np.histogram(xt, bins)[0] / len(xt)
        row = {"feature": f, "bins": len(bins) - 1, "train_mean": tr[f].mean()}
        for s in ["validation", "test"]:
            xs = np.log1p(feats.loc[feats.split == s, f].to_numpy(np.float64))
            a = np.histogram(xs, bins)[0] / len(xs)
            ee, aa = np.maximum(e, 1e-6), np.maximum(a, 1e-6)
            row[f"{s}_mean"] = feats.loc[feats.split == s, f].mean()
            row[f"psi_train_to_{s}"] = float(((aa - ee) * np.log(aa / ee)).sum())
        rows.append(row)
    out = pd.DataFrame(rows).sort_values("psi_train_to_validation", ascending=False, kind="stable")
    out["reading"] = np.select([out.psi_train_to_validation >= 0.25, out.psi_train_to_validation >= 0.10],
                               ["large shift (>= 0.25)", "moderate shift (0.10-0.25)"], "small (< 0.10)")
    return out.reset_index(drop=True)


def rate_by_band(feats: pd.DataFrame) -> pd.DataFrame:
    d = feats[feats.split.isin(["train", "validation"])].assign(band=lambda x: band(x.sess_minutes))
    g = d.groupby(["split", "band"], observed=False).agg(carts=("label", "size"), bought_later=("label", "sum")).reset_index()
    g["bought_later"] = g.bought_later.astype(np.int64)
    g["later_purchase_rate_pct"] = 100 * g.bought_later / g.carts.where(g.carts > 0)
    g["share_of_set_carts_pct"] = 100 * g.carts / g.groupby("split").carts.transform("sum")
    g["split"] = pd.Categorical(g.split, ["train", "validation"])
    return g.sort_values(["split", "band"]).reset_index(drop=True)


def model_effect(art: dict, va: pd.DataFrame, cap: float, med: float) -> tuple[pd.DataFrame, pd.DataFrame, float]:
    pre, model, cal = art["preprocessor"], art["model"], art["calibrator"]

    def raw(df):
        return model.predict_proba(propensity._X(pre, df))[:, 1]

    def final(df):
        p = raw(df)
        return cal.predict(p) if cal is not None else p
    y = va.label.to_numpy().astype(int)
    base = final(va)
    ap_raw = average_precision_score(y, raw(va))
    rows = [{"scenario": "as published (validation)", "validation_pr_auc": average_precision_score(y, base)}]
    for name, v in [(f"sess_minutes capped at training p99 ({cap:,.1f} min)", np.minimum(va.sess_minutes, cap)),
                    (f"sess_minutes fixed at training median ({med:,.1f} min)", np.full(len(va), med))]:
        alt = va.assign(sess_minutes=np.asarray(v, dtype=np.float32))
        rows.append({"scenario": name, "validation_pr_auc": average_precision_score(y, final(alt))})
    eff = pd.DataFrame(rows)
    eff["change_vs_published"] = eff.validation_pr_auc - eff.validation_pr_auc.iloc[0]
    above = va.sess_minutes.to_numpy() > cap
    for name, m in [("rows <= training p99", ~above), ("rows > training p99", above)]:
        ok = m.sum() > 0 and 0 < y[m].sum() < m.sum()
        eff.loc[len(eff)] = {"scenario": f"subset: {name} ({int(m.sum()):,} rows, base rate {100 * y[m].mean():.2f}%)",
                             "validation_pr_auc": average_precision_score(y[m], base[m]) if ok else np.nan,
                             "change_vs_published": np.nan}
    cb = (va.assign(band=band(va.sess_minutes), pred=base).groupby("band", observed=False)
          .agg(carts=("label", "size"), observed_rate_pct=("label", "mean"), mean_predicted_pct=("pred", "mean")).reset_index())
    cb[["observed_rate_pct", "mean_predicted_pct"]] *= 100
    cb["predicted_minus_observed_pp"] = cb.mean_predicted_pct - cb.observed_rate_pct
    return eff, cb, ap_raw


def run(clean_dir: Path, published: Path, model_path: Path, out_md: Path, csv_dir: Path, tmp_dir: Path | None = None,
        work_dir: Path | None = None) -> bool:
    t0 = time.perf_counter()
    for p in [published / "feature_means.csv", published / "pm_split_summary.csv", published / "model_selection.csv", model_path]:
        if not p.exists():
            raise FileNotFoundError(f"{p.name} not found: run `python -m src.propensity` first")
    tmp_dir = tmp_dir or (config.INTERIM_DIR / "duckdb_tmp")
    work_dir = work_dir or (config.INTERIM_DIR / "propensity_inputs")
    work_dir.mkdir(parents=True, exist_ok=True)
    f1, f2 = work_dir / "diag_features.parquet", work_dir / "diag_sessions.parquet"
    con = propensity.connect(clean_dir, tmp_dir)
    try:
        propensity.run_sql_freeing(con, SQL_DIR, propensity.SQL_FILES)
        con.execute(f"COPY q__pm_features TO '{f1.as_posix()}' (FORMAT parquet)")
        con.execute(f"COPY ({DIAG_SQL}) TO '{f2.as_posix()}' (FORMAT parquet)")
    finally:
        con.close()
    feats = pd.read_parquet(f1).merge(pd.read_parquet(f2), on=["user_id", "product_id"], how="left", validate="1:1")
    f1.unlink(missing_ok=True)
    f2.unlink(missing_ok=True)
    feats = feats.sort_values(["split_order", "cart_utc", "user_id", "product_id"], kind="stable").reset_index(drop=True)
    feats["label"] = feats.label.astype(np.float64)
    feats.loc[feats.split == "test", "label"] = np.nan           # test labels are never used here

    checks: list[Check] = []
    means = pd.read_csv(published / "feature_means.csv").set_index("feature")
    split = pd.read_csv(published / "pm_split_summary.csv").set_index("split")
    sizes = feats.split.value_counts()
    checks.append(Check("set sizes = published pm_split_summary (train/validation/test)",
                        "/".join(str(int(split.loc[s, "scored_carts"])) for s in SETS), "/".join(str(int(sizes.get(s, 0))) for s in SETS)))
    # published means were taken after the float32 cast the model uses
    worst = max(abs(feats.loc[feats.split == s, f].astype(np.float32).astype(np.float64).mean() - means.loc[f, f"{s}_mean"]) / max(1.0, abs(means.loc[f, f"{s}_mean"]))
                for f in means.index for s in ["train", "validation"])
    checks.append(Check("per-set feature means reproduce published feature_means.csv (max relative difference < 1e-9)", True, bool(worst < 1e-9)))
    ws = feats[feats.session_key.notna()]
    checks.append(Check("decomposition: sess_minutes = (cart - session start) + (last event <= s - cart) for every cart with a session",
                        0, int((~np.isclose(ws.sess_minutes, ws.minutes_start_to_cart + ws.minutes_cart_to_last, rtol=0, atol=1e-6)).sum())))
    checks.append(Check("decomposition: the part after the cart is within [0, 60] minutes", 0,
                        int(((ws.minutes_cart_to_last < 0) | (ws.minutes_cart_to_last > 60)).sum())))
    checks.append(Check("carts without a session have sess_minutes = 0", 0,
                        int((feats.session_key.isna() & (feats.sess_minutes != 0)).sum())))

    with open(model_path, "rb") as fh:
        art = pickle.load(fh)
    tr = feats[feats.split == "train"]
    va = propensity.apply_maps(feats[feats.split == "validation"].reset_index(drop=True), art["frozen_maps"])
    cap, med = float(tr.sess_minutes.quantile(0.99)), float(tr.sess_minutes.median())
    eff, cb, ap_raw = model_effect(art, va, cap, med)
    sel = pd.read_csv(published / "model_selection.csv")
    pub = float(sel.loc[sel.selected, "val_pr_auc"].iloc[0])
    checks.append(Check("saved model reproduces the published validation PR-AUC of the selected setting (|diff| < 1e-6)",
                        True, bool(abs(ap_raw - pub) < 1e-6)))

    tables = {"sess_minutes_distribution": describe(feats), "sess_minutes_decomposition": decompose(feats),
              "feature_drift_psi": psi_table(feats), "sess_minutes_label_rate_by_band": rate_by_band(feats),
              "sess_minutes_model_effect": eff, "sess_minutes_validation_calibration_by_band": cb}
    ok = all(c.passed for c in checks)
    csv_dir.mkdir(parents=True, exist_ok=True)
    if ok:
        for old in csv_dir.glob("*.csv"):
            old.unlink()
        for n, t in tables.items():
            t.to_csv(csv_dir / f"{n}.csv", index=False)
    pd.DataFrame([{"validation": c.name, "expected": str(c.expected), "actual": str(c.actual),
                   "result": "PASS" if c.passed else "FAIL"} for c in checks]).to_csv(csv_dir / "00_validations.csv", index=False)
    write_report(out_md, ok, checks, tables if ok else {}, cap, med, time.perf_counter() - t0)
    return ok


def _md(df: pd.DataFrame) -> str:
    d = df.copy()
    for c in d.columns:
        if pd.api.types.is_float_dtype(d[c]):
            d[c] = d[c].map(lambda v: "" if pd.isna(v) else f"{v:,.4f}")
    return df_to_markdown(d)


def write_report(path: Path, ok: bool, checks, tables, cap, med, secs):
    L = ["# Day 8 diagnostics: session-duration distribution shift (read-only)", "",
         f"**Validation: {'PASSED' if ok else 'FAILED'}** ({sum(c.passed for c in checks)}/{len(checks)} checks) · runtime {secs:,.1f}s", "",
         "Nothing was trained, tuned or refitted. The saved Day 8 model is only scored on **validation** rows. "
         "Test **features** are described for drift; test **labels** are never read.", "",
         f"Training 99th percentile of `sess_minutes` = {cap:,.2f} min; training median = {med:,.2f} min. "
         "Times are UTC. Interpretation is written in `reports/day08_findings.md`.", ""]
    titles = {"sess_minutes_distribution": "1. Distribution of `sess_minutes` per set (minutes)",
              "sess_minutes_decomposition": "2. Where long values come from: time before vs after the cart",
              "feature_drift_psi": "3. Drift of every numeric feature (PSI on the model's log1p scale; bins = training deciles)",
              "sess_minutes_label_rate_by_band": "4. Later-purchase rate by `sess_minutes` band (train, validation)",
              "sess_minutes_model_effect": "5. Effect on the saved model (validation rows only)",
              "sess_minutes_validation_calibration_by_band": "6. Mean prediction vs observed rate by band (validation; the calibrator was fitted on validation)"}
    for n, t in tables.items():
        L += [f"## {titles[n]}", "", _md(t), ""]
    L += ["## Validations", "", "| Check | Expected | Actual | Result |", "|---|---|---|---|"]
    L += [f"| {c.name} | {c.expected} | {c.actual} | {'PASS' if c.passed else 'FAIL'} |" for c in checks]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    p.add_argument("--clean-dir", default=str(config.PROCESSED_DIR / OUTPUT_NAME))
    p.add_argument("--published", default=str(config.REPORTS_DIR / "day08_propensity"))
    p.add_argument("--model-path", default=str(config.INTERIM_DIR / "propensity_model.pkl"))
    p.add_argument("--out", default=str(config.REPORTS_DIR / "day08_diagnostics_report.md"))
    p.add_argument("--csv-dir", default=str(config.REPORTS_DIR / "day08_diagnostics"))
    a = p.parse_args(argv)
    ok = run(Path(a.clean_dir), Path(a.published), Path(a.model_path), Path(a.out), Path(a.csv_dir))
    print(f"diagnostics {'PASSED' if ok else 'FAILED'} -> {Path(a.out).name}", file=sys.stderr)
    if not ok:
        sys.exit("diagnostics validation FAILED")


if __name__ == "__main__":
    main()
