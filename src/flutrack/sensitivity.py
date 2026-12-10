"""Does the backtest's choice depend on rounds whose data timing differs from real time?

results/hub_checks.json (backtest_data_timing) marks each backtest round "same", "ahead" (the
backtest saw a week FluSight's real-time forecasters did not have) or "behind" (the backtest
had a week less). This recomputes the selection rule on the development seasons, and the
held-out comparison, using only the "same" rounds, and writes
results/backtest/timing_sensitivity.json. It reads results only; it changes nothing.
"""

import pandas as pd

from .backtest import select, summarize
from .config import load_config, read_json, write_json
from .paths import Paths


def run(paths: Paths) -> dict:
    cfg = load_config(paths, "backtest")
    timing = read_json(paths.results / "hub_checks.json")["backtest_data_timing"]
    differ = {r["reference_date"]: r["timing"] for r in timing if r["timing"] != "same"}
    out = {"excluded_rounds": differ}
    for stage in ("dev", "holdout"):
        path = paths.results / "backtest" / stage / "scores.csv"
        if not path.exists():
            continue
        scores = pd.read_csv(path, dtype={"location": str, "reference_date": str})
        kept = scores[~scores["reference_date"].isin(differ)]
        summary = summarize(kept, cfg)
        result = {"rounds_kept": int(kept["reference_date"].nunique()),
                  "rounds_excluded": int(scores["reference_date"].nunique() - kept["reference_date"].nunique()),
                  "relative": summary["all"]["relative"]}
        if stage == "dev":
            result["selection"] = select(summary, cfg)
        out[stage] = result
    write_json(paths.results / "backtest" / "timing_sensitivity.json", out)
    return out
