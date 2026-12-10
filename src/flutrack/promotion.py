"""The promotion rule, checked from the live scores.

A shadow model version can replace the primary model only if
  1. it has scored forecasts on at least 4 reference dates in shadow, and
  2. over the targets that it, the primary and FluSight-baseline all scored, its relative WIS
     (its mean WIS / FluSight-baseline's) is lower than the primary's.
Promotion itself is done by hand: edit configs/models.yaml, add a CHANGELOG.md entry, tag the
commit. This command only reports who qualifies.
"""

import pandas as pd

from .config import load_config
from .paths import Paths

MIN_DATES = 4
COMPARATOR = "FluSight-baseline"


def check(paths: Paths) -> dict:
    scores_path = paths.results / "live" / "scores.csv"
    if not scores_path.exists():
        return {"status": "no live scores yet"}
    scores = pd.read_csv(scores_path, dtype={"location": str})
    models_cfg = load_config(paths, "models")
    keys = ["reference_date", "location", "horizon"]
    primary = scores.loc[scores["entry"] == "primary", keys + ["wis"]]
    base = scores.loc[scores["entry"] == COMPARATOR, keys + ["wis"]]
    out = {"primary": models_cfg["primary"], "candidates": {}}
    for name in models_cfg["shadow"]:
        version = models_cfg["models"][name]["version"]
        shadow = scores[(scores["entry"] == f"shadow:{name}") & (scores["version"] == version)]
        both = shadow[keys + ["wis"]].merge(primary, on=keys, suffixes=("_shadow", "_primary")).merge(
            base.rename(columns={"wis": "wis_base"}), on=keys)
        n_dates = int(both["reference_date"].nunique())
        if both.empty:
            out["candidates"][name] = {"version": version, "n_dates": 0, "eligible": False}
            continue
        rel_shadow = both["wis_shadow"].sum() / both["wis_base"].sum()
        rel_primary = both["wis_primary"].sum() / both["wis_base"].sum()
        out["candidates"][name] = {
            "version": version, "n_dates": n_dates, "n_targets": int(len(both)),
            "relative_wis": round(float(rel_shadow), 4), "primary_relative_wis": round(float(rel_primary), 4),
            "eligible": bool(n_dates >= MIN_DATES and rel_shadow < rel_primary),
        }
    return out
