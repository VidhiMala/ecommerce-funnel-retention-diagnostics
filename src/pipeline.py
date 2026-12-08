"""
pipeline.py - one command to rebuild every output from the raw CSVs, in order.

    python -m src.pipeline                     # verify -> audit -> clean -> kpis -> funnel
                                               #   -> measure06 -> abandonment -> retention -> propensity -> recovery -> powerbi
    python -m src.pipeline --steps clean       # run selected steps only

Steps stop the pipeline on the first failure. Later days add steps here
(abandonment, cohorts, rfm, model, exports) so the whole project stays
reproducible with one command.
"""
from __future__ import annotations

import argparse
import sys
import time
from typing import Callable

from src import (abandonment, audit_raw, clean, day06_measure, funnel, kpis, manifest, powerbi_export, propensity, recovery,
                 retention)


def step_verify() -> bool:
    """Raw files must match docs/data_manifest.json (size, rows, SHA-256)."""
    return manifest.verify(manifest.config.RAW_DIR) == 0


def step_audit() -> bool:
    audit_raw.main([])
    return True


def step_clean() -> bool:
    try:
        clean.main([])
    except SystemExit as e:  # clean.main exits non-zero on validation failure
        return e.code in (None, 0)
    return True


def step_kpis() -> bool:
    try:
        kpis.main([])
    except SystemExit as e:  # kpis.main exits non-zero on validation failure
        return e.code in (None, 0)
    return True


def step_funnel() -> bool:
    try:
        funnel.main([])
    except SystemExit as e:  # funnel.main exits non-zero on validation failure
        return e.code in (None, 0)
    return True


def step_measure06() -> bool:
    """Day 6.1 read-only measurements (the evidence behind D6-1..D6-6; reconciled by abandonment)."""
    try:
        day06_measure.main([])
    except SystemExit as e:  # exits non-zero on validation failure
        return e.code in (None, 0)
    return True


def step_abandonment() -> bool:
    try:
        abandonment.main([])
    except SystemExit as e:  # abandonment.main exits non-zero on validation failure
        return e.code in (None, 0)
    return True


def step_retention() -> bool:
    try:
        retention.main([])
    except SystemExit as e:  # retention.main exits non-zero on validation failure
        return e.code in (None, 0)
    return True


def step_propensity() -> bool:
    """Day 8 purchase-propensity model (reconciles its population and labels with the Day 6 outputs)."""
    try:
        propensity.main([])
    except SystemExit as e:  # propensity.main exits non-zero on validation failure
        return e.code in (None, 0)
    return True


def step_recovery() -> bool:
    """Day 9 recovery scenarios + Excel what-if workbook (reconciles with the Day 4, 6 and 8 outputs)."""
    try:
        recovery.main([])
    except SystemExit as e:  # recovery.main exits non-zero on validation failure
        return e.code in (None, 0)
    return True


def step_powerbi() -> bool:
    """Day 10 Power BI tables + model files, reshaped from the published CSVs only (no raw data, no Parquet)."""
    try:
        powerbi_export.main([])
    except SystemExit as e:  # powerbi_export.main exits non-zero on validation failure
        return e.code in (None, 0)
    return True


STEPS: dict[str, Callable[[], bool]] = {"verify": step_verify, "audit": step_audit, "clean": step_clean,
                                        "kpis": step_kpis, "funnel": step_funnel,
                                        "measure06": step_measure06, "abandonment": step_abandonment,
                                        "retention": step_retention, "propensity": step_propensity,
                                        "recovery": step_recovery, "powerbi": step_powerbi}


def run(steps: list[str]) -> int:
    for name in steps:
        t = time.perf_counter()
        print(f"\n=== pipeline step: {name} ===", file=sys.stderr, flush=True)
        if not STEPS[name]():
            print(f"=== step '{name}' FAILED - pipeline stopped ===", file=sys.stderr)
            return 1
        print(f"=== step '{name}' done in {time.perf_counter() - t:,.1f}s ===", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Run the project pipeline.")
    p.add_argument("--steps", default=",".join(STEPS),
                   help=f"comma-separated subset of: {', '.join(STEPS)} (default: all, in order)")
    a = p.parse_args(argv)
    steps = [s.strip() for s in a.steps.split(",") if s.strip()]
    unknown = [s for s in steps if s not in STEPS]
    if unknown:
        sys.exit(f"Unknown step(s): {unknown}. Choose from {list(STEPS)}.")
    order = list(STEPS)
    sys.exit(run(sorted(steps, key=order.index)))


if __name__ == "__main__":
    main()
